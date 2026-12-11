"use strict";

const MAX_SAMPLES = 2_880_000;
const CHUNK_SAMPLES = 65_536;
const WORKGROUP_SIZE = 256;

self.onmessage = event => {
  const message = event.data;
  if (message?.type === "probe") {
    self.postMessage({type: "worker-ready"});
    probeGpu();
    return;
  }
  if (message?.type === "measure-cpu") measureCpu(message.samples);
  if (message?.type === "measure-gpu") measureGpu(message.samples);
};

function validSamples(samples) {
  return samples instanceof Float32Array && samples.length > 0 && samples.length <= MAX_SAMPLES;
}

async function measureCpu(samples) {
  try {
    if (!validSamples(samples)) throw new Error("Clip samples exceed the worker limit or are invalid.");
    let peak = 0;
    let sumSquares = 0;
    for (let offset = 0; offset < samples.length; offset += CHUNK_SAMPLES) {
      const end = Math.min(offset + CHUNK_SAMPLES, samples.length);
      for (let index = offset; index < end; index += 1) {
        const sample = samples[index];
        peak = Math.max(peak, Math.abs(sample));
        sumSquares += sample * sample;
      }
      self.postMessage({type: "progress", completed: end, total: samples.length});
      await new Promise(resolve => setTimeout(resolve, 0));
    }
    self.postMessage({type: "result", target: "cpu", peak, rms: Math.sqrt(sumSquares / samples.length),
      sampleCount: samples.length});
  } catch (error) {
    self.postMessage({type: "error", message: error.message});
  }
}

const shader = `
struct Params { count: u32, };
@group(0) @binding(0) var<storage, read> samples: array<f32>;
@group(0) @binding(1) var<storage, read_write> partials: array<vec2<f32>>;
@group(0) @binding(2) var<uniform> params: Params;
var<workgroup> peaks: array<f32, 256>;
var<workgroup> squares: array<f32, 256>;

@compute @workgroup_size(256)
fn main(@builtin(global_invocation_id) global_id: vec3<u32>,
        @builtin(local_invocation_id) local_id: vec3<u32>,
        @builtin(workgroup_id) group_id: vec3<u32>) {
  let index = global_id.x;
  let lane = local_id.x;
  var sample = 0.0;
  if (index < params.count) { sample = samples[index]; }
  peaks[lane] = abs(sample);
  squares[lane] = sample * sample;
  workgroupBarrier();
  var stride = 128u;
  loop {
    if (stride == 0u) { break; }
    if (lane < stride) {
      peaks[lane] = max(peaks[lane], peaks[lane + stride]);
      squares[lane] = squares[lane] + squares[lane + stride];
    }
    workgroupBarrier();
    stride = stride / 2u;
  }
  if (lane == 0u) { partials[group_id.x] = vec2<f32>(peaks[0], squares[0]); }
}
`;

function adapterEligibility(adapter) {
  const info = adapter.info || {};
  const identity = [info.vendor, info.architecture, info.device, info.description].filter(Boolean).join(" ");
  if (adapter.isFallbackAdapter === true || info.isFallbackAdapter === true)
    return {eligible: false, reason: "Simulated/fallback WebGPU adapter is not eligible for GPU offload."};
  if (/swiftshader|llvmpipe|lavapipe|software rasterizer|basic render|virtual|virtio/i.test(identity))
    return {eligible: false, reason: "Software or simulated WebGPU adapter is not eligible for GPU offload."};
  const vendor = String(info.vendor || "").trim();
  const knownVendor = /^(nvidia|amd|advanced micro devices|intel|apple|qualcomm|arm|mediatek|imagination technologies|0x(?:10de|1002|8086|106b|13b5|5143|1022))$/i.test(vendor);
  if (!knownVendor || ![info.architecture, info.device, info.description].some(value => String(value || "").trim()))
    return {eligible: false, reason: "WebGPU adapter identity is unidentified; GPU offload stays disabled."};
  return {eligible: true, identity};
}

async function probeGpu() {
  let device;
  try {
    const gpu = self.navigator?.gpu;
    if (!gpu) throw new Error("WebGPU is unavailable in this browser worker.");
    const adapter = await gpu.requestAdapter();
    if (!adapter) throw new Error("No WebGPU adapter is available.");
    const eligibility = adapterEligibility(adapter);
    if (!eligibility.eligible) throw new Error(eligibility.reason);
    device = await adapter.requestDevice();
    const check = await runGpu(device, new Float32Array([-1, 0.5, 0.5, 0]));
    if (check.peak !== 1 || Math.abs(check.rms - Math.sqrt(0.375)) > 0.00001)
      throw new Error("WebGPU compute kernel returned an invalid verification result.");
    self.postMessage({type: "gpu-probe", available: true,
      label: `${eligibility.identity} (browser-reported adapter; not independently verified)`});
  } catch (error) {
    self.postMessage({type: "gpu-probe", available: false,
      reason: error?.message || "WebGPU adapter or compute verification failed."});
  } finally {
    device?.destroy();
  }
}

async function measureGpu(samples) {
  let device;
  try {
    if (!validSamples(samples)) throw new Error("Clip samples exceed the worker limit or are invalid.");
    const gpu = self.navigator?.gpu;
    if (!gpu) throw new Error("WebGPU is unavailable in this browser worker.");
    const adapter = await gpu.requestAdapter();
    if (!adapter) throw new Error("No WebGPU adapter is available.");
    const eligibility = adapterEligibility(adapter);
    if (!eligibility.eligible) throw new Error(eligibility.reason);
    device = await adapter.requestDevice();
    const verification = await runGpu(device, new Float32Array([-1, 0.5, 0.5, 0]));
    if (verification.peak !== 1 || Math.abs(verification.rms - Math.sqrt(0.375)) > 0.00001)
      throw new Error("WebGPU compute kernel verification failed; CPU fallback is disabled.");
    const started = performance.now();
    const result = await runGpu(device, samples);
    self.postMessage({type: "result", target: "gpu", peak: result.peak, rms: result.rms,
      sampleCount: samples.length, elapsedMs: performance.now() - started});
  } catch (error) {
    self.postMessage({type: "error", message: `${error?.message || "WebGPU analysis failed."} CPU fallback is disabled.`});
  } finally {
    device?.destroy();
  }
}

async function runGpu(device, samples) {
  const groups = Math.ceil(samples.length / WORKGROUP_SIZE);
  const inputBytes = samples.byteLength;
  const partialBytes = groups * 8;
  if (inputBytes > device.limits.maxStorageBufferBindingSize || inputBytes > device.limits.maxBufferSize ||
      partialBytes > device.limits.maxStorageBufferBindingSize || partialBytes > device.limits.maxBufferSize)
    throw new Error("Clip exceeds this WebGPU device's bounded storage-buffer limit.");

  const input = device.createBuffer({size: inputBytes, usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST});
  const partials = device.createBuffer({size: partialBytes, usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC});
  const count = device.createBuffer({size: 4, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
  const readback = device.createBuffer({size: partialBytes, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
  try {
    device.queue.writeBuffer(input, 0, samples);
    device.queue.writeBuffer(count, 0, new Uint32Array([samples.length]));
    device.pushErrorScope("validation");
    const module = device.createShaderModule({code: shader});
    const diagnostics = await module.getCompilationInfo();
    const compileError = diagnostics.messages.find(item => item.type === "error");
    if (compileError) throw new Error(`WebGPU shader compilation failed: ${compileError.message}`);
    const pipeline = await device.createComputePipelineAsync({layout: "auto", compute: {module, entryPoint: "main"}});
    const validationError = await device.popErrorScope();
    if (validationError) throw new Error(`WebGPU validation failed: ${validationError.message}`);
    const bindGroup = device.createBindGroup({layout: pipeline.getBindGroupLayout(0), entries: [
      {binding: 0, resource: {buffer: input}},
      {binding: 1, resource: {buffer: partials}},
      {binding: 2, resource: {buffer: count}},
    ]});
    const encoder = device.createCommandEncoder();
    const pass = encoder.beginComputePass();
    pass.setPipeline(pipeline);
    pass.setBindGroup(0, bindGroup);
    pass.dispatchWorkgroups(groups);
    pass.end();
    encoder.copyBufferToBuffer(partials, 0, readback, 0, partialBytes);
    device.queue.submit([encoder.finish()]);
    await readback.mapAsync(GPUMapMode.READ);
    const raw = new Float32Array(readback.getMappedRange());
    let peak = 0;
    let sumSquares = 0;
    for (let index = 0; index < raw.length; index += 2) {
      peak = Math.max(peak, raw[index]);
      sumSquares += raw[index + 1];
    }
    readback.unmap();
    return {peak, rms: Math.sqrt(sumSquares / samples.length)};
  } finally {
    input.destroy();
    partials.destroy();
    count.destroy();
    readback.destroy();
  }
}
