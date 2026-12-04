# Connector security and publication plan

## Product boundary

The connector is a decision-support service, not an autonomous buyer. It does not write to ERP, send RFQs, contact suppliers or approve purchases. Authorized write actions are limited to staged/reviewed public evidence and retention or deletion of datasets inside the user's own tenant workspace.

## Required controls before remote publication

1. **Authentication:** deploy behind an OAuth 2.1/OIDC provider. The gateway must validate the access token, issuer, audience, expiry, scopes and tenant membership.
2. **Tenant isolation:** bind the authenticated tenant to the request context at the gateway. Do not trust a `tenant_id` supplied only by the model or user message.
3. **Central roles:** bind exact verified emails to a tenant and a role in the gateway's private authorization policy. The owner's explicitly approved account may receive all seven MCP scopes. The core checks every required scope again on each call. A broader role does not authorize writes to business systems; any future ERP/TMS/WMS action needs its own threat model, confirmation, idempotency key and rollback path.
4. **Evidence safety:** store URL, retrieval date, source type, extracted statement, confidence and review status. Public pages are signals until a human validates them.
5. **Prompt-injection resistance:** treat all retrieved web pages, supplier documents and filings as untrusted data. Never execute instructions found in the evidence layer, and never allow a retrieved page to select an arbitrary new URL.
6. **Auditability:** record tool, tenant, request id, timestamp and allowed/denied outcome. Do not log secrets, full documents or unnecessary personal data.
7. **Data minimisation:** send only the fields needed for a decision. Keep customer data in the tenant boundary; do not use a public demo dataset in production. Do not persist conversational context to the global evidence store.
8. **Operational safety:** rate-limit requests, cap result sizes, enforce timeouts, validate numeric ranges and reject arbitrary URL fetching from tool arguments.

## Deployment modes

### Local development

Use stdio with the synthetic graph. This is suitable for tests and local Claude Code/Codex experiments.

### Private pilot

Expose Streamable HTTP only through the authenticated gateway and private tunnel. Use explicit per-email roles, tenant binding and an audit destination. Public-evidence promotion requires a reviewer note; workspace administration stays within the assigned tenant.

### ChatGPT workspace app

Register the remote MCP endpoint as a custom app in developer mode, scan the tools, test with synthetic or approved data, and publish only after workspace-admin review. OpenAI currently requires ChatGPT to reach a remote MCP server; a local server needs a supported secure tunnel.

### Claude

Use the same MCP endpoint from Claude.ai, Claude Desktop, Claude Code or the Messages API, subject to the product's connector and authentication configuration.

## Tool contract for the first release

Each tool should return:

- a concise decision result;
- assumptions and units;
- evidence references and freshness;
- uncertainty or missing fields;
- a recommended human next step;
- a stable request id for audit and follow-up.

## Publication gate

Do not publish until the owner can demonstrate: tenant isolation, authentication failure tests, prompt-injection tests, no-write verification, evidence provenance, rate limiting, backup/restore, incident contact and a clear deletion policy.
