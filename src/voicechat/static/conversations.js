"use strict";
(() => {
  function mount({root, api, getSnapshot, restoreSnapshot, isGenerationActive} = {}) {
    if (!root || typeof api !== "function" || typeof getSnapshot !== "function" ||
        typeof restoreSnapshot !== "function" || typeof isGenerationActive !== "function") {
      throw new TypeError("Conversation mount requires root, api, snapshot callbacks, and generation status");
    }
    const section = document.createElement("section");
    section.className = "saved-conversations";
    const heading = document.createElement("h2");
    heading.textContent = "Saved conversations";
    const contextNote = document.createElement("p");
    contextNote.textContent = "Saved snapshots stay on this device and keep up to 40 turns. The next chat turn sends up to 20 prior completed messages.";
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    const title = document.createElement("input");
    title.type = "text";
    title.maxLength = 120;
    title.setAttribute("aria-label", "Conversation title");
    title.placeholder = "Optional title";
    const search = document.createElement("input");
    search.type = "search";
    search.maxLength = 200;
    search.setAttribute("aria-label", "Search saved conversations");
    const searchButton = document.createElement("button");
    searchButton.type = "button";
    searchButton.textContent = "Search";
    const list = document.createElement("ul");
    const create = document.createElement("button");
    create.type = "button";
    create.textContent = "Save as new";
    const save = document.createElement("button");
    save.type = "button";
    save.textContent = "Save changes";
    save.disabled = true;
    section.append(heading, contextNote, status, title, search, searchButton, create, save, list);
    root.replaceChildren(section);

    let selected = null;
    let selectionRequest = 0;
    let listRequest = 0;
    let currentQuery = "";
    const report = error => { status.textContent = error?.message || "Conversation request failed"; };
    function resetSelection() {
      selectionRequest++;
      listRequest++;
      selected = null;
      save.disabled = true;
    }
    const snapshot = () => {
      const value = getSnapshot();
      if (!value || typeof value !== "object" || !Array.isArray(value.turns)) {
        throw new Error("Conversation snapshot must contain turns");
      }
      return {turns: value.turns};
    };
    const titledSnapshot = () => ({...snapshot(), title: title.value.trim()});
    async function refresh(query = currentQuery) {
      search.value = query;
      const request = ++listRequest;
      const result = query
        ? await api("/api/conversations/search", {query})
        : await api("/api/conversations");
      if (request !== listRequest) return;
      if (!result || !Array.isArray(result.conversations)) throw new Error("Invalid conversation list");
      list.replaceChildren();
      for (const item of result.conversations) {
        const row = document.createElement("li");
        const label = document.createElement("span");
        label.textContent = item.title || `Saved conversation · ${item.turn_count} turns · ${item.updated_at}`;
        const load = document.createElement("button");
        load.type = "button";
        load.textContent = "Load";
        load.addEventListener("click", async () => {
          if (isGenerationActive()) {
            report(new Error("Stop the active generation before loading a conversation"));
            return;
          }
          const request = ++selectionRequest;
          try {
            const record = await api("/api/conversations/load", {conversation_id: item.conversation_id});
            if (request !== selectionRequest) return;
            if (isGenerationActive()) throw new Error("Stop the active generation before loading a conversation");
            await restoreSnapshot(record);
            if (request !== selectionRequest) return;
            title.value = record.title || "";
            selected = {conversation_id: record.conversation_id, revision: record.revision};
            save.disabled = false;
            status.textContent = record.turns.some(turn => turn.interrupted)
              ? "Loaded. Interrupted assistant text is intended text, not confirmed heard speech."
              : "Conversation loaded.";
            await refresh();
          } catch (error) {
            if (request === selectionRequest) report(error);
          }
        });
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Delete";
        remove.addEventListener("click", async () => {
          if (!window.confirm("Delete this saved conversation? This cannot be undone.")) return;
          const request = ++selectionRequest;
          try {
            await api("/api/conversations/delete", {conversation_id: item.conversation_id,
              expected_revision: item.revision, confirmed: true});
            if (request !== selectionRequest) return;
            if (selected?.conversation_id === item.conversation_id) resetSelection();
            status.textContent = "Conversation deleted.";
            await refresh();
          } catch (error) {
            if (request === selectionRequest) report(error);
          }
        });
        const exportButton = document.createElement("button");
        exportButton.type = "button";
        exportButton.textContent = "Export JSON";
        exportButton.addEventListener("click", async () => {
          const request = ++selectionRequest;
          try {
            const record = await api("/api/conversations/load", {conversation_id: item.conversation_id});
            if (request !== selectionRequest) return;
            const blob = new Blob([JSON.stringify(record, null, 2)], {type: "application/json"});
            const url = URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = url;
            link.download = `conversation-${record.conversation_id}.json`;
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 0);
            status.textContent = "Conversation exported as JSON.";
          } catch (error) {
            if (request === selectionRequest) report(error);
          }
        });
        row.append(label, load, remove, exportButton);
        list.append(row);
      }
    }
    searchButton.addEventListener("click", () => refresh(search.value.trim()).catch(report));
    create.addEventListener("click", async () => {
      const request = ++selectionRequest;
      try {
        const record = await api("/api/conversations", titledSnapshot());
        if (request !== selectionRequest) return;
        selected = {conversation_id: record.conversation_id, revision: record.revision};
        save.disabled = false;
        status.textContent = "Conversation saved.";
        await refresh("");
      } catch (error) {
        if (request === selectionRequest) report(error);
      }
    });
    save.addEventListener("click", async () => {
      if (!selected) return;
      const request = ++selectionRequest;
      try {
        const record = await api("/api/conversations/update", {
          conversation_id: selected.conversation_id, expected_revision: selected.revision, ...titledSnapshot()
        });
        if (request !== selectionRequest) return;
        selected = {conversation_id: record.conversation_id, revision: record.revision};
        status.textContent = "Conversation changes saved.";
        await refresh("");
      } catch (error) {
        if (request === selectionRequest) report(error);
      }
    });
    refresh().catch(report);
    return {refresh, resetSelection};
  }
  window.VoiceConversations = {mount};
})();
