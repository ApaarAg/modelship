export type LifecycleTrack =
  | "Experimentation"
  | "Verification"
  | "Release"
  | "Deployment"
  | "Operations";

export interface LifecycleStage {
  index: number;
  code: string;
  id: string;
  label: string;
  track: LifecycleTrack;
  summary: string;
  detail: string;
  inputArtifact: string;
  outputArtifact: string;
  command: string;
}

export const LIFECYCLE_STAGES: readonly LifecycleStage[] = [
  {
    index: 0,
    code: "01",
    id: "train",
    label: "Train",
    track: "Experimentation",
    summary: "Execute deterministic training runs with pinned environments and dataset hashes.",
    detail:
      "Capture framework versions, random seeds, hyperparameters, and dataset lineage at execution time so every resulting checkpoint is reproducible.",
    inputArtifact: "Dataset Snapshot & Training Config",
    outputArtifact: "Checkpointed Model Weights",
    command: "modelship run --config train.yaml --pin-env",
  },
  {
    index: 1,
    code: "02",
    id: "experiment",
    label: "Experiment",
    track: "Experimentation",
    summary: "Compare runs across loss curves, validation slices, and hardware utilization.",
    detail:
      "Organize iterative runs under shared baselines so teams can inspect trade-offs between accuracy, parameter size, and inference cost.",
    inputArtifact: "Run Checkpoints & Telemetry",
    outputArtifact: "Benchmarked Run Comparison",
    command: "modelship compare --baseline prod-v3",
  },
  {
    index: 2,
    code: "03",
    id: "candidate",
    label: "Candidate",
    track: "Experimentation",
    summary: "Nominate a tracked run as a release candidate with locked artifact metadata.",
    detail:
      "Freeze weights, tokenizer assets, and tensor signatures into an immutable candidate record ready for automated gate evaluation.",
    inputArtifact: "Selected Experiment Run",
    outputArtifact: "Locked Candidate Manifest",
    command: "modelship candidate promote run_84f2a",
  },
  {
    index: 3,
    code: "04",
    id: "quality-gate",
    label: "Quality Gate",
    track: "Verification",
    summary: "Enforce accuracy, latency, schema parity, and regression thresholds.",
    detail:
      "Run independent evaluation suites on held-out slices and target hardware profiles, blocking promotion whenever SLA or accuracy budgets fail.",
    inputArtifact: "Candidate Manifest & Policy Rules",
    outputArtifact: "Signed Evaluation Report",
    command: "modelship gate verify --policy gates.yaml",
  },
  {
    index: 4,
    code: "05",
    id: "release",
    label: "Release",
    track: "Release",
    summary: "Mint a versioned, immutable release uniting weights, code revision, and evidence.",
    detail:
      "Bind the verified model artifact to its training commit, evaluation results, and runtime constraints inside a canonical release record.",
    inputArtifact: "Passed Candidate & Gate Evidence",
    outputArtifact: "Versioned Release Record",
    command: "modelship release create v2.4.0",
  },
  {
    index: 5,
    code: "06",
    id: "sign",
    label: "Sign",
    track: "Release",
    summary: "Attach cryptographic provenance signatures and SHA-256 digests.",
    detail:
      "Verify artifact integrity across registries and CI runners by issuing tamper-evident release receipts before any environment promotion.",
    inputArtifact: "Release Record & Digest",
    outputArtifact: "Cryptographic Release Receipt",
    command: "modelship release sign v2.4.0 --receipt",
  },
  {
    index: 6,
    code: "07",
    id: "promote",
    label: "Promote",
    track: "Release",
    summary: "Advance verified releases through staging, shadow, and production channels.",
    detail:
      "Apply policy-gated channel transitions with full audit history so only signed releases ever reach production serving targets.",
    inputArtifact: "Signed Release Receipt",
    outputArtifact: "Channel Promotion Pointer",
    command: "modelship promote v2.4.0 --to production",
  },
  {
    index: 7,
    code: "08",
    id: "export",
    label: "Export",
    track: "Deployment",
    summary: "Compile and verify portable inference graphs such as ONNX with parity checks.",
    detail:
      "Convert framework weights into deterministic runtime graphs and assert numerical output parity against the original model checkpoint.",
    inputArtifact: "Promoted Release Weights",
    outputArtifact: "Verified ONNX Graph",
    command: "modelship export v2.4.0 --format onnx --verify",
  },
  {
    index: 8,
    code: "09",
    id: "package",
    label: "Package",
    track: "Deployment",
    summary: "Assemble minimal, reproducible serving bundles with runtime dependencies.",
    detail:
      "Bundle the exported graph, preprocessing spec, and runtime configuration into a deterministic image ready for fast cold starts.",
    inputArtifact: "Verified ONNX Graph & Runtime Spec",
    outputArtifact: "Immutable Serving Bundle",
    command: "modelship package v2.4.0 --target linux/amd64",
  },
  {
    index: 9,
    code: "10",
    id: "deploy",
    label: "Deploy",
    track: "Deployment",
    summary: "Roll out serving bundles with progressive traffic splitting and health probes.",
    detail:
      "Shift live inference traffic incrementally from canary to full allocation while enforcing readiness checks at each step.",
    inputArtifact: "Immutable Serving Bundle",
    outputArtifact: "Live Serving Revision",
    command: "modelship deploy v2.4.0 --canary 10%",
  },
  {
    index: 10,
    code: "11",
    id: "predict",
    label: "Predict",
    track: "Operations",
    summary: "Serve low-latency inference via ONNX runtime with strict schema validation.",
    detail:
      "Execute deterministic predictions at scale while validating input tensor shapes and recording structured inference metadata.",
    inputArtifact: "Production Inference Requests",
    outputArtifact: "Validated Predictions & Latency Trace",
    command: "modelship predict --endpoint fraud-prod --sample",
  },
  {
    index: 11,
    code: "12",
    id: "monitor",
    label: "Monitor",
    track: "Operations",
    summary: "Track tail latency, throughput, feature drift, and prediction distributions.",
    detail:
      "Continuously compare live serving telemetry against the baseline distribution captured during Quality Gate evaluation.",
    inputArtifact: "Live Inference Telemetry",
    outputArtifact: "Drift & SLA Health Profile",
    command: "modelship monitor fraud-prod --window 15m",
  },
  {
    index: 12,
    code: "13",
    id: "alert",
    label: "Alert",
    track: "Operations",
    summary: "Trigger deterministic policy alerts when drift or latency budgets breach.",
    detail:
      "Detect silent model degradation early by notifying release owners and flagging impacted revisions before downstream failures compound.",
    inputArtifact: "Drift & SLA Anomaly Signal",
    outputArtifact: "Actionable Policy Incident",
    command: "modelship alerts list --active",
  },
  {
    index: 13,
    code: "14",
    id: "rollback",
    label: "Rollback",
    track: "Operations",
    summary: "Revert live traffic instantly to the previous signed release revision.",
    detail:
      "Restore known-good production behavior in seconds by shifting routing pointers back to the last verified immutable release.",
    inputArtifact: "Active Policy Incident",
    outputArtifact: "Restored Signed Release",
    command: "modelship rollback fraud-prod --to-last-signed",
  },
] as const;

export function getAdjacentStageIndex(
  currentIndex: number,
  direction: -1 | 1,
  total: number = LIFECYCLE_STAGES.length,
): number {
  if (total <= 0) return 0;
  const clamped = Math.max(0, Math.min(total - 1, currentIndex));
  return (clamped + direction + total) % total;
}

export function computePipelineProgress(
  activeIndex: number,
  total: number = LIFECYCLE_STAGES.length,
): number {
  if (total <= 1) return 1;
  const clamped = Math.max(0, Math.min(total - 1, activeIndex));
  return clamped / (total - 1);
}

export function splitLifecycleRows(
  stages: readonly LifecycleStage[] = LIFECYCLE_STAGES,
): [readonly LifecycleStage[], readonly LifecycleStage[]] {
  const mid = Math.ceil(stages.length / 2);
  return [stages.slice(0, mid), stages.slice(mid)];
}

export interface LifecycleTrackSummary {
  index: number;
  badge: string;
  track: LifecycleTrack;
  claim: string;
  stageIndices: readonly number[];
}

export const LIFECYCLE_TRACKS: readonly LifecycleTrackSummary[] = [
  {
    index: 0,
    badge: "01",
    track: "Experimentation",
    claim:
      "Pin training environments, compare runs against baselines, and freeze immutable release candidates.",
    stageIndices: [0, 1, 2],
  },
  {
    index: 1,
    badge: "02",
    track: "Verification",
    claim:
      "Enforce accuracy, latency, and schema parity quality gates before any artifact enters a release.",
    stageIndices: [3],
  },
  {
    index: 2,
    badge: "03",
    track: "Release",
    claim:
      "Mint versioned immutable releases, attach cryptographic SHA-256 receipts, and promote across channels.",
    stageIndices: [4, 5, 6],
  },
  {
    index: 3,
    badge: "04",
    track: "Deployment",
    claim:
      "Export verified ONNX inference graphs, assemble serving bundles, and deploy progressive canaries.",
    stageIndices: [7, 8, 9],
  },
  {
    index: 4,
    badge: "05",
    track: "Operations",
    claim:
      "Serve deterministic predictions, monitor latency and feature drift, alert on SLA breaches, and rollback.",
    stageIndices: [10, 11, 12, 13],
  },
] as const;

export function getTrackIndexForStage(
  stageIndex: number,
  stages: readonly LifecycleStage[] = LIFECYCLE_STAGES,
): number {
  const clamped = Math.max(0, Math.min(stages.length - 1, stageIndex));
  const trackName = stages[clamped]?.track;
  const idx = LIFECYCLE_TRACKS.findIndex((t) => t.track === trackName);
  return idx >= 0 ? idx : 0;
}

export function getFirstStageIndexForTrack(trackIndex: number): number {
  const clamped = Math.max(0, Math.min(LIFECYCLE_TRACKS.length - 1, trackIndex));
  return LIFECYCLE_TRACKS[clamped].stageIndices[0] ?? 0;
}

export function getStagesForTrack(
  trackIndex: number,
  stages: readonly LifecycleStage[] = LIFECYCLE_STAGES,
): readonly LifecycleStage[] {
  const clamped = Math.max(0, Math.min(LIFECYCLE_TRACKS.length - 1, trackIndex));
  return LIFECYCLE_TRACKS[clamped].stageIndices
    .map((i) => stages[i])
    .filter((s): s is LifecycleStage => Boolean(s));
}
