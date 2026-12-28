from odoo import api, fields, models

from .account_move import _ensure_column


class CommissionAgentRole(models.Model):
    _name = "commission.agent.role"
    _description = "Commission role of an agent"
    _rec_name = "role"

    _unique_agent_role = models.Constraint(
        "UNIQUE(agent_id, role)",
        "An agent can only have one commission per role.",
    )

    agent_id = fields.Many2one(
        comodel_name="res.partner",
        required=True,
        ondelete="cascade",
        domain="[('agent', '=', True)]",
    )
    role = fields.Selection(
        [
            ("opener", "Opener"),
            ("closer", "Closer"),
            ("partner", "Partner"),
        ],
        required=True,
    )
    commission_id = fields.Many2one(
        comodel_name="commission",
        required=True,
        ondelete="restrict",
    )

    def _sync_partner_default_commission(self):
        for rec in self.filtered(lambda r: r.role == "closer" and r.agent_id):
            rec.agent_id.commission_id = rec.commission_id

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_partner_default_commission()
        return records

    def write(self, vals):
        res = super().write(vals)
        self._sync_partner_default_commission()
        return res


class ResPartner(models.Model):
    _inherit = "res.partner"

    commission_role_ids = fields.One2many(
        comodel_name="commission.agent.role",
        inverse_name="agent_id",
        string="Commission Roles",
        help="An agent can have one or more roles: Opener, Closer, Partner. "
        "Each role has its own commission rule. On a deal, add the same "
        "person once per role that applies (typically three roles per invoice). "
        "Partner staffel (By sections) is calculated from the monthly "
        "cashflow of all invoices where this agent is Partner, not from "
        "a single invoice.",
    )
    ea_creator_id = fields.Integer(
        string="EasyAppointments Creator ID",
        help="Creator ID in EasyAppointments used for appointment commission billing.",
    )
    appointment_commission_rate = fields.Float(
        string="Appointment Commission Rate",
        default=50.0,
        help="Fixed commission per billable appointment (EUR).",
    )
    # Legacy, non-stored: old partner views may still request these names.
    # Must not be stored — a missing res_partner column breaks login and cron
    # because every request loads the current user partner.
    agent_role = fields.Selection(
        [
            ("opener", "Opener"),
            ("closer", "Closer"),
            ("partner", "Partner"),
        ],
        string="Agent Role",
        store=False,
        readonly=True,
        help="Legacy field. Use Commission Roles instead.",
    )
    opener_commission_id = fields.Many2one(
        comodel_name="commission",
        string="Opener Commission",
        store=False,
        readonly=True,
        help="Legacy field. Use Commission Roles instead.",
    )

    def _register_hook(self):
        cr = self.env.cr
        _ensure_column(cr, "res_partner", "ea_creator_id", "INTEGER")
        _ensure_column(
            cr,
            "res_partner",
            "appointment_commission_rate",
            "DOUBLE PRECISION DEFAULT 50.0",
        )
        return super()._register_hook()

    def get_commission_for_role(self, role, legacy_partner=False):
        self.ensure_one()
        if role == "partner" and legacy_partner:
            # Pre-cutoff Partner contracts use the flat Closing/Partner rate.
            return self.get_commission_for_role("closer")
        try:
            role_line = self.commission_role_ids.filtered(lambda r: r.role == role)[:1]
        except Exception:
            role_line = self.env["commission.agent.role"]
        if role_line:
            return role_line.commission_id
        if role == "closer":
            return self.commission_id
        return self.env["commission"]
