/* eslint-disable */
"use client";

import { useEffect, useRef, useState } from "react";
import {
  PLATFORM_CAPABILITIES,
  getAdjacentCapabilityIndex,
  type PlatformCapability,
} from "@/components/originkit/ui/hero-32/platform-data";

const SHEEN_FILL = "linear-gradient(0deg, #afafaf 0%, #d7d7d7 100%)";

const CapabilityGlyph = ({ index, active }: { index: number; active: boolean }) => {
  const stroke = active ? "rgba(255,255,255,0.92)" : "rgba(255,255,255,0.48)";
  const muted = active ? "rgba(255,255,255,0.36)" : "rgba(255,255,255,0.18)";

  switch (index) {
    case 0:
      // 01 Experiment Management: dual convergence curves + baseline tick
      return (
        <svg viewBox="0 0 84 32" className="h-[28px] w-[76px]" fill="none" aria-hidden="true">
          <line x1="4" y1="26" x2="80" y2="26" stroke={muted} strokeWidth="1" />
          <path
            d="M 6 7 C 20 10, 32 20, 48 22 C 60 23.5, 70 23.5, 78 24"
            stroke={stroke}
            strokeWidth="1.35"
          />
          <path
            d="M 6 12 C 22 15, 36 22, 54 24.5 L 78 25"
            stroke={muted}
            strokeWidth="1"
            strokeDasharray="2.5 2.5"
          />
          <circle cx="48" cy="22" r="2.2" fill={active ? "#ffffff" : "rgba(255,255,255,0.65)"} />
        </svg>
      );
    case 1:
      // 02 Model Verification: three horizontal gate threshold bars + pass tick
      return (
        <svg viewBox="0 0 84 32" className="h-[28px] w-[76px]" fill="none" aria-hidden="true">
          <line x1="56" y1="4" x2="56" y2="28" stroke={muted} strokeWidth="1" strokeDasharray="2 2" />
          <rect x="8" y="6" width="56" height="4" stroke={muted} strokeWidth="1" />
          <rect x="8" y="6" width="48" height="4" fill={stroke} />
          <rect x="8" y="14" width="56" height="4" stroke={muted} strokeWidth="1" />
          <rect x="8" y="14" width="52" height="4" fill={stroke} />
          <rect x="8" y="22" width="56" height="4" stroke={muted} strokeWidth="1" />
          <rect x="8" y="22" width="44" height="4" fill={stroke} />
          <path d="M 69 13 L 72 16 L 77 10" stroke={stroke} strokeWidth="1.4" />
        </svg>
      );
    case 2:
      // 03 Release Engineering: nested geometric seal + promotion chain
      return (
        <svg viewBox="0 0 84 32" className="h-[28px] w-[76px]" fill="none" aria-hidden="true">
          <polygon points="22,4 32,10 32,22 22,28 12,22 12,10" stroke={stroke} strokeWidth="1.25" />
          <polygon points="22,9 28,12.5 28,19.5 22,23 16,19.5 16,12.5" stroke={muted} strokeWidth="1" />
          <line x1="35" y1="16" x2="76" y2="16" stroke={muted} strokeWidth="1" />
          <circle cx="46" cy="16" r="2" fill={muted} />
          <circle cx="60" cy="16" r="2" fill={stroke} />
          <circle cx="74" cy="16" r="2.5" fill={active ? "#ffffff" : stroke} />
        </svg>
      );
    case 3:
      // 04 Model Export: graph transform nodes (Source -> ONNX parity)
      return (
        <svg viewBox="0 0 84 32" className="h-[28px] w-[76px]" fill="none" aria-hidden="true">
          <rect x="6" y="10" width="16" height="12" stroke={muted} strokeWidth="1.1" />
          <line x1="22" y1="16" x2="36" y2="16" stroke={stroke} strokeWidth="1.1" />
          <polygon points="42,7 50,16 42,25 34,16" stroke={stroke} strokeWidth="1.2" />
          <line x1="50" y1="16" x2="62" y2="16" stroke={stroke} strokeWidth="1.1" />
          <rect x="62" y="8" width="16" height="16" stroke={stroke} strokeWidth="1.25" />
          <line x1="66" y1="14" x2="74" y2="14" stroke={stroke} strokeWidth="1" />
          <line x1="66" y1="18" x2="74" y2="18" stroke={muted} strokeWidth="1" />
        </svg>
      );
    case 4:
      // 05 Deployment & Serving: immutable container + endpoint allocation bars
      return (
        <svg viewBox="0 0 84 32" className="h-[28px] w-[76px]" fill="none" aria-hidden="true">
          <rect x="6" y="6" width="22" height="20" stroke={stroke} strokeWidth="1.2" />
          <line x1="6" y1="12" x2="28" y2="12" stroke={muted} strokeWidth="1" />
          <path d="M 28 16 H 40" stroke={stroke} strokeWidth="1.1" />
          <rect x="40" y="7" width="38" height="6" stroke={muted} strokeWidth="1" />
          <rect x="40" y="7" width="38" height="6" fill={active ? "rgba(255,255,255,0.22)" : "rgba(255,255,255,0.12)"} />
          <rect x="40" y="19" width="38" height="6" stroke={muted} strokeWidth="1" />
          <rect x="40" y="19" width="26" height="6" fill={stroke} />
        </svg>
      );
    default:
      // 06 Monitoring & Rollback: drift threshold waveform + revert vector
      return (
        <svg viewBox="0 0 84 32" className="h-[28px] w-[76px]" fill="none" aria-hidden="true">
          <line x1="6" y1="10" x2="78" y2="10" stroke={muted} strokeWidth="1" strokeDasharray="2.5 2.5" />
          <path
            d="M 6 20 L 18 18 L 28 20 L 38 15 L 48 18 L 56 8 L 66 19 L 78 19"
            stroke={stroke}
            strokeWidth="1.3"
          />
          <circle cx="56" cy="8" r="2.2" fill={active ? "#ffffff" : stroke} />
          <path d="M 74 27 H 42 M 42 27 L 46 24 M 42 27 L 46 30" stroke={muted} strokeWidth="1.1" />
        </svg>
      );
  }
};

export const PlatformSection = () => {
  const [selectedIndex, setSelectedIndex] = useState<number>(0);
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);
  const [reducedMotion, setReducedMotion] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );

  const detailPanelRef = useRef<HTMLDivElement | null>(null);
  const sheenRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    const panel = detailPanelRef.current;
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
      sheen.style.setProperty("--px", `${currentX.toFixed(1)}%`);
      sheen.style.setProperty("--py", `${currentY.toFixed(1)}%`);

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

  const activeCapability: PlatformCapability =
    PLATFORM_CAPABILITIES[hoveredIndex ?? selectedIndex] ?? PLATFORM_CAPABILITIES[0];

  return (
    <section
      id="platform"
      aria-labelledby="platform-section-heading"
      data-testid="platform-section"
      data-reduced-motion={reducedMotion ? "true" : "false"}
      className="relative border-t border-solid border-white/16 px-[25px] py-[44px] ipad:px-[48px] ipad:py-[56px] desktop-sm:px-[41px] desktop-sm:py-[72px]"
    >
      {/* Section Header */}
      <div className="flex flex-col gap-5 desktop-sm:flex-row desktop-sm:items-end desktop-sm:justify-between">
        <div>
          <p className="font-geist text-[13px] leading-[20px] font-medium text-white/55 ipad:text-[14px]">
            The ModelShip Platform
          </p>

          <h2
            id="platform-section-heading"
            style={{ backgroundImage: SHEEN_FILL }}
            className="mt-2 max-w-[780px] text-balance bg-clip-text font-gemunu text-[32px] leading-[36px] font-medium tracking-[-0.02em] text-transparent ipad:text-[46px] ipad:leading-[50px] desktop-sm:text-[52px] desktop-sm:leading-[56px]"
          >
            The Engineering Behind Every Reliable Release.
          </h2>

          <p className="mt-3 max-w-[660px] font-geist text-[14px] leading-[21px] font-normal text-white/65 ipad:text-[15px] ipad:leading-[22px]">
            From experiment tracking to production monitoring, ModelShip provides the infrastructure
            to verify, manage and operate machine learning releases.
          </p>
        </div>

        <div className="flex items-center gap-3 self-start desktop-sm:self-auto">
          <span
            data-testid="platform-step-counter"
            className="font-geist-mono text-[12px] tracking-[0.04em] tabular-nums text-white/55"
          >
            {activeCapability.code} / 06
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              aria-label="Previous capability"
              onClick={() => {
                setHoveredIndex(null);
                setSelectedIndex((prev) => getAdjacentCapabilityIndex(prev, -1));
              }}
              className="inline-flex h-[40px] min-w-[44px] cursor-pointer items-center justify-center border border-solid border-white/16 px-3.5 font-geist text-[13px] font-medium whitespace-nowrap shrink-0 text-white/80 transition-[opacity,border-color] duration-150 hover:border-white/45 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            >
              Previous
            </button>
            <button
              type="button"
              aria-label="Next capability"
              onClick={() => {
                setHoveredIndex(null);
                setSelectedIndex((prev) => getAdjacentCapabilityIndex(prev, 1));
              }}
              className="inline-flex h-[40px] min-w-[44px] cursor-pointer items-center justify-center border border-solid border-[#dbdbdb] bg-[#d9d9d9] px-3.5 font-geist text-[13px] font-medium whitespace-nowrap shrink-0 text-[#252525] transition-opacity duration-150 hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {/* Connected Six-Capability Editorial Grid */}
      <div
        data-testid="platform-capabilities-grid"
        className="mt-[32px] grid grid-cols-1 border-t border-l border-solid border-white/16 bg-[#1e1e1e]/75 ipad:grid-cols-2 desktop-sm:grid-cols-3"
      >
        {PLATFORM_CAPABILITIES.map((cap) => {
          const isSelected = cap.index === selectedIndex;
          const isActive = cap.index === activeCapability.index;

          return (
            <button
              key={cap.id}
              type="button"
              aria-pressed={isSelected}
              onClick={() => setSelectedIndex(cap.index)}
              onMouseEnter={() => setHoveredIndex(cap.index)}
              onMouseLeave={() => setHoveredIndex(null)}
              onFocus={() => setHoveredIndex(cap.index)}
              onBlur={() => setHoveredIndex(null)}
              className={`group relative flex cursor-pointer flex-col justify-between border-r border-b border-solid border-white/16 p-6 text-left transition-colors duration-150 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-white ipad:p-7 ${
                isActive ? "bg-[#292929]" : "bg-[#1f1f1f]/80 hover:bg-[#252525]"
              }`}
            >
              {isActive && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-x-0 top-0 h-[2px] bg-white/80"
                />
              )}

              <div>
                <div className="flex items-center justify-between gap-4">
                  <span
                    className={`font-geist-mono text-[22px] leading-none font-medium tabular-nums transition-colors duration-150 ${
                      isActive ? "text-white" : "text-white/40 group-hover:text-white/75"
                    }`}
                  >
                    {cap.code}
                  </span>

                  <CapabilityGlyph index={cap.index} active={isActive} />
                </div>

                <h3 className="mt-5 font-gemunu text-[24px] leading-[28px] font-medium tracking-[-0.01em] text-white ipad:text-[26px] ipad:leading-[30px]">
                  {cap.title}
                </h3>

                <p className="mt-2.5 font-geist text-[13.5px] leading-[21px] font-normal text-white/65">
                  {cap.description}
                </p>
              </div>

              <div className="mt-6 flex items-center justify-between gap-2 border-t border-solid border-white/10 pt-3.5">
                <span className="truncate font-geist-mono text-[11px] text-white/45">
                  {cap.lifecycleCoverage}
                </span>
                <span
                  className={`shrink-0 font-geist text-[12px] font-medium transition-colors duration-150 ${
                    isSelected
                      ? "text-white"
                      : isActive
                        ? "text-white/75"
                        : "text-white/40 group-hover:text-white/70"
                  }`}
                >
                  {isSelected ? "Active" : "Inspect →"}
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Connected Technical Inspection Strip */}
      <div
        ref={detailPanelRef}
        data-testid="platform-inspector"
        className="relative overflow-hidden border-x border-b border-solid border-white/16 bg-[#1b1b1b]"
      >
        <div
          ref={sheenRef}
          aria-hidden="true"
          style={{
            background:
              "radial-gradient(460px circle at var(--px, 50%) var(--py, 30%), rgba(255,255,255,0.07), rgba(255,255,255,0.015) 48%, transparent 72%)",
          }}
          className="pointer-events-none absolute inset-0"
        />

        <div
          key={activeCapability.id}
          className="relative z-10 grid grid-cols-1 divide-y divide-white/12 animate-[lifecycle-fade_200ms_cubic-bezier(0.16,1,0.3,1)_both] motion-reduce:animate-none desktop-sm:grid-cols-[1.3fr_1fr] desktop-sm:divide-x desktop-sm:divide-y-0"
        >
          <div className="px-6 py-5">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
              <span className="font-geist-mono text-[12px] tabular-nums text-white/50">
                {activeCapability.code}
              </span>
              <span aria-hidden="true" className="text-white/30">
                —
              </span>
              <span className="font-gemunu text-[22px] leading-[26px] font-medium text-white">
                {activeCapability.title}
              </span>
              <span aria-hidden="true" className="text-white/30">
                ·
              </span>
              <span className="font-geist-mono text-[11.5px] text-white/50">
                {activeCapability.lifecycleCoverage}
              </span>
            </div>

            <p className="mt-2 max-w-[66ch] font-geist text-[13.5px] leading-[21px] text-white/70">
              {activeCapability.verificationNote}
            </p>
          </div>

          <div className="flex flex-col justify-between gap-3 px-6 py-5">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
              <span className="font-geist text-[12px] font-medium text-white/50">
                Subsystem boundary
              </span>
              <span className="font-geist text-[13px] font-medium text-white/85">
                {activeCapability.artifactPair}
              </span>
            </div>

            <div className="border-t border-solid border-white/10 pt-3">
              <pre className="whitespace-pre-wrap break-words font-geist-mono text-[12px] leading-[18px] text-[#e5e5e5]">
                <code>$ {activeCapability.cliCommand}</code>
              </pre>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
