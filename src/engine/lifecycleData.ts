export type LifecyclePhase = 'Build' | 'Verify' | 'Release' | 'Serve' | 'Observe';

export interface LifecycleStage {
  index: string;
  id: string;
  name: string;
  phase: LifecyclePhase;
  whatHappens: string;
  whatModelShipProvides: string;
  artifact: string;
}

export const LIFECYCLE_STAGES: LifecycleStage[] = [
  {
    index: '01',
    id: 'train',
    name: 'Train',
    phase: 'Build',
    whatHappens: 'Training jobs execute across distributed GPUs against pinned datasets and hyperparameters.',
    whatModelShipProvides: 'Reproducible environment capture, seed locking, and deterministic dependency snapshots.',
    artifact: 'train.manifest.json',
  },
  {
    index: '02',
    id: 'experiment',
    name: 'Experiment',
    phase: 'Build',
    whatHappens: 'Metrics, loss curves, and evaluation slices are logged and compared across iterations.',
    whatModelShipProvides: 'Structured run lineage linking code commits, dataset hashes, and metric deltas.',
    artifact: 'run-metrics.parquet',
  },
  {
    index: '03',
    id: 'candidate',
    name: 'Candidate',
    phase: 'Verify',
    whatHappens: 'A promising checkpoint is nominated as a formal release candidate for production evaluation.',
    whatModelShipProvides: 'Immutable candidate bundling with SHA-256 weight digests and hardware profiles.',
    artifact: 'candidate.tar.zst',
  },
  {
    index: '04',
    id: 'quality-gate',
    name: 'Quality Gate',
    phase: 'Verify',
    whatHappens: 'Automated regression, latency, fairness, and integrity checks run independently of training.',
    whatModelShipProvides: 'Policy-as-code release gates that block degraded or corrupted artifacts automatically.',
    artifact: 'gate-report.json',
  },
  {
    index: '05',
    id: 'release',
    name: 'Release',
    phase: 'Release',
    whatHappens: 'Approved candidates are stamped into versioned, immutable release records.',
    whatModelShipProvides: 'Append-only release registry with semantic versioning and full provenance chain.',
    artifact: 'release-v1.14.0',
  },
  {
    index: '06',
    id: 'sign',
    name: 'Sign',
    phase: 'Release',
    whatHappens: 'Model weights and metadata receive cryptographic signatures before leaving build boundaries.',
    whatModelShipProvides: 'Signed cryptographic receipts and verifiable SLSA-grade attestation records.',
    artifact: 'release.sig',
  },
  {
    index: '07',
    id: 'promote',
    name: 'Promote',
    phase: 'Release',
    whatHappens: 'Signed releases advance through staging, canary, and production environments with approvals.',
    whatModelShipProvides: 'Role-gated promotion authorization and auditable approval trails across clusters.',
    artifact: 'promotion.receipt',
  },
  {
    index: '08',
    id: 'export',
    name: 'Export',
    phase: 'Serve',
    whatHappens: 'Trained graphs are traced, quantized, and compiled into portable inference formats.',
    whatModelShipProvides: 'Automated ONNX graph export, numerical equivalence verification, and op-set checks.',
    artifact: 'model.fp16.onnx',
  },
  {
    index: '09',
    id: 'package',
    name: 'Package',
    phase: 'Serve',
    whatHappens: 'Model binaries, tokenizers, and runtime bindings are assembled into minimal serving units.',
    whatModelShipProvides: 'Deterministic OCI containers and edge runtime bundles with zero runtime drift.',
    artifact: 'oci://modelship/v1.14',
  },
  {
    index: '10',
    id: 'deploy',
    name: 'Deploy',
    phase: 'Serve',
    whatHappens: 'Packaged inference workloads roll out progressively across cloud, VPC, or edge nodes.',
    whatModelShipProvides: 'Zero-downtime traffic shifting, shadow deployments, and multi-region sync.',
    artifact: 'rollout-canary-10%',
  },
  {
    index: '11',
    id: 'predict',
    name: 'Predict',
    phase: 'Serve',
    whatHappens: 'Production inference endpoints serve low-latency predictions with schema enforcement.',
    whatModelShipProvides: 'Input/output contract validation, request tracing, and release-ID response headers.',
    artifact: 'p99: 11.4ms',
  },
  {
    index: '12',
    id: 'monitor',
    name: 'Monitor',
    phase: 'Observe',
    whatHappens: 'Live feature distributions, throughput, and memory pressure are sampled continuously.',
    whatModelShipProvides: 'Real-time drift telemetry and per-release slice observability out of the box.',
    artifact: 'psi-drift: 0.018',
  },
  {
    index: '13',
    id: 'evaluate',
    name: 'Evaluate',
    phase: 'Observe',
    whatHappens: 'Production outcomes and delayed ground-truth labels are scored against release baselines.',
    whatModelShipProvides: 'Continuous online shadow scoring and precision/recall decay attribution.',
    artifact: 'eval-window-24h',
  },
  {
    index: '14',
    id: 'alert',
    name: 'Alert',
    phase: 'Observe',
    whatHappens: 'Threshold breaches on latency, drift, or accuracy trigger immediate operational alerts.',
    whatModelShipProvides: 'Release-aware incident routing with exact commit and artifact diff context.',
    artifact: 'incident#4082',
  },
  {
    index: '15',
    id: 'rollback',
    name: 'Rollback',
    phase: 'Observe',
    whatHappens: 'Traffic reverts instantaneously to the previous verified signed release when anomalies occur.',
    whatModelShipProvides: 'Sub-second atomic rollback to any prior immutable release receipt.',
    artifact: 'reverted -> v1.13.4',
  },
];
