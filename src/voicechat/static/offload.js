"use strict";

(() => {
  const MAX_FILE_BYTES = 16 * 1024 * 1024;
  const MAX_SECONDS = 30;
  const MAX_FRAMES = 1_440_000;
  const MAX_CHANNELS = 2;
  const mount = document.getElementById("audio-offload");
  if (!mount) return;

  mount.innerHTML = `
    <h2 id="audio-offload-heading">Offline clip analysis</h2>
    <p>Measure peak and RMS for one clip in this browser. The file stays in this tab and is never uploaded.</p>
    <label for="offload-file">Audio clip, up to 16 MiB and 30 seconds</label>
    <input id="offload-file" type="file" accept="audio/*,.wav,.flac,.ogg,.opus,.mp3,.m4a,.aac,.webm">
    <label for="offload-target">Compute target</label>
    <select id="offload-target" aria-describedby="offload-target-note">
      <option value="">Choose CPU or verified WebGPU</option>
      <option value="cpu" disabled>CPU JavaScript worker</option>
      <option value="gpu" disabled>WebGPU compute (verification pending)</option>
    </select>
    <p id="offload-target-note" class="hint">GPU appears only after a local adapter, device, shader, and known-answer compute test pass. No target is selected automatically.</p>
    <div class="toolbar"><button id="offload-run" class="primary" type="button" disabled>Analyze clip</button><button id="offload-cancel" class="quiet" type="button" disabled>Cancel</button></div>
    <p id="offload-status" class="hint" role="status" aria-live="polite">Checking local worker capability…</p>
    <output id="offload-result" aria-live="polite"></output>`;

  const fileInput = mount.querySelector("#offload-file");
  const targetSelect = mount.querySelector("#offload-target");
  const runButton = mount.querySelector("#offload-run");
  const cancelButton = mount.querySelector("#offload-cancel");
  const status = mount.querySelector("#offload-status");
  const result = mount.querySelector("#offload-result");
  const cpuOption = targetSelect.querySelector('[value="cpu"]');
  const gpuOption = targetSelect.querySelector('[value="gpu"]');
  let active = null;

  function updateRunButton() {
    runButton.disabled = Boolean(active) || !fileInput.files?.length || !targetSelect.value ||
      (targetSelect.value === "cpu" && cpuOption.disabled) ||
      (targetSelect.value === "gpu" && gpuOption.disabled);
  }

  function worker() {
    return new Worker("/static/offload-worker.js");
  }

  function readFile(file, job) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      job.fileReader = reader;
      reader.onload = () => {
        job.fileReader = null;
        resolve(reader.result);
      };
      reader.onerror = () => {
        job.fileReader = null;
        reject(reader.error || new Error("Selected clip could not be read."));
      };
      reader.onabort = () => {
        job.fileReader = null;
        reject(new Error("Selected clip read was cancelled."));
      };
      reader.readAsArrayBuffer(file);
    });
  }

  function probeTargets() {
    let probe;
    try {
      probe = worker();
    } catch (_) {
      status.textContent = "JavaScript workers are unavailable. No offload target can run.";
      return;
    }
    let gotReady = false;
    const probeJob = {kind: "probe", worker: probe};
    const timer = setTimeout(() => {
      if (active === probeJob) active = null;
      probe.terminate();
      gpuOption.textContent = "WebGPU unavailable · capability check timed out";
      status.textContent = gotReady ? "WebGPU unavailable: capability check timed out. CPU worker remains available; choose CPU explicitly." :
        "WebGPU unavailable: local worker capability check timed out. No offload target was enabled.";
      updateRunButton();
    }, 15000);
    active = probeJob;
    probe.onmessage = event => {
      if (active !== probeJob) return;
      const message = event.data;
      if (message.type === "worker-ready") {
        gotReady = true;
        cpuOption.disabled = false;
        cpuOption.textContent = "CPU JavaScript worker";
        status.textContent = "CPU JavaScript worker ready. Checking WebGPU compute…";
        updateRunButton();
      } else if (message.type === "gpu-probe") {
        clearTimeout(timer);
        probe.terminate();
        active = null;
        if (message.available) {
          gpuOption.disabled = false;
          gpuOption.textContent = "WebGPU compute · " + message.label;
          status.textContent = gotReady ? "CPU worker and verified WebGPU compute are ready. Choose a target." :
            "Verified WebGPU compute is ready. CPU worker did not report ready.";
        } else {
          gpuOption.disabled = true;
          gpuOption.textContent = "WebGPU unavailable · no verified compute target";
          status.textContent = gotReady ? `CPU worker ready. WebGPU unavailable: ${message.reason} Choose CPU explicitly.` :
            `WebGPU unavailable: ${message.reason}`;
        }
        updateRunButton();
      }
    };
    probe.onerror = () => {
      clearTimeout(timer);
      probe.terminate();
      if (active === probeJob) active = null;
      cpuOption.disabled = true;
      gpuOption.disabled = true;
      status.textContent = "Local worker capability check failed. No offload target was enabled.";
      updateRunButton();
    };
    probe.postMessage({type: "probe"});
  }

  function cancelActive() {
    if (active?.kind !== "run") return;
    active.fileReader?.abort();
    active.worker?.terminate();
    active.audioContext?.close().catch(() => {});
    active = null;
    cancelButton.disabled = true;
    status.textContent = "Analysis cancelled. No result was kept.";
    updateRunButton();
  }

  async function analyze() {
    const file = fileInput.files?.[0];
    const target = targetSelect.value;
    if (!file || !target || active) return;
    if (file.size <= 0 || file.size > MAX_FILE_BYTES) {
      status.textContent = "Choose a non-empty clip no larger than 16 MiB.";
      return;
    }
    const job = {kind: "run", target, worker: null, fileReader: null, audioContext: null, cancelled: false};
    active = job;
    result.textContent = "";
    status.textContent = "Decoding selected clip locally…";
    cancelButton.disabled = false;
    updateRunButton();
    try {
      const AudioContextType = window.AudioContext;
      if (!AudioContextType) throw new Error("This browser has no supported local audio decoder.");
      job.audioContext = new AudioContextType({sampleRate: 48000});
      status.textContent = "Reading selected clip locally…";
      const encoded = await readFile(file, job);
      if (job.cancelled || active !== job) return;
      status.textContent = "Decoding selected clip locally…";
      const decoded = await job.audioContext.decodeAudioData(encoded);
      if (job.cancelled || active !== job) return;
      if (decoded.duration > MAX_SECONDS || decoded.length > MAX_FRAMES)
        throw new Error("Decoded clip exceeds the 30-second or 1,440,000-frame limit.");
      if (decoded.numberOfChannels < 1 || decoded.numberOfChannels > MAX_CHANNELS)
        throw new Error("Choose mono or stereo audio only.");
      const samples = new Float32Array(decoded.length * decoded.numberOfChannels);
      for (let channel = 0; channel < decoded.numberOfChannels; channel += 1) {
        const channelData = decoded.getChannelData(channel);
        for (let frame = 0; frame < decoded.length; frame += 1) {
          const sample = channelData[frame];
          if (!Number.isFinite(sample)) throw new Error("Decoded clip contains a non-finite sample.");
          samples[frame * decoded.numberOfChannels + channel] = sample;
        }
      }
      await job.audioContext.close();
      job.audioContext = null;
      if (job.cancelled || active !== job) return;
      job.worker = worker();
      job.worker.onmessage = event => {
        if (active !== job) return;
        const message = event.data;
        if (message.type === "progress") {
          status.textContent = `Measuring ${message.completed.toLocaleString()} of ${message.total.toLocaleString()} samples on the selected ${target.toUpperCase()} target…`;
        } else if (message.type === "result") {
          job.worker.terminate();
          active = null;
          cancelButton.disabled = true;
          status.textContent = `Completed on selected ${message.target.toUpperCase()} target. No upload occurred.`;
          result.textContent = `Peak ${message.peak.toFixed(6)} · RMS ${message.rms.toFixed(6)} · ${message.sampleCount.toLocaleString()} samples`;
          updateRunButton();
        } else if (message.type === "error") {
          job.worker.terminate();
          active = null;
          cancelButton.disabled = true;
          status.textContent = message.message;
          updateRunButton();
        }
      };
      job.worker.onerror = () => {
        if (active !== job) return;
        job.worker.terminate();
        active = null;
        cancelButton.disabled = true;
        status.textContent = `${target.toUpperCase()} worker failed. No other target was selected or run.`;
        updateRunButton();
      };
      status.textContent = `Running on selected ${target.toUpperCase()} target…`;
      job.worker.postMessage({type: target === "cpu" ? "measure-cpu" : "measure-gpu", samples}, [samples.buffer]);
    } catch (error) {
      if (active !== job) return;
      job.audioContext?.close().catch(() => {});
      active = null;
      cancelButton.disabled = true;
      status.textContent = error?.message || "Clip analysis failed.";
      updateRunButton();
    }
  }

  fileInput.addEventListener("change", () => {
    if (active?.kind === "run") cancelActive();
    result.textContent = "";
    status.textContent = fileInput.files?.length ? "Clip selected. Choose a compute target explicitly." : "Choose an audio clip.";
    updateRunButton();
  });
  targetSelect.addEventListener("change", updateRunButton);
  runButton.addEventListener("click", analyze);
  cancelButton.addEventListener("click", cancelActive);
  probeTargets();
})();
