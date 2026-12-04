import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import {
  computeOptimalCameraDistance,
  computePolygonCentroid,
  NAV_SLAB,
  PANEL_METRICS,
  SHARD_DEFINITIONS,
  ShardDefinition,
  ShardId,
} from '../engine/shardLayout';
import { computeQuadHomographyMatrix3d, Point2D } from '../engine/homography';
import {
  createSpringScalar,
  dampScalar,
  evaluateShatterTransform,
  SHARD_MAX_LIFT,
  SHATTER_DURATION_SEC,
  SLAB_MAX_ROTATE_X_RAD,
  SLAB_MAX_ROTATE_Y_RAD,
  SpringScalar,
  stepSpringScalar,
} from '../engine/physics';
import { createGlassEdgeRim, createNavSlabGeometry, createShardExtrudeGeometry } from './shardGeometry';
import { createGlassMicroTexture, createSmokedGlassMaterial, SmokedGlassMaterialHandle } from './glassMaterial';
import { createShardDiorama, DioramaHandle } from './shardDioramas';

export type SceneMode = 'hero' | 'shattering' | 'lifecycle' | 'reassembling';

export interface ProjectedSurfaceTransform {
  matrix3d: string;
  opacity: number;
  zIndex: number;
}

export interface FrameProjectionPayload {
  nav: ProjectedSurfaceTransform | null;
  shards: Record<ShardId, ProjectedSurfaceTransform | null>;
  hoveredShardId: ShardId | null;
  mode: SceneMode;
}

interface ShardRuntime {
  def: ShardDefinition;
  centroid: { x: number; y: number };
  group: THREE.Group;
  mesh: THREE.Mesh;
  edgeRim: THREE.LineSegments;
  glass: SmokedGlassMaterialHandle;
  diorama: DioramaHandle;
  liftSpring: SpringScalar;
  rotXSpring: SpringScalar;
  rotYSpring: SpringScalar;
  hoverMix: number;
  ambientPhase: number;
  localCorners: [THREE.Vector3, THREE.Vector3, THREE.Vector3, THREE.Vector3];
}

export interface ModelShipSceneCallbacks {
  onFrame: (payload: FrameProjectionPayload) => void;
  onModeChange: (mode: SceneMode) => void;
  onHoverChange: (shardId: ShardId | null) => void;
  onContextLost?: () => void;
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
    g.addColorStop(0, 'rgba(210, 245, 255, 1)');
    g.addColorStop(0.35, 'rgba(72, 200, 244, 0.45)');
    g.addColorStop(1, 'rgba(5, 7, 11, 0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createAtmosphericHazeTexture(): THREE.CanvasTexture {
  const size = 512;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    ctx.fillStyle = '#05070b';
    ctx.fillRect(0, 0, size, size);

    const g1 = ctx.createRadialGradient(size * 0.36, size * 0.42, 0, size * 0.36, size * 0.42, size * 0.48);
    g1.addColorStop(0, 'rgba(22, 68, 108, 0.24)');
    g1.addColorStop(0.55, 'rgba(12, 27, 48, 0.12)');
    g1.addColorStop(1, 'rgba(5, 7, 11, 0)');
    ctx.fillStyle = g1;
    ctx.fillRect(0, 0, size, size);

    const g2 = ctx.createRadialGradient(size * 0.72, size * 0.62, 0, size * 0.72, size * 0.62, size * 0.42);
    g2.addColorStop(0, 'rgba(65, 42, 128, 0.14)');
    g2.addColorStop(1, 'rgba(5, 7, 11, 0)');
    ctx.fillStyle = g2;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export class ModelShipSceneController {
  private container: HTMLElement;
  private callbacks: ModelShipSceneCallbacks;
  private isSoftwareGl: boolean;
  private renderer: THREE.WebGLRenderer;
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private envRT: THREE.WebGLRenderTarget;
  private microTexture: THREE.CanvasTexture;
  private particleTexture: THREE.CanvasTexture;
  private hazeTexture: THREE.CanvasTexture;

  private rootSlabGroup: THREE.Group;
  private navGroup: THREE.Group;
  private navMesh: THREE.Mesh;
  private navEdgeRim: THREE.LineSegments;
  private navGlass: SmokedGlassMaterialHandle;
  private navLocalCorners: [THREE.Vector3, THREE.Vector3, THREE.Vector3, THREE.Vector3];

  private shards: ShardRuntime[] = [];
  private raycastTargets: THREE.Object3D[] = [];
  private raycaster = new THREE.Raycaster();
  private pointerNdc = new THREE.Vector2(0, 0);
  private pointerInside = false;
  private cursorActive = 0;
  private cursorWorldTarget = new THREE.Vector3(0, 0, 8);
  private cursorWorldCurrent = new THREE.Vector3(0, 0, 8);
  private glassPlane = new THREE.Plane(new THREE.Vector3(0, 0, 1), -6.5);

  private slabRotX = 0;
  private slabRotY = 0;
  private hoveredShardId: ShardId | null = null;

  private mode: SceneMode = 'hero';
  private shatterProgress = 0;
  private isReducedMotion = false;
  private isHidden = false;
  private isDisposed = false;
  private isTabletOrSmaller = false;

  private particles: THREE.Points;
  private particleBasePos: Float32Array;
  private connectionPackets: { mesh: THREE.Mesh; curve: THREE.QuadraticBezierCurve3; speed: number; offset: number }[] = [];
  private connectionGroup: THREE.Group;
  private hazeMesh: THREE.Mesh;

  private clock = new THREE.Clock();
  private frameId = 0;
  private resizeTimer = 0;
  private width = 1440;
  private height = 900;

  // Scratch math objects (zero GC in loop)
  private _vec3 = new THREE.Vector3();
  private _proj = new THREE.Vector3();
  private _planeNormal = new THREE.Vector3();
  private _planePoint = new THREE.Vector3();
  private _quadOut: [Point2D, Point2D, Point2D, Point2D] = [
    { x: 0, y: 0 },
    { x: 0, y: 0 },
    { x: 0, y: 0 },
    { x: 0, y: 0 },
  ];

  constructor(container: HTMLElement, callbacks: ModelShipSceneCallbacks, reducedMotion: boolean) {
    this.container = container;
    this.callbacks = callbacks;
    this.isReducedMotion = reducedMotion;
    this.isSoftwareGl = detectSoftwareWebGL();

    this.width = Math.max(320, container.clientWidth || window.innerWidth);
    this.height = Math.max(320, container.clientHeight || window.innerHeight);
    this.isTabletOrSmaller = this.width < 1024;

    this.renderer = new THREE.WebGLRenderer({
      antialias: !this.isSoftwareGl,
      powerPreference: 'high-performance',
      alpha: false,
    });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.renderer.setPixelRatio(this.isSoftwareGl ? 1 : Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(this.width, this.height);
    this.renderer.shadowMap.enabled = !this.isSoftwareGl;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.setClearColor(0x05070b, 1);

    this.renderer.domElement.style.display = 'block';
    this.renderer.domElement.style.width = '100%';
    this.renderer.domElement.style.height = '100%';
    this.container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x05070b);
    this.scene.fog = new THREE.FogExp2(0x05070b, 0.00095);

    this.camera = new THREE.PerspectiveCamera(30, this.width / this.height, 5, 2200);
    this.updateCameraFraming();

    // PMREM Studio RoomEnvironment
    const pmrem = new THREE.PMREMGenerator(this.renderer);
    const roomEnv = new RoomEnvironment();
    this.envRT = pmrem.fromScene(roomEnv, 0.04);
    this.scene.environment = this.envRT.texture;
    this.scene.environmentIntensity = 0.52;
    roomEnv.dispose();
    pmrem.dispose();

    // Lighting rig: top-left cyan-blue key, opposite violet rim, restrained cool-white fill
    const hemi = new THREE.HemisphereLight(0x9bd7ff, 0x0b1020, 0.42);
    this.scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0x7be0ff, 2.25);
    keyLight.position.set(-210, 190, 260);
    if (!this.isSoftwareGl) {
      keyLight.castShadow = true;
      keyLight.shadow.mapSize.set(1024, 1024);
      keyLight.shadow.camera.near = 60;
      keyLight.shadow.camera.far = 750;
      keyLight.shadow.camera.left = -220;
      keyLight.shadow.camera.right = 220;
      keyLight.shadow.camera.top = 170;
      keyLight.shadow.camera.bottom = -170;
      keyLight.shadow.bias = -0.0004;
      keyLight.shadow.normalBias = 0.03;
    }
    this.scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0x7c5cff, 1.45);
    rimLight.position.set(220, -140, -130);
    this.scene.add(rimLight);

    const fillLight = new THREE.DirectionalLight(0xe2e8f0, 0.85);
    fillLight.position.set(120, 90, 240);
    this.scene.add(fillLight);

    // Subtle atmospheric haze backdrop plane behind slab
    this.hazeTexture = createAtmosphericHazeTexture();
    const hazeGeo = new THREE.PlaneGeometry(980, 620);
    const hazeMat = new THREE.MeshBasicMaterial({
      map: this.hazeTexture,
      transparent: true,
      opacity: 0.9,
      depthWrite: false,
    });
    this.hazeMesh = new THREE.Mesh(hazeGeo, hazeMat);
    this.hazeMesh.position.set(0, 0, -190);
    this.scene.add(this.hazeMesh);

    // Fine drifting background particles
    this.particleTexture = createSoftParticleTexture();
    const particleCount = this.isTabletOrSmaller ? 70 : 145;
    const pPos = new Float32Array(particleCount * 3);
    this.particleBasePos = new Float32Array(particleCount * 3);
    for (let i = 0; i < particleCount; i++) {
      const x = (Math.random() - 0.5) * 520;
      const y = (Math.random() - 0.5) * 320;
      const z = -150 + Math.random() * 200;
      pPos[i * 3] = x;
      pPos[i * 3 + 1] = y;
      pPos[i * 3 + 2] = z;
      this.particleBasePos[i * 3] = x;
      this.particleBasePos[i * 3 + 1] = y;
      this.particleBasePos[i * 3 + 2] = z;
    }
    const pGeo = new THREE.BufferGeometry();
    pGeo.setAttribute('position', new THREE.BufferAttribute(pPos, 3));
    const pMat = new THREE.PointsMaterial({
      size: 2.8,
      map: this.particleTexture,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    this.particles = new THREE.Points(pGeo, pMat);
    this.scene.add(this.particles);

    // Main floating glass assembly
    this.rootSlabGroup = new THREE.Group();
    this.scene.add(this.rootSlabGroup);

    this.microTexture = createGlassMicroTexture();

    // Navigation slab
    this.navGroup = new THREE.Group();
    this.navGroup.position.set(NAV_SLAB.centerX, NAV_SLAB.centerY, 0);
    const navGeo = createNavSlabGeometry(NAV_SLAB.width, NAV_SLAB.height, NAV_SLAB.cornerRadius);
    this.navGlass = createSmokedGlassMaterial(this.microTexture, { isNav: true });
    this.navMesh = new THREE.Mesh(navGeo, this.navGlass.material);
    this.navMesh.castShadow = !this.isSoftwareGl;
    this.navMesh.receiveShadow = !this.isSoftwareGl;
    this.navGroup.add(this.navMesh);
    this.navEdgeRim = createGlassEdgeRim(navGeo);
    this.navGroup.add(this.navEdgeRim);
    this.rootSlabGroup.add(this.navGroup);

    const navFrontZ = 7.4 * 0.5 + 0.9;
    this.navLocalCorners = [
      new THREE.Vector3(-NAV_SLAB.width * 0.5, NAV_SLAB.height * 0.5, navFrontZ),
      new THREE.Vector3(NAV_SLAB.width * 0.5, NAV_SLAB.height * 0.5, navFrontZ),
      new THREE.Vector3(NAV_SLAB.width * 0.5, -NAV_SLAB.height * 0.5, navFrontZ),
      new THREE.Vector3(-NAV_SLAB.width * 0.5, -NAV_SLAB.height * 0.5, navFrontZ),
    ];

    // Five interconnected shards
    const shardFrontZ = PANEL_METRICS.shardDepth * 0.5 + PANEL_METRICS.bevelThickness;
    SHARD_DEFINITIONS.forEach((def, idx) => {
      const centroid = computePolygonCentroid(def.polygon);
      const localPoints = def.polygon.map((p) => ({ x: p.x - centroid.x, y: p.y - centroid.y }));
      const geo = createShardExtrudeGeometry(localPoints, def.cornerRadius);
      const glass = createSmokedGlassMaterial(this.microTexture);

      const group = new THREE.Group();
      group.position.set(centroid.x, centroid.y, 0);

      const mesh = new THREE.Mesh(geo, glass.material);
      mesh.userData.shardId = def.id;
      mesh.castShadow = !this.isSoftwareGl;
      mesh.receiveShadow = !this.isSoftwareGl;
      group.add(mesh);

      const edgeRim = createGlassEdgeRim(geo);
      group.add(edgeRim);

      // Attach bespoke 3D miniature diorama directly inside shard group
      const diorama = createShardDiorama(def.id);
      diorama.group.position.set(
        def.dioramaAnchor.x - centroid.x,
        def.dioramaAnchor.y - centroid.y,
        def.dioramaAnchor.z
      );
      diorama.group.scale.setScalar(def.dioramaAnchor.scale);
      group.add(diorama.group);

      this.rootSlabGroup.add(group);
      this.raycastTargets.push(mesh);

      const b = def.domBounds;
      this.shards.push({
        def,
        centroid,
        group,
        mesh,
        edgeRim,
        glass,
        diorama,
        liftSpring: createSpringScalar(0),
        rotXSpring: createSpringScalar(0),
        rotYSpring: createSpringScalar(0),
        hoverMix: 0,
        ambientPhase: idx * 1.35,
        localCorners: [
          new THREE.Vector3(b.xMin - centroid.x, b.yMax - centroid.y, shardFrontZ),
          new THREE.Vector3(b.xMax - centroid.x, b.yMax - centroid.y, shardFrontZ),
          new THREE.Vector3(b.xMax - centroid.x, b.yMin - centroid.y, shardFrontZ),
          new THREE.Vector3(b.xMin - centroid.x, b.yMin - centroid.y, shardFrontZ),
        ],
      });
    });

    // Subtle lifecycle pulses travelling across shard gaps (A -> B -> C -> E -> D)
    this.connectionGroup = new THREE.Group();
    this.rootSlabGroup.add(this.connectionGroup);
    this.buildConnectionPulses();

    if (!this.isSoftwareGl) {
      this.renderer.compile(this.scene, this.camera);
    }

    this.bindEvents();
    this.tick();
  }

  private buildConnectionPulses() {
    const pairs: [number, number][] = [
      [0, 1],
      [1, 2],
      [2, 4],
      [0, 3],
      [3, 4],
    ];
    const packetGeo = new THREE.SphereGeometry(0.65, 8, 8);
    const packetMat = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.72,
    });

    pairs.forEach(([aIdx, bIdx], i) => {
      const a = this.shards[aIdx].centroid;
      const b = this.shards[bIdx].centroid;
      const start = new THREE.Vector3(a.x, a.y, 1.5);
      const end = new THREE.Vector3(b.x, b.y, 1.5);
      const mid = start.clone().lerp(end, 0.5);
      mid.z = 7.5;
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end);
      const mesh = new THREE.Mesh(packetGeo, packetMat);
      this.connectionGroup.add(mesh);
      this.connectionPackets.push({
        mesh,
        curve,
        speed: 0.22 + (i % 3) * 0.05,
        offset: i * 0.21,
      });
    });
  }

  private updateCameraFraming() {
    this.camera.aspect = this.width / Math.max(1, this.height);
    const z = computeOptimalCameraDistance(this.width, this.height, 30);
    this.camera.position.set(0, 0, z);
    this.camera.lookAt(0, 0, 0);
    this.camera.updateProjectionMatrix();
  }

  private bindEvents() {
    window.addEventListener('pointermove', this.handlePointerMove, { passive: true });
    window.addEventListener('pointerleave', this.handlePointerLeave);
    window.addEventListener('resize', this.handleResize);
    document.addEventListener('visibilitychange', this.handleVisibilityChange);
    this.renderer.domElement.addEventListener('webglcontextlost', this.handleContextLost);
  }

  private handlePointerMove = (e: PointerEvent) => {
    if (this.isReducedMotion || this.isTabletOrSmaller) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.pointerNdc.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    this.pointerInside = true;
  };

  private handlePointerLeave = () => {
    this.pointerInside = false;
    this.setHoveredShard(null);
  };

  private handleResize = () => {
    window.clearTimeout(this.resizeTimer);
    this.resizeTimer = window.setTimeout(() => {
      if (this.isDisposed) return;
      this.width = Math.max(320, this.container.clientWidth || window.innerWidth);
      this.height = Math.max(320, this.container.clientHeight || window.innerHeight);
      this.isTabletOrSmaller = this.width < 1024;
      this.renderer.setPixelRatio(this.isSoftwareGl ? 1 : Math.min(window.devicePixelRatio || 1, 2));
      this.renderer.setSize(this.width, this.height);
      this.updateCameraFraming();
    }, 100);
  };

  private handleVisibilityChange = () => {
    this.isHidden = document.hidden;
    if (!this.isHidden && !this.isDisposed) {
      this.clock.getDelta();
    }
  };

  private handleContextLost = (e: Event) => {
    e.preventDefault();
    this.callbacks.onContextLost?.();
  };

  public setHoveredShard(id: ShardId | null) {
    if (this.hoveredShardId !== id) {
      this.hoveredShardId = id;
      this.callbacks.onHoverChange(id);
    }
  }

  public triggerShatter() {
    if (this.mode === 'lifecycle' || this.mode === 'shattering') return;
    this.setHoveredShard(null);
    this.mode = 'shattering';
    this.callbacks.onModeChange('shattering');
  }

  public triggerReassemble() {
    if (this.mode === 'hero' || this.mode === 'reassembling') return;
    this.mode = 'reassembling';
    this.callbacks.onModeChange('reassembling');
  }

  public setReducedMotion(value: boolean) {
    this.isReducedMotion = value;
  }

  private projectQuadToMatrix3d(
    objectMatrixWorld: THREE.Matrix4,
    corners: [THREE.Vector3, THREE.Vector3, THREE.Vector3, THREE.Vector3],
    pxWidth: number,
    pxHeight: number,
    opacity: number
  ): ProjectedSurfaceTransform | null {
    if (opacity <= 0.01) return null;

    let sumZ = 0;
    for (let i = 0; i < 4; i++) {
      this._vec3.copy(corners[i]).applyMatrix4(objectMatrixWorld);
      this._proj.copy(this._vec3).project(this.camera);
      if (this._proj.z > 1.05 || this._proj.z < -1.05) {
        return null;
      }
      sumZ += this._vec3.z;
      this._quadOut[i].x = ((this._proj.x + 1) * 0.5) * this.width;
      this._quadOut[i].y = ((-this._proj.y + 1) * 0.5) * this.height;
    }

    const matrix3d = computeQuadHomographyMatrix3d(pxWidth, pxHeight, this._quadOut);
    if (!matrix3d) return null;

    return {
      matrix3d,
      opacity,
      zIndex: Math.round(500 + sumZ * 2),
    };
  }

  private tick = () => {
    if (this.isDisposed) return;

    const rawDelta = this.clock.getDelta();
    const wallDt = Math.min(rawDelta || 0.016, 0.25);
    const dt = Math.min(wallDt, 0.05);
    const elapsed = this.clock.elapsedTime;

    if (!this.isHidden) {
      this.stepSimulation(dt, wallDt, elapsed);
      this.renderer.render(this.scene, this.camera);
      this.emitProjections();
    }

    if (this.isSoftwareGl) {
      this.afterDraw(this.tick);
    } else {
      this.frameId = requestAnimationFrame(this.tick);
    }
  };

  private afterDraw(cb: () => void) {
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

  private stepSimulation(dt: number, wallDt: number, elapsed: number) {
    // 1. Update shatter / reassembly progression using wall-clock time so 0.92s holds on low-FPS software GL
    if (this.mode === 'shattering') {
      this.shatterProgress = Math.min(1, this.shatterProgress + wallDt / SHATTER_DURATION_SEC);
      if (this.shatterProgress >= 1) {
        this.mode = 'lifecycle';
        this.callbacks.onModeChange('lifecycle');
      }
    } else if (this.mode === 'reassembling') {
      this.shatterProgress = Math.max(0, this.shatterProgress - wallDt / SHATTER_DURATION_SEC);
      if (this.shatterProgress <= 0) {
        this.mode = 'hero';
        this.callbacks.onModeChange('hero');
      }
    }

    // 2. Global interface tilt & subtle camera parallax
    const canTilt = this.mode === 'hero' && !this.isReducedMotion && !this.isTabletOrSmaller && this.pointerInside;
    const targetRotY = canTilt ? this.pointerNdc.x * SLAB_MAX_ROTATE_Y_RAD : 0;
    const targetRotX = canTilt ? -this.pointerNdc.y * SLAB_MAX_ROTATE_X_RAD : 0;
    this.slabRotY = dampScalar(this.slabRotY, targetRotY, 10.5, dt);
    this.slabRotX = dampScalar(this.slabRotX, targetRotX, 10.5, dt);
    this.rootSlabGroup.rotation.set(this.slabRotX, this.slabRotY, 0);

    // Subtle camera response to pointer
    const baseCamZ = computeOptimalCameraDistance(this.width, this.height, 30);
    const camTargetX = canTilt ? this.pointerNdc.x * 8 : 0;
    const camTargetY = canTilt ? this.pointerNdc.y * 5 : 0;
    this.camera.position.x = dampScalar(this.camera.position.x, camTargetX, 6.5, dt);
    this.camera.position.y = dampScalar(this.camera.position.y, camTargetY, 6.5, dt);
    this.camera.position.z = baseCamZ;
    this.camera.lookAt(0, 0, 0);

    // 3. Raycast shards & cursor glow plane intersection (only in hero mode on desktop)
    let rayHitShard: ShardId | null = null;
    if (this.mode === 'hero' && this.pointerInside && !this.isReducedMotion && !this.isTabletOrSmaller) {
      this.raycaster.setFromCamera(this.pointerNdc, this.camera);
      const hits = this.raycaster.intersectObjects(this.raycastTargets, false);
      if (hits.length > 0) {
        rayHitShard = (hits[0].object.userData.shardId as ShardId) || null;
        this.cursorWorldTarget.copy(hits[0].point);
      } else {
        this._planeNormal.set(0, 0, 1).applyEuler(this.rootSlabGroup.rotation);
        this._planePoint.set(0, 0, 6.5).applyEuler(this.rootSlabGroup.rotation);
        this.glassPlane.setFromNormalAndCoplanarPoint(this._planeNormal, this._planePoint);
        if (this.raycaster.ray.intersectPlane(this.glassPlane, this._vec3)) {
          this.cursorWorldTarget.copy(this._vec3);
        }
      }
      this.setHoveredShard(rayHitShard);
      this.cursorActive = dampScalar(this.cursorActive, 1, 9, dt);
    } else {
      this.cursorActive = dampScalar(this.cursorActive, 0, 7, dt);
    }
    this.cursorWorldCurrent.lerp(this.cursorWorldTarget, 1 - Math.exp(-14 * dt));

    // 4. Nav slab motion (separates slightly first on shatter)
    const navShatter = evaluateShatterTransform(
      this.shatterProgress,
      0.0,
      [0, 82, 48],
      [-0.45, 0.08, -0.06]
    );
    const navHoverLift = this.mode === 'hero' && !this.isReducedMotion ? Math.sin(elapsed * 0.7) * 0.45 : 0;
    this.navGroup.visible = navShatter.opacity > 0.02;
    this.navGroup.position.set(
      NAV_SLAB.centerX + navShatter.offsetX,
      NAV_SLAB.centerY + navShatter.offsetY + navHoverLift,
      navShatter.offsetZ
    );
    this.navGroup.rotation.set(navShatter.rotX, navShatter.rotY, navShatter.rotZ);
    this.navGlass.material.opacity = 0.92 * navShatter.opacity;
    (this.navEdgeRim.material as THREE.LineBasicMaterial).opacity = 0.22 * navShatter.opacity;
    this.navGlass.uniforms.uCursorWorld.value.copy(this.cursorWorldCurrent);
    this.navGlass.uniforms.uCursorActive.value = this.cursorActive * navShatter.opacity;

    // 5. Shards: spring lift + cursor-toward tilt + ambient drift + shatter physics + dioramas
    const liftScale = this.isTabletOrSmaller ? 0.45 : 1.0;
    for (const s of this.shards) {
      const isHovered = this.mode === 'hero' && this.hoveredShardId === s.def.id;
      s.hoverMix = dampScalar(s.hoverMix, isHovered ? 1 : 0, 10, dt);

      s.liftSpring.target = isHovered ? SHARD_MAX_LIFT * liftScale : 0;
      const liftZ = stepSpringScalar(s.liftSpring, dt);

      // Tip hovered shard gently toward pointer relative to shard center
      const dx = isHovered ? this.pointerNdc.x * 0.065 : 0;
      const dy = isHovered ? -this.pointerNdc.y * 0.055 : 0;
      s.rotYSpring.target = dx;
      s.rotXSpring.target = dy;
      const tipY = stepSpringScalar(s.rotYSpring, dt);
      const tipX = stepSpringScalar(s.rotXSpring, dt);

      const ambientZ =
        this.mode === 'hero' && !this.isReducedMotion ? Math.sin(elapsed * 0.85 + s.ambientPhase) * 0.75 : 0;
      const ambientY =
        this.mode === 'hero' && !this.isReducedMotion ? Math.cos(elapsed * 0.65 + s.ambientPhase) * 0.35 : 0;

      const shatter = evaluateShatterTransform(
        this.shatterProgress,
        s.def.shatter.delay,
        s.def.shatter.velocity,
        s.def.shatter.angularVelocity
      );

      s.group.position.set(
        s.centroid.x + shatter.offsetX,
        s.centroid.y + ambientY + shatter.offsetY,
        liftZ + ambientZ + shatter.offsetZ
      );
      s.group.rotation.set(tipX + shatter.rotX, tipY + shatter.rotY, shatter.rotZ);

      // Material highlights on hover & fade on shatter
      s.glass.material.iridescence = 0.48 + s.hoverMix * 0.24;
      s.glass.material.envMapIntensity = 0.65 + s.hoverMix * 0.48;
      s.glass.material.opacity = 0.94 * shatter.opacity;
      s.glass.uniforms.uCursorWorld.value.copy(this.cursorWorldCurrent);
      s.glass.uniforms.uCursorActive.value = this.cursorActive * shatter.opacity;
      s.glass.uniforms.uHoverBoost.value = s.hoverMix;

      const rimMat = s.edgeRim.material as THREE.LineBasicMaterial;
      rimMat.opacity = (0.22 + s.hoverMix * 0.24) * shatter.opacity;
      s.group.visible = shatter.opacity > 0.02;

      s.diorama.group.visible = shatter.opacity > 0.04;
      if (!this.isReducedMotion) {
        s.diorama.update(elapsed, s.hoverMix);
      }
    }

    // 6. Connection pulses between shards (hidden during shatter/lifecycle)
    const connVis = this.shatterProgress < 0.08;
    this.connectionGroup.visible = connVis;
    if (connVis && !this.isReducedMotion) {
      for (const pkt of this.connectionPackets) {
        const t = (elapsed * pkt.speed + pkt.offset) % 1;
        pkt.curve.getPoint(t, pkt.mesh.position);
      }
    }

    // 7. Background fine particle drift
    if (!this.isReducedMotion) {
      const attr = this.particles.geometry.attributes.position as THREE.BufferAttribute;
      const arr = attr.array as Float32Array;
      for (let i = 0; i < arr.length; i += 3) {
        arr[i] = this.particleBasePos[i] + Math.sin(elapsed * 0.14 + i * 0.17) * 6;
        arr[i + 1] = this.particleBasePos[i + 1] + Math.cos(elapsed * 0.11 + i * 0.23) * 4.5;
      }
      attr.needsUpdate = true;
    }
  }

  private emitProjections() {
    this.scene.updateMatrixWorld(true);

    const navShatter = evaluateShatterTransform(this.shatterProgress, 0, [0, 82, 48], [-0.45, 0.08, -0.06]);
    const navProj =
      this.mode === 'lifecycle'
        ? null
        : this.projectQuadToMatrix3d(
            this.navGroup.matrixWorld,
            this.navLocalCorners,
            NAV_SLAB.pxWidth,
            NAV_SLAB.pxHeight,
            navShatter.opacity
          );

    const shardsOut = {} as Record<ShardId, ProjectedSurfaceTransform | null>;
    for (const s of this.shards) {
      const shatter = evaluateShatterTransform(
        this.shatterProgress,
        s.def.shatter.delay,
        s.def.shatter.velocity,
        s.def.shatter.angularVelocity
      );
      shardsOut[s.def.id] =
        this.mode === 'lifecycle'
          ? null
          : this.projectQuadToMatrix3d(
              s.group.matrixWorld,
              s.localCorners,
              s.def.domBounds.pxWidth,
              s.def.domBounds.pxHeight,
              shatter.opacity
            );
    }

    this.callbacks.onFrame({
      nav: navProj,
      shards: shardsOut,
      hoveredShardId: this.hoveredShardId,
      mode: this.mode,
    });
  }

  public dispose() {
    this.isDisposed = true;
    cancelAnimationFrame(this.frameId);
    window.clearTimeout(this.frameId);
    window.clearTimeout(this.resizeTimer);

    window.removeEventListener('pointermove', this.handlePointerMove);
    window.removeEventListener('pointerleave', this.handlePointerLeave);
    window.removeEventListener('resize', this.handleResize);
    document.removeEventListener('visibilitychange', this.handleVisibilityChange);
    this.renderer.domElement.removeEventListener('webglcontextlost', this.handleContextLost);

    this.navMesh.geometry.dispose();
    this.navGlass.dispose();
    this.navGroup.traverse((o) => {
      if ((o as THREE.LineSegments).isLineSegments) {
        const ls = o as THREE.LineSegments;
        ls.geometry.dispose();
        (ls.material as THREE.Material).dispose();
      }
    });

    for (const s of this.shards) {
      s.mesh.geometry.dispose();
      s.glass.dispose();
      s.edgeRim.geometry.dispose();
      (s.edgeRim.material as THREE.Material).dispose();
      s.diorama.dispose();
    }

    this.connectionGroup.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.geometry) m.geometry.dispose();
      if (m.material) (m.material as THREE.Material).dispose();
    });

    this.particles.geometry.dispose();
    (this.particles.material as THREE.Material).dispose();
    this.hazeMesh.geometry.dispose();
    (this.hazeMesh.material as THREE.Material).dispose();

    this.microTexture.dispose();
    this.particleTexture.dispose();
    this.hazeTexture.dispose();
    this.envRT.dispose();

    this.renderer.dispose();
    if (this.renderer.domElement.parentNode === this.container) {
      this.container.removeChild(this.renderer.domElement);
    }
  }
}
