import assert from "node:assert/strict";
import test from "node:test";
import { evaluateRouteProtection, safeConsoleReturnPath } from "./route-protection";
import { getRolePermissions } from "./rbac";

test("evaluateRouteProtection allows unconfigured local preview", () => {
  const decision = evaluateRouteProtection({
    hasBaseUrl: false,
    isLoadingSpec: false,
    openApiError: null,
    capabilities: { specLoaded: false, auth: {} },
    session: null,
    permissions: getRolePermissions(null),
  });
  assert.equal(decision.action, "allow");
});

test("evaluateRouteProtection fails closed when OpenAPI discovery fails", () => {
  const decision = evaluateRouteProtection({
    hasBaseUrl: true,
    isLoadingSpec: false,
    openApiError: new Error("Network error"),
    capabilities: { specLoaded: false, auth: {} },
    session: null,
    permissions: getRolePermissions(null),
  });
  assert.equal(decision.action, "spec_unavailable");

  const unloaded = evaluateRouteProtection({
    hasBaseUrl: true,
    isLoadingSpec: false,
    openApiError: null,
    capabilities: { specLoaded: false, auth: {} },
    session: null,
    permissions: getRolePermissions(null),
  });
  assert.equal(unloaded.action, "spec_unavailable");
});

test("evaluateRouteProtection redirects when auth is required and enforces Admin vs Approver", () => {
  const redirect = evaluateRouteProtection({
    hasBaseUrl: true,
    isLoadingSpec: false,
    openApiError: null,
    capabilities: { specLoaded: true, auth: { requiresAnyAuth: true } },
    session: null,
    permissions: getRolePermissions(null),
  });
  assert.equal(redirect.action, "redirect_login");

  const approverOnAdmin = evaluateRouteProtection({
    hasBaseUrl: true,
    isLoadingSpec: false,
    openApiError: null,
    capabilities: { specLoaded: true, auth: { requiresAnyAuth: true } },
    session: { accessToken: "t", user: { id: "u1", role: "Approver" } },
    permissions: getRolePermissions({ id: "u1", role: "Approver" }),
    requireAdmin: true,
  });
  assert.equal(approverOnAdmin.action, "forbidden");

  const adminOnAdmin = evaluateRouteProtection({
    hasBaseUrl: true,
    isLoadingSpec: false,
    openApiError: null,
    capabilities: { specLoaded: true, auth: { requiresAnyAuth: true } },
    session: { accessToken: "t", user: { id: "u2", role: "Admin" } },
    permissions: getRolePermissions({ id: "u2", role: "Admin" }),
    requireAdmin: true,
  });
  assert.equal(adminOnAdmin.action, "allow");
});

test("evaluateRouteProtection allows open backend only when OpenAPI succeeded without auth requirements", () => {
  const openDecision = evaluateRouteProtection({
    hasBaseUrl: true,
    isLoadingSpec: false,
    openApiError: null,
    capabilities: { specLoaded: true, auth: { requiresAnyAuth: false } },
    session: null,
    permissions: getRolePermissions(null),
  });
  assert.equal(openDecision.action, "allow");
});

test("safeConsoleReturnPath restricts post-login redirects strictly to internal /console paths", () => {
  assert.equal(safeConsoleReturnPath("/console"), "/console");
  assert.equal(safeConsoleReturnPath("/console/models?tab=1"), "/console/models?tab=1");
  assert.equal(safeConsoleReturnPath("/console?filter=active"), "/console?filter=active");

  assert.equal(safeConsoleReturnPath("//evil.com/console"), "/console");
  assert.equal(safeConsoleReturnPath("https://evil.com/console"), "/console");
  assert.equal(safeConsoleReturnPath("/console\\evil"), "/console");
  assert.equal(safeConsoleReturnPath("/other-route"), "/console");
  assert.equal(safeConsoleReturnPath("/consoleevil"), "/console");
  assert.equal(safeConsoleReturnPath(""), "/console");
  assert.equal(safeConsoleReturnPath(null), "/console");
});

