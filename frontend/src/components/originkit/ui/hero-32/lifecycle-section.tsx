/* eslint-disable */
"use client";

import { useEffect, useMemo, useState } from "react";
import AccordionOS from "@/components/originkit/ui/accordion-os";
import SeleniteChips from "@/components/originkit/ui/selenite-chips";
import {
  LIFECYCLE_STAGES,
  LIFECYCLE_TRACKS,
  computePipelineProgress,
  getAdjacentStageIndex,
  getFirstStageIndexForTrack,
  getStagesForTrack,
  getTrackIndexForStage,
  splitLifecycleRows,
  type LifecycleStage,
} from "@/components/originkit/ui/hero-32/lifecycle-data";
import {
  TRACK_SCHEMATICS,
  buildStageSchematics,
} from "@/components/originkit/ui/hero-32/lifecycle-schematics";

const SHEEN_FILL = "linear-gradient(0deg, #afafaf 0%, #d7d7d7 100%)";

const formatChipLabel = (stage: LifecycleStage) => `${stage.code} ${stage.label}`;
const noopItemChange = () => {};

export const LifecycleSection = () => {
  const [activeIndex, setActiveIndex] = useState<number>(3);
  const [syncBump, setSyncBump] = useState<number>(0);
  const [reducedMotion, setReducedMotion] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const activeStage = LIFECYCLE_STAGES[activeIndex];
  const activeTrackIndex = getTrackIndexForStage(activeIndex);
  const trackStages = getStagesForTrack(activeTrackIndex);
  const [topRow, bottomRow] = splitLifecycleRows(LIFECYCLE_STAGES);
  const tabletRows = [
    LIFECYCLE_STAGES.slice(0, 4),
    LIFECYCLE_STAGES.slice(4, 8),
    LIFECYCLE_STAGES.slice(8, 12),
    LIFECYCLE_STAGES.slice(12, 14),
  ];
  const progress = computePipelineProgress(activeIndex);
  const bottomRowActive = activeIndex >= 7;

  const accordionItems = useMemo(
    () =>
      LIFECYCLE_TRACKS.map((track) => ({
        badge: track.badge,
        title: track.track,
        claim: track.claim,
        image: TRACK_SCHEMATICS[track.index],
        alt: `Monochrome engineering schematic for ${track.track}`,
      })),
    [],
  );

  const stageAccordionItems = useMemo(() => {
    const [overviewImg, specImg, ioImg, cliImg] = buildStageSchematics(activeStage, trackStages);
    return [
      {
        badge: activeStage.code,
        title: activeStage.label,
        claim: activeStage.summary,
        image: overviewImg,
        alt: `Monochrome stage overview for ${activeStage.code} ${activeStage.label}`,
      },
      {
        badge: "SPEC",
        title: "Execution Detail",
        claim: activeStage.detail,
        image: specImg,
        alt: `Execution specification for ${activeStage.label}`,
      },
      {
        badge: "I/O",
        title: "Artifact Handoff",
        claim: `${activeStage.inputArtifact} → ${activeStage.outputArtifact}`,
        image: ioImg,
        alt: `Artifact handoff diagram for ${activeStage.label}`,
      },
      {
        badge: "CLI",
        title: "Toolkit Command",
        claim: `$ ${activeStage.command}`,
        image: cliImg,
        alt: `Toolkit command reference for ${activeStage.label}`,
      },
    ];
  }, [activeStage, trackStages]);

  const handleAccordionChange = (nextTrackIndex: number | null) => {
    if (nextTrackIndex === null) return;
    if (getTrackIndexForStage(activeIndex) !== nextTrackIndex) {
      setActiveIndex(getFirstStageIndexForTrack(nextTrackIndex));
    }
  };

  const handleRowChange = (rowStages: readonly LifecycleStage[], pickedLabels: string[]) => {
    const activeLabel = formatChipLabel(activeStage);
    const newlyPicked = pickedLabels.find((lbl) => lbl !== activeLabel);
    if (newlyPicked) {
      const target = rowStages.find((s) => formatChipLabel(s) === newlyPicked);
      if (target) setActiveIndex(target.index);
      return;
    }
    if (pickedLabels.length === 0) {
      // Clicking the already-active chip keeps it selected rather than clearing the active stage.
      setSyncBump((b) => b + 1);
    }
  };

  const renderSeleniteRow = (
    rowStages: readonly LifecycleStage[],
    rowKey: string,
    height: number,
    scale: number,
  ) => (
    <SeleniteChips
      key={`${rowKey}-${syncBump}`}
      items={rowStages.map((stage) => ({
        label: formatChipLabel(stage),
        picked: stage.index === activeIndex,
      }))}
      background="transparent"
      chipColor="#1a1a1a"
      borderColor="rgba(255, 255, 255, 0.16)"
      dotColor="rgba(255, 255, 255, 0.14)"
      glassColor="rgba(255, 255, 255, 0.18)"
      textColor="rgba(255, 255, 255, 0.72)"
      activeTextColor="#ffffff"
      radius={3}
      scale={scale}
      font={{ fontFamily: "Geist", fontWeight: 500 }}
      advanced={{
        height: 26,
        padding: 10,
        checkLeft: 7,
        checkGap: 5,
        gap: 7.5,
        textSize: 10.5,
        sheen: 24,
        rim: 76,
        rimWidth: 0.45,
        dotPitch: 2.2,
        dotSize: 0.35,
      }}
      onChange={(picked) => handleRowChange(rowStages, picked)}
      style={{ width: "100%", height, aspectRatio: "auto" }}
    />
  );

  return (
    <section
      id="lifecycle"
      aria-labelledby="lifecycle-section-heading"
      data-testid="lifecycle-section"
      data-reduced-motion={reducedMotion ? "true" : "false"}
      className="relative border-t border-solid border-white/16 px-[25px] py-[44px] ipad:px-[48px] ipad:py-[56px] desktop-sm:px-[41px] desktop-sm:py-[68px]"
    >
      {/* Section Header */}
      <div className="flex flex-col gap-5 desktop-sm:flex-row desktop-sm:items-end desktop-sm:justify-between">
        <div>
          <p className="font-geist text-[13px] leading-[20px] text-white/50 ipad:text-[14px]">
            Release lifecycle
          </p>

          <h2
            id="lifecycle-section-heading"
            style={{ backgroundImage: SHEEN_FILL }}
            className="mt-2 max-w-[700px] text-balance bg-clip-text font-gemunu text-[32px] leading-[36px] font-medium tracking-[-0.02em] text-transparent ipad:text-[46px] ipad:leading-[50px] desktop-sm:text-[52px] desktop-sm:leading-[56px]"
          >
            From Experiment to Production.
          </h2>

          <p className="mt-3 max-w-[640px] font-geist text-[14px] leading-[21px] font-normal text-white/65 ipad:text-[15px] ipad:leading-[22px]">
            Every model deserves a reliable path to production. ModelShip brings experimentation,
            verification, release engineering and deployment into one connected workflow.
          </p>
        </div>

        <div className="flex items-center gap-3 self-start desktop-sm:self-auto">
          <span
            data-testid="lifecycle-step-counter"
            className="font-geist-mono text-[12px] tracking-[0.04em] tabular-nums text-white/55"
          >
            {activeStage.code} / 14
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              aria-label="Previous stage"
              onClick={() => setActiveIndex((prev) => getAdjacentStageIndex(prev, -1))}
              className="inline-flex h-[40px] min-w-[44px] cursor-pointer items-center justify-center border border-solid border-white/16 px-3.5 font-geist text-[13px] font-medium whitespace-nowrap shrink-0 text-white/80 transition-[opacity,border-color] duration-150 hover:border-white/45 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            >
              Previous
            </button>
            <button
              type="button"
              aria-label="Next stage"
              onClick={() => setActiveIndex((prev) => getAdjacentStageIndex(prev, 1))}
              className="inline-flex h-[40px] min-w-[44px] cursor-pointer items-center justify-center border border-solid border-[#dbdbdb] bg-[#d9d9d9] px-3.5 font-geist text-[13px] font-medium whitespace-nowrap shrink-0 text-[#252525] transition-opacity duration-150 hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {/* Desktop Connected Two-Row Selenite Chips Pipeline (>= 1280px) */}
      <div className="mt-[30px] hidden desktop-sm:block" data-testid="selenite-pipeline-desktop">
        <div className="relative">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 right-[10%] left-[10%] h-px -translate-y-1/2 bg-white/14"
          />
          <div className="relative z-10">
            {renderSeleniteRow(topRow, "desktop-top", 78, 196)}
          </div>
        </div>

        {/* Inter-row stepped bus connector linking 07 Promote -> 08 Export */}
        <div aria-hidden="true" className="relative h-6 w-full">
          <svg
            viewBox="0 0 1000 24"
            preserveAspectRatio="none"
            className="block size-full"
            fill="none"
          >
            <path
              d="M 880 0 V 12 H 120 V 24"
              stroke="rgba(255,255,255,0.14)"
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
            <path
              d="M 880 0 V 12 H 120 V 24"
              stroke={bottomRowActive ? "rgba(255,255,255,0.65)" : "rgba(255,255,255,0.2)"}
              strokeWidth="1.25"
              strokeDasharray="6 6"
              vectorEffect="non-scaling-stroke"
              className={
                bottomRowActive && !reducedMotion
                  ? "animate-[lifecycle-flow_2.4s_linear_infinite]"
                  : undefined
              }
            />
          </svg>
        </div>

        <div className="relative">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 right-[10%] left-[10%] h-px -translate-y-1/2 bg-white/14"
          />
          <div className="relative z-10">
            {renderSeleniteRow(bottomRow, "desktop-bottom", 78, 196)}
          </div>
        </div>
      </div>

      {/* Tablet Multi-Row Selenite Chips Grid (768px - 1279px) */}
      <div className="mt-[26px] hidden space-y-2 ipad:block desktop-sm:hidden">
        {tabletRows.map((row, idx) => (
          <div key={idx} className="relative">
            <div
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 right-[14%] left-[14%] h-px -translate-y-1/2 bg-white/10"
            />
            <div className="relative z-10">
              {renderSeleniteRow(row, `tablet-${idx}`, 64, 175)}
            </div>
          </div>
        ))}
      </div>

      {/* Mobile Vertical Timeline (< 768px) */}
      <div className="relative mt-[26px] pl-7 ipad:hidden">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute top-5 bottom-5 left-[10px] w-px bg-white/16"
        />
        <div
          aria-hidden="true"
          style={{
            transform: `scaleY(${progress})`,
            transformOrigin: "top center",
          }}
          className="pointer-events-none absolute top-5 bottom-5 left-[10px] w-[1.5px] bg-white/75 transition-transform duration-300 ease-out motion-reduce:transition-none"
        />

        <div className="flex flex-col gap-2">
          {LIFECYCLE_STAGES.map((stage) => {
            const isActive = stage.index === activeIndex;
            const isPassed = stage.index <= activeIndex;
            return (
              <button
                key={stage.id}
                type="button"
                aria-pressed={isActive}
                aria-current={isActive ? "step" : undefined}
                onClick={() => setActiveIndex(stage.index)}
                className={`relative flex min-h-[46px] w-full cursor-pointer items-center justify-between border border-solid px-3.5 py-2.5 text-left transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white ${
                  isActive
                    ? "border-white/55 bg-[#2d2d2d]"
                    : isPassed
                      ? "border-white/24 bg-[#232323]"
                      : "border-white/12 bg-[#1f1f1f]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`absolute top-1/2 -left-[21px] size-[6px] -translate-y-1/2 ${
                    isActive
                      ? "bg-white"
                      : isPassed
                        ? "bg-white/60"
                        : "bg-white/25"
                  }`}
                />
                <div className="flex items-center gap-3">
                  <span className="font-geist-mono text-[11px] tabular-nums text-white/50">
                    {stage.code}
                  </span>
                  <span className="font-geist text-[14px] font-medium text-white">
                    {stage.label}
                  </span>
                </div>
                {isActive && (
                  <span className="font-geist text-[11.5px] text-white/65">
                    {stage.track}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Unified Architectural Frame: Dual Originkit AccordionOS Showcases (Tracks | Active Stage) */}
      <div
        data-testid="lifecycle-inspector"
        className="relative mt-[22px] overflow-hidden border border-solid border-white/16 bg-[#181818]"
      >
        <div className="sr-only" aria-live="polite">
          {activeStage.code} {activeStage.label} — {activeStage.summary}
        </div>
        <div className="grid grid-cols-1 divide-y divide-white/14 desktop-sm:grid-cols-2 desktop-sm:divide-x desktop-sm:divide-y-0">
          {/* Left Pane: Originkit AccordionOS Interactive Track Showcase */}
          <div
            data-testid="lifecycle-accordion-os"
            className="h-[320px] w-full bg-[#181818] ipad:h-[420px] desktop-sm:h-[464px]"
          >
            <AccordionOS
              items={accordionItems}
              defaultOpen={activeTrackIndex + 1}
              autoplay={false}
              interval={4.5}
              pauseOnHover={true}
              radius={0}
              scale={100}
              background="#181818"
              font={{
                fontFamily: "Geist",
                fontWeight: 600,
                fontSize: 15,
                letterSpacing: "-0.015em",
                lineHeight: "1.45em",
                textAlign: "left",
              }}
              onItemChange={handleAccordionChange}
              style={{ width: "100%", height: "100%" }}
            />
          </div>

          {/* Right Pane: Matching Originkit AccordionOS Active Stage Showcase */}
          <div
            data-testid="lifecycle-stage-accordion-os"
            className="h-[320px] w-full bg-[#181818] ipad:h-[420px] desktop-sm:h-[464px]"
          >
            <AccordionOS
              items={stageAccordionItems}
              defaultOpen={1}
              autoplay={false}
              interval={4.5}
              pauseOnHover={true}
              radius={0}
              scale={100}
              background="#181818"
              font={{
                fontFamily: "Geist",
                fontWeight: 600,
                fontSize: 15,
                letterSpacing: "-0.015em",
                lineHeight: "1.45em",
                textAlign: "left",
              }}
              onItemChange={noopItemChange}
              style={{ width: "100%", height: "100%" }}
            />
          </div>
        </div>
      </div>
    </section>
  );
};
