"use strict";

window.mountCloneStudio = function (root, {api, notify, speak, uploadReference}) {
  if (!root || typeof api !== "function" || typeof speak !== "function") throw new TypeError("Clone Studio needs root, api and speak adapters");
  const node = (tag, text = "", className = "") => {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  const title = node("h2", "Voice cloning");
  const status = node("p", "Checking the local Base backend…", "hint");
  const connect = node("button", "Connect Base backend"); connect.type = "button"; connect.hidden = true;
  const notice = node("p", "Use only your own voice. This studio does not accept someone else’s voice or performance instructions.", "hint");
  const upload = node("form");
  const file = node("input"); file.type = "file"; file.accept = "audio/*"; file.setAttribute("aria-label", "Your voice reference audio");
  const ownVoice = node("input"); ownVoice.type = "checkbox";
  const consentLabel = node("label", " I confirm this is my own voice and consent to its use for cloning.");
  consentLabel.prepend(ownVoice);
  const uploadButton = node("button", "Add reference audio"); uploadButton.type = "submit";
  upload.append(file, consentLabel, uploadButton);

  const form = node("form");
  const assetLabel = node("label", "Managed reference audio");
  const assets = node("select"); assets.setAttribute("aria-label", "Managed reference audio");
  assetLabel.append(assets);
  const transcriptLabel = node("label", "Reference transcript");
  const transcript = node("textarea"); transcript.required = true; transcript.maxLength = 8000;
  transcript.setAttribute("aria-label", "Reference transcript"); transcriptLabel.append(transcript);
  const registerConsent = node("input"); registerConsent.type = "checkbox";
  const registerConsentLabel = node("label", " I confirm this is my own voice and consent to its use for cloning."); registerConsentLabel.prepend(registerConsent);
  const register = node("button", "Register voice"); register.type = "submit";
  form.append(assetLabel, transcriptLabel, registerConsentLabel, register);

  const voiceLabel = node("label", "Registered voice");
  const voices = node("select"); voices.setAttribute("aria-label", "Registered voice"); voiceLabel.append(voices);
  const audition = node("form");
  const textLabel = node("label", "Text to speak");
  const text = node("textarea"); text.required = true; text.maxLength = 4000; text.setAttribute("aria-label", "Text to speak"); textLabel.append(text);
  const language = node("input"); language.value = "English"; language.maxLength = 64; language.setAttribute("aria-label", "Speech language");
  const languageLabel = node("label", "Language"); languageLabel.append(language);
  const speakButton = node("button", "Speak with clone"); speakButton.type = "submit";
  audition.append(voiceLabel, textLabel, languageLabel, speakButton);
  const list = node("ul"); list.setAttribute("aria-label", "Registered cloned voices");
  root.replaceChildren(title, status, connect, notice, upload, form, audition, list);

  async function refresh() {
    const backend = await api("/api/clone-studio/status");
    connect.hidden = !backend.enabled;
    connect.textContent = backend.ready ? "Reconnect Base backend" : "Connect Base backend";
    const [inventory, registry] = backend.ready ? await Promise.all([
      api("/api/assets"), api("/api/clone-studio/voices")
    ]) : [{active: []}, {voices: []}];
    status.textContent = backend.ready ? `Local Base model ready. Reference limit: ${backend.max_reference_seconds} seconds. Performance instructions are unsupported.` :
      backend.enabled ? `Local Base model unavailable: ${backend.reason}` : "Voice cloning is disabled by the administrator.";
    const eligible = inventory.active.filter(asset => asset.kind === "reference" && asset.consent_declared === true);
    assets.replaceChildren();
    for (const asset of eligible) {
      const option = node("option", `${asset.title} · ${asset.audio.duration_seconds.toFixed(1)} s`);
      option.value = asset.id; assets.append(option);
    }
    if (!eligible.length) {
      const option = node("option", "Add your own consented reference audio first"); option.value = ""; assets.append(option);
    }
    const registered = new Set(registry.voices.map(voice => voice.name));
    voices.replaceChildren();
    list.replaceChildren();
    for (const voice of registry.voices) {
      const option = node("option", voice.name); option.value = voice.name; voices.append(option);
      const item = node("li", voice.name);
      const remove = node("button", "Remove"); remove.type = "button";
      remove.addEventListener("click", async () => {
        if (window.prompt("Type DELETE to remove this clone voice.") !== "DELETE") return;
        try {
          await api(`/api/clone-studio/voices/${encodeURIComponent(voice.name)}/delete`, {confirmation: "DELETE"});
          await refresh();
        } catch (error) { notify?.(error.message, true); }
      });
      item.append(remove); list.append(item);
    }
    if (!registry.voices.length) {
      const empty = node("li", backend.ready ? "No clone voices registered." : "Voice inventory not loaded."); list.append(empty);
    }
    const unavailable = !backend.ready;
    for (const control of [register, assets, transcript, registerConsent, speakButton, voices, text, language]) control.disabled = unavailable;
    register.disabled = unavailable || !eligible.length;
    speakButton.disabled = unavailable || !registered.size;
    if (typeof uploadReference !== "function") upload.hidden = true;
    else uploadButton.disabled = unavailable;
  }

  connect.addEventListener("click", async () => {
    connect.disabled = true;
    try {
      await api("/api/clone-studio/connect", {});
      await refresh();
    } catch (error) { notify?.(error.message, true); }
    finally { connect.disabled = false; }
  });

  upload.addEventListener("submit", async event => {
    event.preventDefault();
    if (!file.files[0] || !ownVoice.checked) { notify?.("Select audio and confirm it is your own voice.", true); return; }
    try {
      await uploadReference(file.files[0], true);
      file.value = "";
      ownVoice.checked = false;
      await refresh();
      notify?.("Consent-marked reference audio added.");
    } catch (error) { notify?.(error.message, true); }
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!assets.value || !registerConsent.checked) { notify?.("Select eligible audio and confirm your consent.", true); return; }
    try {
      await api("/api/clone-studio/voices", {asset_id: assets.value, ref_text: transcript.value.trim(), consent: true});
      registerConsent.checked = false;
      transcript.value = "";
      await refresh();
      notify?.("Your consented reference voice is registered.");
    } catch (error) { notify?.(error.message, true); }
  });
  audition.addEventListener("submit", async event => {
    event.preventDefault();
    if (!voices.value || !text.value.trim()) return;
    try { await speak(text.value.trim(), voices.value, language.value.trim()); }
    catch (error) { notify?.(error.message, true); }
  });
  refresh().catch(error => {status.textContent = "Clone Studio status could not be loaded."; notify?.(error.message, true);});
  return {refresh};
};
