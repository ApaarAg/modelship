const SOFTWARE_RENDERER_PATTERN =
  /swiftshader|llvmpipe|softpipe|software rasterizer|mesa offscreen/i;

export function isSoftwareGlRenderer(renderer: string | null | undefined): boolean {
  if (!renderer) return false;
  return SOFTWARE_RENDERER_PATTERN.test(renderer);
}

export function detectSoftwareWebGlEnvironment(): boolean {
  if (typeof document === "undefined") return false;
  try {
    const probeCanvas = document.createElement("canvas");
    const gl =
      (probeCanvas.getContext("webgl2", { failIfMajorPerformanceCaveat: false }) as
        | WebGLRenderingContext
        | WebGL2RenderingContext
        | null) ??
      (probeCanvas.getContext("webgl", { failIfMajorPerformanceCaveat: false }) as
        | WebGLRenderingContext
        | null);
    if (!gl) return false;
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    const renderer = ext
      ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) ?? "")
      : String(gl.getParameter(gl.RENDERER) ?? "");
    const lose = gl.getExtension("WEBGL_lose_context");
    lose?.loseContext();
    return isSoftwareGlRenderer(renderer);
  } catch {
    return false;
  }
}

let cachedProbe: Promise<boolean> | null = null;

/**
 * Probes WebGPU adapter availability at most once per browser session.
 * Skips calling `navigator.gpu.requestAdapter()` on headless/SwiftShader environments
 * where Chromium's GPU process hangs ~18.6s probing nonexistent Vulkan devices, and
 * enforces a fast timeout fallback on everything else.
 */
export function probeWebGpuAdapter(timeoutMs = 450): Promise<boolean> {
  if (cachedProbe) return cachedProbe;

  cachedProbe = (async () => {
    if (
      typeof navigator === "undefined" ||
      !("gpu" in navigator) ||
      typeof navigator.gpu?.requestAdapter !== "function"
    ) {
      return false;
    }
    if (detectSoftwareWebGlEnvironment()) {
      return false;
    }

    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const adapterPromise = navigator.gpu
        .requestAdapter({ powerPreference: "low-power" })
        .then((adapter) => Boolean(adapter))
        .catch(() => false);

      const timeoutPromise = new Promise<boolean>((resolve) => {
        timer = setTimeout(() => resolve(false), timeoutMs);
      });

      return await Promise.race([adapterPromise, timeoutPromise]);
    } catch {
      return false;
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  })();

  return cachedProbe;
}

export function resetWebGpuProbeForTests(): void {
  cachedProbe = null;
}
