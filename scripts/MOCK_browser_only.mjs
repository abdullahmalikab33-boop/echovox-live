/**
 * MOCK_browser_only — structural + WAV encode self-test (no network keys required).
 * Run: node scripts/MOCK_browser_only.mjs
 */
import { readFileSync, writeFileSync, mkdirSync } from "fs";
import { dirname, join } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = join(__dirname, "..");
const EXT = join(ROOT, "extension");
const OUT = join(ROOT, "out", "runtime");

const checks = [];
function check(name, ok, detail = "") {
  checks.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? " — " + detail : ""}`);
}

const required = [
  "manifest.json",
  "background.js",
  "offscreen.js",
  "offscreen.html",
  "popup.html",
  "popup.js",
  "lib/wav.js",
  "lib/idb.js",
  "lib/openrouter.js",
  "injected.js",
  "content.js",
];
for (const f of required) {
  try {
    readFileSync(join(EXT, f));
    check(`file:${f}`, true);
  } catch {
    check(`file:${f}`, false, "missing");
  }
}

const man = JSON.parse(readFileSync(join(EXT, "manifest.json"), "utf8"));
check("manifest_mv3", man.manifest_version === 3);
check("perm_tabCapture", (man.permissions || []).includes("tabCapture"));
check("perm_offscreen", (man.permissions || []).includes("offscreen"));
check("host_openrouter", (man.host_permissions || []).some((h) => h.includes("openrouter.ai")));
check("no_localhost_host_required", !(man.host_permissions || []).some((h) => h.includes("127.0.0.1")));
check("version_browser", String(man.version).startsWith("0.2"));

const bg = readFileSync(join(EXT, "background.js"), "utf8");
check("bg_no_sidecar_ws", !bg.includes("ws://127.0.0.1:8787"));
check("bg_tab_voice", bg.includes("ECHOVOX_TAB_VOICE"));
check("bg_tabCapture", bg.includes("tabCapture"));

const off = readFileSync(join(EXT, "offscreen.js"), "utf8");
check("off_openrouter_import", off.includes("cloneUtterance"));
check("off_tab_start", off.includes("OFFSCREEN_START_TAB"));
check("off_no_FRAME_typo", !off.includes("FRAME__MS"));

const or = readFileSync(join(EXT, "lib/openrouter.js"), "utf8");
check("or_stt_endpoint", or.includes("/audio/transcriptions"));
check("or_stt_multipart", or.includes("FormData") && or.includes('append("file"'));
check("or_tts_endpoint", or.includes("/audio/speech"));
check("or_no_key_log", !/console\.(log|info|debug)\([^)]*apiKey/.test(or));

// Inline WAV encode (mirrors extension/lib/wav.js) for MOCK without import maps
function int16ToWavBytes(samples, sampleRate = 16000) {
  const dataSize = samples.length * 2;
  const buf = Buffer.alloc(44 + dataSize);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + dataSize, 4);
  buf.write("WAVE", 8);
  buf.write("fmt ", 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(dataSize, 40);
  for (let i = 0; i < samples.length; i++) buf.writeInt16LE(samples[i], 44 + i * 2);
  return buf;
}
const tone = Int16Array.from({ length: 16000 }, (_, i) => (Math.sin((2 * Math.PI * 440 * i) / 16000) * 8000) | 0);
const wav = int16ToWavBytes(tone);
check("wav_header_riff", wav.slice(0, 4).toString() === "RIFF");
check("wav_size", wav.length === 44 + 16000 * 2);

mkdirSync(OUT, { recursive: true });
const passed = checks.filter((c) => c.ok).length;
const report = {
  mock: "MOCK_browser_only",
  passed,
  total: checks.length,
  ok: passed === checks.length,
  checks,
  at: new Date().toISOString(),
};
writeFileSync(join(OUT, "MOCK_browser_only.json"), JSON.stringify(report, null, 2));
console.log(`\n${passed}/${checks.length} ${report.ok ? "PASS" : "FAIL"}`);
process.exit(report.ok ? 0 : 1);
