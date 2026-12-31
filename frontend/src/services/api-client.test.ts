import assert from "node:assert/strict";
import test from "node:test";
import {
  ApiClientError,
  apiRequest,
  buildLoginRequest,
  classifyHealthPayload,
  fetchArtifactBlob,
  normalizeCollectionPayload,
  probeApiHealth,
  sanitizeDownloadFilename,
} from "./api-client";
import { getAuthSnapshot, setAuthSession } from "./auth-store";
import {
  clearStoredApiConfig,
  normalizeBaseUrl,
  saveApiConfig,
  validateHttpBaseUrl,
} from "./api-config";

const withStubWindow = async (fn: () => Promise<void>) => {
  const originalFetch = globalThis.fetch;
  const store = new Map<string, string>();
  const prevWindow = (globalThis as { window?: unknown }).window;
  (globalThis as { window: unknown }).window = {
    location: { origin: "http://127.0.0.1:3000" },
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => {
        store.set(k, v);
      },
      removeItem: (k: string) => {
        store.delete(k);
      },
    },
  };

  try {
    await fn();
  } finally {
    globalThis.fetch = originalFetch;
    clearStoredApiConfig();
    setAuthSession(null);
    if (prevWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = prevWindow;
    }
  }
};

const makeJwt = (payload: Record<string, unknown>): string => {
  const h = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const p = Buffer.from(JSON.stringify(payload)).toString("base64url");
  return `${h}.${p}.signature`;
};

test("apiRequest rotates refresh token once on 401 and retries with new access token", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "stale_access_token",
      refreshToken: "initial_refresh_token",
      user: { id: "u1", role: "Operator" },
    });

    let refreshCalls = 0;
    let protectedCalls = 0;

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        return new Response(
          JSON.stringify({
            access_token: "fresh_access_token",
            refresh_token: "rotated_refresh_token",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/api/v1/experiments")) {
        protectedCalls += 1;
        const headers = new Headers(init?.headers);
        const authHeader = headers.get("Authorization");
        if (authHeader === "Bearer stale_access_token") {
          return new Response(JSON.stringify({ detail: "Token expired" }), {
            status: 401,
            headers: { "Content-Type": "application/json" },
          });
        }
        assert.equal(authHeader, "Bearer fresh_access_token");
        return new Response(JSON.stringify({ items: [{ id: "exp-1" }] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const result = await apiRequest<{ items: Array<{ id: string }> }>("/api/v1/experiments", {
      refreshPath: "/api/v1/auth/refresh",
    });

    assert.equal(refreshCalls, 1);
    assert.equal(protectedCalls, 2);
    assert.equal(result.data.items[0]?.id, "exp-1");
    assert.equal(getAuthSnapshot().session?.refreshToken, "rotated_refresh_token");
  });
});

test("apiRequest clears tokens and marks session revoked when refresh fails with revocation error", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "stale_token",
      refreshToken: "revoked_rt_secret",
      user: { id: "u1", role: "Operator" },
    });

    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        return new Response(JSON.stringify({ detail: "Refresh token revoked" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ detail: "Unauthorized" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await assert.rejects(
      () => apiRequest("/api/v1/experiments", { refreshPath: "/api/v1/auth/refresh" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.code, "SESSION_REVOKED");
        return true;
      },
    );
    const snap = getAuthSnapshot();
    assert.equal(snap.session, null);
    assert.equal(snap.status, "revoked");
  });
});

test("apiRequest aborts immediately when proactive refresh fails without issuing downstream call", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    const expiredJwt = makeJwt({ sub: "u1", exp: Math.floor((Date.now() - 60_000) / 1000) });
    setAuthSession({
      accessToken: expiredJwt,
      refreshToken: "bad_refresh",
      user: { id: "u1", role: "Admin" },
    });

    let downstreamCalls = 0;
    let refreshCalls = 0;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        return new Response(JSON.stringify({ detail: "Expired" }), { status: 401 });
      }
      downstreamCalls += 1;
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }) as typeof fetch;

    await assert.rejects(
      () => apiRequest("/api/v1/models", { refreshPath: "/api/v1/auth/refresh" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.status, 401);
        assert.equal(err.code, "SESSION_EXPIRED");
        return true;
      },
    );
    assert.equal(refreshCalls, 1);
    assert.equal(downstreamCalls, 0);
    assert.equal(getAuthSnapshot().session, null);
  });
});

test("apiRequest supports cookie-only refresh without JSON Content-Type when no refreshToken body exists", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "",
      cookieMode: true,
      user: { id: "u1", email: "admin@ms.dev", role: "Admin" },
    });

    let protectedCalls = 0;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        assert.equal(init?.credentials, "include");
        assert.equal(init?.body, undefined);
        const h = new Headers(init?.headers);
        assert.equal(h.get("Content-Type"), null);
        // Simulate cookie refresh returning minimal user object without role claim
        return new Response(JSON.stringify({ user: { id: "u1", email: "admin@ms.dev" } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      protectedCalls += 1;
      assert.equal(init?.credentials, "include");
      if (protectedCalls === 1) {
        return new Response(JSON.stringify({ detail: "Expired" }), { status: 401 });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    }) as typeof fetch;

    await apiRequest("/api/v1/models", { refreshPath: "/api/v1/auth/refresh" });
    assert.equal(protectedCalls, 2);
    assert.equal(getAuthSnapshot().session?.cookieMode, true);
    assert.equal(getAuthSnapshot().session?.user?.role, "Admin");
  });
});

test("fetchArtifactBlob never sends bearer tokens or cookies to external origins", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "super_secret_bearer_token",
      refreshToken: "secret_rt",
      user: { id: "u1", role: "Operator" },
    });

    let refreshCalled = false;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/refresh")) {
        refreshCalled = true;
      }
      assert.ok(url.startsWith("https://storage.example.com/"));
      const headers = new Headers(init?.headers);
      assert.equal(headers.get("Authorization"), null);
      assert.equal(init?.credentials, "omit");
      return new Response("binary-content", { status: 200 });
    }) as typeof fetch;

    const blob = await fetchArtifactBlob({
      artifactId: "art-1",
      directUrl: "https://storage.example.com/bucket/model.bin?X-Amz-Signature=abc123",
      refreshPath: "/api/v1/auth/refresh",
    });
    assert.equal(await blob.text(), "binary-content");
    assert.equal(refreshCalled, false);
  });
});

test("fetchArtifactBlob does not refresh on external 401 and redacts sensitive error text", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "secret_token_abc",
      refreshToken: "rt_abc",
      user: { id: "u1", role: "Operator" },
    });

    let refreshCalled = false;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      if (String(input).includes("/auth/refresh")) refreshCalled = true;
      return new Response("Denied for Bearer secret_token_abc on ?X-Amz-Signature=sig999", {
        status: 401,
      });
    }) as typeof fetch;

    await assert.rejects(
      () =>
        fetchArtifactBlob({
          artifactId: "art-1",
          directUrl: "https://cdn.external.example/model.onnx",
          refreshPath: "/api/v1/auth/refresh",
        }),
      (err: unknown) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.status, 401);
        assert.ok(!err.message.includes("secret_token_abc"));
        assert.ok(!err.message.includes("sig999"));
        return true;
      },
    );
    assert.equal(refreshCalled, false);
    assert.ok(getAuthSnapshot().session);
  });
});

test("fetchArtifactBlob sends bearer token and refreshes once for same-origin API artifacts", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "old_tok",
      refreshToken: "rt_1",
      user: { id: "u1", role: "Operator" },
    });

    let refreshCalls = 0;
    let dlCalls = 0;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        return new Response(JSON.stringify({ access_token: "new_tok" }), { status: 200 });
      }
      dlCalls += 1;
      const auth = new Headers(init?.headers).get("Authorization");
      if (auth === "Bearer old_tok") {
        return new Response(JSON.stringify({ detail: "Expired" }), { status: 401 });
      }
      assert.equal(auth, "Bearer new_tok");
      return new Response("weights-data", { status: 200 });
    }) as typeof fetch;

    const blob = await fetchArtifactBlob({
      artifactId: "art-9",
      op: {
        id: "GET:/api/v1/artifacts/{artifact_id}/download",
        path: "/api/v1/artifacts/{artifact_id}/download",
        method: "GET",
        tags: [],
        parameters: [],
        requiresAuth: true,
        responses: {},
      },
      refreshPath: "/api/v1/auth/refresh",
    });
    assert.equal(await blob.text(), "weights-data");
    assert.equal(refreshCalls, 1);
    assert.equal(dlCalls, 2);
  });
});

test("fetchArtifactBlob rejects unsafe URL schemes and sanitizeDownloadFilename strips traversal", async () => {
  await withStubWindow(async () => {
    await assert.rejects(
      () => fetchArtifactBlob({ artifactId: "1", directUrl: "javascript:alert(1)" }),
      (err: unknown) => err instanceof ApiClientError && err.code === "INVALID_URL",
    );
    assert.equal(sanitizeDownloadFilename("../../etc/passwd\n"), "passwd");
    assert.equal(sanitizeDownloadFilename(".."), "artifact");
  });
});

test("buildLoginRequest constructs schema-accurate payloads without sending duplicate identifier fields", () => {
  const emailOnly = buildLoginRequest(
    {
      requestBodyContentType: "application/json",
      requestBodySchema: {
        type: "object",
        properties: { email: { type: "string" }, password: { type: "string" } },
        required: ["email", "password"],
      },
    },
    "eng@modelship.dev",
    "pw",
    { usesCookies: true },
  );
  assert.deepEqual(emailOnly.body, { email: "eng@modelship.dev", password: "pw" });
  assert.equal(emailOnly.credentials, "include");

  const oneOfLogin = buildLoginRequest(
    {
      requestBodyContentType: "application/json",
      requestBodySchema: {
        oneOf: [
          { type: "object", properties: { email: { type: "string" }, password: { type: "string" } } },
          { type: "object", properties: { username: { type: "string" }, password: { type: "string" } } },
        ],
      },
    },
    "alice",
    "pw",
  );
  assert.deepEqual(oneOfLogin.body, { username: "alice", password: "pw" });

  const formLogin = buildLoginRequest(
    {
      requestBodyContentType: "application/x-www-form-urlencoded",
      requestBodySchema: {
        type: "object",
        properties: {
          username: { type: "string" },
          password: { type: "string" },
          grant_type: { type: "string", const: "password" },
        },
        required: ["username", "password", "grant_type"],
      },
    },
    "alice",
    "pw",
  );
  assert.equal(formLogin.body, "username=alice&password=pw&grant_type=password");
  assert.equal(formLogin.headers["Content-Type"], "application/x-www-form-urlencoded");

  assert.throws(() =>
    buildLoginRequest(
      {
        requestBodyContentType: "application/json",
        requestBodySchema: {
          type: "object",
          properties: { api_key: { type: "string" } },
        },
      },
      "alice",
      "pw",
    ),
  );
});

test("probeApiHealth skips auth headers/cookies and validates health payload status", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "must_not_leak_to_health",
      user: { id: "u1", role: "Admin" },
    });

    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      assert.equal(headers.get("Authorization"), null);
      assert.equal(init?.credentials, "omit");
      return new Response(JSON.stringify({ status: "unhealthy", checks: { db: { status: "down" } } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    const degraded = await probeApiHealth("/health");
    assert.equal(degraded.status, "degraded");

    assert.equal(classifyHealthPayload({ status: "ok" }, 200, 12).status, "connected");
    assert.equal(classifyHealthPayload({ ok: true }, 200, 12).status, "connected");
    assert.equal(classifyHealthPayload(null, 204, 8).status, "connected");
    assert.equal(classifyHealthPayload({ ok: false }, 200, 12).status, "degraded");
    assert.equal(classifyHealthPayload({ checks: { db: { status: "down" } } }, 200, 12).status, "degraded");
    assert.equal(classifyHealthPayload("<!doctype html><html></html>", 200, 12).status, "degraded");
    assert.equal(classifyHealthPayload({ foo: "bar" }, 200, 12).status, "degraded");
  });
});

test("apiRequest discards stale refresh responses if user logs out mid-flight", async () => {
  await withStubWindow(async () => {
    saveApiConfig({ baseUrl: "http://127.0.0.1:8000" });
    setAuthSession({
      accessToken: "expiring_tok",
      refreshToken: "rt_orig",
      user: { id: "u1", role: "Operator" },
    });

    let resolveRefresh!: (r: Response) => void;
    globalThis.fetch = ((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        return new Promise<Response>((resolve) => {
          resolveRefresh = resolve;
        });
      }
      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Expired" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }) as typeof fetch;

    const reqPromise = apiRequest("/api/v1/models", { refreshPath: "/api/v1/auth/refresh" });
    await new Promise((r) => setTimeout(r, 15));

    // User logs out while refresh is still in flight
    setAuthSession(null, { status: "unauthenticated" });

    resolveRefresh(
      new Response(JSON.stringify({ access_token: "zombie_tok", refresh_token: "zombie_rt" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await assert.rejects(
      () => reqPromise,
      (err: unknown) => err instanceof ApiClientError && err.status === 401,
    );
    assert.equal(getAuthSnapshot().session, null);
    assert.equal(getAuthSnapshot().status, "unauthenticated");
  });
});

test("normalizeCollectionPayload supports domain-specific collection envelope keys", () => {
  const keys = [
    "versions",
    "artifacts",
    "evaluations",
    "exports",
    "metrics",
    "jobs",
    "tasks",
    "audit_logs",
    "auditLogs",
    "logs",
    "events",
  ];
  for (const key of keys) {
    const out = normalizeCollectionPayload({ [key]: [{ id: `row-${key}` }], total: 1 });
    assert.equal(out.items.length, 1, `Expected 1 item for key "${key}"`);
    assert.equal(out.items[0].id, `row-${key}`);
    assert.equal(out.total, 1);
  }
});

test("validateHttpBaseUrl and normalizeBaseUrl reject unsafe URL schemes", () => {
  assert.equal(validateHttpBaseUrl("").valid, true);
  assert.equal(validateHttpBaseUrl("https://api.modelship.dev/").normalized, "https://api.modelship.dev");
  assert.equal(validateHttpBaseUrl("http://127.0.0.1:8000").valid, true);

  for (const bad of ["javascript:alert(1)", "ftp://example.com", "file:///etc/passwd", "data:text/html,hi", "not-a-url"]) {
    assert.equal(validateHttpBaseUrl(bad).valid, false, `Expected "${bad}" to be invalid`);
    assert.equal(normalizeBaseUrl(bad), "", `Expected normalizeBaseUrl("${bad}") to return empty string`);
  }
});

test("saveApiConfig persists inferenceBaseUrl and defaults healthPath to /health/ready", async () => {
  await withStubWindow(async () => {
    const saved = saveApiConfig({
      baseUrl: "http://127.0.0.1:8001",
      inferenceBaseUrl: "http://127.0.0.1:8000/",
    });
    assert.equal(saved.baseUrl, "http://127.0.0.1:8001");
    assert.equal(saved.inferenceBaseUrl, "http://127.0.0.1:8000");
    assert.equal(saved.healthPath, "/health/ready");
    assert.equal(saved.openApiPath, "/openapi.json");
  });
});

