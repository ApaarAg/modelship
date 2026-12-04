import * as THREE from 'three';

export interface GlassShaderUniforms {
  uCursorWorld: { value: THREE.Vector3 };
  uCursorActive: { value: number };
  uHoverBoost: { value: number };
  uGlowColor: { value: THREE.Color };
}

export interface SmokedGlassMaterialHandle {
  material: THREE.MeshPhysicalMaterial;
  uniforms: GlassShaderUniforms;
  dispose: () => void;
}

/**
 * Generates a subtle procedural architectural smoked-glass micro-roughness map.
 */
export function createGlassMicroTexture(): THREE.CanvasTexture {
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    ctx.fillStyle = '#808080';
    ctx.fillRect(0, 0, size, size);

    // Subtle directional micro-brush + fine optical grain
    for (let y = 0; y < size; y += 2) {
      const alpha = 0.03 + (Math.sin(y * 0.19) * 0.5 + 0.5) * 0.035;
      ctx.fillStyle = `rgba(255, 255, 255, ${alpha.toFixed(3)})`;
      ctx.fillRect(0, y, size, 1);
    }

    const img = ctx.getImageData(0, 0, size, size);
    const data = img.data;
    let seed = 1337;
    for (let i = 0; i < data.length; i += 4) {
      seed = (seed * 16807) % 2147483647;
      const n = ((seed & 255) / 255 - 0.5) * 14;
      const val = Math.max(96, Math.min(168, 128 + n));
      data[i] = val;
      data[i + 1] = val;
      data[i + 2] = val;
    }
    ctx.putImageData(img, 0, 0);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(3, 3);
  return tex;
}

/**
 * Creates a physical smoked-glass material with onBeforeCompile cursor glow (#24C8F4)
 * and subtle grazing-angle violet/cyan iridescence.
 */
export function createSmokedGlassMaterial(
  microTexture: THREE.Texture,
  options?: { isNav?: boolean }
): SmokedGlassMaterialHandle {
  const uniforms: GlassShaderUniforms = {
    uCursorWorld: { value: new THREE.Vector3(0, 0, 10) },
    uCursorActive: { value: 0 },
    uHoverBoost: { value: 0 },
    uGlowColor: { value: new THREE.Color(0x24c8f4) },
  };

  const material = new THREE.MeshPhysicalMaterial({
    color: new THREE.Color(options?.isNav ? 0x171e29 : 0x151b25),
    roughness: options?.isNav ? 0.28 : 0.31,
    roughnessMap: microTexture,
    metalness: 0.12,
    clearcoat: 0.85,
    clearcoatRoughness: 0.1,
    iridescence: options?.isNav ? 0.42 : 0.48,
    iridescenceIOR: 1.38,
    iridescenceThicknessRange: [150, 480],
    sheen: 0.28,
    sheenColor: new THREE.Color(0x6d5efc),
    sheenRoughness: 0.45,
    envMapIntensity: options?.isNav ? 0.72 : 0.65,
    transparent: true,
    opacity: options?.isNav ? 0.92 : 0.94,
  });

  material.onBeforeCompile = (shader) => {
    shader.uniforms.uCursorWorld = uniforms.uCursorWorld;
    shader.uniforms.uCursorActive = uniforms.uCursorActive;
    shader.uniforms.uHoverBoost = uniforms.uHoverBoost;
    shader.uniforms.uGlowColor = uniforms.uGlowColor;

    shader.vertexShader =
      `varying vec3 vGlassWorldPos;\n` +
      shader.vertexShader.replace(
        '#include <worldpos_vertex>',
        `#include <worldpos_vertex>
        vGlassWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;`
      );

    shader.fragmentShader =
      `uniform vec3 uCursorWorld;
       uniform float uCursorActive;
       uniform float uHoverBoost;
       uniform vec3 uGlowColor;
       varying vec3 vGlassWorldPos;\n` +
      shader.fragmentShader.replace(
        '#include <emissivemap_fragment>',
        `#include <emissivemap_fragment>
        vec2 deltaXY = vGlassWorldPos.xy - uCursorWorld.xy;
        float distSq = dot(deltaXY, deltaXY);
        float zDist = abs(vGlassWorldPos.z - uCursorWorld.z);

        // Soft spread across nearby glass + concentrated cursor hotspot
        float wideGlow = exp(-distSq / (54.0 * 54.0));
        float tightGlow = exp(-distSq / (22.0 * 22.0));
        float zFade = exp(-zDist * 0.035);

        float viewDot = clamp(dot(normalize(vNormal), normalize(vViewPosition)), 0.0, 1.0);
        float fresnel = pow(1.0 - viewDot, 3.0);

        float glowStrength = uCursorActive * zFade * (wideGlow * 0.14 + tightGlow * (0.20 + 0.30 * uHoverBoost));
        float edgeCatch = fresnel * (0.10 + 0.28 * uHoverBoost + 0.35 * glowStrength);

        totalEmissiveRadiance += uGlowColor * (glowStrength + edgeCatch * 0.42);
        // Subtle cyan/violet rim whisper on bevels and grazing angles
        totalEmissiveRadiance += mix(vec3(0.14, 0.78, 0.96), vec3(0.45, 0.32, 0.92), 0.42) * fresnel * (0.06 + 0.16 * uHoverBoost);`
      );
  };

  material.customProgramCacheKey = () => (options?.isNav ? 'modelship-glass-nav-v1' : 'modelship-glass-shard-v1');

  return {
    material,
    uniforms,
    dispose: () => {
      material.dispose();
    },
  };
}
