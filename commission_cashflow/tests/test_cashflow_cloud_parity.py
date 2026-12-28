from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "commission_cashflow")
class TestCashflowCloudParity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.commission_staffel_cutoff_date = date(2026, 3, 1)

        cls.comm_closer_10 = cls.env["commission"].create(
            {"name": "Test Closer 10%", "commission_type": "fixed", "fix_qty": 10.0}
        )
        cls.comm_opener_3 = cls.env["commission"].create(
            {"name": "Test Opener 3%", "commission_type": "fixed", "fix_qty": 3.0}
        )
        cls.comm_opener_2 = cls.env["commission"].create(
            {"name": "Test Opener 2%", "commission_type": "fixed", "fix_qty": 2.0}
        )
        cls.comm_staffel = cls.env["commission"].create(
            {
                "name": "Test Partner Staffel",
                "commission_type": "section",
                "section_ids": [
                    (0, 0, {"amount_from": 0.0, "amount_to": 10000.0, "percent": 0.0}),
                    (0, 0, {"amount_from": 10000.01, "amount_to": 25000.0, "percent": 8.5}),
                    (0, 0, {"amount_from": 25000.01, "amount_to": 50000.0, "percent": 15.0}),
                    (0, 0, {"amount_from": 50000.01, "amount_to": 100000.0, "percent": 20.0}),
                    (0, 0, {"amount_from": 100000.01, "amount_to": 9999999.0, "percent": 22.0}),
                ],
            }
        )

        cls.agent_partner = cls.env["res.partner"].create(
            {
                "name": "Test Partner Agent",
                "agent": True,
                "commission_role_ids": [
                    (0, 0, {"role": "closer", "commission_id": cls.comm_closer_10.id}),
                    (0, 0, {"role": "partner", "commission_id": cls.comm_staffel.id}),
                ],
            }
        )
        cls.agent_closer = cls.env["res.partner"].create(
            {
                "name": "Test Closer Agent",
                "agent": True,
                "commission_role_ids": [
                    (0, 0, {"role": "closer", "commission_id": cls.comm_closer_10.id}),
                    (0, 0, {"role": "opener", "commission_id": cls.comm_opener_3.id}),
                ],
            }
        )
        cls.agent_opener_2 = cls.env["res.partner"].create(
            {
                "name": "Test Opener 2% Agent",
                "agent": True,
                "commission_role_ids": [
                    (0, 0, {"role": "opener", "commission_id": cls.comm_opener_2.id}),
                ],
            }
        )
        cls.customer = cls.env["res.partner"].create({"name": "Test Customer"})
        cls.sale_journal = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", cls.company.id)], limit=1
        )
        cls.bank_journal = cls.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", cls.company.id)], limit=1
        )
        cls.income_acc = cls.env["account.account"].search(
            [("account_type", "=", "income")], limit=1
        )
        cls.plan_closer = cls.env["account.analytic.plan"].create(
            {"name": "Test Closer Plan", "commission_role": "closer"}
        )
        cls.plan_partner = cls.env["account.analytic.plan"].create(
            {"name": "Test Partner Plan", "commission_role": "partner"}
        )
        cls.plan_opener = cls.env["account.analytic.plan"].create(
            {"name": "Test Opener Plan", "commission_role": "opener"}
        )
        cls.aa_closer = cls.env["account.analytic.account"].create(
            {
                "name": "AA Closer",
                "plan_id": cls.plan_closer.id,
                "partner_id": cls.agent_closer.id,
            }
        )
        cls.aa_partner = cls.env["account.analytic.account"].create(
            {
                "name": "AA Partner",
                "plan_id": cls.plan_partner.id,
                "partner_id": cls.agent_partner.id,
            }
        )
        cls.aa_opener_2 = cls.env["account.analytic.account"].create(
            {
                "name": "AA Opener 2%",
                "plan_id": cls.plan_opener.id,
                "partner_id": cls.agent_opener_2.id,
            }
        )

    def _create_paid_invoice(self, lines_vals, inv_date, pay_date, pay_amount, contract_date=False):
        inv = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "journal_id": self.sale_journal.id,
                "partner_id": self.customer.id,
                "invoice_date": inv_date,
                "date": inv_date,
                "contract_date": contract_date,
                "invoice_line_ids": [(0, 0, lv) for lv in lines_vals],
            }
        )
        inv.sync_agents_from_analytic()
        inv.action_post()
        stl = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": pay_date,
                "amount": pay_amount,
                "payment_ref": f"Pay {inv.name}",
                "partner_id": self.customer.id,
            }
        )
        inv_rec = inv.line_ids.filtered(
            lambda l: l.account_id.account_type == "asset_receivable"
        )
        # Re-point suspense line to receivable and reconcile
        susp = stl.move_id.line_ids.filtered(
            lambda l: l.account_id != self.bank_journal.default_account_id
        )
        susp.write({"account_id": inv_rec.account_id.id, "partner_id": self.customer.id})
        (inv_rec + susp).reconcile()
        return inv, stl

    def test_partner_legacy_vs_staffel_and_share_percent(self):
        # 1. Legacy invoice (undated / pre-cutoff): 50% closer share, 100% partner share
        # Paid 2000 out of 4000 -> Closer gets 2000 * 50% * 10% = 100, Partner (Alt) gets 2000 * 100% * 10% = 200
        self._create_paid_invoice(
            [
                {
                    "name": "Legacy Deal",
                    "account_id": self.income_acc.id,
                    "quantity": 1,
                    "price_unit": 4000.0,
                    "tax_ids": [(5, 0, 0)],
                    "analytic_distribution": {
                        str(self.aa_closer.id): 50.0,
                        str(self.aa_partner.id): 100.0,
                    },
                }
            ],
            inv_date=date(2026, 4, 1),
            pay_date=date(2026, 4, 10),
            pay_amount=2000.0,
            contract_date=False,
        )
        # 2. New contract (>= 2026-03-01): 8000 paid -> <= 10,000 bracket -> 0% staffel!
        self._create_paid_invoice(
            [
                {
                    "name": "New Deal Small",
                    "account_id": self.income_acc.id,
                    "quantity": 1,
                    "price_unit": 8000.0,
                    "tax_ids": [(5, 0, 0)],
                    "analytic_distribution": {
                        str(self.aa_partner.id): 100.0,
                        str(self.aa_opener_2.id): 100.0,
                    },
                }
            ],
            inv_date=date(2026, 4, 5),
            pay_date=date(2026, 4, 15),
            pay_amount=8000.0,
            contract_date=date(2026, 3, 15),
        )
        res = self.env["commission.make.settle"].compute_period_cashflow(
            date(2026, 4, 1),
            date(2026, 4, 30),
            agents=self.agent_partner | self.agent_closer | self.agent_opener_2,
        )
        self.assertAlmostEqual(res[self.agent_closer.id]["total"], 100.0, places=2)
        self.assertAlmostEqual(res[self.agent_opener_2.id]["total"], 160.0, places=2)
        # Partner: 200 (legacy) + 0 (new 8000 <= 10000 -> 0%) = 200
        self.assertAlmostEqual(res[self.agent_partner.id]["total"], 200.0, places=2)
        self.assertAlmostEqual(
            res[self.agent_partner.id]["partner_new_cashflow"], 8000.0, places=2
        )

        # 3. Add another new contract payment of 5000 in April -> new cashflow = 13000 -> 8.5% bracket!
        # Partner new = (8000 + 5000) * 8.5% = 1105.00, plus 200 legacy = 1305.00
        self._create_paid_invoice(
            [
                {
                    "name": "New Deal Push Bracket",
                    "account_id": self.income_acc.id,
                    "quantity": 1,
                    "price_unit": 5000.0,
                    "tax_ids": [(5, 0, 0)],
                    "analytic_distribution": {str(self.aa_partner.id): 100.0},
                }
            ],
            inv_date=date(2026, 4, 20),
            pay_date=date(2026, 4, 25),
            pay_amount=5000.0,
            contract_date=date(2026, 4, 1),
        )
        res2 = self.env["commission.make.settle"].compute_period_cashflow(
            date(2026, 4, 1),
            date(2026, 4, 30),
            agents=self.agent_partner,
        )
        self.assertAlmostEqual(
            res2[self.agent_partner.id]["partner_new_cashflow"], 13000.0, places=2
        )
        self.assertAlmostEqual(res2[self.agent_partner.id]["total"], 1305.0, places=2)

    def test_discount_line_without_analytic_preserved(self):
        # Mirrors Carla Hohl INV/2025/10005: +5500 with analytic, -1000 without = 4500 total
        self._create_paid_invoice(
            [
                {
                    "name": "Main",
                    "account_id": self.income_acc.id,
                    "quantity": 1,
                    "price_unit": 5500.0,
                    "tax_ids": [(5, 0, 0)],
                    "analytic_distribution": {str(self.aa_closer.id): 100.0},
                },
                {
                    "name": "Discount",
                    "account_id": self.income_acc.id,
                    "quantity": 1,
                    "price_unit": -1000.0,
                    "tax_ids": [(5, 0, 0)],
                },
            ],
            inv_date=date(2026, 5, 1),
            pay_date=date(2026, 5, 5),
            pay_amount=4500.0,
            contract_date=False,
        )
        res = self.env["commission.make.settle"].compute_period_cashflow(
            date(2026, 5, 1), date(2026, 5, 31), agents=self.agent_closer
        )
        self.assertAlmostEqual(res[self.agent_closer.id]["total"], 550.0, places=2)
