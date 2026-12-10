"use strict";
window.VoiceProfiles = (() => {
  function create({container, api, catalog, session, selectSessionVoice}) {
    if (!container || typeof api !== "function" || typeof selectSessionVoice !== "function") {
      throw new TypeError("VoiceProfiles needs a container, authenticated API callback and session selector");
    }
    let profiles = [];
    let selected = null;
    let sessionVoice = session?.voice || "";
    const catalogVoices = Array.isArray(catalog) ? catalog : catalog?.voices || session?.voices || [];
    const voices = catalogVoices.map(item => typeof item === "string" ? item : item.name);
    const element = (tag, text = "") => {
      const node = document.createElement(tag);
      if (text) node.textContent = text;
      return node;
    };
    const status = element("p");
    status.setAttribute("role", "status");
    const list = element("ul");
    const form = element("form");
    const preset = element("select");
    preset.setAttribute("aria-label", "Runtime voice preset");
    for (const voice of voices) {
      const option = element("option", voice);
      option.value = voice;
      preset.append(option);
    }
    const name = element("input");
    name.required = true;
    name.maxLength = 120;
    name.setAttribute("aria-label", "Profile name");
    const description = element("input");
    description.maxLength = 4096;
    description.setAttribute("aria-label", "Description");
    const tags = element("input");
    tags.setAttribute("aria-label", "Comma-separated tags");
    const save = element("button", "Save profile");
    save.type = "submit";
    form.append(preset, name, description, tags, save);
    container.replaceChildren(status, form, list);

    function setStatus(text, failed = false) {
      status.textContent = `${text}${sessionVoice ? ` Current session voice: ${sessionVoice}.` : ""}`;
      status.setAttribute("data-error", failed ? "true" : "false");
    }
    function profileUrl(id, suffix = "") {
      return `/api/voice-profiles/${encodeURIComponent(id)}${suffix}`;
    }
    function render() {
      list.replaceChildren();
      for (const profile of profiles) {
        const row = element("li");
        const summary = element("span", `${profile.name} · ${profile.voice || "preset missing"} · ${profile.runtime_status || "unknown"} · ${profile.qualification_status || "unqualified"} · ${profile.provenance_status || "provenance unknown"} · ${profile.lineage?.runtime_id || "runtime unknown"} / ${profile.lineage?.model_revision || "model unknown"} · ${profile.revision}`);
        const activate = element("button", "Use in this session");
        activate.type = "button";
        activate.disabled = !profile.voice || !voices.includes(profile.voice) || profile.runtime_status !== "listed" || profile.provenance_status !== "current";
        activate.addEventListener("click", async () => {
          if (profile.runtime_status !== "listed" || profile.provenance_status !== "current") {
            setStatus("This preset is not from the current runtime and model.", true);
            return;
          }
          try {
            await selectSessionVoice(profile);
            sessionVoice = profile.voice;
            setStatus(`Session voice selected: ${profile.voice}.`);
          } catch (error) { setStatus(error.message, true); }
        });
        const edit = element("button", "Edit labels");
        edit.type = "button";
        edit.addEventListener("click", async () => {
          try {
            selected = null;
            preset.disabled = false;
            selected = await api(profileUrl(profile.item_id));
            name.value = selected.name;
            description.value = selected.description || "";
            tags.value = (selected.tags || []).join(", ");
            preset.value = selected.voice || "";
            preset.disabled = true;
            save.textContent = "Save changes";
            setStatus(`Editing ${selected.name} at ${selected.revision}.`);
          } catch (error) { setStatus(error.message, true); }
        });
        const history = element("button", "History");
        history.type = "button";
        history.addEventListener("click", () => showHistory(profile));
        row.append(summary, activate, edit, history);
        list.append(row);
      }
    }
    async function refresh() {
      try {
        const result = await api("/api/voice-profiles");
        profiles = result.profiles;
        render();
        setStatus(`${profiles.length} saved voice profiles.`);
      } catch (error) { setStatus(error.message, true); }
    }
    async function showHistory(profile) {
      try {
        const result = await api(profileUrl(profile.item_id, "/history"));
        const choices = result.revisions.map(item => `${item.revision} · ${item.name}`).join("; ");
        const target = window.prompt(`Immutable revisions: ${choices}\nEnter revision to restore:`);
        if (!target) return;
        await api(profileUrl(profile.item_id, "/restore"), {expected_revision: profile.revision, revision: target});
        await refresh();
        setStatus(`Restored ${target} as a new revision.`);
      } catch (error) { setStatus(error.message, true); }
    }
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const labels = tags.value.split(",").map(value => value.trim()).filter(Boolean);
      try {
        if (selected) {
          await api(profileUrl(selected.item_id), {expected_revision: selected.revision,
            name: name.value, description: description.value || null, tags: labels});
        } else {
          await api("/api/voice-profiles", {voice: preset.value, name: name.value,
            description: description.value || null, tags: labels});
        }
        selected = null;
        preset.disabled = false;
        save.textContent = "Save profile";
        form.reset();
        await refresh();
      } catch (error) { setStatus(error.message, true); }
    });
    refresh();
    return {refresh};
  }
  return {create};
})();
