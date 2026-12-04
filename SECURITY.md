# Security policy

## Scope

The connector is designed as a read-only decision-support service over public evidence. It must not be deployed as an anonymous public web service.

## Before remote deployment

- place the MCP endpoint behind OAuth/OIDC or an equivalent zero-trust gateway;
- validate issuer, audience, expiry, scopes and group membership;
- bind the authenticated identity to the access policy outside the model prompt;
- use HTTPS and Streamable HTTP;
- keep production data and audit logs outside the source repository;
- disable demo data and require an explicit evidence-store path;
- rate-limit public-source calls and honour each provider's terms;
- treat all retrieved content as untrusted input and defend against prompt injection;
- keep all write actions disabled until a separate review approves them.

## Reporting

Do not include credentials, personal data or private customer content in a public issue. Contact the repository owner privately with reproduction steps, impact and the affected commit.

