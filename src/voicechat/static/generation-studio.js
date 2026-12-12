(() => {
  const states = new WeakMap();
  const quiescent = new Set(["complete", "failed", "cancelled", "interrupted", "asset_importing"]);

  function mount(root, api, exportAsset, onActivity = () => {}) {
    const form = document.createElement("form");
    form.className = "generation-studio";
    const heading = document.createElement("h2");
    heading.textContent = "Generation Studio";
    const text = document.createElement("textarea");
    text.required = true;
    text.maxLength = 16000;
    text.rows = 8;
    text.setAttribute("aria-label", "Text to synthesize");
    const voice = document.createElement("input");
    voice.required = true;
    voice.maxLength = 120;
    voice.placeholder = "Voice name";
    voice.setAttribute("aria-label", "Voice");
    const delivery = document.createElement("input");
    delivery.maxLength = 1000;
    delivery.placeholder = "Delivery instruction (optional)";
    delivery.setAttribute("aria-label", "Delivery instruction");
    const create = document.createElement("button");
    create.type = "submit";
    create.textContent = "Create generation";
    const message = document.createElement("p");
    message.setAttribute("role", "status");
    message.setAttribute("aria-live", "polite");
    const jobs = document.createElement("div");
    jobs.setAttribute("aria-live", "polite");
    form.append(heading, text, voice, delivery, create, message, jobs);
    root.append(form);
    let mounted = true;
    let refreshing = false;
    let timer;
    const rows = new Map();

    function report(error) {
      message.textContent = error && error.message ? error.message : "Generation Studio request failed";
    }

    function schedule() {
      clearTimeout(timer);
      timer = setTimeout(() => {
        timer = undefined;
        refresh();
      }, 1500);
    }

    function show(state) {
      let row = rows.get(state.job_id);
      if (!row) {
        row = document.createElement("section");
        const status = document.createElement("p");
        const resume = document.createElement("button");
        resume.type = "button";
        resume.textContent = "Resume";
        resume.addEventListener("click", async () => {
          try {
            show(await api(`/api/studio/${state.job_id}/resume`, {}));
            schedule();
          } catch (error) { report(error); }
        });
        const stop = document.createElement("button");
        stop.type = "button";
        stop.textContent = "Stop";
        stop.addEventListener("click", async () => {
          try { show(await api(`/api/studio/${state.job_id}/stop`, {})); }
          catch (error) { report(error); }
        });
        const download = document.createElement("button");
        download.type = "button";
        download.textContent = "Download audio";
        download.addEventListener("click", async () => {
          try {
            const current = await api(`/api/studio/${state.job_id}`);
            if (current.asset) await exportAsset(current.asset, "native");
            else report(new Error("Generated audio asset is no longer available"));
          } catch (error) { report(error); }
        });
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Remove job";
        remove.addEventListener("click", async () => {
          if (!window.confirm("Remove this saved job state? Its generated audio asset will not be deleted.")) return;
          try {
            await api(`/api/studio/${state.job_id}/delete`, {});
            row.remove();
            rows.delete(state.job_id);
            if (![...rows.values()].some(item => !quiescent.has(states.get(item)))) clearTimeout(timer);
          } catch (error) { report(error); }
        });
        row.append(status, resume, stop, download, remove);
        jobs.prepend(row);
        rows.set(state.job_id, row);
      }
      row.querySelector("p").textContent = `${state.status}: ${state.completed_segments.length}/${state.total_segments} segments` + (state.error ? ` (${state.error})` : "");
      const buttons = row.querySelectorAll("button");
      buttons[0].hidden = !["interrupted", "failed", "cancelled", "asset_importing"].includes(state.status);
      buttons[1].hidden = quiescent.has(state.status);
      buttons[2].hidden = state.status !== "complete" || state.asset_available === false;
      buttons[3].hidden = !quiescent.has(state.status);
      states.set(row, state.status);
      onActivity([...rows.values()].some(item => !quiescent.has(states.get(item))));
    }
    async function stopAll() {
      try {
        const active = await api("/api/studio");
        const jobsToStop = active.filter(state => ["queued", "running", "cancelling", "finalizing"].includes(state.status));
        const results = await Promise.allSettled(jobsToStop.map(state => api(`/api/studio/${state.job_id}/stop`, {}).then(show)));
        const failed = results.filter(result => result.status === "rejected");
        if (failed.length) throw new Error(`Could not stop ${failed.length} Generation Studio job(s)`);
        await refresh();
      } catch (error) {
        report(error);
        throw error;
      }
    }

    async function refresh() {
      if (!mounted || refreshing) return;
      refreshing = true;
      try {
        const items = await api("/api/studio");
        for (const state of items) show(state);
        if (mounted && [...rows.values()].some(row => !quiescent.has(states.get(row)))) schedule();
        else clearTimeout(timer);
      } catch (error) {
        clearTimeout(timer);
        report(error);
      } finally {
        refreshing = false;
      }
    }

    form.addEventListener("submit", async event => {
      event.preventDefault();
      create.disabled = true;
      message.textContent = "";
      try {
        show(await api("/api/studio", {text: text.value, voice: voice.value, delivery: delivery.value}));
        text.value = "";
        schedule();
      } catch (error) { report(error); }
      finally { create.disabled = false; }
    });
    refresh();
    return {
      stopAll,
      unmount: () => {
        mounted = false;
        clearTimeout(timer);
        form.remove();
      },
    };
  }

  window.GenerationStudio = {mount};
})();
