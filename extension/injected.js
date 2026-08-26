/**
 * MAIN-world inject — patches getUserMedia / enumerateDevices before site JS.
 * Virtual device: "EchoVox Virtual Microphone"
 */
(function () {
  if (window.__ECHOVOX_INJECTED__) return;
  window.__ECHOVOX_INJECTED__ = true;

  const DEVICE_ID = "echovox-virtual-mic-001";
  const DEVICE_LABEL = "EchoVox Virtual Microphone";
  let rajOn = false;
  let audioCtx = null;
  let destination = null;
  let nextPlayTime = 0;

  function ensureGraph() {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 48000 });
      destination = audioCtx.createMediaStreamDestination();
      nextPlayTime = audioCtx.currentTime;
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return destination.stream;
  }

  /** Feed Int16 mono PCM @ 16kHz into virtual mic (resample to ctx rate). */
  function feedPcm16k(int16Buf) {
    if (!rajOn) return;
    const stream = ensureGraph();
    const samples = new Int16Array(int16Buf);
    if (!samples.length) return;
    const inRate = 16000;
    const outRate = audioCtx.sampleRate;
    const ratio = outRate / inRate;
    const outLen = Math.floor(samples.length * ratio);
    const buffer = audioCtx.createBuffer(1, Math.max(1, outLen), outRate);
    const ch = buffer.getChannelData(0);
    for (let i = 0; i < outLen; i++) {
      const src = i / ratio;
      const i0 = Math.floor(src);
      const i1 = Math.min(i0 + 1, samples.length - 1);
      const f = src - i0;
      const a = samples[i0] / 32768;
      const b = samples[i1] / 32768;
      ch[i] = a + (b - a) * f;
    }
    const srcNode = audioCtx.createBufferSource();
    srcNode.buffer = buffer;
    srcNode.connect(destination);
    const t = Math.max(audioCtx.currentTime, nextPlayTime);
    srcNode.start(t);
    nextPlayTime = t + buffer.duration;
  }

  window.addEventListener("message", (ev) => {
    if (!ev.data || ev.data.source !== "echovox-ext") return;
    if (ev.data.type === "ECHOVOX_RAJ") {
      rajOn = !!ev.data.on;
      if (rajOn) ensureGraph();
    }
    if (ev.data.type === "ECHOVOX_PCM" && ev.data.pcm) {
      try {
        const bin = atob(ev.data.pcm);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        feedPcm16k(bytes.buffer);
      } catch (e) {
        /* ignore bad chunks */
      }
    }
  });

  const md = navigator.mediaDevices;
  if (!md) return;
  const origEnum = md.enumerateDevices.bind(md);
  const origGum = md.getUserMedia.bind(md);

  md.enumerateDevices = async function () {
    const list = await origEnum();
    if (!rajOn) return list;
    const fake = {
      deviceId: DEVICE_ID,
      groupId: "echovox-group",
      kind: "audioinput",
      label: DEVICE_LABEL,
      toJSON() {
        return this;
      },
    };
    return [...list, fake];
  };

  function wantsEchoVox(constraints) {
    if (!constraints || !constraints.audio) return false;
    if (!rajOn) return false;
    const a = constraints.audio;
    if (a === true) return true; // auto-prefer when Raj ON
    if (typeof a === "object") {
      const id = a.deviceId;
      if (!id) return true; // default mic request → EchoVox
      if (typeof id === "string" && id === DEVICE_ID) return true;
      if (id.exact === DEVICE_ID || id.ideal === DEVICE_ID) return true;
      if (Array.isArray(id) && id.includes(DEVICE_ID)) return true;
    }
    return false;
  }

  md.getUserMedia = async function (constraints) {
    if (wantsEchoVox(constraints)) {
      const stream = ensureGraph();
      // Keep video if requested
      if (constraints && constraints.video) {
        const real = await origGum({ video: constraints.video, audio: false });
        const out = new MediaStream();
        stream.getAudioTracks().forEach((t) => out.addTrack(t));
        real.getVideoTracks().forEach((t) => out.addTrack(t));
        return out;
      }
      return stream;
    }
    return origGum(constraints);
  };

  try {
    md.dispatchEvent(new Event("devicechange"));
  } catch (e) {
    /* ignore */
  }

  window.postMessage({ source: "echovox-page", type: "ECHOVOX_INJECT_READY" }, "*");
})();
