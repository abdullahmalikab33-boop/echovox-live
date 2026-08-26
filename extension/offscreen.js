/**
 * Offscreen — mic + active-tab capture, VAD → OpenRouter clone → play / virtual mic.
 * 100% browser path: no localhost sidecar.
 */
import { cloneUtterance } from "./lib/openrouter.js";
import { loadEnrollBlob } from "./lib/idb.js";
import { pcmBytesToBase64 } from "./lib/wav.js";

const RATE = 16000;
const FRAME_MS = 30;
const SILENCE_END_MS = 400;
const PRE_ROLL_MS = 600;
const MIN_UTT_MS = 300;
const MAX_UTT_MS = 7000;

let apiKey = "";
let mode = "off"; // off | mic | tab | both
let busy = false;
let capturing = false;

let mediaStream = null;
let audioCtx = null;
let processor = null;
let tabGain = null;
let playCtx = null;
let playNext = 0;
let capturedTabId = null;

function rmsInt16(samples) {
  let s = 0;
  for (let i = 0; i < samples.length; i++) s += samples[i] * samples[i];
  return Math.sqrt(s / Math.max(1, samples.length));
}

function ensurePlayCtx() {
  if (!playCtx) {
    playCtx = new AudioContext({ sampleRate: RATE });
    playNext = playCtx.currentTime;
  }
  if (playCtx.state === "suspended") playCtx.resume().catch(() => {});
  return playCtx;
}

function playPcm16(arrayBuffer) {
  const ctx = ensurePlayCtx();
  const int16 = new Int16Array(arrayBuffer);
  if (!int16.length) return;
  const buf = ctx.createBuffer(1, int16.length, RATE);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < int16.length; i++) ch[i] = int16[i] / 32768;
  const src = ctx.createBufferSource();
  src.buffer = buf;
  src.connect(ctx.destination);
  const t = Math.max(ctx.currentTime, playNext);
  src.start(t);
  playNext = t + buf.duration;
}

function report(partial) {
  chrome.runtime.sendMessage({ type: "OFFSCREEN_STATUS", ...partial }).catch(() => {});
}

async function processUtterance(int16, route) {
  if (busy || !apiKey) return;
  busy = true;
  try {
    const enroll = await loadEnrollBlob();
    if (!enroll) {
      report({ lastError: "no_enroll — upload clone WAV in popup" });
      return;
    }
    report({ lastError: null, stage: "clone" });
    const result = await cloneUtterance(apiKey, int16, enroll);
    if (!result.ok) {
      report({ lastError: result.error || "clone_fail" });
      return;
    }
    report({ lastText: (result.text || "").slice(0, 120), lastError: null });
    if (route === "speakers" || route === "both") {
      playPcm16(result.pcm);
    }
    if (route === "virtual" || route === "both") {
      chrome.runtime.sendMessage({
        type: "ECHOVOX_CLONE_PCM",
        pcm: pcmBytesToBase64(result.pcm),
      }).catch(() => {});
    }
  } catch (e) {
    report({ lastError: String(e && e.message ? e.message : e) });
  } finally {
    busy = false;
  }
}

function attachVad(sourceNode, route) {
  const bufferSize = 4096;
  processor = audioCtx.createScriptProcessor(bufferSize, 1, 1);
  const bpf = Math.floor((RATE * FRAME_MS) / 1000);
  let ring = [];
  let speech = false;
  let silence = 0;
  let startIdx = 0;
  let frameI = 0;
  let lastSpeech = 0;
  const silenceNeed = Math.max(1, Math.floor(SILENCE_END_MS / FRAME_MS));
  const preFrames = Math.max(1, Math.floor(PRE_ROLL_MS / FRAME_MS));
  const minFrames = Math.max(1, Math.floor(MIN_UTT_MS / FRAME_MS));
  const maxFrames = Math.max(1, Math.floor(MAX_UTT_MS / FRAME_MS));
  let pending = [];

  processor.onaudioprocess = (e) => {
    if (!capturing) return;
    const input = e.inputBuffer.getChannelData(0);
    const int16 = new Int16Array(input.length);
    for (let i = 0; i < input.length; i++) {
      const s = Math.max(-1, Math.min(1, input[i]));
      int16[i] = (s * 32767) | 0;
    }
    pending.push(...int16);
    while (pending.length >= bpf) {
      const frame = pending.splice(0, bpf);
      ring.push(frame);
      const r = rmsInt16(frame);
      const thr = mode === "tab" || mode === "both" ? 350 : 400;
      if (r >= thr) {
        if (!speech) {
          speech = true;
          startIdx = Math.max(0, frameI - preFrames);
        }
        lastSpeech = frameI;
        silence = 0;
      } else if (speech) {
        silence += 1;
        const force = frameI - startIdx >= maxFrames;
        if (silence >= silenceNeed || force) {
          const end = lastSpeech + 1;
          if (end - startIdx >= minFrames) {
            const slices = ring.slice(startIdx, end);
            const total = slices.reduce((n, a) => n + a.length, 0);
            const utt = new Int16Array(total);
            let o = 0;
            for (const sl of slices) {
              utt.set(sl, o);
              o += sl.length;
            }
            processUtterance(utt, route);
          }
          ring = ring.slice(end);
          frameI = 0;
          speech = false;
          silence = 0;
          lastSpeech = 0;
          startIdx = 0;
          continue;
        }
      }
      frameI += 1;
      if (ring.length > Math.floor((RATE * 14) / bpf)) {
        const drop = ring.length - Math.floor((RATE * 14) / bpf);
        ring = ring.slice(drop);
        frameI = Math.max(0, frameI - drop);
        startIdx = Math.max(0, startIdx - drop);
        lastSpeech = Math.max(0, lastSpeech - drop);
      }
    }
  };

  const mute = audioCtx.createGain();
  mute.gain.value = 0;
  sourceNode.connect(processor);
  processor.connect(mute);
  mute.connect(audioCtx.destination);
  tabGain = mute;
}

function tearDownGraph() {
  capturing = false;
  try {
    if (processor) processor.disconnect();
  } catch (e) {
    /* ignore */
  }
  try {
    if (mediaStream) mediaStream.getTracks().forEach((t) => t.stop());
  } catch (e) {
    /* ignore */
  }
  try {
    if (audioCtx) audioCtx.close();
  } catch (e) {
    /* ignore */
  }
  mediaStream = null;
  audioCtx = null;
  processor = null;
  tabGain = null;
  capturedTabId = null;
}

async function startMic(route) {
  tearDownGraph();
  capturing = true;
  mediaStream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  audioCtx = new AudioContext({ sampleRate: RATE });
  const src = audioCtx.createMediaStreamSource(mediaStream);
  attachVad(src, route);
  report({ capturing: true, captureKind: "mic", lastError: null });
}

async function startTab(streamId, tabId, route) {
  tearDownGraph();
  capturing = true;
  capturedTabId = tabId;
  mediaStream = await navigator.mediaDevices.getUserMedia({
    audio: {
      mandatory: {
        chromeMediaSource: "tab",
        chromeMediaSourceId: streamId,
      },
    },
  });
  // Tab audio is muted for the user while captured — we play clone only (not original).
  audioCtx = new AudioContext({ sampleRate: RATE });
  const src = audioCtx.createMediaStreamSource(mediaStream);
  attachVad(src, route);
  report({ capturing: true, captureKind: "tab", tabId, lastError: null });
}

chrome.runtime.onMessage.addListener((msg, _s, sendResponse) => {
  (async () => {
    if (msg.type === "OFFSCREEN_CONFIG") {
      apiKey = (msg.apiKey || "").trim();
      mode = msg.mode || "off";
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === "OFFSCREEN_STOP") {
      tearDownGraph();
      report({ capturing: false });
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === "OFFSCREEN_START_MIC") {
      apiKey = (msg.apiKey || apiKey || "").trim();
      mode = msg.mode || mode || "mic";
      const route = msg.route || "virtual";
      try {
        await startMic(route);
        sendResponse({ ok: true });
      } catch (e) {
        report({ lastError: String(e) });
        sendResponse({ ok: false, error: String(e) });
      }
      return;
    }
    if (msg.type === "OFFSCREEN_START_TAB") {
      apiKey = (msg.apiKey || apiKey || "").trim();
      mode = "tab";
      try {
        await startTab(msg.streamId, msg.tabId, msg.route || "speakers");
        sendResponse({ ok: true });
      } catch (e) {
        report({ lastError: String(e) });
        sendResponse({ ok: false, error: String(e) });
      }
      return;
    }
  })();
  return true;
});
