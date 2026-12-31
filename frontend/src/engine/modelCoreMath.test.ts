import test from 'node:test';
import assert from 'node:assert/strict';
import {
  clampLabelPosition,
  computeCoreCameraDistance,
  evaluateOrbitPosition,
  generateNeuralCoreGraph,
  LIFECYCLE_ORBIT_STAGES,
} from './modelCoreMath';

test('LIFECYCLE_ORBIT_STAGES defines all 5 ModelShip lifecycle stages', () => {
  assert.deepEqual(
    LIFECYCLE_ORBIT_STAGES.map((s) => s.label),
    ['Experiment', 'Validate', 'Release', 'Deploy', 'Monitor']
  );
  assert.equal(LIFECYCLE_ORBIT_STAGES.length, 5);
});

test('generateNeuralCoreGraph places all nodes strictly within cube bounds and builds valid edges', () => {
  const halfBound = 0.58;
  const graph = generateNeuralCoreGraph(4207, halfBound);
  assert.ok(graph.nodes.length >= 25);
  assert.ok(graph.edges.length >= 30);

  for (const node of graph.nodes) {
    assert.ok(Math.abs(node.x) <= halfBound + 1e-6);
    assert.ok(Math.abs(node.y) <= halfBound + 1e-6);
    assert.ok(Math.abs(node.z) <= halfBound + 1e-6);
  }

  for (const edge of graph.edges) {
    assert.ok(edge.from >= 0 && edge.from < graph.nodes.length);
    assert.ok(edge.to >= 0 && edge.to < graph.nodes.length);
    assert.notEqual(edge.from, edge.to);
  }
});

test('evaluateOrbitPosition preserves exact orbital radius under tilt rotations', () => {
  const out = { x: 0, y: 0, z: 0 };
  for (const stage of LIFECYCLE_ORBIT_STAGES) {
    evaluateOrbitPosition(stage.radius, stage.tiltX, stage.tiltZ, stage.baseAngle, out);
    const dist = Math.hypot(out.x, out.y, out.z);
    assert.ok(Math.abs(dist - stage.radius) < 1e-9);
  }
});

test('computeCoreCameraDistance pulls back further on narrow viewports so orbits never clip', () => {
  const wideDist = computeCoreCameraDistance(1.5, 34, 2.65);
  const narrowDist = computeCoreCameraDistance(0.75, 34, 2.65);
  assert.ok(narrowDist > wideDist);
  assert.ok(wideDist > 6);
});

test('clampLabelPosition keeps coordinates within padded bounds', () => {
  assert.deepEqual(clampLabelPosition(-10, 500, 400, 320, 48, 20), { x: 48, y: 300 });
  assert.deepEqual(clampLabelPosition(200, 150, 400, 320, 48, 20), { x: 200, y: 150 });
});
