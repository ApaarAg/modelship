/* eslint-disable */
"use client";

import { useState } from "react";
import { Link } from "react-router-dom";
import type { PanelId } from "@/components/originkit/ui/hero-32/info-modal";

const SECTION_LINKS = [
  { label: "Platform", href: "#platform" },
  { label: "Lifecycle", href: "#lifecycle" },
  { label: "Architecture", href: "#architecture" },
] as const;

const CONTROL =
  "cursor-pointer touch-manipulation [-webkit-tap-highlight-color:transparent] transition-[opacity,color,border-color,background-color] duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white";

const LINK =
  "font-geist text-[13px] leading-[18px] font-medium text-white/70 hover:text-white underline-offset-4 hover:underline";

interface NavbarProps {
  onOpenPanel?: (panel: PanelId) => void;
}

export const Navbar = ({ onOpenPanel }: NavbarProps) => {
  const [menuOpen, setMenuOpen] = useState(false);

  const handlePanel = (panel: PanelId) => {
    setMenuOpen(false);
    onOpenPanel?.(panel);
  };

  return (
    <header className="relative shrink-0">
      <nav
        aria-label="Primary"
        className="relative flex h-[70px] shrink-0 items-center justify-between gap-8 border-b border-solid border-white/16 px-[25px] ipad:h-[68px] ipad:px-[48px] desktop-sm:h-[82px] desktop-sm:px-[41px]"
      >
        <a
          href="#"
          aria-label="ModelShip home"
          className={`shrink-0 whitespace-nowrap font-gemunu text-[26px] leading-[26px] font-bold tracking-[-0.02em] text-white hover:opacity-80 ${CONTROL}`}
        >
          ModelShip
        </a>

        <ul className="hidden items-center gap-8 desktop-sm:flex">
          {SECTION_LINKS.map(({ label, href }) => (
            <li key={href}>
              <a
                href={href}
                className={`inline-flex min-h-10 items-center whitespace-nowrap shrink-0 ${LINK} ${CONTROL}`}
              >
                {label}
              </a>
            </li>
          ))}
          <li>
            <button
              type="button"
              onClick={() => handlePanel("documentation")}
              className={`inline-flex min-h-10 items-center whitespace-nowrap shrink-0 ${LINK} ${CONTROL}`}
            >
              Documentation
            </button>
          </li>
          <li>
            <button
              type="button"
              onClick={() => handlePanel("contact")}
              className={`inline-flex min-h-10 items-center whitespace-nowrap shrink-0 ${LINK} ${CONTROL}`}
            >
              Contact
            </button>
          </li>
        </ul>

        <button
          type="button"
          aria-label={menuOpen ? "Close menu" : "Open menu"}
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((prev) => !prev)}
          className={`inline-flex h-11 w-11 shrink-0 items-center justify-center border border-solid border-white/16 text-white desktop-sm:hidden ${CONTROL}`}
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 20 20"
            className="size-5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
          >
            {menuOpen ? (
              <path d="M5 5l10 10M15 5L5 15" strokeLinecap="square" />
            ) : (
              <path d="M3 6h14M3 10h14M3 14h14" strokeLinecap="square" />
            )}
          </svg>
        </button>

        <Link
          to="/console"
          className={`hidden h-[40px] shrink-0 items-center justify-center whitespace-nowrap border border-solid border-white/40 bg-white/[0.06] px-5 font-geist text-[13px] leading-[18px] font-medium text-white hover:border-white/75 hover:bg-white/[0.12] desktop-sm:inline-flex ${CONTROL}`}
        >
          Open Console
        </Link>
      </nav>

      {menuOpen && (
        <div
          role="region"
          aria-label="Mobile Navigation"
          className="border-b border-solid border-white/16 bg-[#232323] px-[25px] py-4 ipad:px-[48px] desktop-sm:hidden"
        >
          <ul className="flex flex-col gap-1">
            {SECTION_LINKS.map(({ label, href }) => (
              <li key={href}>
                <a
                  href={href}
                  onClick={() => setMenuOpen(false)}
                  className={`flex min-h-[44px] w-full items-center whitespace-nowrap ${LINK} ${CONTROL}`}
                >
                  {label}
                </a>
              </li>
            ))}
            <li>
              <button
                type="button"
                onClick={() => handlePanel("documentation")}
                className={`flex min-h-[44px] w-full items-center whitespace-nowrap text-left ${LINK} ${CONTROL}`}
              >
                Documentation
              </button>
            </li>
            <li>
              <button
                type="button"
                onClick={() => handlePanel("contact")}
                className={`flex min-h-[44px] w-full items-center whitespace-nowrap text-left ${LINK} ${CONTROL}`}
              >
                Contact
              </button>
            </li>
          </ul>
          <Link
            to="/console"
            onClick={() => setMenuOpen(false)}
            className={`mt-3 inline-flex h-[44px] w-full items-center justify-center whitespace-nowrap border border-solid border-white/40 bg-white/[0.06] font-geist text-[13px] font-medium text-white hover:border-white/75 ${CONTROL}`}
          >
            Open Console
          </Link>
        </div>
      )}
    </header>
  );
};
