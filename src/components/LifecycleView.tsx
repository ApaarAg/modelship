import { useState } from 'react';
import { LIFECYCLE_STAGES, LifecycleStage } from '../engine/lifecycleData';

interface LifecycleViewProps {
  visible: boolean;
  onBack: () => void;
  reducedMotion: boolean;
}

export function LifecycleView({ visible, onBack, reducedMotion }: LifecycleViewProps) {
  const [activeIndex, setActiveIndex] = useState<number>(4); // Default: 05 Release
  const activeStage: LifecycleStage = LIFECYCLE_STAGES[activeIndex];

  return (
    <section
      aria-label="ModelShip End-to-End Lifecycle"
      aria-hidden={!visible}
      className={`fixed inset-0 z-20 flex flex-col justify-between px-6 py-7 md:px-12 md:py-10 transition-opacity duration-500 ${
        visible ? 'opacity-100 pointer-events-auto' : 'opacity-0 pointer-events-none'
      }`}
    >
      {/* Top Header */}
      <div className="max-w-3xl mx-auto text-center pt-1">
        <p className="font-mono-tech text-[11px] tracking-[0.18em] uppercase text-[#24C8F4]/85 mb-2.5">
          END-TO-END RELEASE PIPELINE
        </p>
        <h2 className="text-3xl md:text-[44px] font-semibold leading-[1.08] tracking-[-0.03em] hero-headline-gradient mb-3">
          One lifecycle. Complete control.
        </h2>
        <p className="text-sm md:text-[15px] leading-relaxed text-white/62 max-w-xl mx-auto">
          Every stage of your ML model&apos;s journey, connected through one release engineering
          platform.
        </p>
      </div>

      {/* Main Pipeline + Active Stage Inspector */}
      <div className="w-full max-w-[1320px] mx-auto my-auto flex flex-col gap-6 md:gap-8">
        {/* Desktop Gently Curved Horizontal Pipeline */}
        <div className="hidden lg:block relative pt-6 pb-4">
          {/* Connecting SVG Curved Spine */}
          <svg
            viewBox="0 0 1320 120"
            preserveAspectRatio="none"
            aria-hidden="true"
            className="w-full h-[120px] absolute top-3 left-0 pointer-events-none"
          >
            <defs>
              <linearGradient id="pipelineGrad" x1="0%" y1="0%" x2="100%" y2="0%">
                <stop offset="0%" stopColor="rgba(36, 200, 244, 0.25)" />
                <stop offset="50%" stopColor="rgba(56, 189, 248, 0.72)" />
                <stop offset="100%" stopColor="rgba(124, 92, 255, 0.45)" />
              </linearGradient>
            </defs>
            <path
              d="M 44 64 Q 340 16, 660 64 T 1276 64"
              fill="none"
              stroke="url(#pipelineGrad)"
              strokeWidth="1.5"
            />
            {!reducedMotion && (
              <circle r="3.5" fill="#7dd3fc">
                <animateMotion
                  dur="5.5s"
                  repeatCount="indefinite"
                  path="M 44 64 Q 340 16, 660 64 T 1276 64"
                />
              </circle>
            )}
          </svg>

          {/* 15 Interconnected Stage Nodes */}
          <div className="relative grid grid-cols-15 gap-1 items-start">
            {LIFECYCLE_STAGES.map((stage, i) => {
              const t = i / (LIFECYCLE_STAGES.length - 1);
              // Gentle sinusoidal wave matching SVG curve
              const yOffset = Math.round(-Math.sin(t * Math.PI * 2) * 20);
              const isSelected = i === activeIndex;
              return (
                <div
                  key={stage.id}
                  style={{ transform: `translateY(${yOffset}px)` }}
                  className="flex flex-col items-center text-center"
                >
                  <span className="font-mono-tech text-[10px] tracking-[0.1em] text-white/40 mb-2">
                    {stage.index}
                  </span>
                  <button
                    type="button"
                    onMouseEnter={() => setActiveIndex(i)}
                    onFocus={() => setActiveIndex(i)}
                    onClick={() => setActiveIndex(i)}
                    aria-pressed={isSelected}
                    className={`w-10 h-10 rounded-full flex items-center justify-center transition-all duration-200 cursor-pointer border focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#24C8F4] ${
                      isSelected
                        ? 'bg-[#24C8F4]/25 border-[#24C8F4] shadow-[0_0_22px_rgba(36,200,244,0.45)] scale-110'
                        : 'bg-[#101620] border-white/20 hover:border-[#24C8F4]/70 hover:bg-[#172233]'
                    }`}
                    aria-label={`${stage.index} ${stage.name}`}
                  >
                    <span
                      className={`w-2.5 h-2.5 rounded-full transition-colors duration-200 ${
                        isSelected ? 'bg-[#7dd3fc]' : 'bg-white/45'
                      }`}
                    />
                  </button>
                  <span
                    className={`mt-2.5 text-[11.5px] font-medium leading-tight transition-colors duration-150 ${
                      isSelected ? 'text-white' : 'text-white/60'
                    }`}
                  >
                    {stage.name}
                  </span>
                </div>
              );
            })}
          </div>
        </div>

        {/* Tablet & Mobile Grid Pipeline */}
        <div className="grid grid-cols-3 sm:grid-cols-5 gap-2.5 lg:hidden max-h-[38vh] overflow-y-auto pr-1">
          {LIFECYCLE_STAGES.map((stage, i) => {
            const isSelected = i === activeIndex;
            return (
              <button
                key={stage.id}
                type="button"
                onClick={() => setActiveIndex(i)}
                aria-pressed={isSelected}
                className={`p-2.5 rounded-lg border text-left transition-all duration-150 cursor-pointer ${
                  isSelected
                    ? 'bg-[#24C8F4]/18 border-[#24C8F4]/75 text-white'
                    : 'bg-[#101620]/90 border-white/12 text-white/70 hover:border-white/30'
                }`}
              >
                <div className="font-mono-tech text-[10px] text-[#24C8F4]/85 mb-0.5">
                  {stage.index}
                </div>
                <div className="text-xs font-medium truncate">{stage.name}</div>
              </button>
            );
          })}
        </div>

        {/* Stage Information Panel */}
        <div
          className="w-full max-w-4xl mx-auto rounded-2xl border border-white/15 bg-[#0d121b]/95 p-6 md:p-7 shadow-[0_24px_70px_rgba(0,0,0,0.6)]"
          role="region"
          aria-live="polite"
        >
          <div className="flex flex-wrap items-center justify-between gap-4 pb-4 mb-5 border-b border-white/10">
            <div className="flex items-center gap-3">
              <span className="font-mono-tech text-xs tracking-[0.14em] text-[#24C8F4]">
                STAGE {activeStage.index} / 15
              </span>
              <span aria-hidden="true" className="text-white/25">
                ·
              </span>
              <span className="font-mono-tech text-xs tracking-[0.12em] uppercase text-white/55">
                {activeStage.phase}
              </span>
            </div>
            <span className="font-mono-tech text-xs text-white/55">
              Artifact: <span className="text-white/85">{activeStage.artifact}</span>
            </span>
          </div>

          <div className="grid md:grid-cols-3 gap-6 items-start">
            <div>
              <h3 className="text-2xl font-semibold tracking-tight text-white mb-1">
                {activeStage.name}
              </h3>
              <p className="text-xs text-white/50">
                Hover or select any node above to inspect stage guarantees.
              </p>
            </div>
            <div>
              <h4 className="font-mono-tech text-[11px] tracking-[0.14em] uppercase text-white/45 mb-1.5">
                What happens here
              </h4>
              <p className="text-[13.5px] leading-relaxed text-white/78">
                {activeStage.whatHappens}
              </p>
            </div>
            <div>
              <h4 className="font-mono-tech text-[11px] tracking-[0.14em] uppercase text-[#24C8F4]/85 mb-1.5">
                What ModelShip provides
              </h4>
              <p className="text-[13.5px] leading-relaxed text-white/88">
                {activeStage.whatModelShipProvides}
              </p>
            </div>
          </div>
        </div>
      </div>

      {/* Bottom Reassemble Action */}
      <div className="flex justify-center pt-2">
        <button
          type="button"
          onClick={onBack}
          className="px-6 py-2.5 rounded-full text-sm font-medium text-white bg-white/[0.08] border border-white/20 hover:border-[#24C8F4]/75 hover:bg-[#24C8F4]/15 transition-all duration-200 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#24C8F4]"
        >
          ← Back to ModelShip
        </button>
      </div>
    </section>
  );
}
