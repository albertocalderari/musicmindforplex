(() => {
  const duration = 20;
  let active;

  function feedback(message) {
    const status = document.querySelector("[data-preview-feedback]");
    if (status) status.textContent = message;
  }

  function stop() {
    if (!active) return;
    const { audio, button } = active;
    active = undefined;
    button.setAttribute("aria-pressed", "false");
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    feedback("");
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-preview-key]");
    if (!button) return;
    const sameTrack = active?.button === button;
    stop();
    const key = button.dataset.previewKey;
    if (sameTrack || !/^[1-9][0-9]{0,18}$/.test(key)) return;

    const audio = new Audio();
    active = { audio, button };
    button.setAttribute("aria-pressed", "true");
    feedback("Loading preview…");
    const fail = () => {
      if (active?.audio !== audio) return;
      stop();
      feedback("This track could not be previewed.");
    };
    audio.addEventListener("playing", () => {
      if (active?.audio === audio) feedback("");
    });
    audio.addEventListener("timeupdate", () => {
      if (active?.audio === audio && audio.currentTime >= duration) stop();
    });
    audio.addEventListener("ended", () => {
      if (active?.audio === audio) stop();
    });
    audio.addEventListener("error", fail);
    audio.src = "/api/v1/library/tracks/" + key + "/audio";
    audio.play().catch(fail);
  });

  new MutationObserver(() => {
    if (active && !active.button.isConnected) stop();
  }).observe(document.documentElement, { childList: true, subtree: true });
  window.addEventListener("pagehide", stop);
})();
