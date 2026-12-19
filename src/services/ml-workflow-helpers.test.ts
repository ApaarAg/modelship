import assert from "node:assert/strict";
import test from "node:test";
import {
  computeRunComparison,
  deriveGateDecision,
  extractGateResults,
  extractMetricSeries,
  extractVerificationChecklist,
  formatBytes,
  isEvaluationTerminalStatus,
  isLowerBetterMetric,
  mapCandidateStatusDisplay,
  normalizeArtifacts,
  normalizeEvaluationJobState,
  paginateRecords,
  sanitizeOpaqueReference,
  sortRecords,
} from "./ml-workflow-helpers";

test("sanitizeOpaqueReference hides internal filesystem paths while preserving opaque IDs", () => {
  assert.equal(sanitizeOpaqueReference("/var/lib/modelship/artifacts/model.onnx"), undefined);
  assert.equal(sanitizeOpaqueReference("/home/ubuntu/runs/123/weights.pt"), undefined);
  assert.equal(sanitizeOpaqueReference("C:\\Users\\ml\\model.onnx"), undefined);
  assert.equal(sanitizeOpaqueReference("file:///tmp/model.bin"), undefined);
  assert.equal(sanitizeOpaqueReference("art_9f8e7d6c"), "art_9f8e7d6c");
});

test("normalizeArtifacts extracts names, formatted sizes, and hides internal disk paths", () => {
  const artifacts = normalizeArtifacts(
    [
      {
        id: "art-1",
        path: "/var/lib/modelship/store/fraud_v4.onnx",
        type: "application/onnx",
        size_bytes: 2_621_440,
        sha256: "abc123def456",
      },
      {
        artifact_id: "art-2",
        name: "eval-metrics.json",
        size_bytes: 512,
      },
    ],
    true,
  );
  assert.equal(artifacts.length, 2);
  assert.equal(artifacts[0].name, "fraud_v4.onnx");
  assert.equal(artifacts[0].sizeLabel, "2.50 MB");
  assert.equal(artifacts[0].opaqueRef, "art-1");
  assert.equal(artifacts[0].downloadable, true);
  assert.equal(artifacts[1].sizeLabel, "512 B");
  assert.equal(formatBytes(undefined), "—");
});

test("computeRunComparison aligns parameters, flags diffs, and never coerces missing metrics to zero", () => {
  const comparison = computeRunComparison([
    {
      run_id: "run-1",
      parameters: { lr: 0.001, optimizer: "adamw", layers: 4 },
      metrics: { accuracy: 0.94, f1: 0.91 },
    },
    {
      run_id: "run-2",
      parameters: { lr: 0.0005, optimizer: "adamw" },
      metrics: { accuracy: 0.96, roc_auc: 0.98 },
    },
  ]);

  assert.deepEqual(comparison.runIds, ["run-1", "run-2"]);
  const acc = comparison.metricRows.find((r) => r.metric === "accuracy");
  assert.equal(acc?.values["run-1"], 0.94);
  assert.equal(acc?.values["run-2"], 0.96);

  const f1 = comparison.metricRows.find((r) => r.metric === "f1");
  assert.equal(f1?.values["run-1"], 0.91);
  assert.equal(f1?.values["run-2"], undefined);

  const lr = comparison.parameterRows.find((p) => p.parameter === "lr");
  assert.equal(lr?.differs, true);
  const opt = comparison.parameterRows.find((p) => p.parameter === "optimizer");
  assert.equal(opt?.differs, false);
});

test("deriveGateDecision and extractGateResults never treat missing/pending/incomplete as PASS", () => {
  assert.equal(deriveGateDecision("PASSED"), "PASS");
  assert.equal(deriveGateDecision("FAILED"), "FAIL");
  assert.equal(deriveGateDecision("pending"), "INCOMPLETE");
  assert.equal(deriveGateDecision(undefined), "INCOMPLETE");
  assert.equal(deriveGateDecision(false), "FAIL");

  const gates = extractGateResults({
    quality_gate_results: [
      { name: "accuracy_floor", status: "passed", measured: 0.95, threshold: 0.9 },
      { name: "latency_p95", status: "failed", measured: 48, threshold: 35, reason: "Exceeded p95 latency" },
      { name: "calibration_drift", status: "incomplete" },
    ],
  });
  assert.equal(gates.length, 3);
  assert.equal(gates[0].decision, "PASS");
  assert.equal(gates[1].decision, "FAIL");
  assert.equal(gates[2].decision, "INCOMPLETE");
});

test("extractVerificationChecklist, candidate status mapping, and job polling transitions behave accurately", () => {
  const checks = extractVerificationChecklist({
    sha256: "deadbeef",
    artifact_integrity_status: "verified",
  });
  assert.equal(checks.length, 1);
  assert.equal(checks[0].status, "PASS");

  assert.equal(mapCandidateStatusDisplay("verified").label, "Verified");
  assert.equal(mapCandidateStatusDisplay("queued").tone, "pending");
  assert.equal(normalizeEvaluationJobState("in_progress"), "running");
  assert.equal(isEvaluationTerminalStatus("running"), false);
  assert.equal(isEvaluationTerminalStatus("completed"), true);
  assert.equal(isEvaluationTerminalStatus("failed"), true);
});

test("extractMetricSeries, sortRecords, and paginateRecords stay deterministic", () => {
  const series = extractMetricSeries({
    metric_history: [
      { epoch: 1, train_loss: 0.42, val_loss: 0.48 },
      { epoch: 2, train_loss: 0.21, val_loss: 0.29 },
    ],
  });
  assert.equal(series.length, 2);
  assert.equal(series[0].step, 1);

  const sorted = sortRecords(
    [{ name: "b", score: 10 }, { name: "a", score: 20 }],
    "score",
    "desc",
    (r, k) => (k === "score" ? Number(r.score) : String(r.name)),
  );
  assert.equal(sorted[0].name, "a");

  const paged = paginateRecords([1, 2, 3, 4, 5], 2, 2);
  assert.deepEqual(paged.pageRows, [3, 4]);
  assert.equal(paged.totalPages, 3);
  assert.equal(paged.currentPage, 2);
});

test("isLowerBetterMetric classifies loss, error, latency, and drift metrics accurately", () => {
  for (const name of ["loss", "val_loss", "rmse", "mae", "mape", "latency_p95", "psi", "feature_drift", "fpr", "brier_score"]) {
    assert.equal(isLowerBetterMetric(name), true, `Expected "${name}" to be lower-is-better`);
  }
  for (const name of ["accuracy", "f1", "roc_auc", "precision", "recall", "throughput"]) {
    assert.equal(isLowerBetterMetric(name), false, `Expected "${name}" to be higher-is-better`);
  }
});

