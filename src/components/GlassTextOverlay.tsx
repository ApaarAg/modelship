import React, { useImperativeHandle, useRef } from 'react';
import { NAV_SLAB, SHARD_DEFINITIONS, ShardId } from '../engine/shardLayout';
import { FrameProjectionPayload } from '../scene/ModelShipScene';
import { ModelShipMark } from './ModelShipMark';

export type DrawerTab = 'platform' | 'docs' | 'console';

export interface GlassOverlayHandle {
  applyProjection: (payload: FrameProjectionPayload) => void;
}

interface GlassTextOverlayProps {
  hoveredShardId: ShardId | null;
  onExplorePlatform: () => void;
  onViewLifecycle: () => void;
  onOpenDrawer: (tab: DrawerTab) => void;
  onShardFocus: (id: ShardId | null) => void;
  visible: boolean;
}

export const GlassTextOverlay = React.forwardRef<GlassOverlayHandle, GlassTextOverlayProps>(
  function GlassTextOverlay(
    { hoveredShardId, onExplorePlatform, onViewLifecycle, onOpenDrawer, onShardFocus, visible },
    ref
  ) {
    const navRef = useRef<HTMLElement | null>(null);
    const shardRefs = useRef<Record<ShardId, HTMLElement | null>>({
      experiment: null,
      validate: null,
      release: null,
      deploy: null,
      monitor: null,
    });

    useImperativeHandle(ref, () => ({
      applyProjection: (payload: FrameProjectionPayload) => {
        const navEl = navRef.current;
        if (navEl) {
          if (payload.nav) {
            navEl.style.transform = payload.nav.matrix3d;
            navEl.style.opacity = String(payload.nav.opacity);
            navEl.style.zIndex = String(payload.nav.zIndex);
            navEl.style.visibility = 'visible';
          } else {
            navEl.style.opacity = '0';
            navEl.style.visibility = 'hidden';
          }
        }

        for (const def of SHARD_DEFINITIONS) {
          const el = shardRefs.current[def.id];
          const proj = payload.shards[def.id];
          if (!el) continue;
          if (proj) {
            el.style.transform = proj.matrix3d;
            el.style.opacity = String(proj.opacity);
            el.style.zIndex = String(proj.zIndex);
            el.style.visibility = 'visible';
          } else {
            el.style.opacity = '0';
            el.style.visibility = 'hidden';
          }
        }
      },
    }));

    const heroDef = SHARD_DEFINITIONS[0];
    const sideShards = SHARD_DEFINITIONS.slice(1);

    return (
      <div
        className={`fixed inset-0 z-10 overflow-hidden pointer-events-none select-none ${
          visible ? 'opacity-100' : 'opacity-0'
        }`}
        aria-hidden={!visible}
      >
        {/* Top Glass Navigation Slab */}
        <header
          ref={navRef}
          style={{
            width: `${NAV_SLAB.pxWidth}px`,
            height: `${NAV_SLAB.pxHeight}px`,
            transformOrigin: '0 0',
            willChange: 'transform, opacity',
          }}
          className="fixed top-0 left-0 px-8 flex items-center justify-between gap-8 pointer-events-auto"
        >
          {/* Zone 1: Brand lockup */}
          <a
            href="#top"
            onClick={(e) => {
              e.preventDefault();
              onShardFocus(null);
            }}
            className="flex items-center gap-2.5 text-[15px] font-semibold tracking-tight text-white whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#24C8F4] rounded"
          >
            <ModelShipMark className="w-[18px] h-[18px]" />
            <span>ModelShip</span>
          </a>

          {/* Zone 2: Clean single-line text nav links */}
          <nav aria-label="Primary Navigation" className="flex items-center gap-7 text-[13px] font-medium text-white/70">
            <button
              type="button"
              onClick={() => onOpenDrawer('platform')}
              className="hover:text-white transition-colors duration-150 whitespace-nowrap shrink-0 cursor-pointer relative py-1 after:content-[''] after:absolute after:left-0 after:bottom-0 after:w-0 after:h-[1px] after:bg-[#24C8F4] hover:after:w-full after:transition-all after:duration-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#24C8F4]"
            >
              Platform
            </button>
            <button
              type="button"
              onClick={onViewLifecycle}
              className="hover:text-white transition-colors duration-150 whitespace-nowrap shrink-0 cursor-pointer relative py-1 after:content-[''] after:absolute after:left-0 after:bottom-0 after:w-0 after:h-[1px] after:bg-[#24C8F4] hover:after:w-full after:transition-all after:duration-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#24C8F4]"
            >
              Lifecycle
            </button>
            <button
              type="button"
              onClick={() => onOpenDrawer('docs')}
              className="hover:text-white transition-colors duration-150 whitespace-nowrap shrink-0 cursor-pointer relative py-1 after:content-[''] after:absolute after:left-0 after:bottom-0 after:w-0 after:h-[1px] after:bg-[#24C8F4] hover:after:w-full after:transition-all after:duration-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#24C8F4]"
            >
              Documentation
            </button>
            <a
              href="https://github.com/modelship-ml/modelship"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-white transition-colors duration-150 whitespace-nowrap shrink-0 relative py-1 after:content-[''] after:absolute after:left-0 after:bottom-0 after:w-0 after:h-[1px] after:bg-[#24C8F4] hover:after:w-full after:transition-all after:duration-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#24C8F4]"
            >
              GitHub
            </a>
          </nav>

          {/* Zone 3: Single primary console action */}
          <div className="shrink-0">
            <button
              type="button"
              onClick={() => onOpenDrawer('console')}
              className="px-4 py-1.5 rounded-full text-[12.5px] font-medium text-white bg-white/[0.08] border border-white/20 hover:border-[#24C8F4]/70 hover:bg-[#24C8F4]/15 transition-all duration-200 whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#24C8F4]"
            >
              Open Console ↗
            </button>
          </div>
        </header>

        {/* Shard A: Primary Hero + 01 / EXPERIMENT */}
        <article
          ref={(el) => {
            shardRefs.current.experiment = el;
          }}
          style={{
            width: `${heroDef.domBounds.pxWidth}px`,
            height: `${heroDef.domBounds.pxHeight}px`,
            transformOrigin: '0 0',
            willChange: 'transform, opacity',
          }}
          aria-label="Experiment and Hero Overview"
          className="fixed top-0 left-0 p-8 flex flex-col justify-between pointer-events-none"
        >
          {/* Top-left: 01 / EXPERIMENT (top-right left clear for 3D neural network) */}
          <div className="pr-44 select-text pointer-events-auto">
            <p className="font-mono-tech text-[11px] tracking-[0.16em] text-[#24C8F4]/90 mb-1.5">
              {heroDef.indexLabel}
            </p>
            <h2 className="text-[17px] font-semibold tracking-tight text-white/95 mb-1">
              {heroDef.heading}
            </h2>
            <p className="text-[13px] leading-[1.45] text-white/58">
              {heroDef.description}
            </p>
          </div>

          {/* Center: Hero Marketing Typography & Actions */}
          <div className="my-auto pt-4 pb-2">
            <p className="font-mono-tech text-[11.5px] tracking-[0.18em] uppercase text-[#24C8F4]/85 mb-3 select-text pointer-events-auto">
              ML RELEASE ENGINEERING PLATFORM
            </p>
            <h1 className="text-[46px] font-semibold leading-[1.03] tracking-[-0.03em] hero-headline-gradient mb-4 select-text pointer-events-auto">
              Ship intelligence.
              <br />
              Not just models.
            </h1>
            <p className="text-[14.5px] leading-[1.6] text-white/62 max-w-[440px] mb-7 select-text pointer-events-auto">
              From your first experiment to a production-ready model release. Build, verify, sign,
              deploy and monitor — all through one platform.
            </p>

            <div className="flex items-center gap-6 pointer-events-auto">
              <button
                type="button"
                onClick={onExplorePlatform}
                className="px-5 py-2.5 rounded-full text-[13.5px] font-medium text-white bg-white/[0.11] border border-white/25 hover:border-[#24C8F4]/80 hover:bg-[#24C8F4]/18 hover:shadow-[0_0_24px_rgba(36,200,244,0.28)] hover:scale-[1.02] hover:-translate-y-0.5 transition-all duration-200 whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#24C8F4]"
              >
                Explore the platform →
              </button>

              <button
                type="button"
                onClick={onViewLifecycle}
                className="py-2 text-[13.5px] font-medium text-white/85 hover:text-white transition-colors duration-150 whitespace-nowrap shrink-0 cursor-pointer relative after:content-[''] after:absolute after:left-0 after:bottom-1 after:w-0 after:h-[1px] after:bg-[#24C8F4] hover:after:w-full after:transition-all after:duration-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#24C8F4]"
              >
                View the lifecycle ↗
              </button>
            </div>
          </div>

          {/* Bottom Metadata */}
          <div className="pt-3 border-t border-white/[0.08] flex items-center justify-between gap-4 font-mono-tech text-[9.5px] tracking-[0.12em] text-white/45 select-text pointer-events-auto">
            <span className="whitespace-nowrap">BUILT FOR MACHINE LEARNING ENGINEERS</span>
            <span className="text-white/55 whitespace-nowrap">EXPERIMENT → RELEASE → PRODUCTION</span>
          </div>
        </article>

        {/* Shards B, C, D, E */}
        {sideShards.map((shard) => {
          const isTopRow = shard.id === 'validate' || shard.id === 'release';
          const isHovered = hoveredShardId === shard.id;
          return (
            <article
              key={shard.id}
              ref={(el) => {
                shardRefs.current[shard.id] = el;
              }}
              style={{
                width: `${shard.domBounds.pxWidth}px`,
                height: `${shard.domBounds.pxHeight}px`,
                transformOrigin: '0 0',
                willChange: 'transform, opacity',
              }}
              aria-label={shard.heading}
              className="fixed top-0 left-0 p-6 flex flex-col justify-between pointer-events-none"
            >
              <div className="flex items-start justify-between">
                <p
                  className={`font-mono-tech text-[11px] tracking-[0.16em] transition-colors duration-200 select-text pointer-events-auto ${
                    isHovered ? 'text-[#5CE1FF]' : 'text-[#24C8F4]/85'
                  }`}
                >
                  {shard.indexLabel}
                </p>
              </div>

              {/* Open smoked-glass window reserved for each shard's 3D miniature diorama */}
              <div
                className={isTopRow ? 'h-[62px]' : 'h-[126px]'}
                aria-hidden="true"
              />

              <div className="select-text pointer-events-auto">
                <h2 className="text-[17px] font-semibold tracking-tight text-white/95 mb-1.5 leading-snug">
                  {shard.heading}
                </h2>
                <p className="text-[12.5px] leading-[1.48] text-white/60">
                  {shard.description}
                </p>
              </div>
            </article>
          );
        })}
      </div>
    );
  }
);
