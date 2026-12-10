"use strict";
window.ReferenceInspection = {
  mount(root, asset, api, sessionId, modelToolsEnabled) {
    const status = document.createElement("p");
    status.className = "hint";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    const output = document.createElement("div");
    const inspect = document.createElement("button");
    inspect.type = "button";
    inspect.className = "quiet";
    inspect.textContent = "Inspect reference locally";
    inspect.disabled = asset.consent_declared !== true;
    if (inspect.disabled) status.textContent = "Unavailable: reference-use authorization is missing.";
    inspect.addEventListener("click", async () => {
      inspect.disabled = true;
      try {
        render(await api("/api/references/inspect", {reference_id: asset.id}));
      } catch (error) {
        status.textContent = error.message;
      } finally { inspect.disabled = asset.consent_declared !== true; }
    });
    const grant = document.createElement("button");
    grant.type = "button";
    grant.className = "quiet";
    grant.textContent = "Allow model inspection of this reference for this session";
    grant.disabled = asset.consent_declared !== true;
    grant.addEventListener("click", async () => {
      grant.disabled = true;
      try {
        await api("/api/session-voice/reference-grant", {session_id: sessionId(), reference_id: asset.id});
        status.textContent = "Model access granted for this reference instead of any previous reference.";
      } catch (error) { status.textContent = error.message; }
      finally { grant.disabled = asset.consent_declared !== true; }
    });
    const revoke = document.createElement("button");
    revoke.type = "button";
    revoke.className = "quiet";
    revoke.textContent = "Revoke session access";
    revoke.addEventListener("click", async () => {
      revoke.disabled = true;
      try {
        await api("/api/session-voice/reference-grant", {session_id: sessionId(), reference_id: null});
        status.textContent = "Reference inspection access revoked for this session.";
        output.replaceChildren();
      } catch (error) { status.textContent = error.message; }
      finally { revoke.disabled = false; }
    });
    function render(result) {
      output.replaceChildren();
      if (result.status !== "available") {
        const unavailable = document.createElement("p");
        unavailable.textContent = `Inspection unavailable (${result.reason || "requirements_not_met"}).`;
        if (result.reason === "inspection_authorization_revoked") {
          status.textContent = "Model access was revoked or replaced during inspection; measurements were withheld.";
        }
        output.append(unavailable);
        return;
      }
      const m = result.measurements;
      const facts = document.createElement("p");
      facts.textContent = `${m.duration_seconds.toFixed(2)} s · ${m.sample_rate_hz} Hz · ${m.channels} channel(s) · peak ${m.peak_dbfs ?? "unavailable"} dBFS · ${m.silence_seconds_detected.toFixed(2)} s silence checked over ${m.analysis_seconds.toFixed(1)} s`;
      const warnings = document.createElement("p");
      warnings.textContent = result.warnings.length ? `Preparation warnings: ${result.warnings.join(", ")}` : "No configured clipping or silence warning detected.";
      const caveat = document.createElement("p");
      caveat.className = "hint";
      caveat.textContent = "Measurements are preparation checks only. They do not accept quality, listening, identity, transcript alignment, or cloning.";
      output.append(facts, warnings, caveat);
    }
    root.replaceChildren(inspect, ...(modelToolsEnabled ? [grant, revoke] : []), status, output);
  }
};
