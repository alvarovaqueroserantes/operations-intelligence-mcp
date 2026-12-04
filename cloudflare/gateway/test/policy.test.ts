import { describe, expect, it } from "vitest";

import { grantRequestedScopes, parseAuthorizationPolicy, resolveUserGrant } from "../src/policy";
import { SUPPORTED_SCOPES } from "../src/types";

describe("gateway authorization policy", () => {
  const policy = parseAuthorizationPolicy(
    JSON.stringify({
      users: {
        "Operator@Example.com": { tenant_id: "portfolio", scopes: ["evidence.read", "scenario.run"] },
      },
    }),
  );

  it("normalizes a known user and only grants approved scopes", () => {
    const grant = resolveUserGrant(policy, "operator@example.com");
    expect(grant).not.toBeNull();
    expect(grantRequestedScopes(grant!, ["scenario.run", "admin"])).toEqual(["scenario.run"]);
  });

  it("denies unknown users and malformed policy scopes", () => {
    expect(resolveUserGrant(policy, "unknown@example.com")).toBeNull();
    expect(() => parseAuthorizationPolicy('{"users":{"x@example.com":{"tenant_id":"x","scopes":["root"]}}}')).toThrow();
  });

  it("assigns every supported permission to an explicitly approved owner", () => {
    const roles = parseAuthorizationPolicy(JSON.stringify({
      users: { "owner@example.com": { tenant_id: "portfolio", role: "owner" } },
    }));
    const owner = resolveUserGrant(roles, "OWNER@example.com");
    expect(owner?.role).toBe("owner");
    expect(owner?.scopes).toEqual([...SUPPORTED_SCOPES]);
    expect(grantRequestedScopes(owner!, ["admin", "workspace.read"])).toEqual(["workspace.read", "admin"]);
  });

  it("keeps other roles narrow and rejects ambiguous assignments", () => {
    const roles = parseAuthorizationPolicy(JSON.stringify({
      users: { "reader@example.com": { tenant_id: "portfolio", role: "reader" } },
    }));
    expect(resolveUserGrant(roles, "reader@example.com")?.scopes).toEqual(["evidence.read"]);
    expect(() => parseAuthorizationPolicy('{"users":{"x@example.com":{"tenant_id":"portfolio","role":"root"}}}')).toThrow();
    expect(() => parseAuthorizationPolicy('{"users":{"x@example.com":{"tenant_id":"portfolio","role":"owner","scopes":["evidence.read"]}}}')).toThrow();
    expect(() => parseAuthorizationPolicy('{"users":{"X@example.com":{"tenant_id":"portfolio","role":"owner"},"x@example.com":{"tenant_id":"portfolio","role":"reader"}}}')).toThrow();
  });
});
