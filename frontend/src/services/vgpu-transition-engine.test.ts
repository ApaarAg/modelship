import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { effect, frame, init, target } from "vgpu/mock";
import { prepareShader } from "@vgpu/wgsl/prepare";
import {
  computeRouteDirection,
  easeOpticalTransition,
  sampleTransitionEnvelope,
} from "./vgpu-transition-math";

test("computeRouteDirection yields deterministic forward and backward sweep vectors", () => {
  assert.equal(computeRouteDirection("/console", "/console/releases"), 1);
  assert.equal(computeRouteDirection("/console/monitoring", "/console/experiments"), -1);
  assert.equal(computeRouteDirection("/console/settings", "/console/settings/"), 1);
});

test("easeOpticalTransition and sampleTransitionEnvelope stay bounded cleanly across [0, 1]", () => {
  assert.equal(easeOpticalTransition(-0.4), 0);
  assert.equal(easeOpticalTransition(1.5), 1);
  assert.ok(easeOpticalTransition(0.5) > 0.5);
  assert.ok(sampleTransitionEnvelope(0) <= 1e-6);
  assert.ok(Math.abs(sampleTransitionEnvelope(0.5) - 1) < 1e-6);
  assert.ok(sampleTransitionEnvelope(1) <= 1e-6);
});

test("console-transition.wgsl compiles and renders cleanly through vgpu/mock", async () => {
  const wgslPath = path.resolve(process.cwd(), "src/shaders/console-transition.wgsl");
  const wgslSource = readFileSync(wgslPath, "utf8");
  const prepared = prepareShader(wgslSource);

  const gpu = await init();
  try {
    const colorTarget = target(gpu, { size: [160, 90], format: "rgba8unorm" });
    const passEffect = effect(gpu, prepared, {
      label: "console-transition-test",
      set: {
        params: {
          progress: 0.5,
          direction: 1,
          time: 0.25,
          intensity: 1,
          texel: [1 / 160, 1 / 90],
        },
      },
    });

    frame(gpu, (currentFrame) => {
      currentFrame.pass(colorTarget, passEffect);
    });

    await gpu.settled();
    passEffect.dispose();
  } finally {
    gpu.dispose();
  }
});
