/**
 * Content script — inject MAIN-world patch early; relay messages to/from extension.
 */
(function () {
  const s = document.createElement("script");
  s.src = chrome.runtime.getURL("injected.js");
  s.onload = () => s.remove();
  (document.documentElement || document.head || document.body).appendChild(s);

  // Forward Raj state + PCM from background → page
  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg || !msg.type) return;
    if (msg.type === "ECHOVOX_RAJ" || msg.type === "ECHOVOX_PCM") {
      window.postMessage({ source: "echovox-ext", ...msg }, "*");
    }
  });

  // Page → background (ready)
  window.addEventListener("message", (ev) => {
    if (!ev.data || ev.data.source !== "echovox-page") return;
    if (ev.data.type === "ECHOVOX_INJECT_READY") {
      chrome.runtime.sendMessage({ type: "ECHOVOX_PAGE_READY", url: location.href });
    }
  });

  // Ask current Raj state on load
  chrome.runtime.sendMessage({ type: "ECHOVOX_GET_STATE" }, (st) => {
    if (st && typeof st.rajOn === "boolean") {
      window.postMessage({ source: "echovox-ext", type: "ECHOVOX_RAJ", on: st.rajOn }, "*");
    }
  });
})();
