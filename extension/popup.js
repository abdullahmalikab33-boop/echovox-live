import { saveEnrollBlob, hasEnroll } from "./lib/idb.js";



async function refresh() {

  const st = await chrome.runtime.sendMessage({ type: "ECHOVOX_GET_STATE" });

  const enrolled = await hasEnroll();

  await chrome.runtime.sendMessage({ type: "ECHOVOX_SET_ENROLL_FLAG", on: enrolled });

  const keyEl = document.getElementById("key");

  if (!keyEl.dataset.touched) {

    const stored = await chrome.storage.local.get({ openrouterKey: "" });

    if (stored.openrouterKey) keyEl.placeholder = "•••• saved (paste to replace)";

  }

  const el = document.getElementById("status");

  el.innerHTML = [

    `<span class="${st.tabVoiceOn ? "ok" : ""}">Tab Voice: ${st.tabVoiceOn ? "ON" : "OFF"}</span>`,

    `<span class="${st.callMicOn ? "ok" : ""}">Call Mic: ${st.callMicOn ? "ON" : "OFF"}</span>`,

    `Key: ${st.apiKeySet ? "set" : "missing"}`,

    `Enroll: ${enrolled ? "ready" : "upload WAV"}`,

    st.capturing ? `Capture: ${st.captureKind || "…"}` : "Capture: idle",

    st.lastText ? `Heard: ${st.lastText}` : "",

    st.lastError ? `Error: ${st.lastError}` : "",

  ]

    .filter(Boolean)

    .join("\n");

}



document.getElementById("key").addEventListener("input", (e) => {

  e.target.dataset.touched = "1";

});



document.getElementById("btnSaveKey").addEventListener("click", async () => {

  const key = document.getElementById("key").value.trim();

  await chrome.runtime.sendMessage({ type: "ECHOVOX_SAVE_KEY", key });

  document.getElementById("key").value = "";

  document.getElementById("key").dataset.touched = "";

  await refresh();

});



document.getElementById("enroll").addEventListener("change", async (e) => {

  const file = e.target.files && e.target.files[0];

  if (!file) return;

  if (file.size > 12 * 1024 * 1024) {

    alert("File too large (max 12MB). Use a short WAV clip.");

    return;

  }

  await saveEnrollBlob(file);

  await chrome.runtime.sendMessage({ type: "ECHOVOX_SET_ENROLL_FLAG", on: true });

  await refresh();

});



document.getElementById("btnTabOn").addEventListener("click", async () => {

  await chrome.runtime.sendMessage({ type: "ECHOVOX_TAB_VOICE", on: true });

  await refresh();

});

document.getElementById("btnTabOff").addEventListener("click", async () => {

  await chrome.runtime.sendMessage({ type: "ECHOVOX_TAB_VOICE", on: false });

  await refresh();

});

document.getElementById("btnMicOn").addEventListener("click", async () => {

  await chrome.runtime.sendMessage({ type: "ECHOVOX_CALL_MIC", on: true });

  await refresh();

});

document.getElementById("btnMicOff").addEventListener("click", async () => {

  await chrome.runtime.sendMessage({ type: "ECHOVOX_CALL_MIC", on: false });

  await refresh();

});

document.getElementById("btnBoth").addEventListener("click", async () => {

  await chrome.runtime.sendMessage({ type: "ECHOVOX_SET_RAJ", on: true });

  await refresh();

});



refresh();

setInterval(refresh, 2000);

