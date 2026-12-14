"use strict";
window.VoicePersonas = (() => {
  function create({container, api, activatePersona, deactivatePersona}) {
    if (!container || typeof api !== "function" ||
        typeof activatePersona !== "function" || typeof deactivatePersona !== "function") {
      throw new TypeError("VoicePersonas needs a container, API callback and session activation callbacks");
    }
    const element = (tag, text = "") => {
      const node = document.createElement(tag);
      if (text) node.textContent = text;
      return node;
    };
    const status = element("p");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    const form = element("form");
    const profile = element("select");
    profile.setAttribute("aria-label", "Saved voice profile");
    const name = element("input");
    name.required = true;
    name.maxLength = 120;
    name.setAttribute("aria-label", "Persona name");
    const description = element("textarea");
    description.maxLength = 4096;
    description.setAttribute("aria-label", "Persona description");
    const personality = element("textarea");
    personality.maxLength = 4096;
    personality.setAttribute("aria-label", "Personality preferences");
    const save = element("button", "Save persona");
    save.type = "submit";
    const deactivate = element("button", "Deactivate persona");
    deactivate.type = "button";
    deactivate.disabled = true;
    const list = element("ul");
    const details = element("p", "Personas describe character preferences. They do not change voice delivery or override user instructions.");
    form.append(profile, name, description, personality, save);
    container.replaceChildren(details, status, form, deactivate, list);

    let personas = [];
    let savedProfiles = [];
    let selected = null;
    let active = null;
    let busy = false;
    let sessionEpoch = 0;
    function syncActive(target) {
      if (target !== null && (!target || typeof target.persona_id !== "string" ||
          !target.persona_id || typeof target.revision !== "string" || !target.revision)) {
        throw new TypeError("Active persona must be null or include persona_id and revision");
      }
      sessionEpoch += 1;
      const previous = active;
      if (target === null) {
        active = null;
        if (previous) setStatus(previous.name ? `Persona deactivated for this session: ${previous.name}.`
          : "Persona deactivated for this session.");
      } else {
        const persona = personas.find(item => item.persona_id === target.persona_id &&
          item.revision === target.revision);
        active = {persona_id: target.persona_id, revision: target.revision, name: persona?.name};
        if (previous?.persona_id !== active.persona_id || previous.revision !== active.revision)
          setStatus(persona ? `Persona active in this session: ${persona.name}.` : "Persona active in this session.");
      }
      deactivate.disabled = busy || !active;
    }

    function setStatus(text, failed = false) {
      status.textContent = text;
      status.setAttribute("data-error", failed ? "true" : "false");
    }
    function personaUrl(id, suffix = "") {
      return `/api/voice-personas/${encodeURIComponent(id)}${suffix}`;
    }
    function renderProfiles() {
      profile.replaceChildren();
      for (const item of savedProfiles) {
        if (item.runtime_status !== "listed" || item.provenance_status !== "current") continue;
        const option = element("option", `${item.name} · ${item.revision}`);
        option.value = JSON.stringify({profile_id: item.item_id, profile_revision: item.revision});
        profile.append(option);
      }
      if (profile.options.length === 0) {
        const empty = element("option", "No available saved profiles");
        empty.value = "";
        profile.append(empty);
      }
      profile.disabled = !!selected;
    }
    async function refreshProfiles() {
      const result = await api("/api/voice-profiles");
      savedProfiles = result.profiles;
      renderProfiles();
    }
    profile.addEventListener("focus", async () => {
      if (busy) return;
      try { await refreshProfiles(); }
      catch (error) { setStatus(error?.message || "Saved profiles could not be loaded.", true); }
    });
    function setBusy(value) {
      busy = value;
      form.querySelectorAll("input,textarea,select,button").forEach(item => { item.disabled = value; });
      if (!value) renderProfiles();
      deactivate.disabled = value || !active;
      list.querySelectorAll("button").forEach(item => { item.disabled = value; });
    }
    function render() {
      list.replaceChildren();
      for (const persona of personas) {
        const row = element("li");
        const summary = element("span", `${persona.name} · ${persona.revision} · profile ${persona.profile_id} ${persona.profile_revision}`);
        const use = element("button", "Activate in this session");
        use.type = "button";
        use.addEventListener("click", async () => {
          if (busy) return;
          setBusy(true);
          const epoch = sessionEpoch;
          try {
            await activatePersona({persona_id: persona.persona_id, revision: persona.revision});
            if (epoch === sessionEpoch) {
              active = {persona_id: persona.persona_id, revision: persona.revision, name: persona.name};
              setStatus(`Persona active in this session: ${persona.name}.`);
            }
          } catch (error) {
            if (epoch === sessionEpoch) setStatus(error?.message || "Persona activation failed.", true);
          } finally { setBusy(false); }
        });
        const edit = element("button", "Revise");
        edit.type = "button";
        edit.addEventListener("click", async () => {
          if (busy) return;
          try {
            selected = await api(personaUrl(persona.persona_id));
            name.value = selected.name;
            description.value = selected.description || "";
            personality.value = selected.personality || "";
            save.textContent = "Save revision";
            renderProfiles();
            setStatus(`Revising ${selected.name} at ${selected.revision}.`);
          } catch (error) { setStatus(error?.message || "Persona could not be loaded.", true); }
        });
        const history = element("button", "History");
        history.type = "button";
        history.addEventListener("click", async () => {
          if (busy) return;
          setBusy(true);
          try {
            const result = await api(personaUrl(persona.persona_id, "/history"));
            const revisions = result.revisions.map(item => `${item.revision} · ${item.name}`).join("; ");
            const target = window.prompt(`Immutable persona revisions: ${revisions}\nEnter revision to restore:`);
            if (!target) return;
            await api(personaUrl(persona.persona_id, "/restore"),
              {expected_revision: persona.revision, revision: target});
            await refresh();
            setStatus(`Restored ${target} as a new persona revision.`);
          } catch (error) { setStatus(error?.message || "Persona restore failed.", true); }
          finally { setBusy(false); }
        });
        row.append(summary, use, edit, history);
        list.append(row);
      }
    }
    async function refresh() {
      try {
        const [personaResult] = await Promise.all([api("/api/voice-personas"), refreshProfiles()]);
        personas = personaResult.personas;
        render();
        setStatus(`${personas.length} saved personas.`);
      } catch (error) { setStatus(error?.message || "Personas could not be loaded.", true); }
    }
    deactivate.addEventListener("click", async () => {
      if (busy || !active) return;
      setBusy(true);
      const target = active;
      const epoch = sessionEpoch;
      try {
        await deactivatePersona({persona_id: target.persona_id, revision: target.revision});
        if (epoch === sessionEpoch) {
          active = null;
          setStatus(target.name ? `Persona deactivated for this session: ${target.name}.`
            : "Persona deactivated for this session.");
        }
      } catch (error) {
        if (epoch === sessionEpoch) setStatus(error?.message || "Persona deactivation failed.", true);
      } finally { setBusy(false); }
    });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (busy) return;
      if (!selected && !profile.value) {
        setStatus("Choose an available saved voice profile first.", true);
        return;
      }
      setBusy(true);
      try {
        const fields = {name: name.value, description: description.value, personality: personality.value};
        if (selected) {
          await api(personaUrl(selected.persona_id), {expected_revision: selected.revision, ...fields});
        } else {
          await api("/api/voice-personas", {...JSON.parse(profile.value), ...fields});
        }
        selected = null;
        form.reset();
        save.textContent = "Save persona";
        await refresh();
      } catch (error) { setStatus(error?.message || "Persona could not be saved.", true); }
      finally { setBusy(false); }
    });
    renderProfiles();
    refresh();
    return {refresh, refreshProfiles, syncActive};
  }
  return {create};
})();
