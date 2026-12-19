struct TransitionParams {
  progress: f32,
  direction: f32,
  time: f32,
  intensity: f32,
  texel: vec2f,
}

@group(0) @binding(0) var<uniform> params: TransitionParams;

fn hash12(p: vec2f) -> f32 {
  let p3 = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  let shifted = p3 + dot(p3, vec3f(p3.y + 33.33, p3.z + 33.33, p3.x + 33.33));
  return fract((shifted.x + shifted.y) * shifted.z);
}

@fragment
fn fs_main(@location(0) uv: vec2f) -> @location(0) vec4f {
  let p = clamp(params.progress, 0.0, 1.0);
  // Smooth bell envelope: 0 at start/end, 1 at midpoint
  let envelope = sin(p * 3.14159265) * params.intensity;

  if (envelope <= 0.001) {
    return vec4f(0.0, 0.0, 0.0, 0.0);
  }

  // Sweeping optical aperture along vertical + subtle diagonal axis
  let axis = mix(uv.y, 1.0 - uv.y, step(0.0, -params.direction)) * 0.86 + uv.x * 0.14;
  let sweepPos = mix(-0.18, 1.18, p);
  let dist = abs(axis - sweepPos);

  // Crisp optical edge + soft trailing glass veil
  let edgeLine = exp(-pow(dist / 0.012, 2.0));
  let haloVeil = exp(-pow(dist / 0.16, 2.0));

  // Fine architectural pixel grid revealed strictly inside the sweep envelope
  let safeTexel = max(params.texel, vec2f(0.0005, 0.0005));
  let pixelCoord = uv / safeTexel;
  let gridCell = abs(fract(pixelCoord / 64.0) - 0.5);
  let gridLine = max(
    smoothstep(0.475, 0.5, gridCell.x),
    smoothstep(0.475, 0.5, gridCell.y)
  );

  // Subtle monochrome dither grain
  let grain = (hash12(pixelCoord + vec2f(params.time * 13.0, params.time * 7.0)) - 0.5) * 0.018;

  let baseAlpha = clamp(
    envelope * (haloVeil * 0.065 + edgeLine * 0.15 + gridLine * haloVeil * 0.085) + grain * envelope * haloVeil,
    0.0,
    0.26
  );

  // Monochrome silver-white specular light (premultiplied RGBA)
  let lum = 0.86 + 0.14 * edgeLine;
  let rgb = vec3f(lum, lum, lum) * baseAlpha;
  return vec4f(rgb, baseAlpha);
}
