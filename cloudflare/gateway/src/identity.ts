import type { JWTPayload } from "jose";

export function validatedIdentity(payload: JWTPayload): { email: string; name: string; subject: string } {
  if (typeof payload.email !== "string" || !payload.email.trim() || typeof payload.sub !== "string" || !payload.sub) {
    throw new Error("Identity is incomplete");
  }
  if (payload.email_verified !== true) throw new Error("Identity email is not verified");
  return {
    email: payload.email.trim().toLowerCase(),
    name: typeof payload.name === "string" ? payload.name : payload.email,
    subject: payload.sub,
  };
}

export function assertIdentityNonce(payload: JWTPayload, expectedNonce: string): void {
  if (!expectedNonce || typeof payload.nonce !== "string" || payload.nonce !== expectedNonce) {
    throw new Error("Identity nonce does not match this authorization request");
  }
}
