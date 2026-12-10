(() => {
  "use strict";

  const MAX_CLIP_SECONDS = 30;
  const MAX_CLIP_BYTES = 20 * 1024 * 1024;
  const MAX_REVIEWS = 100;
  const ID = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;
  const SHA256 = /^[0-9a-f]{64}$/;
  const CRITERIA = [
    ["naturalness", "Naturalness"],
    ["instruction_adherence", "Instruction adherence"],
    ["speaker_consistency", "Speaker consistency"],
    ["pronunciation_text_accuracy", "Pronunciation / text accuracy"],
    ["conversation_suitability", "Suitability for ongoing conversation"],
  ];

  function mount({ root, catalog = [], fetchAudio, onActivity = () => {} } = {}) {
    if (!root || typeof root.append !== "function") throw new TypeError("root element required");
    if (typeof fetchAudio !== "function") throw new TypeError("fetchAudio callback required");

    const panel = document.createElement("section");
    panel.className = "blind-auditions";
    panel.setAttribute("aria-label", "Blind audio auditions");
    const heading = document.createElement("h2");
    heading.textContent = "Blind auditions";
    const description = document.createElement("p");
    description.textContent = "Compare two generated dry clips without labels. Listen to both before submitting. Ratings are human supplied; no score is calculated.";
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    const begin = document.createElement("button");
    begin.type = "button";
    begin.textContent = "Start new blind comparison";
    const prepare = document.createElement("button");
    prepare.type = "button";
    prepare.textContent = "Prepare blind clips";
    prepare.disabled = true;
    const emergencyStop = document.createElement("button");
    emergencyStop.type = "button";
    emergencyStop.textContent = "Stop auditions";
    const players = document.createElement("div");
    players.className = "blind-auditions__players";
    const ratingToggleLabel = document.createElement("label");
    const ratingToggle = document.createElement("input");
    ratingToggle.type = "checkbox";
    ratingToggle.checked = true;
    ratingToggleLabel.append(ratingToggle, document.createTextNode(" Include participant ratings"));
    const ratings = document.createElement("fieldset");
    const ratingsLegend = document.createElement("legend");
    ratingsLegend.textContent = "Human ratings (1–5 for each clip)";
    ratings.append(ratingsLegend);
    const ratingInputs = { A: {}, B: {} };
    for (const label of ["A", "B"]) {
      const group = document.createElement("fieldset");
      const legend = document.createElement("legend");
      legend.textContent = `Clip ${label}`;
      group.append(legend);
      for (const [key, criterion] of CRITERIA) {
        const field = document.createElement("label");
        field.textContent = criterion;
        const select = document.createElement("select");
        select.setAttribute("aria-label", `Clip ${label}: ${criterion}`);
        select.required = true;
        const blank = document.createElement("option");
        blank.value = "";
        blank.textContent = "Choose rating";
        select.append(blank);
        for (let score = 1; score <= 5; score += 1) {
          const option = document.createElement("option");
          option.value = String(score);
          option.textContent = String(score);
          select.append(option);
        }
        field.append(select);
        group.append(field);
        ratingInputs[label][key] = select;
      }
      ratings.append(group);
    }
    const provenanceLabel = document.createElement("label");
    provenanceLabel.textContent = "Human-supplied provenance";
    const provenance = document.createElement("textarea");
    provenance.required = true;
    provenance.maxLength = 2000;
    provenance.rows = 3;
    provenance.setAttribute("aria-label", "Human-supplied provenance");
    provenanceLabel.append(provenance);
    const notesLabel = document.createElement("label");
    notesLabel.textContent = "Optional notes";
    const notes = document.createElement("textarea");
    notes.maxLength = 4000;
    notes.rows = 3;
    notes.setAttribute("aria-label", "Optional notes");
    notesLabel.append(notes);
    const attestationLabel = document.createElement("label");
    const attestation = document.createElement("input");
    attestation.type = "checkbox";
    attestation.required = true;
    attestationLabel.append(attestation, document.createTextNode(" I listened to both clips and entered any ratings myself."));
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.textContent = "Submit reviewed comparison";
    submit.disabled = true;
    const form = document.createElement("form");
    form.append(ratingToggleLabel, ratings, provenanceLabel, notesLabel, attestationLabel, submit);
    const revealed = document.createElement("section");
    revealed.hidden = true;
    revealed.setAttribute("aria-label", "Revealed clip identities");
    const exportButton = document.createElement("button");
    exportButton.type = "button";
    exportButton.textContent = "Export reviewed comparisons";
    exportButton.hidden = true;
    panel.append(heading, description, status, begin, prepare, emergencyStop, players, form, revealed, exportButton);
    root.append(panel);

    let catalogById = new Map();
    let current = null;
    let request = null;
    let epoch = 0;
    let destroyed = false;
    let reviewNumber = 0;
    const reviews = [];

    function eligible(entry) {
      return entry && entry.kind === "audio" && entry.origin === "generated_audio" &&
        entry.authorized === true && !entry.trashed && !entry.private_reference &&
        entry.dry === true &&
        typeof entry.item_id === "string" && ID.test(entry.item_id) &&
        typeof entry.name === "string" && entry.name.length > 0 && entry.name.length <= 120 &&
        typeof entry.revision === "string" && SHA256.test(entry.revision) &&
        typeof entry.checksum === "string" && SHA256.test(entry.checksum) &&
        Number.isFinite(entry.duration_seconds) && entry.duration_seconds > 0 &&
        entry.duration_seconds <= MAX_CLIP_SECONDS;
    }

    function reportActivity(active) { onActivity(active); }

    function releaseMedia() {
      if (!current) return;
      for (const slot of Object.values(current.slots)) {
        slot.audio.pause();
        slot.audio.removeAttribute("src");
        slot.audio.load();
        if (slot.url) URL.revokeObjectURL(slot.url);
        slot.url = null;
        slot.play.disabled = true;
        slot.audio.hidden = true;
      }
    }

    function releasePlayers() {
      if (!current) return;
      releaseMedia();
      for (const slot of Object.values(current.slots)) slot.audio.remove();
      current = null;
      players.replaceChildren();
      revealed.replaceChildren();
      revealed.hidden = true;
      submit.disabled = true;
      prepare.disabled = true;
    }

    function stop() {
      epoch += 1;
      if (request) {
        request.abort();
        request = null;
      }
      releasePlayers();
      begin.disabled = reviews.length >= MAX_REVIEWS;
      reportActivity(false);
      status.textContent = "Auditions stopped. Start a new comparison to continue.";
    }

    function syncRatings() {
      ratings.hidden = !ratingToggle.checked;
      for (const group of Object.values(ratingInputs)) {
        for (const input of Object.values(group)) input.disabled = !ratingToggle.checked;
      }
    }

    function makeAudioSlot(label, entry) {
      const article = document.createElement("article");
      const title = document.createElement("h3");
      title.textContent = `Clip ${label}`;
      const play = document.createElement("button");
      play.type = "button";
      play.textContent = `Play clip ${label}`;
      play.disabled = true;
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.preload = "metadata";
      audio.hidden = true;
      const slot = { entry, audio, play, url: null, completed: false };
      play.addEventListener("click", () => {
        if (!current || !current.prepared || current.failed || !slot.url) return;
        const playback = audio.play();
        if (playback && typeof playback.catch === "function") playback.catch(() => {
          if (current && slot.url) status.textContent = `Clip ${label} playback was blocked. Use its audio controls to retry.`;
        });
      });
      audio.addEventListener("play", () => {
        if (!current || !current.prepared || current.failed) return;
        for (const other of Object.values(current.slots)) {
          if (other !== slot) other.audio.pause();
        }
        status.textContent = `Playing clip ${label}.`;
        reportActivity(true);
      });
      audio.addEventListener("pause", () => {
        if (current && Object.values(current.slots).every(item => item.audio.paused)) reportActivity(false);
      });
      audio.addEventListener("ended", () => {
        if (!current || current.failed) return;
        slot.completed = true;
        const completed = Object.values(current.slots).filter(item => item.completed).length;
        status.textContent = completed === 2 ? "Both clips played. Complete the human review." : `Clip ${label} played. Listen to the other clip.`;
        submit.disabled = completed !== 2;
        reportActivity(false);
      });
      audio.addEventListener("error", () => {
        if (!current || !slot.url) return;
        current.failed = true;
        releaseMedia();
        submit.disabled = true;
        status.textContent = `Clip ${label} could not be played. Start a new comparison.`;
        reportActivity(false);
      });
      audio.addEventListener("loadedmetadata", () => {
        if (!current || !slot.url) return;
        if (!Number.isFinite(audio.duration) || audio.duration <= 0 || audio.duration > MAX_CLIP_SECONDS) {
          current.failed = true;
          submit.disabled = true;
          status.textContent = `Clip ${label} exceeds the ${MAX_CLIP_SECONDS}-second playback limit or has invalid audio.`;
        }
      });
      article.append(title, play, audio);
      players.append(article);
      return slot;
    }

    function updateCatalog(nextCatalog) {
      const next = new Map();
      for (const entry of Array.isArray(nextCatalog) ? nextCatalog : []) {
        if (eligible(entry) && !next.has(entry.item_id)) next.set(entry.item_id, entry);
      }
      catalogById = next;
      if (current && Object.values(current.slots).some(slot => {
        const latest = catalogById.get(slot.entry.item_id);
        return !latest || latest.revision !== slot.entry.revision || latest.checksum !== slot.entry.checksum;
      })) stop();
    }

    function choosePair() {
      if (reviews.length >= MAX_REVIEWS) {
        begin.disabled = true;
        status.textContent = `Review limit reached (${MAX_REVIEWS}). Export the completed comparisons.`;
        return;
      }
      const entries = [...catalogById.values()];
      if (entries.length < 2) {
        status.textContent = "Two eligible generated dry clips are required.";
        return;
      }
      stop();
      const firstIndex = Math.floor(Math.random() * entries.length);
      const first = entries[firstIndex];
      entries.splice(firstIndex, 1);
      const second = entries[Math.floor(Math.random() * entries.length)];
      const pair = Math.random() < 0.5 ? [first, second] : [second, first];
      current = { slots: { A: null, B: null }, prepared: false, failed: false };
      current.slots.A = makeAudioSlot("A", pair[0]);
      current.slots.B = makeAudioSlot("B", pair[1]);
      prepare.disabled = false;
      status.textContent = "Two clips assigned. Prepare them to begin blind listening.";
      provenance.value = "";
      notes.value = "";
      attestation.checked = false;
      for (const group of Object.values(ratingInputs)) for (const input of Object.values(group)) input.value = "";
      submit.disabled = true;
    }

    function toBlob(payload) {
      if (payload instanceof Blob) {
        if (payload.size > MAX_CLIP_BYTES) throw new Error("Audio exceeds the 20 MiB limit");
        return payload;
      }
      if (payload instanceof ArrayBuffer) {
        if (payload.byteLength > MAX_CLIP_BYTES) throw new Error("Audio exceeds the 20 MiB limit");
        return new Blob([payload], { type: "audio/wav" });
      }
      if (payload instanceof Uint8Array) {
        if (payload.byteLength > MAX_CLIP_BYTES) throw new Error("Audio exceeds the 20 MiB limit");
        return new Blob([payload], { type: "audio/wav" });
      }
      throw new TypeError("fetchAudio must return Blob, ArrayBuffer, or Uint8Array");
    }

    async function prepareClips() {
      if (!current || request || current.prepared || destroyed) return;
      const preparationEpoch = ++epoch;
      const controller = new AbortController();
      request = controller;
      prepare.disabled = true;
      begin.disabled = true;
      status.textContent = "Loading blind clips.";
      reportActivity(true);
      try {
        for (const label of ["A", "B"]) {
          const slot = current.slots[label];
          const bytes = await fetchAudio(slot.entry.item_id, { signal: controller.signal });
          if (destroyed || preparationEpoch !== epoch || controller.signal.aborted || !current || current.failed) return;
          const blob = toBlob(bytes);
          if (!blob.type || !blob.type.startsWith("audio/")) throw new Error("invalid media type");
          const input = await blob.arrayBuffer();
          if (destroyed || preparationEpoch !== epoch || controller.signal.aborted || !current || current.failed) return;
          const digest = await crypto.subtle.digest("SHA-256", input);
          if (destroyed || preparationEpoch !== epoch || controller.signal.aborted || !current || current.failed) return;
          const checksum = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, "0")).join("");
          if (checksum !== slot.entry.checksum) throw new Error("checksum mismatch");
          slot.url = URL.createObjectURL(blob);
          slot.audio.src = slot.url;
          slot.audio.hidden = false;
        }
        if (destroyed || preparationEpoch !== epoch || controller.signal.aborted || !current || current.failed) return;
        current.prepared = true;
        for (const slot of Object.values(current.slots)) slot.play.disabled = false;
        status.textContent = "Clips ready. Play both clips to submit a review.";
      } catch (error) {
        if (!controller.signal.aborted && preparationEpoch === epoch && current) {
          current.failed = true;
          releaseMedia();
          status.textContent = "Blind clips could not be verified or loaded. Start a new comparison.";
        }
      } finally {
        if (request === controller) {
          request = null;
          begin.disabled = reviews.length >= MAX_REVIEWS;
          reportActivity(false);
        }
      }
    }

    function ratingRecord() {
      if (!ratingToggle.checked) return null;
      const result = {};
      for (const label of ["A", "B"]) {
        result[label] = {};
        for (const [key] of CRITERIA) {
          const value = ratingInputs[label][key].value;
          if (!/^[1-5]$/.test(value)) return null;
          result[label][key] = Number(value);
        }
      }
      return result;
    }

    function revealReview(review) {
      const title = document.createElement("h3");
      title.textContent = "Clip identities revealed after submission";
      const list = document.createElement("dl");
      for (const label of ["A", "B"]) {
        const asset = review.assignment[label];
        const term = document.createElement("dt");
        term.textContent = `Clip ${label}`;
        const detail = document.createElement("dd");
        detail.textContent = `${asset.name} · ${asset.item_id} · SHA-256 ${asset.checksum}`;
        list.append(term, detail);
      }
      revealed.replaceChildren(title, list);
      revealed.hidden = false;
    }

    form.addEventListener("submit", event => {
      event.preventDefault();
      if (reviews.length >= MAX_REVIEWS) {
        status.textContent = `Review limit reached (${MAX_REVIEWS}).`;
        return;
      }
      if (!current || !current.prepared || current.failed || !Object.values(current.slots).every(slot => slot.completed)) {
        status.textContent = "Play both clips completely before submitting.";
        return;
      }
      if (!form.reportValidity()) {
        status.textContent = "Complete required human provenance, attestation, and ratings before submitting.";
        return;
      }
      const score = ratingRecord();
      if (ratingToggle.checked && !score) {
        status.textContent = "Enter a 1–5 human rating for every criterion on both clips.";
        return;
      }
      const assignment = {};
      for (const label of ["A", "B"]) {
        const entry = current.slots[label].entry;
        assignment[label] = { item_id: entry.item_id, checksum: entry.checksum, name: entry.name };
      }
      const review = {
        comparison_id: `review-${++reviewNumber}`,
        reviewed_at: new Date().toISOString(),
        provenance: provenance.value.trim(),
        human_attested: true,
        ratings: score,
        notes: notes.value.trim(),
        assignment,
      };
      if (!review.provenance) {
        provenance.setCustomValidity("Enter human-supplied provenance.");
        provenance.reportValidity();
        return;
      }
      provenance.setCustomValidity("");
      reviews.push(review);
      if (reviews.length >= MAX_REVIEWS) begin.disabled = true;
      revealReview(review);
      exportButton.hidden = false;
      submit.disabled = true;
      status.textContent = "Review submitted. Clip identities are now revealed.";
      reportActivity(false);
    });

    function exportReviews() {
      const payload = {
        format: "voicechat.blind-auditions",
        version: 1,
        exported_at: new Date().toISOString(),
        comparisons: reviews.map(review => ({
          comparison_id: review.comparison_id,
          reviewed_at: review.reviewed_at,
          provenance: review.provenance,
          human_attested: review.human_attested,
          ratings: review.ratings,
          notes: review.notes,
          assignment: review.assignment,
        })),
      };
      const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "voicechat-blind-auditions.json";
      link.hidden = true;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    }

    ratingToggle.addEventListener("change", syncRatings);
    provenance.addEventListener("input", () => provenance.setCustomValidity(""));
    begin.addEventListener("click", choosePair);
    prepare.addEventListener("click", prepareClips);
    emergencyStop.addEventListener("click", stop);
    exportButton.addEventListener("click", exportReviews);
    syncRatings();
    updateCatalog(catalog);

    function destroy() {
      if (destroyed) return;
      stop();
      destroyed = true;
      panel.remove();
    }

    return { updateCatalog, stop, destroy };
  }

  window.BlindAuditions = { mount };
})();
