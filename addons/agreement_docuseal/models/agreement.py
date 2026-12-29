# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class Agreement(models.Model):
    _inherit = "agreement"

    docuseal_submission_id = fields.Char(
        string="DocuSeal-Submission-ID",
        index=True,
        copy=False,
        tracking=True,
        help="ID der DocuSeal-Submission. Ein Vertrag je Submission.",
    )
    docuseal_template_name = fields.Char(string="DocuSeal-Vorlage", copy=False)
    docuseal_completed_at = fields.Datetime(
        string="Vollständig unterschrieben am", copy=False
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Währung",
        default=lambda self: self.env.company.currency_id,
    )
    amount_total = fields.Monetary(
        string="Gesamtbetrag", currency_field="currency_id", tracking=True
    )
    payment_type = fields.Selection(
        selection=[
            ("single", "Einmalzahlung"),
            ("deposit", "Anzahlung"),
            ("installments", "Ratenzahlung"),
        ],
        string="Zahlungsart",
        tracking=True,
    )
    down_payment = fields.Monetary(string="Anzahlung", currency_field="currency_id")
    remaining_amount = fields.Monetary(
        string="Restbetrag", currency_field="currency_id"
    )
    remaining_due_date = fields.Date(string="Fälligkeit Restbetrag")
    instalment_amount = fields.Monetary(
        string="Ratenbetrag", currency_field="currency_id"
    )
    programme_coaching_count = fields.Integer(string="Anzahl Coachings")
    programme_bonus_months = fields.Integer(string="Bonus-Monate")
    programme_extra = fields.Text(string="Zusatz zum Programm")
    programme_bracelet = fields.Char(string="Armband")
    signing_place = fields.Char(string="Ort der Unterschrift")
    close_opportunity_id = fields.Char(string="Close-Opportunity-ID", copy=False)
    closer = fields.Char(string="Closer")
    setter = fields.Char(string="Setter")
    docuseal_document_count = fields.Integer(
        string="Vertragsdokumente", compute="_compute_docuseal_document_count"
    )

    _docuseal_submission_uniq = models.Constraint(
        "UNIQUE(docuseal_submission_id)",
        "Diese DocuSeal-Submission ist bereits als Vertrag gespeichert.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "docuseal_submission_id" in vals:
                vals["docuseal_submission_id"] = self._clean_submission_id(
                    vals["docuseal_submission_id"]
                )
        return super().create(vals_list)

    def write(self, vals):
        if "docuseal_submission_id" in vals:
            vals["docuseal_submission_id"] = self._clean_submission_id(
                vals["docuseal_submission_id"]
            )
        return super().write(vals)

    @api.model
    def _clean_submission_id(self, value):
        """Store empty submission IDs as NULL so the unique constraint ignores them."""
        if value is None or value is False:
            return False
        value = str(value).strip()
        return value or False

    def _compute_docuseal_document_count(self):
        counts = {}
        if self.ids:
            groups = (
                self.env["ir.attachment"]
                .sudo()
                ._read_group(
                    [("res_model", "=", "agreement"), ("res_id", "in", self.ids)],
                    ["res_id"],
                    ["__count"],
                )
            )
            counts = {res_id: count for res_id, count in groups}
        for rec in self:
            rec.docuseal_document_count = counts.get(rec.id, 0)

    def action_open_docuseal_documents(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Vertragsdokumente",
            "res_model": "ir.attachment",
            "view_mode": "list,form",
            "domain": [("res_model", "=", "agreement"), ("res_id", "in", self.ids)],
            "context": {
                "default_res_model": "agreement",
                "default_res_id": self.id,
            },
        }
