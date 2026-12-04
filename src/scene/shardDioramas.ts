import * as THREE from 'three';
import { ShardId } from '../engine/shardLayout';

export interface DioramaHandle {
  group: THREE.Group;
  update: (elapsed: number, hoverMix: number) => void;
  dispose: () => void;
}

function disposeGroupResources(group: THREE.Group) {
  const geometries = new Set<THREE.BufferGeometry>();
  const materials = new Set<THREE.Material>();
  group.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.geometry) geometries.add(mesh.geometry);
    if (mesh.material) {
      if (Array.isArray(mesh.material)) {
        mesh.material.forEach((m) => materials.add(m));
      } else {
        materials.add(mesh.material);
      }
    }
  });
  geometries.forEach((g) => g.dispose());
  materials.forEach((m) => m.dispose());
}

/**
 * 01 / EXPERIMENT: Miniature 3D neural network with 3 layers, metallic collars, and synapse pulse.
 */
function createExperimentDiorama(): DioramaHandle {
  const group = new THREE.Group();
  const nodeGeo = new THREE.SphereGeometry(1.15, 16, 16);
  const collarGeo = new THREE.TorusGeometry(1.45, 0.16, 10, 24);
  const nodeMat = new THREE.MeshStandardMaterial({
    color: 0x24c8f4,
    emissive: 0x168db5,
    emissiveIntensity: 0.85,
    roughness: 0.25,
    metalness: 0.3,
  });
  const collarMat = new THREE.MeshStandardMaterial({
    color: 0x94a3b8,
    roughness: 0.28,
    metalness: 0.88,
  });

  const layers: THREE.Vector3[][] = [
    [new THREE.Vector3(-9, 4.5, 0), new THREE.Vector3(-9, 0, 0.8), new THREE.Vector3(-9, -4.5, 0)],
    [
      new THREE.Vector3(0, 6, -0.6),
      new THREE.Vector3(0, 2, 1.2),
      new THREE.Vector3(0, -2, -0.6),
      new THREE.Vector3(0, -6, 0.8),
    ],
    [new THREE.Vector3(9, 2.8, 0.4), new THREE.Vector3(9, -2.8, -0.4)],
  ];

  const nodes: THREE.Mesh[] = [];
  for (const layer of layers) {
    for (const pos of layer) {
      const m = new THREE.Mesh(nodeGeo, nodeMat);
      m.position.copy(pos);
      group.add(m);
      nodes.push(m);

      const c = new THREE.Mesh(collarGeo, collarMat);
      c.position.copy(pos);
      c.rotation.x = Math.PI * 0.25;
      group.add(c);
    }
  }

  // Synapse lines
  const linePositions: number[] = [];
  const edgePairs: [THREE.Vector3, THREE.Vector3][] = [];
  for (let l = 0; l < layers.length - 1; l++) {
    for (const a of layers[l]) {
      for (const b of layers[l + 1]) {
        linePositions.push(a.x, a.y, a.z, b.x, b.y, b.z);
        edgePairs.push([a, b]);
      }
    }
  }
  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute('position', new THREE.Float32BufferAttribute(linePositions, 3));
  const lineMat = new THREE.LineBasicMaterial({
    color: 0x38bdf8,
    transparent: true,
    opacity: 0.42,
  });
  const lines = new THREE.LineSegments(lineGeo, lineMat);
  group.add(lines);

  // Travelling pulse packets
  const packetGeo = new THREE.SphereGeometry(0.52, 10, 10);
  const packetMat = new THREE.MeshBasicMaterial({ color: 0xa5f3fc });
  const packets = [0, 1, 2].map(() => {
    const p = new THREE.Mesh(packetGeo, packetMat);
    group.add(p);
    return p;
  });

  return {
    group,
    update: (elapsed, hoverMix) => {
      group.rotation.y = Math.sin(elapsed * 0.65) * 0.28 + elapsed * 0.14;
      group.rotation.x = Math.cos(elapsed * 0.5) * 0.12;
      nodeMat.emissiveIntensity = 0.75 + hoverMix * 0.55;
      lineMat.opacity = 0.36 + hoverMix * 0.3;

      packets.forEach((p, idx) => {
        const edgeIdx = (idx * 5 + Math.floor(elapsed * 1.6)) % edgePairs.length;
        const t = (elapsed * 1.6 + idx * 0.33) % 1;
        const [a, b] = edgePairs[edgeIdx];
        p.position.lerpVectors(a, b, t);
      });
    },
    dispose: () => disposeGroupResources(group),
  };
}

/**
 * 02 / VALIDATE: Dual counter-rotating verification rings with check indicators & core prism.
 */
function createValidateDiorama(): DioramaHandle {
  const group = new THREE.Group();

  const outerGeo = new THREE.TorusGeometry(6.4, 0.45, 14, 48);
  const innerGeo = new THREE.TorusGeometry(4.5, 0.32, 12, 40, Math.PI * 1.45);
  const coreGeo = new THREE.OctahedronGeometry(2.1, 0);
  const pipGeo = new THREE.BoxGeometry(1.1, 1.1, 1.1);

  const ringMat = new THREE.MeshStandardMaterial({
    color: 0x94a3b8,
    roughness: 0.22,
    metalness: 0.88,
  });
  const glowRingMat = new THREE.MeshStandardMaterial({
    color: 0x24c8f4,
    emissive: 0x24c8f4,
    emissiveIntensity: 0.9,
    roughness: 0.2,
    metalness: 0.3,
  });
  const coreMat = new THREE.MeshPhysicalMaterial({
    color: 0x38bdf8,
    emissive: 0x0e7490,
    emissiveIntensity: 0.6,
    roughness: 0.15,
    metalness: 0.2,
    clearcoat: 1.0,
  });

  const outerRing = new THREE.Mesh(outerGeo, ringMat);
  const innerRing = new THREE.Mesh(innerGeo, glowRingMat);
  const core = new THREE.Mesh(coreGeo, coreMat);
  group.add(outerRing, innerRing, core);

  const pips: THREE.Mesh[] = [];
  for (let i = 0; i < 3; i++) {
    const angle = (i * Math.PI * 2) / 3;
    const pip = new THREE.Mesh(pipGeo, glowRingMat);
    pip.position.set(Math.cos(angle) * 6.4, Math.sin(angle) * 6.4, 0);
    pip.rotation.z = angle + Math.PI * 0.25;
    outerRing.add(pip);
    pips.push(pip);
  }

  return {
    group,
    update: (elapsed, hoverMix) => {
      outerRing.rotation.x = 0.55 + Math.sin(elapsed * 0.8) * 0.12;
      outerRing.rotation.y = elapsed * (0.45 + hoverMix * 0.35);
      innerRing.rotation.x = -0.4;
      innerRing.rotation.z = -elapsed * (0.75 + hoverMix * 0.45);
      core.rotation.y = elapsed * 0.6;
      core.rotation.x = Math.sin(elapsed * 0.9) * 0.35;
      glowRingMat.emissiveIntensity = 0.85 + hoverMix * 0.65;
    },
    dispose: () => disposeGroupResources(group),
  };
}

/**
 * 03 / RELEASE: Metallic 3D vault housing, locking collar, radial pins, and signed core.
 */
function createReleaseDiorama(): DioramaHandle {
  const group = new THREE.Group();

  const frameGeo = new THREE.CylinderGeometry(5.6, 5.6, 2.2, 8, 1, true);
  const capGeo = new THREE.TorusGeometry(5.4, 0.55, 12, 8);
  const coreGeo = new THREE.IcosahedronGeometry(2.5, 0);
  const pinGeo = new THREE.CylinderGeometry(0.38, 0.38, 2.4, 10);

  const titaniumMat = new THREE.MeshStandardMaterial({
    color: 0xb0bac9,
    roughness: 0.24,
    metalness: 0.92,
  });
  const darkVaultMat = new THREE.MeshStandardMaterial({
    color: 0x1e293b,
    roughness: 0.52,
    metalness: 0.75,
    side: THREE.DoubleSide,
  });
  const coreMat = new THREE.MeshStandardMaterial({
    color: 0x7dd3fc,
    emissive: 0x24c8f4,
    emissiveIntensity: 0.75,
    roughness: 0.2,
    metalness: 0.4,
  });

  const frame = new THREE.Mesh(frameGeo, darkVaultMat);
  frame.rotation.x = Math.PI * 0.5;
  const frontRim = new THREE.Mesh(capGeo, titaniumMat);
  frontRim.position.z = 1.05;
  const backRim = new THREE.Mesh(capGeo, titaniumMat);
  backRim.position.z = -1.05;
  const core = new THREE.Mesh(coreGeo, coreMat);
  group.add(frame, frontRim, backRim, core);

  const pins: THREE.Mesh[] = [];
  for (let i = 0; i < 4; i++) {
    const angle = (i * Math.PI) / 2 + Math.PI / 4;
    const pin = new THREE.Mesh(pinGeo, titaniumMat);
    pin.position.set(Math.cos(angle) * 4.3, Math.sin(angle) * 4.3, 0);
    pin.rotation.z = angle + Math.PI * 0.5;
    group.add(pin);
    pins.push(pin);
  }

  return {
    group,
    update: (elapsed, hoverMix) => {
      group.rotation.y = Math.sin(elapsed * 0.55) * 0.38;
      group.rotation.x = Math.cos(elapsed * 0.45) * 0.22;
      core.rotation.y = elapsed * 0.7;
      core.rotation.z = elapsed * 0.4;
      coreMat.emissiveIntensity = 0.7 + hoverMix * 0.7;
      const pinShift = hoverMix * 0.9 + Math.sin(elapsed * 1.8) * 0.25;
      pins.forEach((pin, i) => {
        const angle = (i * Math.PI) / 2 + Math.PI / 4;
        const r = 4.3 + pinShift;
        pin.position.set(Math.cos(angle) * r, Math.sin(angle) * r, 0);
      });
    },
    dispose: () => disposeGroupResources(group),
  };
}

/**
 * 04 / DEPLOY: Hub and satellite 3D deployment nodes connected by light trails.
 */
function createDeployDiorama(): DioramaHandle {
  const group = new THREE.Group();

  const hubGeo = new THREE.OctahedronGeometry(2.2, 1);
  const satGeo = new THREE.BoxGeometry(1.7, 1.7, 1.7);
  const packetGeo = new THREE.SphereGeometry(0.48, 10, 10);

  const hubMat = new THREE.MeshStandardMaterial({
    color: 0x24c8f4,
    emissive: 0x0ea5e9,
    emissiveIntensity: 0.9,
    roughness: 0.2,
    metalness: 0.5,
  });
  const satMat = new THREE.MeshStandardMaterial({
    color: 0x94a3b8,
    roughness: 0.3,
    metalness: 0.85,
  });
  const trailMat = new THREE.LineBasicMaterial({
    color: 0x38bdf8,
    transparent: true,
    opacity: 0.5,
  });
  const packetMat = new THREE.MeshBasicMaterial({ color: 0xe0f2fe });

  const hubPos = new THREE.Vector3(0, 0, 0);
  const hub = new THREE.Mesh(hubGeo, hubMat);
  group.add(hub);

  const satPositions = [
    new THREE.Vector3(-11, 5.5, 2.2),
    new THREE.Vector3(11.5, 4.8, -1.8),
    new THREE.Vector3(-9.5, -5.8, -1.6),
    new THREE.Vector3(10.8, -5.2, 2.4),
  ];

  const curves: THREE.QuadraticBezierCurve3[] = [];
  const packets: THREE.Mesh[] = [];
  const sats: THREE.Mesh[] = [];

  satPositions.forEach((pos) => {
    const sat = new THREE.Mesh(satGeo, satMat);
    sat.position.copy(pos);
    group.add(sat);
    sats.push(sat);

    const mid = pos.clone().multiplyScalar(0.5);
    mid.z += 3.5;
    const curve = new THREE.QuadraticBezierCurve3(hubPos, mid, pos);
    curves.push(curve);

    const pts = curve.getPoints(20);
    const trailGeo = new THREE.BufferGeometry().setFromPoints(pts);
    group.add(new THREE.Line(trailGeo, trailMat));

    const packet = new THREE.Mesh(packetGeo, packetMat);
    group.add(packet);
    packets.push(packet);
  });

  return {
    group,
    update: (elapsed, hoverMix) => {
      group.rotation.y = Math.sin(elapsed * 0.5) * 0.26;
      group.rotation.x = Math.cos(elapsed * 0.4) * 0.14;
      hub.rotation.y = elapsed * 0.8;
      hubMat.emissiveIntensity = 0.8 + hoverMix * 0.65;
      trailMat.opacity = 0.45 + hoverMix * 0.35;

      sats.forEach((s, i) => {
        s.rotation.x = elapsed * 0.5 + i;
        s.rotation.y = elapsed * 0.6 + i;
      });
      packets.forEach((p, i) => {
        const t = (elapsed * (0.9 + hoverMix * 0.4) + i * 0.25) % 1;
        curves[i].getPoint(t, p.position);
      });
    },
    dispose: () => disposeGroupResources(group),
  };
}

/**
 * 05 / MONITOR: Miniature 3D bar graph and live harmonic signal wave.
 */
function createMonitorDiorama(): DioramaHandle {
  const group = new THREE.Group();

  const barGeo = new THREE.BoxGeometry(1.5, 1, 1.5);
  const barMat = new THREE.MeshStandardMaterial({
    color: 0x334155,
    roughness: 0.35,
    metalness: 0.78,
  });
  const baseMat = new THREE.MeshStandardMaterial({
    color: 0x64748b,
    roughness: 0.45,
    metalness: 0.8,
  });

  const baseGeo = new THREE.BoxGeometry(22, 0.35, 3.2);
  const basePlate = new THREE.Mesh(baseGeo, baseMat);
  basePlate.position.set(0, -5.2, 0);
  group.add(basePlate);

  const barHeights = [3.6, 5.2, 4.4, 7.1, 6.0, 8.2];
  const bars: THREE.Mesh[] = [];
  barHeights.forEach((h, i) => {
    const b = new THREE.Mesh(barGeo, barMat);
    b.position.set(-8.5 + i * 3.4, -5 + h * 0.5, -0.8);
    b.scale.y = h;
    group.add(b);
    bars.push(b);
  });

  // Live signal wave curve
  const waveCount = 36;
  const wavePositions = new Float32Array(waveCount * 3);
  const waveGeo = new THREE.BufferGeometry();
  waveGeo.setAttribute('position', new THREE.BufferAttribute(wavePositions, 3));
  const waveMat = new THREE.LineBasicMaterial({
    color: 0x24c8f4,
    transparent: true,
    opacity: 0.95,
  });
  const waveLine = new THREE.Line(waveGeo, waveMat);
  waveLine.position.z = 1.6;
  group.add(waveLine);

  // Signal beacon dot
  const beaconGeo = new THREE.SphereGeometry(0.62, 12, 12);
  const beaconMat = new THREE.MeshBasicMaterial({ color: 0x7dd3fc });
  const beacon = new THREE.Mesh(beaconGeo, beaconMat);
  beacon.position.z = 1.6;
  group.add(beacon);

  return {
    group,
    update: (elapsed, hoverMix) => {
      group.rotation.y = Math.sin(elapsed * 0.55) * 0.24;
      group.rotation.x = 0.14 + Math.cos(elapsed * 0.45) * 0.08;

      bars.forEach((b, i) => {
        const dyn = barHeights[i] + Math.sin(elapsed * 1.9 + i * 0.9) * (0.45 + hoverMix * 0.5);
        b.scale.y = Math.max(1.2, dyn);
        b.position.y = -5 + b.scale.y * 0.5;
      });

      const posAttr = waveGeo.attributes.position as THREE.BufferAttribute;
      for (let i = 0; i < waveCount; i++) {
        const u = i / (waveCount - 1);
        const x = -10.2 + u * 20.4;
        const y =
          Math.sin(u * 9.0 - elapsed * 2.8) * (1.8 + hoverMix * 0.6) +
          Math.cos(u * 4.5 - elapsed * 1.5) * 0.8 +
          1.4;
        posAttr.setXYZ(i, x, y, 0);
        if (i === waveCount - 1) {
          beacon.position.set(x, y, 1.6);
        }
      }
      posAttr.needsUpdate = true;
    },
    dispose: () => disposeGroupResources(group),
  };
}

export function createShardDiorama(id: ShardId): DioramaHandle {
  switch (id) {
    case 'experiment':
      return createExperimentDiorama();
    case 'validate':
      return createValidateDiorama();
    case 'release':
      return createReleaseDiorama();
    case 'deploy':
      return createDeployDiorama();
    case 'monitor':
      return createMonitorDiorama();
  }
}
