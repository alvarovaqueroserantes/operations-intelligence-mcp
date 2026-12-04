import { afterEach, describe, expect, it, vi } from "vitest";

import { proxyToCore, proxyUploadToCore } from "../src/core-proxy-handler";
import { base64UrlDecode, hmacHex } from "../src/security";
import type { Env, GatewayAuthProps } from "../src/types";

const props: GatewayAuthProps = {
  userId: "user-one",
  email: "operator@example.com",
  name: "Operator",
  tenantId: "portfolio",
  scopes: ["evidence.read", "scenario.run"],
};

const request = () => new Request("https://mcp.example.workers.dev/mcp?test=1", {
  method: "POST",
  headers: {
    authorization: "Bearer client-token",
    cookie: "private=client-cookie",
    "x-operations-context": "forged",
    "x-operations-signature": "forged",
    "content-type": "application/json",
  },
  body: JSON.stringify({ jsonrpc: "2.0", method: "tools/list", id: 1 }),
});

const env = (overrides: Partial<Env> = {}): Env => ({
  CORE_TRANSPORT: "vpc",
  CORE_ORIGIN: "http://operations-intelligence-core",
  AUTHZ_POLICY_JSON: JSON.stringify({ users: { "operator@example.com": { tenant_id: "portfolio", scopes: ["evidence.read", "scenario.run"] } } }),
  GATEWAY_CORE_SHARED_SECRET: "a-strong-test-secret-with-32-or-more-characters",
  MCP_RATE_LIMIT: { limit: vi.fn(async () => ({ success: true })) } as unknown as RateLimit,
  UPLOAD_RATE_LIMIT: { limit: vi.fn(async () => ({ success: true })) } as unknown as RateLimit,
  ...overrides,
} as Env);

afterEach(() => vi.unstubAllGlobals());

describe("private core proxy", () => {
  it("routes through the fixed VPC binding and signs a fresh, narrow context", async () => {
    let forwarded: Request | undefined;
    const binding = { fetch: vi.fn(async (value: Request) => {
      forwarded = value;
      return new Response("core response", { status: 200, headers: { "set-cookie": "do-not-forward=1" } });
    }) };
    vi.stubGlobal("fetch", vi.fn(() => { throw new Error("Public fetch must not be used"); }));

    const response = await proxyToCore(request(), env({ VPC_CORE: binding as unknown as Fetcher }), props);

    expect(response.status).toBe(200);
    expect(await response.text()).toBe("core response");
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(binding.fetch).toHaveBeenCalledOnce();
    expect(forwarded?.url).toBe("http://operations-intelligence-core/mcp?test=1");
    expect(forwarded?.headers.get("authorization")).toBeNull();
    expect(forwarded?.headers.get("cookie")).toBeNull();
    expect(forwarded?.headers.get("cf-access-client-id")).toBeNull();
    expect(await forwarded!.text()).toBe(JSON.stringify({ jsonrpc: "2.0", method: "tools/list", id: 1 }));
    const encoded = forwarded!.headers.get("x-operations-context")!;
    const signature = forwarded!.headers.get("x-operations-signature")!;
    expect(encoded).not.toBe("forged");
    expect(signature).toBe(await hmacHex(env().GATEWAY_CORE_SHARED_SECRET, encoded));
    const context = JSON.parse(new TextDecoder().decode(base64UrlDecode(encoded)));
    expect(context.tenant_id).toBe("portfolio");
    expect(context.subject_id).toBe("user-one");
    expect(context.scopes).toEqual(["evidence.read", "scenario.run"]);
  });

  it("fails closed when the VPC binding is absent or the origin is public", async () => {
    expect((await proxyToCore(request(), env(), props)).status).toBe(503);
    const binding = { fetch: vi.fn(async () => new Response("unexpected")) };
    const response = await proxyToCore(request(), env({ VPC_CORE: binding as unknown as Fetcher, CORE_ORIGIN: "https://public.example.com" }), props);
    expect(response.status).toBe(503);
    expect(binding.fetch).not.toHaveBeenCalled();
  });

  it("fails closed on incomplete identity", async () => {
    const response = await proxyToCore(request(), env(), { ...props, tenantId: "" });
    expect(response.status).toBe(403);
  });

  it("rechecks the allowlist for every request, including previously issued tokens", async () => {
    const binding = { fetch: vi.fn(async () => new Response("unexpected")) };
    const revoked = env({ VPC_CORE: binding as unknown as Fetcher, AUTHZ_POLICY_JSON: '{"users":{}}' });
    expect((await proxyToCore(request(), revoked, props)).status).toBe(403);
    const movedTenant = { ...props, tenantId: "another-company" };
    expect((await proxyToCore(request(), env({ VPC_CORE: binding as unknown as Fetcher }), movedTenant)).status).toBe(403);
    const increasedScope = { ...props, scopes: ["evidence.read", "admin"] as GatewayAuthProps["scopes"] };
    expect((await proxyToCore(request(), env({ VPC_CORE: binding as unknown as Fetcher }), increasedScope)).status).toBe(403);
    expect(binding.fetch).not.toHaveBeenCalled();
  });

  it("blocks requests over the authenticated user's rate limit", async () => {
    const binding = { fetch: vi.fn(async () => new Response("unexpected")) };
    const limiter = { limit: vi.fn(async () => ({ success: false })) };
    const response = await proxyToCore(request(), env({
      VPC_CORE: binding as unknown as Fetcher,
      MCP_RATE_LIMIT: limiter as unknown as RateLimit,
    }), props);
    expect(response.status).toBe(429);
    expect(response.headers.get("retry-after")).toBe("60");
    expect(limiter.limit).toHaveBeenCalledWith({ key: "mcp:portfolio:user-one" });
    expect(binding.fetch).not.toHaveBeenCalled();
  });

  it("rejects oversized MCP uploads before sending them to the private core", async () => {
    const binding = { fetch: vi.fn(async () => new Response("unexpected")) };
    const oversized = new Request("https://mcp.example.workers.dev/mcp", {
      method: "POST",
      body: "x".repeat(512 * 1024 + 1),
    });
    const response = await proxyToCore(oversized, env({ VPC_CORE: binding as unknown as Fetcher }), props);
    expect(response.status).toBe(413);
    expect(binding.fetch).not.toHaveBeenCalled();
  });

  it("retains the legacy Access route only with HTTPS and a service token", async () => {
    let forwarded: Request | undefined;
    vi.stubGlobal("fetch", vi.fn(async (value: Request) => {
      forwarded = value;
      return new Response("ok");
    }));
    const accessEnv = env({
      CORE_TRANSPORT: "access",
      CORE_ORIGIN: "https://core.example.com",
      CORE_ACCESS_CLIENT_ID: "id",
      CORE_ACCESS_CLIENT_SECRET: "secret",
    });
    expect((await proxyToCore(request(), accessEnv, props)).status).toBe(200);
    expect(forwarded?.headers.get("cf-access-client-id")).toBe("id");
    expect(forwarded?.headers.get("cf-access-client-secret")).toBe("secret");
    expect((await proxyToCore(request(), { ...accessEnv, CORE_ACCESS_CLIENT_SECRET: undefined }, props)).status).toBe(503);
  });
});

describe("private file upload proxy", () => {
  const uploadProps: GatewayAuthProps = { ...props, scopes: ["workspace.ingest"] };
  const uploadEnv = (overrides: Partial<Env> = {}): Env => env({
    AUTHZ_POLICY_JSON: JSON.stringify({ users: { "operator@example.com": { tenant_id: "portfolio", role: "operator" } } }),
    ...overrides,
  });
  const uploadRequest = (body = "sku,stock\nA,5\n") => new Request("https://mcp.example.workers.dev/upload?ignored=1", {
    method: "POST",
    headers: {
      authorization: "Bearer forged",
      cookie: "__Host-OI-UPLOAD=secret",
      "x-upload-csrf": "secret-csrf",
      "x-upload-filename": "stock.csv",
      "x-upload-sha256": "a".repeat(64),
      "content-type": "application/octet-stream",
    },
    body,
  });

  it("forwards only the file and validated identity to a fixed private endpoint", async () => {
    let forwarded: Request | undefined;
    const binding = { fetch: vi.fn(async (value: Request) => {
      forwarded = value;
      return Response.json({ dataset_id: "test-dataset" }, { status: 201 });
    }) };
    vi.stubGlobal("fetch", vi.fn(() => { throw new Error("Public fetch must not be used"); }));
    const response = await proxyUploadToCore(uploadRequest(), uploadEnv({ VPC_CORE: binding as unknown as Fetcher }), uploadProps);
    expect(response.status).toBe(201);
    expect(forwarded?.url).toBe("http://operations-intelligence-core/internal/upload");
    expect(forwarded?.headers.get("cookie")).toBeNull();
    expect(forwarded?.headers.get("authorization")).toBeNull();
    expect(forwarded?.headers.get("x-upload-csrf")).toBeNull();
    expect(forwarded?.headers.get("x-upload-filename")).toBe("stock.csv");
    expect(await forwarded!.text()).toBe("sku,stock\nA,5\n");
    const encoded = forwarded!.headers.get("x-operations-context")!;
    const context = JSON.parse(new TextDecoder().decode(base64UrlDecode(encoded)));
    expect(context.scopes).toEqual(["workspace.ingest"]);
    expect(forwarded?.headers.get("x-operations-signature")).toBe(await hmacHex(env().GATEWAY_CORE_SHARED_SECRET, encoded));
  });

  it("denies absent ingestion permission, revoked identity, oversized bodies and uploads without a VPC binding", async () => {
    const binding = { fetch: vi.fn(async () => new Response("unexpected")) };
    expect((await proxyUploadToCore(uploadRequest(), uploadEnv({ VPC_CORE: binding as unknown as Fetcher }), props)).status).toBe(403);
    expect((await proxyUploadToCore(uploadRequest(), uploadEnv({ VPC_CORE: binding as unknown as Fetcher, AUTHZ_POLICY_JSON: '{"users":{}}' }), uploadProps)).status).toBe(403);
    expect((await proxyUploadToCore(uploadRequest("x".repeat(8 * 1024 * 1024 + 1)), uploadEnv({ VPC_CORE: binding as unknown as Fetcher }), uploadProps)).status).toBe(413);
    expect((await proxyUploadToCore(uploadRequest(), uploadEnv(), uploadProps)).status).toBe(503);
    expect(binding.fetch).not.toHaveBeenCalled();
  });

  it("uses a separate upload limiter and cannot be granted by a reader role", async () => {
    const binding = { fetch: vi.fn(async () => new Response("unexpected")) };
    const limiter = { limit: vi.fn(async () => ({ success: false })) };
    const restricted = uploadEnv({ VPC_CORE: binding as unknown as Fetcher, UPLOAD_RATE_LIMIT: limiter as unknown as RateLimit });
    expect((await proxyUploadToCore(uploadRequest(), restricted, uploadProps)).status).toBe(429);
    expect(limiter.limit).toHaveBeenCalledWith({ key: "upload:portfolio:user-one" });
    const reader = uploadEnv({ VPC_CORE: binding as unknown as Fetcher, AUTHZ_POLICY_JSON: JSON.stringify({ users: { "operator@example.com": { tenant_id: "portfolio", role: "reader" } } }) });
    expect((await proxyUploadToCore(uploadRequest(), reader, uploadProps)).status).toBe(403);
    expect(binding.fetch).not.toHaveBeenCalled();
  });
});
