# Private CSV/XLSX upload for the Claude web connector

The private HTTPS connector cannot reach a file attached to a Claude conversation or a folder on the user's computer by itself. A separate, authenticated browser upload at the same gateway makes a full operational CSV or XLSX available to the MCP tools for a short-lived session. This is distinct from `ingest_workspace_rows`, which accepts a small caller-supplied excerpt.

## Use it

1. Open `https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev/upload` in a browser. Sign in with an email already approved in the gateway policy and with `workspace.ingest` permission. The same Google account must be used for the Claude connector.
2. Choose a CSV or XLSX of at most 8 MiB. Use synthetic data unless you have explicit authorization to process company information. CSV must be UTF-8. The form calculates a SHA-256 digest locally and uploads only to the private gateway.
3. Copy the dataset identifier shown on the page. In Claude, enable the Operations Intelligence connector and ask: “Analiza el dataset `<identifier>` y dime qué decisiones operativas revisarías, con las filas de origen, supuestos y datos que faltan.” The Claude token must have `workspace.read` and `scenario.run`; reconnect the connector if it still carries old read-only permissions.
4. Check the suggested column mapping and confirm it before relying on a brief. For a PO/stock join, upload each file separately and give both identifiers to `analyze_po_inventory_exposure`.

## Boundary and controls

- Google OAuth validates the exact approved email and tenant. The browser gets a separate 30-minute, HttpOnly/Secure/SameSite cookie; the page requires a same-origin request and CSRF token. The gateway rechecks current role policy on every request. Claude's MCP OAuth token is separate.
- The gateway accepts only an 8 MiB bounded body, at most five uploads per minute per user, and forwards it over its private VPC binding with a fresh signed context. It strips browser cookies, authorization and CSRF headers before forwarding.
- The core accepts only CSV or XLSX, checks extension and content structure, validates the digest, rejects macro/external-link/embedded XLSX parts, and limits parsed data to 10,000 rows and 100 columns. Source file, sheet, row and content hash are retained for lineage.
- Original file bytes are not saved. Parsed rows and the manifest exist only in the Python process memory, isolated by tenant **and Google subject**. Access expires after 24 hours; expired RAM entries are purged on a later ingestion or explicit admin cleanup, or lost on process restart. Another user in the same tenant cannot see them. There is no automatic promotion to the public evidence graph and no training or cross-customer reuse.
- A verified hash proves the uploaded bytes did not change between browser and core; it does **not** prove that a company's original export is authentic, complete or current. Operational briefs still require human review and may return `Needs Evidence`.
- The current pilot runs on one owner's computer. A restart loses RAM datasets; it is not continuously available. It does not provide malware scanning, encrypted persistent storage, corporate DLP, data-residency controls or a validated pharma GxP workflow. Do not present it as production-ready for regulated company files.

The browser upload is intentionally outside the MCP protocol because a remote Claude connector cannot automatically transmit an attachment through the MCP tools. It adds a controlled handoff, not hidden access to Claude's files.
