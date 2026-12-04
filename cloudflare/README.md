# Cloudflare deployment: private MCP without a public anonymous endpoint

For the current zero-cost, no-domain portfolio pilot, use
[the private Workers VPC guide](../docs/cloudflare-free-private-pilot.md).
The hostname-and-Access-service-token architecture below remains an
alternative for a later deployment with a Cloudflare-managed domain.

## The recommended shape

Use two layers, not a single exposed Python process:

```text
ChatGPT / Claude.ai / Claude Code
           │ OAuth 2.1 MCP discovery
           ▼
  mcp.example.com  Cloudflare Worker OAuth gateway
           │ service token, narrow allowlist
           ▼
 core-mcp.example.com  Cloudflare Access + Tunnel
           │ private Docker network
           ▼
 Operations Intelligence Python MCP core
```

The outer endpoint owns user identity, OAuth/OIDC, scopes, rate limits and user allowlists. The inner endpoint contains the Python decision kernels and is reachable only through Cloudflare Access / a service token. This keeps a client-facing MCP session separate from the core service and prevents a direct anonymous route to the core.

Cloudflare's official [`workers-oauth-provider`](https://github.com/cloudflare/workers-oauth-provider) supports OAuth 2.1 and protected-resource discovery for remote MCP endpoints. Its own documentation is the implementation reference for the Worker gateway. A Cloudflare Access service token is appropriate only between the Worker and core service; it is not the user-facing OAuth flow for ChatGPT or Claude.ai.

## Fastest safe pilot: Claude Code / Codex / internal users

1. Run the Python server on Streamable HTTP using the compose sample below.
2. Create a named Cloudflare Tunnel and route `core-mcp.example.com` to the `operations-intelligence-core` service on port `8000`.
3. Put a Cloudflare Access Application in front of `core-mcp.example.com`.
4. Allow only a named email group or identity-provider group. Keep the service-token policy separate from the human policy.
5. Configure the user’s local MCP client with the protected URL only after validating access, audit events and the synthetic-demo test suite.

This is the simplest route for a limited pilot. It does **not** by itself guarantee an interactive remote-connector sign-in flow in ChatGPT or Claude.ai.

## Remote connector for ChatGPT / Claude.ai

For a browser-hosted client, add the Worker OAuth gateway:

1. Implement the Worker using Cloudflare's OAuth provider and Streamable HTTP MCP handler.
2. Validate issuer, audience, expiry, client redirect URI, PKCE, scopes and a user/group allowlist.
3. Use a short-lived Cloudflare Access service token held as a Worker secret to reach the core; never forward a client OAuth token upstream.
4. Apply static Host and Origin allowlists, input-size limits and per-user rate limits.
5. Expose tool scopes separately and assign them through the secret-backed central role policy. The `owner` role grants all supported scopes to explicitly approved emails; narrower roles remain available. The private core filters tool discovery by the signed user's scopes.
6. Test tool discovery and consent in the intended ChatGPT/Claude product before inviting users.

Cloudflare's MCP security guide explicitly warns that an MCP proxy to another OAuth provider needs a proper consent flow. Do not replace this with a password page, shared bearer token or a manually entered `tenant_id`.

## Implemented gateway and setup instructions

The concrete OAuth 2.1 Worker is in [`gateway`](gateway). It implements Access
OIDC login, explicit consent, PKCE, a secret-held email-to-tenant allowlist,
short-lived HMAC gateway context and an Access service-token hop to the core.
For the full deployment sequence, use
[the Cloudflare remote setup guide](../docs/cloudflare-remote-setup.md).

## Files in this folder

- [`docker-compose.example.yml`](docker-compose.example.yml): core process and optional Tunnel sidecar.
- [`cloudflared.example.yml`](cloudflared.example.yml): named-tunnel ingress alternative.
- [`gateway`](gateway): OAuth 2.1 Worker source and no-secret configuration template.
- [`.env.example`](.env.example): core/Tunnel variables without secrets.

Copy samples outside the repository before adding real domain names, tunnel tokens, service-token secrets, email addresses or account IDs.

## Configuration checklist

### Core container

- `OPERATIONS_BRAIN_ENV=production`
- `MCP_TRANSPORT=streamable-http`
- `MCP_AUTH_MODE=cloudflare_oauth_gateway`
- a non-demo graph path (the repo ships an empty public-only graph for a safe first boot)
- durable graph/evidence/audit volume outside the image
- `OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED=false` at launch

### Cloudflare Access on the inner endpoint

- one policy for named users/groups;
- one separate policy for the Worker service token;
- no bypass policy;
- device/MFA requirements if the selected identity provider supports them;
- logs retained according to the operating policy.

### Worker gateway on the outer endpoint

- OAuth 2.1 with PKCE and MCP protected-resource metadata;
- an allowed-client / redirect-URI policy;
- tool scopes mapped to server-side capability checks;
- rate limits, abuse detection and audit correlation ID;
- no storage of prompts, raw customer inputs or OAuth tokens in the evidence graph.

## What cannot be completed without the account owner

Deployment needs the Cloudflare account, a domain or workers.dev choice, an identity-provider decision, the list of pilot users/groups and secret creation. Those are material access decisions, so this repository prepares the deployment but intentionally does not create a Tunnel, worker, DNS record or OAuth client without them.
