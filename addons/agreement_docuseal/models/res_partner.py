# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    docuseal_document_count = fields.Integer(
        string="Vertragsdokumente", compute="_compute_docuseal_document_count"
    )

    def _docuseal_agreements(self):
        return (
            self.env["agreement"]
            .with_context(active_test=False)
            .search([("partner_id", "child_of", self.ids)])
        )

    def _compute_docuseal_document_count(self):
        for partner in self:
            agreements = partner._docuseal_agreements()
            partner.docuseal_document_count = (
                self.env["ir.attachment"].search_count(
                    [("res_model", "=", "agreement"), ("res_id", "in", agreements.ids)]
                )
                if agreements
                else 0
            )

    def action_open_docuseal_documents(self):
        self.ensure_one()
        agreements = self._docuseal_agreements()
        return {
            "type": "ir.actions.act_window",
            "name": "Vertragsdokumente",
            "res_model": "ir.attachment",
            "view_mode": "list,form",
            "domain": [
                ("res_model", "=", "agreement"),
                ("res_id", "in", agreements.ids),
            ],
            "context": {"create": False},
        }
