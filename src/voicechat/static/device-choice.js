"use strict";
window.DeviceChoice = (() => {
  function create({select, status, mediaDevices, onChange = () => {}}) {
    let inputs = new Map();
    let refreshId = 0;
    let selectedId = "";

    function setStatus(message) { status.textContent = message; }

    async function refresh() {
      if (!mediaDevices?.enumerateDevices) {
        setStatus("Microphone list unavailable. Using the system default microphone.");
        return;
      }
      const request = ++refreshId;
      const devices = await mediaDevices.enumerateDevices();
      if (request !== refreshId) return;
      const previous = selectedId;
      inputs = new Map(devices.filter(device => device.kind === "audioinput" && device.deviceId &&
        device.deviceId !== "default").map((device, index) =>
        [device.deviceId, device.label || `Microphone ${index + 1}`]));
      const removed = Boolean(previous && !inputs.has(previous));
      select.replaceChildren();
      const fallback = document.createElement("option");
      fallback.value = "";
      fallback.textContent = "System default microphone";
      select.append(fallback);
      for (const [deviceId, label] of inputs) {
        const option = document.createElement("option");
        option.value = deviceId;
        option.textContent = label;
        select.append(option);
      }
      selectedId = removed ? "" : previous;
      select.value = selectedId;
      if (removed) {
        setStatus("Selected microphone was removed. This recording was stopped; the next turn uses the system default.");
        onChange({reason: "removed", deviceId: ""});
      } else if (!selectedId) setStatus("Using the system default microphone.");
    }

    select.addEventListener("change", () => {
      const next = select.value;
      if (next && !inputs.has(next)) {
        select.value = selectedId;
        return;
      }
      if (next === selectedId) return;
      selectedId = next;
      setStatus(next ? `Microphone selected: ${inputs.get(next)}.` : "Using the system default microphone.");
      onChange({reason: "selected", deviceId: next});
    });
    mediaDevices?.addEventListener("devicechange", () => refresh().catch(() => {
      setStatus("Microphone list refresh failed. Current selection is unchanged.");
    }));
    refresh().catch(() => setStatus("Microphone list refresh failed. Current selection is unchanged."));

    return {
      refresh,
      constraints() {
        const deviceId = select.value;
        return {audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true,
          ...(deviceId && inputs.has(deviceId) ? {deviceId: {exact: deviceId}} : {})}};
      },
    };
  }
  return {create};
})();
