/* eslint-disable */
"use client";

import { useEffect, useRef, useState } from "react";

interface AsciiRevealProps {
  src: string;
  ariaLabel: string;
  revealRadius?: number;
}

const ASCII_RAMP = " .:-=+*#%@";

export const AsciiReveal = ({
  src,
  ariaLabel,
  revealRadius = 116,
}: AsciiRevealProps) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const asciiCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const photoLayerRef = useRef<HTMLDivElement | null>(null);

  const [imageReady, setImageReady] = useState(false);

  // Render crisp monochrome ASCII matrix directly from the loaded portrait
  useEffect(() => {
    let cancelled = false;
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.src = src;

    const drawAscii = () => {
      if (cancelled) return;
      const canvas = asciiCanvasRef.current;
      const container = containerRef.current;
      if (!canvas || !container) return;

      const size = Math.max(260, Math.min(container.clientWidth || 460, 520));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);

      canvas.width = Math.round(size * dpr);
      canvas.height = Math.round(size * dpr);
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const cols = Math.round(size / 6.2);
      const rows = Math.round(size / 8.8);

      const sampleCanvas = document.createElement("canvas");
      sampleCanvas.width = cols;
      sampleCanvas.height = rows;
      const sctx = sampleCanvas.getContext("2d", { willReadFrequently: true });
      if (!sctx) return;

      sctx.fillStyle = "#232323";
      sctx.fillRect(0, 0, cols, rows);
      sctx.drawImage(img, 0, 0, cols, rows);
      const pixels = sctx.getImageData(0, 0, cols, rows).data;

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.fillStyle = "#232323";
      ctx.fillRect(0, 0, size, size);

      const cellW = size / cols;
      const cellH = size / rows;
      ctx.font = `500 ${Math.max(7.5, cellH * 0.94).toFixed(1)}px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      for (let r = 0; r < rows; r++) {
        const ny = (r / (rows - 1)) * 2 - 1;
        for (let c = 0; c < cols; c++) {
          const nx = (c / (cols - 1)) * 2 - 1;
          const idx = (r * cols + c) * 4;
          const lum =
            (0.2126 * pixels[idx] +
              0.7152 * pixels[idx + 1] +
              0.0722 * pixels[idx + 2]) /
            255;

          // Edge fade so portrait dissolves softly into #232323 without a hard box
          const edgeDist = Math.hypot(nx * 1.02, ny * 0.95);
          const edgeFade = Math.max(0, Math.min(1, 1 - (edgeDist - 0.78) / 0.34));

          // Suppress solid #232323 background pixels (~0.137 luminance)
          const adjusted = Math.max(0, (lum - 0.165) / 0.835) * edgeFade;
          if (adjusted <= 0.04) continue;

          // Subtle boost for crisp visor HUD & metallic contour readability
          const curved = Math.pow(adjusted, 0.88);
          const rampIdx = Math.min(
            ASCII_RAMP.length - 1,
            Math.max(1, Math.floor(curved * (ASCII_RAMP.length - 1))),
          );
          const ch = ASCII_RAMP[rampIdx];
          if (ch === " ") continue;

          const alpha = Math.min(0.95, 0.24 + curved * 0.74);
          ctx.fillStyle = `rgba(232, 232, 232, ${alpha.toFixed(3)})`;
          ctx.fillText(ch, (c + 0.5) * cellW, (r + 0.5) * cellH);
        }
      }
      ctx.restore();
      setImageReady(true);
    };

    if (img.complete && img.naturalWidth > 0) {
      drawAscii();
    } else {
      img.onload = drawAscii;
    }

    const ro =
      typeof ResizeObserver !== "undefined" && containerRef.current
        ? new ResizeObserver(() => {
            if (img.complete && img.naturalWidth > 0) drawAscii();
          })
        : null;
    if (ro && containerRef.current) ro.observe(containerRef.current);

    return () => {
      cancelled = true;
      img.onload = null;
      ro?.disconnect();
    };
  }, [src]);

  // Smooth circular reveal lens tracking cursor position
  useEffect(() => {
    const container = containerRef.current;
    const photoLayer = photoLayerRef.current;
    if (!container || !photoLayer) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let rafId = 0;
    let targetX = 0.5;
    let targetY = 0.5;
    let currentX = 0.5;
    let currentY = 0.5;
    let targetR = 0;
    let currentR = 0;

    const applyMask = () => {
      const rect = container.getBoundingClientRect();
      const px = currentX * rect.width;
      const py = currentY * rect.height;

      if (currentR <= 0.5) {
        photoLayer.style.opacity = "0";
        photoLayer.style.maskImage = "none";
        photoLayer.style.webkitMaskImage = "none";
        return;
      }

      const mask = `radial-gradient(circle ${currentR.toFixed(1)}px at ${px.toFixed(1)}px ${py.toFixed(1)}px, rgba(0,0,0,1) 0%, rgba(0,0,0,0.92) 56%, rgba(0,0,0,0) 100%)`;
      photoLayer.style.opacity = "1";
      photoLayer.style.maskImage = mask;
      photoLayer.style.webkitMaskImage = mask;
    };

    const tick = () => {
      const ease = reducedMotion ? 1 : 0.22;
      currentX += (targetX - currentX) * ease;
      currentY += (targetY - currentY) * ease;
      currentR += (targetR - currentR) * ease;
      applyMask();

      const settled =
        Math.abs(targetX - currentX) < 0.001 &&
        Math.abs(targetY - currentY) < 0.001 &&
        Math.abs(targetR - currentR) < 0.25;

      if (!settled) {
        rafId = requestAnimationFrame(tick);
      } else {
        rafId = 0;
      }
    };

    const schedule = () => {
      if (!rafId) rafId = requestAnimationFrame(tick);
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      targetX = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      targetY = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
      targetR = revealRadius;
      schedule();
    };

    const onPointerLeave = () => {
      targetR = 0;
      schedule();
    };

    container.addEventListener("pointermove", onPointerMove);
    container.addEventListener("pointerleave", onPointerLeave);

    return () => {
      cancelAnimationFrame(rafId);
      container.removeEventListener("pointermove", onPointerMove);
      container.removeEventListener("pointerleave", onPointerLeave);
    };
  }, [revealRadius]);

  return (
    <div
      ref={containerRef}
      role="img"
      aria-label={ariaLabel}
      data-testid="ascii-portrait"
      data-ready={imageReady ? "true" : "false"}
      className="relative aspect-square w-full max-w-[465px] cursor-crosshair select-none overflow-hidden"
    >
      <canvas
        ref={asciiCanvasRef}
        aria-hidden="true"
        className="block size-full"
      />

      <div
        ref={photoLayerRef}
        aria-hidden="true"
        style={{ opacity: 0 }}
        className="pointer-events-none absolute inset-0"
      >
        <img
          src={src}
          alt=""
          referrerPolicy="no-referrer"
          draggable={false}
          className="block size-full object-contain"
          style={{
            maskImage:
              "radial-gradient(circle at 50% 50%, rgba(0,0,0,1) 58%, rgba(0,0,0,0) 94%)",
            WebkitMaskImage:
              "radial-gradient(circle at 50% 50%, rgba(0,0,0,1) 58%, rgba(0,0,0,0) 94%)",
          }}
        />
      </div>
    </div>
  );
};
