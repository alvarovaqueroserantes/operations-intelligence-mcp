import { SUPPORTED_SCOPES, type AuthorizationPolicy, type AuthorizationRole, type SupportedScope, type UserGrant } from "./types";

const scopeSet = new Set<string>(SUPPORTED_SCOPES);
const tenantPattern = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/u;
const ROLE_SCOPES: Record<Exclude<AuthorizationRole, "legacy">, readonly SupportedScope[]> = {
  reader: ["evidence.read"],
  operator: ["evidence.read", "scenario.run", "workspace.ingest", "workspace.read"],
  curator: ["evidence.read", "scenario.run", "evidence.stage", "evidence.promote"],
  owner: SUPPORTED_SCOPES,
};

/** Parse a deliberately small, secret-backed email-to-tenant authorization map. */
export function parseAuthorizationPolicy(raw: string): AuthorizationPolicy {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error("AUTHZ_POLICY_JSON must be valid JSON");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("AUTHZ_POLICY_JSON must be an object");
  }
  const users = (parsed as { users?: unknown }).users;
  if (!users || typeof users !== "object" || Array.isArray(users)) {
    throw new Error("AUTHZ_POLICY_JSON must contain a users object");
  }

  const normalized: Record<string, UserGrant> = {};
  for (const [rawEmail, rawGrant] of Object.entries(users)) {
    const email = rawEmail.trim().toLowerCase();
    if (!email.includes("@") || !rawGrant || typeof rawGrant !== "object" || Array.isArray(rawGrant)) {
      throw new Error("Each authorization policy user needs a valid email and grant");
    }
    if (normalized[email]) throw new Error("Authorization policy contains a duplicate email");
    const candidate = rawGrant as { tenant_id?: unknown; role?: unknown; scopes?: unknown };
    if (typeof candidate.tenant_id !== "string" || !tenantPattern.test(candidate.tenant_id)) {
      throw new Error("Each authorization policy tenant_id is invalid");
    }
    if (candidate.role !== undefined) {
      if (candidate.scopes !== undefined || typeof candidate.role !== "string" || !Object.hasOwn(ROLE_SCOPES, candidate.role)) {
        throw new Error("Authorization policy role is invalid or conflicts with legacy scopes");
      }
      const role = candidate.role as Exclude<AuthorizationRole, "legacy">;
      normalized[email] = { tenant_id: candidate.tenant_id, role, scopes: [...ROLE_SCOPES[role]] };
      continue;
    }
    if (!Array.isArray(candidate.scopes) || candidate.scopes.length === 0) {
      throw new Error("Each authorization policy user needs a role or at least one legacy scope");
    }
    const scopes = [...new Set(candidate.scopes.map(String))];
    if (!scopes.every((scope) => scopeSet.has(scope))) {
      throw new Error("Authorization policy contains an unsupported scope");
    }
    normalized[email] = { tenant_id: candidate.tenant_id, role: "legacy", scopes: scopes as SupportedScope[] };
  }
  return { users: normalized };
}

export function resolveUserGrant(policy: AuthorizationPolicy, email: string): UserGrant | null {
  return policy.users[email.trim().toLowerCase()] ?? null;
}

export function grantRequestedScopes(grant: UserGrant, requested: string[] | undefined): SupportedScope[] {
  if (!requested || requested.length === 0) return grant.scopes;
  return grant.scopes.filter((scope) => requested.includes(scope));
}
