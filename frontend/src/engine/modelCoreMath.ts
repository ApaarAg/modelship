export interface LifecycleOrbitStage {
  id: 'experiment' | 'validate' | 'release' | 'deploy' | 'monitor';
  label: string;
  code: string;
  ringIndex: 0 | 1 | 2;
  radius: number;
  tiltX: number;
  tiltZ: number;
  baseAngle: number;
  angularSpeed: number;
  accentStrength: number;
}

export interface NeuralNode {
  x: number;
  y: number;
  z: number;
  layer: 0 | 1 | 2 | 3;
  isAnchor: boolean;
  scale: number;
}

export interface NeuralEdge {
  from: number;
  to: number;
  isPrimary: boolean;
}

export interface NeuralCoreGraph {
  nodes: NeuralNode[];
  edges: NeuralEdge[];
}

export const LIFECYCLE_ORBIT_STAGES: readonly LifecycleOrbitStage[] = [
  {
    id: 'experiment',
    label: 'Experiment',
    code: '01',
    ringIndex: 0,
    radius: 1.98,
    tiltX: 0.42,
    tiltZ: -0.22,
    baseAngle: 2.35,
    angularSpeed: 0.19,
    accentStrength: 0.45,
  },
  {
    id: 'validate',
    label: 'Validate',
    code: '02',
    ringIndex: 1,
    radius: 2.18,
    tiltX: -0.48,
    tiltZ: 0.34,
    baseAngle: 0.55,
    angularSpeed: -0.15,
    accentStrength: 0.85,
  },
  {
    id: 'release',
    label: 'Release',
    code: '03',
    ringIndex: 0,
    radius: 1.98,
    tiltX: 0.42,
    tiltZ: -0.22,
    baseAngle: 5.45,
    angularSpeed: 0.19,
    accentStrength: 0.72,
  },
  {
    id: 'deploy',
    label: 'Deploy',
    code: '04',
    ringIndex: 2,
    radius: 2.36,
    tiltX: 0.14,
    tiltZ: 0.62,
    baseAngle: 3.92,
    angularSpeed: 0.13,
    accentStrength: 0.95,
  },
  {
    id: 'monitor',
    label: 'Monitor',
    code: '05',
    ringIndex: 1,
    radius: 2.18,
    tiltX: -0.48,
    tiltZ: 0.34,
    baseAngle: 3.68,
    angularSpeed: -0.15,
    accentStrength: 0.62,
  },
] as const;

function createRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (1664525 * state + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

/**
 * Generates an intricate, balanced 3D neural-network tensor graph strictly inside [-halfBound, halfBound]^3.
 */
export function generateNeuralCoreGraph(seed = 4207, halfBound = 0.58): NeuralCoreGraph {
  const rand = createRng(seed);
  const nodes: NeuralNode[] = [];

  // Central kernel anchor
  nodes.push({ x: 0, y: 0, z: 0, layer: 0, isAnchor: true, scale: 1.45 });

  // Inner octahedral manifold (6 primary anchors)
  const innerRadius = halfBound * 0.46;
  const dirs: [number, number, number][] = [
    [1, 0, 0],
    [-1, 0, 0],
    [0, 1, 0],
    [0, -1, 0],
    [0, 0, 1],
    [0, 0, -1],
  ];
  for (const [dx, dy, dz] of dirs) {
    nodes.push({
      x: dx * innerRadius + (rand() - 0.5) * 0.04,
      y: dy * innerRadius + (rand() - 0.5) * 0.04,
      z: dz * innerRadius + (rand() - 0.5) * 0.04,
      layer: 1,
      isAnchor: true,
      scale: 1.05,
    });
  }

  // Intermediate Fibonacci-like neural shell (14 nodes)
  const midCount = 14;
  const midRadius = halfBound * 0.78;
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < midCount; i++) {
    const t = (i + 0.5) / midCount;
    const y = 1 - 2 * t;
    const r = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = goldenAngle * i + 0.3;
    const jitter = 0.88 + rand() * 0.22;
    nodes.push({
      x: Math.max(-halfBound, Math.min(halfBound, Math.cos(theta) * r * midRadius * jitter)),
      y: Math.max(-halfBound, Math.min(halfBound, y * midRadius * jitter)),
      z: Math.max(-halfBound, Math.min(halfBound, Math.sin(theta) * r * midRadius * jitter)),
      layer: 2,
      isAnchor: i % 4 === 0,
      scale: i % 4 === 0 ? 0.95 : 0.72,
    });
  }

  // Outer cubic lattice corners + face centers (12 precision nodes inside the glass shell)
  const outerBound = halfBound * 0.94;
  const cornerSigns: [number, number, number][] = [
    [-1, -1, -1],
    [1, -1, -1],
    [-1, 1, -1],
    [1, 1, -1],
    [-1, -1, 1],
    [1, -1, 1],
    [-1, 1, 1],
    [1, 1, 1],
  ];
  for (const [sx, sy, sz] of cornerSigns) {
    nodes.push({
      x: sx * outerBound * (0.88 + rand() * 0.08),
      y: sy * outerBound * (0.88 + rand() * 0.08),
      z: sz * outerBound * (0.88 + rand() * 0.08),
      layer: 3,
      isAnchor: false,
      scale: 0.65,
    });
  }

  // Connect nodes across adjacent layers cleanly without visual hairball
  const edges: NeuralEdge[] = [];
  const seen = new Set<string>();
  const addEdge = (a: number, b: number, isPrimary: boolean) => {
    if (a === b) return;
    const key = a < b ? `${a}:${b}` : `${b}:${a}`;
    if (seen.has(key)) return;
    seen.add(key);
    edges.push({ from: Math.min(a, b), to: Math.max(a, b), isPrimary });
  };

  // Connect kernel (0) to all layer 1 anchors
  for (let i = 1; i <= 6; i++) {
    addEdge(0, i, true);
  }

  // Connect layer 1 octahedral frame
  for (let i = 1; i <= 6; i++) {
    for (let j = i + 1; j <= 6; j++) {
      const a = nodes[i];
      const b = nodes[j];
      const distSq = (a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2;
      if (distSq < (innerRadius * 1.65) ** 2) {
        addEdge(i, j, true);
      }
    }
  }

  // Connect each outer/mid node to its nearest 2-3 inner neighbors
  for (let i = 7; i < nodes.length; i++) {
    const cur = nodes[i];
    const candidates: { idx: number; d2: number }[] = [];
    for (let j = 1; j < nodes.length; j++) {
      if (i === j) continue;
      if (nodes[j].layer > cur.layer) continue;
      const d2 =
        (cur.x - nodes[j].x) ** 2 +
        (cur.y - nodes[j].y) ** 2 +
        (cur.z - nodes[j].z) ** 2;
      candidates.push({ idx: j, d2 });
    }
    candidates.sort((u, v) => u.d2 - v.d2);
    const limit = cur.layer === 2 ? 3 : 2;
    for (let k = 0; k < Math.min(limit, candidates.length); k++) {
      addEdge(i, candidates[k].idx, cur.isAnchor || nodes[candidates[k].idx].isAnchor);
    }
  }

  return { nodes, edges };
}

/**
 * Evaluates a 3D orbital point on a ring rotated by tiltX (around X) and tiltZ (around Z).
 * Mutates `out` to avoid allocations in render loops.
 */
export function evaluateOrbitPosition(
  radius: number,
  tiltX: number,
  tiltZ: number,
  angle: number,
  out: { x: number; y: number; z: number }
): void {
  // Base point in XZ plane
  const bx = Math.cos(angle) * radius;
  const bz = Math.sin(angle) * radius;
  const by = 0;

  // Rotate around X by tiltX
  const cosX = Math.cos(tiltX);
  const sinX = Math.sin(tiltX);
  const y1 = by * cosX - bz * sinX;
  const z1 = by * sinX + bz * cosX;
  const x1 = bx;

  // Rotate around Z by tiltZ
  const cosZ = Math.cos(tiltZ);
  const sinZ = Math.sin(tiltZ);
  out.x = x1 * cosZ - y1 * sinZ;
  out.y = x1 * sinZ + y1 * cosZ;
  out.z = z1;
}

/**
 * Computes perspective camera Z distance so a bounding sphere of `boundingRadius`
 * fits inside both vertical and horizontal frustum bounds with margin.
 */
export function computeCoreCameraDistance(
  aspect: number,
  fovDeg = 34,
  boundingRadius = 2.65
): number {
  const safeAspect = Math.max(0.45, aspect);
  const halfFovV = ((fovDeg * Math.PI) / 180) * 0.5;
  const tanV = Math.tan(halfFovV);
  const tanH = tanV * safeAspect;
  const distV = boundingRadius / tanV;
  const distH = boundingRadius / tanH;
  return Math.max(distV, distH);
}

export function clampLabelPosition(
  x: number,
  y: number,
  width: number,
  height: number,
  padX = 48,
  padY = 20
): { x: number; y: number } {
  const minX = padX;
  const maxX = Math.max(minX, width - padX);
  const minY = padY;
  const maxY = Math.max(minY, height - padY);
  return {
    x: Math.min(maxX, Math.max(minX, x)),
    y: Math.min(maxY, Math.max(minY, y)),
  };
}
