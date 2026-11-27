function createBeaver(panel, input, announce, activate) {
  const get = (id) => document.getElementById(id);
  const video = get("beaver-video");
  const stage = get("beaver-stage");
  const toggle = get("beaver-toggle");
  const theme = get("beaver-theme");
  const voice = get("beaver-voice");
  const mic = get("beaver-mic");
  const invitation = get("beaver-invitation");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const synth = window.speechSynthesis;
  let playback = 0;
  let timer;
  let speech;
  let closing = false;
  let opened = false;

  function play(state, loop = false, done = null) {
    const sequence = ++playback;
    clearTimeout(timer);
    if (stage.hidden || reducedMotion.matches) {
      video.pause();
      done?.();
      return;
    }
    const finish = () => {
      if (playback !== sequence) return;
      playback++;
      clearTimeout(timer);
      done?.();
    };
    video.loop = loop;
    video.onended = loop ? null : finish;
    video.onerror = finish;
    const src = `/assets/beaver/${state}.mp4`;
    if (video.getAttribute("src") !== src) video.src = src;
    else if (!loop) video.currentTime = 0;
    if (done) timer = setTimeout(finish, 10000);
    video.play().catch(finish);
  }

  function idle() {
    if (panel.open) play("idle", true);
  }

  function stopVoice() {
    if (!speech) return;
    speech.onend = null;
    speech.onerror = null;
    speech = null;
    synth.cancel();
  }

  function say(text, end) {
    stopVoice();
    if (voice.getAttribute("aria-pressed") !== "true") return false;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "ru-RU";
    const localVoice = synth.getVoices().find((option) => option.localService && option.lang.startsWith("ru"));
    if (localVoice) utterance.voice = localVoice;
    utterance.onend = utterance.onerror = () => {
      if (speech !== utterance) return;
      speech = null;
      end();
    };
    speech = utterance;
    synth.speak(utterance);
    return true;
  }

  function close(finish) {
    if (closing) {
      finish();
      return;
    }
    closing = true;
    stopVoice();
    play("goodbye", false, finish);
  }

  function open() {
    opened = true;
    invitation.hidden = true;
    closing = false;
    play("greeting", false, idle);
  }

  function answer(text, farewell, finish) {
    if (!panel.open || closing) return;
    if (farewell) {
      say(text, () => {});
      play("goodbye", false, finish);
      return;
    }
    if (say(text, idle)) play("talking", true);
    else play("talking", false, idle);
  }

  toggle.addEventListener("click", () => {
    stage.hidden = !stage.hidden;
    panel.classList.toggle("chat-without-avatar", stage.hidden);
    toggle.setAttribute("aria-pressed", String(!stage.hidden));
    if (stage.hidden) video.pause();
    else idle();
  });

  if (synth && typeof SpeechSynthesisUtterance === "function") {
    voice.hidden = false;
    voice.addEventListener("click", () => {
      const enabled = voice.getAttribute("aria-pressed") !== "true";
      voice.setAttribute("aria-pressed", String(enabled));
      if (!enabled) {
        stopVoice();
        idle();
      }
    });
  }

  function applyTheme(dark) {
    panel.classList.toggle("chat-dark", dark);
    theme.setAttribute("aria-pressed", String(dark));
  }
  try { applyTheme(localStorage.getItem("softline-chat-theme") === "dark"); } catch { /* Storage is optional in embeds. */ }
  theme.addEventListener("click", () => {
    const dark = !panel.classList.contains("chat-dark");
    applyTheme(dark);
    try { localStorage.setItem("softline-chat-theme", dark ? "dark" : "light"); } catch { /* Keep the theme for this tab. */ }
  });

  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recognition;
  if (Recognition) {
    recognition = new Recognition();
    recognition.lang = "ru-RU";
    recognition.interimResults = true;
    mic.hidden = false;
    recognition.onstart = () => {
      mic.setAttribute("aria-pressed", "true");
      mic.setAttribute("aria-label", "Остановить диктовку");
    };
    recognition.onend = () => {
      mic.setAttribute("aria-pressed", "false");
      mic.setAttribute("aria-label", "Голосовой ввод");
    };
    recognition.onresult = (event) => {
      if (!panel.open) return;
      input.value = Array.from(event.results, (entry) => entry[0].transcript).join(" ").slice(0, input.maxLength);
    };
    recognition.onerror = () => {
      if (panel.open) announce("Диктовка недоступна. Можно написать вопрос.");
    };
    mic.addEventListener("click", () => {
      try {
        if (mic.getAttribute("aria-pressed") === "true") recognition.stop();
        else recognition.start();
      } catch { announce("Диктовка недоступна. Можно написать вопрос."); }
    });
  }

  invitation.addEventListener("click", activate);
  if (document.body.dataset.embed !== "true") {
    setTimeout(() => { if (!opened) invitation.hidden = false; }, 3000);
  }
  panel.addEventListener("close", () => {
    ++playback;
    clearTimeout(timer);
    video.pause();
    stopVoice();
    recognition?.abort();
  });
  return { open, answer, close };
}
