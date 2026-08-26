const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

const UI_MODE_KEY = "echovox-ui-mode";

function getUiMode() {
  const m = document.documentElement.getAttribute("data-ui-mode");
  return m === "developer" ? "developer" : "premium";
}

function setUiMode(mode) {
  const next = mode === "developer" ? "developer" : "premium";
  document.documentElement.classList.add("mode-switching");
  document.documentElement.setAttribute("data-ui-mode", next);
  try {
    localStorage.setItem(UI_MODE_KEY, next);
  } catch {
    /* ignore quota / private mode */
  }
  $$(".mode-switch [data-mode]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === next);
    btn.setAttribute("aria-pressed", btn.dataset.mode === next ? "true" : "false");
  });
  window.setTimeout(() => document.documentElement.classList.remove("mode-switching"), 240);
}

function initUiMode() {
  let saved = "premium";
  try {
    const v = localStorage.getItem(UI_MODE_KEY);
    if (v === "premium" || v === "developer") saved = v;
  } catch {
    /* ignore */
  }
  setUiMode(saved);
  $$(".mode-switch [data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => setUiMode(btn.dataset.mode));
  });
}

initUiMode();

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return { text: await res.text(), ok: res.ok, status: res.status };
}

function switchTab(name) {
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $$(".panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${name}`));
  if (name === "clone") refreshCloneStatus().catch(() => {});
  if (name === "voice" || name === "listen") refreshDevices().catch(() => {});
  if (name === "control") refreshPreflight().catch(() => {});
}

$$(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));

function fillSelect(el, items, current) {
  el.innerHTML = "";
  for (const it of items) {
    const o = document.createElement("option");
    o.value = it.id;
    o.textContent = it.label || it.id;
    if (it.id === current) o.selected = true;
    el.appendChild(o);
  }
}

async function refreshHealth() {
  try {
    const h = await api("/api/health");
    const pill = $("#healthPill");
    pill.textContent = h.ok ? "ready" : "down";
    pill.classList.toggle("ok", !!h.ok);
  } catch {
    $("#healthPill").textContent = "offline";
  }
}

async function refreshKeys() {
  const s = await api("/api/keys/status");
  $("#keysStatus").textContent = JSON.stringify(s.keys, null, 2);
}

async function refreshStatus() {
  const s = await api("/api/status");
  applyHud(s);
}

function applyHud(s) {
  $("#mRunning").textContent = s.running ? "yes" : "no";
  $("#mMode").textContent = (s.models && s.models.mode) || "—";
  $("#mPid").textContent = s.pid || "—";
  const live = s.live || (s.metrics && s.metrics.live) || {};
  const session = live.session || (s.state && s.state.session) || (s.job_kind === "live" ? "live" : "—");
  if ($("#mSession")) $("#mSession").textContent = session;
  if ($("#mTtfa")) $("#mTtfa").textContent = live.ttfa_ms != null ? `${live.ttfa_ms} ms` : "—";
  if ($("#mP50")) $("#mP50").textContent = live.ttfa_p50_ms != null ? `${live.ttfa_p50_ms} ms` : "—";
  if ($("#mQueue")) {
    $("#mQueue").textContent =
      live.queue_out != null || live.queue_in != null
        ? `out ${live.queue_out ?? 0} / in ${live.queue_in ?? 0}`
        : "—";
  }
  if ($("#mDrops")) $("#mDrops").textContent = live.dropped_utterances != null ? String(live.dropped_utterances) : "—";
  if ($("#listenCaptions")) {
    const cap = [live.last_inbound_text, live.last_listen_text].filter(Boolean).join(" → ");
    if (cap) $("#listenCaptions").textContent = cap;
  }
  const ttfa = (s.metrics && s.metrics.dual_latch) || null;
  const stress = (s.metrics && s.metrics.stress) || null;
  $("#ttfaBox").textContent = JSON.stringify(
    {
      live,
      ttfa,
      stress,
      job_kind: s.job_kind,
      state: s.state,
      heartbeat: s.heartbeat,
    },
    null,
    2
  );
}

async function refreshPreflight() {
  const pf = await api("/api/live/preflight");
  const list = $("#preflightList");
  if (!list) return pf;
  list.innerHTML = "";
  const codes = pf.codes || [];
  const warnings = pf.warnings || [];
  if (pf.ok) {
    const li = document.createElement("li");
    li.className = "ok";
    li.textContent = "All hard checks passed — safe to Start Live";
    list.appendChild(li);
  } else {
    codes.forEach((c) => {
      const li = document.createElement("li");
      li.className = "fail";
      li.textContent = c;
      list.appendChild(li);
    });
  }
  warnings.forEach((w) => {
    const li = document.createElement("li");
    li.className = "warn";
    li.textContent = w;
    list.appendChild(li);
  });
  const box = $("#preflightBox");
  if (box) box.classList.toggle("pass", !!pf.ok);
  if (box) box.classList.toggle("fail", !pf.ok);
  return pf;
}

function fillDeviceSelect(el, items, current, filterFn) {
  if (!el) return;
  el.innerHTML = "";
  const list = (items || []).filter(filterFn || (() => true));
  if (!list.length) {
    const o = document.createElement("option");
    o.value = "";
    o.textContent = "(none detected)";
    el.appendChild(o);
    return;
  }
  for (const it of list) {
    const o = document.createElement("option");
    o.value = it.name;
    const kind = it.kind ? `[${it.kind}] ` : it.is_cable ? "[cable] " : "";
    o.textContent = kind + (it.name || it.label || "");
    if (current && it.name === current) o.selected = true;
    el.appendChild(o);
  }
}

async function refreshDevices() {
  const [devs, cfg, cat, clone] = await Promise.all([
    api("/api/devices"),
    api("/api/live/config"),
    api("/api/models/catalog"),
    api("/api/clone/status").catch(() => ({})),
  ]);
  fillDeviceSelect($("#selMic"), devs.mics, cfg.mic_name);
  const cables = (devs.outputs || []).filter((d) => d.is_cable || d.kind === "cable" || /cable|vb-audio/i.test(d.name || ""));
  fillDeviceSelect($("#selCable"), cables.length ? cables : devs.outputs, cfg.cable_out_name);
  const speakers = (devs.outputs || []).filter((d) => !d.is_cable && d.kind !== "cable");
  fillDeviceSelect($("#selVoiceSpeakers"), speakers, cfg.headphones_name);
  fillDeviceSelect($("#selHeadphones"), speakers, cfg.headphones_name);
  fillDeviceSelect($("#selLoopback"), devs.loopbacks, cfg.loopback_name);
  if ($("#chkListen")) $("#chkListen").checked = cfg.listen_enabled !== false;
  if ($("#selOutMode") && cfg.output_mode) $("#selOutMode").value = cfg.output_mode;
  if ($("#selListenLang") && cat.listen_langs) {
    fillSelect($("#selListenLang"), cat.listen_langs, cfg.listen_lang || "ur");
  }
  if ($("#voiceCloneHint")) {
    $("#voiceCloneHint").textContent = clone.enroll_exists
      ? `Clone active · mics=${(devs.mics || []).length} speakers=${speakers.length} cable=${cables.length}`
      : "No enroll — open Clone tab and record ≥8s before Live Start";
  }
  return { devs, cfg };
}

async function loadModels() {
  const [cat, cur] = await Promise.all([api("/api/models/catalog"), api("/api/models")]);
  fillSelect($("#selMode"), cat.modes, cur.mode);
  fillSelect($("#selStt"), cat.stt, cur.stt);
  fillSelect($("#selLlm"), cat.llm, cur.llm);
  fillSelect($("#selTts"), cat.tts, cur.tts);
  fillSelect($("#selClone"), cat.clone, cur.clone);
  $("#modelsHint").textContent = `Saved mode=${cur.mode} stt=${cur.stt}`;
}

$("#keysForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const body = {};
  for (const [k, v] of fd.entries()) {
    if (String(v).trim()) body[k] = String(v).trim();
  }
  await api("/api/keys", { method: "PUT", body: JSON.stringify(body) });
  e.target.reset();
  await refreshKeys();
});

async function testKey(name) {
  const r = await api("/api/keys/test", { method: "POST", body: JSON.stringify({ name }) });
  $("#keysStatus").textContent = JSON.stringify(r, null, 2);
}
$("#btnTestOr").addEventListener("click", () => testKey("OPENROUTER_API_KEY"));
$("#btnTestDg").addEventListener("click", () => testKey("DEEPGRAM_API_KEY"));

$("#modelsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const body = Object.fromEntries(fd.entries());
  const r = await api("/api/models", { method: "PUT", body: JSON.stringify(body) });
  $("#modelsHint").textContent = `Saved mode=${r.mode} stt=${r.stt}`;
  await refreshStatus();
});

$("#btnStart").addEventListener("click", async () => {
  const mode = ($("#selMode") && $("#selMode").value) || "live";
  const r = await api("/api/control/start", { method: "POST", body: JSON.stringify({ mode }) });
  if (r && r.error === "preflight_fail") {
    await refreshPreflight();
    $("#ttfaBox").textContent = JSON.stringify(r, null, 2);
  }
  await refreshStatus();
});
$("#btnStop").addEventListener("click", async () => {
  await api("/api/control/stop", { method: "POST", body: "{}" });
  await refreshStatus();
});
$("#btnRestart").addEventListener("click", async () => {
  const mode = ($("#selMode") && $("#selMode").value) || undefined;
  await api("/api/control/stop", { method: "POST", body: "{}" });
  await api("/api/control/start", { method: "POST", body: JSON.stringify({ mode }) });
  await refreshStatus();
});
$("#btnReset").addEventListener("click", async () => {
  if (!confirm("Reset session runtime? Keys stay saved.")) return;
  await api("/api/control/reset", { method: "POST", body: JSON.stringify({ include_keys: false }) });
  await refreshStatus();
});

if ($("#btnPreflight")) {
  $("#btnPreflight").addEventListener("click", () => refreshPreflight());
}
if ($("#btnGoClone")) {
  $("#btnGoClone").addEventListener("click", () => switchTab("clone"));
}
if ($("#btnSaveVoice")) {
  $("#btnSaveVoice").addEventListener("click", async () => {
    const body = {
      mic_name: $("#selMic") && $("#selMic").value,
      cable_out_name: $("#selCable") && $("#selCable").value,
      headphones_name: ($("#selVoiceSpeakers") && $("#selVoiceSpeakers").value) || ($("#selHeadphones") && $("#selHeadphones").value),
      output_mode: $("#selOutMode") && $("#selOutMode").value,
    };
    await api("/api/live/config", { method: "PUT", body: JSON.stringify(body) });
    await refreshPreflight();
  });
}
if ($("#btnProbeAudio")) {
  $("#btnProbeAudio").addEventListener("click", async () => {
    const body = {
      mic_name: $("#selMic") && $("#selMic").value,
      speaker_name: ($("#selVoiceSpeakers") && $("#selVoiceSpeakers").value) || ($("#selHeadphones") && $("#selHeadphones").value),
    };
    const r = await api("/api/devices/probe", { method: "POST", body: JSON.stringify(body) });
    if ($("#probeBox")) $("#probeBox").textContent = JSON.stringify(r, null, 2);
  });
}
if ($("#btnSaveListen")) {
  $("#btnSaveListen").addEventListener("click", async () => {
    const body = {
      listen_enabled: $("#chkListen") ? $("#chkListen").checked : true,
      listen_lang: $("#selListenLang") && $("#selListenLang").value,
      loopback_name: $("#selLoopback") && $("#selLoopback").value,
      headphones_name: $("#selHeadphones") && $("#selHeadphones").value,
    };
    await api("/api/live/config", { method: "PUT", body: JSON.stringify(body) });
    await refreshPreflight();
  });
}

$$("[data-verify]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    await api("/api/verify", { method: "POST", body: JSON.stringify({ kind: btn.dataset.verify }) });
    setTimeout(refreshProof, 1500);
    await refreshStatus();
  });
});

async function refreshProof() {
  const p = await api("/api/proof");
  $("#proofBody").textContent = p.body || p.error || "empty";
}

$("#btnRefreshLogs").addEventListener("click", async () => {
  const t = await fetch("/api/logs").then((r) => r.text());
  $("#logBox").textContent = t;
});

/* ── Voice clone tab ── */
const MIN_ENROLL_S = 8;
let mediaRecorder = null;
let mediaChunks = [];
let recStartedAt = 0;
let recTimer = null;

async function refreshCloneStatus() {
  const s = await api("/api/clone/status");
  $("#cloneStatus").textContent = JSON.stringify(
    {
      use_clone: s.use_clone,
      enroll_exists: s.enroll_exists,
      enroll_qc: s.enroll_qc,
      realtime_use_clone_env: s.realtime_use_clone_env,
      active_meta: s.active_meta,
      preview_exists: s.preview_exists,
    },
    null,
    2
  );
  if (s.active_meta && s.active_meta.transcript) {
    $("#cloneTranscript").value = s.active_meta.transcript;
  }
  return s;
}

async function enrollBlob(blob, filename) {
  const fd = new FormData();
  fd.append("file", blob, filename);
  const transcript = ($("#cloneTranscript").value || "").trim();
  if (transcript) fd.append("transcript", transcript);
  const res = await fetch("/api/clone/enroll", { method: "POST", body: fd });
  const data = await res.json().catch(() => ({ ok: false, error: "bad_json", status: res.status }));
  if (data.detail && typeof data.detail === "object") {
    Object.assign(data, data.detail);
  }
  $("#cloneStatus").textContent = JSON.stringify(data, null, 2);
  if (data.ok) {
    $("#cloneDrop").classList.add("flash-ok");
    setTimeout(() => $("#cloneDrop").classList.remove("flash-ok"), 700);
  }
  await refreshCloneStatus();
  return data;
}

function setRecProgress(elapsedS) {
  const pct = Math.min(100, (elapsedS / MIN_ENROLL_S) * 100);
  const bar = $("#cloneRecBar");
  bar.style.width = `${pct}%`;
  $("#cloneRecHint").textContent =
    elapsedS < MIN_ENROLL_S
      ? `Recording… ${elapsedS.toFixed(1)}s / ${MIN_ENROLL_S}s needed`
      : `Recording… ${elapsedS.toFixed(1)}s (ready to stop)`;
}

async function startMic() {
  if (mediaRecorder && mediaRecorder.state === "recording") return;
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  mediaChunks = [];
  const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
    ? "audio/webm;codecs=opus"
    : "audio/webm";
  mediaRecorder = new MediaRecorder(stream, { mimeType: mime });
  mediaRecorder.ondataavailable = (ev) => {
    if (ev.data && ev.data.size) mediaChunks.push(ev.data);
  };
  mediaRecorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    clearInterval(recTimer);
    $("#cloneRecBar").classList.remove("recording");
    $("#btnCloneMic").disabled = false;
    $("#btnCloneStop").disabled = true;
    const blob = new Blob(mediaChunks, { type: mime });
    await enrollBlob(blob, "mic_enroll.webm");
  };
  mediaRecorder.start(250);
  recStartedAt = performance.now();
  $("#cloneRecBar").classList.add("recording");
  $("#btnCloneMic").disabled = true;
  $("#btnCloneStop").disabled = false;
  setRecProgress(0);
  recTimer = setInterval(() => {
    setRecProgress((performance.now() - recStartedAt) / 1000);
  }, 100);
}

function stopMic() {
  if (!mediaRecorder || mediaRecorder.state !== "recording") return;
  mediaRecorder.stop();
}

const drop = $("#cloneDrop");
const fileInput = $("#cloneFile");
drop.addEventListener("click", () => fileInput.click());
drop.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fileInput.click();
  }
});
drop.addEventListener("dragover", (e) => {
  e.preventDefault();
  drop.classList.add("dragover");
});
drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
drop.addEventListener("drop", async (e) => {
  e.preventDefault();
  drop.classList.remove("dragover");
  const f = e.dataTransfer.files && e.dataTransfer.files[0];
  if (f) await enrollBlob(f, f.name || "drop.wav");
});
fileInput.addEventListener("change", async () => {
  const f = fileInput.files && fileInput.files[0];
  if (f) await enrollBlob(f, f.name || "upload.wav");
  fileInput.value = "";
});

$("#btnCloneMic").addEventListener("click", async () => {
  try {
    await startMic();
  } catch (err) {
    $("#cloneStatus").textContent = JSON.stringify(
      { ok: false, error: "mic_denied", detail: String(err && err.message ? err.message : err) },
      null,
      2
    );
  }
});
$("#btnCloneStop").addEventListener("click", stopMic);
$("#btnCloneClear").addEventListener("click", async () => {
  const r = await api("/api/clone/active", { method: "DELETE" });
  $("#cloneStatus").textContent = JSON.stringify(r, null, 2);
  $("#cloneAudio").removeAttribute("src");
  await refreshCloneStatus();
});
$("#btnClonePreview").addEventListener("click", async () => {
  const text = ($("#clonePreviewText").value || "").trim();
  const r = await api("/api/clone/preview", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
  if (r.detail && typeof r.detail === "object") Object.assign(r, r.detail);
  $("#clonePreviewMeta").textContent = JSON.stringify(
    {
      ok: r.ok,
      tts_ttfa_ms: r.tts_ttfa_ms,
      tts_total_ms: r.tts_total_ms,
      http_status: r.http_status,
      error: r.error,
      bytes: r.bytes,
    },
    null,
    2
  );
  if (r.ok && r.preview_url) {
    $("#cloneAudio").src = `${r.preview_url}?t=${Date.now()}`;
    $("#cloneAudio").play().catch(() => {});
  }
});

function connectMetricsSSE() {
  try {
    const es = new EventSource("/api/metrics/stream");
    es.onmessage = (ev) => {
      try {
        const s = JSON.parse(ev.data);
        applyHud(s);
      } catch {
        /* ignore bad frames */
      }
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectMetricsSSE, 5000);
    };
  } catch {
    setInterval(refreshStatus, 4000);
  }
}

(async function init() {
  await refreshHealth();
  await refreshKeys();
  await loadModels();
  await refreshStatus();
  await refreshProof();
  await refreshCloneStatus().catch(() => {});
  await refreshDevices().catch(() => {});
  await refreshPreflight().catch(() => {});
  connectMetricsSSE();
  setInterval(refreshHealth, 15000);
})();
