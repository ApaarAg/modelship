export interface SpringScalar {
  value: number;
  velocity: number;
  target: number;
}

export interface SpringConfig {
  stiffness: number;
  damping: number;
}

export const SHARD_HOVER_SPRING: SpringConfig = {
  stiffness: 170,
  damping: 19,
};

export const SHARD_MAX_LIFT = 46;
export const SLAB_MAX_ROTATE_Y_RAD = (7 * Math.PI) / 180;
export const SLAB_MAX_ROTATE_X_RAD = (5 * Math.PI) / 180;
export const SHATTER_DURATION_SEC = 0.92;
export const SHATTER_GRAVITY = -235;

export function createSpringScalar(initial = 0): SpringScalar {
  return { value: initial, velocity: 0, target: initial };
}

/**
 * Advances a second-order damped spring with sub-stepping for stability on large frame deltas.
 */
export function stepSpringScalar(
  spring: SpringScalar,
  dt: number,
  config: SpringConfig = SHARD_HOVER_SPRING
): number {
  const clampedDt = Math.min(Math.max(dt, 0), 0.05);
  if (clampedDt === 0) return spring.value;

  const subSteps = clampedDt > 0.02 ? 2 : 1;
  const h = clampedDt / subSteps;

  for (let i = 0; i < subSteps; i++) {
    const displacement = spring.value - spring.target;
    const accel = -config.stiffness * displacement - config.damping * spring.velocity;
    spring.velocity += accel * h;
    spring.value += spring.velocity * h;
  }

  return spring.value;
}

/**
 * Exponential smoothing with ~0.3s settle feel (lambda ~ 10.5 gives 95% settle in ~0.29s).
 */
export function dampScalar(current: number, target: number, lambda: number, dt: number): number {
  const clampedDt = Math.min(Math.max(dt, 0), 0.08);
  return current + (target - current) * (1 - Math.exp(-lambda * clampedDt));
}

export function easeOutCubic(t: number): number {
  const x = Math.min(1, Math.max(0, t));
  return 1 - Math.pow(1 - x, 3);
}

export function easeInOutQuint(t: number): number {
  const x = Math.min(1, Math.max(0, t));
  return x < 0.5 ? 16 * x * x * x * x * x : 1 - Math.pow(-2 * x + 2, 5) / 2;
}

export interface ShatterTransform {
  offsetX: number;
  offsetY: number;
  offsetZ: number;
  rotX: number;
  rotY: number;
  rotZ: number;
  opacity: number;
}

/**
 * Deterministic physical shatter trajectory for a given normalized progress p in [0, 1].
 * Works identically forward (shatter) and backward (reassembly).
 */
export function evaluateShatterTransform(
  globalProgress: number,
  delay: number,
  velocity: [number, number, number],
  angularVelocity: [number, number, number]
): ShatterTransform {
  const p = Math.min(1, Math.max(0, globalProgress));
  const localT = Math.min(1, Math.max(0, (p - delay) / Math.max(0.05, 1 - delay)));
  const physT = localT * SHATTER_DURATION_SEC;

  // Ballistic arc with gravity and outward acceleration
  const norm = (v: number) => (Math.abs(v) < 1e-12 ? 0 : v);
  const offsetX = norm(velocity[0] * physT * (1 + 0.45 * localT));
  const offsetY = norm(velocity[1] * physT + 0.5 * SHATTER_GRAVITY * physT * physT);
  const offsetZ = norm(velocity[2] * physT * (1 + 0.35 * localT));

  const rotX = norm(angularVelocity[0] * physT * 1.4);
  const rotY = norm(angularVelocity[1] * physT * 1.4);
  const rotZ = norm(angularVelocity[2] * physT * 1.4);

  // Keep shards solid during initial burst, then fade cleanly in the final 45%
  const opacity = localT < 0.52 ? 1 : Math.max(0, 1 - easeOutCubic((localT - 0.52) / 0.48));

  return { offsetX, offsetY, offsetZ, rotX, rotY, rotZ, opacity };
}
