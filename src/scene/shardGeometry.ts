import * as THREE from 'three';
import { PANEL_METRICS, Vec2 } from '../engine/shardLayout';

/**
 * Creates a THREE.Shape from a polygon with filleted rounded corners.
 */
export function createRoundedPolygonShape(points: Vec2[], cornerRadius: number): THREE.Shape {
  const shape = new THREE.Shape();
  const count = points.length;
  if (count < 3) return shape;

  for (let i = 0; i < count; i++) {
    const prev = points[(i - 1 + count) % count];
    const curr = points[i];
    const next = points[(i + 1) % count];

    const dx1 = prev.x - curr.x;
    const dy1 = prev.y - curr.y;
    const len1 = Math.hypot(dx1, dy1) || 1;

    const dx2 = next.x - curr.x;
    const dy2 = next.y - curr.y;
    const len2 = Math.hypot(dx2, dy2) || 1;

    const r = Math.min(cornerRadius, len1 * 0.35, len2 * 0.35);

    const startX = curr.x + (dx1 / len1) * r;
    const startY = curr.y + (dy1 / len1) * r;
    const endX = curr.x + (dx2 / len2) * r;
    const endY = curr.y + (dy2 / len2) * r;

    if (i === 0) {
      shape.moveTo(startX, startY);
    } else {
      shape.lineTo(startX, startY);
    }
    shape.quadraticCurveTo(curr.x, curr.y, endX, endY);
  }

  shape.closePath();
  return shape;
}

/**
 * Builds thick beveled 3D glass geometry (~13 world units total Z thickness)
 * centered at z = 0 (front face at +6.5, back face at -6.5).
 */
export function createShardExtrudeGeometry(points: Vec2[], cornerRadius: number): THREE.ExtrudeGeometry {
  const shape = createRoundedPolygonShape(points, cornerRadius);
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: PANEL_METRICS.shardDepth,
    bevelEnabled: true,
    bevelThickness: PANEL_METRICS.bevelThickness,
    bevelSize: PANEL_METRICS.bevelSize,
    bevelSegments: 4,
    curveSegments: 10,
  });

  geometry.translate(0, 0, -PANEL_METRICS.shardDepth * 0.5);
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return geometry;
}

/**
 * Builds the separate top navigation glass slab geometry centered around local (0, 0, 0).
 */
export function createNavSlabGeometry(width: number, height: number, cornerRadius: number): THREE.ExtrudeGeometry {
  const hw = width * 0.5;
  const hh = height * 0.5;
  const points: Vec2[] = [
    { x: -hw, y: hh },
    { x: hw, y: hh },
    { x: hw, y: -hh },
    { x: -hw, y: -hh },
  ];
  const shape = createRoundedPolygonShape(points, cornerRadius);
  const depth = 7.4;
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth,
    bevelEnabled: true,
    bevelThickness: 0.9,
    bevelSize: 0.85,
    bevelSegments: 3,
    curveSegments: 10,
  });
  geometry.translate(0, 0, -depth * 0.5);
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return geometry;
}

/**
 * Creates a crisp subtle specular edge-line mesh over a beveled glass geometry.
 */
export function createGlassEdgeRim(geometry: THREE.BufferGeometry): THREE.LineSegments {
  const edges = new THREE.EdgesGeometry(geometry, 26);
  const mat = new THREE.LineBasicMaterial({
    color: 0x99e9ff,
    transparent: true,
    opacity: 0.16,
    depthWrite: false,
  });
  const lines = new THREE.LineSegments(edges, mat);
  lines.renderOrder = 2;
  return lines;
}
