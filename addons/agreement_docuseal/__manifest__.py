# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
{
    "name": "DocuSeal-Verträge",
    "summary": "Speichert signierte DocuSeal-Verträge als Verträge (Agreement) mit Zahlungs- und Programmdaten",
    "version": "19.0.1.0.0",
    "category": "Contract",
    "author": "Expect Magic LLC",
    "license": "AGPL-3",
    "depends": ["agreement"],
    "data": [
        "security/agreement_docuseal_groups.xml",
        "data/agreement_type_data.xml",
        "views/agreement_views.xml",
        "views/res_partner_views.xml",
    ],
    "installable": True,
    "application": False,
}
