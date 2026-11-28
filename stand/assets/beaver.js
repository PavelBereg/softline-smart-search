function createBeaver(panel, input, announce, activate) {
  const get = (id) => document.getElementById(id);
  const stage = get("beaver-stage");
  const toggle = get("beaver-toggle");
  const voice = get("beaver-voice");
  const mic = get("beaver-mic");
  const invitation = get("beaver-invitation");
  const compactLayout = window.matchMedia("(max-width: 799px)");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const synth = window.speechSynthesis;
  const clips = new Map();
  let visibleClip;
  let pendingClip;
  let playback = 0;
  let timer;
  let speech;
  let closing = false;
  let opened = false;

  function placeAvatar() {
    const target = get(compactLayout.matches ? "chat-welcome" : "chat-grid");
    if (stage.parentElement === target) return;
    const playing = [visibleClip, pendingClip].filter((clip) => clip && !clip.paused);
    target.prepend(stage);
    for (const clip of playing) clip.play().catch(() => {});
  }
  compactLayout.addEventListener("change", placeAvatar);
  placeAvatar();

  function getClip(state) {
    if (clips.has(state)) return clips.get(state);
    const clip = document.createElement("video");
    clip.preload = "auto";
    clip.muted = true;
    clip.playsInline = true;
    clip.src = `./assets/beaver/${state}.mp4?v=2`;
    stage.append(clip);
    clips.set(state, clip);
    return clip;
  }

  function pauseClips() {
    ++playback;
    clearTimeout(timer);
    pendingClip?.pause();
    pendingClip = null;
    visibleClip?.pause();
  }

  function showPoster() {
    pauseClips();
    visibleClip?.classList.remove("is-current");
    visibleClip = null;
  }

  function disableAnimation() {
    showPoster();
    if (closing) panel.close();
  }

  function play(state, loop = false, done = null) {
    if (stage.hidden || reducedMotion.matches) {
      showPoster();
      done?.();
      return;
    }
    const sequence = ++playback;
    clearTimeout(timer);
    const next = getClip(state);
    if (pendingClip && pendingClip !== next) pendingClip.pause();
    pendingClip = next === visibleClip ? null : next;

    const finish = () => {
      if (playback !== sequence) return;
      ++playback;
      clearTimeout(timer);
      if (pendingClip === next) {
        next.pause();
        pendingClip = null;
      }
      done?.();
    };
    next.loop = loop;
    next.onended = loop ? null : finish;
    next.onerror = finish;
    if ((next !== visibleClip || next.paused) && next.currentTime > 0) next.currentTime = 0;

    timer = setTimeout(finish, 3000);
    next.play().then(() => {
      if (playback !== sequence) return;
      pendingClip = null;
      // Не убираем текущий кадр до начала воспроизведения следующего ролика.
      if (visibleClip && visibleClip !== next) {
        visibleClip.classList.remove("is-current");
        visibleClip.pause();
      }
      next.classList.add("is-current");
      visibleClip = next;
      clearTimeout(timer);
      if (done) {
        const duration = Number.isFinite(next.duration) ? next.duration : 8;
        timer = setTimeout(finish, 1000 * (duration - next.currentTime + 1));
      }
      if (state === "greeting" || state === "idle") {
        getClip("idle");
        getClip("talking");
        getClip("goodbye");
      }
    }, finish);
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
      closing = true;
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
    if (stage.hidden) disableAnimation();
    else {
      idle();
      if (compactLayout.matches) stage.scrollIntoView({ block: "nearest" });
    }
  });

  reducedMotion.addEventListener("change", () => {
    if (reducedMotion.matches) disableAnimation();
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
    showPoster();
    stopVoice();
    recognition?.abort();
  });
  return { open, answer, close };
}
