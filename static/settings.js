(() => {
  const $ = (id) => document.getElementById(id);
  const formMsg = $("formMsg");
  const statusBox = $("statusBox");
  const modelPick = $("modelPick");
  const fastModelPick = $("fastModelPick");

  function fillModels(list, selected, selectEl) {
    const models = Array.isArray(list) ? list.slice() : [];
    if (selected && !models.includes(selected)) models.unshift(selected);
    if (!models.length) {
      ["claude-opus-5", "claude-sonnet-5", "claude-opus-4-8", "claude-haiku-4-5-20251001"].forEach((m) => models.push(m));
    }
    selectEl.innerHTML = models.map((m) =>
      `<option value="${m}" ${m === selected ? "selected" : ""}>${m}</option>`
    ).join("");
  }

  async function ensureLogin() {
    const res = await fetch("/api/auth/status", { credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (!data.logged_in) {
      location.href = "/login?next=/settings";
      return false;
    }
    return true;
  }

  async function loadSettings() {
    formMsg.textContent = "LOADING…";
    const res = await fetch("/api/settings/llm", { credentials: "same-origin" });
    if (res.status === 401) {
      location.href = "/login?next=/settings";
      return false;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      formMsg.textContent = data.error || "LOAD FAILED";
      return false;
    }
    const s = data.settings || {};
    $("baseUrl").value = s.base_url || "https://api.mwapi.dev/v1";
    $("apiKey").value = "";
    $("apiKey").placeholder = s.key_masked
      ? `CURRENT ${s.key_masked} · PASTE TO REPLACE`
      : "PASTE API KEY (sk-…)";
    $("keyMeta").textContent = s.key_source === "settings"
      ? `(SAVED · ${s.key_masked || "SET"})`
      : s.key_source === "secret"
        ? "(APP SECRET BOUND)"
        : "(NO KEY YET)";
    fillModels(s.available_models || [], s.model, modelPick);
    fillModels(s.available_models || [], s.fast_model, fastModelPick);
    statusBox.textContent = JSON.stringify(s.llm_status || {}, null, 2);
    formMsg.textContent = "";
    return true;
  }

  function bodyFromForm(includeKey) {
    const payload = {
      base_url: $("baseUrl").value.trim(),
      model: modelPick.value,
      fast_model: fastModelPick.value,
      keep_existing_key: true,
    };
    const typed = $("apiKey").value; // do not trim key
    if (includeKey && typed) {
      payload.api_key = typed;
      payload.keep_existing_key = false;
    }
    return payload;
  }

  $("logoutBtn").addEventListener("click", async () => {
    await fetch("/api/logout", { method: "POST", credentials: "same-origin" });
    location.href = "/login?next=/settings";
  });

  $("refreshModelsBtn").addEventListener("click", () => {
    formMsg.textContent = "REFRESHING…";
    loadSettings().then((ok) => {
      formMsg.textContent = ok ? "MODELS UPDATED" : "FAILED";
    });
  });

  $("saveBtn").addEventListener("click", async () => {
    formMsg.textContent = "SAVING…";
    const res = await fetch("/api/settings/llm", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyFromForm(true)),
    });
    if (res.status === 401) { location.href = "/login?next=/settings"; return; }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      formMsg.textContent = data.error || "SAVE FAILED";
      return;
    }
    $("apiKey").value = "";
    const s = data.settings || {};
    $("apiKey").placeholder = s.key_masked
      ? `CURRENT ${s.key_masked} · PASTE TO REPLACE`
      : "PASTE API KEY";
    $("keyMeta").textContent = s.has_key ? `(SAVED · ${s.key_masked || "SET"})` : "(NO KEY)";
    formMsg.textContent = "SAVED (ENCRYPTED AT REST)";
  });

  $("testBtn").addEventListener("click", async () => {
    formMsg.textContent = "TESTING…";
    const res = await fetch("/api/settings/llm/test", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyFromForm(true)),
    });
    if (res.status === 401) { location.href = "/login?next=/settings"; return; }
    const data = await res.json().catch(() => ({}));
    statusBox.textContent = JSON.stringify({
      ok: data.ok,
      error: data.error,
      model: data.model,
      protocol: data.protocol,
      mode: data.mode,
      quota: data.quota,
    }, null, 2);
    formMsg.textContent = data.ok ? "CONNECTION OK" : (data.error || "TEST FAILED");
  });

  ensureLogin().then((ok) => { if (ok) loadSettings(); });
})();
