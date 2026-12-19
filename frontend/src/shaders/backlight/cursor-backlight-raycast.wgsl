struct Config {
  tri_a_b: vec4f,
  tri_c_target: vec4f,
  size_steps: vec4f,
  params: vec4f,
  target_info: vec4f,
};

@group(0) @binding(0) var<uniform> cfg: Config;
@group(0) @binding(1) var light_sources_tex: texture_2d<f32>;

struct VSOut { @builtin(position) pos: vec4f };
struct Interval { start: f32, length: f32, valid: bool };
struct TraceHit { rgb: vec3f, distance: f32, hit: bool };

const MAX_RAYS: u32 = 24u;
const JITTER_AMPLITUDE: f32 = 0.7;
const PI: f32 = 3.141592653589793;
const EPSILON: f32 = 1e-5;

@vertex fn vs_main(@builtin(vertex_index) vi: u32) -> VSOut {
  var p = array<vec2f, 3>(vec2f(-1.0, -3.0), vec2f(-1.0, 1.0), vec2f(3.0, 1.0));
  var out: VSOut;
  out.pos = vec4f(p[vi], 0.0, 1.0);
  return out;
}

fn tri_a() -> vec2f { return cfg.tri_a_b.xy; }
fn tri_b() -> vec2f { return cfg.tri_a_b.zw; }
fn tri_c() -> vec2f { return cfg.tri_c_target.xy; }

fn cross2(a: vec2f, b: vec2f) -> f32 {
  return a.x * b.y - a.y * b.x;
}

fn wrap_pi(angle: f32) -> f32 {
  return atan2(sin(angle), cos(angle));
}

fn triangle_signed_area(a: vec2f, b: vec2f, c: vec2f) -> f32 {
  return cross2(b - a, c - a);
}

fn point_in_triangle(p: vec2f, a: vec2f, b: vec2f, c: vec2f) -> bool {
  let area = triangle_signed_area(a, b, c);
  if (abs(area) <= EPSILON) {
    return false;
  }
  let inv_area = 1.0 / area;
  let u = cross2(b - p, c - p) * inv_area;
  let v = cross2(c - p, a - p) * inv_area;
  let w = 1.0 - u - v;
  return u >= -EPSILON && v >= -EPSILON && w >= -EPSILON;
}

fn segment_distance(p: vec2f, a: vec2f, b: vec2f) -> f32 {
  let e = b - a;
  let v = p - a;
  let h = clamp(dot(v, e) / max(dot(e, e), EPSILON), 0.0, 1.0);
  return length(v - e * h);
}

fn triangle_edge_distance(p: vec2f, a: vec2f, b: vec2f, c: vec2f) -> f32 {
  return min(
    segment_distance(p, a, b),
    min(segment_distance(p, b, c), segment_distance(p, c, a)),
  );
}

// Backlight adaptation: outside the emitter prism, sweep the triangle's angular arc;
// inside or right on the emitter core, sweep all 360 degrees so the cursor center stays
// softly illuminated rather than carving out an opaque black triangle.
fn angular_interval(p: vec2f, a: vec2f, b: vec2f, c: vec2f) -> Interval {
  if (abs(triangle_signed_area(a, b, c)) <= EPSILON) {
    return Interval(0.0, 0.0, false);
  }
  if (point_in_triangle(p, a, b, c) || triangle_edge_distance(p, a, b, c) <= cfg.size_steps.w) {
    return Interval(0.0, 2.0 * PI, true);
  }

  let center = (a + b + c) / 3.0;
  let center_angle = atan2(center.y - p.y, center.x - p.x);
  let ra = wrap_pi(atan2(a.y - p.y, a.x - p.x) - center_angle);
  let rb = wrap_pi(atan2(b.y - p.y, b.x - p.x) - center_angle);
  let rc = wrap_pi(atan2(c.y - p.y, c.x - p.x) - center_angle);
  let min_rel = min(ra, min(rb, rc));
  let max_rel = max(ra, max(rb, rc));
  let length = max_rel - min_rel;
  if (!(length > EPSILON) || length >= PI) {
    return Interval(0.0, 2.0 * PI, true);
  }
  return Interval(wrap_pi(center_angle + min_rel), length, true);
}

fn ign(p: vec2f) -> f32 {
  return fract(52.9829189 * fract(dot(p, vec2f(0.06711056, 0.00583715))));
}

fn load_light_source(sample_pos: vec2f) -> vec4f {
  let dims = textureDimensions(light_sources_tex);
  let inside =
    sample_pos.x >= 0.0 && sample_pos.x < f32(dims.x) &&
    sample_pos.y >= 0.0 && sample_pos.y < f32(dims.y);
  if (!inside) {
    return vec4f(0.0, 0.0, 0.0, 1000.0);
  }
  let px = clamp(vec2i(floor(sample_pos)), vec2i(0), vec2i(dims) - vec2i(1));
  return textureLoad(light_sources_tex, px, 0);
}

struct EdgePrecomp { e: vec2f, diff: vec2f, cross_diff_e: f32 };

fn precompute_edge(origin: vec2f, p: vec2f, q: vec2f) -> EdgePrecomp {
  let e = q - p;
  let diff = p - origin;
  return EdgePrecomp(e, diff, cross2(diff, e));
}

fn ray_segment_t(dir: vec2f, pre: EdgePrecomp) -> f32 {
  let denom = cross2(dir, pre.e);
  if (abs(denom) < EPSILON) { return -1.0; }
  let inv = 1.0 / denom;
  let t = pre.cross_diff_e * inv;
  let u = cross2(pre.diff, dir) * inv;
  if (t < cfg.size_steps.z || u < 0.0 || u > 1.0) { return -1.0; }
  return t;
}

fn trace_light_source(origin: vec2f, dir: vec2f, pre_ab: EdgePrecomp, pre_bc: EdgePrecomp, pre_ca: EdgePrecomp) -> TraceHit {
  var t = 1e30;
  let t0 = ray_segment_t(dir, pre_ab);
  let t1 = ray_segment_t(dir, pre_bc);
  let t2 = ray_segment_t(dir, pre_ca);
  if (t0 >= 0.0) { t = min(t, t0); }
  if (t1 >= 0.0) { t = min(t, t1); }
  if (t2 >= 0.0) { t = min(t, t2); }
  if (t > 1e29) { return TraceHit(vec3f(0.0), 0.0, false); }

  let source = load_light_source(origin + dir * t);
  let source_active = max(max(source.r, source.g), source.b) > cfg.params.w;
  if (source_active) {
    return TraceHit(source.rgb, t, true);
  }
  return TraceHit(vec3f(0.0), 0.0, false);
}

@fragment fn fs_main(in: VSOut) -> @location(0) vec4f {
  let target_scale = max(cfg.target_info.x, 1e-4);
  let pixel_sim = in.pos.xy / target_scale;
  let a = tri_a();
  let b = tri_b();
  let c = tri_c();
  let interval = angular_interval(pixel_sim, a, b, c);
  if (!interval.valid) {
    return vec4f(0.0, 0.0, 0.0, 1.0);
  }

  let jitter = (ign(in.pos.xy) - 0.5) * JITTER_AMPLITUDE;
  let inv_rays = 1.0 / f32(MAX_RAYS);
  let step_angle = interval.length * inv_rays;
  let start_angle = interval.start + interval.length * (0.5 + jitter) * inv_rays;
  let step_c = cos(step_angle);
  let step_s = sin(step_angle);
  var dir = vec2f(cos(start_angle), sin(start_angle));
  let pre_ab = precompute_edge(pixel_sim, a, b);
  let pre_bc = precompute_edge(pixel_sim, b, c);
  let pre_ca = precompute_edge(pixel_sim, c, a);
  var sum = vec3f(0.0);
  let soft_floor_px = max(cfg.target_info.z, 14.0);
  for (var i = 0u; i < MAX_RAYS; i = i + 1u) {
    let hit = trace_light_source(pixel_sim, dir, pre_ab, pre_bc, pre_ca);
    if (hit.hit) {
      let falloff_dist = max(hit.distance * cfg.target_info.y, soft_floor_px);
      let distance_weight =
        pow(falloff_dist, -cfg.params.y) * exp(-cfg.params.x * hit.distance);
      sum += hit.rgb * distance_weight;
    }
    dir = vec2f(dir.x * step_c - dir.y * step_s, dir.x * step_s + dir.y * step_c);
  }

  let radiance = (sum / f32(MAX_RAYS)) * cfg.params.z;
  return vec4f(radiance, 1.0);
}
