import {
  bundle,
  clock,
  draw,
  frame,
  frameLoop,
  storage,
  surface,
  target,
  type Bundle,
  type Frame,
  type FramePass,
  type Gpu,
  type StorageBuffer,
  type Surface,
  type Target,
} from "vgpu";
import {
  DEFAULT_BRUSH,
  HERO_CANVAS_MAX_CSS,
  HERO_STATE_DEFAULTS,
  HOVER_RGB_TINT_DEFAULTS,
  LEDS_PER_EDGE,
  LED_EMITTER_MESH_EXPANSION_PX,
  LED_SDF_CROP_EXPANSION_PX,
  TUNABLE_DEFAULTS,
  canonicalTriangleGeometry,
  ledMeshGeometry,
  resolveHeroSceneScale,
  setHeroSceneScale,
  triangleEdgeLedLayout,
  type BrushState,
  type HeroStateSettings,
  type RenderSize,
  type SceneTunables,
} from "../../../triangle-led-front/settings";
import { buildLedGeometry, computeLeds, type LedGeometryState } from "../../../triangle-led-front/led-buffer";
import { createHeroFrameState } from "../../../triangle-led-front/hero-frame-state";
import { brushState, canvasRenderSizing, simulationBrushState } from "../../../triangle-led-front/sim-sizing";
import floorNoiseWgsl from "../../../triangle-led-front/shaders/floor-noise.wgsl";
import cursorLedEmittersWgsl from "@/shaders/backlight/cursor-led-emitters.wgsl";
import cursorRaycastWgsl from "@/shaders/backlight/cursor-backlight-raycast.wgsl";
import cursorFloorWgsl from "@/shaders/backlight/cursor-backlight-floor.wgsl";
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
import { probeWebGpuAdapter } from "@/services/vgpu-probe";

const DIRECT_TRIANGLE_TARGET_SCALE = 0.5;
const DIRECT_TRIANGLE_MIN_STEP_PX = 1.5;
const DIRECT_TRIANGLE_HIT_THRESHOLD_PX = 0.75;
const DIRECT_TRIANGLE_ABSORPTION = 2;
const DIRECT_TRIANGLE_FALLOFF_POWER = 1;
const DIRECT_TRIANGLE_INTENSITY_SCALE = 50;
const DIRECT_TRIANGLE_MIN_SOURCE_LUMA = 0.001;

type DestroyableStorage = StorageBuffer & {
  readonly buffer?: { destroy(): void };
  destroy?: () => void;
};

interface BacklightParts {
  simulationSize: RenderSize;
  presentationSize: RenderSize;
  pixelRatio: number;
  leds: LedGeometryState;
  ledStorage: DestroyableStorage;
  lightSourcesTarget: Target;
  ledGeometry: ReturnType<typeof import("vgpu").geometry>;
  emittersBundle: Bundle;
  raycastTarget: Target;
  raycastBundle: Bundle;
  floorBundle?: Bundle;
}

export interface BacklightRendererOptions {
  readonly canvas: HTMLCanvasElement;
  readonly eventTarget: HTMLElement;
}

export interface BacklightController {
  readonly ready: Promise<void>;
  resize: (size: RenderSize) => void;
  dispose: () => void;
}

/**
 * Cursor-following backlight renderer adapted directly from vgpu's `triangle-led-front` example.
 * Preserves the multi-pass GPU pipeline (500x500 rgba16float floor-noise, 72-LED emitter storage
 * + geometry, half-res rgba16float raycast, cubic BC-spline upsampling + Lottes HDR tonemapping)
 * and resource cleanup, while binding the emitter aperture to the smoothed pointer position
 * behind the Console UI and exporting CSS rim coordinates (`--backlight-vx`, `--backlight-vy`).
 * Falls back cleanly to a calibrated 2D canvas glow when WebGPU has no available adapter.
 */
export function createBacklightRenderer(
  options: BacklightRendererOptions,
): BacklightController {
  const { canvas, eventTarget } = options;

  let disposed = false;
  let gpu: Gpu | undefined;
  let canvasSurface: Surface | undefined;
  let loop: { stop(): void } | undefined;
  let observer: ResizeObserver | undefined;
  let resizeFrame = 0;
  let resizeGeneration = 0;
  let pendingSize: RenderSize | undefined;
  let lastDpr = typeof window === "undefined" ? 1 : window.devicePixelRatio;
  let useFallback2D = false;
  let rafFallback = 0;

  // GPU scene objects (cleaned up strictly in dispose())
  let noiseTarget: Target | undefined;
  let noiseDraw: ReturnType<typeof draw> | undefined;
  let ledEmittersDraw: ReturnType<typeof draw> | undefined;
  let raycastDraw: ReturnType<typeof draw> | undefined;
  let floorDraw: ReturnType<typeof draw> | undefined;
  let parts: BacklightParts | undefined;

  const frameState = createHeroFrameState();
  const cursorState = createCursorBacklightState();
  const pointer = {
    x: 0,
    y: 0,
    active: false,
    hasMoved: false,
    lastClickTimeSec: undefined as number | undefined,
  };

  let reducedMotion =
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const mq =
    typeof window !== "undefined"
      ? window.matchMedia?.("(prefers-reduced-motion: reduce)")
      : undefined;
  const onMotionChange = (e: MediaQueryListEvent) => {
    reducedMotion = e.matches;
    if (useFallback2D) scheduleFallbackLoop();
  };
  mq?.addEventListener("change", onMotionChange);

  const syncCssBacklightVars = (
    viewportX: number,
    viewportY: number,
    strength: number,
    clickPrism: number,
  ) => {
    eventTarget.style.setProperty("--backlight-vx", `${viewportX.toFixed(1)}px`);
    eventTarget.style.setProperty("--backlight-vy", `${viewportY.toFixed(1)}px`);
    eventTarget.style.setProperty(
      "--backlight-alpha",
      (reducedMotion ? 0.25 : strength).toFixed(3),
    );
    eventTarget.style.setProperty("--backlight-prism", clickPrism.toFixed(3));
    eventTarget.dataset.backlightActive = pointer.active ? "true" : "false";
    eventTarget.dataset.backlightX = String(Math.round(viewportX));
    eventTarget.dataset.backlightY = String(Math.round(viewportY));
  };

  const drawFallback2D = (nowSec: number): boolean => {
    const rect = canvas.getBoundingClientRect();
    const cssWidth = Math.max(1, rect.width || canvas.clientWidth || 1280);
    const cssHeight = Math.max(1, rect.height || canvas.clientHeight || 800);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.floor(cssWidth * dpr));
    const height = Math.max(1, Math.floor(cssHeight * dpr));

    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }

    const idle = resolveIdleAnchor({ width: cssWidth, height: cssHeight });
    const targetPt = pointer.hasMoved ? { x: pointer.x, y: pointer.y } : idle;
    const smooth = stepCursorBacklight(cursorState, targetPt, pointer.active, nowSec);
    const clickPrism = reducedMotion
      ? 0
      : computeClickPrismPulse(pointer.lastClickTimeSec, nowSec);

    const shellRect = eventTarget.getBoundingClientRect();
    syncCssBacklightVars(
      shellRect.left + smooth.x,
      shellRect.top + smooth.y,
      smooth.strength,
      clickPrism,
    );

    const ctx = canvas.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "#141414";
      ctx.fillRect(0, 0, width, height);

      const gx = smooth.x * dpr;
      const gy = smooth.y * dpr;
      const strength = reducedMotion ? 0.3 : smooth.strength;

      // Far volumetric anodized bloom (calibrated after triangle-led-front far_falloff)
      const farRadius = Math.max(width, height) * 0.42;
      const farGrad = ctx.createRadialGradient(gx, gy, 0, gx, gy, farRadius);
      farGrad.addColorStop(0, `rgba(225, 228, 234, ${(0.085 * strength).toFixed(4)})`);
      farGrad.addColorStop(0.35, `rgba(205, 208, 214, ${(0.036 * strength).toFixed(4)})`);
      farGrad.addColorStop(1, "rgba(20, 20, 20, 0)");
      ctx.fillStyle = farGrad;
      ctx.fillRect(0, 0, width, height);

      // Near cursor hotspot + subtle click prism shimmer from HOVER_RGB_TINT_DEFAULTS
      const nearRadius = Math.max(180 * dpr, Math.min(width, height) * 0.24);
      const nearGrad = ctx.createRadialGradient(gx, gy, 0, gx, gy, nearRadius);
      const prismMix = clickPrism * 0.22;
      const r = Math.round(255 - prismMix * 26);
      const g = Math.round(255 - prismMix * 8);
      const b = 255;
      nearGrad.addColorStop(0, `rgba(${r}, ${g}, ${b}, ${(0.11 * strength + clickPrism * 0.05).toFixed(4)})`);
      nearGrad.addColorStop(0.45, `rgba(235, 238, 244, ${(0.045 * strength).toFixed(4)})`);
      nearGrad.addColorStop(1, "rgba(20, 20, 20, 0)");
      ctx.fillStyle = nearGrad;
      ctx.fillRect(0, 0, width, height);
    }

    if (reducedMotion) return true;
    const targetStrength = pointer.active ? CURSOR_ACTIVE_STRENGTH : CURSOR_IDLE_STRENGTH;
    const posSettled = Math.hypot(targetPt.x - smooth.x, targetPt.y - smooth.y) < 0.25;
    const strengthSettled = Math.abs(targetStrength - smooth.strength) < 0.005;
    const prismSettled = clickPrism <= 0.004;
    return posSettled && strengthSettled && prismSettled;
  };

  const runFallbackLoop = () => {
    rafFallback = 0;
    if (disposed || !useFallback2D) return;
    const settled = drawFallback2D(performance.now() / 1000);
    if (!settled && !reducedMotion) {
      rafFallback = requestAnimationFrame(runFallbackLoop);
    }
  };

  const scheduleFallbackLoop = () => {
    if (disposed || !useFallback2D) return;
    if (rafFallback) return;
    rafFallback = requestAnimationFrame(runFallbackLoop);
  };

  // Passive pointer listeners on the Console shell so clicks, forms, and scrolls stay native
  const updateFromClient = (clientX: number, clientY: number, active: boolean) => {
    const rect = eventTarget.getBoundingClientRect();
    const width = Math.max(1, rect.width);
    const height = Math.max(1, rect.height);
    pointer.x = Math.max(0, Math.min(width, clientX - rect.left));
    pointer.y = Math.max(0, Math.min(height, clientY - rect.top));
    pointer.active = active;
    pointer.hasMoved = true;
    if (useFallback2D) scheduleFallbackLoop();
  };

  const onPointerMove = (e: PointerEvent) => {
    if (!e.isPrimary) return;
    updateFromClient(e.clientX, e.clientY, true);
  };

  const onPointerDown = (e: PointerEvent) => {
    if (!e.isPrimary) return;
    updateFromClient(e.clientX, e.clientY, true);
    pointer.lastClickTimeSec = performance.now() / 1000;
    if (useFallback2D) scheduleFallbackLoop();
  };

  const onPointerLeave = () => {
    pointer.active = false;
    if (useFallback2D) scheduleFallbackLoop();
  };

  eventTarget.addEventListener("pointermove", onPointerMove, { passive: true });
  eventTarget.addEventListener("pointerdown", onPointerDown, { passive: true });
  eventTarget.addEventListener("pointerleave", onPointerLeave);

  // Sync initial idle anchor CSS variables immediately on mount before GPU/fallback resolves
  {
    const shellRect = eventTarget.getBoundingClientRect();
    const idle = resolveIdleAnchor({
      width: Math.max(1, shellRect.width || 1280),
      height: Math.max(1, shellRect.height || 800),
    });
    syncCssBacklightVars(
      shellRect.left + idle.x,
      shellRect.top + idle.y,
      CURSOR_IDLE_STRENGTH,
      0,
    );
  }

  const applyResize = () => {
    resizeFrame = 0;
    const size = pendingSize;
    pendingSize = undefined;
    if (disposed || !size || !gpu || !canvasSurface || !parts) return;
    const generation = ++resizeGeneration;
    try {
      const next = buildParts(
        gpu,
        { width: size.width, height: size.height, dpr: canvasSurface.dpr },
        parts.leds,
      );
      destroyParts(parts);
      parts = next;
      recordFloorBundle(gpu, parts, canvasSurface);
      void prewarmParts(parts, canvasSurface).catch(() => {
        if (!disposed && generation === resizeGeneration) {
          switchToFallback();
        }
      });
    } catch {
      if (!disposed && generation === resizeGeneration) {
        switchToFallback();
      }
    }
  };

  const resize = (size: RenderSize) => {
    if (disposed || size.width <= 0 || size.height <= 0) return;
    if (useFallback2D) {
      drawFallback2D(performance.now() / 1000);
      return;
    }
    pendingSize = size;
    if (!resizeFrame) resizeFrame = requestAnimationFrame(applyResize);
  };

  const measure = () => {
    const rect = canvas.getBoundingClientRect();
    resize({ width: rect.width, height: rect.height });
  };

  const onWindowResize = () => {
    if (window.devicePixelRatio === lastDpr) return;
    lastDpr = window.devicePixelRatio;
    measure();
  };

  const switchToFallback = () => {
    if (disposed || useFallback2D) return;
    useFallback2D = true;
    cleanupGpuObjects();
    drawFallback2D(performance.now() / 1000);
    if (!reducedMotion) scheduleFallbackLoop();
  };

  const cleanupGpuObjects = () => {
    loop?.stop();
    loop = undefined;
    if (parts) {
      destroyParts(parts);
      parts = undefined;
    }
    ledEmittersDraw?.dispose();
    ledEmittersDraw = undefined;
    raycastDraw?.dispose();
    raycastDraw = undefined;
    floorDraw?.dispose();
    floorDraw = undefined;
    noiseDraw?.dispose();
    noiseDraw = undefined;
    (noiseTarget as { destroy?: () => void } | undefined)?.destroy?.();
    noiseTarget = undefined;
    canvasSurface?.dispose();
    canvasSurface = undefined;
    gpu?.dispose();
    gpu = undefined;
  };

  const dispose = () => {
    if (disposed) return;
    disposed = true;
    resizeGeneration++;
    cancelAnimationFrame(rafFallback);
    if (resizeFrame) cancelAnimationFrame(resizeFrame);
    resizeFrame = 0;
    pendingSize = undefined;
    observer?.disconnect();
    observer = undefined;
    if (typeof window !== "undefined") {
      window.removeEventListener("resize", onWindowResize);
    }
    mq?.removeEventListener("change", onMotionChange);
    eventTarget.removeEventListener("pointermove", onPointerMove);
    eventTarget.removeEventListener("pointerdown", onPointerDown);
    eventTarget.removeEventListener("pointerleave", onPointerLeave);
    cleanupGpuObjects();
  };

  const prewarmParts = async (current: BacklightParts, targetSurface: Surface) => {
    if (!floorDraw || !raycastDraw || !noiseDraw || !ledEmittersDraw || !noiseTarget) return;
    await Promise.all([
      floorDraw.compile({ colors: [targetSurface.format] }),
      raycastDraw.compile(current.raycastTarget),
      ledEmittersDraw.compile(current.lightSourcesTarget),
      noiseDraw.compile(noiseTarget),
    ]);
  };

  const recordFloorBundle = (
    activeGpu: Gpu,
    current: BacklightParts,
    colorTarget: Target,
  ) => {
    if (!floorDraw || !noiseTarget) return;
    floorDraw.set({
      cfg: floorUniformData(current, [current.presentationSize.width * 0.32, current.presentationSize.height * 0.24], 0.26, 0),
      radiance_tex: current.raycastTarget,
      light_sources_tex: current.lightSourcesTarget,
      floor_noise_tex: noiseTarget,
    });
    const nextBundle = bundle(
      activeGpu,
      { target: { colors: [colorTarget.format] }, label: "console-backlight-floor" },
      (recorded) => recorded.draw(floorDraw!),
    );
    const oldBundle = current.floorBundle;
    current.floorBundle = nextBundle;
    oldBundle?.dispose();
  };

  const buildParts = (
    activeGpu: Gpu,
    css: { width: number; height: number; dpr: number },
    previous?: LedGeometryState,
  ): BacklightParts => {
    setHeroSceneScale(resolveHeroSceneScale(1, css.height, false));
    const sizing = canvasRenderSizing(css.width, css.height, css.dpr);
    const simulationSize = normalizedSize(sizing.simulationWidth, sizing.simulationHeight);
    const presentationSize = normalizedSize(css.width * css.dpr, css.height * css.dpr);
    const pixelRatio = normalizedPixelRatio(sizing.pixelRatio);

    const leds = buildLedGeometry(simulationSize, previous);
    const ledStorage = storage(activeGpu, 72 * 8 * 4) as DestroyableStorage;
    ledStorage.write(leds.data.buffer as ArrayBuffer);

    const lightSourcesTarget = target(activeGpu, {
      size: [simulationSize.width, simulationSize.height],
      format: "rgba16float",
      label: "console-backlight-light-sources",
    });

    const ledVertices = ledEmitterVertexData(simulationSize, LED_EMITTER_MESH_EXPANSION_PX);
    const { geometry } = requireVgpuGeometry(activeGpu, ledVertices);

    ledEmittersDraw ??= draw(activeGpu, {
      shader: cursorLedEmittersWgsl,
      label: "console-backlight-led-emitters-pass",
      geometry,
      writeMask: ["r", "g", "b"],
      set: {
        cfg: lightSourcesUniform(simulationSize, TUNABLE_DEFAULTS, [0, 0]),
        leds: ledStorage,
      },
    });
    ledEmittersDraw.set({
      cfg: lightSourcesUniform(simulationSize, TUNABLE_DEFAULTS, [0, 0]),
      leds: ledStorage,
    });

    const emittersBundle = bundle(
      activeGpu,
      { target: lightSourcesTarget, label: "console-backlight-led-emitters" },
      (recorded) => recorded.draw(ledEmittersDraw!),
    );

    const raycastSize = directTriangleTargetSize(simulationSize);
    const raycastTarget = target(activeGpu, {
      size: [raycastSize.width, raycastSize.height],
      format: "rgba16float",
      label: "console-backlight-raycast",
    });

    raycastDraw!.set({
      cfg: directTriangleRaycastUniformData(simulationSize, [0, 0]),
      light_sources_tex: lightSourcesTarget,
    });
    const raycastBundle = bundle(
      activeGpu,
      { target: raycastTarget, label: "console-backlight-raycast-bundle" },
      (recorded) => recorded.draw(raycastDraw!),
    );

    return {
      simulationSize,
      presentationSize,
      pixelRatio,
      leds,
      ledStorage,
      lightSourcesTarget,
      ledGeometry: geometry,
      emittersBundle,
      raycastTarget,
      raycastBundle,
    };
  };

  const destroyParts = (current: BacklightParts) => {
    current.floorBundle?.dispose();
    current.raycastBundle.dispose();
    current.emittersBundle.dispose();
    current.ledGeometry.destroy();
    (current.lightSourcesTarget as { destroy?: () => void }).destroy?.();
    current.ledStorage.destroy?.();
    current.ledStorage.buffer?.destroy();
    const rayTex = current.raycastTarget.color?.gpu ?? current.raycastTarget.gpu;
    rayTex?.destroy?.();
  };

  const initialize = async () => {
    const hasAdapter = await probeWebGpuAdapter();
    if (!hasAdapter || disposed) {
      if (!disposed) switchToFallback();
      return;
    }

    const { init } = await import("vgpu");
    if (disposed) return;

    const nextGpu = await init({ powerPreference: "low-power" });
    if (disposed) {
      nextGpu.dispose();
      return;
    }

    gpu = nextGpu;
    canvasSurface = surface(nextGpu, canvas, {
      dpr: [1, 2],
      label: "console-backlight-surface",
    });

    noiseTarget = target(nextGpu, {
      size: [500, 500],
      format: "rgba16float",
      label: "console-backlight-floor-noise",
    });
    noiseDraw = draw(nextGpu, { shader: floorNoiseWgsl, vertices: 3 });
    floorDraw = draw(nextGpu, { shader: cursorFloorWgsl, vertices: 3 });
    raycastDraw = draw(nextGpu, { shader: cursorRaycastWgsl, vertices: 3 });

    frame(nextGpu, (currentFrame: Frame) => {
      currentFrame.pass({ target: noiseTarget! }, (pass: FramePass) => pass.draw(noiseDraw!));
    });

    const rect = canvas.getBoundingClientRect();
    const css = {
      width: Math.max(1, rect.width || canvas.clientWidth || 1280),
      height: Math.max(1, rect.height || canvas.clientHeight || 800),
      dpr: canvasSurface.dpr,
    };
    parts = buildParts(nextGpu, css);
    recordFloorBundle(nextGpu, parts, canvasSurface);
    await prewarmParts(parts, canvasSurface);
    if (disposed) {
      cleanupGpuObjects();
      return;
    }

    observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(measure);
    observer?.observe(canvas);
    window.addEventListener("resize", onWindowResize);
    measure();

    const gpuClock = clock(nextGpu);
    loop = frameLoop(nextGpu, (currentFrame) => {
      if (disposed || !parts || !canvasSurface || !gpu) return;
      const nowSec = performance.now() / 1000;
      const box = canvas.getBoundingClientRect();
      const cssWidth = Math.max(1, box.width || canvas.clientWidth || 1280);
      const cssHeight = Math.max(1, box.height || canvas.clientHeight || 800);
      const idle = resolveIdleAnchor({ width: cssWidth, height: cssHeight });
      const targetPt = pointer.hasMoved ? { x: pointer.x, y: pointer.y } : idle;
      const smooth = stepCursorBacklight(cursorState, targetPt, pointer.active, nowSec);
      const clickPrism = reducedMotion
        ? 0
        : computeClickPrismPulse(pointer.lastClickTimeSec, nowSec);

      syncCssBacklightVars(
        box.left + smooth.x,
        box.top + smooth.y,
        smooth.strength,
        clickPrism,
      );

      const simScaleX = parts.simulationSize.width / cssWidth;
      const simScaleY = parts.simulationSize.height / cssHeight;
      const smoothSim = { x: smooth.x * simScaleX, y: smooth.y * simScaleY };
      const cursorOffset = computeCursorOffset(smoothSim, parts.simulationSize);

      const brushPatch: Partial<BrushState> = reducedMotion
        ? brushState(DEFAULT_BRUSH)
        : simulationBrushState(
            DEFAULT_BRUSH,
            {
              x: smooth.x,
              y: smooth.y,
              active: true,
              inside: false,
              isMouse: true,
            },
            cssHeight,
          );

      const hero: Partial<HeroStateSettings> = {
        ...HERO_STATE_DEFAULTS,
        mode: "lines",
      };

      const { tunables } = frameState.resolveFrame({
        patch: brushPatch,
        hero,
        hoverRgbDeployActive: clickPrism > 0.08,
        time: gpuClock.time,
        updateLedsFor(ctx) {
          computeLeds(
            parts!.leds,
            ctx.time,
            ctx.tunables,
            ctx.settings,
            ctx.hoverDeploy,
            ctx.brush,
          );
          parts!.ledStorage.write(parts!.leds.data.buffer as ArrayBuffer);
        },
      });

      ledEmittersDraw?.set({
        cfg: lightSourcesUniform(parts.simulationSize, tunables, cursorOffset),
      });
      raycastDraw?.set({
        cfg: directTriangleRaycastUniformData(parts.simulationSize, cursorOffset),
      });

      const presTransform = presentationSimulationTransform(
        parts.simulationSize,
        parts.presentationSize,
      );
      const simCursorInPresentation: [number, number] = [
        presTransform.originX + smoothSim.x * presTransform.scale,
        presTransform.originY + smoothSim.y * presTransform.scale,
      ];
      floorDraw?.set({
        cfg: floorUniformData(
          parts,
          simCursorInPresentation,
          reducedMotion ? 0.3 : smooth.strength,
          clickPrism,
        ),
      });

      currentFrame.pass(
        { target: parts.lightSourcesTarget, clear: [0, 0, 0, 1000] },
        (pass: FramePass) => pass.bundles(parts!.emittersBundle),
      );
      currentFrame.pass(
        { target: parts.raycastTarget, clear: [0, 0, 0, 1] },
        (pass: FramePass) => pass.bundles(parts!.raycastBundle),
      );
      currentFrame.pass(
        { target: canvasSurface, clear: [0.078, 0.078, 0.078, 1] },
        (pass: FramePass) => pass.bundles(parts!.floorBundle!),
      );
    });
  };

  const ready = initialize().catch(() => {
    if (!disposed) switchToFallback();
  });

  return { ready, resize, dispose };
}

import { geometry as vgpuGeometry } from "vgpu";

function requireVgpuGeometry(activeGpu: Gpu, ledVertices: Float32Array) {
  const geom = vgpuGeometry(activeGpu, {
    label: "console-backlight-led-emitters",
    buffers: [
      {
        data: ledVertices.buffer as ArrayBuffer,
        stride: 12,
        attributes: {
          position: "float32x2",
          led_index: "float32",
        },
      },
    ],
  });
  return { geometry: geom };
}

function lightSourcesUniform(
  size: RenderSize,
  tunables: SceneTunables,
  cursorOffset: readonly [number, number],
) {
  const tri = canonicalTriangleGeometry(size);
  return {
    resolution: [size.width, size.height],
    cursor_offset: [cursorOffset[0], cursorOffset[1]],
    tunables: [
      tunables.ledIntensity,
      tunables.brightnessMin,
      tunables.brightnessMax,
      0,
    ],
    triangle: [
      tri.center.x + cursorOffset[0],
      tri.center.y + cursorOffset[1],
      tri.circumradius,
      tri.sideLength * 0.5,
    ],
    led_clip: [LED_SDF_CROP_EXPANSION_PX, 0, 0, 0],
  };
}

function directTriangleRaycastUniformData(
  simulationSize: RenderSize,
  cursorOffset: readonly [number, number],
) {
  const size = directTriangleTargetSize(simulationSize);
  const triangle = ledMeshGeometry(simulationSize);
  const pxStepScale =
    Math.min(simulationSize.height, HERO_CANVAS_MAX_CSS) / HERO_CANVAS_MAX_CSS;
  return {
    tri_a_b: [
      triangle.top.x + cursorOffset[0],
      triangle.top.y + cursorOffset[1],
      triangle.left.x + cursorOffset[0],
      triangle.left.y + cursorOffset[1],
    ],
    tri_c_target: [
      triangle.right.x + cursorOffset[0],
      triangle.right.y + cursorOffset[1],
      size.width,
      size.height,
    ],
    size_steps: [
      simulationSize.width,
      simulationSize.height,
      DIRECT_TRIANGLE_MIN_STEP_PX * pxStepScale,
      DIRECT_TRIANGLE_HIT_THRESHOLD_PX * pxStepScale,
    ],
    params: [
      DIRECT_TRIANGLE_ABSORPTION / simulationSize.height,
      DIRECT_TRIANGLE_FALLOFF_POWER,
      DIRECT_TRIANGLE_INTENSITY_SCALE,
      DIRECT_TRIANGLE_MIN_SOURCE_LUMA,
    ],
    target_info: [
      DIRECT_TRIANGLE_TARGET_SCALE,
      HERO_CANVAS_MAX_CSS / Math.max(simulationSize.height, 1),
      18,
      0,
    ],
  };
}

function directTriangleTargetSize(size: RenderSize) {
  return {
    width: Math.max(1, Math.ceil(size.width * DIRECT_TRIANGLE_TARGET_SCALE)),
    height: Math.max(1, Math.ceil(size.height * DIRECT_TRIANGLE_TARGET_SCALE)),
  };
}

function floorUniformData(
  parts: BacklightParts,
  cursorPresentation: readonly [number, number],
  cursorStrength: number,
  clickPrism: number,
) {
  const { simulationSize, presentationSize, pixelRatio } = parts;
  const transform = presentationSimulationTransform(simulationSize, presentationSize);
  const tri = canonicalTriangleGeometry(simulationSize);
  const referencePresentationHeight =
    HERO_CANVAS_MAX_CSS * Math.max(pixelRatio, 1e-4);
  const radianceJitterNorm =
    Math.min(presentationSize.height, referencePresentationHeight) /
    referencePresentationHeight;
  return {
    screen: [presentationSize.width, presentationSize.height, 0, pixelRatio],
    light_sources: [simulationSize.width, simulationSize.height, cursorStrength, clickPrism],
    triangle: [
      cursorPresentation[0],
      cursorPresentation[1],
      tri.circumradius * transform.scale,
      tri.sideLength * 0.5 * transform.scale,
    ],
    radiance_fit: [
      transform.originX,
      transform.originY,
      simulationSize.width * transform.scale,
      simulationSize.height * transform.scale,
    ],
    sim_transform: [
      transform.originX,
      transform.originY,
      transform.scale,
      radianceJitterNorm,
    ],
  };
}

function presentationSimulationTransform(
  simulationSize: RenderSize,
  presentationSize: RenderSize,
) {
  const scale = Math.max(
    0.001,
    presentationSize.height / Math.max(1, simulationSize.height),
  );
  return {
    originX: (presentationSize.width - simulationSize.width * scale) * 0.5,
    originY: (presentationSize.height - simulationSize.height * scale) * 0.5,
    scale,
  };
}

function normalizedSize(width: number, height: number): RenderSize {
  return {
    width: Math.max(1, Math.floor(width)),
    height: Math.max(1, Math.floor(height)),
  };
}

function normalizedPixelRatio(value: number | undefined) {
  return Math.max(
    0.001,
    typeof value === "number" && Number.isFinite(value) ? value : 1,
  );
}

function ledEmitterVertexData(size: RenderSize, pad: number): Float32Array {
  const layout = triangleEdgeLedLayout(size, LEDS_PER_EDGE);
  const { tangentHalfLength, normalHalfThickness } = layout.ledShape;
  const paddedHalfLength = tangentHalfLength + pad;
  const paddedHalfThickness = normalHalfThickness + pad;
  const values: number[] = [];

  const pushVertex = (ledIndex: number, x: number, y: number) => {
    values.push(x, y, ledIndex);
  };

  for (const [ledIndex, led] of layout.positions.entries()) {
    const dir = { x: Math.cos(led.angle ?? 0), y: Math.sin(led.angle ?? 0) };
    const normal = { x: -dir.y, y: dir.x };
    const corners = [
      { t: -paddedHalfLength, n: -paddedHalfThickness },
      { t: paddedHalfLength, n: -paddedHalfThickness },
      { t: paddedHalfLength, n: paddedHalfThickness },
      { t: -paddedHalfLength, n: paddedHalfThickness },
    ] as const;
    const indices = [0, 1, 2, 0, 2, 3] as const;
    for (const ci of indices) {
      const c = corners[ci];
      pushVertex(
        ledIndex,
        led.x + dir.x * c.t + normal.x * c.n,
        led.y + dir.y * c.t + normal.y * c.n,
      );
    }
  }

  return new Float32Array(values);
}

export { CLICK_PULSE_DURATION_SEC, HOVER_RGB_TINT_DEFAULTS };
