import assert from "node:assert/strict";
import test from "node:test";
import { apiRequest } from "./api-client";
import { getAuthSnapshot, setAuthSession } from "./auth-store";
import { saveApiConfig, clearStoredApiConfig } from "./api-config";

test("apiRequest rotates refresh token once on 401 and retries with new access token", async () => {
  const originalFetch = globalThis.fetch;
  // Stub window localStorage cleanly in Node for api-config
  const store = new Map<string, string>();
  const prevWindow = (globalThis as { window?: unknown }).window;
  (globalThis as { window: unknown }).window = {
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
});

test("apiRequest clears tokens and marks session revoked when refresh fails with revocation error", async () => {
  const originalFetch = globalThis.fetch;
  const store = new Map<string, string>();
  const prevWindow = (globalThis as { window?: unknown }).window;
  (globalThis as { window: unknown }).window = {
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

    await assert.rejects(() =>
      apiRequest("/api/v1/experiments", { refreshPath: "/api/v1/auth/refresh" }),
    );
    const snap = getAuthSnapshot();
    assert.equal(snap.session, null);
    assert.equal(snap.status, "revoked");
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
});
