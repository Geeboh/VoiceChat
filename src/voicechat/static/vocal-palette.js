(() => {
  const EVENTS = ["cough", "sigh", "laughter", "sneeze", "groan", "yell"];
  const MAX_SECONDS = 15;

  function mount(root, api, {stop: sharedStop, exportAsset, onActivity} = {}) {
    if (!root || !api || typeof sharedStop !== "function" || typeof exportAsset !== "function" ||
        (onActivity !== undefined && typeof onActivity !== "function")) {
      throw new TypeError("Vocal Palette requires parent API, shared Stop, and authenticated export callbacks");
    }
    for (const method of ["list", "assets", "profiles", "add", "remove", "resolve"]) {
      if (typeof api[method] !== "function") throw new TypeError(`Vocal Palette API is missing ${method}`);
    }

    const doc = root.ownerDocument;
    const view = doc.defaultView;
    const section = doc.createElement("section");
    section.className = "vocal-palette";
    const heading = doc.createElement("h2");
    heading.textContent = "Vocal Palette";
    const explanation = doc.createElement("p");
    explanation.textContent = "Cached nonverbal events only. These events are not spoken text and do not use a speech or generation fallback.";

    const form = doc.createElement("form");
    const event = doc.createElement("select");
    event.setAttribute("aria-label", "Nonverbal event type");
    for (const value of [...EVENTS, "custom"]) {
      const option = doc.createElement("option");
      option.value = value;
      option.textContent = value === "custom" ? "Custom event label" : value;
      event.append(option);
    }
    const custom = doc.createElement("input");
    custom.type = "text";
    custom.maxLength = 48;
    custom.hidden = true;
    custom.setAttribute("aria-label", "Custom nonverbal event label");
    const assets = doc.createElement("select");
    assets.required = true;
    assets.setAttribute("aria-label", "Licensed generated or recording asset");
    const profiles = doc.createElement("select");
    profiles.setAttribute("aria-label", "Saved voice profile and revision");
    const rights = doc.createElement("input");
    rights.type = "text";
    rights.required = true;
    rights.maxLength = 240;
    rights.placeholder = "License name or explicit playback rights";
    rights.setAttribute("aria-label", "License and playback rights");
    const granted = doc.createElement("input");
    granted.type = "checkbox";
    const grantLabel = doc.createElement("label");
    grantLabel.append(granted, doc.createTextNode(" I confirm I have explicit rights to use this asset for nonverbal playback."));
    const add = doc.createElement("button");
    add.type = "submit";
    add.textContent = "Add association";
    const catalog = doc.createElement("ul");
    catalog.setAttribute("aria-label", "Saved voice-specific nonverbal associations");
    const message = doc.createElement("p");
    message.setAttribute("role", "status");
    message.setAttribute("aria-live", "polite");
    const stopButton = doc.createElement("button");
    stopButton.type = "button";
    stopButton.textContent = "Stop preview";
    form.append(event, custom, assets, profiles, rights, grantLabel, add);
    section.append(heading, explanation, form, stopButton, message, catalog);
    root.append(section);

    let audio = null;
    let objectUrl = null;
    let timer = null;
    let mounted = true;
    let generation = 0;
    let exportController = null;
    let busy = false;

    function report(error) {
      message.textContent = error && error.message ? error.message : "Vocal Palette request failed";
    }

    function setActivity(value) {
      if (busy === value) return;
      busy = value;
      if (onActivity) {
        try { onActivity(value); } catch (error) { report(error); }
      }
    }

    function stop() {
      generation += 1;
      if (exportController) exportController.abort();
      exportController = null;
      setActivity(false);
      if (timer !== null) view.clearTimeout(timer);
      timer = null;
      if (audio) {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
      }
      audio = null;
      if (objectUrl) view.URL.revokeObjectURL(objectUrl);
      objectUrl = null;
      if (mounted) message.textContent = "Preview stopped";
    }

    function requestSharedStop(reason) {
      try {
        const result = sharedStop(reason);
        if (result && typeof result.catch === "function") result.catch(report);
      } catch (error) { report(error); }
    }

    function selectedProfile() {
      const option = profiles.selectedOptions[0];
      return option ? {profile_id: option.value, profile_revision: option.dataset.revision} : null;
    }

    async function refresh() {
      try {
        const [catalogResult, assetResult, profileResult] = await Promise.all([
          api.list(), api.assets(), api.profiles()
        ]);
        catalog.replaceChildren();
        for (const item of catalogResult.items || []) {
          const row = doc.createElement("li");
          const label = item.event.type === "custom" ? item.event.label : item.event.type;
          const description = doc.createElement("span");
          description.textContent = `${label} · ${item.voice.item_id} (${item.voice.revision}) · asset ${item.asset.asset_id}`;
          const preview = doc.createElement("button");
          preview.type = "button";
          preview.textContent = "Preview";
          preview.addEventListener("click", () => play(item));
          const remove = doc.createElement("button");
          remove.type = "button";
          remove.textContent = "Remove";
          remove.addEventListener("click", async () => {
            try {
              stop();
              await api.remove(item.association_id);
              await refresh();
            } catch (error) { report(error); }
          });
          row.append(description, preview, remove);
          catalog.append(row);
        }
        assets.replaceChildren();
        for (const asset of assetResult.items || []) {
          if (!asset || !["generated", "recording"].includes(asset.kind) || !/^[0-9a-f]{32}$/.test(asset.id)) continue;
          const option = doc.createElement("option");
          option.value = asset.id;
          option.textContent = `${asset.title || asset.id} (${asset.kind})`;
          assets.append(option);
        }
        const selected = profiles.value;
        profiles.replaceChildren();
        for (const profile of profileResult.items || []) {
          if (!profile || typeof profile.item_id !== "string" || typeof profile.revision !== "string") continue;
          const option = doc.createElement("option");
          option.value = profile.item_id;
          option.dataset.revision = profile.revision;
          option.textContent = `${profile.name || profile.item_id} (${profile.revision})`;
          profiles.append(option);
        }
        if ([...profiles.options].some(option => option.value === selected)) profiles.value = selected;
        add.disabled = assets.options.length === 0 || profiles.options.length === 0;
        if (assets.options.length === 0) message.textContent = "No eligible generated or recording assets are available";
        else if (profiles.options.length === 0) message.textContent = "No saved voice profiles are available";
      } catch (error) { report(error); }
    }

    async function play(item) {
      stop();
      const profile = selectedProfile();
      if (!profile) {
        report(new Error("Select a saved voice profile before previewing"));
        return;
      }
      const request = generation;
      setActivity(true);
      try {
        const receipt = await api.resolve(item.association_id, profile);
        if (!mounted || request !== generation) return;
        if (!receipt || receipt.record_type !== "nonverbal_event_receipt" ||
            receipt.asset_id !== item.asset.asset_id || !Number.isFinite(receipt.duration_seconds) ||
            receipt.duration_seconds <= 0 || receipt.duration_seconds > MAX_SECONDS) {
          throw new Error("Server returned an invalid nonverbal event receipt");
        }
        const controller = new view.AbortController();
        exportController = controller;
        const blob = await exportAsset(receipt.asset_id, {signal: controller.signal});
        if (exportController === controller) exportController = null;
        if (!mounted || request !== generation) return;
        if (!(blob instanceof view.Blob) || blob.size === 0) throw new Error("Authenticated asset export returned no audio bytes");
        objectUrl = view.URL.createObjectURL(blob);
        audio = new view.Audio(objectUrl);
        const playback = audio;
        timer = view.setTimeout(stop, receipt.duration_seconds * 1000);
        playback.addEventListener("ended", stop, {once: true});
        playback.addEventListener("error", () => {
          if (audio === playback) {
            stop();
            report(new Error("Nonverbal asset playback failed"));
          }
        }, {once: true});
        message.textContent = `Playing ${receipt.event.type === "custom" ? receipt.event.label : receipt.event.type} (${receipt.duration_seconds} seconds)`;
        await playback.play();
      } catch (error) {
        if (request === generation) {
          stop();
          report(error);
        }
      }
    }

    event.addEventListener("change", () => { custom.hidden = event.value !== "custom"; });
    stopButton.addEventListener("click", () => {
      stop();
      requestSharedStop("vocal_palette_preview");
    });
    form.addEventListener("submit", async submitEvent => {
      submitEvent.preventDefault();
      const value = event.value;
      const eventValue = {type: value, label: value === "custom" ? custom.value.trim() : null};
      if (value === "custom" && (!eventValue.label || eventValue.label.length > 48)) {
        report(new Error("Enter a custom event label of at most 48 characters"));
        return;
      }
      if (!granted.checked) {
        report(new Error("Confirm explicit playback rights before adding this asset"));
        return;
      }
      try {
        stop();
        const profile = selectedProfile();
        if (!profile) throw new Error("Select a saved voice profile before adding an association");
        await api.add({event: eventValue, asset_id: assets.value,
                       profile_id: profile.profile_id, profile_revision: profile.profile_revision,
                       grant: {authorized: true, license: rights.value.trim()}});
        rights.value = "";
        granted.checked = false;
        await refresh();
        message.textContent = "Voice-specific event association added";
      } catch (error) { report(error); }
    });

    function unmount() {
      if (!mounted) return;
      stop();
      mounted = false;
      view.removeEventListener("pagehide", pagehide);
      section.remove();
    }
    function pagehide() { stop(); }
    view.addEventListener("pagehide", pagehide);
    refresh();
    return {stop, unmount, refresh};
  }

  window.VocalPalette = {mount};
})();
