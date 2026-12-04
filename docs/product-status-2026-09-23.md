# Product status — September 23, 2026

This snapshot is the reference context for future research and presentations. Infrastructure facts were verified on September 23, 2026; limits marked as historical come from the last operational review indicated.

## Verdict

Operations Intelligence is a **private MCP prototype usable for synthetic demos**. The gateway and core are live and pass technical checks. It is not a company pilot, it is not connected to corporate data, and it does not yet have any measured operational impact or return.

The promise that can be defended is specific: it helps structure some supply chain tasks, apply deterministic calculations, surface assumptions or missing information, and prepare a reviewable result. The operations specialist retains judgment and decision-making authority.

## Code and service verification

| Item | Verified status |
|---|---|
| Reviewed codebase | Before preparing this landing page and updating these documents, `main` was clean and aligned with `origin/main` at `2ea8acbe664b95c8ff7730b4708d72c3ec619b42`. That SHA is the audited baseline, not the commit for these artifacts. |
| CI | GitHub Actions `test` passed for the baseline `2ea8acbe664b95c8ff7730b4708d72c3ec619b42` (run `35838665996`), the landing/status change `e6637d01b6d476c3c613ac50636c881bc3ac8129` (run `35855769723`), and the documentation fix `673aa19259c43b1f764920c796f8e7168f63d245` (run `35855957422`; Python 3.11/3.12 and gateway, all green). |
| Remote core | Container `operations-intelligence-core:adb928530dec`, image SHA `adb928530decaa59df9b25f1d03b46389eda97bb`; exposed on loopback `127.0.0.1:8800`, behind the tunnel. The latest repo maintenance commit has not been rebuilt in the core; it did not include operational logic changes authorized for automatic deployment. |
| Health | Local report at 11:06 CEST: `overall=healthy`; core, tunnel, gateway, anonymous denial, update, and synthetic MCP calculation passed. |
| Public gateway | Subsequent HTTPS check: `/healthz` returned 200 and an anonymous request to `/mcp` returned 401. |
| Public landing page | Deployed at `https://operations-intelligence.vaqueroserantes5.workers.dev` in the same Cloudflare account as the gateway. At 11:55 UTC the root HTML returned 200 (34,082 bytes); `wrangler.jsonc` and the auxiliary cache are not served (404). The gateway continued to return health 200 and anonymous MCP 401. |
| MCP test | A signed session for the owner role ran a synthetic cost example and showed 37 tools in the server catalog for that role. |
| Claude web | The connector was provisioned and tested previously, but the owner role's full catalog in the current conversation **is not confirmed**. Claude had previously shown 23 tools under the limited permission. `get_connection_status` must verify the current permissions/count; if the limited token persists, reconnecting is required, not just refreshing the list. |

Checks run for the changes in this delivery, before the push: 150 Python unit tests; synthetic evaluation 42/42 (13 planner, 26 operations, and 3 public evidence); gateway tests 21/21; TypeScript check passed; local preview of the landing page HTTP 200, 8 valid internal anchors, and no scripts, forms, or external assets. This verifies the repository, not operational impact or the public deployment.

The core's tool count does not mean that all of them appear in Claude or that all are authorized in a given session. Promotion, upload, mapping, save, and delete actions must retain explicit approvals in the client.

## Data and evidence

- The local health report at 11:06 CEST found **0 private workspace files and 0 bytes** in the runtime. There is no connection to any company's ERP, WMS, TMS, SharePoint, or database.
- The running core's database was queried in read-only mode: **graph revision 0, 0 nodes and 0 edges; 1 pending evidence candidate and 1 claim in the store**. There is no global public corpus ready for analysis.
- Research mode draws on the server's bounded public sources and can receive captures that Claude explicitly sends from its own web search. The MCP does not see Claude's results automatically, does not crawl arbitrary URLs, and does not by itself verify the citations it receives.
- All candidate evidence awaits human review. Private data, customer attachments, and conversational text are not promoted to the public graph.
- The pilot's private upload accepts bounded CSV/XLSX files; the original bytes are not saved, and the rows live in memory with an expiry of up to 24 hours, isolated by identity. Restarting the core loses the session. It is not a corporate vault.
- The health check did not read any business content and confirmed that there were no private files. Authenticated remote upload of a real CSV/XLSX still needs an end-to-end acceptance test with synthetic data before the flow can be considered validated.

## Existing MVP capabilities

1. **Cost and sourcing:** landed cost from supplied components, sensitivity analysis, and scenario comparison. Omitted costs remain unknown; the result is not a final quote.
2. **Inventory and orders:** reorder point rules, ABC-XYZ, PO prioritization, historical stockout exposure, and PO/stock matching by SKU, with explicit assumptions and `Needs Evidence` when the sample is insufficient.
3. **Daily PO/stock/3PL brief:** follow-up queue with denominators, source row, exceptions, and suggested owner, for human review.
4. **Shipments:** overdue commitments, communicated ETA, customs, temperature signals, and tracking, without predicting ETA or making decisions on behalf of QA.
5. **3PL:** indicators and incident triage; it does not automatically determine causality or replace an SLA.
6. **Forecast diagnostics:** compares a frozen pre-period forecast with observed data and presents error/bias. It does not train a forecasting model, estimate service levels, or demonstrate savings.
7. **Public evidence:** adapters and explicit citation capture with versioning and human review; the production graph remains empty as of the check date.
8. **Interfaces:** private remote MCP for Claude and local MCP for Claude Code with expressly authorized folders. There is an offline demo dashboard with synthetic data at `dashboard/index.html`; it is not a web dashboard connected to the service.

Business file flows require authorized data, valid permission, confirmed mapping, and specialist review. The MVP tools are read-only with respect to business systems; the core does not create orders, modify stock, or contact suppliers.

## Separation and limits

```text
Evidencia pública (SQLite local, candidata → revisión humana → grafo público)
Contexto de sesión (efímero y aislado por usuario/tenant)
Datos operativos de empresa (área privada separada, nunca fuente del grafo global)
```

- The Python core remains on the owner's computer, behind Cloudflare Tunnel; it is not an enterprise-grade, always-available service.
- The MCP interface is not a landing page or a user-facing web application. HTTPS file upload is a separate flow.
- There is no operational evaluation of 30–50 cases reviewed by specialists, nor any measurement of accuracy, time saved, financial impact, or adoption.
- For pharma, it does not replace GDP/QA, batch release, interpretation of temperature excursions, or regulatory decisions.
- Corporate use will require written approval, access limits, a security and privacy assessment, a retention/deletion process, fully tested recovery, and a shadow-mode trial.

## Public landing page

`site/index.html` is a **static informational** page, independent of the MCP. It is published as Cloudflare Workers Static Assets at `https://operations-intelligence.vaqueroserantes5.workers.dev`, using the gateway's Cloudflare account. The isolated configuration is `cloudflare/site/wrangler.jsonc`; it declares no Worker code, bindings, KV, database, or paid services. The deployed content contains only the landing page, not Wrangler's auxiliary files. It does not collect data, has no analytics, and does not give access to the connector. It must not link to secrets, user data, or internal documentation, or claim that the graph or the ROI has been validated.

The deployment was performed from the isolated Wrangler profile of `user-bd214d@example.com`; the script `scripts/deploy_product_landing.ps1` verifies the account ID before republishing. It uses the free `workers.dev` URL, with no purchased domain and no Pages Functions, D1, R2, or dynamic logic. Cloudflare documents that requests to static assets are free and unlimited and that it recommends Workers for new projects; [Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/), [asset limitations](https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/), [static assets guide](https://developers.cloudflare.com/workers/static-assets/), and [Cloudflare Pages guidance](https://developers.cloudflare.com/pages/).

## Next work status

1. Confirm the effective catalog and permissions in Claude; reauthorize if it still shows limited access.
2. Maintain and update the landing page from its isolated folder; the deployment script checks the Cloudflare account and publishes only the static assets.
3. Complete XLSX/CSV upload acceptance with a synthetic sample and validate lineage, isolation, expiry, and restart.
4. Prepare and review 30–50 evaluation cases with Operations; establish a manual baseline and formulas for time, prioritization quality, and traceability.
5. Expand public sources and candidates with reviewed licenses/terms; do not automate promotion.
6. Complete the connected dashboard and a stable corporate deployment only after evidence from the pilot.

## Useful documentation for subsequent research

- `README.md` and `docs/product-vision.md`
- `docs/what-is-missing.md` and `docs/research-and-roadmap.md`
- `docs/state-of-the-art-2026.md`
- `docs/production-architecture.md` and `docs/decision-compiler.md`
- `docs/security-review-2026-09-23.md`, `docs/connector-security.md`, `docs/claude-connection.md`, and `docs/private-upload.md`
- `docs/daily-operations-brief.md`, `docs/shipment-exception-triage.md`, and `docs/demand-plan-diagnostics.md`
- Current code in `src/operations_brain/` and tests/evaluations before claiming that a feature is implemented or verified.
- `docs/independent-research-prompt-2026-09-23.md` contains a reusable instruction for a deep research conversation with web browsing.
