import type { OAuthHelpers } from "@cloudflare/workers-oauth-provider";

export const SUPPORTED_SCOPES = [
  "evidence.read",
  "scenario.run",
  "evidence.stage",
  "evidence.promote",
  "workspace.ingest",
  "workspace.read",
  "admin",
] as const;

export type SupportedScope = (typeof SUPPORTED_SCOPES)[number];
export type AuthorizationRole = "reader" | "operator" | "curator" | "owner" | "legacy";

export interface Env {
  OAUTH_KV: KVNamespace;
  MCP_RATE_LIMIT: RateLimit;
  UPLOAD_RATE_LIMIT: RateLimit;
  OAUTH_PROVIDER: OAuthHelpers;
  ACCESS_CLIENT_ID: string;
  ACCESS_CLIENT_SECRET: string;
  ACCESS_AUTHORIZATION_URL: string;
  ACCESS_TOKEN_URL: string;
  ACCESS_JWKS_URL: string;
  ACCESS_ISSUER: string;
  OAUTH_STATE_SIGNING_SECRET: string;
  GATEWAY_CORE_SHARED_SECRET: string;
  CORE_TRANSPORT: "vpc" | "access";
  CORE_ORIGIN: string;
  VPC_CORE?: Fetcher;
  CORE_ACCESS_CLIENT_ID?: string;
  CORE_ACCESS_CLIENT_SECRET?: string;
  AUTHZ_POLICY_JSON: string;
}

export interface GatewayAuthProps {
  userId: string;
  email: string;
  name: string;
  tenantId: string;
  scopes: SupportedScope[];
}

export interface UserGrant {
  tenant_id: string;
  role: AuthorizationRole;
  scopes: SupportedScope[];
}

export interface AuthorizationPolicy {
  users: Record<string, UserGrant>;
}
