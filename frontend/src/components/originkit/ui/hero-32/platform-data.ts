export interface PlatformCapability {
  index: number;
  code: string;
  id: string;
  title: string;
  description: string;
  lifecycleCoverage: string;
  verificationNote: string;
  artifactPair: string;
  cliCommand: string;
}

export const PLATFORM_CAPABILITIES: readonly PlatformCapability[] = [
  {
    index: 0,
    code: "01",
    id: "experiment-management",
    title: "Experiment Management",
    description:
      "Track training runs, compare experiments, inspect metrics and preserve model artifacts.",
    lifecycleCoverage: "01 Train · 02 Experiment · 03 Candidate",
    verificationNote:
      "Captures datasets, parameters, and run metrics into comparable baseline records before candidate freeze.",
    artifactPair: "Training Run Checkpoints → Locked Candidate Record",
    cliCommand: "modelship compare --baseline prod-v3",
  },
  {
    index: 1,
    code: "02",
    id: "model-verification",
    title: "Model Verification",
    description:
      "Verify artifact integrity, inspect candidate metadata and evaluate models against independent quality gates.",
    lifecycleCoverage: "03 Candidate · 04 Quality Gate",
    verificationNote:
      "Runs deterministic policy checks across accuracy slices, tensor schemas, and hardware latency budgets.",
    artifactPair: "Candidate Manifest & Policy Rules → Signed Gate Report",
    cliCommand: "modelship gate verify --policy gates.yaml",
  },
  {
    index: 2,
    code: "03",
    id: "release-engineering",
    title: "Release Engineering",
    description:
      "Create immutable releases with reproducible receipts, cryptographic signatures and controlled promotion.",
    lifecycleCoverage: "05 Release · 06 Sign · 07 Promote",
    verificationNote:
      "Binds weights, commit lineage, and gate evidence into signed releases promoted through gated channels.",
    artifactPair: "Verified Candidate → Signed Release Receipt",
    cliCommand: "modelship release sign v2.4.0 --receipt",
  },
  {
    index: 3,
    code: "04",
    id: "model-export",
    title: "Model Export",
    description:
      "Export verified models to ONNX and validate runtime compatibility and prediction parity.",
    lifecycleCoverage: "08 Export",
    verificationNote:
      "Compiles portable ONNX graphs and asserts numerical output tolerance against the source checkpoint.",
    artifactPair: "Signed Release Weights → Parity-Checked ONNX Graph",
    cliCommand: "modelship export v2.4.0 --format onnx --verify",
  },
  {
    index: 4,
    code: "05",
    id: "deployment-serving",
    title: "Deployment & Serving",
    description:
      "Package approved models and serve predictions through a lightweight API with deployment records.",
    lifecycleCoverage: "09 Package · 10 Deploy · 11 Predict",
    verificationNote:
      "Assembles reproducible serving bundles, records deployment revisions, and validates live prediction schemas.",
    artifactPair: "Verified ONNX Bundle → Auditable Serving Revision",
    cliCommand: "modelship deploy v2.4.0 --canary 10%",
  },
  {
    index: 5,
    code: "06",
    id: "monitoring-rollback",
    title: "Monitoring & Rollback",
    description:
      "Monitor prediction performance, detect data drift, manage alerts and authorize rollback when necessary.",
    lifecycleCoverage: "12 Monitor · 13 Alert · 14 Rollback",
    verificationNote:
      "Compares live serving telemetry against baseline gates, triggers policy alerts, and reverts traffic cleanly.",
    artifactPair: "Live Telemetry & Drift Alerts → Restored Signed Release",
    cliCommand: "modelship rollback fraud-prod --to-last-signed",
  },
] as const;

export function getAdjacentCapabilityIndex(
  currentIndex: number,
  direction: -1 | 1,
  total: number = PLATFORM_CAPABILITIES.length,
): number {
  if (total <= 0) return 0;
  const clamped = Math.max(0, Math.min(total - 1, currentIndex));
  return (clamped + direction + total) % total;
}
