import test from "node:test";
import assert from "node:assert/strict";
import { PLATFORM_CAPABILITIES, getAdjacentCapabilityIndex } from "./platform-data";

const EXPECTED_TITLES = [
  "Experiment Management",
  "Model Verification",
  "Release Engineering",
  "Model Export",
  "Deployment & Serving",
  "Monitoring & Rollback",
];

test("PLATFORM_CAPABILITIES defines all 6 capabilities in exact sequence", () => {
  assert.equal(PLATFORM_CAPABILITIES.length, 6);
  assert.deepEqual(
    PLATFORM_CAPABILITIES.map((c) => c.title),
    EXPECTED_TITLES,
  );
  PLATFORM_CAPABILITIES.forEach((cap, idx) => {
    assert.equal(cap.index, idx);
    assert.equal(cap.code, String(idx + 1).padStart(2, "0"));
    assert.ok(cap.description.length > 20);
    assert.ok(cap.cliCommand.startsWith("modelship "));
  });
});

test("getAdjacentCapabilityIndex wraps cleanly across bounds", () => {
  assert.equal(getAdjacentCapabilityIndex(0, -1), 5);
  assert.equal(getAdjacentCapabilityIndex(5, 1), 0);
  assert.equal(getAdjacentCapabilityIndex(2, 1), 3);
  assert.equal(getAdjacentCapabilityIndex(2, -1), 1);
});
