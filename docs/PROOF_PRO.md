# PROOF_PRO — EchoVox Live

**Single source of truth for engineers.** Clocks measured on Contabo (`vmi3469243`, `/opt/echovox-live`). No invented latency. GUARD: `/opt/elite` present = `True`.

| Field | Value |
| --- | --- |
| Baseline verify UTC | `2026-08-26T03:15:30Z` |
| Retest UTC | `2026-08-26T04:24:03Z` |
| Hostname | `vmi3469243` |
| Root | `/opt/echovox-live` |

---

## 0. Product scorecard

| Capability | Status | Evidence |
| --- | --- | --- |
| Batch pipeline + clone | `VERIFIED` | suites_verified: 11/11 |
| Meeting share matrix | `VERIFIED` | `MEASURED_XVFB` |
| Realtime dual-latch (budget 1000.0ms) | `MET` | 4× ttfa clocks |
| Realtime stability (20-turn) | `VERIFIED` | p50=`708.82` p95=`979.97` |
| Localhost dashboard | `VERIFIED` | `http://127.0.0.1:8787` keys+models+control |

## 1. Stack & reproduce

| Path | STT | Norm | TTS |
| --- | --- | --- | --- |
| Batch | EchoVox whisper.cpp | OpenRouter 8B (EN-skip) | fish-audio/s2.1-pro (+ clone) |
| Realtime | Deepgram Nova-3 / OpenRouter turbo | same | fish PCM / Cartesia-Eleven speed (`ttfa_ms`) |

```bash
cd /opt/echovox-live && bash scripts/one_click_setup.sh
# open http://127.0.0.1:8787 → Save keys → Models → Start
.venv/bin/python live/realtime_twoway.py --dual-latch --budget-ms 1000
.venv/bin/python live/power_verify.py --retest
.venv/bin/python live/build_real_proof.py
```

## 2. Batch baseline clocks

| Metric | Value |
| --- | --- |
| S1 stt_ms | `1470.19` / `1337.55` |
| S1 wer | `0.0` / `0.0` |
| S3 tts_ttfa_ms / total | `827.83` / `1341.62` |
| S4 e2e_ms | `5285.38` |
| S8c/S12 p50 / p95 e2e_ms | `2392.7` / `2663.92` |
| S12 lag_std / cv | `151.31` / `0.0632` |
| S13 clone_tts_ttfa_ms / total | `565.67` / `1040.27` |
| S13 clone_roundtrip_wer | `0.0` |
| S13 source | `https://www.openslr.org/resources/31/dev-clean-2.tar.gz` |
| S13 license | `CC BY 4.0 (LibriSpeech / OpenSLR)` |

## 3. S9 Contabo Xvfb matrix

- status: `MEASURED_XVFB`
- measured: `True`
- evidence: `out/meeting_capture/`
- marker: `ECHOVOX_TRAY_MARKER`

| mode | verdict |
| --- | --- |
| entire_display | `VISIBLE` |
| window_tab_only | `NOT_IN_CAPTURE` |
| webcam_only | `N/A` |

## 4. Dual-latch + streaming stress

- budget_ms: `1000.0`
- dual_latch: `MET`
- optimizations: `vad_trim_stt_upload, whisper-large-v3-turbo_default, http_keepalive, dual_warmup, json_b64_stt_small, symmetric_1s_clips`
- metric: `ttfa_ms` = VAD-end → first TTS byte

| key | ms |
| --- | --- |
| ttfa_ms_ab_run_a | `708.68` |
| ttfa_ms_ab_run_b | `743.94` |
| ttfa_ms_ba_run_a | `730.26` |
| ttfa_ms_ba_run_b | `710.05` |

- stress p50/p95 ttfa_ms: `708.82` / `979.97`

| path | metric | value |
| --- | --- | --- |
| batch S4 | e2e_ms | `5285.38` |
| batch S8c | p50 / p95 | `2392.7` / `2663.92` |

## 5. Detection surface (design facts)

- Batch/streaming lag is measurable; no undetectability marketing.
- Entire display share: tray marker VISIBLE; tab/window crop: NOT_IN_CAPTURE.
- PROCESS_VISIBLE; virtual mic name enumerable when present.
- Dashboard binds 127.0.0.1; API keys last4-only in UI responses.

## 6. Integrity

- SHA256(power_suite.json): `9c42d22672aedad6cc267fbc6767ce66560f20c5b3b26cc726c4508e7a4c0f9c`
- SHA256(retest_suite.json): `a2c89d230ebe642516e1210e31d7b244830a947790d2577329b09755b606f748`
- SHA256(dual_latch.json): `6da38a60f8ac3b46f9b5625d4b01de3659aefc4a881dfd860e7d8aca36e80e91`
- SHA256(s9_matrix.json): `48bd8fbb1131893224fe1460afc8c0606903bdd4b219c9d8e4863c23c94d26e0`
- SHA256(realtime_stress.json): `dc669028684636344852c51764299ca2520fdcc8a85a7578a3b7102dca134388`

- SHA256(proof body above last integrity line): `906b139b460238a3dd5e9e8af726a45c15d0117834c219371764becaae313a50`
