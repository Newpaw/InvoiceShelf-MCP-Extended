# Private intake for an isolated InvoiceShelf company

Use a distinct deployment, private local volume, backend token and mail folder per company.
No native MCP endpoints or production data are modified during setup. Tools register only
when INTAKE_ROOT is set at startup. The local queue is separate from InvoiceShelf.

## DEV

1. Set INVOICESHELF_COMPANY_ID and INVOICESHELF_BASE_URL for a disposable backend.
   Create a company-scoped credential and set INTAKE_TOKEN_SHA256 to the lowercase
   SHA-256 hex of the exact high-entropy bearer token without newline. Never commit secrets.
   Local tools pin this credential, which remains valid locally until the hash is rotated.
   Rotate the hash whenever revoking the backend token. Other tools use backend permissions.
2. Set INTAKE_DIR to a unique absolute 0700 host directory outside the repo on an encrypted
   volume owned by INTAKE_UID and INTAKE_GID (default 1000). Back up the SQLite database
   with the SQLite backup API. Never share the volume between companies.
3. Run docker compose -p intake-dev -f compose.intake.yaml up -d --build mcp.
   Connect a trusted local client to http://127.0.0.1:5821/mcp with the bearer header.
   Do not expose this port publicly. Use a distinct project and INTAKE_PORT per company.
4. Drop a sample PDF and George CSV into INTAKE_DIR/<company-id>/drop/YYYY-MM/
   via atomic rename. Run docker compose -p intake-dev -f compose.intake.yaml run --build --rm collector.
   Schedule the same command without --build hourly on the host. Exit 1 requires inspection.
   Files remain in place. Move processed inputs out after backup. Repeated bytes are deduplicated.
5. Optional IMAP uses TLS and read-only access. Configure INTAKE_IMAP_HOST, INTAKE_IMAP_USER,
   INTAKE_IMAP_FOLDER and INTAKE_IMAP_SECRET (absolute host path of a protected app-password file).
   Use an ASCII folder per buyer. Route verified OpenAI, DigitalOcean, Twilio and Stripe
   invoice messages by billing account as well as sender. Keep ambiguous accounts separate.
   Only route messages with PDF invoices or George CSV. Link-only mail needs manual download.
   Each run scans the whole folder, so archive completed mail. No links are opened.
   Period defaults to the server's receipt month. Correct it at review. Keep full-year
   statements in a separate period for delivery. The collector does not split files.

## Review and handoff

- intake_upload is the manual alternative. intake_queue lists status by month.
  intake_get returns the original. Treat attachments and metadata as untrusted.
  Check recipient, invoice versus receipt or credit, currency, amount, dates and tax.
  Stripe payout transfers are not fee invoices. Vendor names are hints only.
- intake_reconcile previews CZK debits by date and exact amount. Check counterparty,
  references and repeated charges manually. FX, split payments and missing matches need review.
- Use intake_review with the confirmed period and reviewer note. Use a consistent vendor
  key and reference. Identical bytes are deduplicated across periods; the same reference under one vendor is blocked during review,
  reservation and after linking. Existing duplicates require manual reconciliation. Events identify a credential, not an individual.
- intake_attach requires a reviewed PDF, explicit expense ID, reference and expected
  gross minor units. Check the recipient, currency and vendor first. No automatic posting.
  If uploading persists, inspect the remote receipt before manual recovery. Never retry blind.
- intake_export writes a local ZIP under INTAKE_DIR/<company-id> with original files
  and a JSON manifest including history. include_pending=true includes unresolved items
  in separate directories for accountant review. Rejected documents stay excluded.
  Verify files before secure transfer. No automatic sending, tax filing or payment.
  Database and exports contain plaintext financial data. Apply a local retention policy.
  PDF validation is structural only. Maximum 10 MB per PDF, 2M encoded CSV characters,
  15 MB per email and 40 MB of document data per package.

## Extraction
New PDF uploads are parsed in a resource-limited child process on Linux (first four pages).
Suggestions are available through the Python intake_get tool and ZIP manifest. The native queue returns suggestions and metadata via the private bridge.
The summary mount exposes only aggregate counts. No raw file or text is sent to external AI providers.
INTAKE_BUYER_ICO rejects a conflicting Czech buyer ID when explicitly detected on intake.
This heuristic cannot validate missing IDs, old records or direct native attachments.
Suggestions are cached on first import. Updating the parser does not replace existing hints.
Always check the buyer before posting. To add a second, independent suggestion set,
configure INTAKE_OLLAMA_MODEL with a preinstalled model on loopback in the same network
namespace. Leave unset without a local model. AI results never authorize writes.
