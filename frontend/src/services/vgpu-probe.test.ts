import test from "node:test";
import assert from "node:assert/strict";
import { isSoftwareGlRenderer, probeWebGpuAdapter, resetWebGpuProbeForTests } from "./vgpu-probe";

test("isSoftwareGlRenderer flags SwiftShader and Mesa software rasterizers", () => {
  assert.equal(
    isSoftwareGlRenderer("ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)"),
    true,
  );
  assert.equal(isSoftwareGlRenderer("llvmpipe (LLVM 15.0.6, 256 bits)"), true);
  assert.equal(isSoftwareGlRenderer("ANGLE (Apple, ANGLE Metal Renderer: Apple M3 Max, Unspecified Version)"), false);
  assert.equal(isSoftwareGlRenderer("ANGLE (NVIDIA, NVIDIA GeForce RTX 4080 Direct3D11 vs_5_0 ps_5_0)"), false);
  assert.equal(isSoftwareGlRenderer(""), false);
});

test("probeWebGpuAdapter safely returns false in Node without navigator.gpu", async () => {
  resetWebGpuProbeForTests();
  const available = await probeWebGpuAdapter(50);
  assert.equal(available, false);
});
