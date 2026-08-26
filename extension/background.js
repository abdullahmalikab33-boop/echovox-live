/**
 * Service worker — 100% browser path (OpenRouter + tabCapture). No sidecar required.
 */
const DEFAULT_STATE = {
  rajOn: false,
  tabVoiceOn: false,
  callMicOn: false,
  connected: true, // browser-native; no WS
  lastError: null,
  lastText: null,
  capturing: false,
  captureKind: null,
  activeTabId: null,
  apiKeySet: false,
  enrollSet: false,
};

let followTabs = false;

async function getState() {
  const s = await chrome.storage.local.get({
    ...DEFAULT_STATE,
    openrouterKey: "",
  });
  return {
    ...DEFAULT_STATE,
    ...s,
    apiKeySet: !!(s.openrouterKey && String(s.openrouterKey).trim()),
    // enrollSet refreshed by popup via IDB message
  };
}

async function setState(partial) {
  const clean = {};
  for (const [k, v] of Object.entries(partial || {})) {
    if (v !== undefined) clean[k] = v;
  }
  if (Object.keys(clean).length) await chrome.storage.local.set(clean);
  return getState();
}

function broadcastToTabs(msg) {
  chrome.tabs.query({}, (tabs) => {
    for (const t of tabs) {
      if (!t.id) continue;
      chrome.tabs.sendMessage(t.id, msg).catch(() => {});
    }
  });
}

async function ensureOffscreen() {
  const exists = await chrome.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"],
  });
  if (exists && exists.length) return;
  await chrome.offscreen.createDocument({
    url: "offscreen.html",
    reasons: ["USER_MEDIA", "AUDIO_PLAYBACK"],
    justification: "Capture mic/tab audio and play clone voice in browser",
  });
  // Let module script bind listeners before first command
  await new Promise((r) => setTimeout(r, 200));
}

async function getApiKey() {
  const s = await chrome.storage.local.get({ openrouterKey: "" });
  return (s.openrouterKey || "").trim();
}

async function startTabVoiceForTab(tabId) {
  const key = await getApiKey();
  if (!key) {
    await setState({ lastError: "Add OpenRouter key in popup" });
    return { ok: false };
  }
  await ensureOffscreen();
  let streamId;
  try {
    streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tabId });
  } catch (e) {
    await setState({
      lastError: "Tab capture needs a click on the EchoVox icon first (Chrome rule).",
    });
    return { ok: false };
  }
  const resp = await chrome.runtime.sendMessage({
    type: "OFFSCREEN_START_TAB",
    streamId,
    tabId,
    apiKey: key,
    route: "speakers",
  });
  if (resp && resp.ok === false) {
    await setState({ lastError: resp.error || "tab_start_fail" });
    return { ok: false };
  }
  await setState({
    capturing: true,
    captureKind: "tab",
    activeTabId: tabId,
    lastError: null,
  });
  return { ok: true };
}

async function startCallMic() {
  const key = await getApiKey();
  if (!key) {
    await setState({ lastError: "Add OpenRouter key in popup" });
    return { ok: false };
  }
  await ensureOffscreen();
  broadcastToTabs({ type: "ECHOVOX_RAJ", on: true });
  const resp = await chrome.runtime.sendMessage({
    type: "OFFSCREEN_START_MIC",
    apiKey: key,
    mode: "mic",
    route: "virtual",
  });
  if (resp && resp.ok === false) {
    await setState({ lastError: resp.error || "mic_start_fail" });
    return { ok: false };
  }
  await setState({ capturing: true, captureKind: "mic", lastError: null });
  return { ok: true };
}

async function stopAll() {
  followTabs = false;
  try {
    await chrome.runtime.sendMessage({ type: "OFFSCREEN_STOP" });
  } catch (e) {
    /* ignore */
  }
  broadcastToTabs({ type: "ECHOVOX_RAJ", on: false });
  await setState({
    rajOn: false,
    tabVoiceOn: false,
    callMicOn: false,
    capturing: false,
    captureKind: null,
    activeTabId: null,
  });
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (msg.type === "ECHOVOX_GET_STATE") {
      const st = await getState();
      sendResponse(st);
      return;
    }
    if (msg.type === "ECHOVOX_SAVE_KEY") {
      const key = (msg.key || "").trim();
      await chrome.storage.local.set({ openrouterKey: key });
      sendResponse({ ok: !!key, apiKeySet: !!key });
      return;
    }
    if (msg.type === "ECHOVOX_SET_ENROLL_FLAG") {
      await chrome.storage.local.set({ enrollSet: !!msg.on });
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === "OFFSCREEN_STATUS") {
      await setState({
        lastError: msg.lastError ?? undefined,
        lastText: msg.lastText ?? undefined,
        capturing: msg.capturing ?? undefined,
        captureKind: msg.captureKind ?? undefined,
        activeTabId: msg.tabId ?? undefined,
      });
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === "ECHOVOX_CLONE_PCM" && msg.pcm) {
      broadcastToTabs({ type: "ECHOVOX_PCM", pcm: msg.pcm });
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === "ECHOVOX_PAGE_READY") {
      const st = await getState();
      if (st.callMicOn || st.rajOn) {
        broadcastToTabs({ type: "ECHOVOX_RAJ", on: true });
      }
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === "ECHOVOX_TAB_VOICE") {
      const on = !!msg.on;
      followTabs = on;
      await setState({ tabVoiceOn: on, rajOn: on || (await getState()).callMicOn });
      if (on) {
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        if (tab && tab.id) await startTabVoiceForTab(tab.id);
        else await setState({ lastError: "No active tab" });
      } else {
        try {
          await chrome.runtime.sendMessage({ type: "OFFSCREEN_STOP" });
        } catch (e) {
          /* ignore */
        }
        const st = await getState();
        if (st.callMicOn) await startCallMic();
        else await setState({ capturing: false, captureKind: null });
      }
      sendResponse(await getState());
      return;
    }
    if (msg.type === "ECHOVOX_CALL_MIC") {
      const on = !!msg.on;
      await setState({ callMicOn: on, rajOn: on || (await getState()).tabVoiceOn });
      if (on) {
        // Prefer tab voice if both — tab capture wins audio graph; call mic alone otherwise
        const st = await getState();
        if (!st.tabVoiceOn) await startCallMic();
        else broadcastToTabs({ type: "ECHOVOX_RAJ", on: true });
      } else {
        broadcastToTabs({ type: "ECHOVOX_RAJ", on: false });
        const st = await getState();
        if (!st.tabVoiceOn) {
          try {
            await chrome.runtime.sendMessage({ type: "OFFSCREEN_STOP" });
          } catch (e) {
            /* ignore */
          }
          await setState({ capturing: false });
        }
      }
      sendResponse(await getState());
      return;
    }
    if (msg.type === "ECHOVOX_SET_RAJ") {
      // Legacy: ON = Tab Voice + Call Mic together
      const on = !!msg.on;
      if (!on) {
        await stopAll();
        sendResponse(await getState());
        return;
      }
      await setState({ rajOn: true, tabVoiceOn: true, callMicOn: true });
      followTabs = true;
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab && tab.id) await startTabVoiceForTab(tab.id);
      broadcastToTabs({ type: "ECHOVOX_RAJ", on: true });
      // Note: tab capture holds offscreen graph; call mic shares clone when user speaks into sites
      // For dual: after tab, also need mic — can't share one MediaStream easily.
      // When Raj ON: prioritize Tab Voice; Call Mic available when Tab Voice off.
      sendResponse(await getState());
      return;
    }
  })();
  return true;
});

chrome.tabs.onActivated.addListener(async (info) => {
  if (!followTabs) return;
  const st = await getState();
  if (!st.tabVoiceOn) return;
  // Re-capture active tab (may require recent user gesture on some Chrome builds)
  try {
    await startTabVoiceForTab(info.tabId);
  } catch (e) {
    await setState({
      lastError: "Switch tab: open EchoVox popup → Tab Voice ON again",
    });
  }
});

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo) => {
  if (!followTabs || changeInfo.status !== "complete") return;
  const st = await getState();
  if (!st.tabVoiceOn || st.activeTabId !== tabId) return;
  try {
    await startTabVoiceForTab(tabId);
  } catch (e) {
    /* ignore */
  }
});
