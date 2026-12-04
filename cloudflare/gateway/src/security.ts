/** Small Web Crypto helpers shared by OAuth state and the core proxy. */

const encoder = new TextEncoder();

export function base64UrlEncode(value: Uint8Array, options: { stripPadding?: boolean } = {}): string {
  let binary = "";
  for (const byte of value) binary += String.fromCharCode(byte);
  const result = btoa(binary).replaceAll("+", "-").replaceAll("/", "_");
  return options.stripPadding ? result.replace(/=+$/u, "") : result;
}

export function base64UrlDecode(value: string): Uint8Array<ArrayBuffer> {
  const normalized = value.replaceAll("-", "+").replaceAll("_", "/");
  const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

export async function hmacHex(secret: string, message: string): Promise<string> {
  const signature = await hmac(secret, message, "sign");
  return [...new Uint8Array(signature)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function hmacBase64Url(secret: string, message: string): Promise<string> {
  return base64UrlEncode(new Uint8Array(await hmac(secret, message, "sign")), { stripPadding: true });
}

export async function verifyHmacBase64Url(secret: string, message: string, signature: string): Promise<boolean> {
  const key = await importHmacKey(secret, "verify");
  return crypto.subtle.verify("HMAC", key, base64UrlDecode(signature), encoder.encode(message));
}

export function randomBase64Url(byteLength = 48): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  return base64UrlEncode(bytes, { stripPadding: true });
}

export async function sha256Base64Url(message: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", encoder.encode(message));
  return base64UrlEncode(new Uint8Array(digest), { stripPadding: true });
}

async function hmac(secret: string, message: string, usage: KeyUsage): Promise<ArrayBuffer> {
  const key = await importHmacKey(secret, usage);
  return crypto.subtle.sign("HMAC", key, encoder.encode(message));
}

async function importHmacKey(secret: string, usage: KeyUsage): Promise<CryptoKey> {
  if (secret.length < 24) throw new Error("Secret is too short");
  return crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    [usage],
  );
}
