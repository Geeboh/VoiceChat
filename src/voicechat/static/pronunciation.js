(() => {
  function mount(root, api) {
    if (!root || !api) throw new TypeError("Pronunciation controls need a root and API adapter");
    const enabled = root.querySelector("[data-pronunciation-enabled]");
    const source = root.querySelector("[data-pronunciation-source]");
    const replacement = root.querySelector("[data-pronunciation-replacement]");
    const sample = root.querySelector("[data-pronunciation-preview-input]");
    const previewOutput = root.querySelector("[data-pronunciation-preview-output]");
    const rules = root.querySelector("[data-pronunciation-rules]");
    const status = root.querySelector("[data-pronunciation-status]");
    let state;
    let previewedCandidate = null;
    let busy = false;

    function message(text, error = false) {
      if (!status) return;
      status.textContent = text;
      status.setAttribute("role", error ? "alert" : "status");
    }

    function render() {
      if (!state) return;
      if (enabled) {
        enabled.checked = state.enabled;
        enabled.setAttribute("aria-label", "Enable pronunciation lexicon for TTS");
      }
      if (!rules) return;
      rules.replaceChildren();
      for (const rule of state.rules) {
        const item = document.createElement("li");
        const label = document.createElement("span");
        label.textContent = `${rule.source} → ${rule.replacement}`;
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Remove";
        remove.dataset.pronunciationRemove = rule.id;
        remove.setAttribute("aria-label", `Remove pronunciation rule ${rule.source}`);
        item.append(label, remove);
        rules.append(item);
      }
    }

    async function refresh() {
      state = await api.get();
      render();
    }

    async function run(operation) {
      if (busy) return;
      busy = true;
      root.setAttribute("aria-busy", "true");
      try {
        await operation();
      } catch (error) {
        if (error && error.status === 409) {
          try {
            await refresh();
            previewedCandidate = null;
            message("Lexicon changed elsewhere. State refreshed; review and retry.", true);
          } catch (refreshError) {
            message(refreshError.message || "Could not refresh pronunciation lexicon.", true);
          }
        } else {
          message(error && error.message ? error.message : "Pronunciation change failed.", true);
        }
      } finally {
        busy = false;
        root.removeAttribute("aria-busy");
      }
    }

    root.addEventListener("input", event => {
      if (event.target === source || event.target === replacement || event.target === sample) {
        previewedCandidate = null;
      }
    });

    root.addEventListener("click", event => {
      const button = event.target.closest("button");
      if (!button || !root.contains(button)) return;
      if (button.matches("[data-pronunciation-preview]")) {
        event.preventDefault();
        run(async () => {
          const candidateSource = source ? source.value : undefined;
          const candidateReplacement = replacement ? replacement.value : undefined;
          const result = await api.preview(sample ? sample.value : "", candidateSource, candidateReplacement);
          if (previewOutput) previewOutput.textContent = result.text;
          previewedCandidate = candidateSource && candidateReplacement
            ? `${candidateSource}\u0000${candidateReplacement}\u0000${sample ? sample.value : ""}` : null;
          const count = result.matches.reduce((sum, item) => sum + item.matches, 0);
          message(`Preview ready. ${count} match${count === 1 ? "" : "es"}. Saving is still separate.`);
        });
      } else if (button.matches("[data-pronunciation-add]")) {
        event.preventDefault();
        run(async () => {
          const value = `${source.value}\u0000${replacement.value}\u0000${sample ? sample.value : ""}`;
          if (previewedCandidate !== value) throw new Error("Preview this exact rule and sample before saving.");
          state = await api.add(source.value, replacement.value, state.revision);
          previewedCandidate = null;
          if (source) source.value = "";
          if (replacement) replacement.value = "";
          render();
          message("Pronunciation rule saved.");
        });
      }
    });

    root.addEventListener("change", event => {
      if (event.target === enabled) {
        const requested = enabled.checked;
        run(async () => {
          state = await api.setEnabled(requested, state.revision);
          render();
          message(requested ? "Pronunciation lexicon enabled for TTS." : "Pronunciation lexicon disabled.");
        });
      }
    });

    if (rules) {
      rules.addEventListener("click", event => {
        const button = event.target.closest("[data-pronunciation-remove]");
        if (!button) return;
        event.preventDefault();
        run(async () => {
          state = await api.remove(button.dataset.pronunciationRemove, state.revision);
          previewedCandidate = null;
          render();
          message("Pronunciation rule removed.");
        });
      });
    }

    run(async () => {
      await refresh();
      message("Pronunciation lexicon loaded.");
    });
    return {refresh};
  }

  window.PronunciationLexicon = {mount};
})();
