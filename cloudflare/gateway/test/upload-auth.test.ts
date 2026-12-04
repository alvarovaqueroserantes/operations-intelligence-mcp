import { afterEach, describe, expect, it, vi } from "vitest";
import { exportJWK, generateKeyPair, SignJWT } from "jose";

vi.mock("@cloudflare/workers-oauth-provider", () => ({ AuthorizationError: class extends Error {} }));

import { handleAuthorizationRequest } from "../src/auth";
import type { Env } from "../src/types";

class MemoryKv {
  items = new Map<string, string>();
  async get(key: string) { return this.items.get(key) ?? null; }
  async put(key: string, value: string) { this.items.set(key, value); }
  async delete(key: string) { this.items.delete(key); }
}

const origin = "https://mcp.example.workers.dev";
const policy = JSON.stringify({ users: { "owner@example.com": { tenant_id: "portfolio", role: "owner" } } });
const uploadRequest = (cookie: string | null, csrf: string | null, requestOrigin = origin) => new Request(`${origin}/upload`, {
  method: "POST",
  headers: {
    ...(cookie ? { cookie } : {}),
    ...(csrf ? { "x-upload-csrf": csrf } : {}),
    origin: requestOrigin,
    "content-type": "application/octet-stream",
    "x-upload-filename": "stock.csv",
    "x-upload-sha256": "a".repeat(64),
  },
  body: "sku,stock\nA,5\n",
});

function fixture(overrides: Partial<Env> = {}) {
  const kv = new MemoryKv();
  const env = {
    OAUTH_KV: kv as unknown as KVNamespace,
    UPLOAD_RATE_LIMIT: { limit: vi.fn(async () => ({ success: true })) } as unknown as RateLimit,
    MCP_RATE_LIMIT: { limit: vi.fn(async () => ({ success: true })) } as unknown as RateLimit,
    OAUTH_STATE_SIGNING_SECRET: "state-signing-secret-with-32-characters",
    GATEWAY_CORE_SHARED_SECRET: "gateway-core-secret-with-32-characters",
    ACCESS_AUTHORIZATION_URL: "https://accounts.example.com/authorize",
    ACCESS_CLIENT_ID: "test-client",
    ACCESS_CLIENT_SECRET: "test-client-secret",
    ACCESS_TOKEN_URL: "https://accounts.example.com/token",
    ACCESS_JWKS_URL: "https://accounts.example.com/jwks",
    ACCESS_ISSUER: "https://accounts.example.com",
    AUTHZ_POLICY_JSON: policy,
    CORE_TRANSPORT: "vpc",
    CORE_ORIGIN: "http://operations-intelligence-core",
    ...overrides,
  } as Env;
  return { kv, env: env as Parameters<typeof handleAuthorizationRequest>[1] };
}

afterEach(() => vi.unstubAllGlobals());

describe("private browser upload authentication", () => {
  it("redirects anonymous visitors to Google login, without exposing upload UI", async () => {
    const { env } = fixture();
    const response = await handleAuthorizationRequest(new Request(`${origin}/upload`), env);
    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(`${origin}/upload/login`);
  });

  it("uses an expiring signed state, PKCE and nonce, and creates a narrow session after verified Google identity", async () => {
    const { env, kv } = fixture();
    const start = await handleAuthorizationRequest(new Request(`${origin}/upload/login`, { headers: { "cf-connecting-ip": "192.0.2.1" } }), env);
    expect(start.status).toBe(302);
    const google = new URL(start.headers.get("location")!);
    expect(google.searchParams.get("code_challenge_method")).toBe("S256");
    expect(google.searchParams.get("redirect_uri")).toBe(`${origin}/callback`);
    const state = google.searchParams.get("state")!;
    expect(state.startsWith("upload.")).toBe(true);
    const stateId = state.split(".")[1];
    const pending = JSON.parse(kv.items.get(`upload:state:${stateId}`)!);
    expect(pending.nonce).toBe(google.searchParams.get("nonce"));

    const { publicKey, privateKey } = await generateKeyPair("RS256");
    const jwk = await exportJWK(publicKey);
    const idToken = await new SignJWT({ email: "owner@example.com", email_verified: true, name: "Owner", nonce: pending.nonce })
      .setProtectedHeader({ alg: "RS256", kid: "test-key" })
      .setIssuer("https://accounts.example.com")
      .setAudience("test-client")
      .setSubject("google-owner-subject")
      .setIssuedAt()
      .setExpirationTime("5m")
      .sign(privateKey);
    vi.stubGlobal("fetch", vi.fn(async (request: Request | URL | string) => {
      const target = request instanceof Request ? request.url : String(request);
      if (target === env.ACCESS_TOKEN_URL) return Response.json({ id_token: idToken });
      if (target === env.ACCESS_JWKS_URL) return Response.json({ keys: [{ ...jwk, kid: "test-key", use: "sig", alg: "RS256" }] });
      throw new Error("Unexpected identity endpoint");
    }));
    const finish = await handleAuthorizationRequest(new Request(`${origin}/callback?state=${encodeURIComponent(state)}&code=code`), env);
    expect(finish.status).toBe(303);
    expect(finish.headers.get("location")).toBe("/upload");
    const cookie = finish.headers.get("set-cookie")!;
    expect(cookie).toContain("__Host-OI-UPLOAD=");
    expect(cookie).toContain("HttpOnly; Secure; Path=/; SameSite=Lax");
    const sessionId = cookie.match(/__Host-OI-UPLOAD=([^;]+)/)![1];
    const session = JSON.parse(kv.items.get(`upload:session:${sessionId}`)!);
    expect(session.props).toMatchObject({ email: "owner@example.com", userId: "google-owner-subject", tenantId: "portfolio", scopes: ["workspace.ingest"] });
    expect(kv.items.has(`upload:state:${stateId}`)).toBe(false);
    expect((await handleAuthorizationRequest(new Request(`${origin}/callback?state=${encodeURIComponent(state)}&code=code`), env)).status).toBe(400);
  });

  it("requires exact origin, CSRF and current policy on every upload", async () => {
    const { env, kv } = fixture();
    const id = "a".repeat(43);
    kv.items.set(`upload:session:${id}`, JSON.stringify({ props: {
      userId: "google-owner-subject", email: "owner@example.com", name: "Owner", tenantId: "portfolio", scopes: ["workspace.ingest"],
    }, csrf: "csrf-secret" }));
    const cookie = `__Host-OI-UPLOAD=${id}`;
    expect((await handleAuthorizationRequest(uploadRequest(null, "csrf-secret"), env)).status).toBe(401);
    expect((await handleAuthorizationRequest(uploadRequest(cookie, null), env)).status).toBe(403);
    expect((await handleAuthorizationRequest(uploadRequest(cookie, "csrf-secret", "https://evil.example"), env)).status).toBe(403);
    const page = await handleAuthorizationRequest(new Request(`${origin}/upload`, { headers: { cookie } }), env);
    expect(page.status).toBe(200);
    expect(page.headers.get("content-security-policy")).toContain("frame-ancestors 'none'");
    expect(await page.text()).toContain("No subas datos de una empresa sin su autorización");
    env.AUTHZ_POLICY_JSON = '{"users":{}}';
    expect((await handleAuthorizationRequest(uploadRequest(cookie, "csrf-secret"), env)).status).toBe(401);
    expect((await handleAuthorizationRequest(new Request(`${origin}/upload`, { headers: { cookie } }), env)).status).toBe(302);
  });

  it("forwards a valid upload to the private binding and supports logout", async () => {
    const { env, kv } = fixture();
    const id = "b".repeat(43);
    kv.items.set(`upload:session:${id}`, JSON.stringify({ props: {
      userId: "google-owner-subject", email: "owner@example.com", name: "Owner", tenantId: "portfolio", scopes: ["workspace.ingest"],
    }, csrf: "csrf-secret" }));
    const cookie = `__Host-OI-UPLOAD=${id}`;
    const binding = { fetch: vi.fn(async () => Response.json({ dataset_id: "dataset-1" }, { status: 201 })) };
    env.VPC_CORE = binding as unknown as Fetcher;
    vi.stubGlobal("fetch", vi.fn(() => { throw new Error("Public fetch must not be used"); }));
    const uploaded = await handleAuthorizationRequest(uploadRequest(cookie, "csrf-secret"), env);
    expect(uploaded.status).toBe(201);
    expect(binding.fetch).toHaveBeenCalledOnce();
    const logout = await handleAuthorizationRequest(new Request(`${origin}/upload/logout`, {
      method: "POST", headers: { cookie, origin, "x-upload-csrf": "csrf-secret" },
    }), env);
    expect(logout.status).toBe(204);
    expect(kv.items.has(`upload:session:${id}`)).toBe(false);
    expect((await handleAuthorizationRequest(uploadRequest(cookie, "csrf-secret"), env)).status).toBe(401);
  });
});
