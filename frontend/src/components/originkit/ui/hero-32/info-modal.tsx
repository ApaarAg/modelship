/* eslint-disable */
"use client";

import { useEffect, useState, type FormEvent } from "react";

export type PanelId =
  | "platform"
  | "lifecycle"
  | "developers"
  | "documentation"
  | "contact"
  | "validate"
  | "release"
  | "deploy";

interface PanelSpec {
  tag: string;
  title: string;
  summary: string;
  points: string[];
  snippet?: string;
  isContact?: boolean;
}

const PANELS: Record<PanelId, PanelSpec> = {
  platform: {
    tag: "Platform",
    title: "Unified ML Release Engineering",
    summary:
      "ModelShip connects experiment outputs to deterministic production releases with policy enforcement at every handoff.",
    points: [
      "Deterministic model packaging with immutable SHA-256 artifact manifests",
      "Independent evaluation gates checking accuracy, latency, and schema parity",
      "Zero-downtime promotion and instant cryptographic rollback",
    ],
  },
  lifecycle: {
    tag: "Lifecycle",
    title: "Experiment to Production Pipeline",
    summary:
      "Track every candidate checkpoint across validation, signed release creation, and ONNX-powered production serving.",
    points: [
      "01. Validate — Holdout dataset checks, regression thresholds, and artifact audits",
      "02. Release — Reproducible bundles with signed provenance receipts",
      "03. Deploy & Monitor — Canary routing, drift telemetry, and automated rollback",
    ],
  },
  developers: {
    tag: "Developers",
    title: "CLI & CI/CD Native Workflow",
    summary:
      "Integrate release verification directly into pull requests and training pipelines without changing model frameworks.",
    points: [
      "Framework-agnostic ingestion for PyTorch, TensorFlow, and ONNX exports",
      "Machine-readable release receipts and audit logs for every promotion",
    ],
    snippet: `$ modelship verify ./artifacts/ranker-v4.onnx --gate prod
$ modelship release create --sign --receipt ./release.sig
$ modelship deploy --canary 10% --rollback-on p99>45ms`,
  },
  documentation: {
    tag: "Documentation",
    title: "Quickstart & Gate Policy Reference",
    summary:
      "Define quality gates, signing keys, and ONNX serving budgets declaratively in your repository.",
    points: [
      "Declarative modelship.yaml configuration checked into version control",
      "Automated schema validation and drift threshold alerts out of the box",
    ],
    snippet: `version: 1
model: fraud-classifier
gates:
  min_auc: 0.94
  max_p99_ms: 35
serving:
  runtime: onnxruntime
  rollback_on_drift: true`,
  },
  validate: {
    tag: "01 · Validate",
    title: "Independent Quality Gates",
    summary:
      "Evaluate models against locked benchmark suites, verify tensor schemas, and block regressions before packaging.",
    points: [
      "Verify checksums, input/output signatures, and quantization accuracy",
      "Run deterministic latency and memory budgets on target hardware profiles",
    ],
  },
  release: {
    tag: "02 · Release",
    title: "Signed, Reproducible Releases",
    summary:
      "Freeze verified weights, dependencies, and evaluation evidence into an immutable signed release bundle.",
    points: [
      "Cryptographic provenance receipts linking weights to training commit & dataset",
      "Controlled stage promotion across staging, shadow, and production",
    ],
  },
  deploy: {
    tag: "03 · Deploy & Monitor",
    title: "ONNX Serving & Drift Rollback",
    summary:
      "Serve verified artifacts with predictable low-latency ONNX execution, continuous telemetry, and single-command rollback.",
    points: [
      "Track feature drift, prediction distribution shifts, and tail latency in real time",
      "Automatically revert to the last signed release if SLA thresholds breach",
    ],
  },
  contact: {
    tag: "Contact",
    title: "Talk to ModelShip Engineering",
    summary:
      "Request an architecture walkthrough, self-hosted runner setup, or enterprise release governance demo.",
    points: [
      "Typical response within one business day from an ML release engineer",
    ],
    isContact: true,
  },
};

interface InfoModalProps {
  panel: PanelId | null;
  onClose: () => void;
}

export const InfoModal = ({ panel, onClose }: InfoModalProps) => {
  const [email, setEmail] = useState("");
  const [status, setStatus] = useState<{ text: string; error: boolean } | null>(null);

  useEffect(() => {
    setEmail("");
    setStatus(null);
  }, [panel]);

  useEffect(() => {
    if (!panel) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [panel, onClose]);

  if (!panel) return null;
  const spec = PANELS[panel];

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = email.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) {
      setStatus({ text: "Enter a valid work email address.", error: true });
      return;
    }
    setStatus({
      text: `Request queued for ${trimmed}. An engineer will follow up shortly.`,
      error: false,
    });
    setEmail("");
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="modelship-panel-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
    >
      <div className="w-full max-w-[560px] border border-solid border-white/16 bg-[#232323] text-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-solid border-white/16 px-6 py-4">
          <span className="font-geist text-[13px] font-medium text-white/60">
            {spec.tag}
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close panel"
            className="inline-flex h-10 w-10 cursor-pointer items-center justify-center border border-solid border-white/16 font-geist text-[14px] text-white/75 transition-opacity hover:opacity-70 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
          >
            ✕
          </button>
        </div>

        <div className="px-6 py-6">
          <h2
            id="modelship-panel-title"
            className="font-gemunu text-[28px] leading-[32px] font-medium tracking-[-0.02em] text-white"
          >
            {spec.title}
          </h2>
          <p className="mt-3 font-geist text-[14.5px] leading-[22px] text-white/70">
            {spec.summary}
          </p>

          <ul className="mt-5 space-y-2.5 border-t border-solid border-white/14 pt-4">
            {spec.points.map((point) => (
              <li
                key={point}
                className="flex items-start gap-2.5 font-geist text-[13.5px] leading-[20px] text-white/80"
              >
                <span aria-hidden="true" className="text-white/40">
                  ·
                </span>
                <span>{point}</span>
              </li>
            ))}
          </ul>

          {spec.snippet && (
            <pre className="mt-5 overflow-x-auto border border-solid border-white/14 bg-[#1a1a1a] p-4 font-geist-mono text-[12.5px] leading-[20px] text-[#e5e5e5]">
              <code>{spec.snippet}</code>
            </pre>
          )}

          {spec.isContact && (
            <form onSubmit={handleSubmit} noValidate className="mt-5 space-y-3">
              <div className="flex flex-col gap-3 sm:flex-row">
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="engineer@company.com"
                  aria-label="Work email"
                  className="h-[44px] flex-1 border border-solid border-white/16 bg-[#1a1a1a] px-3.5 font-geist text-[14px] text-white placeholder:text-white/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
                />
                <button
                  type="submit"
                  className="h-[44px] shrink-0 cursor-pointer whitespace-nowrap bg-[#d9d9d9] px-5 font-geist text-[14px] font-medium text-[#232323] transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
                >
                  Request Access
                </button>
              </div>
              {status && (
                <p
                  role="status"
                  className={`font-geist text-[13px] ${
                    status.error ? "text-red-300" : "text-white/85"
                  }`}
                >
                  {status.text}
                </p>
              )}
            </form>
          )}
        </div>
      </div>
    </div>
  );
};
