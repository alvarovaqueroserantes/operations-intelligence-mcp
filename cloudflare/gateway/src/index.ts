import { OAuthProvider } from "@cloudflare/workers-oauth-provider";

import { handleAuthorizationRequest } from "./auth";
import { CoreMcpProxy } from "./core-proxy";
import { SUPPORTED_SCOPES } from "./types";
import type { Env } from "./types";

/**
 * The Worker is the public OAuth 2.1 resource server. It issues the MCP token,
 * maps the authenticated user to a tenant server-side, and sends only an HMAC
 * signed short-lived context to the private Python core.
 */
export default new OAuthProvider<Env>({
  apiRoute: "/mcp",
  apiHandler: CoreMcpProxy,
  authorizeEndpoint: "/authorize",
  tokenEndpoint: "/oauth/token",
  clientRegistrationEndpoint: "/oauth/register",
  clientIdMetadataDocumentEnabled: true,
  defaultHandler: { fetch: handleAuthorizationRequest },
  scopesSupported: [...SUPPORTED_SCOPES],
  accessTokenTTL: 900,
  refreshTokenTTL: 86400,
});
