import assert from "node:assert/strict";
import test from "node:test";
import { buildMutationInvalidationKeys, consoleQueryKeys } from "./console-query-keys";

test("buildMutationInvalidationKeys scopes keys with baseUrl and avoids global ['console'] invalidation", () => {
  const baseUrl = "http://127.0.0.1:8000";
  const keys = buildMutationInvalidationKeys(
    baseUrl,
    ["candidates", "overview-candidates", "candidates"],
    ["candidate-detail", "candidate-gates"],
  );

  assert.deepEqual(keys, [
    ["console", "collection", baseUrl, "candidates"],
    ["console", "collection", baseUrl, "overview-candidates"],
    ["console", "detail", baseUrl, "candidate-detail"],
    ["console", "detail", baseUrl, "candidate-gates"],
  ]);

  // Verify prefix alignment with actual collection and detail query keys
  const colKey = consoleQueryKeys.collection(baseUrl, "candidates", "GET:/api/v1/candidates", { page: 1 });
  assert.deepEqual(colKey.slice(0, 4), keys[0]);

  const detKey = consoleQueryKeys.detail(baseUrl, "candidate-detail", "GET:/api/v1/candidates/{id}", { id: "c1" });
  assert.deepEqual(detKey.slice(0, 4), keys[2]);

  // Ensure global ["console"] key is never emitted
  assert.ok(!keys.some((k) => k.length === 1 && k[0] === "console"));
});
