/* eslint-disable */
"use client";

import sentinelHeroUrl from "@/assets/images/modelship_sentinel_hero_1796332815265.jpg";
import { AsciiReveal } from "@/components/originkit/ui/hero-32/ascii-reveal";

export const AsciiPortrait = () => (
  <div className="relative flex size-full items-center justify-center bg-[#232323] p-4 ipad:p-6 desktop-sm:p-7">
    <AsciiReveal
      src={sentinelHeroUrl}
      ariaLabel="ASCII rendering of the ModelShip ML Systems Architect visor helmet with telemetry HUD, calibration grid, and neural node graph."
    />
  </div>
);
