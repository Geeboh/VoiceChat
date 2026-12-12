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
    const start = document.createElement("input");
    start.type = "number";
    start.min = "0";
    start.max = String(asset.audio.duration_seconds);
    start.step = "any";
    start.value = "0";
    const startLabel = document.createElement("label");
    startLabel.textContent = "Start (seconds)";
    startLabel.append(start);
    const end = document.createElement("input");
    end.type = "number";
    end.min = "0";
    end.max = String(asset.audio.duration_seconds);
    end.step = "any";
    end.value = String(asset.audio.duration_seconds);
    const endLabel = document.createElement("label");
    endLabel.textContent = "End (seconds)";
    endLabel.append(end);
    const transcript = document.createElement("textarea");
    transcript.maxLength = 8000;
    transcript.setAttribute("aria-label", "Optional manual transcript for trimmed reference");
    const transcriptLabel = document.createElement("label");
    transcriptLabel.textContent = "Manual transcript (optional)";
    transcriptLabel.append(transcript);
    const consent = document.createElement("input");
    consent.type = "checkbox";
    const consentLabel = document.createElement("label");
    consentLabel.append(consent, document.createTextNode(
      "I own this reference or have authority to edit it, and consent to saving a separate trimmed copy."));
    const trim = document.createElement("button");
    trim.type = "button";
    trim.className = "quiet";
    trim.textContent = "Create trimmed reference";
    trim.disabled = asset.consent_declared !== true || !consent.checked;
    consent.addEventListener("change", () => {
      trim.disabled = !consent.checked || asset.consent_declared !== true;
    });
    trim.addEventListener("click", async () => {
      const startSeconds = Number(start.value);
      const endSeconds = Number(end.value);
      const sampleRate = asset.audio.sample_rate;
      const startSample = Math.round(startSeconds * sampleRate);
      const endSample = Math.round(endSeconds * sampleRate);
      if (start.value.trim() === "" || end.value.trim() === "" ||
          !Number.isFinite(startSeconds) || !Number.isFinite(endSeconds) ||
          startSeconds < 0 || endSeconds <= startSeconds ||
          endSeconds > asset.audio.duration_seconds || endSample <= startSample) {
        status.textContent = "Choose a finite, non-empty range inside the selected reference.";
        return;
      }
      trim.disabled = true;
      try {
        const created = await api("/api/references/trim", {
          reference_id: asset.id, source_sha256: asset.sha256,
          start_sample: startSample, end_sample: endSample,
          consent: consent.checked, transcript: transcript.value
        });
        status.textContent = `Created ${created.reference.title} (${created.reference.audio.duration_seconds.toFixed(3)} s). Refresh Library to use it.`;
      } catch (error) {
        status.textContent = error.message;
      } finally { trim.disabled = !consent.checked || asset.consent_declared !== true; }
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
    root.replaceChildren(inspect, startLabel, endLabel, transcriptLabel, consentLabel, trim,
      ...(modelToolsEnabled ? [grant, revoke] : []), status, output);
  }
};
