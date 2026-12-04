export interface Point2D {
  x: number;
  y: number;
}

/**
 * Solves an 8x8 linear system Ax = b via Gaussian elimination with partial pivoting.
 */
function solveLinearSystem8(A: number[][], b: number[]): number[] | null {
  const n = 8;
  const M = A.map((row, idx) => [...row, b[idx]]);

  for (let col = 0; col < n; col++) {
    let pivotRow = col;
    let maxVal = Math.abs(M[col][col]);
    for (let r = col + 1; r < n; r++) {
      const val = Math.abs(M[r][col]);
      if (val > maxVal) {
        maxVal = val;
        pivotRow = r;
      }
    }

    if (maxVal < 1e-10) {
      return null;
    }

    if (pivotRow !== col) {
      const tmp = M[col];
      M[col] = M[pivotRow];
      M[pivotRow] = tmp;
    }

    const pivot = M[col][col];
    for (let j = col; j <= n; j++) {
      M[col][j] /= pivot;
    }

    for (let r = 0; r < n; r++) {
      if (r === col) continue;
      const factor = M[r][col];
      if (Math.abs(factor) < 1e-12) continue;
      for (let j = col; j <= n; j++) {
        M[r][j] -= factor * M[col][j];
      }
    }
  }

  return M.map((row) => row[n]);
}

/**
 * Computes a CSS `matrix3d(...)` string mapping a local rectangle of size (width, height)
 * with transform-origin: 0 0 onto the projected 2D screen quadrilateral:
 *   dst[0] = top-left (0, 0)
 *   dst[1] = top-right (width, 0)
 *   dst[2] = bottom-right (width, height)
 *   dst[3] = bottom-left (0, height)
 */
export function computeQuadHomographyMatrix3d(
  width: number,
  height: number,
  dst: [Point2D, Point2D, Point2D, Point2D]
): string | null {
  const src: [Point2D, Point2D, Point2D, Point2D] = [
    { x: 0, y: 0 },
    { x: width, y: 0 },
    { x: width, y: height },
    { x: 0, y: height },
  ];

  // Check signed area to guard against degenerate or flipped quads
  const area =
    0.5 *
    ((dst[1].x - dst[0].x) * (dst[2].y - dst[0].y) -
      (dst[2].x - dst[0].x) * (dst[1].y - dst[0].y) +
      (dst[2].x - dst[0].x) * (dst[3].y - dst[0].y) -
      (dst[3].x - dst[0].x) * (dst[2].y - dst[0].y));
  if (!Number.isFinite(area) || area < 100) {
    return null;
  }

  const A: number[][] = [];
  const b: number[] = [];

  for (let i = 0; i < 4; i++) {
    const sx = src[i].x;
    const sy = src[i].y;
    const dx = dst[i].x;
    const dy = dst[i].y;

    A.push([sx, sy, 1, 0, 0, 0, -dx * sx, -dx * sy]);
    b.push(dx);

    A.push([0, 0, 0, sx, sy, 1, -dy * sx, -dy * sy]);
    b.push(dy);
  }

  const h = solveLinearSystem8(A, b);
  if (!h) return null;

  const [h00, h01, h02, h10, h11, h12, h20, h21] = h;
  for (let i = 0; i < 8; i++) {
    if (!Number.isFinite(h[i])) return null;
  }

  // CSS matrix3d is column-major 4x4
  const fmt = (n: number) => (Math.abs(n) < 1e-13 ? '0' : n.toFixed(12));
  return `matrix3d(${fmt(h00)}, ${fmt(h10)}, 0, ${fmt(h20)}, ${fmt(h01)}, ${fmt(h11)}, 0, ${fmt(h21)}, 0, 0, 1, 0, ${fmt(h02)}, ${fmt(h12)}, 0, 1)`;
}

/**
 * Applies a 2D homography matrix3d string to a local point (x, y) — used for unit verification.
 */
export function applyMatrix3dToPoint2D(matrix3dCss: string, x: number, y: number): Point2D {
  const inner = matrix3dCss.slice('matrix3d('.length, -1);
  const m = inner.split(',').map((v) => parseFloat(v.trim()));
  const X = m[0] * x + m[4] * y + m[12];
  const Y = m[1] * x + m[5] * y + m[13];
  const W = m[3] * x + m[7] * y + m[15];
  return { x: X / W, y: Y / W };
}
