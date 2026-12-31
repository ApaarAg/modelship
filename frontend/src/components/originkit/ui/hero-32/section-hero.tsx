/* eslint-disable */
"use client";

import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import BloomWaveText from "@/components/originkit/ui/bloom-wave-text";
import MaskedHeading from "@/components/reactbits/MaskedHeading";
import maskedHeadingTexture from "@/assets/images/masked_heading_texture_1796910740519.jpg";
import { ArchitectureSection } from "@/components/originkit/ui/hero-32/architecture-section";
import { AsciiPortrait } from "@/components/originkit/ui/hero-32/ascii-portrait";
import { InfoModal, type PanelId } from "@/components/originkit/ui/hero-32/info-modal";
import { LifecycleSection } from "@/components/originkit/ui/hero-32/lifecycle-section";
import { Navbar } from "@/components/originkit/ui/hero-32/navbar";
import { PlatformSection } from "@/components/originkit/ui/hero-32/platform-section";
import { Steps } from "@/components/originkit/ui/hero-32/steps";

const PAGE = "bg-[#232323]";
const RULE = "border-solid border-white/16";
const HERO_LINE_1 = "Build, Verify & Ship";
const HERO_LINE_2 = "Machine Learning Models";
const HERO_HEADLINE = `${HERO_LINE_1} ${HERO_LINE_2}`;

interface LineLayout {
  fontSize: number;
  lineHeightPx: number;
  canvasHeight: number;
  line1Width: number;
  line2Width: number;
  line1BoxWidth: number;
  line2BoxWidth: number;
  line1OffsetLeft: number;
  line2OffsetLeft: number;
}

const computeLineLayout = (slotWidth: number, viewportWidth: number): LineLayout => {
  const targetSize = viewportWidth < 768 ? 38 : viewportWidth < 1280 ? 52 : 60;
  let w1 = targetSize * 6.9;
  let w2 = targetSize * 8.9;

  if (typeof document !== "undefined") {
    const c = document.createElement("canvas");
    const cx = c.getContext("2d");
    if (cx) {
      cx.font = `normal 500 ${targetSize}px "Gemunu Libre", system-ui, sans-serif`;
      w1 = cx.measureText(HERO_LINE_1).width || w1;
      w2 = cx.measureText(HERO_LINE_2).width || w2;
    }
  }

  const maxNatural = Math.max(w1, w2, 1);
  const safeSlot = Math.max(240, slotWidth - 4);
  const shrink = maxNatural > safeSlot ? safeSlot / maxNatural : 1;
  const fontSize = Math.max(26, Math.floor(targetSize * shrink));
  const line1Width = w1 * (fontSize / targetSize);
  const line2Width = w2 * (fontSize / targetSize);
  const padX = Math.max(18, Math.round(fontSize * 0.45));

  const line1BoxWidth = Math.max(Math.ceil(line1Width + padX * 2), Math.ceil(line1Width / 0.84));
  const line2BoxWidth = Math.max(Math.ceil(line2Width + padX * 2), Math.ceil(line2Width / 0.84));
  const lineHeightPx = Math.round(fontSize * 1.06);
  const canvasHeight = Math.round(fontSize * 1.46);

  return {
    fontSize,
    lineHeightPx,
    canvasHeight,
    line1Width,
    line2Width,
    line1BoxWidth,
    line2BoxWidth,
    line1OffsetLeft: Math.round((line1BoxWidth - line1Width) / 2),
    line2OffsetLeft: Math.round((line2BoxWidth - line2Width) / 2),
  };
};

export const SectionHero = () => {
  const [activePanel, setActivePanel] = useState<PanelId | null>(null);
  const headlineSlotRef = useRef<HTMLHeadingElement | null>(null);
  const [lineLayout, setLineLayout] = useState<LineLayout>(() => computeLineLayout(640, 1440));

  useEffect(() => {
    const sync = () => {
      const vw = window.innerWidth;
      const fallbackW = vw >= 1280 ? 640 : vw >= 768 ? 580 : Math.max(280, vw - 74);
      const slotW = headlineSlotRef.current?.clientWidth || fallbackW;
      setLineLayout(computeLineLayout(slotW, vw));
    };

    sync();
    document.fonts?.ready?.then(sync).catch(() => {});

    const ro =
      typeof ResizeObserver !== "undefined" && headlineSlotRef.current
        ? new ResizeObserver(sync)
        : null;
    if (ro && headlineSlotRef.current) ro.observe(headlineSlotRef.current);
    window.addEventListener("resize", sync);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", sync);
    };
  }, []);

  const lineVerticalPad = Math.max(0, Math.round((lineLayout.canvasHeight - lineLayout.lineHeightPx) / 2));

  return (
    <main
      className={`animate-hero-reveal relative flex min-h-dvh w-full flex-col ${PAGE}`}
    >
      <div className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col min-h-[874px] ipad:min-h-[1068px] desktop-sm:min-h-[831px]">
        <div
          className={`mx-[11px] flex flex-1 flex-col border-x ${RULE} ipad:mx-[62px] desktop-sm:mx-[80px]`}
        >
          <div className="contents desktop-sm:flex desktop-sm:min-h-dvh desktop-sm:max-h-[1141px] desktop-sm:flex-none desktop-sm:flex-col">
            <Navbar onOpenPanel={setActivePanel} />

            <div
              className={`flex shrink-0 flex-col border-b ${RULE} desktop-sm:grow desktop-sm:flex-row`}
            >
              {/* Left Hero Visual Cell: ASCII Sentinel Portrait + Reveal Lens */}
              <div
                className={`relative flex min-h-[320px] shrink-0 items-center justify-center overflow-hidden border-b ${RULE} ipad:min-h-[380px] desktop-sm:min-h-0 desktop-sm:w-[500px] desktop-sm:flex-none desktop-sm:border-b-0 desktop-sm:border-r`}
              >
                <AsciiPortrait />
              </div>

              {/* Right Copy Cell */}
              <div className="flex shrink-0 flex-col justify-start overflow-x-clip px-[25px] pt-[26px] pb-[30px] ipad:px-[48px] ipad:pt-[34px] ipad:pb-[36px] desktop-sm:min-h-0 desktop-sm:flex-1 desktop-sm:justify-center desktop-sm:py-[36px] desktop-sm:pr-[41px] desktop-sm:pl-[46px]">
                <p className="font-geist text-[13px] leading-[18px] font-medium text-white/60">
                  ML Release Engineering Toolkit
                </p>

                <h1 ref={headlineSlotRef} className="mt-3.5 w-full max-w-[660px]">
                  <span className="sr-only">{HERO_HEADLINE}</span>
                  <div
                    aria-hidden="true"
                    data-testid="bloom-wave-headline"
                    className="flex flex-col items-start"
                    style={{
                      marginTop: -lineVerticalPad,
                      marginBottom: -lineVerticalPad,
                    }}
                  >
                    <div
                      style={{
                        marginLeft: -lineLayout.line1OffsetLeft,
                        width: lineLayout.line1BoxWidth,
                        height: lineLayout.canvasHeight,
                      }}
                    >
                      <BloomWaveText
                        text={HERO_LINE_1}
                        ink="#d4d4d4"
                        background="transparent"
                        density={60}
                        flowerSize={82}
                        speed={22}
                        hold={0.6}
                        autoPlay={true}
                        placement={{ x: 0, y: 0, angle: 0, tilt: 0 }}
                        font={{
                          fontFamily: "Gemunu Libre",
                          fontWeight: 500,
                          fontSize: lineLayout.fontSize,
                          lineHeight: 1.04,
                        }}
                        style={{
                          width: lineLayout.line1BoxWidth,
                          height: lineLayout.canvasHeight,
                          minWidth: 0,
                          minHeight: 0,
                        }}
                      />
                    </div>
                    <div
                      style={{
                        marginTop: -(lineVerticalPad * 2),
                        marginLeft: -lineLayout.line2OffsetLeft,
                        width: lineLayout.line2BoxWidth,
                        height: lineLayout.canvasHeight,
                      }}
                    >
                      <BloomWaveText
                        text={HERO_LINE_2}
                        ink="#d4d4d4"
                        background="transparent"
                        density={60}
                        flowerSize={82}
                        speed={22}
                        hold={0.6}
                        autoPlay={true}
                        placement={{ x: 0, y: 0, angle: 0, tilt: 0 }}
                        font={{
                          fontFamily: "Gemunu Libre",
                          fontWeight: 500,
                          fontSize: lineLayout.fontSize,
                          lineHeight: 1.04,
                        }}
                        style={{
                          width: lineLayout.line2BoxWidth,
                          height: lineLayout.canvasHeight,
                          minWidth: 0,
                          minHeight: 0,
                        }}
                      />
                    </div>
                  </div>
                </h1>

                <p className="mt-2.5 max-w-[520px] font-geist text-[14px] leading-[22px] font-normal text-white/65">
                  Take machine learning models from experimentation to production. Manage quality
                  gates, signed releases, deployment, monitoring and rollback through one unified
                  platform.
                </p>

                <div className="mt-6 flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => setActivePanel("documentation")}
                    className="inline-flex h-[42px] shrink-0 cursor-pointer items-center justify-center whitespace-nowrap border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-5 font-geist text-[13px] leading-[18px] font-medium text-[#232323] transition-[opacity,transform] duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white active:scale-[0.98] motion-reduce:active:scale-100 [@media(hover:hover)_and_(pointer:fine)]:hover:opacity-90"
                  >
                    View Documentation
                  </button>
                  <a
                    href="#platform"
                    className="inline-flex h-[42px] shrink-0 cursor-pointer items-center justify-center whitespace-nowrap border border-solid border-white/35 px-5 font-geist text-[13px] leading-[18px] font-medium text-white transition-[opacity,border-color,transform] duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white active:scale-[0.98] motion-reduce:active:scale-100 [@media(hover:hover)_and_(pointer:fine)]:hover:border-white/70"
                  >
                    Explore Platform
                  </a>
                </div>
              </div>
            </div>

            <Steps onSelectStep={setActivePanel} />
          </div>

          <LifecycleSection />
          <PlatformSection />
          <ArchitectureSection />

          {/* Closing Display Band with MaskedHeading Spotlight & Parallax */}
          <section
            aria-labelledby="console-showcase-heading"
            data-testid="masked-heading-showcase"
            className={`relative overflow-hidden border-t ${RULE} bg-[#1c1c1c] px-[25px] py-[48px] ipad:px-[48px] ipad:py-[64px] desktop-sm:px-[41px] desktop-sm:py-[76px]`}
          >
            <div className="flex flex-col gap-6 desktop-sm:flex-row desktop-sm:items-end desktop-sm:justify-between">
              <div className="min-w-0 flex-1">
                <p className="font-geist text-[13px] leading-[20px] font-medium text-white/55 ipad:text-[14px]">
                  ModelShip Control Plane
                </p>

                <MaskedHeading
                  id="console-showcase-heading"
                  text="Ship Models With Proof."
                  tag="h2"
                  mediaType="image"
                  src={maskedHeadingTexture}
                  fillScale={1.32}
                  parallax={30}
                  drift={16}
                  hoverZoom={0.05}
                  brightness={1.65}
                  saturation={0}
                  spotlight
                  spotlightRadius={240}
                  outline
                  outlineColor="rgba(255, 255, 255, 0.42)"
                  outlineWidth={1}
                  reveal="rise"
                  duration={1.0}
                  stagger={0.08}
                  trigger="view"
                  align="left"
                  weight={600}
                  tracking={-0.025}
                  lineHeight={1.04}
                  textScale={0.084}
                  className="mt-2.5 max-w-[920px] font-gemunu"
                />

                <p className="mt-4 max-w-[60ch] font-geist text-[14px] leading-[22px] text-white/65 ipad:text-[15px]">
                  Inspect experiments, verify candidate artifacts against quality gates, authorize
                  cryptographically signed releases, and monitor production serving in one unified
                  console.
                </p>
              </div>

              <div className="flex shrink-0 flex-wrap items-center gap-3">
                <Link
                  to="/console"
                  className="inline-flex h-[42px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-5 font-geist text-[13px] font-medium text-[#232323] transition-opacity duration-150 hover:opacity-90 whitespace-nowrap shrink-0"
                >
                  Open Console
                </Link>
                <Link
                  to="/console/api-docs"
                  className="inline-flex h-[42px] cursor-pointer items-center justify-center border border-solid border-white/30 px-5 font-geist text-[13px] font-medium text-white transition-colors duration-150 hover:border-white/70 whitespace-nowrap shrink-0"
                >
                  Explore API Spec
                </Link>
              </div>
            </div>
          </section>

          <footer
            className={`border-t ${RULE} px-[25px] py-[28px] ipad:px-[48px] desktop-sm:px-[41px]`}
          >
            <div className="flex flex-col gap-5 ipad:flex-row ipad:items-center ipad:justify-between">
              <div className="flex flex-col gap-1">
                <span className="font-gemunu text-[22px] leading-[24px] font-bold tracking-[-0.02em] text-white">
                  ModelShip
                </span>
                <p className="font-geist text-[13px] leading-[19px] text-white/55">
                  Deterministic ML release engineering from experiment to production.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
                <a
                  href="#lifecycle"
                  className="inline-flex min-h-10 items-center font-geist text-[13px] text-white/70 underline-offset-4 hover:text-white hover:underline whitespace-nowrap shrink-0"
                >
                  Lifecycle
                </a>
                <a
                  href="#platform"
                  className="inline-flex min-h-10 items-center font-geist text-[13px] text-white/70 underline-offset-4 hover:text-white hover:underline whitespace-nowrap shrink-0"
                >
                  Platform
                </a>
                <a
                  href="#architecture"
                  className="inline-flex min-h-10 items-center font-geist text-[13px] text-white/70 underline-offset-4 hover:text-white hover:underline whitespace-nowrap shrink-0"
                >
                  Architecture
                </a>
                <button
                  type="button"
                  onClick={() => setActivePanel("documentation")}
                  className="inline-flex min-h-10 cursor-pointer items-center font-geist text-[13px] text-white/70 underline-offset-4 hover:text-white hover:underline whitespace-nowrap shrink-0"
                >
                  Documentation
                </button>
                <button
                  type="button"
                  onClick={() => setActivePanel("contact")}
                  className="inline-flex min-h-10 cursor-pointer items-center font-geist text-[13px] text-white/70 underline-offset-4 hover:text-white hover:underline whitespace-nowrap shrink-0"
                >
                  Contact
                </button>
                <Link
                  to="/console"
                  className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/35 bg-white/[0.06] px-4 font-geist text-[13px] font-medium text-white transition-colors duration-150 hover:border-white/70 hover:bg-white/[0.12] whitespace-nowrap shrink-0"
                >
                  Open Console
                </Link>
              </div>
            </div>
          </footer>
        </div>
      </div>
      <InfoModal panel={activePanel} onClose={() => setActivePanel(null)} />
    </main>
  );
};
