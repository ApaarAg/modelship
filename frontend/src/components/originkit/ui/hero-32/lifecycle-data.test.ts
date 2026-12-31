import test from "node:test";
import assert from "node:assert/strict";
import {
  LIFECYCLE_STAGES,
  LIFECYCLE_TRACKS,
  computePipelineProgress,
  getAdjacentStageIndex,
  getFirstStageIndexForTrack,
  getStagesForTrack,
  getTrackIndexForStage,
  splitLifecycleRows,
} from "./lifecycle-data";

const EXPECTED_STAGE_LABELS = [
  "Train",
  "Experiment",
  "Candidate",
  "Quality Gate",
  "Release",
  "Sign",
  "Promote",
  "Export",
  "Package",
  "Deploy",
  "Predict",
  "Monitor",
  "Alert",
  "Rollback",
];

test("LIFECYCLE_STAGES defines all 14 stages in exact sequence", () => {
  assert.equal(LIFECYCLE_STAGES.length, 14);
  assert.deepEqual(
    LIFECYCLE_STAGES.map((s) => s.label),
    EXPECTED_STAGE_LABELS,
  );
  LIFECYCLE_STAGES.forEach((stage, idx) => {
    assert.equal(stage.index, idx);
    assert.ok(stage.summary.length > 10);
    assert.ok(stage.command.startsWith("modelship "));
  });
});

test("getAdjacentStageIndex wraps cleanly across bounds", () => {
  assert.equal(getAdjacentStageIndex(0, -1), 13);
  assert.equal(getAdjacentStageIndex(13, 1), 0);
  assert.equal(getAdjacentStageIndex(3, 1), 4);
  assert.equal(getAdjacentStageIndex(3, -1), 2);
});

test("computePipelineProgress normalizes active index cleanly between 0 and 1", () => {
  assert.equal(computePipelineProgress(0), 0);
  assert.equal(computePipelineProgress(13), 1);
  assert.ok(computePipelineProgress(6) > 0.45 && computePipelineProgress(6) < 0.5);
  assert.equal(computePipelineProgress(-5), 0);
  assert.equal(computePipelineProgress(99), 1);
});

test("splitLifecycleRows divides stages cleanly into two balanced rows of 7", () => {
  const [top, bottom] = splitLifecycleRows();
  assert.equal(top.length, 7);
  assert.equal(bottom.length, 7);
  assert.equal(top[0].label, "Train");
  assert.equal(top[6].label, "Promote");
  assert.equal(bottom[0].label, "Export");
  assert.equal(bottom[6].label, "Rollback");
});

test("LIFECYCLE_TRACKS partitions all 14 stages in order", () => {
  assert.equal(LIFECYCLE_TRACKS.length, 5);
  const flattened = LIFECYCLE_TRACKS.flatMap((t) => [...t.stageIndices]);
  assert.deepEqual(flattened, [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]);
  assert.equal(getTrackIndexForStage(0), 0);
  assert.equal(getTrackIndexForStage(3), 1);
  assert.equal(getTrackIndexForStage(5), 2);
  assert.equal(getTrackIndexForStage(9), 3);
  assert.equal(getTrackIndexForStage(12), 4);
  assert.equal(getFirstStageIndexForTrack(2), 4);
  assert.equal(getStagesForTrack(4).length, 4);
});
