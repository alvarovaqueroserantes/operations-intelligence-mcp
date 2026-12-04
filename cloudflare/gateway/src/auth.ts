import { AuthorizationError, type AuthRequest, type OAuthHelpers } from "@cloudflare/workers-oauth-provider";
import { createRemoteJWKSet, jwtVerify } from "jose";

import { assertIdentityNonce, validatedIdentity } from "./identity";
import { proxyUploadToCore } from "./core-proxy-handler";
import { grantRequestedScopes, parseAuthorizationPolicy, resolveUserGrant } from "./policy";
import { hmacBase64Url, randomBase64Url, sha256Base64Url, verifyHmacBase64Url } from "./security";
import type { Env, GatewayAuthProps } from "./types";

const STATE_TTL_SECONDS = 600;
const CSRF_COOKIE = "__Host-OI-CSRF";
const UPLOAD_COOKIE = "__Host-OI-UPLOAD";
const UPLOAD_SESSION_SECONDS = 1800;
const MAX_UPLOAD_BYTES = 8 * 1024 * 1024;

interface OAuthEnv extends Env {
  OAUTH_PROVIDER: OAuthHelpers;
}

interface PendingAuthorization {
  downstream: AuthRequest;
  upstreamCodeVerifier: string;
  upstreamNonce: string;
}

interface PendingUploadLogin {
  verifier: string;
  nonce: string;
}

interface UploadSession {
  props: GatewayAuthProps;
  csrf: string;
}

export async function handleAuthorizationRequest(request: Request, env: OAuthEnv): Promise<Response> {
  const url = new URL(request.url);
  if (url.pathname === "/healthz") return Response.json({ status: "ok", service: "operations-intelligence-mcp-gateway" });
  if (url.pathname === "/upload/login" && request.method === "GET") return beginUploadLogin(request, env);
  if (url.pathname === "/upload" && request.method === "GET") return renderUploadPage(request, env);
  if (url.pathname === "/upload" && request.method === "POST") return acceptUpload(request, env);
  if (url.pathname === "/upload/logout" && request.method === "POST") return logoutUpload(request, env);
  if (url.pathname === "/authorize" && request.method === "GET") return beginAuthorization(request, env);
  if (url.pathname === "/authorize" && request.method === "POST") return approveAuthorization(request, env);
  if (url.pathname === "/callback" && request.method === "GET") {
    if (url.searchParams.get("state")?.startsWith("upload.")) return finishUploadLogin(request, env);
    return finishAuthorization(request, env);
  }
  return new Response("Not found", { status: 404 });
}

async function beginAuthorization(request: Request, env: OAuthEnv): Promise<Response> {
  let downstream: AuthRequest;
  try {
    downstream = await env.OAUTH_PROVIDER.parseAuthRequest(request);
  } catch (error) {
    return oauthErrorResponse(error);
  }
  if (!downstream.clientId) return new Response("Invalid OAuth client", { status: 400 });
  const state = await createState(env, downstream);
  const client = await env.OAUTH_PROVIDER.lookupClient(downstream.clientId);
  const csrf = randomBase64Url(32);
  return renderConsentPage(
    request,
    state,
    csrf,
    typeof client?.clientName === "string" ? client.clientName : "MCP client",
    downstream.scope,
  );
}

async function approveAuthorization(request: Request, env: OAuthEnv): Promise<Response> {
  const form = await request.formData();
  const state = form.get("state");
  const csrf = form.get("csrf_token");
  if (typeof state !== "string" || typeof csrf !== "string" || !validCsrf(request, csrf)) {
    return new Response("Authorization request expired or invalid", { status: 400 });
  }
  const pending = await readState(env, state, false);
  if (!pending) return new Response("Authorization request expired or invalid", { status: 400 });
  const accessUrl = new URL(env.ACCESS_AUTHORIZATION_URL);
  accessUrl.search = new URLSearchParams({
    client_id: env.ACCESS_CLIENT_ID,
    code_challenge: await sha256Base64Url(pending.upstreamCodeVerifier),
    code_challenge_method: "S256",
    nonce: pending.upstreamNonce,
    redirect_uri: new URL("/callback", request.url).href,
    response_type: "code",
    scope: "openid email profile",
    state,
  }).toString();
  return new Response(null, { status: 302, headers: { Location: accessUrl.href, "Set-Cookie": clearCsrfCookie() } });
}

async function finishAuthorization(request: Request, env: OAuthEnv): Promise<Response> {
  const url = new URL(request.url);
  const state = url.searchParams.get("state");
  const code = url.searchParams.get("code");
  if (!state || !code) return new Response("Authentication response is incomplete", { status: 400 });
  const pending = await readState(env, state, true);
  if (!pending) return new Response("Authentication request expired or invalid", { status: 400 });
  try {
    const idToken = await exchangeIdentityCode(env, code, pending.upstreamCodeVerifier, new URL("/callback", request.url).href);
    const identity = await verifyIdentity(env, idToken, pending.upstreamNonce);
    const grant = resolveUserGrant(parseAuthorizationPolicy(env.AUTHZ_POLICY_JSON), identity.email);
    if (!grant) return new Response("This account is not authorized for Operations Intelligence", { status: 403 });
    const scopes = grantRequestedScopes(grant, pending.downstream.scope);
    if (scopes.length === 0) return new Response("No requested permissions are approved for this account", { status: 403 });
    const props: GatewayAuthProps = {
      email: identity.email,
      name: identity.name,
      scopes,
      tenantId: grant.tenant_id,
      userId: identity.subject,
    };
    const { redirectTo } = await env.OAUTH_PROVIDER.completeAuthorization({
      request: pending.downstream,
      userId: identity.subject,
      metadata: { application: "operations-intelligence" },
      props,
      scope: scopes,
    });
    return Response.redirect(redirectTo, 302);
  } catch {
    return new Response("Authentication could not be completed", { status: 403 });
  }
}

async function beginUploadLogin(request: Request, env: OAuthEnv): Promise<Response> {
  try {
    const { success } = await env.UPLOAD_RATE_LIMIT.limit({ key: `login:${request.headers.get("cf-connecting-ip") ?? "unknown"}` });
    if (!success) return new Response("Too many login attempts", { status: 429, headers: { "retry-after": "60" } });
    const id = crypto.randomUUID();
    const pending: PendingUploadLogin = { verifier: randomBase64Url(48), nonce: randomBase64Url(32) };
    await env.OAUTH_KV.put(`upload:state:${id}`, JSON.stringify(pending), { expirationTtl: STATE_TTL_SECONDS });
    const signature = await hmacBase64Url(env.OAUTH_STATE_SIGNING_SECRET, `upload:${id}`);
    const state = `upload.${id}.${signature}`;
    const target = new URL(env.ACCESS_AUTHORIZATION_URL);
    target.search = new URLSearchParams({
      client_id: env.ACCESS_CLIENT_ID,
      code_challenge: await sha256Base64Url(pending.verifier),
      code_challenge_method: "S256",
      nonce: pending.nonce,
      redirect_uri: new URL("/callback", request.url).href,
      response_type: "code",
      scope: "openid email profile",
      state,
    }).toString();
    return new Response(null, { status: 302, headers: { location: target.href, "cache-control": "no-store" } });
  } catch {
    return new Response("Upload login is temporarily unavailable", { status: 503 });
  }
}

async function finishUploadLogin(request: Request, env: OAuthEnv): Promise<Response> {
  const url = new URL(request.url);
  const state = url.searchParams.get("state");
  const code = url.searchParams.get("code");
  if (!state || !code) return new Response("Authentication response is incomplete", { status: 400 });
  const pending = await readUploadState(env, state);
  if (!pending) return new Response("Authentication request expired or invalid", { status: 400 });
  try {
    const idToken = await exchangeIdentityCode(env, code, pending.verifier, new URL("/callback", request.url).href);
    const identity = await verifyIdentity(env, idToken, pending.nonce);
    const grant = resolveUserGrant(parseAuthorizationPolicy(env.AUTHZ_POLICY_JSON), identity.email);
    if (!grant?.scopes.includes("workspace.ingest")) return new Response("This account cannot upload operational files", { status: 403 });
    const session: UploadSession = {
      props: { userId: identity.subject, email: identity.email, name: identity.name, tenantId: grant.tenant_id, scopes: ["workspace.ingest"] },
      csrf: randomBase64Url(32),
    };
    const sessionId = randomBase64Url(32);
    await env.OAUTH_KV.put(`upload:session:${sessionId}`, JSON.stringify(session), { expirationTtl: UPLOAD_SESSION_SECONDS });
    return new Response(null, { status: 303, headers: {
      location: "/upload",
      "cache-control": "no-store",
      "set-cookie": `${UPLOAD_COOKIE}=${sessionId}; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=${UPLOAD_SESSION_SECONDS}`,
    } });
  } catch {
    return new Response("Upload authentication could not be completed", { status: 403 });
  }
}

async function readUploadState(env: Env, state: string): Promise<PendingUploadLogin | null> {
  const match = /^upload\.([0-9a-f-]{36})\.([A-Za-z0-9_-]+)$/u.exec(state);
  if (!match || !(await verifyHmacBase64Url(env.OAUTH_STATE_SIGNING_SECRET, `upload:${match[1]}`, match[2]))) return null;
  const key = `upload:state:${match[1]}`;
  const raw = await env.OAUTH_KV.get(key);
  if (!raw) return null;
  await env.OAUTH_KV.delete(key);
  try {
    const pending = JSON.parse(raw) as PendingUploadLogin;
    return typeof pending.verifier === "string" && typeof pending.nonce === "string" ? pending : null;
  } catch {
    return null;
  }
}

async function readUploadSession(request: Request, env: Env): Promise<{ id: string; session: UploadSession } | null> {
  const part = (request.headers.get("cookie") ?? "").split(";").map((item) => item.trim()).find((item) => item.startsWith(`${UPLOAD_COOKIE}=`));
  const id = part?.slice(UPLOAD_COOKIE.length + 1);
  if (!id || !/^[A-Za-z0-9_-]{30,80}$/u.test(id)) return null;
  const raw = await env.OAUTH_KV.get(`upload:session:${id}`);
  if (!raw) return null;
  let session: UploadSession;
  try {
    session = JSON.parse(raw) as UploadSession;
  } catch {
    return null;
  }
  const props = session.props;
  if (!props || typeof props.email !== "string" || typeof props.tenantId !== "string" || typeof props.userId !== "string" ||
      typeof session.csrf !== "string" || props.scopes?.length !== 1 || props.scopes[0] !== "workspace.ingest") return null;
  const grant = resolveUserGrant(parseAuthorizationPolicy(env.AUTHZ_POLICY_JSON), props.email);
  if (!grant || grant.tenant_id !== props.tenantId || !grant.scopes.includes("workspace.ingest")) return null;
  return { id, session };
}

async function renderUploadPage(request: Request, env: Env): Promise<Response> {
  let authenticated;
  try {
    authenticated = await readUploadSession(request, env);
  } catch {
    return new Response("Upload access is temporarily unavailable", { status: 503 });
  }
  if (!authenticated) return Response.redirect(new URL("/upload/login", request.url).href, 302);
  const { props, csrf } = authenticated.session;
  const nonce = randomBase64Url(20);
  const escape = (value: string) => value.replace(/[&<>"']/gu, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" })[character] ?? character);
  const script = `
    const csrf = ${JSON.stringify(csrf)};
    const form = document.getElementById('upload-form');
    const fileInput = document.getElementById('file');
    const status = document.getElementById('status');
    const result = document.getElementById('result');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      if (file.size > ${MAX_UPLOAD_BYTES}) { status.textContent = 'El archivo supera 8 MiB.'; return; }
      status.textContent = 'Calculando huella y procesando archivo...';
      result.textContent = '';
      try {
        const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
        const sha = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
        const response = await fetch('/upload', {
          method: 'POST', credentials: 'same-origin',
          headers: { 'content-type': 'application/octet-stream', 'x-upload-filename': encodeURIComponent(file.name), 'x-upload-sha256': sha, 'x-upload-csrf': csrf },
          body: file,
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'No se pudo procesar el archivo.');
        status.textContent = 'Archivo procesado de forma privada. No se ha guardado el original.';
        result.textContent = 'Dataset: ' + data.dataset_id + '\\nFilas: ' + data.quality.row_count + '\\nTipo sugerido: ' + data.dataset_type + '\\n\\nEn Claude, pide a Operations Intelligence MCP: “Analiza el dataset ' + data.dataset_id + ' y dime qué acciones revisarías, con fuentes y huecos de datos”.';
      } catch (error) {
        status.textContent = error instanceof Error ? error.message : 'No se pudo procesar el archivo.';
      }
    });
    document.getElementById('logout').addEventListener('click', async () => {
      await fetch('/upload/logout', { method: 'POST', credentials: 'same-origin', headers: { 'x-upload-csrf': csrf } });
      location.href = '/upload/login';
    });
  `;
  const html = `<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Operations Intelligence · Carga privada</title>
    <style>body{font:16px/1.5 system-ui,sans-serif;max-width:730px;margin:5vh auto;padding:20px;color:#16213a;background:#f7f9fc}main{background:white;padding:32px;border:1px solid #dce5ef;border-radius:16px;box-shadow:0 8px 24px #12213a12}h1{font-size:1.65rem}label{display:block;margin:24px 0 8px;font-weight:650}input{display:block;width:100%;box-sizing:border-box;padding:12px;border:1px solid #8a9bad;border-radius:8px}button{margin-top:16px;padding:11px 17px;background:#155b82;color:white;border:0;border-radius:8px;cursor:pointer}button.secondary{background:#e8eef3;color:#213547}small{color:#4c6070}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#edf5f8;padding:16px;border-radius:8px}#status{min-height:1.5em}</style>
    <main><h1>Operations Intelligence · Carga privada</h1><p>Sesión autorizada: <strong>${escape(props.email)}</strong></p><p>Selecciona un CSV o Excel de hasta 8 MiB. El original se procesa en memoria y no se conserva; las filas normalizadas permanecen solo durante la sesión temporal. No subas datos de una empresa sin su autorización.</p>
    <form id="upload-form"><label for="file">Archivo de operaciones</label><input id="file" type="file" accept=".csv,.xlsx" required><button type="submit">Analizar archivo</button></form>
    <p id="status" role="status"></p><pre id="result" aria-live="polite"></pre><p><small>El resultado mostrará un identificador para consultarlo desde Claude con este mismo correo y con permisos de workspace. La herramienta no modifica ERP, pedidos ni stock.</small></p><button id="logout" class="secondary" type="button">Cerrar sesión de carga</button></main><script nonce="${nonce}">${script}</script></html>`;
  return new Response(html, { headers: {
    "content-type": "text/html; charset=utf-8",
    "content-security-policy": `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`,
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
  } });
}

async function acceptUpload(request: Request, env: Env): Promise<Response> {
  let authenticated;
  try {
    authenticated = await readUploadSession(request, env);
  } catch {
    return new Response("Upload access is temporarily unavailable", { status: 503 });
  }
  if (!authenticated) return Response.json({ error: "Upload session is missing or revoked" }, { status: 401 });
  if (request.headers.get("origin") !== new URL(request.url).origin ||
      request.headers.get("x-upload-csrf") !== authenticated.session.csrf) {
    return Response.json({ error: "Upload request failed the origin/CSRF check" }, { status: 403 });
  }
  return proxyUploadToCore(request, env, authenticated.session.props);
}

async function logoutUpload(request: Request, env: Env): Promise<Response> {
  let authenticated;
  try {
    authenticated = await readUploadSession(request, env);
  } catch {
    return new Response("Upload access is temporarily unavailable", { status: 503 });
  }
  if (authenticated && request.headers.get("origin") === new URL(request.url).origin &&
      request.headers.get("x-upload-csrf") === authenticated.session.csrf) {
    await env.OAUTH_KV.delete(`upload:session:${authenticated.id}`);
    return new Response(null, { status: 204, headers: { "set-cookie": `${UPLOAD_COOKIE}=; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=0`, "cache-control": "no-store" } });
  }
  return new Response("Invalid upload session", { status: 403 });
}

async function createState(env: OAuthEnv, downstream: AuthRequest): Promise<string> {
  const id = crypto.randomUUID();
  const signature = await hmacBase64Url(env.OAUTH_STATE_SIGNING_SECRET, id);
  const pending: PendingAuthorization = {
    downstream,
    upstreamCodeVerifier: randomBase64Url(48),
    upstreamNonce: randomBase64Url(32),
  };
  await env.OAUTH_KV.put(`oauth:state:${id}`, JSON.stringify(pending), { expirationTtl: STATE_TTL_SECONDS });
  return `${id}.${signature}`;
}

async function readState(env: OAuthEnv, token: string, consume: boolean): Promise<PendingAuthorization | null> {
  const separator = token.lastIndexOf(".");
  if (separator < 1) return null;
  const id = token.slice(0, separator);
  const signature = token.slice(separator + 1);
  if (!(await verifyHmacBase64Url(env.OAUTH_STATE_SIGNING_SECRET, id, signature))) return null;
  const key = `oauth:state:${id}`;
  const raw = await env.OAUTH_KV.get(key);
  if (!raw) return null;
  if (consume) await env.OAUTH_KV.delete(key);
  try {
    return JSON.parse(raw) as PendingAuthorization;
  } catch {
    return null;
  }
}

async function exchangeIdentityCode(env: Env, code: string, verifier: string, redirectUri: string): Promise<string> {
  const response = await fetch(env.ACCESS_TOKEN_URL, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded", accept: "application/json" },
    body: new URLSearchParams({
      client_id: env.ACCESS_CLIENT_ID,
      client_secret: env.ACCESS_CLIENT_SECRET,
      code,
      code_verifier: verifier,
      grant_type: "authorization_code",
      redirect_uri: redirectUri,
    }),
  });
  if (!response.ok) throw new Error("Identity token exchange failed");
  const token = (await response.json()) as { id_token?: unknown };
  if (typeof token.id_token !== "string") throw new Error("Identity response does not contain an ID token");
  return token.id_token;
}

async function verifyIdentity(env: Env, idToken: string, expectedNonce: string): Promise<{ email: string; name: string; subject: string }> {
  const keySet = createRemoteJWKSet(new URL(env.ACCESS_JWKS_URL));
  const { payload } = await jwtVerify(idToken, keySet, {
    audience: env.ACCESS_CLIENT_ID,
    issuer: env.ACCESS_ISSUER,
    clockTolerance: 15,
  });
  assertIdentityNonce(payload, expectedNonce);
  return validatedIdentity(payload);
}

function validCsrf(request: Request, submitted: string): boolean {
  const cookie = request.headers.get("Cookie") ?? "";
  return cookie.split(";").some((part) => part.trim() === `${CSRF_COOKIE}=${submitted}`);
}

function renderConsentPage(request: Request, state: string, csrf: string, clientName: string, requestedScopes: string[] | undefined): Response {
  const escape = (value: string) => value.replace(/[&<>"']/gu, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" })[character] ?? character);
  const scopeLabel = requestedScopes?.length ? requestedScopes.join(", ") : "permissions assigned to your account";
  const response = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Authorize Operations Intelligence</title><body><main><h1>Authorize Operations Intelligence</h1><p><strong>${escape(clientName)}</strong> is requesting access to the private Operations Intelligence tools.</p><p>Requested permissions: ${escape(scopeLabel)}. Your account's centrally assigned role determines which permissions are granted. Some permissions can stage or promote public evidence and manage datasets. You can revoke access later in your MCP client.</p><form method="post" action="/authorize"><input type="hidden" name="state" value="${escape(state)}"><input type="hidden" name="csrf_token" value="${escape(csrf)}"><button type="submit">Continue</button></form></main></body></html>`;
  return new Response(response, {
    headers: {
      // OAuth redirects cross Google and the MCP client. A form-action allowlist
      // blocked that redirect chain in Chromium; the form itself posts only to
      // our fixed same-origin route and is protected by the CSRF cookie.
      "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
      "content-type": "text/html; charset=utf-8",
      "referrer-policy": "no-referrer",
      "set-cookie": `${CSRF_COOKIE}=${csrf}; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=${STATE_TTL_SECONDS}`,
      "x-content-type-options": "nosniff",
    },
  });
}

function clearCsrfCookie(): string {
  return `${CSRF_COOKIE}=; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=0`;
}

function oauthErrorResponse(error: unknown): Response {
  if (error instanceof AuthorizationError && error.redirectUri) {
    const redirect = new URL(error.redirectUri);
    redirect.searchParams.set("error", error.code);
    redirect.searchParams.set("error_description", error.description);
    if (error.state) redirect.searchParams.set("state", error.state);
    return Response.redirect(redirect, 302);
  }
  return new Response("Invalid OAuth authorization request", { status: 400 });
}
