from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models


class CommissionMakeSettle(models.TransientModel):
    _inherit = "commission.make.settle"

    settlement_type = fields.Selection(
        selection_add=[("cashflow", "Cashflow (Payments)")],
        ondelete={"cashflow": "cascade"},
    )

    def _get_period_start(self, agent, date_to):
        res = super()._get_period_start(agent, date_to)
        if res or not date_to:
            return res
        return date(year=date_to.year, month=date_to.month, day=1)

    def _get_next_period_date(self, agent, current_date):
        res = super()._get_next_period_date(agent, current_date)
        if res or not current_date:
            return res
        return current_date + relativedelta(months=1)

    def _get_cashflow_agent_lines(self, agent, date_to_agent):
        """Return opener/closer/legacy-partner lines with unpaid cashflow."""
        date_limit = self.date_to or date_to_agent
        candidates = self.env["account.invoice.line.agent"].search(
            [
                ("agent_id", "=", agent.id),
                ("invoice_id.state", "=", "posted"),
            ],
            order="invoice_date",
        )
        result = self.env["account.invoice.line.agent"]
        for line in candidates:
            if line._is_monthly_partner_staffel():
                continue
            display = line.object_id.display_type
            if display in ("line_section", "line_note"):
                continue
            if date_limit and line.invoice_date and line.invoice_date > date_limit:
                continue
            invoice = line.invoice_id
            paid = invoice.amount_total - invoice.amount_residual
            if invoice.amount_total:
                ratio = min(paid / invoice.amount_total, 1.0)
            else:
                ratio = 0.0
            if line._get_cashflow_commission(ratio) > 0.01:
                result |= line
        return result

    def _get_agent_lines(self, agent, date_to_agent):
        if self.settlement_type != "cashflow":
            return super()._get_agent_lines(agent, date_to_agent)
        return self._get_cashflow_agent_lines(agent, date_to_agent)

    def _prepare_settlement_line_vals(self, settlement, line):
        if self.settlement_type != "cashflow":
            return super()._prepare_settlement_line_vals(settlement, line)
        invoice = line.invoice_id
        paid_amount = invoice.amount_total - invoice.amount_residual
        if invoice.amount_total:
            payment_ratio = min(paid_amount / invoice.amount_total, 1.0)
        else:
            payment_ratio = 0.0

        cashflow_amount = line._get_cashflow_commission(payment_ratio)

        return {
            "settlement_id": settlement.id,
            "invoice_agent_line_id": line.id,
            "date": fields.Date.today(),
            "commission_id": line.commission_id.id,
            "settled_amount": cashflow_amount,
        }

    def _calculate_partner_staffel_rate(self, commission, volume):
        """Return the section percentage rate for a monthly cashflow volume."""
        sections = commission.section_ids.sorted("amount_from")
        if not sections or volume <= 0:
            return 0.0
        for section in sections:
            if section.amount_from <= volume <= section.amount_to:
                return section.percent
        last = sections[-1]
        if volume > last.amount_to:
            return last.percent
        return 0.0

    def _calculate_partner_staffel(self, commission, volume):
        """Apply section rates to the monthly cashflow volume."""
        rate = self._calculate_partner_staffel_rate(commission, volume)
        return volume * rate / 100.0

    @api.model
    def _analytic_account_name_for_agent_line(self, inv_line, agent_line, analytic_map):
        """Resolve analytic account name matching an agent line (for Cloud-parity bill descriptions)."""
        dist = inv_line.analytic_distribution or {}
        for acc_key in dist:
            for part in str(acc_key).split(","):
                part = part.strip()
                if not part.isdigit():
                    continue
                aa = analytic_map.get(int(part))
                if not aa or not aa.partner_id or not aa.plan_id:
                    continue
                if (
                    aa.partner_id.id == agent_line.agent_id.id
                    and aa.plan_id.commission_role == agent_line.agent_role
                ):
                    return aa.name
        return agent_line.agent_id.name or ""

    @api.model
    def compute_period_cashflow(
        self, date_from, date_to, agents=None, analytic_accounts=None
    ):
        """Compute exact Cloud-parity cashflow commissions for a date range.

        Mirrors Cloud Server Action 879 without writing to the database:
        - Considers posted incoming bank statement lines in [date_from, date_to]
          reconciled against posted customer invoices/receipts (never cancelled).
        - Optional analytic_accounts filter mirrors Cloud's x_studio_kostenstellen.
        - Step 1.5: Sums full reconciled payment amounts per Partner agent for
          invoices with contract_date >= cutoff (partner staffel pot).
        - Step 2: For each partial and product invoice line, computes
          round(price_subtotal * (share_percent/100) * (partial.amount/amount_total) * (rate/100), 2).
        """
        agent_id_filter = set(agents.ids) if agents else None
        analytic_pair_filter = None
        if analytic_accounts:
            analytic_pair_filter = set()
            for aa in analytic_accounts:
                if aa.partner_id and aa.plan_id and aa.plan_id.commission_role:
                    analytic_pair_filter.add(
                        (aa.partner_id.id, aa.plan_id.commission_role)
                    )

        all_analytics = self.env["account.analytic.account"].search([])
        analytic_map = {aa.id: aa for aa in all_analytics}

        bank_lines = self.env["account.bank.statement.line"].search(
            [
                ("date", ">=", date_from),
                ("date", "<=", date_to),
                ("amount", ">", 0),
                ("state", "=", "posted"),
            ],
            order="date, id",
        )

        # Step 1.5: Partner staffel cashflow pot (only contracts >= cutoff)
        partner_new_cashflow = {}
        seen_pre = set()
        for st_line in bank_lines:
            move = st_line.move_id
            if not move:
                continue
            rec_lines = move.line_ids.filtered(
                lambda l: l.account_id.account_type
                in ("asset_receivable", "liability_payable")
            )
            partials = rec_lines.mapped("matched_credit_ids") | rec_lines.mapped(
                "matched_debit_ids"
            )
            for partial in partials:
                if partial.id in seen_pre:
                    continue
                seen_pre.add(partial.id)
                inv = (
                    partial.debit_move_id.move_id
                    if partial.credit_move_id.move_id == move
                    else partial.credit_move_id.move_id
                )
                if (
                    inv.state != "posted"
                    or not inv.is_invoice(include_receipts=True)
                    or inv.move_type not in ("out_invoice", "out_refund")
                ):
                    continue
                if not inv._is_partner_staffel_contract():
                    continue
                involved = set()
                for inv_line in inv.invoice_line_ids.filtered(
                    lambda l: l.display_type == "product" and l.agent_ids
                ):
                    for al in inv_line.agent_ids:
                        if al._is_monthly_partner_staffel():
                            if agent_id_filter and al.agent_id.id not in agent_id_filter:
                                continue
                            if (
                                analytic_pair_filter is not None
                                and (al.agent_id.id, al.agent_role)
                                not in analytic_pair_filter
                            ):
                                continue
                            involved.add(al.agent_id.id)
                for p_id in involved:
                    partner_new_cashflow[p_id] = (
                        partner_new_cashflow.get(p_id, 0.0) + partial.amount
                    )

        # Step 2: Per-partial commission calculation
        result = {}
        seen_main = set()
        for st_line in bank_lines:
            move = st_line.move_id
            if not move:
                continue
            rec_lines = move.line_ids.filtered(
                lambda l: l.account_id.account_type
                in ("asset_receivable", "liability_payable")
            )
            partials = rec_lines.mapped("matched_credit_ids") | rec_lines.mapped(
                "matched_debit_ids"
            )
            for partial in partials:
                if partial.id in seen_main:
                    continue
                seen_main.add(partial.id)
                inv = (
                    partial.debit_move_id.move_id
                    if partial.credit_move_id.move_id == move
                    else partial.credit_move_id.move_id
                )
                if (
                    inv.state != "posted"
                    or not inv.is_invoice(include_receipts=True)
                    or inv.move_type not in ("out_invoice", "out_refund")
                ):
                    continue
                ratio = (partial.amount / inv.amount_total) if inv.amount_total else 0.0
                for inv_line in inv.invoice_line_ids.filtered(
                    lambda l: l.display_type == "product" and l.agent_ids
                ):
                    for al in inv_line.agent_ids:
                        if agent_id_filter and al.agent_id.id not in agent_id_filter:
                            continue
                        if (
                            analytic_pair_filter is not None
                            and (al.agent_id.id, al.agent_role)
                            not in analytic_pair_filter
                        ):
                            continue
                        if al._is_monthly_partner_staffel():
                            p_cf = partner_new_cashflow.get(al.agent_id.id, 0.0)
                            rate = self._calculate_partner_staffel_rate(
                                al.commission_id, p_cf
                            )
                            role_code = "partner_new"
                            role_label = (
                                f"Partner (Neu | Staffel: {rate}% bei "
                                f"{round(p_cf, 2)}€ Partner-Cashflow)"
                            )
                        else:
                            rate = al.commission_id.fix_qty if al.commission_id else 0.0
                            if al.agent_role == "partner":
                                role_code = "partner_old"
                                role_label = "Partner (Alt)"
                            elif al.agent_role == "opener":
                                role_code = "opener"
                                role_label = "Setting"
                            elif al.agent_role == "closer":
                                role_code = "closer"
                                role_label = "Closing"
                            else:
                                role_code = al.agent_role or ""
                                role_label = role_code
                        if rate <= 0 and al.agent_role != "partner":
                            continue
                        kst_anteil = inv_line.price_subtotal * al._effective_share_factor()
                        amount = round(kst_anteil * ratio * (rate / 100.0), 2)
                        analytic_name = self._analytic_account_name_for_agent_line(
                            inv_line, al, analytic_map
                        )
                        entry = result.setdefault(
                            al.agent_id.id,
                            {
                                "agent_id": al.agent_id.id,
                                "agent_name": al.agent_id.name,
                                "total": 0.0,
                                "partner_new_cashflow": round(
                                    partner_new_cashflow.get(al.agent_id.id, 0.0), 2
                                ),
                                "lines": [],
                            },
                        )
                        entry["total"] = round(entry["total"] + amount, 2)
                        entry["lines"].append(
                            {
                                "date": str(st_line.date),
                                "invoice_id": inv.id,
                                "invoice_name": inv.name,
                                "invoice_ref": inv.ref or "",
                                "customer": inv.partner_id.name or "",
                                "agent_line_id": al.id,
                                "role": role_code,
                                "role_label": role_label,
                                "analytic_name": analytic_name,
                                "rate": rate,
                                "share_percent": al.share_percent,
                                "payment_amount": round(partial.amount, 2),
                                "amount": amount,
                            }
                        )
        return result

    def _partner_staffel_already_settled(self, lines, sett_from, sett_to):
        settlement_lines = self.env["commission.settlement.line"].search(
            [
                ("invoice_agent_line_id", "in", lines.ids),
                ("settlement_id.date_from", "=", sett_from),
                ("settlement_id.date_to", "=", sett_to),
                ("settlement_id.state", "!=", "cancel"),
            ]
        )
        already = {}
        for sl in settlement_lines:
            already.setdefault(sl.invoice_agent_line_id.id, 0.0)
            already[sl.invoice_agent_line_id.id] += sl.settled_amount
        return already

    def _settle_partner_monthly_staffel(self):
        """Settle Partner section commissions on monthly cashflow volume
        for contracts on or after the cutoff date (Cloud parity)."""
        self.ensure_one()
        agents = self.agent_ids or self.env["res.partner"].search(
            [("agent", "=", True)]
        )
        settlement_obj = self.env["commission.settlement"]
        settlement_line_obj = self.env["commission.settlement.line"]
        settlement_ids = []
        for agent in agents:
            sett_from = self._get_period_start(agent, self.date_to)
            if not sett_from:
                continue
            sett_to = self._get_next_period_date(agent, sett_from) - timedelta(days=1)
            cashflow_to = min(sett_to, self.date_to)
            partner_lines = self.env["account.invoice.line.agent"].search(
                [
                    ("agent_id", "=", agent.id),
                    ("agent_role", "=", "partner"),
                    ("commission_id.commission_type", "=", "section"),
                    ("invoice_id.state", "=", "posted"),
                    ("invoice_id.move_type", "=", "out_invoice"),
                    ("object_id.display_type", "=", "product"),
                ]
            ).filtered(lambda l: l._is_monthly_partner_staffel())
            if not partner_lines:
                continue
            period_data = self.compute_period_cashflow(
                sett_from, cashflow_to, agents=agent
            ).get(agent.id)
            if not period_data:
                continue
            by_agent_line = {}
            for item in period_data["lines"]:
                if item["role"] != "partner_new":
                    continue
                al_id = item["agent_line_id"]
                by_agent_line[al_id] = round(
                    by_agent_line.get(al_id, 0.0) + item["amount"], 2
                )
            already = self._partner_staffel_already_settled(
                partner_lines, sett_from, sett_to
            )
            by_company = {}
            for line in partner_lines:
                key = (line.company_id.id, line.currency_id.id)
                by_company.setdefault(key, self.env["account.invoice.line.agent"])
                by_company[key] |= line
            for (company_id, currency_id), lines in by_company.items():
                line_vals = []
                company = self.env["res.company"].browse(company_id)
                currency = self.env["res.currency"].browse(currency_id)
                settlement = False
                for line in lines:
                    target = by_agent_line.get(line.id, 0.0)
                    incremental = round(target - already.get(line.id, 0.0), 2)
                    if abs(incremental) < 0.01:
                        continue
                    if not settlement:
                        settlement = self._get_settlement(
                            agent, company, currency, sett_from, sett_to
                        )
                        if not settlement:
                            settlement = settlement_obj.create(
                                self._prepare_settlement_vals(
                                    agent, company, sett_from, sett_to
                                )
                            )
                            settlement.currency_id = currency
                        settlement_ids.append(settlement.id)
                    line_vals.append(
                        {
                            "settlement_id": settlement.id,
                            "invoice_agent_line_id": line.id,
                            "date": fields.Date.today(),
                            "commission_id": line.commission_id.id,
                            "settled_amount": incremental,
                        }
                    )
                if line_vals:
                    settlement_line_obj.create(line_vals)
        return settlement_ids

    def action_settle(self):
        if self.settlement_type != "cashflow":
            return super().action_settle()
        self = self.with_context(cashflow_settlement=True)
        res = super().action_settle()
        extra_ids = self._settle_partner_monthly_staffel()
        if not extra_ids:
            return res
        if isinstance(res, dict) and res.get("domain"):
            existing = []
            for leaf in res["domain"]:
                if (
                    isinstance(leaf, (list, tuple))
                    and len(leaf) == 3
                    and leaf[0] == "id"
                    and leaf[1] == "in"
                ):
                    existing = list(leaf[2])
                    break
            res["domain"] = [["id", "in", existing + extra_ids]]
            return res
        return {
            "name": self.env._("Created Settlements"),
            "type": "ir.actions.act_window",
            "views": [[False, "list"], [False, "form"]],
            "res_model": "commission.settlement",
            "domain": [["id", "in", extra_ids]],
        }
