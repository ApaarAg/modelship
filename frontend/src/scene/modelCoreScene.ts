import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import {
  computeCoreCameraDistance,
  evaluateOrbitPosition,
  generateNeuralCoreGraph,
  LIFECYCLE_ORBIT_STAGES,
  LifecycleOrbitStage,
} from '../engine/modelCoreMath';

export interface ProjectedStageLabel {
  id: LifecycleOrbitStage['id'];
  label: string;
  code: string;
  x: number;
  y: number;
  visible: boolean;
  depthMix: number;
  active: boolean;
}

export interface ModelCoreCallbacks {
  onProjectStages?: (items: ProjectedStageLabel[]) => void;
  onContextLost?: () => void;
}

interface OrbitNodeRuntime {
  stage: LifecycleOrbitStage;
  group: THREE.Group;
  coreMesh: THREE.Mesh;
  coreMat: THREE.MeshStandardMaterial;
  collarMesh: THREE.Mesh;
  haloMesh: THREE.Mesh;
  haloMat: THREE.MeshBasicMaterial;
  tetherLine: THREE.Line;
  tetherMat: THREE.LineBasicMaterial;
  tetherPositions: Float32Array;
  hoverMix: number;
}

interface NeuralPulse {
  edgeIdx: number;
  speed: number;
  phase: number;
}

function detectSoftwareWebGL(): boolean {
  try {
    const probe = document.createElement('canvas');
    const gl = probe.getContext('webgl2') || probe.getContext('webgl');
    if (!gl) return true;
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    const param = ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER;
    const gpu = String(gl.getParameter(param) || '');
    gl.getExtension('WEBGL_lose_context')?.loseContext();
    return /SwiftShader|llvmpipe|softpipe|Software|Basic Render/i.test(gpu);
  } catch {
    return true;
  }
}

function createSoftParticleTexture(): THREE.CanvasTexture {
  const size = 64;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const g = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
    g.addColorStop(0, 'rgba(255, 255, 255, 1)');
    g.addColorStop(0.35, 'rgba(207, 250, 254, 0.55)');
    g.addColorStop(1, 'rgba(35, 35, 35, 0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createRingPoints(radius: number, segments = 128): THREE.Vector3[] {
  const pts: THREE.Vector3[] = [];
  for (let i = 0; i < segments; i++) {
    const a = (i / segments) * Math.PI * 2;
    pts.push(new THREE.Vector3(Math.cos(a) * radius, 0, Math.sin(a) * radius));
  }
  return pts;
}

export class ModelCoreController {
  private container: HTMLElement;
  private callbacks: ModelCoreCallbacks;
  private isSoftwareGl: boolean;
  private renderer: THREE.WebGLRenderer;
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private envRT: THREE.WebGLRenderTarget;
  private particleTexture: THREE.CanvasTexture;

  private rootGroup: THREE.Group;
  private cubeGroup: THREE.Group;
  private neuralGroup: THREE.Group;
  private orbitRingsGroup: THREE.Group;
  private animatedRingGroups: { group: THREE.Group; speed: number }[] = [];
  private orbitNodes: OrbitNodeRuntime[] = [];

  private neuralGraph = generateNeuralCoreGraph(4207, 0.56);
  private neuralPulses: NeuralPulse[] = [];
  private pulseInstancedMesh: THREE.InstancedMesh;

  private particles: THREE.Points;
  private particleCount = 110;
  private particlePhases: Float32Array;
  private particleRadii: Float32Array;
  private particleAngles: Float32Array;
  private particleHeights: Float32Array;

  private disposables: { dispose: () => void }[] = [];

  private width = 510;
  private height = 510;
  private reducedMotion = false;
  private isHidden = false;
  private isDisposed = false;

  private pointerNdcX = 0;
  private pointerNdcY = 0;
  private pointerInside = false;
  private parallaxX = 0;
  private parallaxY = 0;
  private hoveredStageId: LifecycleOrbitStage['id'] | null = null;

  private clock = new THREE.Clock();
  private simTime = 0;
  private frameId = 0;
  private renderBusy = false;
  private renderDirty = false;
  private resizeObserver: ResizeObserver | null = null;

  // Pre-allocated scratch math objects (zero GC inside render loop)
  private _vec3A = new THREE.Vector3();
  private _vec3B = new THREE.Vector3();
  private _orbitOut = { x: 0, y: 0, z: 0 };
  private _dummy = new THREE.Object3D();
  private _projectedList: ProjectedStageLabel[] = LIFECYCLE_ORBIT_STAGES.map((stage) => ({
    id: stage.id,
    label: stage.label,
    code: stage.code,
    x: 0,
    y: 0,
    visible: true,
    depthMix: 1,
    active: false,
  }));

  constructor(
    container: HTMLElement,
    callbacks: ModelCoreCallbacks,
    initialReducedMotion: boolean
  ) {
    this.container = container;
    this.callbacks = callbacks;
    this.reducedMotion = initialReducedMotion;
    this.isSoftwareGl = detectSoftwareWebGL();

    this.width = Math.max(240, container.clientWidth || 510);
    this.height = Math.max(240, container.clientHeight || 510);

    this.renderer = new THREE.WebGLRenderer({
      antialias: !this.isSoftwareGl,
      alpha: true,
      powerPreference: 'high-performance',
    });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.12;
    this.renderer.setPixelRatio(
      this.isSoftwareGl ? 1 : Math.min(window.devicePixelRatio || 1, 2)
    );
    this.renderer.setSize(this.width, this.height);
    this.renderer.setClearColor(0x000000, 0);

    const dom = this.renderer.domElement;
    dom.style.display = 'block';
    dom.style.width = '100%';
    dom.style.height = '100%';
    this.container.appendChild(dom);

    this.scene = new THREE.Scene();

    this.camera = new THREE.PerspectiveCamera(34, this.width / this.height, 0.1, 100);
    this.updateCameraFraming();

    // Studio RoomEnvironment for crisp metallic & glass reflections
    const pmrem = new THREE.PMREMGenerator(this.renderer);
    const roomEnv = new RoomEnvironment();
    this.envRT = pmrem.fromScene(roomEnv, 0.04);
    this.scene.environment = this.envRT.texture;
    this.scene.environmentIntensity = 0.72;
    roomEnv.dispose();
    pmrem.dispose();

    // Restrained monochrome + subtle cyan lighting rig
    const hemi = new THREE.HemisphereLight(0xe2e8f0, 0x18181b, 0.58);
    this.scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xffffff, 2.2);
    keyLight.position.set(-4.2, 5.4, 5.0);
    this.scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0x67e8f9, 0.95);
    rimLight.position.set(4.5, -2.2, -3.5);
    this.scene.add(rimLight);

    const fillLight = new THREE.DirectionalLight(0xcbd5e1, 0.65);
    fillLight.position.set(3.2, 2.6, 3.8);
    this.scene.add(fillLight);

    const innerCoreLight = new THREE.PointLight(0x67e8f9, 1.0, 4.2, 2);
    innerCoreLight.position.set(0, 0, 0);
    this.scene.add(innerCoreLight);

    // Hierarchy
    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);

    this.cubeGroup = new THREE.Group();
    this.cubeGroup.rotation.set(0.32, 0.62, 0.06);
    this.rootGroup.add(this.cubeGroup);

    this.neuralGroup = new THREE.Group();
    this.cubeGroup.add(this.neuralGroup);

    this.orbitRingsGroup = new THREE.Group();
    this.rootGroup.add(this.orbitRingsGroup);

    // Build assemblies
    this.buildCentralGlassCube();
    this.pulseInstancedMesh = this.buildNeuralNetwork();
    this.buildOrbitalPathsAndNodes();

    this.particleTexture = createSoftParticleTexture();
    const particleInit = this.buildParticles(this.particleTexture);
    this.particles = particleInit.points;
    this.particlePhases = particleInit.phases;
    this.particleRadii = particleInit.radii;
    this.particleAngles = particleInit.angles;
    this.particleHeights = particleInit.heights;
    this.rootGroup.add(this.particles);

    if (!this.isSoftwareGl) {
      this.renderer.compile(this.scene, this.camera);
    }

    this.bindEvents();

    if (this.reducedMotion) {
      this.applySceneTransforms(0, 0);
      this.requestRender();
    } else {
      this.startLoop();
    }
  }

  private track<T extends { dispose: () => void }>(res: T): T {
    this.disposables.push(res);
    return res;
  }

  private buildCentralGlassCube(): void {
    const cubeSize = 1.72;

    // 1. Primary beveled optical glass cube
    const glassGeo = this.track(new RoundedBoxGeometry(cubeSize, cubeSize, cubeSize, 4, 0.06));
    const glassMat = this.track(
      new THREE.MeshPhysicalMaterial({
        color: new THREE.Color(0xe2e8f0),
        roughness: 0.06,
        metalness: 0.05,
        transmission: this.isSoftwareGl ? 0 : 0.9,
        ior: 1.52,
        thickness: 1.1,
        attenuationColor: new THREE.Color(0xcffafe),
        attenuationDistance: 3.4,
        transparent: true,
        opacity: this.isSoftwareGl ? 0.14 : 0.96,
        clearcoat: 1.0,
        clearcoatRoughness: 0.05,
        iridescence: 0.25,
        iridescenceIOR: 1.3,
        envMapIntensity: 1.4,
        depthWrite: false,
      })
    );
    const glassMesh = new THREE.Mesh(glassGeo, glassMat);
    glassMesh.renderOrder = 4;
    this.cubeGroup.add(glassMesh);

    // 2. Precision silver wireframe edges around the glass cube
    const boxFrameGeo = this.track(new THREE.BoxGeometry(cubeSize + 0.006, cubeSize + 0.006, cubeSize + 0.006));
    const outerEdgesGeo = this.track(new THREE.EdgesGeometry(boxFrameGeo));
    const outerEdgesMat = this.track(
      new THREE.LineBasicMaterial({
        color: 0xe2e8f0,
        transparent: true,
        opacity: 0.45,
      })
    );
    const outerEdges = new THREE.LineSegments(outerEdgesGeo, outerEdgesMat);
    outerEdges.renderOrder = 5;
    this.cubeGroup.add(outerEdges);

    // 3. Inner datum cage (subtle restrained cyan hairline frame)
    const innerCageBox = this.track(new THREE.BoxGeometry(1.36, 1.36, 1.36));
    const innerEdgesGeo = this.track(new THREE.EdgesGeometry(innerCageBox));
    const innerEdgesMat = this.track(
      new THREE.LineBasicMaterial({
        color: 0x67e8f9,
        transparent: true,
        opacity: 0.18,
      })
    );
    const innerEdges = new THREE.LineSegments(innerEdgesGeo, innerEdgesMat);
    innerEdges.renderOrder = 2;
    this.cubeGroup.add(innerEdges);

    // 4. 8 machined brushed-silver corner brackets at the cube vertices
    const cornerGeo = this.track(new RoundedBoxGeometry(0.11, 0.11, 0.11, 2, 0.015));
    const cornerMat = this.track(
      new THREE.MeshStandardMaterial({
        color: 0xd4d4d8,
        metalness: 0.9,
        roughness: 0.2,
      })
    );
    const cornerMesh = new THREE.InstancedMesh(cornerGeo, cornerMat, 8);
    const half = cubeSize * 0.5;
    const signs: [number, number, number][] = [
      [-1, -1, -1],
      [1, -1, -1],
      [-1, 1, -1],
      [1, 1, -1],
      [-1, -1, 1],
      [1, -1, 1],
      [-1, 1, 1],
      [1, 1, 1],
    ];
    signs.forEach(([sx, sy, sz], idx) => {
      this._dummy.position.set(sx * half, sy * half, sz * half);
      this._dummy.rotation.set(0, 0, 0);
      this._dummy.scale.setScalar(1);
      this._dummy.updateMatrix();
      cornerMesh.setMatrixAt(idx, this._dummy.matrix);
    });
    cornerMesh.instanceMatrix.needsUpdate = true;
    cornerMesh.renderOrder = 6;
    this.cubeGroup.add(cornerMesh);
  }

  private buildNeuralNetwork(): THREE.InstancedMesh {
    const { nodes, edges } = this.neuralGraph;

    // 1. Glowing central kernel polyhedron + micro halo ring
    const kernelGeo = this.track(new THREE.IcosahedronGeometry(0.068, 1));
    const kernelMat = this.track(
      new THREE.MeshStandardMaterial({
        color: 0xffffff,
        emissive: new THREE.Color(0x67e8f9),
        emissiveIntensity: 1.45,
        roughness: 0.15,
        metalness: 0.2,
      })
    );
    const kernelMesh = new THREE.Mesh(kernelGeo, kernelMat);
    kernelMesh.renderOrder = 2;
    this.neuralGroup.add(kernelMesh);

    const kernelRingGeo = this.track(new THREE.TorusGeometry(0.145, 0.006, 8, 48));
    const kernelRingMat = this.track(
      new THREE.MeshBasicMaterial({
        color: 0x67e8f9,
        transparent: true,
        opacity: 0.5,
      })
    );
    const kernelRing = new THREE.Mesh(kernelRingGeo, kernelRingMat);
    kernelRing.rotation.x = Math.PI * 0.36;
    this.neuralGroup.add(kernelRing);

    // 2. Neural node instances
    const nodeGeo = this.track(new THREE.SphereGeometry(0.026, 12, 10));
    const nodeMat = this.track(
      new THREE.MeshBasicMaterial({
        color: 0xffffff,
      })
    );
    const nodesInstanced = new THREE.InstancedMesh(nodeGeo, nodeMat, nodes.length);
    const colSilver = new THREE.Color(0xdbeafe);
    const colCyan = new THREE.Color(0x67e8f9);
    const colWhite = new THREE.Color(0xffffff);

    nodes.forEach((n, idx) => {
      this._dummy.position.set(n.x, n.y, n.z);
      this._dummy.rotation.set(0, 0, 0);
      this._dummy.scale.setScalar(n.scale);
      this._dummy.updateMatrix();
      nodesInstanced.setMatrixAt(idx, this._dummy.matrix);
      if (idx === 0) {
        nodesInstanced.setColorAt(idx, colWhite);
      } else if (n.isAnchor) {
        nodesInstanced.setColorAt(idx, colCyan);
      } else {
        nodesInstanced.setColorAt(idx, colSilver);
      }
    });
    nodesInstanced.instanceMatrix.needsUpdate = true;
    if (nodesInstanced.instanceColor) nodesInstanced.instanceColor.needsUpdate = true;
    nodesInstanced.computeBoundingSphere();
    nodesInstanced.renderOrder = 2;
    this.neuralGroup.add(nodesInstanced);

    // 3. Synaptic connections (LineSegments with vertex colors)
    const positions = new Float32Array(edges.length * 6);
    const colors = new Float32Array(edges.length * 6);
    const edgeColorPrimary = new THREE.Color(0x67e8f9);
    const edgeColorSecondary = new THREE.Color(0x94a3b8);

    edges.forEach((e, idx) => {
      const a = nodes[e.from];
      const b = nodes[e.to];
      const base = idx * 6;
      positions[base] = a.x;
      positions[base + 1] = a.y;
      positions[base + 2] = a.z;
      positions[base + 3] = b.x;
      positions[base + 4] = b.y;
      positions[base + 5] = b.z;

      const c = e.isPrimary ? edgeColorPrimary : edgeColorSecondary;
      colors[base] = c.r;
      colors[base + 1] = c.g;
      colors[base + 2] = c.b;
      colors[base + 3] = c.r;
      colors[base + 4] = c.g;
      colors[base + 5] = c.b;
    });

    const lineGeo = this.track(new THREE.BufferGeometry());
    lineGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    lineGeo.setAttribute('color', new THREE.BufferAttribute(colors, 3));

    const lineMat = this.track(
      new THREE.LineBasicMaterial({
        vertexColors: true,
        transparent: true,
        opacity: 0.45,
      })
    );
    const lines = new THREE.LineSegments(lineGeo, lineMat);
    lines.renderOrder = 1;
    this.neuralGroup.add(lines);

    // 4. Signal pulses gliding along selected internal edges
    const primaryIndices: number[] = [];
    edges.forEach((e, i) => {
      if (e.isPrimary) primaryIndices.push(i);
    });
    const pulseCount = 16;
    for (let i = 0; i < pulseCount; i++) {
      const edgeIdx = primaryIndices[i % primaryIndices.length] ?? 0;
      this.neuralPulses.push({
        edgeIdx,
        speed: 0.35 + (i % 5) * 0.08,
        phase: (i / pulseCount) * 1.0,
      });
    }

    const pulseGeo = this.track(new THREE.SphereGeometry(0.015, 8, 8));
    const pulseMat = this.track(
      new THREE.MeshBasicMaterial({
        color: 0xa5f3fc,
        transparent: true,
        opacity: 0.92,
      })
    );
    const pulseMesh = new THREE.InstancedMesh(pulseGeo, pulseMat, pulseCount);
    pulseMesh.frustumCulled = false;
    pulseMesh.renderOrder = 3;
    this.neuralGroup.add(pulseMesh);

    return pulseMesh;
  }

  private buildOrbitalPathsAndNodes(): void {
    // Extract unique ring definitions (0, 1, 2) from LIFECYCLE_ORBIT_STAGES
    const rings = new Map<number, { radius: number; tiltX: number; tiltZ: number }>();
    for (const s of LIFECYCLE_ORBIT_STAGES) {
      if (!rings.has(s.ringIndex)) {
        rings.set(s.ringIndex, { radius: s.radius, tiltX: s.tiltX, tiltZ: s.tiltZ });
      }
    }

    rings.forEach((ring, idx) => {
      const ringHolder = new THREE.Group();
      ringHolder.rotation.order = 'ZXY';
      ringHolder.rotation.x = ring.tiltX;
      ringHolder.rotation.z = ring.tiltZ;

      // Primary subtle continuous ring
      const pts = createRingPoints(ring.radius, 128);
      const loopGeo = this.track(new THREE.BufferGeometry().setFromPoints(pts));
      const loopMat = this.track(
        new THREE.LineBasicMaterial({
          color: idx === 1 ? 0x67e8f9 : 0xa1a1aa,
          transparent: true,
          opacity: idx === 1 ? 0.24 : 0.2,
        })
      );
      const loop = new THREE.LineLoop(loopGeo, loopMat);
      ringHolder.add(loop);

      // Animated dashed secondary pulse ring slightly offset in radius
      const arcGroup = new THREE.Group();
      const arcPts = createRingPoints(ring.radius + 0.035, 96);
      const arcGeo = this.track(new THREE.BufferGeometry().setFromPoints(arcPts));
      const arcMat = this.track(
        new THREE.LineDashedMaterial({
          color: 0x67e8f9,
          dashSize: 0.34,
          gapSize: 0.62,
          transparent: true,
          opacity: 0.34,
        })
      );
      const dashedLoop = new THREE.LineLoop(arcGeo, arcMat);
      dashedLoop.computeLineDistances();
      arcGroup.add(dashedLoop);
      ringHolder.add(arcGroup);

      this.animatedRingGroups.push({
        group: arcGroup,
        speed: idx % 2 === 0 ? 0.14 : -0.11,
      });

      this.orbitRingsGroup.add(ringHolder);
    });

    // Build 5 satellite nodes (Experiment, Validate, Release, Deploy, Monitor)
    const sphereGeo = this.track(new THREE.SphereGeometry(0.068, 20, 16));
    const collarGeo = this.track(new THREE.TorusGeometry(0.112, 0.013, 10, 32));
    const haloGeo = this.track(new THREE.TorusGeometry(0.155, 0.005, 8, 32));
    const collarMat = this.track(
      new THREE.MeshStandardMaterial({
        color: 0xd4d4d8,
        metalness: 0.88,
        roughness: 0.22,
      })
    );

    for (const stage of LIFECYCLE_ORBIT_STAGES) {
      const nodeGroup = new THREE.Group();

      const coreMat = this.track(
        new THREE.MeshStandardMaterial({
          color: 0xf8fafc,
          emissive: new THREE.Color(0x67e8f9),
          emissiveIntensity: 0.45 + stage.accentStrength * 0.55,
          roughness: 0.18,
          metalness: 0.25,
        })
      );
      const coreMesh = new THREE.Mesh(sphereGeo, coreMat);
      nodeGroup.add(coreMesh);

      const collarMesh = new THREE.Mesh(collarGeo, collarMat);
      collarMesh.rotation.x = Math.PI * 0.42;
      collarMesh.rotation.y = Math.PI * 0.18;
      nodeGroup.add(collarMesh);

      const haloMat = this.track(
        new THREE.MeshBasicMaterial({
          color: 0x67e8f9,
          transparent: true,
          opacity: 0.28 + stage.accentStrength * 0.22,
        })
      );
      const haloMesh = new THREE.Mesh(haloGeo, haloMat);
      haloMesh.rotation.x = Math.PI * 0.5;
      nodeGroup.add(haloMesh);

      this.rootGroup.add(nodeGroup);

      // Subtle tether line connecting node toward outer glass boundary
      const tetherPositions = new Float32Array(6);
      const tetherGeo = this.track(new THREE.BufferGeometry());
      tetherGeo.setAttribute('position', new THREE.BufferAttribute(tetherPositions, 3));
      const tetherMat = this.track(
        new THREE.LineBasicMaterial({
          color: 0x67e8f9,
          transparent: true,
          opacity: 0.14,
        })
      );
      const tetherLine = new THREE.Line(tetherGeo, tetherMat);
      tetherLine.frustumCulled = false;
      this.rootGroup.add(tetherLine);

      this.orbitNodes.push({
        stage,
        group: nodeGroup,
        coreMesh,
        coreMat,
        collarMesh,
        haloMesh,
        haloMat,
        tetherLine,
        tetherMat,
        tetherPositions,
        hoverMix: 0,
      });
    }
  }

  private buildParticles(tex: THREE.CanvasTexture): {
    points: THREE.Points;
    phases: Float32Array;
    radii: Float32Array;
    angles: Float32Array;
    heights: Float32Array;
  } {
    const count = this.particleCount;
    const positions = new Float32Array(count * 3);
    const colors = new Float32Array(count * 3);
    const phases = new Float32Array(count);
    const radii = new Float32Array(count);
    const angles = new Float32Array(count);
    const heights = new Float32Array(count);

    const cWhite = new THREE.Color(0xe2e8f0);
    const cCyan = new THREE.Color(0x67e8f9);

    let seed = 9187;
    const nextRand = () => {
      seed = (1664525 * seed + 1013904223) >>> 0;
      return seed / 4294967296;
    };

    for (let i = 0; i < count; i++) {
      const r = 1.45 + nextRand() * 1.75;
      const a = nextRand() * Math.PI * 2;
      const y = (nextRand() - 0.5) * 2.9;
      const p = nextRand() * Math.PI * 2;

      radii[i] = r;
      angles[i] = a;
      heights[i] = y;
      phases[i] = p;

      positions[i * 3] = Math.cos(a) * r;
      positions[i * 3 + 1] = y;
      positions[i * 3 + 2] = Math.sin(a) * r;

      const c = i % 5 === 0 ? cCyan : cWhite;
      colors[i * 3] = c.r;
      colors[i * 3 + 1] = c.g;
      colors[i * 3 + 2] = c.b;
    }

    const geo = this.track(new THREE.BufferGeometry());
    geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));

    const mat = this.track(
      new THREE.PointsMaterial({
        size: 0.055,
        map: tex,
        vertexColors: true,
        transparent: true,
        opacity: 0.52,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        sizeAttenuation: true,
      })
    );

    const points = new THREE.Points(geo, mat);
    return { points, phases, radii, angles, heights };
  }

  private updateCameraFraming(): void {
    const aspect = this.width / Math.max(1, this.height);
    this.camera.aspect = aspect;
    const dist = computeCoreCameraDistance(aspect, 34, 2.82);
    this.camera.position.set(0, 0.08, dist);
    this.camera.lookAt(0, 0, 0);
    this.camera.updateProjectionMatrix();
  }

  private applySceneTransforms(t: number, dt: number): void {
    // Gentle hover parallax smoothing
    const targetPx = this.pointerInside ? this.pointerNdcY * -0.14 : 0;
    const targetPy = this.pointerInside ? this.pointerNdcX * 0.18 : 0;
    const k = dt > 0 ? 1 - Math.exp(-5.5 * dt) : 1;
    this.parallaxX += (targetPx - this.parallaxX) * k;
    this.parallaxY += (targetPy - this.parallaxY) * k;

    this.rootGroup.rotation.x = this.parallaxX;
    this.rootGroup.rotation.y = this.parallaxY;

    // Gentle floating motion + cube rotation
    const floatY = this.reducedMotion ? 0 : Math.sin(t * 0.85) * 0.075;
    this.cubeGroup.position.y = floatY;
    this.cubeGroup.rotation.x = 0.32 + Math.sin(t * 0.31) * 0.08;
    this.cubeGroup.rotation.y = 0.62 + t * 0.22;
    this.cubeGroup.rotation.z = 0.06 + Math.cos(t * 0.27) * 0.05;

    // Subtle internal neural pulse counter-rotation
    this.neuralGroup.rotation.y = -t * 0.11;

    // Update animated neural pulses inside the cube
    const { nodes, edges } = this.neuralGraph;
    for (let i = 0; i < this.neuralPulses.length; i++) {
      const pulse = this.neuralPulses[i];
      const edge = edges[pulse.edgeIdx];
      const a = nodes[edge.from];
      const b = nodes[edge.to];
      const prog = (pulse.phase + t * pulse.speed) % 1;
      const tri = prog < 0.5 ? prog * 2 : (1 - prog) * 2;
      this._dummy.position.set(
        a.x + (b.x - a.x) * tri,
        a.y + (b.y - a.y) * tri,
        a.z + (b.z - a.z) * tri
      );
      this._dummy.rotation.set(0, 0, 0);
      this._dummy.scale.setScalar(0.85 + Math.sin(prog * Math.PI) * 0.55);
      this._dummy.updateMatrix();
      this.pulseInstancedMesh.setMatrixAt(i, this._dummy.matrix);
    }
    this.pulseInstancedMesh.instanceMatrix.needsUpdate = true;

    // Animated dashed orbital rings
    for (const item of this.animatedRingGroups) {
      item.group.rotation.y = t * item.speed;
    }

    // Update 5 orbiting lifecycle nodes + project screen coordinates for labels
    this.rootGroup.updateMatrixWorld(true);
    let nearestHoverId: LifecycleOrbitStage['id'] | null = null;
    let bestHoverDist = 0.19; // NDC radius

    for (let i = 0; i < this.orbitNodes.length; i++) {
      const runtime = this.orbitNodes[i];
      const { stage } = runtime;
      const angle = stage.baseAngle + t * stage.angularSpeed;
      evaluateOrbitPosition(stage.radius, stage.tiltX, stage.tiltZ, angle, this._orbitOut);

      runtime.group.position.set(this._orbitOut.x, this._orbitOut.y, this._orbitOut.z);
      runtime.collarMesh.rotation.z = t * 0.45 + i;
      runtime.haloMesh.rotation.z = -t * 0.35 + i;

      // Update tether line from inner core edge toward orbiting node
      const len = Math.hypot(this._orbitOut.x, this._orbitOut.y, this._orbitOut.z) || 1;
      const innerR = 0.96;
      const outerR = len - 0.14;
      runtime.tetherPositions[0] = (this._orbitOut.x / len) * innerR;
      runtime.tetherPositions[1] = (this._orbitOut.y / len) * innerR;
      runtime.tetherPositions[2] = (this._orbitOut.z / len) * innerR;
      runtime.tetherPositions[3] = (this._orbitOut.x / len) * outerR;
      runtime.tetherPositions[4] = (this._orbitOut.y / len) * outerR;
      runtime.tetherPositions[5] = (this._orbitOut.z / len) * outerR;
      runtime.tetherLine.geometry.attributes.position.needsUpdate = true;

      // Project world position to NDC and container pixels
      runtime.group.getWorldPosition(this._vec3A);
      this._vec3B.copy(this._vec3A).project(this.camera);

      if (this.pointerInside) {
        const dNdc = Math.hypot(this._vec3B.x - this.pointerNdcX, this._vec3B.y - this.pointerNdcY);
        if (dNdc < bestHoverDist) {
          bestHoverDist = dNdc;
          nearestHoverId = stage.id;
        }
      }

      const px = (this._vec3B.x * 0.5 + 0.5) * this.width;
      const py = (-this._vec3B.y * 0.5 + 0.5) * this.height;
      // Depth fade: nodes in front (+z) are full clarity, back (-z) soften cleanly
      const depthMix = THREE.MathUtils.clamp((this._vec3A.z + 2.4) / 4.4, 0.42, 1.0);

      const labelItem = this._projectedList[i];
      labelItem.x = px;
      labelItem.y = py;
      labelItem.visible = this._vec3B.z < 1;
      labelItem.depthMix = depthMix;
    }

    this.hoveredStageId = nearestHoverId;

    for (let i = 0; i < this.orbitNodes.length; i++) {
      const runtime = this.orbitNodes[i];
      const isHovered = runtime.stage.id === this.hoveredStageId;
      const targetHover = isHovered ? 1 : 0;
      runtime.hoverMix += (targetHover - runtime.hoverMix) * k;

      const scale = 1 + runtime.hoverMix * 0.28;
      runtime.group.scale.setScalar(scale);
      runtime.coreMat.emissiveIntensity =
        0.45 + runtime.stage.accentStrength * 0.55 + runtime.hoverMix * 0.85;
      runtime.haloMat.opacity = 0.28 + runtime.stage.accentStrength * 0.22 + runtime.hoverMix * 0.45;
      runtime.tetherMat.opacity = 0.13 + runtime.hoverMix * 0.42;

      this._projectedList[i].active = isHovered;
    }

    // Subtle ambient particle drift
    const pAttr = this.particles.geometry.attributes.position as THREE.BufferAttribute;
    const pArr = pAttr.array as Float32Array;
    for (let i = 0; i < this.particleCount; i++) {
      const a = this.particleAngles[i] + t * 0.045;
      const r = this.particleRadii[i];
      const y = this.particleHeights[i] + Math.sin(t * 0.5 + this.particlePhases[i]) * 0.08;
      pArr[i * 3] = Math.cos(a) * r;
      pArr[i * 3 + 1] = y;
      pArr[i * 3 + 2] = Math.sin(a) * r;
    }
    pAttr.needsUpdate = true;

    this.callbacks.onProjectStages?.(this._projectedList);
  }

  private renderOnce(): void {
    if (this.isDisposed) return;
    this.renderer.render(this.scene, this.camera);
  }

  private requestRender(): void {
    if (this.isDisposed) return;
    if (this.renderBusy) {
      this.renderDirty = true;
      return;
    }
    this.renderBusy = true;
    this.frameId = requestAnimationFrame(() => {
      if (this.isDisposed) return;
      this.renderDirty = false;
      this.applySceneTransforms(this.simTime, 0);
      this.renderOnce();
      const done = () => {
        this.renderBusy = false;
        if (this.renderDirty && !this.isDisposed) {
          this.requestRender();
        }
      };
      if (this.isSoftwareGl) {
        this.afterDraw(done);
      } else {
        done();
      }
    });
  }

  private afterDraw(cb: () => void): void {
    const gl = this.renderer.getContext() as WebGL2RenderingContext;
    if (!gl || typeof gl.fenceSync !== 'function') {
      this.frameId = window.setTimeout(cb, 80);
      return;
    }
    const sync = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
    gl.flush();
    const poll = () => {
      if (this.isDisposed) {
        if (sync) gl.deleteSync(sync);
        return;
      }
      const state = sync ? gl.getSyncParameter(sync, gl.SYNC_STATUS) : gl.SIGNALED;
      if (state === gl.UNSIGNALED) {
        this.frameId = window.setTimeout(poll, 5);
      } else {
        if (sync) gl.deleteSync(sync);
        this.frameId = window.setTimeout(cb, 80);
      }
    };
    this.frameId = window.setTimeout(poll, 5);
  }

  private tick = (): void => {
    if (this.isDisposed || this.reducedMotion || this.isHidden) return;
    const dt = Math.min(0.05, this.clock.getDelta());
    this.simTime += dt;
    this.applySceneTransforms(this.simTime, dt);
    this.renderOnce();

    if (this.isSoftwareGl) {
      this.afterDraw(this.tick);
    } else {
      this.frameId = requestAnimationFrame(this.tick);
    }
  };

  private startLoop(): void {
    this.stopLoop();
    this.clock.getDelta();
    if (this.isSoftwareGl) {
      this.tick();
    } else {
      this.frameId = requestAnimationFrame(this.tick);
    }
  }

  private stopLoop(): void {
    cancelAnimationFrame(this.frameId);
    window.clearTimeout(this.frameId);
    this.frameId = 0;
  }

  public setReducedMotion(value: boolean): void {
    if (this.reducedMotion === value) return;
    this.reducedMotion = value;
    if (value) {
      this.stopLoop();
      this.simTime = 0;
      this.applySceneTransforms(0, 0);
      this.requestRender();
    } else if (!this.isHidden) {
      this.startLoop();
    }
  }

  private onPointerMove = (e: PointerEvent): void => {
    const rect = this.container.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    this.pointerNdcX = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdcY = -(((e.clientY - rect.top) / rect.height) * 2 - 1);
    this.pointerInside = true;
    if (this.reducedMotion) this.requestRender();
  };

  private onPointerLeave = (): void => {
    this.pointerInside = false;
    this.hoveredStageId = null;
    if (this.reducedMotion) this.requestRender();
  };

  private onVisibilityChange = (): void => {
    this.isHidden = document.hidden;
    if (this.isHidden) {
      this.stopLoop();
    } else if (!this.reducedMotion) {
      this.startLoop();
    }
  };

  private onContextLost = (e: Event): void => {
    e.preventDefault();
    this.stopLoop();
    this.callbacks.onContextLost?.();
  };

  private handleResize(): void {
    if (this.isDisposed) return;
    const nextW = Math.max(240, this.container.clientWidth || this.width);
    const nextH = Math.max(240, this.container.clientHeight || this.height);
    if (nextW === this.width && nextH === this.height) return;

    this.width = nextW;
    this.height = nextH;
    this.renderer.setSize(nextW, nextH);
    this.updateCameraFraming();
    if (this.reducedMotion) {
      this.requestRender();
    }
  }

  private bindEvents(): void {
    this.container.addEventListener('pointermove', this.onPointerMove);
    this.container.addEventListener('pointerleave', this.onPointerLeave);
    document.addEventListener('visibilitychange', this.onVisibilityChange);
    this.renderer.domElement.addEventListener('webglcontextlost', this.onContextLost);

    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.handleResize());
      this.resizeObserver.observe(this.container);
    }
  }

  public dispose(): void {
    if (this.isDisposed) return;
    this.isDisposed = true;
    this.stopLoop();

    this.container.removeEventListener('pointermove', this.onPointerMove);
    this.container.removeEventListener('pointerleave', this.onPointerLeave);
    document.removeEventListener('visibilitychange', this.onVisibilityChange);
    this.renderer.domElement.removeEventListener('webglcontextlost', this.onContextLost);
    this.resizeObserver?.disconnect();

    for (const item of this.disposables) {
      item.dispose();
    }
    this.disposables = [];
    this.envRT.dispose();
    this.particleTexture.dispose();
    this.renderer.dispose();

    if (this.renderer.domElement.parentNode === this.container) {
      this.container.removeChild(this.renderer.domElement);
    }
  }
}
