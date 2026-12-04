import { useEffect, useState } from 'react';
import { X, ArrowUpRight, ShieldCheck, Terminal, Check } from 'lucide-react';
import { DrawerTab } from './GlassTextOverlay';
import { SHARD_DEFINITIONS } from '../engine/shardLayout';

interface PlatformDrawerProps {
  openTab: DrawerTab | null;
  onTabChange: (tab: DrawerTab) => void;
  onClose: () => void;
  onLaunchLifecycle: () => void;
}

interface ReleaseRecord {
  version: string;
  model: string;
  digest: string;
  status: 'Active Production' | 'Ready to Promote' | 'Rolled Back';
  target: string;
}

const INITIAL_RELEASES: ReleaseRecord[] = [
  {
    version: 'v1.14.0',
    model: 'fraud-ranker-xl',
    digest: 'sha256:9f84c2…e19b',
    status: 'Ready to Promote',
    target: 'us-east-prod · ONNX fp16',
  },
  {
    version: 'v1.13.4',
    model: 'fraud-ranker-xl',
    digest: 'sha256:4b12a8…77d0',
    status: 'Active Production',
    target: 'us-east-prod · ONNX fp16',
  },
];

export function PlatformDrawer({
  openTab,
  onTabChange,
  onClose,
  onLaunchLifecycle,
}: PlatformDrawerProps) {
  const [releases, setReleases] = useState<ReleaseRecord[]>(INITIAL_RELEASES);
  const [copiedCmd, setCopiedCmd] = useState(false);

  useEffect(() => {
    if (!openTab) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [openTab, onClose]);

  if (!openTab) return null;

  const handlePromote = (version: string) => {
    setReleases((prev) =>
      prev.map((r) => ({
        ...r,
        status: r.version === version ? 'Active Production' : 'Rolled Back',
      }))
    );
  };

  const handleCopyCli = () => {
    navigator.clipboard?.writeText('pip install modelship && modelship release verify').catch(() => {});
    setCopiedCmd(true);
    window.setTimeout(() => setCopiedCmd(false), 1800);
  };

  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center p-4 md:p-8 bg-[#05070B]/80"
      role="dialog"
      aria-modal="true"
      aria-label="ModelShip Platform Details"
    >
      <div className="w-full max-w-3xl rounded-2xl border border-white/15 bg-[#0c111a] text-white shadow-[0_32px_90px_rgba(0,0,0,0.85)] overflow-hidden">
        {/* Header Bar */}
        <div className="flex items-center justify-between gap-4 px-6 py-4 border-b border-white/10">
          <div className="flex items-center gap-2">
            {(['platform', 'docs', 'console'] as DrawerTab[]).map((tab) => {
              const label =
                tab === 'platform' ? 'Platform' : tab === 'docs' ? 'Documentation' : 'Release Console';
              const active = openTab === tab;
              return (
                <button
                  key={tab}
                  type="button"
                  onClick={() => onTabChange(tab)}
                  className={`px-3.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer whitespace-nowrap ${
                    active
                      ? 'bg-[#24C8F4]/18 text-[#7dd3fc] border border-[#24C8F4]/40'
                      : 'text-white/60 hover:text-white border border-transparent'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close panel"
            className="p-1.5 rounded-lg text-white/60 hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-6 md:p-7 max-h-[75vh] overflow-y-auto">
          {openTab === 'platform' && (
            <div className="space-y-6">
              <div>
                <p className="font-mono-tech text-[11px] tracking-[0.16em] text-[#24C8F4] uppercase mb-1.5">
                  ARCHITECTURE
                </p>
                <h3 className="text-2xl font-semibold tracking-tight text-white mb-2">
                  Five stages of deterministic ML release engineering
                </h3>
                <p className="text-sm text-white/65 leading-relaxed">
                  ModelShip separates training experimentation from release authorization, packaging,
                  and runtime rollback so every model artifact in production is reproducible and
                  cryptographically verifiable.
                </p>
              </div>

              <div className="grid sm:grid-cols-2 gap-3.5">
                {SHARD_DEFINITIONS.map((shard) => (
                  <div
                    key={shard.id}
                    className="p-4 rounded-xl border border-white/10 bg-[#111724]"
                  >
                    <div className="font-mono-tech text-[10.5px] tracking-[0.14em] text-[#24C8F4]/85 mb-1">
                      {shard.indexLabel}
                    </div>
                    <div className="text-sm font-semibold text-white mb-1">{shard.heading}</div>
                    <div className="text-xs text-white/60 leading-relaxed">{shard.description}</div>
                  </div>
                ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 pt-2 border-t border-white/10">
                <button
                  type="button"
                  onClick={() => {
                    onClose();
                    onLaunchLifecycle();
                  }}
                  className="px-5 py-2 rounded-full text-xs font-medium text-white bg-[#24C8F4]/20 border border-[#24C8F4]/50 hover:bg-[#24C8F4]/30 transition-colors cursor-pointer inline-flex items-center gap-1.5"
                >
                  <span>Inspect full 15-stage lifecycle</span>
                  <ArrowUpRight className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="text-xs text-white/60 hover:text-white cursor-pointer"
                >
                  Return to 3D overview
                </button>
              </div>
            </div>
          )}

          {openTab === 'docs' && (
            <div className="space-y-5">
              <div>
                <p className="font-mono-tech text-[11px] tracking-[0.16em] text-[#24C8F4] uppercase mb-1.5">
                  QUICKSTART CLI &amp; MANIFEST
                </p>
                <h3 className="text-2xl font-semibold tracking-tight text-white mb-2">
                  Ship a signed ONNX release in three commands
                </h3>
              </div>

              <div className="rounded-xl border border-white/12 bg-[#070a10] p-4 font-mono-tech text-xs text-white/85 space-y-2">
                <div className="flex items-center justify-between pb-2 border-b border-white/10 text-white/50">
                  <span className="inline-flex items-center gap-1.5">
                    <Terminal className="w-3.5 h-3.5 text-[#24C8F4]" />
                    <span>modelship-cli</span>
                  </span>
                  <button
                    type="button"
                    onClick={handleCopyCli}
                    className="text-[11px] text-[#24C8F4] hover:text-white inline-flex items-center gap-1 cursor-pointer"
                  >
                    {copiedCmd ? <Check className="w-3 h-3" /> : null}
                    <span>{copiedCmd ? 'Copied' : 'Copy'}</span>
                  </button>
                </div>
                <div>$ pip install modelship</div>
                <div>$ modelship gate verify --candidate run_84f2a --policy prod-strict.yaml</div>
                <div>$ modelship release sign --export onnx-fp16 --promote canary</div>
              </div>

              <div className="rounded-xl border border-white/10 bg-[#111724] p-4 font-mono-tech text-xs text-white/75 leading-relaxed">
                <div className="text-white/45 mb-1"># modelship.yaml</div>
                <div>release: fraud-ranker-xl</div>
                <div>gates: [p99_latency_under_15ms, roc_auc_gte_0.94, sha256_attestation]</div>
                <div>export: onnxruntime-1.19</div>
                <div>rollback: automatic_on_psi_drift(0.15)</div>
              </div>
            </div>
          )}

          {openTab === 'console' && (
            <div className="space-y-5">
              <div>
                <p className="font-mono-tech text-[11px] tracking-[0.16em] text-[#24C8F4] uppercase mb-1.5">
                  RELEASE AUTHORIZATION CONSOLE
                </p>
                <h3 className="text-2xl font-semibold tracking-tight text-white mb-1.5">
                  Signed candidate promotion
                </h3>
                <p className="text-xs text-white/60">
                  Verify cryptographic receipts and promote or revert immutable model releases.
                </p>
              </div>

              <div className="space-y-3">
                {releases.map((rel) => (
                  <div
                    key={rel.version}
                    className="p-4 rounded-xl border border-white/12 bg-[#111724] flex flex-wrap items-center justify-between gap-4"
                  >
                    <div className="space-y-1">
                      <div className="flex items-center gap-2.5">
                        <span className="font-mono-tech text-sm font-semibold text-white">
                          {rel.version}
                        </span>
                        <span className="text-xs text-white/55">{rel.model}</span>
                        <span className="font-mono-tech text-[11px] text-[#24C8F4]">
                          {rel.status}
                        </span>
                      </div>
                      <div className="font-mono-tech text-[11px] text-white/45">
                        {rel.digest} · {rel.target}
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() => handlePromote(rel.version)}
                      disabled={rel.status === 'Active Production'}
                      className={`px-4 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition-colors ${
                        rel.status === 'Active Production'
                          ? 'bg-white/5 text-white/40 border border-white/10 cursor-default'
                          : 'bg-[#24C8F4]/20 text-white border border-[#24C8F4]/50 hover:bg-[#24C8F4]/30 cursor-pointer'
                      }`}
                    >
                      <ShieldCheck className="w-3.5 h-3.5 text-[#24C8F4]" />
                      <span>
                        {rel.status === 'Active Production' ? 'Serving Traffic' : 'Promote Release'}
                      </span>
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
