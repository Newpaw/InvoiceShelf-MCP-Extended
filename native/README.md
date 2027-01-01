# InvoiceShelf native OAuth overlay

Build from the repository root with docker build -f native/Dockerfile .
Pinned to InvoiceShelf 3.0.0-alpha.18. Rebuild and recheck when upgrading.
The image adds twelve tools to the original /mcp endpoint. It does not mint,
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


## Purchase workflow
The current overlay registers 51 tools before role filtering. Refresh connector tools
after deployment. First try purchase_review_queue for an empty test month.
stage_purchase_document takes base64 PDF or George CSV. Use purchase_review_queue
for extraction suggestions, match_purchase_statement for candidate IDs (no ledger
mutation, maximum 20 candidates per debit), review_purchase_document for an explicit
decision, edit_purchase_supplier for email or terms and assign_expense_supplier for
an unassigned expense. Attachment remains a separate explicit operation.
Review does not pay, file, send, or post anything.

Run python -m src.bridge with no network in a separate container with the same review
and summary volumes as the collector. Set INTAKE_ROOT, INTAKE_BUYER_ICO and
INVOICESHELF_COMPANY_ID identically. Use a private shared /bridge volume for the
Unix socket. Set its process group to the InvoiceShelf app GID (82 on this image).
Mount /bridge read-only in the app. No other clients should mount that socket.
The bridge rejects other companies. Use one deployment per company.
The pilot requires PURCHASE_PILOT_COMPANY set to the company ID. Extensions default off.
Only the owner gets all extensions. PURCHASE_REVIEW_USERS is a comma separated list of IDs allowed to view the queue, match statements, see counts and record decisions if their normal permissions also allow it.
Agree on separate bank access and reviewer roles. Do not mix DEV and live data.

Use link_reviewed_document with explicit confirmation and the reviewed reference,
supplier ID, currency and gross minor units. A matching existing PDF is adopted only
after comparing SHA-256. A different PDF is never replaced. If interrupted after
reservation, inspect the receipt, then retry with exactly the same document and
expense. Failed post-reservation checks leave the document locked for manual review.
The pilot restriction applies only to additional tools. Native tools retain their
existing policies. Never mount DEV volumes in production, even for equal IDs.
Roll back the app using the preceding image and Compose configuration. Retain the
separate review database and originals. Restoring a pre-cutover database would
discard later writes and requires separate operator approval.

## Release checks

Build from a clean checkout of the reviewed commit. The installer expects the
3.0.0-alpha.18 class layout and must fail if the registration anchor changes.
Check the company context and all twelve additional names with an owner token.
With a reviewer token verify the four permitted operations and deny all other
extensions. With an unrelated company token verify that none are available.
Confirm a rejected upload cannot be linked. Check a matching PDF, an interrupted
reservation and a second file with the same reference on a disposable instance.
Keep attachment operations serialized with any web UI edits. Reviewers with bank
access can see transaction counterparties. Never assign the role by default.
