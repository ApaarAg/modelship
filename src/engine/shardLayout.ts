export type ShardId = 'experiment' | 'validate' | 'release' | 'deploy' | 'monitor';

export interface Vec2 {
  x: number;
  y: number;
}

export interface ShardDefinition {
  id: ShardId;
  indexLabel: string;
  heading: string;
  description: string;
  isHero?: boolean;
  /** Counter-clockwise 2D polygon vertices in panel world units (centered around 0,0) */
  polygon: Vec2[];
  cornerRadius: number;
  /** Safe rectangular area on the front face (z = +depth/2) for the aligned HTML text overlay */
  domBounds: {
    xMin: number;
    xMax: number;
    yMin: number;
    yMax: number;
    pxWidth: number;
    pxHeight: number;
  };
  /** Local anchor in shard space where the miniature 3D visual floats inside/above the glass */
  dioramaAnchor: {
    x: number;
    y: number;
    z: number;
    scale: number;
  };
  /** Shatter explosion trajectory parameters */
  shatter: {
    delay: number;
    velocity: [number, number, number];
    angularVelocity: [number, number, number];
  };
}

export interface NavSlabDefinition {
  width: number;
  height: number;
  centerX: number;
  centerY: number;
  cornerRadius: number;
  pxWidth: number;
  pxHeight: number;
}

export const PANEL_METRICS = {
  totalWidth: 288,
  totalHeight: 174,
  shardDepth: 10.6,
  bevelThickness: 1.2,
  bevelSize: 1.1,
  /** Total extruded Z thickness = shardDepth + 2 * bevelThickness = 13.0 world units */
  totalThickness: 13.0,
} as const;

export const NAV_SLAB: NavSlabDefinition = {
  width: 286,
  height: 15.5,
  centerX: 0,
  centerY: 77.5,
  cornerRadius: 3.4,
  pxWidth: 1180,
  pxHeight: 64,
};

/**
 * Five interconnected irregular glass shards filling x in [-144, 144], y in [-86, 65]
 * with a uniform ~5.2-unit mathematical seam (yielding ~3.0-unit dark reveal after bevel expansion).
 */
export const SHARD_DEFINITIONS: ShardDefinition[] = [
  {
    id: 'experiment',
    indexLabel: '01 / EXPERIMENT',
    heading: 'Build & experiment',
    description: 'Train custom models. Track runs, metrics and artifacts.',
    isHero: true,
    polygon: [
      { x: -144, y: 65 },
      { x: 5, y: 65 },
      { x: -3, y: 10 },
      { x: 6, y: -33 },
      { x: -5, y: -86 },
      { x: -144, y: -86 },
    ],
    cornerRadius: 3.2,
    domBounds: {
      xMin: -140,
      xMax: -7,
      yMin: -82,
      yMax: 61,
      pxWidth: 560,
      pxHeight: 602,
    },
    dioramaAnchor: {
      x: -28,
      y: 41,
      z: 8.6,
      scale: 1.0,
    },
    shatter: {
      delay: 0.04,
      velocity: [-95, 36, 75],
      angularVelocity: [0.42, -0.75, 0.34],
    },
  },
  {
    id: 'validate',
    indexLabel: '02 / VALIDATE',
    heading: 'Verify every candidate',
    description: 'Independent quality gates and artifact integrity checks.',
    polygon: [
      { x: 10.2, y: 65 },
      { x: 74, y: 65 },
      { x: 67, y: 1.5 },
      { x: 2.2, y: 10 },
    ],
    cornerRadius: 2.8,
    domBounds: {
      xMin: 11,
      xMax: 66,
      yMin: 11,
      yMax: 61,
      pxWidth: 252,
      pxHeight: 229,
    },
    dioramaAnchor: {
      x: 51,
      y: 48,
      z: 8.6,
      scale: 0.78,
    },
    shatter: {
      delay: 0.08,
      velocity: [24, 98, 92],
      angularVelocity: [-0.65, 0.45, -0.52],
    },
  },
  {
    id: 'release',
    indexLabel: '03 / RELEASE',
    heading: 'Release with confidence',
    description: 'Immutable releases, signed receipts and promotion authorization.',
    polygon: [
      { x: 79.2, y: 65 },
      { x: 144, y: 65 },
      { x: 144, y: -5.5 },
      { x: 72.2, y: 1.2 },
    ],
    cornerRadius: 2.8,
    domBounds: {
      xMin: 80,
      xMax: 140,
      yMin: 2.5,
      yMax: 61,
      pxWidth: 266,
      pxHeight: 259,
    },
    dioramaAnchor: {
      x: 123,
      y: 47,
      z: 8.6,
      scale: 0.82,
    },
    shatter: {
      delay: 0.02,
      velocity: [115, 68, 65],
      angularVelocity: [0.55, 0.85, -0.4],
    },
  },
  {
    id: 'deploy',
    indexLabel: '04 / DEPLOY',
    heading: 'Deploy anywhere',
    description: 'Export ONNX models and package them for production serving.',
    polygon: [
      { x: 2.2, y: 4.8 },
      { x: 67, y: -3.8 },
      { x: 75.5, y: -86 },
      { x: 0.2, y: -86 },
      { x: 11.2, y: -33 },
    ],
    cornerRadius: 2.8,
    domBounds: {
      xMin: 12,
      xMax: 67,
      yMin: -82,
      yMax: -6,
      pxWidth: 252,
      pxHeight: 348,
    },
    dioramaAnchor: {
      x: 39,
      y: -34,
      z: 8.6,
      scale: 0.92,
    },
    shatter: {
      delay: 0.1,
      velocity: [-12, -88, 105],
      angularVelocity: [0.75, -0.38, 0.62],
    },
  },
  {
    id: 'monitor',
    indexLabel: '05 / MONITOR',
    heading: 'Observe & recover',
    description: 'Monitor drift, performance, alerts and rollback operations.',
    polygon: [
      { x: 72.2, y: -4.1 },
      { x: 144, y: -10.8 },
      { x: 144, y: -86 },
      { x: 80.7, y: -86 },
    ],
    cornerRadius: 2.8,
    domBounds: {
      xMin: 81,
      xMax: 140,
      yMin: -82,
      yMax: -12,
      pxWidth: 266,
      pxHeight: 316,
    },
    dioramaAnchor: {
      x: 111,
      y: -35,
      z: 8.6,
      scale: 0.92,
    },
    shatter: {
      delay: 0.06,
      velocity: [110, -76, 82],
      angularVelocity: [-0.48, 0.72, 0.58],
    },
  },
];

export function computePolygonCentroid(points: Vec2[]): Vec2 {
  let area = 0;
  let cx = 0;
  let cy = 0;
  for (let i = 0; i < points.length; i++) {
    const p0 = points[i];
    const p1 = points[(i + 1) % points.length];
    const cross = p0.x * p1.y - p1.x * p0.y;
    area += cross;
    cx += (p0.x + p1.x) * cross;
    cy += (p0.y + p1.y) * cross;
  }
  const factor = area * 3;
  if (Math.abs(factor) < 1e-6) {
    return { x: 0, y: 0 };
  }
  return { x: cx / factor, y: cy / factor };
}

export function computePolygonArea(points: Vec2[]): number {
  let area = 0;
  for (let i = 0; i < points.length; i++) {
    const p0 = points[i];
    const p1 = points[(i + 1) % points.length];
    area += p0.x * p1.y - p1.x * p0.y;
  }
  return Math.abs(area) * 0.5;
}

/**
 * Computes optimal PerspectiveCamera Z distance at 30° FOV so the floating glass assembly
 * occupies ~88% viewport width and ~82-85% viewport height on desktop viewports.
 */
export function computeOptimalCameraDistance(
  viewportWidth: number,
  viewportHeight: number,
  fovDegrees = 30
): number {
  const aspect = Math.max(0.5, viewportWidth / Math.max(1, viewportHeight));
  const tanHalfFov = Math.tan(((fovDegrees * 0.5) * Math.PI) / 180);
  const zForWidth = (PANEL_METRICS.totalWidth / 0.885) / (2 * tanHalfFov * aspect);
  const zForHeight = (PANEL_METRICS.totalHeight / 0.835) / (2 * tanHalfFov);
  return Math.max(zForWidth, zForHeight);
}
