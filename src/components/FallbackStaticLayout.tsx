import { SHARD_DEFINITIONS } from '../engine/shardLayout';
import { DrawerTab } from './GlassTextOverlay';
import { ModelShipMark } from './ModelShipMark';

interface FallbackStaticLayoutProps {
  onExplorePlatform: () => void;
  onViewLifecycle: () => void;
  onOpenDrawer: (tab: DrawerTab) => void;
}

/**
 * Polished smoked-glass HTML layout used on mobile viewports (<768px),
 * reduced-motion environments, or when WebGL is unavailable.
 */
export function FallbackStaticLayout({
  onExplorePlatform,
  onViewLifecycle,
  onOpenDrawer,
}: FallbackStaticLayoutProps) {
  const hero = SHARD_DEFINITIONS[0];
  const rest = SHARD_DEFINITIONS.slice(1);

  return (
    <div className="min-h-screen w-full bg-[#05070B] text-white px-4 py-5 sm:px-8 sm:py-7 flex flex-col gap-4 max-w-5xl mx-auto">
      {/* Top Smoked-Glass Navigation Slab */}
      <header className="w-full rounded-2xl border border-white/15 bg-[#121822]/95 px-4 py-3 sm:px-6 flex flex-col gap-2.5 shadow-[0_12px_40px_rgba(0,0,0,0.45)]">
        <div className="flex items-center justify-between gap-4">
          <a
            href="#top"
            className="flex items-center gap-2 text-sm font-semibold tracking-tight text-white whitespace-nowrap shrink-0"
          >
            <ModelShipMark className="w-4 h-4" />
            <span>ModelShip</span>
          </a>

          <nav aria-label="Primary Navigation" className="hidden sm:flex items-center gap-5 text-xs font-medium text-white/70">
            <button
              type="button"
              onClick={() => onOpenDrawer('platform')}
              className="hover:text-white cursor-pointer whitespace-nowrap"
            >
              Platform
            </button>
            <button
              type="button"
              onClick={onViewLifecycle}
              className="hover:text-white cursor-pointer whitespace-nowrap"
            >
              Lifecycle
            </button>
            <button
              type="button"
              onClick={() => onOpenDrawer('docs')}
              className="hover:text-white cursor-pointer whitespace-nowrap"
            >
              Documentation
            </button>
            <a
              href="https://github.com/modelship-ml/modelship"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-white whitespace-nowrap"
            >
              GitHub
            </a>
          </nav>

          <button
            type="button"
            onClick={() => onOpenDrawer('console')}
            className="px-3.5 py-1.5 rounded-full text-xs font-medium text-white bg-white/[0.08] border border-white/20 hover:border-[#24C8F4]/70 whitespace-nowrap shrink-0 cursor-pointer"
          >
            Open Console ↗
          </button>
        </div>

        {/* Mobile Secondary Nav Row */}
        <nav
          aria-label="Mobile Navigation"
          className="flex sm:hidden items-center justify-between gap-2 pt-2 border-t border-white/10 text-[11.5px] font-medium text-white/70"
        >
          <button type="button" onClick={() => onOpenDrawer('platform')} className="hover:text-white py-1 whitespace-nowrap">
            Platform
          </button>
          <button type="button" onClick={onViewLifecycle} className="hover:text-white py-1 whitespace-nowrap">
            Lifecycle
          </button>
          <button type="button" onClick={() => onOpenDrawer('docs')} className="hover:text-white py-1 whitespace-nowrap">
            Docs
          </button>
          <a
            href="https://github.com/modelship-ml/modelship"
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-white py-1 whitespace-nowrap"
          >
            GitHub
          </a>
        </nav>
      </header>

      {/* Re-composed Vertical Smoked-Glass Shards */}
      <main className="flex flex-col gap-3.5">
        {/* Hero Shard */}
        <article className="rounded-2xl border border-white/15 bg-gradient-to-br from-[#151c27] to-[#0e131c] p-6 sm:p-8 flex flex-col gap-6 shadow-[0_20px_60px_rgba(0,0,0,0.55)]">
          <div>
            <p className="font-mono-tech text-[11px] tracking-[0.16em] text-[#24C8F4]/90 mb-1">
              {hero.indexLabel}
            </p>
            <h2 className="text-base font-semibold text-white mb-1">{hero.heading}</h2>
            <p className="text-xs text-white/60">{hero.description}</p>
          </div>

          <div>
            <p className="font-mono-tech text-[11px] tracking-[0.18em] uppercase text-[#24C8F4]/85 mb-2.5">
              ML RELEASE ENGINEERING PLATFORM
            </p>
            <h1 className="text-[36px] sm:text-5xl font-semibold leading-[1.05] tracking-[-0.03em] hero-headline-gradient mb-4">
              Ship intelligence.
              <br />
              Not just models.
            </h1>
            <p className="text-sm leading-relaxed text-white/65 max-w-md mb-6">
              From your first experiment to a production-ready model release. Build, verify, sign,
              deploy and monitor — all through one platform.
            </p>

            <div className="flex flex-wrap items-center gap-4">
              <button
                type="button"
                onClick={onExplorePlatform}
                className="px-5 py-2.5 rounded-full text-xs sm:text-sm font-medium text-white bg-white/[0.11] border border-white/25 hover:border-[#24C8F4]/75 cursor-pointer"
              >
                Explore the platform →
              </button>
              <button
                type="button"
                onClick={onViewLifecycle}
                className="py-2 text-xs sm:text-sm font-medium text-white/85 hover:text-white border-b border-transparent hover:border-[#24C8F4] transition-colors cursor-pointer"
              >
                View the lifecycle ↗
              </button>
            </div>
          </div>

          <div className="pt-3 border-t border-white/10 flex flex-wrap items-center justify-between gap-2 font-mono-tech text-[10px] tracking-[0.13em] text-white/45">
            <span>BUILT FOR MACHINE LEARNING ENGINEERS</span>
            <span>EXPERIMENT → RELEASE → PRODUCTION</span>
          </div>
        </article>

        {/* Remaining 4 Shards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
          {rest.map((shard) => (
            <article
              key={shard.id}
              className="rounded-2xl border border-white/14 bg-gradient-to-br from-[#141a25] to-[#0d121b] p-5 flex flex-col justify-between gap-4 shadow-[0_14px_40px_rgba(0,0,0,0.45)]"
            >
              <p className="font-mono-tech text-[11px] tracking-[0.16em] text-[#24C8F4]/85">
                {shard.indexLabel}
              </p>
              <div>
                <h2 className="text-base font-semibold text-white mb-1">{shard.heading}</h2>
                <p className="text-xs leading-relaxed text-white/60">{shard.description}</p>
              </div>
            </article>
          ))}
        </div>
      </main>
    </div>
  );
}
