# Private pilot without a domain or paid plan

Status as of 23-09-2026: **the private MCP is deployed, healthy and connected to Claude for the initial read/scenario test**. The synthetic query inside Claude passed. The OAuth `owner` identity and the 37 tools available in the core have been tested with signed identities and in CI, but a renewed `owner` token with the full list has not yet been confirmed inside Claude. The product connection is therefore proven; the permission update for that specific session is still pending.

## What changes compared with the domain-based design

```text
Claude Free (un conector personalizado)
  → Worker público *.workers.dev: servidor OAuth 2.1, PKCE, allowlist y rate limit
  → Google OIDC solo para autenticar una dirección verificada
  → binding Workers VPC a un único servicio/puerto
  → Tunnel dedicado (sin hostname público)
  → Python MCP en Docker, publicado solo en 127.0.0.1:8800
```

No `mcp.tudominio.com`, `core-mcp.tudominio.com`, public Tunnel route or Cloudflare Zero Trust/Access is needed. The core **does** still require a signed HMAC context for every MCP request. Do not use Quick Tunnels: their URLs change and they do not support SSE.

Cloudflare offered Zero Trust Free, but signing up required entering a card and authorizing possible overage charges. Because of the instruction not to pay, it **was not activated**. Sign-in uses an external Google OAuth app in testing mode; it requests only identity (`openid email profile`), not access to Gmail or Drive. The verified address must appear both among the Google test users and in the Worker's private allowlist.

This mode is suitable for a portfolio/small pilot: the computer and Docker must stay on, the tunnel must be connected, and Workers VPC is free only **during the beta**. Cloudflare Workers Free and KV have daily limits. Claude Free allows one custom MCP connector, with its own usage limits. None of these conditions amounts to guaranteed enterprise availability.

## Resources for this deployment

- Target Cloudflare account: ID `50967ceaa27626e345233ea952b140a1`; the Wrangler session for this account is isolated in `work/wrangler-gmail-config`, without replacing the session of another account.
- OAuth Worker: `operations-intelligence-mcp-gateway` at `https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev`; last verified version `8584822a-52dd-4567-b090-e5ffcfc23410`.
- Dedicated Tunnel: `operations-intelligence-core`; do not reuse tunnels from other projects.
- VPC Service: `operations-intelligence-mcp-core`, pinned to `127.0.0.1:8800` on the tunnel host.
- Docker: deployed image `operations-intelligence-core:7bac2501f616`, container `operations-intelligence-core`, volume `operations-intelligence-runtime`. The immediately previous container is kept stopped as `operations-intelligence-core-previous-20260923-081433` for rollback. The pre-release public copy is kept under the Git-ignored `work/release-backups/`, with verified manifest and hashes.
- Google Cloud project: `operations-intelligence-mcp`, external OAuth app in testing mode, web client with exact callback `https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev/callback`.
- The Worker limits the first pilot to 60 MCP requests per minute per authenticated user and to 512 KiB per request body. The row tool additionally applies a limit of 256 KiB and 500 rows.
- The gateway advertises seven permissions. The private `AUTHZ_POLICY_JSON` policy assigns a role and a tenant to each approved email address. The `owner` role includes `evidence.read`, `scenario.run`, `evidence.stage`, `evidence.promote`, `workspace.ingest`, `workspace.read` and `admin`. A more limited role sees and runs only its own tools. This policy is not stored in Git.
- MCP access tokens expire after 15 minutes and refresh tokens after 24 hours. Every request rechecks the allowlist: removing a user also blocks their previously issued tokens.

**Important:** always verify that the browser and Wrangler are on the *same Cloudflare account*. `wrangler whoami` shows the target account; `wrangler.jsonc` pins the `account_id` to prevent accidental deployments to another account. This machine has two Wrangler sessions and two historical deployments with the same name: never run administration commands without setting `XDG_CONFIG_HOME` for the Gmail account.

## Verification and use in Claude

1. On the first deployment, `python scripts/smoke_remote_oauth.py https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev` was run: Google sign-in, the PKCE exchange, evidence reading, scenario calculation and denial of an administration tool for a limited token all passed.
2. CI for commit `7bac2501f616` and the local check passed 136 unit tests, the gateway checks and 42 synthetic evaluation cases (13 planner, 26 operational and 3 public evidence). The signed smoke test of the core checked 23 tools with a limited token and 37 with all permissions; the gateway passed its 21 tests and the type check. The release was controlled, with a verified prior copy and the previous container retained. `/mcp` without a token returned 401 remotely. `OperationsIntelligenceLocalHealth` checks every 30 minutes the HTTPS health, the MCP core with signature and synthetic calculation, the tunnel, the loopback port policy and aggregate sizes of the runtime/backups. Its recent checks are healthy and Task Scheduler records 0 results. It does not read dataset contents or send notifications. The Worker did not change in this release. Claude's OAuth authorization still has to be renewed and the 37 tools confirmed there; the core smoke test does not prove that remote session.
3. The connector was added in Claude: **Customize → Connectors → Add custom connector**, name `Operations Intelligence MCP`, URL:

   ```text
   https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev/mcp
   ```

   **Iniciar sesión ahora** (sign in now) and **Registrar automáticamente** (register automatically) were selected. The first connection received only `evidence.read` and `scenario.run`. The updated gateway advertises seven scopes and the private policy assigns `owner` exclusively to `user-bd214d@example.com`. The current core publishes 37 tools for `owner`, including `analyze_po_inventory_exposure`, `compile_daily_operations_brief` and `assess_stockout_exposure`. The gateway rechecks permissions on every call. **Seeing names does not prove that the old token has the new scopes**: reconnect/renew OAuth and run `python scripts/smoke_remote_oauth.py https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev --owner` to verify it. An old token remains limited. Claude's consent has not been expanded in this deployment.
4. The synthetic query `2 unidades × 10 EUR` (2 units × 10 EUR) was repeated inside Claude with single-run permission. Claude showed `purchase = 20 EUR`, `unit_landed_cost = 10 EUR`, `purchase_basis = unit_price`, `missing_inputs = [freight, duty]` and `cost_scope = provided_components_only`. It correctly explained that the 20 EUR is **only the known purchase cost, not a final quote**.

The test conversation is in [Claude](https://claude.ai/chat/0f6c54b7-8695-4ae0-bba7-9f6018616877). It contains no company data; only synthetic numbers. A single run was permitted for the specific calculation. **Security warning:** in the current panel, Claude shows several write tools, including deletion and promotion, as «Permitir siempre» (Always allow). Server authorization still requires scope/role and promotion requires a human note, but MCP annotations do not force an approval in Claude. Set those tools to «Requiere aprobación» (Needs approval) before using them with non-synthetic data. Import by local path is hidden in remote Claude: it cannot read files from the computer over the Internet. The remote channel for complete files is still pending; the `ingest_workspace_rows` tool allows only tabular samples pasted into the conversation, with limits of 500 rows and 256 KiB, isolated per user and company in ephemeral memory. The response marks those rows as unverified and requires checking them against the original file before deciding. The chat platform may retain the conversation content under its own policies, independently of this ephemeral storage.

## Adding another email address later

When the owner provides another email address, the administrator must:

1. Add **that exact email address** to the test users of the `operations-intelligence-mcp` app in Google Auth Platform; do not publish the app or open access to the `gmail.com` domain.
2. Update the Worker's `AUTHZ_POLICY_JSON` secret, preserving existing users and adding the new email address with its `tenant_id` and the approved role. Under the owner's current decision, newly authorized email addresses will receive `owner` unless another role is specified. The policy is modified without changing code or the repository.
3. Test that the new user works, that an unrelated email address is still denied and that no tenant can read another's data.

Do not disclose or version the full value of the secret. To revoke someone, remove them from both layers. The Worker allowlist is checked on **every request**, so old tokens become unusable; even so, revoking the session in the client and waiting for the tokens to expire is a good additional measure.

The gateway roles are `reader` (evidence), `operator` (operations and workspace), `curator` (research and public review) and `owner` (all permissions). The previous mode with a list of scopes per user is accepted only to migrate the current policy. An email address from another company needs its own `tenant_id`; sharing `portfolio` amounts to sharing that private space.

## Local operation

The core has only a loopback port on the host; an unsigned MCP request to `http://127.0.0.1:8800/mcp` must return 401. Docker restarts the container with `unless-stopped` **when Docker Desktop is open**. On this machine, Docker Desktop auto-start is disabled; after restarting Windows it will have to be opened manually, unless the owner decides to enable that option. The tunnel runs from the Windows task **Operations Intelligence MCP Tunnel**, configured to start when this user logs on and to restart if it fails. The computer and Docker Desktop must be on. To check the status:

The local task `OperationsIntelligenceCoreUpdate` checks GitHub and CI at 08:30 and 18:30. It only automatically syncs and deploys existing calculation/decision changes that pass the gate described in [release-and-refresh.md](release-and-refresh.md). Changes to security, authentication, infrastructure, dependencies and exposure of new tools require manual review and deployment. The task has already completed a real test: it waited for CI on the exact commit and published `baa8deac8b10`, with exit code 0, verified copy, permission smoke test and previous container retained. Its status is stored in `work/auto-release-status.json`, outside Git.

```powershell
Get-ScheduledTask -TaskName 'Operations Intelligence MCP Tunnel' | Select-Object TaskName, State
```

If the task is not available, the tunnel can be started manually. In PowerShell, from the repository root:

```powershell
$env:XDG_CONFIG_HOME = '<home>\Documents\Codex\2026-09-22\referenced-chatgpt-conversation-this-is-an\work\wrangler-gmail-config'
& '.\cloudflare\gateway\node_modules\.bin\wrangler.cmd' tunnel run e18c85fa-015d-4e14-9dbf-0308a4b2342e
```

With the same environment variable, the tunnel status can be inspected. The task depends on a logged-on session; do **not** assume the MCP will remain available after the computer is shut down or before logging on:

```powershell
& '.\cloudflare\gateway\node_modules\.bin\wrangler.cmd' tunnel info e18c85fa-015d-4e14-9dbf-0308a4b2342e
```

Do not display secrets with `docker inspect`, do not publish port 8800 on `0.0.0.0` and do not run tools that write to company systems.

## Migration from the old account

The previous tunnel process was stopped and **only** the Worker `operations-intelligence-mcp-gateway` was deleted from the Cloudflare account `alvaro@example.com`. Its old URL `operations-intelligence-mcp-gateway.eschooling-edge.workers.dev` returns 404; the new one returns 200 on `/healthz`. The Worker code remains in Git and could be redeployed, but the configuration and secrets of that deleted Worker are not recovered automatically. Other old resources (KV, VPC Service and tunnel) remain in the previous account, with no active Worker; unrelated services such as `eschooling-live` were not touched.

Sources: [Workers VPC](https://developers.cloudflare.com/workers-vpc/), [VPC pricing during beta](https://developers.cloudflare.com/workers-vpc/reference/pricing/), [Workers Free](https://developers.cloudflare.com/workers/platform/pricing/), [Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect), [Claude custom connectors](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).
