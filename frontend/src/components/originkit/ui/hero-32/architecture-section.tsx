/* eslint-disable */
"use client";

import { useEffect, useRef, useState } from "react";
import {
  ARCHITECTURE_LAYERS,
  getAdjacentLayerIndex,
  getDefaultComponentForLayer,
  type ArchitectureComponent,
  type ArchitectureLayer,
} from "@/components/originkit/ui/hero-32/architecture-data";

const SHEEN_FILL = "linear-gradient(0deg, #afafaf 0%, #d7d7d7 100%)";

const InterLayerBus = ({
  label,
  highlighted,
  reducedMotion,
}: {
  label: string;
  highlighted: boolean;
  reducedMotion: boolean;
}) => (
  <div className="relative flex min-h-[42px] items-center justify-center border-b border-solid border-white/10 bg-[#171717] px-4 py-2 ipad:px-6">
    <svg
      viewBox="0 0 900 42"
      preserveAspectRatio="none"
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 block size-full"
      fill="none"
    >
      {[160, 740].map((x) => (
        <g key={x}>
          <line
            x1={x}
            y1="0"
            x2={x}
            y2="42"
            stroke="rgba(255,255,255,0.10)"
            strokeWidth="1"
            vectorEffect="non-scaling-stroke"
          />
          <line
            x1={x}
            y1="0"
            x2={x}
            y2="38"
            stroke={highlighted ? "rgba(255,255,255,0.65)" : "rgba(255,255,255,0.22)"}
            strokeWidth="1"
            strokeDasharray="4 5"
            vectorEffect="non-scaling-stroke"
            className={
              !reducedMotion ? "animate-[lifecycle-flow_2.2s_linear_infinite]" : undefined
            }
          />
          <polyline
            points={`${x - 4},31 ${x},37 ${x + 4},31`}
            stroke={highlighted ? "rgba(255,255,255,0.8)" : "rgba(255,255,255,0.32)"}
            strokeWidth="1.15"
            vectorEffect="non-scaling-stroke"
          />
        </g>
      ))}
    </svg>

    <p className="relative z-10 max-w-full bg-[#171717] px-3 text-center font-geist-mono text-[11px] leading-[16px] text-white/60">
      {label}
    </p>
  </div>
);

export const ArchitectureSection = () => {
  const [selectedLayerIndex, setSelectedLayerIndex] = useState<number>(0);
  const [selectedComponentId, setSelectedComponentId] = useState<string>(
    ARCHITECTURE_LAYERS[0].components[0].id,
  );
  const [hoveredLayerIndex, setHoveredLayerIndex] = useState<number | null>(null);
  const [hoveredComponentId, setHoveredComponentId] = useState<string | null>(null);
  const [reducedMotion, setReducedMotion] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );

  const inspectorRef = useRef<HTMLDivElement | null>(null);
  const sheenRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    const panel = inspectorRef.current;
    const sheen = sheenRef.current;
    if (!panel || !sheen || reducedMotion) return;

    let rafId = 0;
    let targetX = 50;
    let targetY = 30;
    let currentX = 50;
    let currentY = 30;
    let active = false;

    const tick = () => {
      currentX += (targetX - currentX) * 0.14;
      currentY += (targetY - currentY) * 0.14;
      sheen.style.setProperty("--ax", `${currentX.toFixed(1)}%`);
      sheen.style.setProperty("--ay", `${currentY.toFixed(1)}%`);

      if (
        active ||
        Math.abs(targetX - currentX) > 0.2 ||
        Math.abs(targetY - currentY) > 0.2
      ) {
        rafId = requestAnimationFrame(tick);
      } else {
        rafId = 0;
      }
    };

    const schedule = () => {
      if (!rafId) rafId = requestAnimationFrame(tick);
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = panel.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      active = true;
      targetX = Math.max(8, Math.min(92, ((e.clientX - rect.left) / rect.width) * 100));
      targetY = Math.max(8, Math.min(92, ((e.clientY - rect.top) / rect.height) * 100));
      schedule();
    };

    const onPointerLeave = () => {
      active = false;
      targetX = 50;
      targetY = 30;
      schedule();
    };

    panel.addEventListener("pointermove", onPointerMove);
    panel.addEventListener("pointerleave", onPointerLeave);
    return () => {
      cancelAnimationFrame(rafId);
      panel.removeEventListener("pointermove", onPointerMove);
      panel.removeEventListener("pointerleave", onPointerLeave);
    };
  }, [reducedMotion]);

  const effectiveLayerIndex = hoveredLayerIndex ?? selectedLayerIndex;
  const activeLayer: ArchitectureLayer =
    ARCHITECTURE_LAYERS[effectiveLayerIndex] ?? ARCHITECTURE_LAYERS[0];

  const effectiveComponentId = hoveredComponentId ?? selectedComponentId;
  const activeComponent: ArchitectureComponent =
    activeLayer.components.find((c) => c.id === effectiveComponentId) ??
    getDefaultComponentForLayer(activeLayer.index);

  const selectLayer = (layerIdx: number) => {
    setHoveredLayerIndex(null);
    setHoveredComponentId(null);
    setSelectedLayerIndex(layerIdx);
    setSelectedComponentId(getDefaultComponentForLayer(layerIdx).id);
  };

  const selectComponent = (layerIdx: number, compId: string) => {
    setSelectedLayerIndex(layerIdx);
    setSelectedComponentId(compId);
  };

  return (
    <section
      id="architecture"
      aria-labelledby="architecture-section-heading"
      data-testid="architecture-section"
      data-reduced-motion={reducedMotion ? "true" : "false"}
      className="relative border-t border-solid border-white/16 px-[25px] py-[44px] ipad:px-[48px] ipad:py-[56px] desktop-sm:px-[41px] desktop-sm:py-[72px]"
    >
      {/* Section Header */}
      <div className="flex flex-col gap-5 desktop-sm:flex-row desktop-sm:items-end desktop-sm:justify-between">
        <div>
          <p className="font-geist text-[13px] leading-[20px] font-medium text-white/55 ipad:text-[14px]">
            System Architecture
          </p>

          <h2
            id="architecture-section-heading"
            style={{ backgroundImage: SHEEN_FILL }}
            className="mt-2 max-w-[780px] text-balance bg-clip-text font-gemunu text-[32px] leading-[36px] font-medium tracking-[-0.02em] text-transparent ipad:text-[46px] ipad:leading-[50px] desktop-sm:text-[52px] desktop-sm:leading-[56px]"
          >
            One Platform. Multiple Layers. Complete Control.
          </h2>

          <p className="mt-3 max-w-[680px] font-geist text-[14px] leading-[21px] font-normal text-white/65 ipad:text-[15px] ipad:leading-[22px]">
            ModelShip connects model experimentation, artifact verification, release authorization,
            deployment and monitoring through a modular engineering architecture.
          </p>
        </div>

        <div className="flex items-center gap-3 self-start desktop-sm:self-auto">
          <span
            data-testid="architecture-layer-counter"
            className="font-geist-mono text-[12px] tracking-[0.04em] tabular-nums text-white/55"
          >
            {activeLayer.code} / 04
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              aria-label="Previous architecture layer"
              onClick={() => selectLayer(getAdjacentLayerIndex(selectedLayerIndex, -1))}
              className="inline-flex h-[40px] min-w-[44px] cursor-pointer items-center justify-center border border-solid border-white/16 px-3.5 font-geist text-[13px] font-medium whitespace-nowrap shrink-0 text-white/80 transition-[opacity,border-color] duration-150 hover:border-white/45 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            >
              Previous
            </button>
            <button
              type="button"
              aria-label="Next architecture layer"
              onClick={() => selectLayer(getAdjacentLayerIndex(selectedLayerIndex, 1))}
              className="inline-flex h-[40px] min-w-[44px] cursor-pointer items-center justify-center border border-solid border-[#dbdbdb] bg-[#d9d9d9] px-3.5 font-geist text-[13px] font-medium whitespace-nowrap shrink-0 text-[#252525] transition-opacity duration-150 hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {/* Interactive Layered Blueprint Container */}
      <div
        data-testid="architecture-diagram"
        className="mt-[32px] border border-solid border-white/16 bg-[#1a1a1a]"
      >
        <div className="flex flex-col desktop-sm:flex-row">
          {/* Primary Vertical Four-Layer Stack */}
          <div className="flex-1">
            {ARCHITECTURE_LAYERS.map((layer, layerIdx) => {
              const isLayerActive = layer.index === activeLayer.index;
              const isLayerSelected = layer.index === selectedLayerIndex;
              const nodeGridCols =
                layer.components.length === 3
                  ? "grid-cols-1 ipad:grid-cols-3"
                  : layer.components.length === 6
                    ? "grid-cols-1 ipad:grid-cols-3"
                    : "grid-cols-1 ipad:grid-cols-2 desktop-sm:grid-cols-4";

              return (
                <div key={layer.id}>
                  <div
                    data-testid={`architecture-layer-${layer.code}`}
                    onMouseEnter={() => {
                      setHoveredLayerIndex(layer.index);
                      setHoveredComponentId(null);
                    }}
                    onMouseLeave={() => {
                      setHoveredLayerIndex(null);
                      setHoveredComponentId(null);
                    }}
                    className={`relative border-b border-solid border-white/14 transition-colors duration-150 last:border-b-0 ${
                      isLayerActive ? "bg-[#252525]" : "bg-[#1d1d1d]"
                    }`}
                  >
                    {isLayerActive && (
                      <span
                        aria-hidden="true"
                        className="pointer-events-none absolute inset-x-0 top-0 h-[2px] bg-white/75"
                      />
                    )}

                    <div className="flex flex-col divide-y divide-white/12 ipad:flex-row ipad:divide-x ipad:divide-y-0">
                      {/* Left Identity Column */}
                      <button
                        type="button"
                        aria-pressed={isLayerSelected}
                        onClick={() => selectLayer(layer.index)}
                        className="group flex w-full shrink-0 cursor-pointer flex-col justify-between p-5 text-left transition-colors duration-150 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-white ipad:w-[250px] ipad:p-6 desktop-sm:w-[280px]"
                      >
                        <div>
                          <span
                            className={`font-geist-mono text-[11.5px] tabular-nums ${
                              isLayerActive ? "text-white/85" : "text-white/45"
                            }`}
                          >
                            Layer {layer.code}
                          </span>

                          <h3 className="mt-1.5 font-gemunu text-[22px] leading-[26px] font-medium tracking-[-0.01em] text-white ipad:text-[24px] ipad:leading-[28px]">
                            {layer.title}
                          </h3>

                          <p className="mt-2 font-geist text-[13px] leading-[19px] text-white/60">
                            {layer.responsibility}
                          </p>
                        </div>

                        <div className="mt-4 flex items-center gap-2 font-geist text-[12px] text-white/45 group-hover:text-white/80">
                          <span className="tabular-nums">{layer.components.length} modules</span>
                          <span aria-hidden="true">·</span>
                          <span className={isLayerSelected ? "font-medium text-white" : undefined}>
                            {isLayerSelected ? "Selected" : "Inspect"}
                          </span>
                        </div>
                      </button>

                      {/* Right Subsystem Nodes Matrix */}
                      <div className="flex-1 p-4 ipad:p-5">
                        <div className={`grid gap-2.5 ${nodeGridCols}`}>
                          {layer.components.map((comp, compIdx) => {
                            const isNodeActive =
                              isLayerActive && comp.id === activeComponent.id;
                            const isSevenTail =
                              layer.components.length === 7 && compIdx === layer.components.length - 1;

                            return (
                              <button
                                key={comp.id}
                                type="button"
                                aria-pressed={
                                  layer.index === selectedLayerIndex &&
                                  comp.id === selectedComponentId
                                }
                                onClick={() => selectComponent(layer.index, comp.id)}
                                onMouseEnter={() => {
                                  setHoveredLayerIndex(layer.index);
                                  setHoveredComponentId(comp.id);
                                }}
                                onFocus={() => {
                                  setHoveredLayerIndex(layer.index);
                                  setHoveredComponentId(comp.id);
                                }}
                                className={`group/node relative flex min-h-[54px] cursor-pointer items-center justify-between gap-2.5 border border-solid px-3.5 py-2.5 text-left transition-colors duration-150 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-white ${
                                  isSevenTail ? "ipad:col-span-2 desktop-sm:col-span-2" : ""
                                } ${
                                  isNodeActive
                                    ? "border-white/65 bg-white/[0.11] text-white"
                                    : isLayerActive
                                      ? "border-white/20 bg-white/[0.03] text-white/85 hover:border-white/40 hover:bg-white/[0.06]"
                                      : "border-white/12 bg-[#171717] text-white/70 hover:border-white/28 hover:text-white/95"
                                }`}
                              >
                                <span className="font-geist text-[13px] leading-[18px] font-medium">
                                  {comp.name}
                                </span>
                                {isNodeActive && (
                                  <span
                                    aria-hidden="true"
                                    className="shrink-0 font-geist-mono text-[11px] text-white/75"
                                  >
                                    →
                                  </span>
                                )}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Clean Inter-Layer Flow Connector */}
                  {layerIdx < ARCHITECTURE_LAYERS.length - 1 && (
                    <InterLayerBus
                      label={layer.handoffLabel}
                      highlighted={
                        activeLayer.index === layerIdx || activeLayer.index === layerIdx + 1
                      }
                      reducedMotion={reducedMotion}
                    />
                  )}
                </div>
              );
            })}
          </div>

          {/* Closed-Loop Telemetry & Rollback Return Channel (Desktop Rail) */}
          <div
            aria-label="Runtime telemetry and rollback feedback loop back to Control Plane"
            className="hidden w-[68px] shrink-0 flex-col items-center justify-between border-l border-solid border-white/14 bg-[#171717] py-7 desktop-sm:flex"
          >
            <span className="font-geist text-[11px] font-medium text-white/45">
              Audit
            </span>

            <div className="relative flex flex-1 w-full items-center justify-center py-4">
              {/* Return channel arrow runs cleanly along left lane so text never intersects strokes */}
              <svg
                viewBox="0 0 68 380"
                preserveAspectRatio="none"
                aria-hidden="true"
                className="block h-full w-full"
                fill="none"
              >
                <path
                  d="M 10 346 H 24 V 96 H 10"
                  stroke="rgba(255,255,255,0.16)"
                  strokeWidth="1"
                  vectorEffect="non-scaling-stroke"
                />
                <path
                  d="M 10 346 H 24 V 96 H 10"
                  stroke={
                    activeLayer.index === 1 || activeLayer.index === 3
                      ? "rgba(255,255,255,0.75)"
                      : "rgba(255,255,255,0.3)"
                  }
                  strokeWidth="1.25"
                  strokeDasharray="5 5"
                  vectorEffect="non-scaling-stroke"
                  className={
                    !reducedMotion ? "animate-[lifecycle-flow_2.4s_linear_infinite]" : undefined
                  }
                />
                <polyline
                  points="16,91 10,96 16,101"
                  stroke="rgba(255,255,255,0.8)"
                  strokeWidth="1.25"
                  vectorEffect="non-scaling-stroke"
                />
              </svg>
              <span
                className="pointer-events-none absolute right-3 font-geist-mono text-[10px] tracking-[0.06em] whitespace-nowrap text-white/55"
                style={{ writingMode: "vertical-rl", transform: "rotate(180deg)" }}
              >
                Drift · Alerts · Rollback
              </span>
            </div>

            <span className="font-geist text-[11px] font-medium text-white/45">
              Loop
            </span>
          </div>
        </div>

        {/* Mobile/Tablet Return Feedback Summary Bar (< 1280px) */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-solid border-white/14 bg-[#171717] px-5 py-3 desktop-sm:hidden">
          <span className="font-geist text-[12px] font-medium text-white/55">
            Feedback loop
          </span>
          <span className="font-geist-mono text-[11px] text-white/75">
            Runtime Telemetry · Drift Alerts ↺ Control Plane
          </span>
        </div>
      </div>

      {/* Connected Inspection Strip */}
      <div
        ref={inspectorRef}
        data-testid="architecture-inspector"
        className="relative overflow-hidden border-x border-b border-solid border-white/16 bg-[#1b1b1b]"
      >
        <div
          ref={sheenRef}
          aria-hidden="true"
          style={{
            background:
              "radial-gradient(460px circle at var(--ax, 50%) var(--ay, 30%), rgba(255,255,255,0.07), rgba(255,255,255,0.015) 48%, transparent 72%)",
          }}
          className="pointer-events-none absolute inset-0"
        />

        <div
          key={`${activeLayer.id}-${activeComponent.id}`}
          className="relative z-10 grid grid-cols-1 divide-y divide-white/12 animate-[lifecycle-fade_200ms_cubic-bezier(0.16,1,0.3,1)_both] motion-reduce:animate-none desktop-sm:grid-cols-[1.35fr_1fr] desktop-sm:divide-x desktop-sm:divide-y-0"
        >
          <div className="px-6 py-5">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
              <span className="font-geist-mono text-[12px] tabular-nums text-white/50">
                Layer {activeLayer.code}
              </span>
              <span aria-hidden="true" className="text-white/30">
                —
              </span>
              <span className="font-gemunu text-[22px] leading-[26px] font-medium text-white">
                {activeLayer.title}
              </span>
              <span aria-hidden="true" className="text-white/30">
                ·
              </span>
              <span className="font-geist text-[13px] font-medium text-white/90">
                {activeComponent.name}
              </span>
            </div>

            <p className="mt-2 max-w-[68ch] font-geist text-[13.5px] leading-[21px] text-white/75">
              {activeComponent.role}
            </p>
          </div>

          <div className="flex flex-col justify-between gap-3 px-6 py-5">
            <div>
              <div className="font-geist text-[12px] font-medium text-white/50">
                Downstream / boundary connections
              </div>
              <div className="mt-1.5 font-geist text-[13px] font-medium text-white/90">
                {activeComponent.flowsTo}
              </div>
            </div>

            <div className="border-t border-solid border-white/10 pt-3 font-geist-mono text-[11.5px] text-white/60">
              {activeLayer.handoffLabel}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
