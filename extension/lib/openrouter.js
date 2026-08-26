/**
 * OpenRouter STT + clone TTS — runs fully in the browser (no local sidecar).
 * Never log full API keys.
 */
import { int16ToWavBlob, blobToBase64 } from "./wav.js";

const BASE = "https://openrouter.ai/api/v1";
const STT_MODEL = "openai/whisper-large-v3-turbo";
const TTS_MODEL = "fish-audio/s2.1-pro";

function headers(apiKey) {
  return {
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
    "HTTP-Referer": "https://echovox-live.extension",
    "X-Title": "EchoVox Live Browser",
  };
}

export async function sttFromInt16(apiKey, int16, sampleRate = 16000) {
  if (!apiKey) return { ok: false, text: "", error: "missing_key" };
  const wav = int16ToWavBlob(int16, sampleRate);
  const t0 = performance.now();
  // Multipart is the reliable OpenRouter STT path (JSON input_audio also OK).
  const fd = new FormData();
  fd.append("model", STT_MODEL);
  fd.append("language", "en");
  fd.append("response_format", "json");
  fd.append("file", wav, "utt.wav");
  const resp = await fetch(`${BASE}/audio/transcriptions`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "HTTP-Referer": "https://echovox-live.extension",
      "X-Title": "EchoVox Live Browser",
    },
    body: fd,
  });
  const ms = performance.now() - t0;
  if (!resp.ok) {
    return { ok: false, text: "", error: `stt_http_${resp.status}`, stt_ms: ms };
  }
  const j = await resp.json();
  const text = (j.text || "").trim();
  return { ok: !!text, text, stt_ms: ms, error: text ? null : "empty_transcript" };
}

/**
 * @param {string} apiKey
 * @param {string} text
 * @param {Blob|null} enrollWavBlob
 * @returns {Promise<{ok:boolean, pcm:ArrayBuffer|null, error?:string}>}
 */
export async function ttsClonePcm(apiKey, text, enrollWavBlob) {
  if (!apiKey) return { ok: false, pcm: null, error: "missing_key" };
  const input = (text || "").slice(0, 2000);
  if (!input) return { ok: false, pcm: null, error: "empty_text" };

  const payload = {
    model: TTS_MODEL,
    input,
    response_format: "pcm",
  };
  if (enrollWavBlob && enrollWavBlob.size > 0 && enrollWavBlob.size <= 12 * 1024 * 1024) {
    const b64 = await blobToBase64(enrollWavBlob);
    payload.input_references = [
      {
        type: "input_audio",
        input_audio: { data: `data:audio/wav;base64,${b64}` },
      },
    ];
  }

  const resp = await fetch(`${BASE}/audio/speech`, {
    method: "POST",
    headers: headers(apiKey),
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    return { ok: false, pcm: null, error: `tts_http_${resp.status}` };
  }
  const pcm = await resp.arrayBuffer();
  return { ok: pcm.byteLength > 0, pcm, error: pcm.byteLength ? null : "empty_pcm" };
}

export async function cloneUtterance(apiKey, int16, enrollBlob) {
  const stt = await sttFromInt16(apiKey, int16);
  if (!stt.ok) return { ok: false, error: stt.error || "stt_fail", text: "" };
  const tts = await ttsClonePcm(apiKey, stt.text, enrollBlob);
  if (!tts.ok) return { ok: false, error: tts.error || "tts_fail", text: stt.text };
  return { ok: true, text: stt.text, pcm: tts.pcm, stt_ms: stt.stt_ms };
}
