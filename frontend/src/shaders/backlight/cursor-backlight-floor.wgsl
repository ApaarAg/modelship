import { col3v, oklab_to_rgb, tonemap, value_remap_clamp } from "../../../triangle-led-front/shaders/color-utils.wgsl";
import { sdf_triangle_vertices } from "../../../triangle-led-front/shaders/geometry.wgsl";
import { near_falloff, far_falloff } from "../../../triangle-led-front/shaders/floor-falloff.wgsl";

struct Config {
  screen: vec4f,
  light_sources: vec4f, // (simW, simH, cursorStrength, clickPrism)
  triangle: vec4f,      // (cursorCenterX, cursorCenterY, circumradiusY, halfSideX)
  radiance_fit: vec4f,
  sim_transform: vec4f,
};
@group(0) @binding(0) var<uniform> cfg: Config;
@group(0) @binding(1) var radiance_tex: texture_2d<f32>;
@group(0) @binding(2) var light_sources_tex: texture_2d<f32>;
@group(0) @binding(4) var floor_noise_tex: texture_2d<f32>;

struct VSOut { @builtin(position) pos: vec4f };
const FLOOR_NOISE_SIZE: i32 = 500;

@vertex fn vs_main(@builtin(vertex_index) vi: u32) -> VSOut {
  var p = array<vec2f, 3>(vec2f(-1.0, -3.0), vec2f(-1.0, 1.0), vec2f(3.0, 1.0));
  var out: VSOut;
  out.pos = vec4f(p[vi], 0.0, 1.0);
  return out;
}

fn wrapNoiseCoord(v: i32) -> i32 {
  return ((v % FLOOR_NOISE_SIZE) + FLOOR_NOISE_SIZE) % FLOOR_NOISE_SIZE;
}

const FLOOR_NOISE_DENSITY: f32 = 2.0;
const DARK_FLOOR_GRAIN_DPR1_SCALE: f32 = 0.5;

fn sample_floor_noise(p: vec2f) -> f32 {
  let css_px = p / max(cfg.screen.w, 1e-4);
  let noise_px = vec2i(floor(css_px * FLOOR_NOISE_DENSITY));
  let noise_uv = vec2i(wrapNoiseCoord(noise_px.x), wrapNoiseCoord(noise_px.y));
  return textureLoad(floor_noise_tex, noise_uv, 0).r;
}

fn hash12(p: vec2f) -> f32 {
  var p3 = fract(vec3f(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

fn hash12b(p: vec2f) -> f32 {
  var p3 = fract(vec3f(p.xyx) * 0.1531);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

fn bg(p: vec2f) -> vec3f {
  let floor_noise = sample_floor_noise(p);
  let grain_intensity = select(1.0, DARK_FLOOR_GRAIN_DPR1_SCALE, cfg.screen.w < 1.5);
  let floor_brightness = mix(1.0, 0.5, floor_noise * grain_intensity);
  return vec3f(floor_brightness);
}

const LUMA = vec3f(0.2126, 0.7152, 0.0722);

struct TriangleCorners { top: vec2f, left: vec2f, right: vec2f };

fn triangle_corners() -> TriangleCorners {
  let top = vec2f(cfg.triangle.x, cfg.triangle.y - cfg.triangle.z);
  let left = vec2f(cfg.triangle.x - cfg.triangle.w, cfg.triangle.y + cfg.triangle.z * 0.5);
  let right = vec2f(cfg.triangle.x + cfg.triangle.w, cfg.triangle.y + cfg.triangle.z * 0.5);
  return TriangleCorners(top, left, right);
}

fn sample_light_sources(pixel_screen: vec2f) -> vec4f {
  let sim_px = (pixel_screen - cfg.sim_transform.xy) / cfg.sim_transform.z;
  let px = clamp(vec2i(floor(sim_px)), vec2i(0), vec2i(cfg.light_sources.xy) - vec2i(1));
  let inside_sim =
    sim_px.x >= 0.0 && sim_px.x < cfg.light_sources.x &&
    sim_px.y >= 0.0 && sim_px.y < cfg.light_sources.y;
  var light_sources = textureLoad(light_sources_tex, px, 0);
  if (!inside_sim) {
    light_sources = vec4f(0.0, 0.0, 0.0, 1.0);
  }
  return light_sources;
}

const UPSAMPLE_B: f32 = 1.0;
const UPSAMPLE_C: f32 = 0.0;

fn bc_spline_weight(x: f32) -> f32 {
  let ax = abs(x);
  let b = UPSAMPLE_B;
  let c = UPSAMPLE_C;
  if (ax < 1.0) {
    return ((12.0 - 9.0 * b - 6.0 * c) * ax * ax * ax
      + (-18.0 + 12.0 * b + 6.0 * c) * ax * ax
      + (6.0 - 2.0 * b)) / 6.0;
  }
  if (ax < 2.0) {
    return ((-b - 6.0 * c) * ax * ax * ax
      + (6.0 * b + 30.0 * c) * ax * ax
      + (-12.0 * b - 48.0 * c) * ax
      + (8.0 * b + 24.0 * c)) / 6.0;
  }
  return 0.0;
}

fn sample_radiance_cubic(uv: vec2f) -> vec3f {
  let dims_u = textureDimensions(radiance_tex);
  let dims = vec2f(dims_u);
  let texel = clamp(uv, vec2f(0.0), vec2f(1.0)) * dims - vec2f(0.5);
  let base = floor(texel);
  let f = texel - base;
  var sum = vec3f(0.0);
  var weight_sum = 0.0;
  for (var y: i32 = -1; y <= 2; y = y + 1) {
    let wy = bc_spline_weight(f.y - f32(y));
    for (var x: i32 = -1; x <= 2; x = x + 1) {
      let wx = bc_spline_weight(f.x - f32(x));
      let w = wx * wy;
      let tap = clamp(vec2i(base) + vec2i(x, y), vec2i(0), vec2i(dims_u) - vec2i(1));
      sum += textureLoad(radiance_tex, tap, 0).rgb * w;
      weight_sum += w;
    }
  }
  return max(sum / max(weight_sum, 1e-5), vec3f(0.0));
}

fn sample_radiance_at(pixel_screen: vec2f) -> vec3f {
  let fitted_uv = (pixel_screen - cfg.radiance_fit.xy) / cfg.radiance_fit.zw;
  let inside_fit =
    fitted_uv.x >= 0.0 && fitted_uv.x <= 1.0 &&
    fitted_uv.y >= 0.0 && fitted_uv.y <= 1.0;
  var radiance = sample_radiance_cubic(fitted_uv);
  if (!inside_fit) {
    radiance = vec3f(0.0);
  }
  return radiance;
}

fn sample_radiance(pixel_screen: vec2f, triangle_sdf: f32) -> vec3f {
  let base = sample_radiance_at(pixel_screen);
  let light_intensity = dot(base, LUMA);
  var offset_scale = value_remap_clamp(light_intensity, 0.2, 0.1, 0.0, 1.0);
  offset_scale *= value_remap_clamp(max(triangle_sdf, 0.0), 0.0, max(cfg.triangle.z * 0.9, 1.0), 0.0, 1.0);

  if (offset_scale <= 0.0) {
    return base;
  }

  let noise = hash12b(pixel_screen);
  let angle = hash12(pixel_screen) * 6.2831853;
  let dir = vec2f(cos(angle), sin(angle));
  let offset = dir * offset_scale * 16.0 * cfg.sim_transform.w;
  let jittered = sample_radiance_at(pixel_screen + offset);
  return mix(base, jittered, noise);
}

fn compose_floor(
  base_colour: vec3f,
  radiance: vec3f,
  light_sources: vec4f,
  surface: f32,
  brightness_factor: f32,
) -> vec3f {
  var colour = max(base_colour, vec3f(0.0));
  colour *= radiance;
  // Blend softly without hard emitter strokes since this layer sits behind Console cards.
  colour = mix(colour, light_sources.rgb * 0.42, surface * 0.35);
  let sat = 1.0 + brightness_factor;
  let luma = dot(colour, LUMA);
  colour = max(mix(vec3f(luma), colour, sat), vec3f(0.0));
  colour *= brightness_factor;
  return colour;
}

fn edge_fade(pixel_screen: vec2f) -> f32 {
  let w = max(0.16 * cfg.screen.y, 1.0);
  let d = min(pixel_screen.y, cfg.screen.y - pixel_screen.y);
  let t = clamp(d / w, 0.0, 1.0);
  return sqrt(t);
}

@fragment fn fs_main(in: VSOut) -> @location(0) vec4f {
  let pixel_screen = in.pos.xy;
  let uv = pixel_screen / cfg.screen.xy;
  let pixel = uv * cfg.screen.xy - cfg.screen.xy * 0.5;
  let tri = triangle_corners();
  let triangle_sdf = sdf_triangle_vertices(pixel_screen, tri.top, tri.left, tri.right);

  let light_sources = sample_light_sources(pixel_screen);
  let radiance = sample_radiance(pixel_screen, triangle_sdf);

  let surface = smoothstep(
    4.0,
    4.02,
    max(max(light_sources.r, light_sources.g), light_sources.b),
  );
  let floor_rgb = bg(pixel);
  var base_rgb = floor_rgb;
  if (surface > 0.0) {
    base_rgb = oklab_to_rgb(mix(col3v(floor_rgb), col3v(light_sources.rgb), surface * 0.35));
  }

  let fade_inner = 0.0;
  let near_light = dot(radiance, LUMA);
  let near = near_falloff(
    max(triangle_sdf, 0.0),
    near_light,
    fade_inner,
    max(cfg.triangle.z, 1.0),
    vec4f(0.12, 0.72, 1.6, 4.8),
    2.4,
    1.0,
  );
  let far = far_falloff(
    near_light,
    vec4f(0.85, 2.0, 0.0, 5.2),
    0.42,
    1.0,
  );
  let screen_blend = 1.0 - (1.0 - min(near, 1.0)) * (1.0 - min(far, 1.0));
  let overflow = max(near - 1.0, 0.0) + max(far - 1.0, 0.0);
  let brightness_factor = screen_blend + overflow;

  // Soft direct radial core around cursor center so the light source feels continuous behind UI panels
  let cursor_dist = length(pixel_screen - cfg.triangle.xy);
  let core_radius = max(cfg.screen.y * 0.34, 220.0);
  let core_falloff = pow(clamp(1.0 - cursor_dist / core_radius, 0.0, 1.0), 2.15);

  var colour = compose_floor(
    base_rgb,
    radiance + vec3f(core_falloff * 0.65),
    light_sources,
    surface,
    brightness_factor + core_falloff * 0.55,
  );

  let cursor_strength = clamp(cfg.light_sources.z, 0.0, 1.25);
  var final_colour = tonemap(colour * 0.19 * cursor_strength);
  final_colour = final_colour * edge_fade(pixel_screen);

  // Anodized dark charcoal base (#141414 -> linear ~0.078) underneath the backlit radiance
  let base_charcoal = vec3f(0.078) * mix(0.92, 1.04, floor_rgb.r);
  let out_colour = clamp(base_charcoal + final_colour * 0.62, vec3f(0.0), vec3f(1.0));

  return vec4f(out_colour, 1.0);
}
