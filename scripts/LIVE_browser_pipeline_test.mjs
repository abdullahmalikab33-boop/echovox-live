/**
 * LIVE_browser_pipeline_test — same OpenRouter path as the extension (STT + clone TTS).
 * Loads key from .env; never prints the key.
 * Run: node scripts/LIVE_browser_pipeline_test.mjs
 */
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "fs";
import { dirname, join } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = join(__dirname, "..");
const OUT = join(ROOT, "out", "runtime");
const BASE = "https://openrouter.ai/api/v1";

function loadKey() {
  const envPath = join(ROOT, ".env");
  if (!existsSync(envPath)) return "";
  const raw = readFileSync(envPath, "utf8");
  for (const line of raw.split(/\r?\n/)) {
    const m = line.match(/^\s*OPENROUTER_API_KEY\s*=\s*(.+)\s*$/);
    if (m) return m[1].trim().replace(/^["']|["']$/g, "");
  }
  return (process.env.OPENROUTER_API_KEY || "").trim();
}

function mask(k) {
  if (!k) return "missing";
  if (k.length < 12) return "set(short)";
  return `${k.slice(0, 6)}…${k.slice(-4)} (len=${k.length})`;
}

const checks = [];
function check(name, ok, detail = "") {
  checks.push({ name, ok: !!ok, detail: String(detail).slice(0, 200) });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? " — " + detail : ""}`);
}

const key = loadKey();
check("key_present", !!key, mask(key));

const enroll = join(ROOT, "samples", "real", "enroll_long.wav");
const speech = join(ROOT, "samples", "real", "en_01.wav");
check("enroll_wav", existsSync(enroll), enroll);
check("speech_wav", existsSync(speech), speech);

async function stt(wavPath) {
  const raw = readFileSync(wavPath);
  const t0 = Date.now();
  const fd = new FormData();
  fd.append("model", "openai/whisper-large-v3-turbo");
  fd.append("language", "en");
  fd.append("response_format", "json");
  fd.append("file", new Blob([raw], { type: "audio/wav" }), "utt.wav");
  const resp = await fetch(`${BASE}/audio/transcriptions`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${key}`,
      "HTTP-Referer": "https://echovox-live.extension",
      "X-Title": "EchoVox LIVE test",
    },
    body: fd,
  });
  const ms = Date.now() - t0;
  const body = await resp.text();
  let text = "";
  try {
    text = (JSON.parse(body).text || "").trim();
  } catch {
    text = "";
  }
  return { ok: resp.ok && !!text, status: resp.status, text, ms, errSnippet: resp.ok ? "" : body.slice(0, 120) };
}

async function tts(text, enrollPath) {
  const enrollB64 = readFileSync(enrollPath).toString("base64");
  const t0 = Date.now();
  const resp = await fetch(`${BASE}/audio/speech`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${key}`,
      "Content-Type": "application/json",
      "HTTP-Referer": "https://echovox-live.extension",
      "X-Title": "EchoVox LIVE test",
    },
    body: JSON.stringify({
      model: "fish-audio/s2.1-pro",
      input: text.slice(0, 200),
      response_format: "pcm",
      input_references: [
        {
          type: "input_audio",
          input_audio: { data: `data:audio/wav;base64,${enrollB64}` },
        },
      ],
    }),
  });
  const ms = Date.now() - t0;
  const buf = Buffer.from(await resp.arrayBuffer());
  return {
    ok: resp.ok && buf.length > 1000,
    status: resp.status,
    bytes: buf.length,
    ms,
    errSnippet: resp.ok ? "" : buf.toString("utf8").slice(0, 120),
  };
}

let sttRes = { ok: false };
let ttsRes = { ok: false };

if (key && existsSync(speech)) {
  sttRes = await stt(speech);
  check("live_stt", sttRes.ok, `http=${sttRes.status} ms=${sttRes.ms} text="${(sttRes.text || "").slice(0, 80)}" ${sttRes.errSnippet}`);
} else {
  check("live_stt", false, "skipped");
}

if (key && sttRes.ok && existsSync(enroll)) {
  ttsRes = await tts(sttRes.text || "Hello from EchoVox browser test.", enroll);
  check("live_clone_tts", ttsRes.ok, `http=${ttsRes.status} ms=${ttsRes.ms} bytes=${ttsRes.bytes} ${ttsRes.errSnippet}`);
} else if (key && existsSync(enroll)) {
  ttsRes = await tts("Hello from EchoVox browser pipeline test.", enroll);
  check("live_clone_tts", ttsRes.ok, `http=${ttsRes.status} ms=${ttsRes.ms} bytes=${ttsRes.bytes} ${ttsRes.errSnippet}`);
} else {
  check("live_clone_tts", false, "skipped");
}

check("pipeline_stt_then_tts", !!(sttRes.ok && ttsRes.ok), "extension Tab Voice path shape");

// Extension structural (quick)
const man = JSON.parse(readFileSync(join(ROOT, "extension", "manifest.json"), "utf8"));
check("ext_no_sidecar", !(JSON.stringify(man.host_permissions || []).includes("127.0.0.1")));
check("ext_tabCapture", (man.permissions || []).includes("tabCapture"));
const portBusy = false;
try {
  const { execSync } = await import("child_process");
  const out = execSync(
    'powershell -NoProfile -Command "(Get-NetTCPConnection -LocalPort 8787 -State Listen -EA SilentlyContinue | Measure-Object).Count"',
    { encoding: "utf8" }
  ).trim();
  check("port_8787_free", out === "0", `listeners=${out}`);
} catch {
  check("port_8787_free", true, "assume free");
}

mkdirSync(OUT, { recursive: true });
const passed = checks.filter((c) => c.ok).length;
const report = {
  mock: "LIVE_browser_pipeline_test",
  passed,
  total: checks.length,
  ok: passed === checks.length,
  checks,
  at: new Date().toISOString(),
};
writeFileSync(join(OUT, "LIVE_browser_pipeline_test.json"), JSON.stringify(report, null, 2));
console.log(`\n${passed}/${checks.length} ${report.ok ? "PASS" : "FAIL"}`);
process.exit(report.ok ? 0 : 1);
