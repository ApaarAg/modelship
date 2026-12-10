import assert from "node:assert/strict";
import test from "node:test";
import {
  decodeJwtExpiryMs,
  getAuthSession,
  getAuthSnapshot,
  isSessionAccessExpired,
  markSessionTerminated,
  parseAuthUser,
  redactSensitiveTokenText,
  setAuthSession,
} from "./auth-store";
import { getRolePermissions } from "../lib/rbac";

const makeJwt = (payload: Record<string, unknown>): string => {
  const h = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const p = Buffer.from(JSON.stringify(payload)).toString("base64url");
  return `${h}.${p}.signature`;
};

test("auth-store keeps tokens in memory and supports expiration/revocation transitions", () => {
  setAuthSession({
    accessToken: "tok_123",
    refreshToken: "ref_456",
    user: { id: "u1", email: "eng@modelship.dev", role: "Operator" },
  });

  assert.equal(getAuthSnapshot().status, "authenticated");
  assert.equal(getAuthSession()?.accessToken, "tok_123");

  markSessionTerminated("revoked", "Refresh token revoked by server");
  assert.equal(getAuthSession(), null);
  assert.equal(getAuthSnapshot().status, "revoked");
  assert.equal(getAuthSnapshot().reason, "Refresh token revoked by server");
});

test("decodeJwtExpiryMs and isSessionAccessExpired handle JWT exp claims accurately", () => {
  const futureExpSec = Math.floor((Date.now() + 60_000) / 1000);
  const pastExpSec = Math.floor((Date.now() - 60_000) / 1000);

  const validJwt = makeJwt({ sub: "u1", exp: futureExpSec });
  const expiredJwt = makeJwt({ sub: "u1", exp: pastExpSec });

  assert.equal(decodeJwtExpiryMs(validJwt), futureExpSec * 1000);
  assert.equal(
    isSessionAccessExpired({ accessToken: validJwt, user: null }),
    false,
  );
  assert.equal(
    isSessionAccessExpired({ accessToken: expiredJwt, user: null }),
    true,
  );
});

test("redactSensitiveTokenText masks bearer and refresh tokens cleanly", () => {
  const cleaned = redactSensitiveTokenText(
    'Failed Bearer eyJhbGciOi.abc.def with refresh_token="secret_rt_999"',
  );
  assert.ok(!cleaned.includes("eyJhbGciOi"));
  assert.ok(!cleaned.includes("secret_rt_999"));
  assert.ok(cleaned.includes("[REDACTED]"));
});

test("parseAuthUser and getRolePermissions derive roles accurately without defaulting unauthenticated to privileged", () => {
  assert.equal(parseAuthUser({}), null);
  const admin = parseAuthUser({ user: { id: "u9", email: "a@ms.dev", role: "admin" } });
  assert.equal(admin?.role, "Admin");
  const perms = getRolePermissions(admin);
  assert.equal(perms.canApproveReleases, true);
  assert.equal(perms.canManageAccess, true);

  const anonPerms = getRolePermissions(null);
  assert.equal(anonPerms.role, "Viewer");
  assert.equal(anonPerms.canOperateLifecycle, false);
});
