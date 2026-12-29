from datetime import date

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "commission_cashflow")
class TestCommissionRun(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.commission_staffel_cutoff_date = date(2026, 3, 1)

        cls.comm_closer_10 = cls.env["commission"].create(
            {"name": "Run Closer 10%", "commission_type": "fixed", "fix_qty": 10.0}
        )
        cls.comm_setter_3 = cls.env["commission"].create(
            {"name": "Run Setter 3%", "commission_type": "fixed", "fix_qty": 3.0}
        )
        cls.comm_staffel = cls.env["commission"].create(
            {
                "name": "Run Partner Staffel",
                "commission_type": "section",
                "section_ids": [
                    Command.create({"amount_from": 0.0, "amount_to": 10000.0, "percent": 0.0}),
                    Command.create({"amount_from": 10000.01, "amount_to": 25000.0, "percent": 8.5}),
                    Command.create({"amount_from": 25000.01, "amount_to": 50000.0, "percent": 15.0}),
                ],
            }
        )

        cls.agent_closer = cls.env["res.partner"].create(
            {
                "name": "Run Test Closer",
                "agent": True,
                "commission_role_ids": [
                    Command.create({"role": "closer", "commission_id": cls.comm_closer_10.id}),
                ],
            }
        )
        cls.agent_setter = cls.env["res.partner"].create(
            {
                "name": "Run Test Setter",
                "agent": True,
                "commission_role_ids": [
                    Command.create({"role": "opener", "commission_id": cls.comm_setter_3.id}),
                ],
            }
        )
        cls.agent_partner = cls.env["res.partner"].create(
            {
                "name": "Run Test Partner",
                "agent": True,
                "commission_role_ids": [
                    Command.create({"role": "closer", "commission_id": cls.comm_closer_10.id}),
                    Command.create({"role": "partner", "commission_id": cls.comm_staffel.id}),
                ],
            }
        )
        cls.customer = cls.env["res.partner"].create({"name": "Run Test Customer"})

        cls.plan_closer = cls.env["account.analytic.plan"].create(
            {"name": "Run Plan Closer", "commission_role": "closer"}
        )
        cls.plan_setter = cls.env["account.analytic.plan"].create(
            {"name": "Run Plan Setter", "commission_role": "opener"}
        )
        cls.plan_partner = cls.env["account.analytic.plan"].create(
            {"name": "Run Plan Partner", "commission_role": "partner"}
        )

        cls.aa_closer = cls.env["account.analytic.account"].create(
            {
                "name": "KST Closer",
                "plan_id": cls.plan_closer.id,
                "partner_id": cls.agent_closer.id,
            }
        )
        cls.aa_setter = cls.env["account.analytic.account"].create(
            {
                "name": "KST Setter",
                "plan_id": cls.plan_setter.id,
                "partner_id": cls.agent_setter.id,
            }
        )
        cls.aa_partner = cls.env["account.analytic.account"].create(
            {
                "name": "KST Partner",
                "plan_id": cls.plan_partner.id,
                "partner_id": cls.agent_partner.id,
            }
        )

        cls.prov_product = cls.env["product.product"].search(
            [("name", "=", "Provision")], limit=1
        )
        if not cls.prov_product:
            cls.prov_product = cls.env["product.product"].create(
                {"name": "Provision", "type": "service"}
            )
        cls.prov_journal = cls.env["account.journal"].search(
            [("code", "=", "PROV"), ("type", "=", "purchase")], limit=1
        )
        if not cls.prov_journal:
            cls.prov_journal = cls.env["account.journal"].create(
                {"name": "Provisionsabrechnungen", "code": "PROV", "type": "purchase"}
            )
        cls.sale_journal = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", cls.company.id)], limit=1
        )
        cls.bank_journal = cls.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", cls.company.id)], limit=1
        )
        cls.income_account = cls.env["account.account"].search(
            [("account_type", "=", "income")], limit=1
        )

    def _create_paid_invoice(self, amount, inv_date, contract_date, pay_date, analytics):
        inv = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer.id,
                "journal_id": self.sale_journal.id,
                "invoice_date": inv_date,
                "contract_date": contract_date,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Coaching",
                            "account_id": self.income_account.id,
                            "quantity": 1,
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                            "analytic_distribution": {str(a.id): 100.0 for a in analytics},
                        }
                    )
                ],
            }
        )
        inv.invoice_line_ids.sync_agents_from_analytic()
        inv.action_post()

        st_line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": pay_date,
                "payment_ref": f"PAY {inv.name}",
                "partner_id": self.customer.id,
                "amount": amount,
            }
        )
        # Reconcile receivable line of invoice with bank move suspense/receivable line
        inv_rec = inv.line_ids.filtered(
            lambda l: l.account_id.account_type == "asset_receivable"
        )
        st_other = st_line.move_id.line_ids.filtered(
            lambda l: l.account_id != self.bank_journal.default_account_id
        )
        st_other.write({"account_id": inv_rec.account_id.id, "partner_id": self.customer.id})
        (inv_rec | st_other).reconcile()
        return inv

    def test_commission_run_preview_and_bills_with_analytic_filter(self):
        # Post a 12,000 EUR invoice with contract_date >= 2026-03-01 (Partner Staffel 8.5%)
        # Paid on 2026-04-15 (within April 2026)
        self._create_paid_invoice(
            12000.0,
            date(2026, 4, 1),
            date(2026, 4, 1),
            date(2026, 4, 15),
            [self.aa_closer, self.aa_setter, self.aa_partner],
        )

        # 1. Preview only (no bills created)
        run_preview = self.env["commission.run"].create(
            {
                "name": "Test Preview April",
                "date_from": date(2026, 4, 1),
                "date_to": date(2026, 4, 30),
                "analytic_account_ids": [
                    Command.set([self.aa_closer.id, self.aa_setter.id, self.aa_partner.id])
                ],
            }
        )
        run_preview.action_preview_commissions()
        self.assertEqual(run_preview.bill_count, 0)
        self.assertEqual(run_preview.state, "draft")
        self.assertTrue(
            any("PROVISIONS-PROTOKOLL" in (m.body or "") for m in run_preview.message_ids)
        )

        # 2. Full run filtered to Setter only -> only 1 draft bill (3% of 12,000 = 360 EUR)
        run_setter = self.env["commission.run"].create(
            {
                "name": "Test Setter Only",
                "date_from": date(2026, 4, 1),
                "date_to": date(2026, 4, 30),
                "analytic_account_ids": [Command.set([self.aa_setter.id])],
            }
        )
        run_setter.action_compute_commissions()
        self.assertEqual(run_setter.state, "done")
        self.assertEqual(run_setter.bill_count, 1)
        bill = run_setter.bill_ids[0]
        self.assertEqual(bill.state, "draft")
        self.assertEqual(bill.journal_id, self.prov_journal)
        self.assertEqual(bill.partner_id, self.agent_setter)
        self.assertEqual(bill.ref, "Provisionslauf 2026-04-01 bis 2026-04-30")
        self.assertAlmostEqual(bill.amount_untaxed, 360.0, places=2)
        self.assertIn("Prov. Setting | KST Setter", bill.invoice_line_ids[0].name)

        # 3. Full run for all 3 cost centers -> 3 draft bills:
        # Closer: 10% = 1200, Setter: 3% = 360, Partner (Neu 8.5%): 1020
        run_all = self.env["commission.run"].create(
            {
                "name": "Test All April",
                "date_from": date(2026, 4, 1),
                "date_to": date(2026, 4, 30),
                "analytic_account_ids": [
                    Command.set([self.aa_closer.id, self.aa_setter.id, self.aa_partner.id])
                ],
            }
        )
        run_all.action_compute_commissions()
        self.assertEqual(run_all.bill_count, 3)
        by_partner = {b.partner_id.id: b.amount_untaxed for b in run_all.bill_ids}
        self.assertAlmostEqual(by_partner[self.agent_closer.id], 1200.0, places=2)
        self.assertAlmostEqual(by_partner[self.agent_setter.id], 360.0, places=2)
        self.assertAlmostEqual(by_partner[self.agent_partner.id], 1020.0, places=2)

    def test_open_cashflow_week_action(self):
        run = self.env["commission.run"].create(
            {
                "name": "Test Week Action",
                "date_from": date(2026, 4, 6),
                "date_to": date(2026, 4, 12),
            }
        )
        act = run.action_open_cashflow_week()
        self.assertEqual(act["res_model"], "commission.cashflow.week")
        wiz = self.env["commission.cashflow.week"].browse(act["res_id"])
        self.assertEqual(wiz.year, 2026)
        self.assertEqual(wiz.week, 15)
