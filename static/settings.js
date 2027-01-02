(() => {
  const $ = (id) => document.getElementById(id);
  const tokenInput = $("adminToken");
  const gateMsg = $("gateMsg");
  const formMsg = $("formMsg");
  const statusBox = $("statusBox");
  const modelPick = $("modelPick");
  const fastModelPick = $("fastModelPick");

  function token() {
    return (tokenInput.value || "").trim();
  }

  function headers() {
    return {
      "Content-Type": "application/json",
      "X-Admin-Token": token(),
    };
  }

  function fillModels(list, selected, selectEl) {
    const models = Array.isArray(list) ? list.slice() : [];
    if (selected && !models.includes(selected)) models.unshift(selected);
    if (!models.length) {
      ["claude-opus-5", "claude-sonnet-5", "claude-opus-4-8", "claude-haiku-4-5-20251001"].forEach((m) => models.push(m));
    }
    selectEl.replaceChildren();
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      if (m === selected) opt.selected = true;
      selectEl.appendChild(opt);
    });
  }

  function showForm() {
    $("gatePanel").classList.add("hidden");
    $("formPanel").classList.remove("hidden");
  }

  async function loadSettings() {
    gateMsg.textContent = "LOADING…";
    const res = await fetch("/api/settings/llm", { headers: headers() });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const wait = data.retry_after ? ` · RETRY IN ${data.retry_after}s` : "";
      gateMsg.textContent = (data.error || "UNLOCK FAILED") + wait;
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
    showForm();
    return true;
  }

  function bodyFromForm(includeKey) {
    const payload = {
      base_url: $("baseUrl").value.trim(),
      model: modelPick.value,
      fast_model: fastModelPick.value,
      keep_existing_key: true,
    };
    const typed = $("apiKey").value.trim();
    if (includeKey && typed) {
      payload.api_key = typed;
      payload.keep_existing_key = false;
    }
    return payload;
  }

  $("unlockBtn").addEventListener("click", () => {
    if (!token()) {
      gateMsg.textContent = "ADMIN TOKEN REQUIRED";
      return;
    }
    loadSettings().catch((err) => {
      gateMsg.textContent = "NETWORK ERROR";
      console.warn(err);
    });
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
      headers: headers(),
      body: JSON.stringify(bodyFromForm(true)),
    });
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
      headers: headers(),
      body: JSON.stringify(bodyFromForm(true)),
    });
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
    if (data.settings) {
      const s = data.settings;
      $("keyMeta").textContent = s.has_key ? `(${s.key_source} · ${s.key_masked || "SET"})` : "(NO KEY)";
      fillModels((data.llm_status && data.llm_status.available_models) || s.available_models || [], s.model, modelPick);
      fillModels((data.llm_status && data.llm_status.available_models) || s.available_models || [], s.fast_model, fastModelPick);
    }
  });
})();
