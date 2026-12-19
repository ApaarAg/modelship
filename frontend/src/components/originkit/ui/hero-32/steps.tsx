/* eslint-disable */
"use client";

import { TextEffect } from "@/components/core/text-effect";
import {
  GlassTabs,
  GlassTabsContent,
  GlassTabsList,
  GlassTabsTrigger,
} from "@/components/glassyui/glass-tabs";
import type { PanelId } from "@/components/originkit/ui/hero-32/info-modal";

const STEPS: Array<{
  number: string;
  title: string;
  body: string;
  checks: [string, string];
  command: string;
  artifact: string;
  panel: PanelId;
}> = [
  {
    number: "01",
    title: "Validate",
    body: "Evaluate models, verify artifacts and enforce independent quality gates before release.",
    checks: [
      "Verify checksums, tensor schemas, and quantization parity",
      "Enforce holdout accuracy and target-hardware latency budgets",
    ],
    command: "modelship gate verify --policy gates.yaml",
    artifact: "Signed Evaluation Report",
    panel: "validate",
  },
  {
    number: "02",
    title: "Release",
    body: "Create reproducible releases with artifact integrity, signed receipts and controlled promotion.",
    checks: [
      "Bind weights, commit revision, and gate evidence into one record",
      "Advance cryptographically signed releases across target channels",
    ],
    command: "modelship release sign v2.4.0 --receipt",
    artifact: "Cryptographic Release Receipt",
    panel: "release",
  },
  {
    number: "03",
    title: "Deploy & Monitor",
    body: "Deploy models through ONNX-powered serving, track performance and detect drift with rollback support.",
    checks: [
      "Serve verified ONNX graphs with progressive canary rollouts",
      "Detect tail-latency or drift breaches with instant rollback",
    ],
    command: "modelship deploy v2.4.0 --canary 10%",
    artifact: "Live ONNX Serving Revision",
    panel: "deploy",
  },
];

interface StepsProps {
  onSelectStep?: (panel: PanelId) => void;
}

export const Steps = ({ onSelectStep }: StepsProps) => (
  <section
    aria-labelledby="hero-32-steps"
    data-testid="steps-section"
    className="shrink-0 px-[25px] pt-[26px] pb-[34px] ipad:px-[48px] ipad:pt-[32px] ipad:pb-[40px] desktop-sm:px-[41px] desktop-sm:pt-[30px] desktop-sm:pb-[38px]"
  >
    <GlassTabs defaultValue="validate" className="w-full">
      <div className="flex flex-col gap-4 desktop-sm:flex-row desktop-sm:items-center desktop-sm:justify-between">
        <h2
          id="hero-32-steps"
          className="font-geist text-[21px] leading-[28px] font-medium tracking-[-0.025em] text-[#e2e2e2] ipad:text-[25px] ipad:leading-[32px]"
        >
          <TextEffect per="char" preset="fade" as="span" speedReveal={1.4}>
            From Experiment To Production In Three Steps
          </TextEffect>
        </h2>

        <GlassTabsList
          aria-label="Three-step release workflow"
          className="w-full desktop-sm:w-auto desktop-sm:min-w-[460px]"
        >
          {STEPS.map(({ number, title, panel }) => (
            <GlassTabsTrigger
              key={panel}
              value={panel}
              className="flex-auto cursor-pointer gap-1.5 px-2.5 py-2 font-geist text-[11.5px] font-medium whitespace-nowrap sm:flex-1 sm:gap-2 sm:px-3.5 sm:text-[13px]"
            >
              <span className="font-geist-mono text-[10.5px] opacity-65 tabular-nums sm:text-[11px]">
                {number}
              </span>
              <span>{title}</span>
            </GlassTabsTrigger>
          ))}
        </GlassTabsList>
      </div>

      <div className="mt-5">
        {STEPS.map(({ number, title, body, checks, command, artifact, panel }) => (
          <GlassTabsContent
            key={panel}
            value={panel}
            className="mt-0 p-5 ipad:p-6"
          >
            <div className="grid grid-cols-1 gap-5 desktop-sm:grid-cols-[1.35fr_1fr] desktop-sm:items-center desktop-sm:gap-8">
              <div>
                <div className="flex items-center gap-3">
                  <span className="inline-flex size-8 shrink-0 items-center justify-center bg-[#d9d9d9] font-geist-mono text-[13px] leading-none font-semibold tabular-nums text-[#232323]">
                    {number}
                  </span>
                  <h3 className="font-geist text-[18px] leading-[24px] font-semibold tracking-[-0.02em] text-white/95">
                    {title}
                  </h3>
                </div>

                <p className="mt-3 max-w-[54ch] font-geist text-[13.5px] leading-[20px] font-normal text-white/75">
                  {body}
                </p>

                <ul className="mt-3 space-y-1.5">
                  {checks.map((item) => (
                    <li
                      key={item}
                      className="flex items-start gap-2 font-geist text-[12.5px] leading-[18px] text-white/55"
                    >
                      <span aria-hidden="true" className="text-white/35">
                        ·
                      </span>
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>

              <div className="flex flex-col justify-between gap-3.5 border-t border-solid border-white/12 pt-4 desktop-sm:border-t-0 desktop-sm:border-l desktop-sm:pt-0 desktop-sm:pl-7">
                <div>
                  <div className="font-geist text-[11.5px] text-white/45">
                    Verified output
                  </div>
                  <div className="mt-1 font-geist text-[13px] font-medium text-white/90">
                    {artifact}
                  </div>
                </div>

                <pre className="overflow-x-auto border border-solid border-white/12 bg-black/35 px-3 py-2 font-geist-mono text-[11.5px] leading-[18px] text-[#e5e5e5]">
                  <code>$ {command}</code>
                </pre>

                <button
                  type="button"
                  onClick={() => onSelectStep?.(panel)}
                  className="inline-flex h-[40px] w-fit cursor-pointer items-center justify-center border border-solid border-white/25 bg-white/[0.06] px-4 font-geist text-[12.5px] font-medium whitespace-nowrap text-white/90 transition-[border-color,background-color] duration-150 hover:border-white/55 hover:bg-white/[0.12] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
                >
                  Inspect Specification
                </button>
              </div>
            </div>
          </GlassTabsContent>
        ))}
      </div>
    </GlassTabs>
  </section>
);
