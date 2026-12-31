import test from "node:test";
import assert from "node:assert/strict";
import {
  ARCHITECTURE_LAYERS,
  getAdjacentLayerIndex,
  getDefaultComponentForLayer,
} from "./architecture-data";

test("ARCHITECTURE_LAYERS defines all four required layers and exact components", () => {
  assert.equal(ARCHITECTURE_LAYERS.length, 4);
  assert.deepEqual(
    ARCHITECTURE_LAYERS.map((l) => l.title),
    [
      "Developer Interface",
      "Control Plane",
      "Artifact & Release Infrastructure",
      "Runtime & Operations",
    ],
  );

  assert.deepEqual(
    ARCHITECTURE_LAYERS[0].components.map((c) => c.name),
    ["CLI", "Python SDK", "REST API"],
  );
  assert.deepEqual(
    ARCHITECTURE_LAYERS[1].components.map((c) => c.name),
    [
      "Authentication and RBAC",
      "Experiment and run management",
      "Candidate verification",
      "Release management",
      "Promotion authorization",
      "Deployment management",
      "Monitoring and audit APIs",
    ],
  );
  assert.deepEqual(
    ARCHITECTURE_LAYERS[2].components.map((c) => c.name),
    [
      "Model artifacts",
      "Candidate manifests",
      "SHA-256 integrity verification",
      "Signed release receipts",
      "ONNX export packages",
      "Deployment packages",
    ],
  );
  assert.deepEqual(
    ARCHITECTURE_LAYERS[3].components.map((c) => c.name),
    [
      "ONNX Runtime",
      "FastAPI serving",
      "PostgreSQL persistence",
      "Prediction records",
      "Monitoring",
      "Drift detection",
      "Alerts and rollback",
    ],
  );
});

test("getAdjacentLayerIndex wraps across all four layers", () => {
  assert.equal(getAdjacentLayerIndex(0, -1), 3);
  assert.equal(getAdjacentLayerIndex(3, 1), 0);
  assert.equal(getAdjacentLayerIndex(1, 1), 2);
  assert.equal(getAdjacentLayerIndex(2, -1), 1);
});

test("getDefaultComponentForLayer returns the primary node for clamped indices", () => {
  assert.equal(getDefaultComponentForLayer(-2).name, "CLI");
  assert.equal(getDefaultComponentForLayer(3).name, "ONNX Runtime");
  assert.equal(getDefaultComponentForLayer(99).name, "ONNX Runtime");
});
