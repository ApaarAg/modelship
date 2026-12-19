import assert from "node:assert/strict";
import test from "node:test";
import {
  decodeJwtExpiryMs,
  getAuthGeneration,
  getAuthSession,
  getAuthSnapshot,
  isSessionAccessExpired,
  markSessionTerminated,
  mergeRefreshedAuthUser,
  parseAuthUser,
  redactSensitiveTokenText,
  setAuthSession,
  updateAuthSessionIfCurrent,
} from "./auth-store";
import { getRolePermissions, normalizeRole } from "../lib/rbac";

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

test("redactSensitiveTokenText masks bearer, refresh tokens, and signed URL signatures cleanly", () => {
  const cleaned = redactSensitiveTokenText(
    'Failed Bearer eyJhbGciOi.abc.def with refresh_token="secret_rt_999" https://s3/a?X-Amz-Signature=sig123',
  );
  assert.ok(!cleaned.includes("eyJhbGciOi"));
  assert.ok(!cleaned.includes("secret_rt_999"));
  assert.ok(!cleaned.includes("sig123"));
  assert.ok(cleaned.includes("[REDACTED]"));
});

test("parseAuthUser and getRolePermissions handle string-array roles, Admin vs Approver, and prevent downgrades", () => {
  assert.equal(parseAuthUser({}), null);

  // String-array roles pick highest privilege and never downgrade
  assert.equal(normalizeRole(["viewer", "admin"]), "Admin");
  assert.equal(normalizeRole(["admin", "viewer"]), "Admin");
  assert.equal(normalizeRole(["viewer", "approver"]), "Approver");
  assert.equal(normalizeRole(["non-admin"]), "Viewer");

  // Combines both role and roles fields without short-circuiting
  const promoted = parseAuthUser({
    user: { id: "u2", email: "p@ms.dev", role: "viewer", roles: ["operator", "admin"] },
  });
  assert.equal(promoted?.role, "Admin");
  assert.deepEqual(promoted?.roles, ["viewer", "operator", "admin"]);

  const admin = parseAuthUser({ user: { id: "u9", email: "a@ms.dev", role: "admin" } });
  const adminPerms = getRolePermissions(admin);
  assert.equal(adminPerms.canApproveReleases, true);
  assert.equal(adminPerms.canManageAccess, true);

  // Approver can approve releases, MUST NOT manage access/RBAC
  const approver = parseAuthUser({ user: { id: "u8", email: "ap@ms.dev", roles: ["viewer", "approver"] } });
  const approverPerms = getRolePermissions(approver);
  assert.equal(approverPerms.role, "Approver");
  assert.equal(approverPerms.canApproveReleases, true);
  assert.equal(approverPerms.canManageAccess, false);

  // Multi-role user object never downgrades when role is Viewer but roles contains approver
  assert.equal(
    getRolePermissions({ id: "u7", role: "Viewer", roles: ["approver"] }).role,
    "Approver",
  );

  // Refresh payload omitting role claims must not downgrade existing Admin
  const merged = mergeRefreshedAuthUser(admin, { user: { id: "u9", email: "a@ms.dev" } });
  assert.equal(merged?.role, "Admin");

  // Explicit role claim on refresh updates normally
  const demoted = mergeRefreshedAuthUser(admin, { user: { id: "u9", role: "viewer" } });
  assert.equal(demoted?.role, "Viewer");

  const anonPerms = getRolePermissions(null);
  assert.equal(anonPerms.role, "Viewer");
  assert.equal(anonPerms.canOperateLifecycle, false);
  assert.equal(anonPerms.canManageAccess, false);
});

test("authGeneration and updateAuthSessionIfCurrent guard against stale session mutations", () => {
  setAuthSession({
    accessToken: "tok_v1",
    user: { id: "u1", role: "Operator" },
  });
  const gen1 = getAuthGeneration();

  // In-place update preserves generation
  const updated = updateAuthSessionIfCurrent(gen1, (cur) => ({
    ...cur,
    accessToken: "tok_v2",
  }));
  assert.equal(updated, true);
  assert.equal(getAuthGeneration(), gen1);
  assert.equal(getAuthSession()?.accessToken, "tok_v2");

  // Full session replacement bumps generation and invalidates gen1 updates
  setAuthSession(null, { status: "unauthenticated" });
  const gen2 = getAuthGeneration();
  assert.ok(gen2 > gen1);

  const staleWrite = updateAuthSessionIfCurrent(gen1, (cur) => ({
    ...cur,
    accessToken: "tok_zombie",
  }));
  assert.equal(staleWrite, false);
  assert.equal(getAuthSession(), null);
});

test("redactSensitiveTokenText redacts API keys, client secrets, cookies, headers, and raw JWTs", () => {
  const jwt = makeJwt({ sub: "user-42", role: "admin" });
  const raw =
    `api_key=sk_live_987654 client_secret="shh_secret" Authorization: Basic abcdef== ` +
    `Cookie: session=cookieval https://api.example/x?api_key=qsecret&key=ksecret jwt=${jwt}`;
  const cleaned = redactSensitiveTokenText(raw);
  for (const leaked of ["sk_live_987654", "shh_secret", "abcdef==", "cookieval", "qsecret", "ksecret", jwt]) {
    assert.ok(!cleaned.includes(leaked), `Expected "${leaked}" to be redacted in: ${cleaned}`);
  }
  assert.ok(cleaned.includes("[REDACTED_JWT]"));
});

test("normalizeRole rejects readonly compound roles from escalating privileges", () => {
  assert.equal(normalizeRole("admin_readonly"), "Viewer");
  assert.equal(normalizeRole("read-only-approver"), "Viewer");
  assert.equal(normalizeRole("operator_read_only"), "Viewer");
  assert.equal(normalizeRole("readonly_admin"), "Viewer");
  assert.equal(normalizeRole(["admin_readonly", "viewer"]), "Viewer");
  assert.equal(normalizeRole(["read-only-admin", "approver"]), "Approver");
});

