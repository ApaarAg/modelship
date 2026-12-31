export interface SmootherScalar {
  initialized: boolean;
  lastTime: number;
  value: number;
}

export interface CursorBacklightState {
  initialized: boolean;
  lastTime: number;
  x: number;
  y: number;
  strength: number;
  vx: number;
  vy: number;
}

export interface Point2D {
  x: number;
  y: number;
}

export interface ViewportSize {
  width: number;
  height: number;
}

export const CURSOR_POSITION_SMOOTHING = 0.085;
export const CURSOR_STRENGTH_SMOOTHING = 0.22;
export const CURSOR_IDLE_STRENGTH = 0.26;
export const CURSOR_ACTIVE_STRENGTH = 1.0;
export const CLICK_PULSE_DURATION_SEC = 0.72;

export function smoothScalar(
  state: SmootherScalar,
  target: number,
  time: number,
  smoothing: number,
): number {
  if (!state.initialized) {
    state.initialized = true;
    state.lastTime = time;
    state.value = target;
    return state.value;
  }
  const rawDt = time - state.lastTime;
  state.lastTime = time;
  if (smoothing <= 0 || !Number.isFinite(smoothing)) {
    state.value = target;
    return state.value;
  }
  const dt = Math.min(0.25, Math.max(0, Number.isFinite(rawDt) ? rawDt : 0));
  const alpha = 1 - Math.exp(-dt / smoothing);
  state.value = state.value + (target - state.value) * alpha;
  if (Math.abs(state.value - target) < 0.0001) {
    state.value = target;
  }
  return state.value;
}

export function createCursorBacklightState(initial?: Partial<Point2D>): CursorBacklightState {
  return {
    initialized: false,
    lastTime: 0,
    x: initial?.x ?? 0,
    y: initial?.y ?? 0,
    strength: CURSOR_IDLE_STRENGTH,
    vx: 0,
    vy: 0,
  };
}

export function stepCursorBacklight(
  state: CursorBacklightState,
  target: Point2D,
  pointerActive: boolean,
  time: number,
): { x: number; y: number; strength: number; vx: number; vy: number } {
  if (!state.initialized) {
    state.initialized = true;
    state.lastTime = time;
    state.x = target.x;
    state.y = target.y;
    state.strength = pointerActive ? CURSOR_ACTIVE_STRENGTH : CURSOR_IDLE_STRENGTH;
    state.vx = 0;
    state.vy = 0;
    return {
      x: state.x,
      y: state.y,
      strength: state.strength,
      vx: state.vx,
      vy: state.vy,
    };
  }

  const rawDt = time - state.lastTime;
  state.lastTime = time;
  const dt = Math.min(0.1, Math.max(0.0001, Number.isFinite(rawDt) ? rawDt : 0.016));

  const posAlpha = 1 - Math.exp(-dt / CURSOR_POSITION_SMOOTHING);
  const strengthAlpha = 1 - Math.exp(-dt / CURSOR_STRENGTH_SMOOTHING);

  const prevX = state.x;
  const prevY = state.y;
  state.x += (target.x - state.x) * posAlpha;
  state.y += (target.y - state.y) * posAlpha;

  if (Math.hypot(target.x - state.x, target.y - state.y) < 0.05) {
    state.x = target.x;
    state.y = target.y;
  }

  const targetStrength = pointerActive ? CURSOR_ACTIVE_STRENGTH : CURSOR_IDLE_STRENGTH;
  state.strength += (targetStrength - state.strength) * strengthAlpha;
  if (Math.abs(targetStrength - state.strength) < 0.001) {
    state.strength = targetStrength;
  }

  state.vx = (state.x - prevX) / dt;
  state.vy = (state.y - prevY) / dt;

  return {
    x: state.x,
    y: state.y,
    strength: state.strength,
    vx: state.vx,
    vy: state.vy,
  };
}

export function computeClickPrismPulse(
  lastClickTime: number | undefined,
  nowTime: number,
): number {
  if (lastClickTime === undefined || !Number.isFinite(lastClickTime)) return 0;
  const elapsed = nowTime - lastClickTime;
  if (elapsed < 0 || elapsed >= CLICK_PULSE_DURATION_SEC) return 0;
  const t = elapsed / CLICK_PULSE_DURATION_SEC;
  // Fast attack, smooth exponential tail
  const attack = Math.min(1, t / 0.14);
  const decay = Math.pow(1 - t, 1.85);
  return Math.max(0, Math.min(1, attack * decay));
}

export function computeCursorOffset(
  cursorSimPos: Point2D,
  simSize: ViewportSize,
): [number, number] {
  return [
    cursorSimPos.x - simSize.width * 0.5,
    cursorSimPos.y - simSize.height * 0.5,
  ];
}

export function resolveIdleAnchor(size: ViewportSize): Point2D {
  return {
    x: size.width * 0.32,
    y: size.height * 0.24,
  };
}
