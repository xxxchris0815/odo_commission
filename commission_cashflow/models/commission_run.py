import json
import urllib.error
import urllib.request

from odoo import Command, api, fields, models
from odoo.exceptions import UserError


class CommissionRun(models.Model):
    _name = "commission.run"
    _description = "Commission Run"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, id desc"

    name = fields.Char(
        string="Description",
        required=True,
        tracking=True,
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        comodel_name="res.company",
        required=True,
        default=lambda self: self.env.company,
    )
    date_from = fields.Date(
        string="Date From",
        required=True,
        tracking=True,
    )
    date_to = fields.Date(
        string="Date To",
        required=True,
        tracking=True,
    )
    analytic_account_ids = fields.Many2many(
        comodel_name="account.analytic.account",
        relation="commission_run_analytic_account_rel",
        column1="run_id",
        column2="analytic_account_id",
        string="Cost Centers",
        help="Optional filter: leave empty to include all cost centers.",
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Contact",
        help="Agent for EasyAppointments appointment commission runs.",
    )
    product_ids = fields.Many2many(
        comodel_name="product.product",
        relation="commission_run_product_rel",
        column1="run_id",
        column2="product_id",
        string="Products",
        help="Optional product filter for the Product Cashflow report.",
    )
    bill_ids = fields.Many2many(
        comodel_name="account.move",
        relation="commission_run_account_move_rel",
        column1="run_id",
        column2="move_id",
        string="Generated Bills",
        readonly=True,
        copy=False,
    )
    bill_count = fields.Integer(
        string="Bills",
        compute="_compute_bill_count",
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("done", "Done"),
        ],
        default="draft",
        tracking=True,
    )

    @api.depends("bill_ids")
    def _compute_bill_count(self):
        for rec in self:
            rec.bill_count = len(rec.bill_ids)

    def _validate_dates(self):
        self.ensure_one()
        if not self.date_from or not self.date_to:
            raise UserError(self.env._("Please fill in Date From and Date To."))
        if self.date_from > self.date_to:
            raise UserError(self.env._("Date From must not be after Date To."))

    def _get_commission_product(self):
        self.ensure_one()
        product = self.env["product.product"].search(
            [("name", "=", "Provision")], limit=1
        )
        if not product:
            raise UserError(self.env._("Product 'Provision' not found!"))
        return product

    def _get_commission_journal(self):
        self.ensure_one()
        journal = self.env["account.journal"].search(
            [
                ("code", "=", "PROV"),
                ("type", "=", "purchase"),
                ("company_id", "=", self.company_id.id),
            ],
            limit=1,
        )
        if not journal:
            journal = self.env["account.journal"].search(
                [("code", "=", "PROV"), ("type", "=", "purchase")], limit=1
            )
        if not journal:
            raise UserError(
                self.env._("Commission purchase journal 'PROV' not found!")
            )
        return journal

    def _format_protocol(self, result, created_count=0, preview=False):
        self.ensure_one()
        header = (
            "📊 *PROVISIONS-PROTOKOLL (VORSCHAU)*"
            if preview
            else "📊 *PROVISIONS-PROTOKOLL*"
        )
        msg_lines = [
            header,
            f"📅 Zeitraum: {self.date_from} bis {self.date_to}",
            "_________________________________",
        ]
        for _partner_id, entry in sorted(
            result.items(), key=lambda kv: kv[1]["agent_name"]
        ):
            msg_lines.append("")
            msg_lines.append(f"🔹 *{entry['agent_name']}*")
            p_cf = entry.get("partner_new_cashflow", 0.0)
            if p_cf > 0:
                msg_lines.append(f"    📈 Relevanter Neu-Cashflow: {round(p_cf, 2)} €")
            total = round(entry.get("total", 0.0), 2)
            if total > 0.01:
                msg_lines.append(f"    💰 Summe Gutschrift: *{total} €*")
            else:
                msg_lines.append("    📉 Keine Gutschrift erzeugt (Summe 0 €)")
            detail_logs = [
                f"    ↳ {l['date']} | {l['role_label']} | {(l['customer'] or 'Unbekannt')[:15]}.. | {l['invoice_name']} | + {l['amount']} €"
                for l in entry.get("lines", [])
            ]
            detail_logs.sort()
            msg_lines.extend(detail_logs)

        msg_lines.append("_________________________________")
        if preview:
            msg_lines.append(
                "ℹ️ Vorschau ohne Belegerstellung (keine Rechnungen erzeugt)."
            )
        else:
            msg_lines.append(f"✅ {created_count} Rechnungen erstellt.")
        return "\n".join(msg_lines)

    def _check_bank_lines_exist(self):
        self.ensure_one()
        return bool(
            self.env["account.bank.statement.line"].search_count(
                [
                    ("date", ">=", self.date_from),
                    ("date", "<=", self.date_to),
                    ("amount", ">", 0),
                    ("state", "=", "posted"),
                ]
            )
        )

    def action_preview_commissions(self):
        """Compute commissions and post protocol to chatter without creating bills."""
        self.ensure_one()
        self._validate_dates()
        if not self._check_bank_lines_exist():
            self.message_post(
                body=f"⚠️ Keine Bankbuchungen mit Geldeingang im Zeitraum {self.date_from} bis {self.date_to} gefunden."
            )
            return True
        result = self.env["commission.make.settle"].compute_period_cashflow(
            self.date_from,
            self.date_to,
            analytic_accounts=self.analytic_account_ids or None,
        )
        if not result:
            self.message_post(
                body="⚠️ Keine Abrechnungen gefunden (Keine passenden Zahlungen)."
            )
            return True
        self.message_post(body=self._format_protocol(result, preview=True))
        return True

    def action_compute_commissions(self):
        """Create draft vendor bills per partner and post protocol to chatter (Cloud SA 879 parity)."""
        self.ensure_one()
        self._validate_dates()
        product = self._get_commission_product()
        journal = self._get_commission_journal()

        if not self._check_bank_lines_exist():
            self.message_post(
                body=f"⚠️ Keine Bankbuchungen mit Geldeingang im Zeitraum {self.date_from} bis {self.date_to} gefunden."
            )
            return True

        result = self.env["commission.make.settle"].compute_period_cashflow(
            self.date_from,
            self.date_to,
            analytic_accounts=self.analytic_account_ids or None,
        )
        if not result:
            self.message_post(
                body="⚠️ Keine Abrechnungen erstellt (Keine passenden Zahlungen)."
            )
            return True

        created_moves = self.env["account.move"]
        for partner_id, entry in sorted(
            result.items(), key=lambda kv: kv[1]["agent_name"]
        ):
            inv_lines = []
            total = 0.0
            for l in entry.get("lines", []):
                amt = l["amount"]
                if amt <= 0:
                    continue
                total += amt
                line_name = (
                    f"Prov. {l['role_label']} | {l['analytic_name']} | "
                    f"Kd: {l['customer'] or 'Unbekannt'} | "
                    f"Rechn: {l['invoice_name']} (Zahlung: {l['payment_amount']})"
                )
                inv_lines.append(
                    Command.create(
                        {
                            "product_id": product.id,
                            "name": line_name,
                            "quantity": 1,
                            "price_unit": amt,
                        }
                    )
                )
            if total > 0.01 and inv_lines:
                move = self.env["account.move"].create(
                    {
                        "move_type": "in_invoice",
                        "partner_id": partner_id,
                        "invoice_date": self.date_to,
                        "date": self.date_to,
                        "journal_id": journal.id,
                        "ref": f"Provisionslauf {self.date_from} bis {self.date_to}",
                        "invoice_line_ids": inv_lines,
                    }
                )
                created_moves |= move

        if created_moves:
            self.bill_ids = [Command.link(m.id) for m in created_moves]
            self.state = "done"

        self.message_post(
            body=self._format_protocol(
                result, created_count=len(created_moves), preview=False
            )
        )
        return True

    def action_open_bills(self):
        self.ensure_one()
        return {
            "name": self.env._("Generated Commission Bills"),
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("id", "in", self.bill_ids.ids)],
            "context": {"default_move_type": "in_invoice"},
        }

    def action_open_cashflow_week(self):
        self.ensure_one()
        self._validate_dates()
        iso = self.date_from.isocalendar()
        wizard = self.env["commission.cashflow.week"].create(
            {
                "year": iso[0],
                "week": iso[1],
                "company_id": self.company_id.id,
                "product_ids": [Command.set(self.product_ids.ids)],
            }
        )
        return {
            "name": self.env._("Weekly cashflow analysis"),
            "type": "ir.actions.act_window",
            "res_model": "commission.cashflow.week",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_trigger_ea_appointments(self):
        """Trigger the configured n8n webhook to bill EasyAppointments appointments (Cloud SA 943 parity)."""
        self.ensure_one()
        self._validate_dates()
        if not self.partner_id:
            raise UserError(
                self.env._("Please select a Contact (Agent) for EA Appointments.")
            )
        webhook_url = (self.company_id.ea_commission_webhook_url or "").strip()
        if not webhook_url:
            raise UserError(
                self.env._(
                    "EA Appointments Webhook URL is not configured on the company."
                )
            )
        payload = {
            "id": self.id,
            "model": self._name,
            "date_from": str(self.date_from),
            "date_to": str(self.date_to),
            "partner_id": self.partner_id.id,
            "x_studio_datum_von": str(self.date_from),
            "x_studio_datum_bis": str(self.date_to),
            "x_studio_partner_id": self.partner_id.id,
        }
        req = urllib.request.Request(
            webhook_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = getattr(resp, "status", 200)
                self.message_post(
                    body=f"📤 EA Termine Webhook ausgelöst (HTTP {status}) für {self.partner_id.name} ({self.date_from} bis {self.date_to})."
                )
        except urllib.error.URLError as err:
            raise UserError(
                self.env._("Failed to call EA Appointments webhook: %s", err)
            ) from err
        return True
