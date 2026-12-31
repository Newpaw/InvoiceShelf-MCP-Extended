# DEV native OAuth overlay

Build from the repository root with docker build -f native/Dockerfile .
Pinned to InvoiceShelf 3.0.0-alpha.18. Rebuild and recheck when upgrading.
The image adds four tools to the original /mcp endpoint. It does not mint,
store or translate credentials. Leave Passport, consent and company binding intact.
This is an image patch, not an installed InvoiceShelf module.

Use a separate read-only DEV authorization first. Compare get_company_context,
purchase_suppliers, missing_expense_receipts and intake_overview with the UI.
The optional summary requires python -m src.summary after collection and a
read-only mount of its /summary volume at /mnt/intake-summary. Only publish
for a verified company ID within this deployment. Never share raw queue storage.
Use a fresh dedicated DEV expense for write tests. Confirm the beneficiary
and expense before attaching a PDF. This tool uses positive integer minor units,
currency ID, a PDF of up to 5 MB and the update policy. It accepts a manually
verified file and does not update the Python review status.
The 129 tools of the Python REST proxy are separate and do not accept OAuth.
Rollback by restoring the original image and removing the summary mount.
