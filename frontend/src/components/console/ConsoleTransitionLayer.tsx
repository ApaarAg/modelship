/* eslint-disable */
import { useEffect, useRef } from "react";
import { useLocation, useOutlet } from "react-router-dom";
import { motion, useReducedMotion } from "framer-motion";
import {
  computeRouteDirection,
  createConsoleTransitionController,
  type TransitionController,
} from "@/services/vgpu-transition-engine";

const PULSE_EVENT = "modelship:console-transition-pulse";

export const dispatchConsoleOpticalPulse = (direction = 1, intensity = 0.65) => {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<{ direction: number; intensity: number }>(PULSE_EVENT, {
      detail: { direction, intensity },
    }),
  );
};

/**
 * Hardware-accelerated vgpu WGSL optical wipe & architectural grid overlay
 * covering the active Console viewport during route switches and modal transitions.
 */
export const ConsoleTransitionCanvas = () => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const controllerRef = useRef<TransitionController | null>(null);
  const location = useLocation();
  const prevPathRef = useRef(location.pathname);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctrl = createConsoleTransitionController(canvas);
    controllerRef.current = ctrl;

    const onPulse = (event: Event) => {
      const detail = (event as CustomEvent<{ direction?: number; intensity?: number }>).detail;
      ctrl.trigger(detail?.direction ?? 1, detail?.intensity ?? 0.65);
    };
    window.addEventListener(PULSE_EVENT, onPulse);

    return () => {
      window.removeEventListener(PULSE_EVENT, onPulse);
      ctrl.dispose();
      controllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    const prev = prevPathRef.current;
    if (prev !== location.pathname) {
      const dir = computeRouteDirection(prev, location.pathname);
      controllerRef.current?.trigger(dir, 1);
      prevPathRef.current = location.pathname;
    }
  }, [location.pathname]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      data-testid="vgpu-transition-canvas"
      className="pointer-events-none absolute inset-0 z-30 h-full w-full"
    />
  );
};

export const ConsoleRouteTransition = () => {
  const location = useLocation();
  const outlet = useOutlet();
  const reducedMotion = useReducedMotion();

  if (reducedMotion) {
    return <div key={location.pathname}>{outlet}</div>;
  }

  return (
    <motion.div
      key={location.pathname}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
    >
      {outlet}
    </motion.div>
  );
};
