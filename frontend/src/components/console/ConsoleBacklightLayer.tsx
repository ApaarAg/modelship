/* eslint-disable */
import { useEffect, useRef, type RefObject } from "react";
import { createBacklightRenderer } from "@/services/console-backlight/backlight-renderer";

/**
 * Mounts the cursor-following vgpu backlight canvas behind the Console workspace.
 * Shares GPU/2D lifecycle cleanly on unmount and exposes smoothed viewport pointer
 * coordinates to `.console-panel` hairline rims via `--backlight-vx` / `--backlight-vy`.
 */
export const ConsoleBacklightLayer = ({
  shellRef,
}: {
  shellRef: RefObject<HTMLDivElement | null>;
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const shell = shellRef.current;
    if (!canvas || !shell) return;

    const controller = createBacklightRenderer({
      canvas,
      eventTarget: shell,
    });
    void controller.ready;

    return () => {
      controller.dispose();
    };
  }, [shellRef]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      data-testid="vgpu-backlight-canvas"
      className="pointer-events-none fixed inset-0 z-0 h-full w-full"
    />
  );
};
