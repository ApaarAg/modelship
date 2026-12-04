"use client";

import { useEffect, useRef, useState } from "react";
import { clampLabelPosition, LIFECYCLE_ORBIT_STAGES } from "@/engine/modelCoreMath";
import { ModelCoreController, ProjectedStageLabel } from "@/scene/modelCoreScene";

function isWebGLSupported(): boolean {
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
    if (!gl) return false;
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

export const ModelCore3D = () => {
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const canvasMountRef = useRef<HTMLDivElement | null>(null);
  const controllerRef = useRef<ModelCoreController | null>(null);
  const labelRefs = useRef<(HTMLDivElement | null)[]>([]);

  const [webglFailed, setWebglFailed] = useState<boolean>(() => !isWebGLSupported());
  const [reducedMotion, setReducedMotion] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false
  );

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => {
      setReducedMotion(e.matches);
      controllerRef.current?.setReducedMotion(e.matches);
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (webglFailed) return;
    const mount = canvasMountRef.current;
    const wrapper = wrapperRef.current;
    if (!mount || !wrapper) return;

    const handleProjectStages = (items: ProjectedStageLabel[]) => {
      const w = wrapper.clientWidth || 510;
      const h = wrapper.clientHeight || 510;

      for (let i = 0; i < items.length; i++) {
        const el = labelRefs.current[i];
        if (!el) continue;
        const item = items[i];
        if (!item.visible) {
          el.style.opacity = "0";
          continue;
        }
        const clamped = clampLabelPosition(item.x, item.y + 16, w, h, 46, 18);
        el.style.transform = `translate3d(${clamped.x.toFixed(1)}px, ${clamped.y.toFixed(1)}px, 0) translate(-50%, 0)`;
        el.style.opacity = item.active ? "1" : item.depthMix.toFixed(2);
        el.dataset.active = item.active ? "true" : "false";
      }
    };

    try {
      const ctrl = new ModelCoreController(
        mount,
        {
          onProjectStages: handleProjectStages,
          onContextLost: () => setWebglFailed(true),
        },
        reducedMotion
      );
      controllerRef.current = ctrl;
      return () => {
        ctrl.dispose();
        controllerRef.current = null;
      };
    } catch {
      setWebglFailed(true);
    }
  }, [webglFailed]);

  return (
    <div
      ref={wrapperRef}
      data-testid="model-core-stage"
      data-reduced-motion={reducedMotion ? "true" : "false"}
      aria-label="Interactive 3D Model Core showing neural network inside a glass cube orbited by Experiment, Validate, Release, Deploy, and Monitor stages"
      className="relative h-full w-full select-none"
    >
      {!webglFailed ? (
        <>
          <div ref={canvasMountRef} className="absolute inset-0 h-full w-full" />

          {/* Minimal technical stage labels tracking the 5 orbiting nodes (no backdrop-filter over WebGL) */}
          <div className="pointer-events-none absolute inset-0 overflow-hidden">
            {LIFECYCLE_ORBIT_STAGES.map((stage, idx) => (
              <div
                key={stage.id}
                ref={(el) => {
                  labelRefs.current[idx] = el;
                }}
                data-stage-label={stage.id}
                data-active="false"
                style={{ opacity: 0, left: 0, top: 0 }}
                className="group absolute flex items-center gap-1.5 border border-white/15 bg-[#1b1b1e]/90 px-2 py-0.5 font-geist text-[10px] leading-none tracking-[0.08em] text-[#d4d4d8] uppercase transition-[border-color,color] duration-150 data-[active=true]:border-[#67e8f9]/65 data-[active=true]:text-white"
              >
                <span
                  aria-hidden
                  className="size-1 rounded-full bg-[#67e8f9]/85"
                />
                <span>{stage.label}</span>
              </div>
            ))}
          </div>
        </>
      ) : (
        /* Graceful isometric SVG fallback when WebGL is unavailable */
        <div className="flex h-full w-full items-center justify-center p-6">
          <svg
            viewBox="0 0 320 320"
            className="h-full max-h-[300px] w-full max-w-[300px]"
            fill="none"
            aria-hidden
          >
            <ellipse
              cx="160"
              cy="160"
              rx="126"
              ry="58"
              transform="rotate(-18 160 160)"
              stroke="rgba(161,161,170,0.28)"
              strokeWidth="1"
            />
            <ellipse
              cx="160"
              cy="160"
              rx="132"
              ry="64"
              transform="rotate(24 160 160)"
              stroke="rgba(103,232,249,0.24)"
              strokeWidth="1"
              strokeDasharray="4 6"
            />
            <polygon
              points="160,88 220,122 220,192 160,226 100,192 100,122"
              fill="rgba(226,232,240,0.06)"
              stroke="rgba(226,232,240,0.5)"
              strokeWidth="1.2"
            />
            <line x1="160" y1="88" x2="160" y2="158" stroke="rgba(103,232,249,0.45)" />
            <line x1="100" y1="122" x2="160" y2="158" stroke="rgba(103,232,249,0.45)" />
            <line x1="220" y1="122" x2="160" y2="158" stroke="rgba(103,232,249,0.45)" />
            <circle cx="160" cy="158" r="7" fill="#67e8f9" />
          </svg>
        </div>
      )}
    </div>
  );
};
