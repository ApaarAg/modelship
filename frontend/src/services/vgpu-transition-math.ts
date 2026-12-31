export const CONSOLE_ROUTE_ORDER = [
  "/console",
  "/console/experiments",
  "/console/models",
  "/console/candidates",
  "/console/releases",
  "/console/verification",
  "/console/promotions",
  "/console/deployments",
  "/console/predictions",
  "/console/monitoring",
  "/console/alerts",
  "/console/api-docs",
  "/console/playground",
  "/console/settings",
  "/console/access",
] as const;

export const computeRouteDirection = (prevPath: string, nextPath: string): number => {
  const prevIdx = CONSOLE_ROUTE_ORDER.indexOf(
    prevPath.replace(/\/$/, "") as (typeof CONSOLE_ROUTE_ORDER)[number],
  );
  const nextIdx = CONSOLE_ROUTE_ORDER.indexOf(
    nextPath.replace(/\/$/, "") as (typeof CONSOLE_ROUTE_ORDER)[number],
  );
  if (prevIdx === -1 || nextIdx === -1 || prevIdx === nextIdx) return 1;
  return nextIdx > prevIdx ? 1 : -1;
};

export const easeOpticalTransition = (t: number): number => {
  const clamped = Math.max(0, Math.min(1, t));
  return 1 - Math.pow(1 - clamped, 3);
};

export const sampleTransitionEnvelope = (progress: number): number => {
  const clamped = Math.max(0, Math.min(1, progress));
  return Math.sin(clamped * Math.PI);
};
