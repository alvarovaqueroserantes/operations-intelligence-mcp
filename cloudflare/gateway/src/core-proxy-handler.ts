import { base64UrlEncode, hmacHex } from "./security";
import { parseAuthorizationPolicy, resolveUserGrant } from "./policy";
import type { Env, GatewayAuthProps } from "./types";

const encoder = new TextEncoder();
const unavailable = () => new Response("Private core is temporarily unavailable", { status: 503 });
const MAX_MCP_REQUEST_BYTES = 512 * 1024;
const MAX_UPLOAD_REQUEST_BYTES = 8 * 1024 * 1024;
class OversizedMcpRequest extends Error {}

export async function proxyToCore(request: Request, env: Env, props: GatewayAuthProps): Promise<Response> {
  return proxyAuthorizedRequest(request, env, props, "/mcp", MAX_MCP_REQUEST_BYTES);
}

export async function proxyUploadToCore(request: Request, env: Env, props: GatewayAuthProps): Promise<Response> {
  if (!props?.scopes?.includes("workspace.ingest")) return new Response("Workspace ingestion permission is required", { status: 403 });
  return proxyAuthorizedRequest(request, env, props, "/internal/upload", MAX_UPLOAD_REQUEST_BYTES);
}

async function proxyAuthorizedRequest(request: Request, env: Env, props: GatewayAuthProps, route: "/mcp" | "/internal/upload", maxBytes: number): Promise<Response> {
  if (!props?.tenantId || !props.userId || !props.email || !Array.isArray(props.scopes)) {
    return new Response("Authenticated gateway context is incomplete", { status: 403 });
  }
  try {
    const grant = resolveUserGrant(parseAuthorizationPolicy(env.AUTHZ_POLICY_JSON), props.email);
    if (!grant || grant.tenant_id !== props.tenantId || props.scopes.length === 0 ||
        !props.scopes.every((scope) => grant.scopes.includes(scope))) {
      return new Response("This account or permission is no longer authorized", { status: 403 });
    }
  } catch {
    return new Response("Authorization policy is unavailable", { status: 503 });
  }
  try {
    const limiter = route === "/mcp" ? env.MCP_RATE_LIMIT : env.UPLOAD_RATE_LIMIT;
    const bucket = route === "/mcp" ? "mcp" : "upload";
    const { success } = await limiter.limit({ key: `${bucket}:${props.tenantId}:${props.userId}` });
    if (!success) return new Response("Request rate limit exceeded", { status: 429, headers: { "retry-after": "60" } });
  } catch {
    return unavailable();
  }
  let origin: URL;
  try {
    origin = parseCoreOrigin(env.CORE_ORIGIN, env.CORE_TRANSPORT);
    if (env.CORE_TRANSPORT === "vpc" && !env.VPC_CORE) return unavailable();
  } catch {
    return unavailable();
  }
  const requestUrl = new URL(request.url);
  const coreUrl = new URL(route === "/mcp" ? `/mcp${requestUrl.search}` : route, origin);
  const context = {
    tenant_id: props.tenantId,
    subject_id: props.userId,
    scopes: props.scopes,
    request_id: crypto.randomUUID(),
    origin: "gateway",
    issued_at: new Date().toISOString(),
  };
  const encodedContext = base64UrlEncode(encoder.encode(JSON.stringify(context)));
  const signature = await hmacHex(env.GATEWAY_CORE_SHARED_SECRET, encodedContext);
  const headers = new Headers(request.headers);
  for (const header of [
    "authorization",
    "cookie",
    "cf-access-client-id",
    "cf-access-client-secret",
    "cf-access-jwt-assertion",
    "host",
    "x-operations-context",
    "x-operations-signature",
    "x-upload-csrf",
  ]) {
    headers.delete(header);
  }
  headers.set("X-Operations-Context", encodedContext);
  headers.set("X-Operations-Signature", signature);
  headers.set("X-Request-Id", context.request_id);
  headers.delete("content-length");
  if (env.CORE_TRANSPORT === "access") {
    try {
      attachCoreServiceToken(headers, env);
    } catch {
      return unavailable();
    }
  }

  let body: ArrayBuffer | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    try {
      body = await boundedRequestBody(request, maxBytes);
    } catch (error) {
      if (error instanceof OversizedMcpRequest) {
        return new Response(route === "/mcp" ? "MCP request body exceeds the 512 KiB limit" : "Upload exceeds the 8 MiB limit", { status: 413 });
      }
      return new Response("Could not read MCP request body", { status: 400 });
    }
  }
  const upstreamRequest = new Request(coreUrl, {
    method: request.method,
    headers,
    body,
    redirect: "manual",
  });
  try {
    const upstream = env.CORE_TRANSPORT === "vpc"
      ? await env.VPC_CORE!.fetch(upstreamRequest)
      : await fetch(upstreamRequest);
    const responseHeaders = new Headers(upstream.headers);
    responseHeaders.delete("set-cookie");
    responseHeaders.set("cache-control", "no-store");
    return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
  } catch {
    return unavailable();
  }
}

async function boundedRequestBody(request: Request, maxBytes: number): Promise<ArrayBuffer> {
  const declaredLength = request.headers.get("content-length");
  if (declaredLength && Number(declaredLength) > maxBytes) {
    throw new OversizedMcpRequest("request too large");
  }
  if (!request.body) return new ArrayBuffer(0);
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        try { await reader.cancel(); } catch { /* Keep the size rejection authoritative. */ }
        throw new OversizedMcpRequest("request too large");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bodyBuffer = new ArrayBuffer(total);
  const body = new Uint8Array(bodyBuffer);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bodyBuffer;
}

function parseCoreOrigin(raw: string, transport: Env["CORE_TRANSPORT"]): URL {
  if (transport !== "vpc" && transport !== "access") throw new Error("Unknown core transport");
  let origin: URL;
  try {
    origin = new URL(raw);
  } catch {
    throw new Error("CORE_ORIGIN must be a valid origin");
  }
  const requiredProtocol = transport === "vpc" ? "http:" : "https:";
  if (origin.protocol !== requiredProtocol || origin.username || origin.password || origin.search || origin.hash || origin.pathname !== "/") {
    throw new Error("CORE_ORIGIN has an invalid scheme or contains a path or credentials");
  }
  return origin;
}

function attachCoreServiceToken(headers: Headers, env: Env): void {
  const hasId = Boolean(env.CORE_ACCESS_CLIENT_ID);
  const hasSecret = Boolean(env.CORE_ACCESS_CLIENT_SECRET);
  if (!hasId || !hasSecret) throw new Error("Core Access service token is required");
  headers.set("CF-Access-Client-Id", env.CORE_ACCESS_CLIENT_ID!);
  headers.set("CF-Access-Client-Secret", env.CORE_ACCESS_CLIENT_SECRET!);
}
