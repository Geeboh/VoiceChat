(() => {
  'use strict';

  const MAX_SOURCES = 4;
  const MAX_CLIP_SECONDS = 30;
  const MAX_SCENE_SECONDS = 60;
  const MAX_BYTES = 20 * 1024 * 1024;
  const MAX_SOURCE_GAIN = 0.25;
  const MAX_MASTER_GAIN = 0.5;
  const MAX_PATTERN_SECONDS = 30;
  const MIN_PATTERN_HZ = 80;
  const MAX_PATTERN_HZ = 800;
  const MAX_BEAT_HZ = 20;
  const MAX_PATTERN_GAIN = 0.08;
  const ID = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;
  const PLAYABLE_ORIGINS = new Set(['generated_audio', 'licensed_asset', 'user_uploaded']);

  function position(source, listener) {
    const dx = source.x - listener.x;
    const dy = source.y - listener.y;
    const dz = source.z - listener.z;
    const yaw = listener.yaw * Math.PI / 180;
    return { x: dx * Math.cos(yaw) + dz * Math.sin(yaw), y: dy,
      z: -dx * Math.sin(yaw) + dz * Math.cos(yaw), distance: Math.hypot(dx, dy, dz) };
  }

  function distanceGain(distance) {
    return 1 / Math.max(1, distance);
  }
  function stereoPan(source, listener) {
    const local = position(source, listener);
    return Math.max(-1, Math.min(1, local.x / Math.max(1, local.distance)));
  }

  function allowedEntry(entry) {
    return entry && entry.kind === 'audio' && entry.authorized === true &&
      !entry.trashed && !entry.private_reference && PLAYABLE_ORIGINS.has(entry.origin) &&
      typeof entry.item_id === 'string' && ID.test(entry.item_id) &&
      typeof entry.name === 'string' && entry.name.length > 0 && entry.name.length <= 120 &&
      Number.isFinite(entry.duration_seconds) && entry.duration_seconds > 0 &&
      entry.duration_seconds <= MAX_CLIP_SECONDS;
  }

  function mount({ root, catalog = [], fetchAudio, onActivity = () => {} } = {}) {
    if (!root || typeof root.append !== 'function') throw new TypeError('root element required');
    if (typeof fetchAudio !== 'function') throw new TypeError('fetchAudio callback required');

    let context = null;
    let destroyed = false;
    let epoch = 0;
    let patternSequence = 0;
    let active = new Map();
    let pending = new Map();
    let catalogById = new Map();
    let totalDuration = 0;
    let busy = false;
    let masterGain = null;
    let compressor = null;
    let mixMode = 'equal-power';
    const rows = new Map();

    const panel = document.createElement('section');
    panel.className = 'scene-mixer';
    panel.setAttribute('aria-label', 'Spatial audio scene mixer');
    const heading = document.createElement('h2');
    heading.textContent = 'Scene mixer';
    const description = document.createElement('p');
    description.textContent = 'Positions use metres: +X right, +Y up, +Z back; forward is −Z. Equal-power stereo uses X for left/right and simple distance attenuation. HRTF uses the browser’s generic HRTF, not a personalized model.';

    const patternSection = document.createElement('fieldset');
    const patternLegend = document.createElement('legend');
    patternLegend.textContent = 'Optional tone patterns';
    patternSection.append(patternLegend);
    const patternNotice = document.createElement('p');
    patternNotice.textContent = 'Binaural beats require headphones for separate left/right tones. These are sound settings, not brain-state measurements or medical treatment.';
    patternSection.append(patternNotice);
    const patternTypeLabel = document.createElement('label');
    patternTypeLabel.textContent = 'Pattern type';
    const patternType = document.createElement('select');
    patternType.setAttribute('aria-label', 'Pattern type');
    for (const [value, label] of [['binaural', 'Binaural beats (separate ears)'], ['monaural', 'Monaural beats (summed tones)'], ['pulse', 'Amplitude pulse']]) {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = label;
      patternType.append(option);
    }
    patternTypeLabel.append(patternType);
    patternSection.append(patternTypeLabel);
    const patternCarrier = addRange(patternSection, 'Carrier frequency (Hz)', MIN_PATTERN_HZ, MAX_PATTERN_HZ, 1, 220);
    const patternDifference = addRange(patternSection, 'Beat difference / pulse rate (Hz)', 1, MAX_BEAT_HZ, 1, 6);
    const patternDuration = addRange(patternSection, 'Pattern duration (seconds)', 1, MAX_PATTERN_SECONDS, 1, 10);
    const patternGain = addRange(patternSection, 'Pattern gain (low level)', 0.01, MAX_PATTERN_GAIN, 0.01, 0.04);
    const patternOptInLabel = document.createElement('label');
    const patternOptIn = document.createElement('input');
    patternOptIn.type = 'checkbox';
    patternOptIn.setAttribute('aria-label', 'I choose to play this tone pattern');
    patternOptInLabel.append(patternOptIn, document.createTextNode(' I choose to play this tone pattern'));
    const patternButton = document.createElement('button');
    patternButton.type = 'button';
    patternButton.textContent = 'Play tone pattern';
    patternButton.disabled = true;
    patternSection.append(patternOptInLabel, patternButton);
    const catalogLabel = document.createElement('label');
    catalogLabel.textContent = 'Audio library clip';
    const select = document.createElement('select');
    select.setAttribute('aria-label', 'Audio library clip');
    catalogLabel.append(select);
    const addButton = document.createElement('button');
    addButton.type = 'button';
    addButton.textContent = 'Add selected clip';
    const modeLabel = document.createElement('label');
    modeLabel.textContent = 'Spatial mode';
    const mode = document.createElement('select');
    mode.setAttribute('aria-label', 'Spatial mode');
    for (const [value, label] of [['equal-power', 'Equal-power stereo pan'], ['HRTF', 'Generic HRTF (headphones)']]) {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = label;
      mode.append(option);
    }
    mode.querySelector('option[value="HRTF"]').disabled = typeof window.PannerNode !== 'function';
    modeLabel.append(mode);
    const listener = document.createElement('fieldset');
    const legend = document.createElement('legend');
    legend.textContent = 'Listener pose (world metres)';
    listener.append(legend);
    const listenerControls = {};
    for (const [key, label, min, max, step, value] of [
      ['x', 'Listener X', -50, 50, 0.1, 0], ['y', 'Listener Y', -50, 50, 0.1, 0],
      ['z', 'Listener Z', -50, 50, 0.1, 0], ['yaw', 'Listener yaw (degrees)', -180, 180, 1, 0]
    ]) listenerControls[key] = addRange(listener, label, min, max, step, value);
    const master = addRange(panel, 'Output gain (headroom limited)', 0, MAX_MASTER_GAIN, 0.01, 0.4);
    const sources = document.createElement('div');
    sources.setAttribute('aria-label', 'Scene audio sources');
    const status = document.createElement('p');
    status.setAttribute('role', 'status');
    const stopButton = document.createElement('button');
    stopButton.type = 'button';
    stopButton.textContent = 'Stop All';
    stopButton.disabled = true;
    panel.append(heading, description, patternSection, catalogLabel, addButton, modeLabel, listener, master.wrapper, sources, status, stopButton);
    root.append(panel);

    function addRange(parent, labelText, min, max, step, value) {
      const wrapper = document.createElement('label');
      wrapper.textContent = `${labelText} `;
      const input = document.createElement('input');
      input.type = 'range';
      input.min = String(min);
      input.max = String(max);
      input.step = String(step);
      input.value = String(value);
      wrapper.append(input);
      parent.append(wrapper);
      return { input, wrapper };
    }

    function notify() {
      const next = pending.size + active.size > 0;
      if (busy !== next) {
        busy = next;
        stopButton.disabled = !busy;
        try { onActivity(busy); } catch (error) { console.error('Scene mixer activity callback failed', error); }
      }
    }

    function currentListener() {
      return Object.fromEntries(Object.entries(listenerControls).map(([key, control]) => [key, Number(control.input.value)]));
    }

    function setupContext() {
      if (context && context.state !== 'closed') return context;
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextClass) throw new Error('Web Audio is unavailable in this browser');
      context = new AudioContextClass();
      masterGain = context.createGain();
      masterGain.channelCount = 2;
      masterGain.channelCountMode = 'explicit';
      masterGain.gain.value = Number(master.input.value);
      compressor = context.createDynamicsCompressor();
      compressor.threshold.value = -6;
      compressor.knee.value = 0;
      compressor.ratio.value = 20;
      compressor.attack.value = 0.003;
      compressor.release.value = 0.12;
      masterGain.connect(compressor);
      compressor.connect(context.destination);
      return context;
    }

    function applyListener() {
      if (!context) return;
      const pose = currentListener();
      const yaw = pose.yaw * Math.PI / 180;
      const f = context.listener;
      if (f.positionX) {
        f.positionX.value = pose.x; f.positionY.value = pose.y; f.positionZ.value = pose.z;
        f.forwardX.value = Math.sin(yaw); f.forwardY.value = 0; f.forwardZ.value = -Math.cos(yaw);
        f.upX.value = 0; f.upY.value = 1; f.upZ.value = 0;
      } else {
        f.setPosition(pose.x, pose.y, pose.z);
        f.setOrientation(Math.sin(yaw), 0, -Math.cos(yaw), 0, 1, 0);
      }
    }

    function rebuildCatalog(nextCatalog) {
      const next = new Map();
      for (const entry of Array.isArray(nextCatalog) ? nextCatalog : []) {
        if (allowedEntry(entry) && !next.has(entry.item_id)) next.set(entry.item_id, entry);
      }
      catalogById = next;
      const prior = select.value;
      select.replaceChildren();
      const placeholder = document.createElement('option');
      placeholder.value = '';
      placeholder.textContent = next.size ? 'Choose a library clip' : 'No eligible dry audio';
      select.append(placeholder);
      for (const entry of next.values()) {
        const option = document.createElement('option');
        option.value = entry.item_id;
        option.textContent = entry.name;
        select.append(option);
      }
      select.value = next.has(prior) ? prior : '';
      for (const [id, record] of active) {
        if (record.kind !== 'pattern' && (!next.has(id) || next.get(id).revision !== record.revision)) stopRecord(record);
      }
      for (const [id, record] of pending) {
        if (!next.has(id) || next.get(id).revision !== record.revision) record.controller.abort();
      }
    }

    function sourceNode() {
      if (!context) setupContext();
      const source = context.createBufferSource();
      let spatial;
      if (mixMode === 'HRTF') {
        spatial = context.createPanner();
        spatial.panningModel = 'HRTF';
        spatial.distanceModel = 'inverse';
        spatial.refDistance = 1;
        spatial.maxDistance = 100;
        spatial.rolloffFactor = 1;
      } else {
        spatial = context.createStereoPanner();
      }
      const gain = context.createGain();
      gain.gain.value = 0.15;
      source.connect(spatial);
      spatial.connect(gain);
      gain.connect(masterGain);
      return { source, spatial, gain };
    }

    function updateSpatial(record) {
      const source = Object.fromEntries(Object.entries(record.controls).map(([key, control]) => [key, Number(control.input.value)]));
      const pose = currentListener();
      const world = { x: source.x, y: source.y, z: source.z };
      if (record.spatial.positionX) {
        record.spatial.positionX.value = world.x;
        record.spatial.positionY.value = world.y;
        record.spatial.positionZ.value = world.z;
      } else if (record.spatial.setPosition) record.spatial.setPosition(world.x, world.y, world.z);
      record.gain.gain.value = Number(record.controls.gain.input.value) * (mixMode === 'equal-power' ? distanceGain(position(world, pose).distance) : 1);
      if (mixMode === 'equal-power') {
        record.spatial.pan.value = stereoPan(world, pose);
      }
    }

    function stopRecord(record) {
      if (active.get(record.id) !== record) return;
      active.delete(record.id);
      for (const source of record.sources || [record.source]) {
        try { source.stop(); } catch (_) { /* already ended */ }
      }
      for (const node of record.nodes || [record.source, record.spatial, record.gain]) {
        try { node.disconnect(); } catch (_) { /* node already disconnected */ }
      }
      totalDuration -= record.duration;
      record.row.remove();
      notify();
      if (!active.size && !pending.size) status.textContent = 'Playback stopped.';
    }

    function playPattern() {
      if (destroyed || !patternOptIn.checked) return;
      const duration = Number(patternDuration.input.value);
      const carrierHz = Number(patternCarrier.input.value);
      const beatHz = Number(patternDifference.input.value);
      const gainLevel = Number(patternGain.input.value);
      if (!Number.isFinite(carrierHz) || carrierHz < MIN_PATTERN_HZ || carrierHz > MAX_PATTERN_HZ ||
          !Number.isFinite(beatHz) || beatHz < 1 || beatHz > MAX_BEAT_HZ ||
          !Number.isFinite(duration) || duration < 1 || duration > MAX_PATTERN_SECONDS ||
          !Number.isFinite(gainLevel) || gainLevel <= 0 || gainLevel > MAX_PATTERN_GAIN) return;
      if (active.size + pending.size >= MAX_SOURCES) { status.textContent = `At most ${MAX_SOURCES} audio sources can play at once.`; return; }
      if (totalDuration + duration > MAX_SCENE_SECONDS) { status.textContent = `Scene duration is limited to ${MAX_SCENE_SECONDS} seconds.`; return; }
      if (patternType.value !== 'pulse' && carrierHz + beatHz > MAX_PATTERN_HZ) {
        status.textContent = `Carrier plus beat frequency must not exceed ${MAX_PATTERN_HZ} Hz.`;
        return;
      }
      patternButton.disabled = true;
      let nodes = [];
      let record = null;
      try {
        setupContext();
        const now = context.currentTime;
        const end = now + duration;
        const id = Symbol(`pattern-${++patternSequence}`);
        const row = document.createElement('fieldset');
        const type = patternType.value;
        const labels = { binaural: 'Binaural beats', monaural: 'Monaural beats', pulse: 'Amplitude pulse' };
        const legend = document.createElement('legend');
        legend.textContent = `${labels[type]} (${carrierHz} Hz${type === 'pulse' ? `, ${beatHz} Hz pulse` : ` / ${carrierHz + beatHz} Hz`})`;
        row.append(legend);
        const stop = document.createElement('button');
        stop.type = 'button';
        stop.textContent = `Stop ${labels[type]}`;
        row.append(stop);
        const toneSources = [];
        const connectTone = (frequency, pan = null) => {
          const oscillator = context.createOscillator();
          const level = context.createGain();
          level.gain.setValueAtTime(0, now);
          level.gain.linearRampToValueAtTime(gainLevel, now + 0.03);
          level.gain.setValueAtTime(gainLevel, end - 0.03);
          level.gain.linearRampToValueAtTime(0, end);
          oscillator.frequency.setValueAtTime(frequency, now);
          oscillator.connect(level);
          let output = level;
          if (pan !== null) {
            const panner = context.createStereoPanner();
            panner.pan.value = pan;
            level.connect(panner);
            output = panner;
            nodes.push(panner);
          }
          output.connect(masterGain);
          toneSources.push(oscillator);
          nodes.push(oscillator, level);
          return level;
        };
        if (type === 'binaural') {
          connectTone(carrierHz, -1);
          connectTone(carrierHz + beatHz, 1);
        } else if (type === 'monaural') {
          connectTone(carrierHz);
          connectTone(carrierHz + beatHz);
        } else {
          const tone = connectTone(carrierHz);
          const pulse = context.createOscillator();
          const depth = context.createGain();
          pulse.frequency.setValueAtTime(beatHz, now);
          depth.gain.value = gainLevel * 0.5;
          pulse.connect(depth);
          depth.connect(tone.gain);
          tone.gain.setValueAtTime(gainLevel * 0.5, now);
          tone.gain.linearRampToValueAtTime(gainLevel, now + 0.03);
          tone.gain.setValueAtTime(gainLevel * 0.5, end - 0.03);
          tone.gain.linearRampToValueAtTime(0, end);
          toneSources.push(pulse);
          nodes.push(pulse, depth);
        }
        record = { id, kind: 'pattern', sources: toneSources, nodes, row, duration };
        toneSources[toneSources.length - 1].onended = () => {
          if (active.get(id) === record) stopRecord(record);
        };
        stop.addEventListener('click', () => stopRecord(record));
        sources.append(row);
        active.set(id, record);
        totalDuration += duration;
        status.textContent = `Playing ${labels[type]} for ${duration} seconds.`;
        notify();
        for (const source of toneSources) {
          source.start(now);
          source.stop(end);
        }
        if (context.state === 'suspended') context.resume().catch(error => {
          if (active.get(id) !== record) return;
          stopRecord(record);
          status.textContent = `Tone pattern could not play: ${error.message}`;
        });
      } catch (error) {
        if (record && active.get(record.id) === record) stopRecord(record);
        else {
          for (const node of nodes) {
            try { if (typeof node.stop === 'function') node.stop(); } catch (_) { /* not started */ }
            try { node.disconnect(); } catch (_) { /* node already disconnected */ }
          }
        }
        status.textContent = `Tone pattern could not play: ${error.message}`;
        console.error('Scene mixer tone pattern failed', { error });
      } finally {
        patternButton.disabled = !patternOptIn.checked;
      }
    }

    async function playSelected() {
      if (destroyed) return;
      const id = select.value;
      const entry = catalogById.get(id);
      if (!entry || active.has(id) || pending.has(id)) return;
      if (active.size + pending.size >= MAX_SOURCES) { status.textContent = `At most ${MAX_SOURCES} clips can play at once.`; return; }
      if (totalDuration + entry.duration_seconds > MAX_SCENE_SECONDS) { status.textContent = `Scene duration is limited to ${MAX_SCENE_SECONDS} seconds.`; return; }
      const requestEpoch = epoch;
      const controller = new AbortController();
      const request = { controller, epoch: requestEpoch, revision: entry.revision };
      pending.set(id, request);
      notify();
      addButton.disabled = true;
      status.textContent = `Loading ${entry.name}.`;
      try {
        setupContext();
        if (requestEpoch !== epoch || destroyed || controller.signal.aborted) return;
        const payload = await fetchAudio(id, { signal: controller.signal });
        if (requestEpoch !== epoch || destroyed || controller.signal.aborted || catalogById.get(id)?.revision !== request.revision) return;
        let buffer;
        if (payload && typeof AudioBuffer !== 'undefined' && payload instanceof AudioBuffer) buffer = payload;
        else {
          let bytes;
          if (payload instanceof ArrayBuffer) bytes = payload;
          else if (payload instanceof Uint8Array) bytes = payload.byteOffset === 0 && payload.byteLength === payload.buffer.byteLength ? payload.buffer : payload.slice().buffer;
          else throw new TypeError('fetchAudio must return AudioBuffer, ArrayBuffer, or Uint8Array');
          if (!bytes.byteLength || bytes.byteLength > MAX_BYTES) throw new RangeError(`Audio data must be 1..${MAX_BYTES} bytes`);
          buffer = await context.decodeAudioData(bytes);
        }
        if (requestEpoch !== epoch || destroyed || controller.signal.aborted || catalogById.get(id)?.revision !== request.revision) return;
        if (!buffer || !Number.isFinite(buffer.duration) || buffer.duration <= 0 || buffer.duration > MAX_CLIP_SECONDS ||
            buffer.numberOfChannels < 1 || buffer.numberOfChannels > 2 ||
            buffer.sampleRate < 8000 || buffer.sampleRate > 96000) {
          throw new RangeError('Audio must be 1–2 channels, 8–96 kHz, and at most 30 seconds');
        }
        if (mixMode === 'HRTF' && buffer.numberOfChannels !== 1) throw new Error('Generic HRTF mode requires a mono dry clip. Select equal-power stereo for this clip.');
        if (totalDuration + buffer.duration > MAX_SCENE_SECONDS) throw new RangeError(`Scene duration is limited to ${MAX_SCENE_SECONDS} seconds`);
        const nodes = sourceNode();
        const row = document.createElement('fieldset');
        const rowLegend = document.createElement('legend');
        rowLegend.textContent = entry.name;
        row.append(rowLegend);
        const controls = {
          x: addRange(row, `${entry.name} X (m)`, -50, 50, 0.1, 0),
          y: addRange(row, `${entry.name} Y (m)`, -50, 50, 0.1, 0),
          z: addRange(row, `${entry.name} Z (m)`, -50, 50, 0.1, -2),
          gain: addRange(row, `${entry.name} gain`, 0, MAX_SOURCE_GAIN, 0.01, 0.15)
        };
        const stop = document.createElement('button');
        stop.type = 'button'; stop.textContent = `Stop ${entry.name}`;
        row.append(stop);
        const record = { id, source: nodes.source, spatial: nodes.spatial, gain: nodes.gain,
          row, controls, duration: buffer.duration, revision: entry.revision };
        for (const control of Object.values(controls)) control.input.addEventListener('input', () => updateSpatial(record));
        stop.addEventListener('click', () => stopRecord(record));
        sources.append(row);
        record.source.buffer = buffer;
        record.source.onended = () => { if (active.get(id) === record) stopRecord(record); };
        active.set(id, record);
        totalDuration += buffer.duration;
        applyListener(); updateSpatial(record);
        record.source.start();
        status.textContent = `Playing ${entry.name}.`;
      } catch (error) {
        if (!controller.signal.aborted && requestEpoch === epoch && !destroyed) {
          status.textContent = `${entry.name} could not play: ${error.message}`;
          console.error('Scene mixer playback failed', { assetId: id, error });
        }
      } finally {
        if (pending.get(id) === request) pending.delete(id);
        addButton.disabled = false;
        notify();
      }
    }

    async function stopAll() {
      epoch += 1;
      for (const request of pending.values()) request.controller.abort();
      pending.clear();
      for (const record of [...active.values()]) stopRecord(record);
      notify();
      await Promise.resolve();
      return { stopped: active.size === 0, pending: pending.size + active.size };
    }

    function onPageHide() { void stopAll(); }
    const onPatternOptIn = () => { patternButton.disabled = !patternOptIn.checked || destroyed; };
    patternOptIn.addEventListener('change', onPatternOptIn);
    patternButton.addEventListener('click', playPattern);
    addButton.addEventListener('click', playSelected);
    stopButton.addEventListener('click', () => { void stopAll(); });
    master.input.addEventListener('input', () => { if (masterGain) masterGain.gain.value = Number(master.input.value); });
    mode.addEventListener('change', () => {
      if (active.size || pending.size) {
        status.textContent = 'Stop all clips before changing spatial mode.';
        mode.value = mixMode;
        return;
      }
      mixMode = mode.value;
      status.textContent = mixMode === 'HRTF' ? 'Generic browser HRTF enabled.' : 'Equal-power stereo panning enabled.';
    });
    for (const control of Object.values(listenerControls)) control.input.addEventListener('input', () => {
      applyListener();
      for (const record of active.values()) if (record.kind !== 'pattern') updateSpatial(record);
    });
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('beforeunload', onPageHide);
    rebuildCatalog(catalog);

    return {
      stopAll,
      updateCatalog(nextCatalog) { rebuildCatalog(nextCatalog); },
      async destroy() {
        if (destroyed) return { stopped: true, pending: 0 };
        const result = await stopAll();
        destroyed = true;
        window.removeEventListener('pagehide', onPageHide);
        window.removeEventListener('beforeunload', onPageHide);
        patternOptIn.removeEventListener('change', onPatternOptIn);
        patternButton.removeEventListener('click', playPattern);
        panel.remove();
        if (context && context.state !== 'closed') await context.close();
        context = null;
        return result;
      }
    };
  }

  window.SceneMixer = Object.freeze({ mount, position, stereoPan, distanceGain,
    limits: Object.freeze({ maxSources: MAX_SOURCES, maxClipSeconds: MAX_CLIP_SECONDS,
      maxSceneSeconds: MAX_SCENE_SECONDS, maxBytesPerClip: MAX_BYTES,
      minPatternHz: MIN_PATTERN_HZ, maxPatternHz: MAX_PATTERN_HZ,
      maxBeatHz: MAX_BEAT_HZ, maxPatternSeconds: MAX_PATTERN_SECONDS, maxPatternGain: MAX_PATTERN_GAIN }) });
})();
