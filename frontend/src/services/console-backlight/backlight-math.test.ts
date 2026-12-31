import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { prepareShader } from "@vgpu/wgsl/prepare";
import { resolveShader } from "@vgpu/wgsl/runtime";
import { bundle, draw, frame, geometry, init, storage, target } from "vgpu/mock";
import {
  CLICK_PULSE_DURATION_SEC,
  CURSOR_ACTIVE_STRENGTH,
  CURSOR_IDLE_STRENGTH,
  computeClickPrismPulse,
  computeCursorOffset,
  createCursorBacklightState,
  resolveIdleAnchor,
  stepCursorBacklight,
} from "./backlight-math";

test("stepCursorBacklight smoothly converges toward pointer coordinates and idle strength", () => {
  const state = createCursorBacklightState();
  const s0 = stepCursorBacklight(state, { x: 100, y: 200 }, false, 0);
  assert.equal(s0.x, 100);
  assert.equal(s0.y, 200);
  assert.equal(s0.strength, CURSOR_IDLE_STRENGTH);

  const s1 = stepCursorBacklight(state, { x: 500, y: 400 }, true, 0.05);
  assert.ok(s1.x > 100 && s1.x < 500);
  assert.ok(s1.y > 200 && s1.y < 400);
  assert.ok(s1.strength > CURSOR_IDLE_STRENGTH && s1.strength <= CURSOR_ACTIVE_STRENGTH);

  let latest = s1;
  for (let i = 2; i <= 40; i++) {
    latest = stepCursorBacklight(state, { x: 500, y: 400 }, true, i * 0.05);
  }
  assert.equal(latest.x, 500);
  assert.equal(latest.y, 400);
  assert.equal(latest.strength, CURSOR_ACTIVE_STRENGTH);
});

test("computeClickPrismPulse peaks after attack and decays to zero", () => {
  assert.equal(computeClickPrismPulse(undefined, 5), 0);
  assert.equal(computeClickPrismPulse(5, 4.9), 0);
  const peak = computeClickPrismPulse(5, 5.12);
  assert.ok(peak > 0.5 && peak <= 1);
  const tail = computeClickPrismPulse(5, 5.55);
  assert.ok(tail > 0 && tail < peak);
  assert.equal(computeClickPrismPulse(5, 5 + CLICK_PULSE_DURATION_SEC + 0.01), 0);
});

test("computeCursorOffset and resolveIdleAnchor match viewport expectations", () => {
  assert.deepEqual(computeCursorOffset({ x: 640, y: 400 }, { width: 1280, height: 800 }), [0, 0]);
  assert.deepEqual(computeCursorOffset({ x: 800, y: 300 }, { width: 1280, height: 800 }), [160, -100]);
  const anchor = resolveIdleAnchor({ width: 1000, height: 500 });
  assert.equal(anchor.x, 320);
  assert.equal(anchor.y, 120);
});

test("adapted triangle-led-front WGSL shaders compile and render cleanly under vgpu/mock", async () => {
  const gpu = await init();
  try {
    const floorNoisePath = path.resolve("triangle-led-front/shaders/floor-noise.wgsl");
    const emittersPath = path.resolve("src/shaders/backlight/cursor-led-emitters.wgsl");
    const raycastPath = path.resolve("src/shaders/backlight/cursor-backlight-raycast.wgsl");
    const floorPath = path.resolve("src/shaders/backlight/cursor-backlight-floor.wgsl");

    const loadWgsl = async (entry: string) =>
      prepareShader(await resolveShader({ entry, validate: "off", minify: true }), entry);

    const [noiseShader, emittersShader, raycastShader, floorShader] = await Promise.all([
      loadWgsl(floorNoisePath),
      loadWgsl(emittersPath),
      loadWgsl(raycastPath),
      loadWgsl(floorPath),
    ]);

    const noiseTgt = target(gpu, { size: [500, 500], format: "rgba16float" });
    const lightTgt = target(gpu, { size: [320, 180], format: "rgba16float" });
    const rayTgt = target(gpu, { size: [160, 90], format: "rgba16float" });
    const outTgt = target(gpu, { size: [320, 180], format: "bgra8unorm" });

    const ledStorage = storage(gpu, 72 * 8 * 4);
    const ledGeom = geometry(gpu, {
      buffers: [
        {
          data: new Float32Array(6 * 3).buffer,
          stride: 12,
          attributes: { position: "float32x2", led_index: "float32" },
        },
      ],
    });

    const noiseDraw = draw(gpu, { shader: noiseShader, vertices: 3 });
    const emitDraw = draw(gpu, {
      shader: emittersShader,
      geometry: ledGeom,
      writeMask: ["r", "g", "b"],
      set: {
        cfg: {
          resolution: [320, 180],
          cursor_offset: [20, -10],
          tunables: [1, 0.05, 1, 0],
          triangle: [180, 80, 60, 52],
          led_clip: [2, 0, 0, 0],
        },
        leds: ledStorage,
      },
    });
    const rayDraw = draw(gpu, {
      shader: raycastShader,
      vertices: 3,
      set: {
        cfg: {
          tri_a_b: [180, 40, 128, 120],
          tri_c_target: [232, 120, 160, 90],
          size_steps: [320, 180, 1.5, 0.75],
          params: [0.01, 1, 50, 0.001],
          target_info: [0.5, 2, 18, 0],
        },
        light_sources_tex: lightTgt,
      },
    });
    const floorDraw = draw(gpu, {
      shader: floorShader,
      vertices: 3,
      set: {
        cfg: {
          screen: [320, 180, 0, 1],
          light_sources: [320, 180, 0.85, 0.25],
          triangle: [180, 80, 60, 52],
          radiance_fit: [0, 0, 320, 180],
          sim_transform: [0, 0, 1, 1],
        },
        radiance_tex: rayTgt,
        light_sources_tex: lightTgt,
        floor_noise_tex: noiseTgt,
      },
    });

    await Promise.all([
      noiseDraw.compile(noiseTgt),
      emitDraw.compile(lightTgt),
      rayDraw.compile(rayTgt),
      floorDraw.compile(outTgt),
    ]);

    const floorBdl = bundle(gpu, { target: outTgt }, (r) => r.draw(floorDraw));
    frame(gpu, (f) => {
      f.pass({ target: noiseTgt }, (p) => p.draw(noiseDraw));
      f.pass({ target: lightTgt, clear: [0, 0, 0, 1000] }, (p) => p.draw(emitDraw));
      f.pass({ target: rayTgt, clear: [0, 0, 0, 1] }, (p) => p.draw(rayDraw));
      f.pass({ target: outTgt, clear: [0, 0, 0, 1] }, (p) => p.bundles(floorBdl));
    });

    floorBdl.dispose();
    ledGeom.destroy();
    noiseDraw.dispose();
    emitDraw.dispose();
    rayDraw.dispose();
    floorDraw.dispose();
  } finally {
    gpu.dispose();
  }
});
