{
    "name": "Commission on Cashflow",
    "version": "19.0.1.9.0",
    "summary": "Settle commissions based on actual payment receipts. "
    "Invoice lines can have Opener, Closer and Partner roles.",
    "author": "Custom",
    "license": "AGPL-3",
    "category": "Sales Management",
    "depends": ["account_commission_oca", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron_data.xml",
        "views/res_partner_views.xml",
        "views/account_move_views.xml",
        "views/commission_run_views.xml",
        "wizards/commission_make_settle_views.xml",
        "wizards/cashflow_week_report_views.xml",
        "views/cashflow_week_mail_templates.xml",
    ],
    "installable": True,
}
