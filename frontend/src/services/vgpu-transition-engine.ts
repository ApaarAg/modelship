import { clock, effect, frameLoop, init, surface } from "vgpu";
import type { Effect, FrameLoopHandle, Gpu, Surface } from "vgpu";
import transitionShader from "@/shaders/console-transition.wgsl";
import { probeWebGpuAdapter } from "./vgpu-probe";
import {
  easeOpticalTransition,
  sampleTransitionEnvelope,
} from "./vgpu-transition-math";

export {
  CONSOLE_ROUTE_ORDER,
  computeRouteDirection,
  easeOpticalTransition,
  sampleTransitionEnvelope,
} from "./vgpu-transition-math";

export interface TransitionController {
  trigger: (direction?: number, intensity?: number) => void;
  dispose: () => void;
}

const TRANSITION_DURATION_MS = 340;

/**
 * Attaches a hardware-accelerated vgpu WGSL transition pass to `canvas`.
 * Falls back transparently to a matching monochrome 2D optical wipe when WebGPU
 * is unavailable (e.g., headless software browsers or unsupported adapters).
 */
export function createConsoleTransitionController(
  canvas: HTMLCanvasElement,
): TransitionController {
  let disposed = false;
  let gpu: Gpu | undefined;
  let gpuSurface: Surface | undefined;
  let fx: Effect | undefined;
  let loop: FrameLoopHandle | undefined;
  let unsubResize: (() => void) | undefined;
  let rafFallback = 0;

  let active = false;
  let startMs = 0;
  let activeDirection = 1;
  let activeIntensity = 1;
  let useFallback2D = false;

  const drawFallbackFrame = (progress: number) => {
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.floor(canvas.clientWidth * dpr));
    const height = Math.max(1, Math.floor(canvas.clientHeight * dpr));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    ctx.clearRect(0, 0, width, height);

    const envelope = sampleTransitionEnvelope(progress) * activeIntensity;
    if (envelope <= 0.002) return;

    const sweepNorm = -0.18 + 1.36 * progress;
    const centerY =
      (activeDirection >= 0 ? sweepNorm : 1 - sweepNorm) * height;
    const bandHalf = height * 0.2;

    const grad = ctx.createLinearGradient(0, centerY - bandHalf, 0, centerY + bandHalf);
    grad.addColorStop(0, "rgba(255, 255, 255, 0)");
    grad.addColorStop(0.46, `rgba(220, 220, 220, ${(0.045 * envelope).toFixed(4)})`);
    grad.addColorStop(0.5, `rgba(255, 255, 255, ${(0.14 * envelope).toFixed(4)})`);
    grad.addColorStop(0.54, `rgba(220, 220, 220, ${(0.045 * envelope).toFixed(4)})`);
    grad.addColorStop(1, "rgba(255, 255, 255, 0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, Math.max(0, centerY - bandHalf), width, bandHalf * 2);

    // Subtle 64px architectural reticle ticks inside the band
    const step = Math.round(64 * dpr);
    ctx.strokeStyle = `rgba(255, 255, 255, ${(0.055 * envelope).toFixed(4)})`;
    ctx.lineWidth = Math.max(1, dpr * 0.75);
    ctx.beginPath();
    for (let x = 0; x < width; x += step) {
      ctx.moveTo(x, Math.max(0, centerY - bandHalf * 0.55));
      ctx.lineTo(x, Math.min(height, centerY + bandHalf * 0.55));
    }
    ctx.stroke();
  };

  const runFallbackLoop = () => {
    if (disposed || !active) return;
    const elapsed = performance.now() - startMs;
    const raw = Math.min(1, elapsed / TRANSITION_DURATION_MS);
    const eased = easeOpticalTransition(raw);
    drawFallbackFrame(eased);

    if (raw >= 1) {
      active = false;
      drawFallbackFrame(1);
      return;
    }
    rafFallback = requestAnimationFrame(runFallbackLoop);
  };

  const bootWebGpu = async () => {
    try {
      const hasAdapter = await probeWebGpuAdapter();
      if (!hasAdapter || disposed) {
        useFallback2D = true;
        return;
      }
      const nextGpu = await init({ powerPreference: "low-power" });
      if (disposed) {
        nextGpu.dispose();
        return;
      }

      const nextSurface = surface(nextGpu, canvas, {
        dpr: [1, 2],
        alphaMode: "premultiplied",
        clearColor: [0, 0, 0, 0],
        label: "console-transition-surface",
      });

      const nextEffect = effect(nextGpu, transitionShader, {
        label: "console-transition-pass",
        set: {
          params: {
            progress: 0,
            direction: 1,
            time: 0,
            intensity: 0,
            texel: nextSurface.texelSize,
          },
        },
      });

      unsubResize = nextSurface.onResize(() => {
        nextEffect.set({
          params: {
            texel: nextSurface.texelSize,
          },
        });
      });

      const gpuClock = clock(nextGpu);
      gpu = nextGpu;
      gpuSurface = nextSurface;
      fx = nextEffect;

      loop = frameLoop(nextGpu, (currentFrame) => {
        if (!active) return;
        const elapsed = performance.now() - startMs;
        const raw = Math.min(1, elapsed / TRANSITION_DURATION_MS);
        const eased = easeOpticalTransition(raw);

        nextEffect.set({
          params: {
            progress: eased,
            direction: activeDirection,
            time: gpuClock.time,
            intensity: raw >= 1 ? 0 : activeIntensity,
          },
        });
        currentFrame.pass(nextSurface, nextEffect);

        if (raw >= 1) {
          active = false;
        }
      });
    } catch {
      useFallback2D = true;
    }
  };

  void bootWebGpu();

  return {
    trigger: (direction = 1, intensity = 1) => {
      if (disposed) return;
      if (
        typeof window !== "undefined" &&
        window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
      ) {
        return;
      }
      activeDirection = direction >= 0 ? 1 : -1;
      activeIntensity = Math.max(0, Math.min(1, intensity));
      startMs = performance.now();
      active = true;

      if (useFallback2D || !gpu || !fx || !gpuSurface) {
        cancelAnimationFrame(rafFallback);
        rafFallback = requestAnimationFrame(runFallbackLoop);
      }
    },
    dispose: () => {
      disposed = true;
      active = false;
      cancelAnimationFrame(rafFallback);
      loop?.stop();
      unsubResize?.();
      fx?.dispose();
      gpu?.dispose();
    },
  };
}
