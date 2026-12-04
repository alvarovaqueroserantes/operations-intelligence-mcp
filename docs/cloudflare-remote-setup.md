# Publishing Operations Intelligence as a private Claude connector

> **Note (2026-09-23):** this procedure describes an alternative installation with a domain and Cloudflare Access. The active no-cost pilot uses `workers.dev`, Google OAuth and a private VPC link to the core. To use it today, see [connecting to Claude](claude-connection.md), [private file upload](private-upload.md) and [release policy](release-and-refresh.md). Do not apply the Access/service OIDC steps here to the active pilot.

This is the simple and secure path for the current MCP. The Python core remains
private; Cloudflare provides HTTPS, OAuth and access control.

```text
Claude / Claude Code → OAuth 2.1 + PKCE → Worker HTTPS
                                              │ contexto HMAC corto + token de servicio
                                              ▼
                                    Access + Tunnel → Python MCP core privado
```

The first pilot grants only `evidence.read` and `scenario.run`. No
`trycloudflare.com` quick tunnel is used, the Python port is not published, and
no tunnel from another application is reused.

## 0. Prerequisite decisions

You need an active domain zone in Cloudflare to publish the core through
Tunnel. Write down these values, replacing the examples:

| Item | Example |
|---|---|
| Cloudflare domain | `tudominio.com` |
| Private core host | `core-mcp.tudominio.com` |
| Initial tenant | `portfolio` |
| Name of the new tunnel | `operations-intelligence-core` |

The Worker can initially use a `workers.dev` URL; the custom subdomain
`mcp.tudominio.com` is optional and is added once everything works.

## 1. Create Cloudflare Zero Trust

1. Go to the [Cloudflare Dashboard](https://dash.cloudflare.com/) and open
   **Zero Trust**.
2. If this is your first time, create the organization. Choose a stable name, for
   example `operations-intelligence`.
3. Under **Settings → Authentication → Login methods**, enable **One-time PIN**.
   This is enough for a pilot: only authorized email addresses receive the access
   code. Later you can use Google Workspace or Microsoft Entra.

Result: you can access `one.dash.cloudflare.com` and one login method is
enabled.

## 2. Protect the internal core first

Do this before creating the tunnel route.

1. Go to **Access controls → Service credentials → Service Tokens**.
2. Create a token named `operations-intelligence-gateway-to-core` with a duration
   of 90 days.
3. Save the `Client ID` and `Client Secret` in a secrets manager. The secret is
   shown only once: do not send it over chat or add it to Git.
4. Go to **Access controls → Applications → Create new application →
   Self-hosted and private**.
5. Name: `Operations Intelligence Core`.
6. Hostname: `core-mcp.tudominio.com`.
7. Create a single policy:

   | Field | Value |
   |---|---|
   | Action | `Service Auth` |
   | Include | `operations-intelligence-gateway-to-core` |
   | 401 for unauthenticated service requests | enabled |

8. Do not create `Allow everyone`, `Bypass` or a human policy for this app.

Result: the internal host requires the service token even if someone knows the
URL.

## 3. Prepare the Docker core

From the repository root, open PowerShell and create a local secrets file that
Git ignores:

```powershell
Copy-Item cloudflare/.env.example cloudflare/.env
```

Generate a random HMAC secret; save it as
`operations-intelligence/gateway-core`. This value must be identical in the core
and the Worker:

```powershell
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$gatewaySecret = [Convert]::ToHexString($bytes).ToLowerInvariant()
```

Edit `cloudflare/.env` and fill in the following for now:

```text
OPERATIONS_BRAIN_ALLOWED_TENANTS=portfolio
MCP_GATEWAY_SHARED_SECRET=<valor de $gatewaySecret>
```

Verify the production core locally before exposing it:

```powershell
python scripts/test_remote_core_gateway.py
```

It must finish with `direct access rejected; signed context accepted`.

## 4. Create a dedicated Tunnel

1. In the Dashboard, open **Networking → Tunnels → Create Tunnel**.
2. Name: `operations-intelligence-core`.
3. Choose the **Docker** environment and copy the token Cloudflare provides.
4. Save it only in `cloudflare/.env`:

   ```text
   CLOUDFLARE_TUNNEL_TOKEN=<token-del-tunel>
   ```

5. In that Tunnel, open **Routes → Add route → Published application**.
6. Hostname: `core-mcp.tudominio.com`.
7. Service URL: `http://operations-intelligence-core:8000`.

Do not use `localhost:8000`: the tunnel will run as a sibling container and must
use the Docker service name.

8. Start the core and the tunnel:

   ```powershell
   docker compose -f cloudflare/docker-compose.example.yml --env-file cloudflare/.env up -d --build
   docker compose -f cloudflare/docker-compose.example.yml --env-file cloudflare/.env ps
   ```

9. Wait until the tunnel is **Healthy**.
10. Check that direct access is blocked:

    ```powershell
    curl.exe -i https://core-mcp.tudominio.com/mcp
    ```

It must be a `401` from Cloudflare Access. That is the correct signal: the core
remains private.

## 5. Create the KV and deploy the OAuth Worker

The gateway is already in `cloudflare/gateway`. From that folder:

```powershell
cd cloudflare/gateway
npm ci
npx wrangler kv namespace create operations-intelligence-oauth
```

The last command returns an `id`. Copy that value into
`cloudflare/gateway/wrangler.jsonc`, replacing
`REPLACE_WITH_OAUTH_KV_NAMESPACE_ID`.

Deploy the Worker:

```powershell
npx wrangler deploy
```

Write down the URL it returns, for example:

```text
https://operations-intelligence-mcp-gateway.<tu-subdominio>.workers.dev
```

This HTTPS URL is valid for Claude. It will not have any users until the next
step, but it does not expose the core or any data.

## 6. Create the Access OIDC application for Claude

1. Go to **Access controls → Applications → Create new application → SaaS
   application**.
2. Enter `Operations Intelligence MCP` as a custom application.
3. Select **OIDC**.
4. Select the `openid`, `email` and `profile` scopes.
5. Under **Redirect URLs**, add exactly:

   ```text
   https://operations-intelligence-mcp-gateway.<tu-subdominio>.workers.dev/callback
   ```

6. Enable PKCE if it appears as an option.
7. Add an `Allow` policy for **a single pilot email address**.
8. Save the application and copy: `Client ID`, `Client secret`,
   `Authorization endpoint`, `Token endpoint`, `Key endpoint / JWKS` and
   `Issuer`.

Do not make up the URLs: copy them from the dashboard of this same OIDC
application.

## 7. Load secrets into the Worker

In `cloudflare/gateway`, run these one by one. Wrangler prompts for each value
interactively and does not write it to the repository:

```powershell
npx wrangler secret put ACCESS_CLIENT_ID
npx wrangler secret put ACCESS_CLIENT_SECRET
npx wrangler secret put ACCESS_AUTHORIZATION_URL
npx wrangler secret put ACCESS_TOKEN_URL
npx wrangler secret put ACCESS_JWKS_URL
npx wrangler secret put ACCESS_ISSUER
npx wrangler secret put OAUTH_STATE_SIGNING_SECRET
npx wrangler secret put GATEWAY_CORE_SHARED_SECRET
npx wrangler secret put CORE_ORIGIN
npx wrangler secret put CORE_ACCESS_CLIENT_ID
npx wrangler secret put CORE_ACCESS_CLIENT_SECRET
npx wrangler secret put AUTHZ_POLICY_JSON
```

Special values:

| Secret | Value |
|---|---|
| `OAUTH_STATE_SIGNING_SECRET` | another random 32-byte secret |
| `GATEWAY_CORE_SHARED_SECRET` | the same `$gatewaySecret` as in `cloudflare/.env` |
| `CORE_ORIGIN` | `https://core-mcp.tudominio.com` |
| `CORE_ACCESS_CLIENT_ID` | Client ID of the service token from step 2 |
| `CORE_ACCESS_CLIENT_SECRET` | Client Secret of the service token from step 2 |
| `AUTHZ_POLICY_JSON` | private user, tenant and scope policy |

For the first user, `AUTHZ_POLICY_JSON` looks like this:

```json
{"users":{"tu-correo@example.com":{"tenant_id":"portfolio","scopes":["evidence.read","scenario.run"]}}}
```

Do not include `workspace.*`, `evidence.stage`, `evidence.promote` or `admin`
yet. The Worker signs the tenant and permissions on every request; Claude cannot
change them from a conversation.

When finished:

```powershell
npx wrangler deploy
npx wrangler secret list
```

## 8. Validate the remote endpoint

Without signing in, this request must discover OAuth and execute nothing:

```powershell
$body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"1.0"}}}'
curl.exe -i -X POST "https://operations-intelligence-mcp-gateway.<tu-subdominio>.workers.dev/mcp" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" --data $body
```

It must respond with `401`, `WWW-Authenticate` and OAuth metadata. That is
correct.

Then open the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```powershell
npx @modelcontextprotocol/inspector@latest
```

Enter the URL ending in `/mcp`, complete the Access login and try
`calculate_landed_cost`. A `workspace.*` call must be denied by scope.

To troubleshoot without copying credentials, prompts or documents:

```powershell
npx wrangler tail operations-intelligence-mcp-gateway
docker compose -f cloudflare/docker-compose.example.yml --env-file cloudflare/.env logs --tail 100 operations-intelligence-core cloudflared
```

## 9. Connect Claude

### Claude web

1. Open **Customize → Connectors → Add custom connector**.
2. Paste:

   ```text
   https://operations-intelligence-mcp-gateway.<tu-subdominio>.workers.dev/mcp
   ```

3. Sign in to Cloudflare Access with the authorized email address and accept the
   consent prompt.
4. Enable the connector in a conversation and try:

   > Usa Operations Intelligence para calcular un landed cost. Muestra las
   > fórmulas, supuestos y evidencia que falta.

### Remote Claude Code

```powershell
claude mcp add --transport http operations-intelligence-remote https://operations-intelligence-mcp-gateway.<tu-subdominio>.workers.dev/mcp
```

Remote mode does not get automatic access to the disk. Keep the local connector
for analyzing only folders that you explicitly authorize.

## 10. Add `mcp.tudominio.com` later (optional)

1. In **Workers & Pages**, open the Worker → **Settings → Domains & Routes**.
2. Add `mcp.tudominio.com`.
3. Add `https://mcp.tudominio.com/callback` to the OIDC app's Redirect URLs.
4. Repeat the Inspector test and switch Claude to `https://mcp.tudominio.com/mcp`.

## Checklist before inviting another person

- direct access to the core returns 401;
- OAuth works with a single allowed email address;
- `evidence.read` and `scenario.run` work;
- `workspace.*`, `admin` and evidence promotion are denied;
- the dedicated tunnel is Healthy;
- there are no secrets in Git, `.env`, `.dev.vars` or conversations;
- you can revoke the user, service token and tunnel from Cloudflare.

Official reference: [Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/get-started/), [Access for SaaS OIDC](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/saas-apps/generic-oidc-saas/) and [MCP OAuth](https://developers.cloudflare.com/cloudflare-one/access-controls/ai-controls/secure-mcp-servers/).
