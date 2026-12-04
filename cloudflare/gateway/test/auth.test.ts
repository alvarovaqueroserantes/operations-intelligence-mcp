import { describe, expect, it } from "vitest";

import { assertIdentityNonce, validatedIdentity } from "../src/identity";

describe("validatedIdentity", () => {
  it("normalizes only a verified email", () => {
    expect(validatedIdentity({ sub: "google-user-1", email: " Owner@Example.com ", email_verified: true })).toEqual({
      email: "owner@example.com",
      name: " Owner@Example.com ",
      subject: "google-user-1",
    });
  });

  it("rejects unverified and incomplete identities", () => {
    expect(() => validatedIdentity({ sub: "google-user-1", email: "owner@example.com", email_verified: false })).toThrow("not verified");
    expect(() => validatedIdentity({ sub: "google-user-1", email: "owner@example.com" })).toThrow("not verified");
    expect(() => validatedIdentity({ sub: "google-user-1", email: " ", email_verified: true })).toThrow("incomplete");
    expect(() => validatedIdentity({ email: "owner@example.com", email_verified: true })).toThrow("incomplete");
  });

  it("requires the exact nonce of the current OAuth request", () => {
    expect(() => assertIdentityNonce({ nonce: "current" }, "current")).not.toThrow();
    expect(() => assertIdentityNonce({ nonce: "previous" }, "current")).toThrow("nonce");
    expect(() => assertIdentityNonce({}, "current")).toThrow("nonce");
  });
});
