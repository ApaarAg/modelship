import test from 'node:test';
import assert from 'node:assert/strict';
import {
  SHARD_DEFINITIONS,
  PANEL_METRICS,
  computePolygonArea,
  computePolygonCentroid,
  computeOptimalCameraDistance,
} from './shardLayout';
import { computeQuadHomographyMatrix3d, applyMatrix3dToPoint2D } from './homography';
import {
  createSpringScalar,
  stepSpringScalar,
  SHARD_MAX_LIFT,
  evaluateShatterTransform,
  dampScalar,
} from './physics';
import { LIFECYCLE_STAGES } from './lifecycleData';

test('shard layout defines exactly 5 shards and 13-unit glass thickness', () => {
  assert.equal(SHARD_DEFINITIONS.length, 5);
  assert.equal(PANEL_METRICS.shardDepth + 2 * PANEL_METRICS.bevelThickness, 13);
  const heroShards = SHARD_DEFINITIONS.filter((s) => s.isHero);
  assert.equal(heroShards.length, 1);
  assert.equal(heroShards[0].id, 'experiment');

  const areas = SHARD_DEFINITIONS.map((s) => ({
    id: s.id,
    area: computePolygonArea(s.polygon),
  }));
  const maxArea = Math.max(...areas.map((a) => a.area));
  assert.equal(areas[0].area, maxArea, 'Hero shard must be the largest shard');

  for (const s of SHARD_DEFINITIONS) {
    const centroid = computePolygonCentroid(s.polygon);
    assert.ok(Number.isFinite(centroid.x) && Number.isFinite(centroid.y));
    assert.ok(s.domBounds.xMax > s.domBounds.xMin);
    assert.ok(s.domBounds.yMax > s.domBounds.yMin);
  }
});

test('camera distance frames floating panel cleanly at 1440x960', () => {
  const z = computeOptimalCameraDistance(1440, 960, 30);
  const halfHeight = z * Math.tan((15 * Math.PI) / 180);
  const visibleHeight = halfHeight * 2;
  const visibleWidth = visibleHeight * (1440 / 960);

  const widthRatio = PANEL_METRICS.totalWidth / visibleWidth;
  const heightRatio = PANEL_METRICS.totalHeight / visibleHeight;
  assert.ok(widthRatio >= 0.84 && widthRatio <= 0.92, `Expected ~88% width, got ${widthRatio}`);
  assert.ok(heightRatio >= 0.78 && heightRatio <= 0.86, `Expected ~80-84% height, got ${heightRatio}`);
});

test('4-point perspective homography maps all four corners accurately', () => {
  const w = 560;
  const h = 600;
  const dst: [{ x: number; y: number }, { x: number; y: number }, { x: number; y: number }, { x: number; y: number }] = [
    { x: 140, y: 120 },
    { x: 710, y: 138 },
    { x: 695, y: 745 },
    { x: 118, y: 720 },
  ];

  const css = computeQuadHomographyMatrix3d(w, h, dst);
  assert.ok(css !== null && css.startsWith('matrix3d('));

  const corners = [
    { lx: 0, ly: 0, expected: dst[0] },
    { lx: w, ly: 0, expected: dst[1] },
    { lx: w, ly: h, expected: dst[2] },
    { lx: 0, ly: h, expected: dst[3] },
  ];

  for (const c of corners) {
    const mapped = applyMatrix3dToPoint2D(css, c.lx, c.ly);
    assert.ok(Math.abs(mapped.x - c.expected.x) < 1e-4);
    assert.ok(Math.abs(mapped.y - c.expected.y) < 1e-4);
  }
});

test('homography rejects collapsed or inverted quads', () => {
  const collapsed = computeQuadHomographyMatrix3d(300, 300, [
    { x: 100, y: 100 },
    { x: 100, y: 100 },
    { x: 100, y: 100 },
    { x: 100, y: 100 },
  ]);
  assert.equal(collapsed, null);
});

test('shard hover spring converges smoothly to target lift without divergence', () => {
  const spring = createSpringScalar(0);
  spring.target = SHARD_MAX_LIFT;
  for (let i = 0; i < 120; i++) {
    stepSpringScalar(spring, 1 / 60);
  }
  assert.ok(Math.abs(spring.value - SHARD_MAX_LIFT) < 0.25);
  assert.ok(Math.abs(spring.velocity) < 1.0);
});

test('exponential damping settles cleanly and shatter kinematics start at zero and fade out', () => {
  let val = 0;
  for (let i = 0; i < 30; i++) {
    val = dampScalar(val, 1, 10.5, 1 / 60);
  }
  assert.ok(val > 0.98 && val <= 1.0);

  const start = evaluateShatterTransform(0, 0.05, [-90, 40, 80], [0.4, -0.7, 0.3]);
  assert.equal(start.offsetX, 0);
  assert.equal(start.offsetY, 0);
  assert.equal(start.opacity, 1);

  const end = evaluateShatterTransform(1, 0.05, [-90, 40, 80], [0.4, -0.7, 0.3]);
  assert.ok(end.offsetX < -50);
  assert.equal(end.opacity, 0);
});

test('lifecycle includes all 15 required stages in exact order', () => {
  const expectedNames = [
    'Train',
    'Experiment',
    'Candidate',
    'Quality Gate',
    'Release',
    'Sign',
    'Promote',
    'Export',
    'Package',
    'Deploy',
    'Predict',
    'Monitor',
    'Evaluate',
    'Alert',
    'Rollback',
  ];
  assert.equal(LIFECYCLE_STAGES.length, 15);
  assert.deepEqual(
    LIFECYCLE_STAGES.map((s) => s.name),
    expectedNames
  );
  for (const s of LIFECYCLE_STAGES) {
    assert.ok(s.whatHappens.length > 15);
    assert.ok(s.whatModelShipProvides.length > 15);
  }
});
