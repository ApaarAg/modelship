export interface ArchitectureComponent {
  id: string;
  name: string;
  role: string;
  flowsTo: string;
}

export interface ArchitectureLayer {
  index: number;
  code: string;
  id: string;
  title: string;
  responsibility: string;
  handoffLabel: string;
  feedbackNote?: string;
  components: readonly ArchitectureComponent[];
}

export const ARCHITECTURE_LAYERS: readonly ArchitectureLayer[] = [
  {
    index: 0,
    code: "01",
    id: "developer-interface",
    title: "Developer Interface",
    responsibility:
      "Provides engineers and CI pipelines deterministic entry points to submit runs, enforce gates, sign releases, and trigger rollbacks.",
    handoffLabel: "Authenticated requests & experiment payloads → Control Plane",
    components: [
      {
        id: "cli",
        name: "CLI",
        role: "Command-line interface for running quality gates, signing releases, exporting ONNX bundles, and executing rollbacks locally or in CI.",
        flowsTo: "Authentication and RBAC · Candidate verification",
      },
      {
        id: "python-sdk",
        name: "Python SDK",
        role: "In-process client used inside training scripts to log metrics, preserve checkpoints, and nominate locked release candidates.",
        flowsTo: "Experiment and run management · Model artifacts",
      },
      {
        id: "rest-api",
        name: "REST API",
        role: "Versioned HTTP interface exposing programmatic promotion controls, audit queries, and deployment orchestration.",
        flowsTo: "Authentication and RBAC · Promotion authorization",
      },
    ],
  },
  {
    index: 1,
    code: "02",
    id: "control-plane",
    title: "Control Plane",
    responsibility:
      "Governs identity, experiment comparison, independent gate evaluation, cryptographic release state, and auditable environment promotions.",
    handoffLabel: "Verified decisions & release state → Artifact & Release Infrastructure",
    components: [
      {
        id: "auth-rbac",
        name: "Authentication and RBAC",
        role: "Validates caller tokens and enforces role permissions across candidate nomination, gate overrides, and production promotion.",
        flowsTo: "Promotion authorization · Monitoring and audit APIs",
      },
      {
        id: "experiment-run-mgmt",
        name: "Experiment and run management",
        role: "Tracks parameters, dataset hashes, and metric series so candidate runs remain comparable against production baselines.",
        flowsTo: "Model artifacts · Candidate manifests",
      },
      {
        id: "candidate-verification",
        name: "Candidate verification",
        role: "Evaluates candidate models against policy accuracy, regression, and schema parity rules before allowing release minting.",
        flowsTo: "Candidate manifests · SHA-256 integrity verification",
      },
      {
        id: "release-management",
        name: "Release management",
        role: "Mints immutable versioned releases uniting verified weights, code revisions, and evaluation reports.",
        flowsTo: "Signed release receipts · ONNX export packages",
      },
      {
        id: "promotion-authorization",
        name: "Promotion authorization",
        role: "Controls environment transitions across staging, shadow, and production channels with explicit policy sign-off.",
        flowsTo: "Deployment management · Deployment packages",
      },
      {
        id: "deployment-management",
        name: "Deployment management",
        role: "Coordinates rollout allocations, tracks active serving revisions, and dispatches instant rollback transitions.",
        flowsTo: "Deployment packages · FastAPI serving",
      },
      {
        id: "monitoring-audit-apis",
        name: "Monitoring and audit APIs",
        role: "Surfaces prediction telemetry, drift status, and tamper-evident release audit trails back to operators.",
        flowsTo: "Prediction records · Alerts and rollback",
      },
    ],
  },
  {
    index: 2,
    code: "03",
    id: "artifact-release-infra",
    title: "Artifact & Release Infrastructure",
    responsibility:
      "Stores immutable model binaries, canonical manifests, cryptographic receipts, and self-contained runtime packages.",
    handoffLabel: "Signed ONNX & deployment packages → Runtime & Operations",
    components: [
      {
        id: "model-artifacts",
        name: "Model artifacts",
        role: "Preserves content-addressed model checkpoints, tokenizer assets, and pinned runtime metadata from training.",
        flowsTo: "Candidate manifests · ONNX export packages",
      },
      {
        id: "candidate-manifests",
        name: "Candidate manifests",
        role: "Captures input/output tensor signatures, lineage digests, and gate evaluation evidence in a locked descriptor.",
        flowsTo: "SHA-256 integrity verification · Signed release receipts",
      },
      {
        id: "sha256-integrity",
        name: "SHA-256 integrity verification",
        role: "Computes and re-verifies cryptographic digests at every boundary to guarantee artifacts cannot drift silently.",
        flowsTo: "Signed release receipts · Deployment packages",
      },
      {
        id: "signed-release-receipts",
        name: "Signed release receipts",
        role: "Tamper-evident provenance records attesting which candidate passed verification and who authorized release.",
        flowsTo: "Promotion authorization · Deployment packages",
      },
      {
        id: "onnx-export-packages",
        name: "ONNX export packages",
        role: "Portable compiled ONNX graphs validated for numerical output parity against the source training weights.",
        flowsTo: "Deployment packages · ONNX Runtime",
      },
      {
        id: "deployment-packages",
        name: "Deployment packages",
        role: "Reproducible serving bundles combining verified ONNX graphs, preprocessing specs, and runtime configuration.",
        flowsTo: "FastAPI serving · ONNX Runtime",
      },
    ],
  },
  {
    index: 3,
    code: "04",
    id: "runtime-operations",
    title: "Runtime & Operations",
    responsibility:
      "Executes deterministic low-latency inference, persists operational state, detects drift, and closes the loop with automated alerts and rollback.",
    handoffLabel: "Telemetry, drift signals & rollback events ↺ Control Plane",
    feedbackNote: "Telemetry & rollback feedback loop",
    components: [
      {
        id: "onnx-runtime",
        name: "ONNX Runtime",
        role: "Executes verified exported model graphs deterministically across CPU or target inference runtimes.",
        flowsTo: "FastAPI serving · Prediction records",
      },
      {
        id: "fastapi-serving",
        name: "FastAPI serving",
        role: "Lightweight HTTP serving endpoint enforcing tensor schema validation and routing traffic to active revisions.",
        flowsTo: "ONNX Runtime · Prediction records",
      },
      {
        id: "postgresql-persistence",
        name: "PostgreSQL persistence",
        role: "Transactional backing store holding experiment lineage, release state, audit logs, and deployment records.",
        flowsTo: "Control Plane · Monitoring and audit APIs",
      },
      {
        id: "prediction-records",
        name: "Prediction records",
        role: "Captures structured inference payloads, latency measurements, and revision identifiers for every served call.",
        flowsTo: "Monitoring · Drift detection",
      },
      {
        id: "monitoring",
        name: "Monitoring",
        role: "Aggregates throughput, tail-latency percentiles, and error budgets against active release SLO targets.",
        flowsTo: "Drift detection · Alerts and rollback",
      },
      {
        id: "drift-detection",
        name: "Drift detection",
        role: "Compares live input feature and prediction distributions against baseline gate statistics captured prior to release.",
        flowsTo: "Alerts and rollback · Monitoring and audit APIs",
      },
      {
        id: "alerts-rollback",
        name: "Alerts and rollback",
        role: "Triggers policy alerts on SLA or drift breaches and reverts live serving pointers back to the previous signed release.",
        flowsTo: "Deployment management · Signed release receipts",
      },
    ],
  },
] as const;

export function getAdjacentLayerIndex(
  currentIndex: number,
  direction: -1 | 1,
  total: number = ARCHITECTURE_LAYERS.length,
): number {
  if (total <= 0) return 0;
  const clamped = Math.max(0, Math.min(total - 1, currentIndex));
  return (clamped + direction + total) % total;
}

export function getDefaultComponentForLayer(
  layerIndex: number,
  layers: readonly ArchitectureLayer[] = ARCHITECTURE_LAYERS,
): ArchitectureComponent {
  const clamped = Math.max(0, Math.min(layers.length - 1, layerIndex));
  return layers[clamped].components[0];
}
