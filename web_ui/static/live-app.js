import { VoiceAudioEngine } from "./voice-audio.js?v=20261129b";
import { FLAG_TITLES, SCENARIOS, buildLiveSnapshot, escapeHtml } from "./snapshot-adapter.js?v=20261129b";
import { createAnalyticsController } from "./analytics-view.js?v=20261129b";

const FILLER_LABELS = {
  check_address: "Проверяет базу адресов…",
  recommend_tariffs: "Подбирает тарифы…",
  recalc_post_promo: "Пересчитывает цену после акции…",
  create_ticket: "Оформляет заявку…",
};

const AUTO_TZ_SCENARIOS = {
  "1": [
    "Здравствуйте! Хотим подключить интернет на Комендантском проспекте, дом 17 корпус 1, квартира 42, этаж 5. Работаем из дома вдвоём, одновременные созвоны.",
    "А когда акция закончится, сколько мы будем платить? Нам важно после акции не дороже 800 рублей в месяц.",
    "Давайте, подходит, оформляйте заявку! Завтра днём, меня зовут Анна Иванова, телефон +79991112233.",
  ],
  "2": [
    "Здравствуйте, мне интернет на Парашютную улицу, дом восемнадцать корпус один, работаем из дома вдвоём.",
    "Ой, секунду, это я сейчас тут живу. Переезжаю во второй корпус!",
    "Да, оформите запрос на проверку адреса, меня зовут Илья Петров, телефон +79994445566.",
  ],
};

const params = new URLSearchParams(window.location.search);
const paramState = params.get("state");
const initialScenario =
  paramState === "live"
    ? "live"
    : SCENARIOS.some((s) => s.id === paramState)
    ? paramState
    : "live";

const state = {
  theme: "light",
  view: params.get("view") === "analytics" ? "analytics" : "single",
  scenarioId: initialScenario,
  cleanMode: params.get("clean") === "1",
  actionDone: {},
};

const live = {
  ws: null,
  sessionId: null,
  activeCallerId: "",
  connectionSeq: 0,
  connecting: false,
  connected: false,
  voiceMode: "idle",
  elapsedSec: 0,
  timerHandle: null,
  health: null,
  ttsConfigured: false,
  messages: [],
  interimText: "",
  consultState: null,
  ticket: null,
  audit: null,
  lastCallAnalysis: null,
  callOutcome: null,
  dropped: false,
  resumed: false,
  lastSentText: "",
  lastSentAt: 0,
  speakFallbackTimer: null,
  receivedBinaryAudioThisTurn: false,
  pendingReadyResolve: null,
  pendingReplyResolve: null,
  pendingPlaybackResolve: null,
  pendingOutcomeResolve: null,
  autoRunToken: 0,
};

const el = {
  html: document.documentElement,
  tabSingle: document.getElementById("tabSingle"),
  tabAnalytics: document.getElementById("tabAnalytics"),
  tabBoard: document.getElementById("tabBoard"),
  btnDark: document.getElementById("btnDark"),
  btnLight: document.getElementById("btnLight"),
  singleView: document.getElementById("singleView"),
  analyticsView: document.getElementById("analyticsView"),
  boardView: document.getElementById("boardView"),
  voiceCard: document.getElementById("voiceCard") || document.querySelector('section[data-od-id="orb-and-transcript"]'),
  voiceStatusDot: document.getElementById("voiceStatusDot"),
  voiceLiveMeta: document.getElementById("voiceLiveMeta"),
  scenarioBar: document.getElementById("scenarioBar"),
  callHeadline: document.getElementById("callHeadline"),
  callMeta: document.getElementById("callMeta"),
  transcriptFeed: document.getElementById("transcriptFeed"),
  flagsCounter: document.getElementById("flagsCounter"),
  flagsList: document.getElementById("flagsList"),
  tariffBody: document.getElementById("tariffBody"),
  managerStatus: document.getElementById("managerStatus"),
  managerTable: document.getElementById("managerTable"),
  aiDiagnosisText: document.getElementById("aiDiagnosisText"),
  primaryActionBtn: document.getElementById("primaryActionBtn"),
  copySummaryBtn: document.getElementById("copySummaryBtn"),
  boardGrid: document.getElementById("boardGrid"),
  btnReturnSingle: document.getElementById("btnReturnSingle"),
  cleanModeBtn: document.getElementById("cleanModeBtn"),
  orbCanvas: document.getElementById("orbCanvas"),
  liveDock: document.getElementById("liveDock"),
  liveCallerInput: document.getElementById("liveCallerInput"),
  btnLiveCall: document.getElementById("btnLiveCall"),
  btnLiveMute: document.getElementById("btnLiveMute"),
  btnLiveHangup: document.getElementById("btnLiveHangup"),
  btnLiveRecall: document.getElementById("btnLiveRecall"),
  btnLiveDrop: document.getElementById("btnLiveDrop"),
  btnAutoTz1: document.getElementById("btnAutoTz1"),
  btnAutoTz2: document.getElementById("btnAutoTz2"),
  liveTurnForm: document.getElementById("liveTurnForm"),
  liveTurnInput: document.getElementById("liveTurnInput"),
  btnLiveSend: document.getElementById("btnLiveSend"),
};

const analyticsCtrl = createAnalyticsController({
  onGoToCall: () => setView("single"),
  onOpenAnalytics: () => setView("analytics"),
});

// ─── React Bits Sound Lab–Inspired Glass Silk-Wave Orb ───────────────────────
const orbEngine = (() => {
  if (!el.orbCanvas) {
    return { setMode() {}, setActivity() {}, pulse() {}, setAudioLevel() {} };
  }
  const ctx = el.orbCanvas.getContext("2d");
  const size = el.orbCanvas.width;
  const cx = size / 2;
  const cy = size / 2;
  const R = 220;
  let mode = "voice";
  let activity = "idle";
  let voiceSource = "idle";
  let t = 1.45;
  let burst = 0;
  let hoverEnergy = 0;
  let audioEnergy = 0;
  let targetAudioEnergy = 0;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const PALETTES = {
    voice: {
      rim: "rgba(218, 232, 248, 0.42)",
      rimLight: "rgba(2, 132, 199, 0.34)",
      glow: "rgba(2, 132, 199, 0.14)",
      back: ["#38bdf8", "#818cf8"],
      mid: ["#94a3b8", "#38bdf8"],
      front: ["#f8fafc", "#bae6fd"],
      lightMid: ["#0284c7", "#38bdf8"],
      lightFront: ["#0369a1", "#0ea5e9"],
      speed: 0.026,
      amp: 1.0,
    },
    success: {
      rim: "rgba(186, 246, 234, 0.42)",
      rimLight: "rgba(21, 128, 61, 0.34)",
      glow: "rgba(16, 185, 129, 0.15)",
      back: ["#16a34a", "#38bdf8"],
      mid: ["#34d399", "#0284c7"],
      front: ["#f0fdf4", "#86efac"],
      lightMid: ["#15803d", "#0284c7"],
      lightFront: ["#16a34a", "#10b981"],
      speed: 0.018,
      amp: 0.82,
    },
    calm_warn: {
      rim: "rgba(253, 230, 138, 0.42)",
      rimLight: "rgba(180, 83, 9, 0.30)",
      glow: "rgba(245, 158, 11, 0.14)",
      back: ["#f59e0b", "#64748b"],
      mid: ["#fbbf24", "#94a3b8"],
      front: ["#fffbeb", "#fde68a"],
      lightMid: ["#d97706", "#0284c7"],
      lightFront: ["#b45309", "#f59e0b"],
      speed: 0.014,
      amp: 0.62,
    },
    danger: {
      rim: "rgba(253, 186, 200, 0.42)",
      rimLight: "rgba(190, 18, 60, 0.34)",
      glow: "rgba(225, 29, 72, 0.16)",
      back: ["#fb7185", "#f43f5e"],
      mid: ["#fda4af", "#e11d48"],
      front: ["#fff1f2", "#fecdd3"],
      lightMid: ["#be123c", "#e11d48"],
      lightFront: ["#e11d48", "#fb7185"],
      speed: 0.032,
      amp: 1.15,
    },
    idle: {
      rim: "rgba(210, 218, 232, 0.32)",
      rimLight: "rgba(71, 85, 105, 0.24)",
      glow: "rgba(148, 163, 184, 0.09)",
      back: ["#64748b", "#94a3b8"],
      mid: ["#94a3b8", "#cbd5e1"],
      front: ["#f1f5f9", "#cbd5e1"],
      lightMid: ["#0284c7", "#64748b"],
      lightFront: ["#334155", "#64748b"],
      speed: 0.011,
      amp: 0.42,
    },
  };

  function parseColor(str) {
    if (typeof str !== "string") return [148, 163, 184, 1];
    if (str.startsWith("#")) {
      const hex = str.slice(1);
      const n = hex.length === 3
        ? hex.split("").map((c) => parseInt(c + c, 16))
        : [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
      return [n[0], n[1], n[2], 1];
    }
    const m = str.match(/rgba?\(([^)]+)\)/i);
    if (m) {
      const parts = m[1].split(",").map((v) => parseFloat(v.trim()));
      return [parts[0] || 0, parts[1] || 0, parts[2] || 0, parts[3] === undefined ? 1 : parts[3]];
    }
    return [148, 163, 184, 1];
  }

  function formatRgba(rgba, alphaBoost = 0) {
    const a = Math.max(0, Math.min(1, rgba[3] + alphaBoost));
    return `rgba(${Math.round(rgba[0])}, ${Math.round(rgba[1])}, ${Math.round(rgba[2])}, ${a.toFixed(3)})`;
  }

  function lerp(a, b, f) {
    return a + (b - a) * f;
  }

  function lerpRgba(a, b, f) {
    return [lerp(a[0], b[0], f), lerp(a[1], b[1], f), lerp(a[2], b[2], f), lerp(a[3], b[3], f)];
  }

  function cloneParsedPalette(p) {
    return {
      rim: parseColor(p.rim),
      rimLight: parseColor(p.rimLight),
      glow: parseColor(p.glow),
      back: p.back.map(parseColor),
      mid: p.mid.map(parseColor),
      front: p.front.map(parseColor),
      lightMid: p.lightMid.map(parseColor),
      lightFront: p.lightFront.map(parseColor),
      speed: p.speed,
      amp: p.amp,
    };
  }

  const cur = cloneParsedPalette(PALETTES[mode]);

  function stepPaletteInterpolation(factor) {
    const target = cloneParsedPalette(PALETTES[mode] || PALETTES.voice);
    cur.rim = lerpRgba(cur.rim, target.rim, factor);
    cur.rimLight = lerpRgba(cur.rimLight, target.rimLight, factor);
    cur.glow = lerpRgba(cur.glow, target.glow, factor);
    cur.back = [lerpRgba(cur.back[0], target.back[0], factor), lerpRgba(cur.back[1], target.back[1], factor)];
    cur.mid = [lerpRgba(cur.mid[0], target.mid[0], factor), lerpRgba(cur.mid[1], target.mid[1], factor)];
    cur.front = [lerpRgba(cur.front[0], target.front[0], factor), lerpRgba(cur.front[1], target.front[1], factor)];
    cur.lightMid = [lerpRgba(cur.lightMid[0], target.lightMid[0], factor), lerpRgba(cur.lightMid[1], target.lightMid[1], factor)];
    cur.lightFront = [lerpRgba(cur.lightFront[0], target.lightFront[0], factor), lerpRgba(cur.lightFront[1], target.lightFront[1], factor)];
    cur.speed = lerp(cur.speed, target.speed, factor);
    cur.amp = lerp(cur.amp, target.amp, factor);
  }

  function drawSilkRibbon(cfg) {
    const { phase, freqA, freqB, ampTop, ampBot, thickness, colors, alpha, blurPx, isLight } = cfg;
    const steps = 90;
    const topPts = [];
    const botPts = [];

    for (let i = 0; i <= steps; i++) {
      const u = (i / steps) * 2 - 1;
      const x = cx + u * (R + 6);
      const envelope = 0.22 + 0.78 * Math.pow(Math.cos(u * Math.PI * 0.48), 0.75);
      const yCenter =
        Math.sin(u * freqA + t * 1.15 + phase) * ampTop * envelope +
        Math.cos(u * freqB - t * 0.85 + phase * 1.6) * ampBot * envelope;
      const halfThick =
        thickness *
        (0.35 + 0.65 * Math.pow(Math.cos(u * Math.PI * 0.46), 1.1)) *
        (0.75 + 0.25 * Math.sin(u * 2.6 + t * 1.4 + phase));

      topPts.push([x, cy + yCenter - halfThick]);
      botPts.push([x, cy + yCenter + halfThick]);
    }

    ctx.save();
    if (blurPx > 0 && "filter" in ctx) {
      ctx.filter = `blur(${blurPx}px)`;
    }
    ctx.globalAlpha = alpha;
    ctx.globalCompositeOperation = isLight ? "source-over" : "screen";

    ctx.beginPath();
    ctx.moveTo(topPts[0][0], topPts[0][1]);
    for (let i = 1; i < topPts.length; i++) ctx.lineTo(topPts[i][0], topPts[i][1]);
    for (let i = botPts.length - 1; i >= 0; i--) ctx.lineTo(botPts[i][0], botPts[i][1]);
    ctx.closePath();

    const grad = ctx.createLinearGradient(cx - R, cy - 80, cx + R, cy + 80);
    grad.addColorStop(0, colors[0]);
    grad.addColorStop(0.5, colors[1]);
    grad.addColorStop(1, colors[0]);
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.restore();
  }

  function drawFrame() {
    const isLight = el.html.getAttribute("data-theme") === "light";
    const thinkingRipple = activity === "thinking" ? 0.20 + 0.12 * Math.sin(t * 2.4) : 0;
    const textSpeakingRipple =
      activity === "speaking" && targetAudioEnergy < 0.08 ? 0.16 + 0.12 * Math.sin(t * 2.9) : 0;
    const dynamicAudio = Math.max(audioEnergy, thinkingRipple, textSpeakingRipple);
    const energy = cur.amp + burst * 0.75 + hoverEnergy * 0.22 + dynamicAudio * 0.98;

    ctx.clearRect(0, 0, size, size);

    const auraRadius = R * (1.16 + dynamicAudio * 0.09 + burst * 0.05);
    const outerGlow = ctx.createRadialGradient(cx, cy, R * 0.72, cx, cy, auraRadius);
    outerGlow.addColorStop(0, formatRgba(cur.glow, dynamicAudio * 0.11));
    outerGlow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = outerGlow;
    ctx.beginPath();
    ctx.arc(cx, cy, auraRadius, 0, Math.PI * 2);
    ctx.fill();

    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.clip();

    const bgGrad = ctx.createRadialGradient(cx, cy - R * 0.36, 12, cx, cy, R);
    if (isLight) {
      bgGrad.addColorStop(0, "#ffffff");
      bgGrad.addColorStop(0.58, "#f0f5fc");
      bgGrad.addColorStop(1, "#dbe6f5");
    } else {
      bgGrad.addColorStop(0, "#171c2b");
      bgGrad.addColorStop(0.55, "#0d1019");
      bgGrad.addColorStop(1, "#07090f");
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(cx - R, cy - R, R * 2, R * 2);

    const backColors = (isLight ? cur.lightMid : cur.back).map((c) => formatRgba(c));
    const midColors = (isLight ? cur.lightMid : cur.mid).map((c) => formatRgba(c));
    const frontColors = (isLight ? cur.lightFront : cur.front).map((c) => formatRgba(c));

    drawSilkRibbon({
      phase: 0.3,
      freqA: 2.3,
      freqB: 3.4,
      ampTop: 42 * energy,
      ampBot: 20 * energy,
      thickness: 68 * (0.85 + energy * 0.25),
      colors: backColors,
      alpha: isLight ? 0.18 : 0.36,
      blurPx: 26,
      isLight,
    });

    drawSilkRibbon({
      phase: 2.2,
      freqA: 2.8,
      freqB: 4.1,
      ampTop: 34 * energy,
      ampBot: 16 * energy,
      thickness: 44 * (0.8 + energy * 0.22),
      colors: midColors,
      alpha: isLight ? 0.28 : 0.45,
      blurPx: 14,
      isLight,
    });

    drawSilkRibbon({
      phase: 0.0,
      freqA: 2.5,
      freqB: 3.7,
      ampTop: 40 * energy,
      ampBot: 18 * energy,
      thickness: 34 * (0.75 + energy * 0.25),
      colors: frontColors,
      alpha: isLight ? 0.48 : 0.68,
      blurPx: 8,
      isLight,
    });

    drawSilkRibbon({
      phase: 0.08,
      freqA: 2.5,
      freqB: 3.7,
      ampTop: 40 * energy,
      ampBot: 18 * energy,
      thickness: 12 + dynamicAudio * 4,
      colors: ["#ffffff", frontColors[isLight ? 0 : 1]],
      alpha: isLight ? 0.65 : 0.58,
      blurPx: 2,
      isLight,
    });

    const innerRim = ctx.createRadialGradient(cx, cy, R * 0.72, cx, cy, R);
    innerRim.addColorStop(0, "rgba(0,0,0,0)");
    innerRim.addColorStop(0.84, "rgba(0,0,0,0)");
    innerRim.addColorStop(1, isLight ? "rgba(15, 23, 42, 0.08)" : "rgba(255, 255, 255, 0.09)");
    ctx.fillStyle = innerRim;
    ctx.fillRect(cx - R, cy - R, R * 2, R * 2);
    ctx.restore();

    const rimBoost =
      activity === "listening" && voiceSource === "client"
        ? Math.min(0.42, dynamicAudio * 0.34)
        : dynamicAudio * 0.20;
    const rimEdge = formatRgba(isLight ? cur.rimLight : cur.rim, rimBoost);
    const rimGrad = ctx.createLinearGradient(cx, cy - R, cx, cy + R);
    rimGrad.addColorStop(0, rimEdge);
    rimGrad.addColorStop(0.5, isLight ? "rgba(15, 23, 42, 0.08)" : "rgba(255, 255, 255, 0.12)");
    rimGrad.addColorStop(1, rimEdge);

    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.lineWidth = 2.2 + dynamicAudio * 0.9;
    ctx.strokeStyle = rimGrad;
    ctx.stroke();
  }

  el.orbCanvas.addEventListener("mouseenter", () => { hoverEnergy = 1; });
  el.orbCanvas.addEventListener("mouseleave", () => { hoverEnergy = 0; });

  function tick() {
    stepPaletteInterpolation(0.085);
    if (targetAudioEnergy > audioEnergy) {
      audioEnergy = lerp(audioEnergy, targetAudioEnergy, 0.38);
    } else {
      audioEnergy = lerp(audioEnergy, targetAudioEnergy, 0.12);
    }
    targetAudioEnergy *= 0.86;
    if (targetAudioEnergy < 0.004) targetAudioEnergy = 0;
    if (audioEnergy < 0.004) audioEnergy = 0;

    t += cur.speed + burst * 0.025 + audioEnergy * 0.038 + (activity === "thinking" ? 0.008 : 0);
    burst *= 0.94;
    if (burst < 0.005) burst = 0;
    drawFrame();
    if (!reduceMotion) requestAnimationFrame(tick);
  }

  drawFrame();
  if (!reduceMotion) requestAnimationFrame(tick);

  return {
    setMode(next) {
      mode = next || "voice";
      if (reduceMotion) {
        stepPaletteInterpolation(1);
        drawFrame();
      }
    },
    setActivity(nextActivity) {
      activity = nextActivity || "idle";
      if (activity === "idle") {
        voiceSource = "idle";
        targetAudioEnergy = 0;
      }
    },
    pulse(strength = 0.8) {
      burst = Math.max(burst, Math.min(1.2, strength));
    },
    setAudioLevel(rms, source = "agent") {
      voiceSource = source || "agent";
      const scaled = Math.pow(Math.min(1, (Number(rms) || 0) * 6.8), 0.72);
      if (scaled > targetAudioEnergy) targetAudioEnergy = scaled;
    },
  };
})();

// ─── Voice Audio Engine (16 kHz PCM16 capture + playback + barge-in) ────────
const audio = new VoiceAudioEngine({
  onMicFrame(pcm16) {
    if (live.ws && live.ws.readyState === WebSocket.OPEN) {
      live.ws.send(pcm16);
    }
  },
  onLevel({ micRms, playbackRms, playing }) {
    orbEngine.setAudioLevel(playing ? playbackRms : micRms, playing ? "agent" : "client");
    if (playing && live.voiceMode !== "speaking") {
      live.voiceMode = "speaking";
      orbEngine.setActivity("speaking");
      updateVoiceCardStatus();
    }
  },
  onPlaybackState(playing, flushed) {
    if (playing) {
      clearTimeout(live.speakFallbackTimer);
      live.voiceMode = "speaking";
      orbEngine.setActivity("speaking");
      updateVoiceCardStatus();
    } else {
      if (live.pendingPlaybackResolve) {
        const res = live.pendingPlaybackResolve;
        live.pendingPlaybackResolve = null;
        res();
      }
      if (!flushed && live.connected) {
        live.voiceMode = "listening";
        orbEngine.setActivity("listening");
        updateVoiceCardStatus();
      }
    }
  },
  onVoiceBargeIn() {
    sendBargeIn("voice");
  },
  onStatus() {
    updateLiveDockControls();
  },
});

function nowMMSS() {
  return fmtElapsed(live.elapsedSec);
}

function fmtElapsed(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function formatDuration(sec) {
  return fmtElapsed(sec);
}

function startCallTimer() {
  stopCallTimer();
  live.timerHandle = setInterval(() => {
    live.elapsedSec += 1;
    if (state.scenarioId === "live") {
      const snap = getCurrentSnapshot();
      renderHeader(snap);
      updateVoiceCardStatus();
    }
  }, 1000);
}

function stopCallTimer() {
  if (live.timerHandle) {
    clearInterval(live.timerHandle);
    live.timerHandle = null;
  }
}

function getCurrentSnapshot() {
  if (state.scenarioId === "live") {
    return buildLiveSnapshot({
      connected: live.connected,
      voiceMode: live.voiceMode,
      callerId: live.activeCallerId || el.liveCallerInput?.value.trim() || "",
      elapsedSec: live.elapsedSec,
      health: live.health,
      messages: live.interimText
        ? [...live.messages, { who: "client", time: nowMMSS(), text: live.interimText, isInterim: true }]
        : live.messages,
      consultState: live.consultState,
      ticket: live.ticket,
      audit: live.audit,
      lastCallAnalysis: live.lastCallAnalysis,
      callOutcome: live.callOutcome,
      dropped: live.dropped,
      resumed: live.resumed,
    });
  }
  return SCENARIOS.find((s) => s.id === state.scenarioId) || SCENARIOS[0];
}

function setTheme() {
  state.theme = "light";
  el.html.setAttribute("data-theme", "light");
  el.btnDark?.setAttribute("aria-pressed", "false");
  el.btnLight?.setAttribute("aria-pressed", "true");
  orbEngine.setMode(getCurrentSnapshot().orbMode);
}

function setView(view) {
  const normalizedView = view === "analytics" ? "analytics" : view === "board" && el.boardView ? "board" : "single";
  state.view = normalizedView;
  const isSingle = normalizedView === "single";
  const isAnalytics = normalizedView === "analytics";
  const isBoard = normalizedView === "board";
  el.singleView?.classList.toggle("is-hidden", !isSingle);
  el.analyticsView?.classList.toggle("is-hidden", !isAnalytics);
  el.boardView?.classList.toggle("is-hidden", !isBoard);
  el.tabSingle?.setAttribute("aria-selected", String(isSingle));
  el.tabAnalytics?.setAttribute("aria-selected", String(isAnalytics));
  el.tabBoard?.setAttribute("aria-selected", String(isBoard));
  if (isBoard && el.boardGrid && el.boardGrid.children.length === 0) {
    renderBoard();
  }
  if (isAnalytics) {
    analyticsCtrl.load({ force: true });
  }
}

function renderScenarioBar() {
  if (!el.scenarioBar) return;
  const liveLabel = live.connected ? "Живой звонок · на линии" : "Живой звонок";
  const liveBtn = `
    <button class="scenario-pill ${live.connected ? "is-connected" : ""}" data-scenario="live" aria-pressed="${state.scenarioId === "live"}">
      <span class="live-pill-dot" aria-hidden="true"></span>
      <span class="scenario-key">0</span>
      <span>${liveLabel}</span>
    </button>
  `;
  const staticBtns = SCENARIOS.map(
    (sc) => `
    <button class="scenario-pill" data-scenario="${sc.id}" aria-pressed="${sc.id === state.scenarioId}">
      <span class="scenario-key">${sc.key}</span>
      <span>${escapeHtml(sc.shortLabel)}</span>
    </button>
  `
  ).join("");
  el.scenarioBar.innerHTML = liveBtn + staticBtns;
}

function renderHeader(snap) {
  if (el.callHeadline) el.callHeadline.textContent = snap.headline;
  if (el.callMeta) el.callMeta.textContent = snap.meta;
}

const renderedTranscriptState = {
  scenarioId: null,
  count: 0,
  isEmpty: false,
  lastInterim: "",
};

function buildWordAnimatedHtml(text) {
  const tokens = String(text || "").split(/(\s+)/);
  let wordIdx = 0;
  return tokens
    .map((tok) => {
      if (!tok) return "";
      if (/^\s+$/.test(tok)) return escapeHtml(tok);
      const html = `<span class="msg-word" style="--wi:${wordIdx}">${escapeHtml(tok)}</span>`;
      wordIdx += 1;
      return html;
    })
    .join("");
}

function createTranscriptNode(m, { animate = false } = {}) {
  const div = document.createElement("div");
  if (m.who === "system") {
    div.className = `system-line ${m.tone || "warn"}${animate ? " is-entering" : ""}`;
    div.textContent = m.text;
    return div;
  }
  const whoLabel = m.who === "agent" ? "Марина · SkyNet" : "Клиент";
  div.className = `msg-row ${m.who}${m.isTense ? " is-tense" : ""}${m.isInterim ? " is-interim" : ""}${animate ? " is-entering" : ""}`;
  const bubbleHtml =
    m.who === "agent" && animate && !m.isInterim
      ? buildWordAnimatedHtml(m.text)
      : escapeHtml(m.text);
  div.innerHTML = `
    <div class="msg-meta"><span>${whoLabel}</span><span>${escapeHtml(m.time)}</span></div>
    <div class="msg-bubble">${bubbleHtml}</div>
  `;
  return div;
}

function renderOrbAndTranscript(snap) {
  orbEngine.setMode(snap.orbMode);
  if (snap.id === "live") {
    orbEngine.setActivity(live.voiceMode);
  } else {
    orbEngine.setActivity(snap.orbMode === "idle" ? "idle" : "speaking");
  }

  if (!el.transcriptFeed) return;

  const feed = el.transcriptFeed;
  const isFeedNearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight <= 80;
  const forceScroll = Boolean(live.forceNextScroll);
  live.forceNextScroll = false;

  const allMsgs = snap.messages || [];
  if (allMsgs.length === 0) {
    const emptyText =
      state.scenarioId === "live"
        ? "Нажмите на зелёную трубку или сферу, либо отправьте текст снизу — Марина сразу ответит."
        : "Ожидание входящего звонка";
    if (!renderedTranscriptState.isEmpty || renderedTranscriptState.scenarioId !== snap.id || feed.textContent !== emptyText) {
      feed.innerHTML = `<div class="empty-transcript">${escapeHtml(emptyText)}</div>`;
    }
    renderedTranscriptState.scenarioId = snap.id;
    renderedTranscriptState.count = 0;
    renderedTranscriptState.isEmpty = true;
    renderedTranscriptState.lastInterim = "";
    return;
  }

  const last = allMsgs[allMsgs.length - 1];
  const interimMsg = last && last.isInterim ? last : null;
  const committed = interimMsg ? allMsgs.slice(0, -1) : allMsgs;
  const isSameLiveFlow =
    snap.id === "live" &&
    renderedTranscriptState.scenarioId === "live" &&
    !renderedTranscriptState.isEmpty &&
    committed.length >= renderedTranscriptState.count;

  let shouldScroll = false;

  if (!isSameLiveFlow) {
    const frag = document.createDocumentFragment();
    const animateFirst = snap.id === "live" && committed.length <= 2;
    for (const m of committed) {
      frag.appendChild(createTranscriptNode(m, { animate: animateFirst }));
    }
    feed.replaceChildren(frag);
    renderedTranscriptState.scenarioId = snap.id;
    renderedTranscriptState.count = committed.length;
    renderedTranscriptState.isEmpty = false;
    renderedTranscriptState.lastInterim = "";
    shouldScroll = true;
  } else if (committed.length > renderedTranscriptState.count) {
    const oldInterim = feed.querySelector(".msg-row.is-interim");
    if (oldInterim) oldInterim.remove();
    for (let i = renderedTranscriptState.count; i < committed.length; i++) {
      feed.appendChild(createTranscriptNode(committed[i], { animate: true }));
    }
    renderedTranscriptState.count = committed.length;
    renderedTranscriptState.lastInterim = "";
    shouldScroll = true;
  }

  let interimEl = feed.querySelector(".msg-row.is-interim");
  if (interimMsg) {
    if (!interimEl) {
      interimEl = createTranscriptNode(interimMsg, { animate: true });
      feed.appendChild(interimEl);
    } else if (renderedTranscriptState.lastInterim !== interimMsg.text) {
      const bubble = interimEl.querySelector(".msg-bubble");
      if (bubble) bubble.textContent = interimMsg.text;
    }
    if (renderedTranscriptState.lastInterim !== interimMsg.text) {
      renderedTranscriptState.lastInterim = interimMsg.text;
      shouldScroll = true;
    }
  } else if (interimEl) {
    interimEl.remove();
    renderedTranscriptState.lastInterim = "";
  }

  if (shouldScroll && (!isSameLiveFlow || isFeedNearBottom || forceScroll)) {
    requestAnimationFrame(() => {
      feed.scrollTo({ top: feed.scrollHeight, behavior: "smooth" });
    });
  }
}

const FLAG_CHECK_SVG = `<svg class="flag-svg flag-svg-check" viewBox="0 0 18 18" fill="none" aria-hidden="true"><path class="flag-check-path" d="M4 9.5L7.5 13L14 5.5" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const FLAG_CROSS_SVG = `<svg class="flag-svg flag-svg-cross" viewBox="0 0 18 18" fill="none" aria-hidden="true"><path class="flag-cross-line flag-cross-a" d="M5 5L13 13" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path class="flag-cross-line flag-cross-b" d="M13 5L5 13" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
const FLAG_WARN_DOT = `<span class="flag-warn-dot" aria-hidden="true"></span>`;
const FLAG_ACTIVE_DOT = `<span class="flag-active-dot" aria-hidden="true"></span>`;

const prevFlagStates = [];
let prevFlagScenarioId = null;
let prevFocusedFlagIdx = -1;

function getFlagGlyphMarkup(status, idx) {
  if (status === "done") return FLAG_CHECK_SVG;
  if (status === "warn") return FLAG_WARN_DOT;
  if (status === "failed" || status === "stopped") return FLAG_CROSS_SVG;
  if (status === "active") return FLAG_ACTIVE_DOT;
  if (status === "escalated") return "!";
  return String(idx + 1);
}

function renderFlags(snap) {
  if (!el.flagsList) return;

  const doneCount = snap.flags.filter((f) => f.status === "done").length;
  if (el.flagsCounter) {
    el.flagsCounter.textContent = `${doneCount} / ${snap.flags.length}`;
  }

  const isScenarioReset = prevFlagScenarioId !== snap.id || el.flagsList.children.length !== snap.flags.length;
  if (el.flagsList.children.length !== snap.flags.length) {
    el.flagsList.innerHTML = snap.flags
      .map(
        (_, idx) => `
          <div class="flag-row pending">
            <div class="flag-left">
              <span class="flag-glyph" aria-hidden="true">${idx + 1}</span>
              <span class="flag-label">${escapeHtml(FLAG_TITLES[idx])}</span>
            </div>
            <span class="flag-note"></span>
          </div>
        `
      )
      .join("");
  }

  if (isScenarioReset) {
    prevFlagStates.length = 0;
    prevFocusedFlagIdx = -1;
  }

  const rows = el.flagsList.children;
  let focusPriorityIdx = -1;
  let focusDoneIdx = -1;

  snap.flags.forEach((f, idx) => {
    const row = rows[idx];
    if (!row) return;

    const status = f.status || "pending";
    const noteText = f.note || "";
    const prev = prevFlagStates[idx];
    const statusChanged = !prev || prev.status !== status;
    const noteChanged = !prev || prev.note !== noteText;

    if (!statusChanged && !noteChanged) return;

    if (statusChanged) {
      const keepUpdating = !isScenarioReset;
      row.className = `flag-row ${status}${keepUpdating ? " is-updating" : ""}`;
      const glyphEl = row.querySelector(".flag-glyph");
      if (glyphEl) {
        glyphEl.innerHTML = getFlagGlyphMarkup(status, idx);
      }
      if (!isScenarioReset) {
        if (status === "active" || status === "warn" || status === "failed" || status === "stopped") {
          focusPriorityIdx = idx;
        } else if (status === "done") {
          focusDoneIdx = idx;
        }
      }
    }

    if (noteChanged) {
      const noteEl = row.querySelector(".flag-note");
      if (noteEl) {
        if (noteEl.textContent !== noteText) noteEl.textContent = noteText;
        if (noteEl.title !== noteText) noteEl.title = noteText;
      }
    }

    if (!isScenarioReset) {
      row.classList.add("is-updating");
      clearTimeout(row._flashTimer);
      row._flashTimer = setTimeout(() => {
        row.classList.remove("is-updating");
      }, 650);
    }

    prevFlagStates[idx] = { status, note: noteText };
  });

  prevFlagScenarioId = snap.id;

  const nextFocusIdx = focusPriorityIdx !== -1 ? focusPriorityIdx : focusDoneIdx;
  if (!isScenarioReset && nextFocusIdx !== -1 && nextFocusIdx !== prevFocusedFlagIdx) {
    prevFocusedFlagIdx = nextFocusIdx;
    const targetRow = rows[nextFocusIdx];
    if (targetRow && (!el.singleView || !el.singleView.classList.contains("is-hidden"))) {
      targetRow.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }
}

const prevTariffWidths = new Map();
let lastTariffSignature = "";
let prevTariffLeaderName = "";
let prevTariffScenarioId = null;

function renderTariffs(snap) {
  const t = snap.tariffs;
  const sig = JSON.stringify({ id: snap.id, t });
  if (sig === lastTariffSignature) return;
  lastTariffSignature = sig;

  if (t.mode === "notice") {
    prevTariffWidths.clear();
    prevTariffLeaderName = "";
    prevTariffScenarioId = snap.id;
    el.tariffBody.innerHTML = `<div class="tariff-notice is-entering">${escapeHtml(t.text)}</div>`;
    return;
  }

  const pctMap = { 5: 92, 4: 74, 3: 56, 2: 32, 1: 20 };
  const wordMap = { 5: "Оптимально", 4: "Подходит", 3: "Альтернатива", 2: "Слабее", 1: "Избыточно" };

  function rowHtml(item, isLeader) {
    const targetPct = Number.isFinite(Number(item.fillPct)) ? Number(item.fillPct) : pctMap[item.bars] || 20;
    const startPct = prevTariffWidths.has(item.name) ? prevTariffWidths.get(item.name) : 0;
    const tierKind =
      item.tier === "high" || item.tier === "mid" || item.tier === "low"
        ? item.tier
        : isLeader && item.bars >= 4
        ? "high"
        : item.bars >= 3
        ? "mid"
        : "low";
    const tier = `tier-${tierKind}`;
    const label = item.badge || wordMap[item.bars] || "Вариант";
    const promoted =
      isLeader &&
      snap.id === "live" &&
      prevTariffScenarioId === "live" &&
      prevTariffLeaderName &&
      prevTariffLeaderName !== item.name;
    return `
      <div class="tariff-row ${isLeader ? "is-leader" : ""} ${promoted ? "is-promoted" : ""} ${tier}" aria-label="${escapeHtml(item.name)} — ${label} (${targetPct}%)">
        <div class="tariff-fill-bg" data-target-pct="${targetPct}" style="width:${startPct}%;"></div>
        <div class="tariff-top">
          <div class="tariff-info">
            <div class="tariff-title-line">
              <span class="tariff-name">${escapeHtml(item.name)}</span>
              <span class="tariff-price">${escapeHtml(item.price)}</span>
            </div>
            ${isLeader && item.cue ? `<div class="tariff-cue">${escapeHtml(item.cue)}</div>` : ""}
          </div>
          <span class="fill-word">${escapeHtml(label)}</span>
        </div>
      </div>
    `;
  }

  const [leader, ...runners] = t.items;
  const routerHintHtml = t.routerHint?.text
    ? `<div class="tariff-router-hint is-${escapeHtml(t.routerHint.tone || "info")}">${escapeHtml(t.routerHint.text)}</div>`
    : "";
  el.tariffBody.innerHTML = `
    <div class="tariff-stack">
      ${rowHtml(leader, true)}
      ${runners.map((r) => rowHtml(r, false)).join("")}
    </div>
    ${routerHintHtml}
  `;

  prevTariffWidths.clear();
  for (const item of t.items) {
    const pct = Number.isFinite(Number(item.fillPct)) ? Number(item.fillPct) : pctMap[item.bars] || 20;
    prevTariffWidths.set(item.name, pct);
  }
  prevTariffLeaderName = leader?.name || "";
  prevTariffScenarioId = snap.id;

  requestAnimationFrame(() => {
    for (const fill of el.tariffBody.querySelectorAll(".tariff-fill-bg[data-target-pct]")) {
      fill.style.width = `${fill.dataset.targetPct}%`;
    }
  });
}

let lastManagerScenarioId = null;
const prevManagerValues = new Map();
let lastRenderedOutcomeCode = null;
let lastRenderedOutcomeLabel = null;
let lastRenderedOutcomeScenarioId = null;

const OUTCOME_ICON_MAP = {
  check: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 8.5L6.5 11.5L12.5 4.5"/></svg>`,
  clock: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="5.5"/><path d="M8 5v3.2l2.1 1.3"/></svg>`,
  forward: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8h9.5"/><path d="M9 4.5L12.5 8L9 11.5"/></svg>`,
  pause: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 4.5v7"/><path d="M10 4.5v7"/></svg>`,
  cross: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4.5 4.5l7 7"/><path d="M11.5 4.5l-7 7"/></svg>`,
  live: `<span class="outcome-pill-live-dot" aria-hidden="true"></span>`,
  idle: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="5"/></svg>`,
};

const ALLOWED_OUTCOME_TONES = new Set(["success", "warn", "danger", "accent", "muted"]);

const DOT_COLOR_MAP = {
  "#c4b5fd": "var(--warn)",
  "#5eead4": "var(--success)",
  "#fda4af": "var(--danger)",
  "#38bdf8": "var(--accent-bar)",
  "#98a0b3": "var(--fg-muted)",
};

function renderManager(snap) {
  const m = snap.manager;
  if (el.managerStatus) {
    const dotColor = DOT_COLOR_MAP[String(m.dot || "").toLowerCase()] || m.dot;
    el.managerStatus.innerHTML = `
      <span class="status-dot${m.isLive ? " is-live" : ""}" style="background:${escapeHtml(dotColor)};"></span>
      <span>${escapeHtml(m.statusText)}</span>
    `;
  }

  if (el.managerTable) {
    if (el.managerTable.rows.length !== m.rows.length) {
      el.managerTable.innerHTML = m.rows
        .map(
          (r) => `
            <tr class="kv-row">
              <td class="kv-key">${escapeHtml(r.k)}</td>
              <td class="kv-val"></td>
            </tr>
          `
        )
        .join("");
    }

    const sameLive = snap.id === "live" && lastManagerScenarioId === "live";
    m.rows.forEach((r, idx) => {
      const row = el.managerTable.rows[idx];
      if (!row) return;
      const keyEl = row.cells[0];
      const valEl = row.cells[1];
      if (keyEl && keyEl.textContent !== r.k) keyEl.textContent = r.k;

      const prevVal = prevManagerValues.get(r.k);
      const valChanged = sameLive && prevVal !== undefined && prevVal !== r.v && r.v !== "—";
      if (valEl.textContent !== r.v) valEl.textContent = r.v;

      const toneCls =
        r.tone === "muted"
          ? "is-muted"
          : r.tone === "warn"
          ? "is-warn"
          : r.tone === "danger"
          ? "is-danger"
          : "";
      valEl.className = `kv-val${toneCls ? ` ${toneCls}` : ""}`;
      if (valChanged) {
        valEl.classList.add("is-updated");
        clearTimeout(valEl._flashTimer);
        valEl._flashTimer = setTimeout(() => {
          valEl.classList.remove("is-updated");
        }, 750);
      }
      prevManagerValues.set(r.k, r.v);
    });
    lastManagerScenarioId = snap.id;
  }

  if (el.aiDiagnosisText) {
    const outcome = m.outcome || {
      code: "IDLE",
      label: m.summary || "Ожидает звонка",
      tone: "muted",
      icon: "idle",
    };
    const tone = ALLOWED_OUTCOME_TONES.has(outcome.tone) ? outcome.tone : "muted";
    const iconHtml = OUTCOME_ICON_MAP[outcome.icon] || OUTCOME_ICON_MAP.idle;
    const isSameScenario = lastRenderedOutcomeScenarioId === snap.id;
    const shouldRender =
      lastRenderedOutcomeCode !== outcome.code ||
      lastRenderedOutcomeLabel !== outcome.label ||
      !isSameScenario ||
      el.aiDiagnosisText.children.length === 0;

    if (shouldRender) {
      const animateChange =
        isSameScenario &&
        lastRenderedOutcomeCode !== null &&
        lastRenderedOutcomeCode !== outcome.code;
      el.aiDiagnosisText.innerHTML = `
        <span class="outcome-pill is-${tone}${animateChange ? " is-changing" : ""}" data-outcome-code="${escapeHtml(outcome.code || "")}">
          <span class="outcome-pill-icon" aria-hidden="true">${iconHtml}</span>
          <span class="outcome-pill-label">${escapeHtml(outcome.label || m.summary || "")}</span>
        </span>
      `;
      lastRenderedOutcomeCode = outcome.code;
      lastRenderedOutcomeLabel = outcome.label;
      lastRenderedOutcomeScenarioId = snap.id;
    }
  }

  if (el.primaryActionBtn) {
    const isDone = Boolean(state.actionDone[state.scenarioId]);
    if (m.cta.startLiveCall || m.cta.action === "start_call" || m.cta.action === "end_call" || m.cta.action === "resume_call") {
      el.primaryActionBtn.className = "btn btn-primary";
      el.primaryActionBtn.textContent = m.cta.label;
    } else if (isDone) {
      el.primaryActionBtn.className = "btn btn-success";
      el.primaryActionBtn.textContent = m.cta.doneLabel || "Готово ✓";
    } else {
      el.primaryActionBtn.className = `btn ${m.cta.tone === "danger" ? "btn-danger" : "btn-primary"}`;
      el.primaryActionBtn.textContent = m.cta.label;
    }
  }
}

function renderBoard() {
  if (!el.boardGrid) return;
  el.boardGrid.innerHTML = SCENARIOS.map((sc, idx) => {
    const doneCount = sc.flags.filter((f) => f.status === "done").length;
    const tariff = sc.tariffs.mode === "ranked" ? sc.tariffs.items[0].name : "—";
    const isWide = idx === SCENARIOS.length - 1;

    return `
      <article class="board-card ${isWide ? "is-wide" : ""}">
        <div>
          <div class="board-top">
            <span>0${idx + 1}</span>
            <span style="display:inline-flex;align-items:center;gap:6px;">
              <span style="width:8px;height:8px;border-radius:50%;background:${escapeHtml(sc.boardDot)};"></span>
              ${escapeHtml(sc.manager.statusText)}
            </span>
          </div>
          <h2 class="board-title">${escapeHtml(sc.boardTitle)}</h2>
          <p class="board-desc">${escapeHtml(sc.boardDesc)}</p>
        </div>

        <div class="board-kv">
          <div class="board-kv-row"><span>Сценарий</span><strong>${doneCount} / ${sc.flags.length}</strong></div>
          <div class="board-kv-row"><span>Тариф</span><strong>${escapeHtml(tariff)}</strong></div>
        </div>

        <button class="btn btn-secondary btn-sm" data-open-scenario="${escapeHtml(sc.id)}">Открыть →</button>
      </article>
    `;
  }).join("");
}

const MIC_ON_SVG = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/></svg>`;
const MIC_OFF_SVG = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="2" x2="22" y1="2" y2="22"/><path d="M18.89 13.23A7.12 7.12 0 0 0 19 12v-2"/><path d="M5 10v2a7 7 0 0 0 12 5"/><path d="M15 9.34V5a3 3 0 0 0-5.68-1.33"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12"/><line x1="12" x2="12" y1="19" y2="22"/></svg>`;

function getVoiceCardMode() {
  if (live.connected || live.connecting) return "active";
  if (live.messages.length > 0 || live.dropped || state.scenarioId !== "live") return "ended";
  return "idle";
}

function updateVoiceCardStatus() {
  const mode = getVoiceCardMode();
  let dotState = "is-idle";
  let metaText = "Готов";

  if (mode === "active") {
    let voiceStateRu = "Слушает";
    dotState = "is-listening";
    if (audio.muted) {
      voiceStateRu = "Микрофон выкл.";
      dotState = "is-muted";
    } else if (live.voiceMode === "speaking") {
      voiceStateRu = "Говорит";
      dotState = "is-speaking";
    } else if (live.voiceMode === "thinking") {
      voiceStateRu = "Думает";
      dotState = "is-thinking";
    }
    metaText = `${formatDuration(live.elapsedSec)} · ${voiceStateRu}`;
  } else if (mode === "ended") {
    dotState = "is-ended";
    metaText = `${formatDuration(live.elapsedSec)} · Завершён`;
  }

  if (el.voiceStatusDot) {
    const nextDotClass = `voice-identity-dot ${dotState}`;
    if (el.voiceStatusDot.className !== nextDotClass) {
      el.voiceStatusDot.className = nextDotClass;
    }
  }
  if (el.voiceLiveMeta && el.voiceLiveMeta.textContent !== metaText) {
    el.voiceLiveMeta.textContent = metaText;
  }
}

function syncVoiceCardStateClass() {
  if (el.voiceCard) {
    const mode = getVoiceCardMode();
    el.voiceCard.classList.toggle("is-idle", mode === "idle");
    el.voiceCard.classList.toggle("is-active", mode === "active");
    el.voiceCard.classList.toggle("is-ended", mode === "ended");
  }
  updateVoiceCardStatus();
}

let lastMuteViewKey = "";

function updateLiveDockControls() {
  syncVoiceCardStateClass();

  const isLive = state.scenarioId === "live";
  if (el.liveDock) el.liveDock.classList.toggle("is-hidden", !isLive);
  if (!isLive) return;

  if (el.btnLiveMute) {
    const muteDisabled = !live.connected || !audio.micAvailable;
    el.btnLiveMute.disabled = muteDisabled;

    let muteKey = "on";
    let muteLabel = "Выключить микрофон";
    let muteSvg = MIC_ON_SVG;
    let isMutedStyle = false;

    if (live.connecting && !live.connected) {
      muteKey = "connecting";
      muteLabel = "Подключение…";
    } else if (!audio.micAvailable) {
      muteKey = "unavail";
      muteLabel = "Микрофон недоступен";
      muteSvg = MIC_OFF_SVG;
    } else if (audio.muted) {
      muteKey = "muted";
      muteLabel = "Микрофон выкл.";
      muteSvg = MIC_OFF_SVG;
      isMutedStyle = true;
    }

    el.btnLiveMute.classList.toggle("is-muted", isMutedStyle);
    if (lastMuteViewKey !== muteKey) {
      lastMuteViewKey = muteKey;
      el.btnLiveMute.innerHTML = `${muteSvg}<span>${muteLabel}</span>`;
    }
  }

  if (el.btnLiveDrop) {
    el.btnLiveDrop.disabled = !live.connected && !live.dropped;
    el.btnLiveDrop.textContent = live.dropped ? "Перезвонить (30м)" : "Обрыв 30м";
  }
}

function render() {
  const snap = getCurrentSnapshot();
  renderScenarioBar();
  renderHeader(snap);
  renderOrbAndTranscript(snap);
  renderFlags(snap);
  renderTariffs(snap);
  renderManager(snap);
  updateLiveDockControls();
}

// ─── WebSocket & Live Audio Lifecycle ────────────────────────────────────────
function sendBargeIn() {
  audio.flushPlayback(40, 900);
  clearTimeout(live.speakFallbackTimer);
  if (live.pendingPlaybackResolve) {
    const res = live.pendingPlaybackResolve;
    live.pendingPlaybackResolve = null;
    res();
  }
  if (live.ws && live.ws.readyState === WebSocket.OPEN) {
    live.ws.send(JSON.stringify({ type: "barge_in" }));
  }
  live.voiceMode = "listening";
  orbEngine.setActivity("listening");
  orbEngine.pulse(0.9);
  updateVoiceCardStatus();
}

function resetLiveConversationState({ preserveMessages = false } = {}) {
  if (!preserveMessages) {
    live.messages = [];
    live.elapsedSec = 0;
    live.activeCallerId = "";
  }
  live.interimText = "";
  live.consultState = null;
  live.ticket = null;
  live.audit = null;
  live.lastCallAnalysis = null;
  live.callOutcome = null;
  if (live.pendingOutcomeResolve) {
    const res = live.pendingOutcomeResolve;
    live.pendingOutcomeResolve = null;
    res(null);
  }
  live.dropped = false;
  live.resumed = false;
  state.actionDone.live = false;
}

async function fetchPostCallAnalysis(targetSessionId) {
  if (!targetSessionId) return;
  for (let attempt = 0; attempt < 6; attempt++) {
    await new Promise((r) => setTimeout(r, attempt === 0 ? 500 : 700));
    if (live.sessionId !== targetSessionId) return;
    try {
      const resp = await fetch("/api/calls?limit=4");
      if (!resp.ok) continue;
      const data = await resp.json();
      const match = (data.items || []).find((it) => it.session_id === targetSessionId);
      if (match) {
        live.lastCallAnalysis = match;
        if (match.call_outcome && typeof match.call_outcome === "object") {
          live.callOutcome = match.call_outcome;
        }
        render();
        analyticsCtrl.markDirty();
        analyticsCtrl.refreshPulse();
        return;
      }
    } catch {}
  }
  analyticsCtrl.markDirty();
  analyticsCtrl.refreshPulse();
}

function waitForCallOutcome(timeoutMs = 300) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (live.pendingOutcomeResolve) live.pendingOutcomeResolve = null;
      resolve(null);
    }, timeoutMs);
    live.pendingOutcomeResolve = (payload) => {
      clearTimeout(timer);
      resolve(payload);
    };
  });
}

async function disconnectLiveCall({ markDropped = false } = {}) {
  const seq = live.connectionSeq;
  const closedSessionId = live.sessionId;
  const hadMessages = live.messages.length > 0;
  const activeSocket = live.ws;
  live.autoRunToken += 1;
  clearTimeout(live.speakFallbackTimer);
  stopCallTimer();
  audio.flushPlayback(30, 300);

  live.connecting = false;
  live.connected = false;
  live.voiceMode = "idle";
  orbEngine.setActivity("idle");
  if (markDropped) {
    live.dropped = true;
  }
  render();

  let outcomePromise = null;
  if (!markDropped && activeSocket && activeSocket.readyState === WebSocket.OPEN) {
    outcomePromise = waitForCallOutcome(300);
    activeSocket.onclose = () => {
      if (live.ws === activeSocket) live.ws = null;
      if (live.pendingOutcomeResolve) {
        const res = live.pendingOutcomeResolve;
        live.pendingOutcomeResolve = null;
        res(null);
      }
    };
    try {
      activeSocket.send(JSON.stringify({ type: "end_call" }));
    } catch {
      if (live.pendingOutcomeResolve) {
        const res = live.pendingOutcomeResolve;
        live.pendingOutcomeResolve = null;
        res(null);
      }
    }
  }

  await audio.stop();
  if (outcomePromise) {
    await outcomePromise;
  }

  if (seq !== live.connectionSeq) return;

  if (activeSocket) {
    if (live.ws === activeSocket) live.ws = null;
    activeSocket.onclose = null;
    activeSocket.onmessage = null;
    try {
      activeSocket.close();
    } catch {}
  }
  if (live.pendingOutcomeResolve) {
    const res = live.pendingOutcomeResolve;
    live.pendingOutcomeResolve = null;
    res(null);
  }

  render();
  if (hadMessages) {
    analyticsCtrl.markDirty();
    analyticsCtrl.refreshPulse();
  }
  if (hadMessages && closedSessionId && !markDropped) {
    fetchPostCallAnalysis(closedSessionId);
  }
}

async function connectLiveCall({ preserveTranscript = false, callerIdOverride = null } = {}) {
  const seq = ++live.connectionSeq;
  if (live.ws) {
    const prev = live.ws;
    live.ws = null;
    prev.onclose = null;
    prev.onmessage = null;
    try {
      prev.close();
    } catch {}
  }

  audio.flushPlayback(20, 200);
  const resolvedCallerId =
    callerIdOverride !== null
      ? String(callerIdOverride).trim()
      : preserveTranscript && live.activeCallerId
      ? live.activeCallerId
      : (el.liveCallerInput?.value || "").trim();
  resetLiveConversationState({ preserveMessages: preserveTranscript });
  live.activeCallerId = resolvedCallerId;
  live.connecting = true;
  state.scenarioId = "live";
  setView("single");
  render();

  live.sessionId = Math.random().toString(16).slice(2, 12);
  try {
    await audio.start();
  } catch {}
  if (seq !== live.connectionSeq) return;

  const callerId = encodeURIComponent(resolvedCallerId);
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${proto}://${location.host}/ws/voice/${live.sessionId}?caller_id=${callerId}`);
  socket.binaryType = "arraybuffer";
  live.ws = socket;

  socket.onopen = () => {
    if (seq !== live.connectionSeq) return;
    live.connecting = false;
    live.connected = true;
    live.dropped = false;
    live.voiceMode = "listening";
    orbEngine.setActivity("listening");
    startCallTimer();
    render();
  };

  socket.onclose = () => {
    if (seq !== live.connectionSeq) return;
    const closedSessionId = live.sessionId;
    const hadMessages = live.messages.length > 0;
    live.ws = null;
    live.connecting = false;
    live.connected = false;
    live.voiceMode = "idle";
    orbEngine.setActivity("idle");
    stopCallTimer();
    render();
    if (hadMessages) {
      analyticsCtrl.markDirty();
      analyticsCtrl.refreshPulse();
    }
    if (hadMessages && closedSessionId && !live.dropped) {
      fetchPostCallAnalysis(closedSessionId);
    }
  };

  socket.onerror = () => {
    if (seq !== live.connectionSeq) return;
    live.connecting = false;
    live.messages.push({ who: "system", tone: "danger", text: "Ошибка WebSocket-соединения с сервером" });
    render();
  };

  socket.onmessage = (ev) => {
    if (seq !== live.connectionSeq) return;

    if (ev.data instanceof ArrayBuffer) {
      live.receivedBinaryAudioThisTurn = true;
      audio.enqueuePcm16(ev.data);
      return;
    }

    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch {
      return;
    }

    if (msg.type === "ready") {
      if (msg.payload?.barge_in_flush) {
        audio.flushPlayback(40, 350);
        return;
      }
      if (msg.payload?.dropped_saved) return;
      if (live.pendingReadyResolve) {
        const res = live.pendingReadyResolve;
        live.pendingReadyResolve = null;
        res("ready");
      }
      updateLiveDockControls();
      render();
    } else if (msg.type === "session_resumed") {
      live.resumed = true;
      live.dropped = false;
      live.messages.push({
        who: "system",
        tone: "success",
        text: "Соединение восстановлено (Session Resume 30 мин)",
      });
      orbEngine.pulse(0.9);
      if (live.pendingReadyResolve) {
        const res = live.pendingReadyResolve;
        live.pendingReadyResolve = null;
        res("session_resumed");
      }
      render();
      analyticsCtrl.markDirty();
      analyticsCtrl.refreshPulse();
    } else if (msg.type === "transcript") {
      const text = String(msg.payload?.text || "").trim();
      const isFinal = msg.payload?.is_final !== false;
      const speechFinal = msg.payload?.speech_final !== false;
      if (!text) return;
      if (!isFinal || !speechFinal) {
        live.interimText = text;
        orbEngine.pulse(0.35);
        render();
        return;
      }
      live.interimText = "";
      const duplicateLocal = text === live.lastSentText && Date.now() - live.lastSentAt < 4000;
      if (!duplicateLocal) {
        live.messages.push({ who: "client", time: nowMMSS(), text });
        orbEngine.pulse(0.65);
        render();
      }
    } else if (msg.type === "filler_start") {
      audio.openInboundAudioGate();
      live.receivedBinaryAudioThisTurn = false;
      const cat = msg.payload?.category || "";
      const label = FILLER_LABELS[cat] || msg.payload?.text || "Проверяет данные…";
      live.messages.push({ who: "system", tone: "warn", text: `⚡ ${label}` });
      live.voiceMode = "thinking";
      orbEngine.setActivity("thinking");
      orbEngine.pulse(0.7);
      render();
    } else if (msg.type === "agent_reply") {
      live.interimText = "";
      audio.openInboundAudioGate();
      live.receivedBinaryAudioThisTurn = false;
      const text = String(msg.payload?.text || "").trim();
      if (text) {
        const isTense = Boolean(live.consultState?.intent === "TECH_SUPPORT");
        live.messages.push({ who: "agent", time: nowMMSS(), text, isTense });
        live.voiceMode = live.ttsConfigured || audio.isPlaying ? "speaking" : "listening";
        orbEngine.setActivity(live.ttsConfigured || audio.isPlaying ? "speaking" : "listening");
        orbEngine.pulse(0.85);
      }

      clearTimeout(live.speakFallbackTimer);
      live.speakFallbackTimer = setTimeout(() => {
        if (!live.receivedBinaryAudioThisTurn && !audio.isPlaying) {
          if (live.pendingPlaybackResolve) {
            const res = live.pendingPlaybackResolve;
            live.pendingPlaybackResolve = null;
            res();
          }
          if (live.connected) {
            live.voiceMode = "listening";
            orbEngine.setActivity("listening");
            updateVoiceCardStatus();
          }
        }
      }, live.ttsConfigured ? 2400 : 900);

      if (live.pendingReplyResolve) {
        const res = live.pendingReplyResolve;
        live.pendingReplyResolve = null;
        res(msg.payload);
      }
      render();
    } else if (msg.type === "state_update") {
      live.consultState = msg.payload;
      render();
    } else if (msg.type === "ticket_created") {
      live.ticket = msg.payload;
      const tid = msg.payload?.ticket_id || "";
      const tone = msg.payload?.ticket_type === "ORDER" ? "success" : msg.payload?.ticket_type === "TECH_SUPPORT" ? "danger" : "warn";
      if (tid) {
        live.messages.push({ who: "system", tone, text: `Зафиксировано обращение ${tid}` });
      }
      orbEngine.pulse(1.0);
      render();
      analyticsCtrl.markDirty();
      analyticsCtrl.refreshPulse();
    } else if (msg.type === "audit_report") {
      live.audit = msg.payload;
      render();
      analyticsCtrl.markDirty();
      analyticsCtrl.refreshPulse();
    } else if (msg.type === "call_outcome") {
      live.callOutcome = msg.payload || null;
      if (live.pendingOutcomeResolve) {
        const res = live.pendingOutcomeResolve;
        live.pendingOutcomeResolve = null;
        res(live.callOutcome);
      }
      render();
      analyticsCtrl.markDirty();
      analyticsCtrl.refreshPulse();
    } else if (msg.type === "error") {
      live.messages.push({ who: "system", tone: "danger", text: `Ошибка: ${msg.payload?.detail || "неизвестный сбой"}` });
      render();
    }
  };
}

function sendLiveTextTurn(text) {
  const clean = String(text || "").trim();
  if (!clean || !live.ws || live.ws.readyState !== WebSocket.OPEN) return false;
  if (audio.isPlaying || (live.ttsConfigured && live.voiceMode === "speaking")) {
    sendBargeIn();
  }
  live.lastSentText = clean;
  live.lastSentAt = Date.now();
  live.forceNextScroll = true;
  live.messages.push({ who: "client", time: nowMMSS(), text: clean });
  orbEngine.pulse(0.75);
  live.ws.send(JSON.stringify({ type: "text_turn", text: clean }));
  render();
  return true;
}

function waitForReady(timeoutMs = 5000) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (live.pendingReadyResolve) live.pendingReadyResolve = null;
      resolve("timeout");
    }, timeoutMs);
    live.pendingReadyResolve = (kind) => {
      clearTimeout(timer);
      resolve(kind);
    };
  });
}

function waitForReply(timeoutMs = 12000) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (live.pendingReplyResolve) live.pendingReplyResolve = null;
      resolve(null);
    }, timeoutMs);
    live.pendingReplyResolve = (payload) => {
      clearTimeout(timer);
      resolve(payload);
    };
  });
}

function waitForPlaybackOrPause(pauseMs = 550) {
  return new Promise((resolve) => {
    const done = () => setTimeout(resolve, pauseMs);
    if (!live.ttsConfigured && !audio.isPlaying) {
      done();
      return;
    }
    const timer = setTimeout(() => {
      if (live.pendingPlaybackResolve) live.pendingPlaybackResolve = null;
      done();
    }, 8000);
    live.pendingPlaybackResolve = () => {
      clearTimeout(timer);
      done();
    };
  });
}

async function runLiveAutoScenario(scenNum) {
  const lines = AUTO_TZ_SCENARIOS[scenNum];
  if (!lines) return;
  const token = ++live.autoRunToken;
  const ephemeralCallerId = `+7999${scenNum}${String(Math.floor(100000 + Math.random() * 899999))}`;
  if (el.liveCallerInput) el.liveCallerInput.value = "";

  const readyPromise = waitForReady();
  const greetingPromise = waitForReply();
  await connectLiveCall({ preserveTranscript: false, callerIdOverride: ephemeralCallerId });
  if (token !== live.autoRunToken) return;

  await readyPromise;
  await greetingPromise;
  if (token !== live.autoRunToken) return;
  await waitForPlaybackOrPause(450);

  for (const line of lines) {
    if (token !== live.autoRunToken || !live.ws || live.ws.readyState !== WebSocket.OPEN) return;
    const replyPromise = waitForReply();
    sendLiveTextTurn(line);
    await replyPromise;
    if (token !== live.autoRunToken) return;
    await waitForPlaybackOrPause(550);
  }
}

async function triggerSimulatedDrop() {
  if (live.connected && live.ws && live.ws.readyState === WebSocket.OPEN) {
    live.ws.send(JSON.stringify({ type: "simulate_drop" }));
    live.messages.push({
      who: "system",
      tone: "warn",
      text: "⚡ Обрыв связи · Чекпоинт сохранён в SQLite на 30 минут",
    });
    await disconnectLiveCall({ markDropped: true });
  } else if (live.dropped) {
    await connectLiveCall({ preserveTranscript: true });
  }
}

async function loadHealth(retryCount = 0) {
  try {
    const r = await fetch("/health");
    if (!r.ok) return;
    const h = await r.json();
    live.health = h;
    live.ttsConfigured = Boolean(h.tts_configured);
    if (state.scenarioId === "live") {
      renderHeader(getCurrentSnapshot());
    }
    if (h.stt_provider === "local" && !h.stt_local_available && !h.stt_error && retryCount < 15) {
      setTimeout(() => loadHealth(retryCount + 1), 2000);
    }
  } catch {}
}

// ─── Event Wiring ────────────────────────────────────────────────────────────
el.tabSingle?.addEventListener("click", () => setView("single"));
el.tabAnalytics?.addEventListener("click", () => setView("analytics"));
el.tabBoard?.addEventListener("click", () => setView("board"));
el.btnReturnSingle?.addEventListener("click", () => setView("single"));
el.btnDark?.addEventListener("click", () => setTheme("light"));
el.btnLight?.addEventListener("click", () => setTheme("light"));

el.scenarioBar?.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-scenario]");
  if (!btn) return;
  state.scenarioId = btn.dataset.scenario;
  render();
});

el.orbCanvas?.addEventListener("click", () => {
  orbEngine.pulse(1.0);
  if (state.scenarioId === "live") {
    if (!live.connected && !live.connecting) {
      connectLiveCall({ preserveTranscript: live.dropped });
    } else if (audio.isPlaying || live.voiceMode === "speaking") {
      sendBargeIn();
    }
  }
});

el.btnLiveCall?.addEventListener("click", () => {
  if (live.connected || live.connecting) {
    disconnectLiveCall({ markDropped: false });
  } else {
    connectLiveCall({ preserveTranscript: live.dropped });
  }
});

el.btnLiveHangup?.addEventListener("click", () => {
  if (live.connected || live.connecting) {
    disconnectLiveCall({ markDropped: false });
  }
});

el.btnLiveRecall?.addEventListener("click", () => {
  if (!live.connected && !live.connecting) {
    connectLiveCall({ preserveTranscript: live.dropped });
  }
});

el.btnLiveMute?.addEventListener("click", () => {
  audio.setMuted(!audio.muted);
  updateLiveDockControls();
});

el.btnLiveDrop?.addEventListener("click", () => {
  triggerSimulatedDrop();
});

el.btnAutoTz1?.addEventListener("click", () => runLiveAutoScenario("1"));
el.btnAutoTz2?.addEventListener("click", () => runLiveAutoScenario("2"));

let submittingTextTurn = false;

el.liveTurnForm?.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (submittingTextTurn) return;
  const text = el.liveTurnInput?.value.trim() || "";
  if (!text) return;

  if (live.connected && live.ws && live.ws.readyState === WebSocket.OPEN) {
    if (sendLiveTextTurn(text) && el.liveTurnInput) {
      el.liveTurnInput.value = "";
    }
    return;
  }

  if (live.connecting) return;

  submittingTextTurn = true;
  if (el.liveTurnInput) el.liveTurnInput.disabled = true;
  if (el.btnLiveSend) el.btnLiveSend.disabled = true;

  try {
    const readyPromise = waitForReady(8000);
    await connectLiveCall({ preserveTranscript: live.dropped });
    const readyKind = await readyPromise;
    if (readyKind !== "timeout" && live.ws && live.ws.readyState === WebSocket.OPEN) {
      if (sendLiveTextTurn(text) && el.liveTurnInput) {
        el.liveTurnInput.value = "";
      }
    }
  } finally {
    submittingTextTurn = false;
    if (el.liveTurnInput) {
      el.liveTurnInput.disabled = false;
      el.liveTurnInput.focus();
    }
    if (el.btnLiveSend) el.btnLiveSend.disabled = false;
  }
});

el.primaryActionBtn?.addEventListener("click", () => {
  const snap = getCurrentSnapshot();
  if (snap.manager.cta.startLiveCall || snap.manager.cta.action === "start_call") {
    state.scenarioId = "live";
    connectLiveCall({ preserveTranscript: false });
    return;
  }
  if (snap.manager.cta.action === "resume_call") {
    connectLiveCall({ preserveTranscript: true });
    return;
  }
  if (snap.manager.cta.action === "end_call") {
    disconnectLiveCall({ markDropped: false });
    return;
  }
  state.actionDone[state.scenarioId] = !state.actionDone[state.scenarioId];
  render();
});

el.copySummaryBtn?.addEventListener("click", async () => {
  const snap = getCurrentSnapshot();
  const m = snap.manager;
  const filledRows = (m.rows || [])
    .filter((r) => r.v && r.v !== "—")
    .map((r) => `${r.k}: ${r.v}`);
  const lines = [
    `Итог: ${m.outcome?.label || m.summary}`,
    ...filledRows,
  ].join("\n");
  try {
    if (navigator.clipboard) await navigator.clipboard.writeText(lines);
  } catch {}
  const prev = el.copySummaryBtn.textContent;
  el.copySummaryBtn.textContent = "Скопировано ✓";
  setTimeout(() => {
    el.copySummaryBtn.textContent = prev;
  }, 1500);
});

el.boardGrid?.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-open-scenario]");
  if (!btn) return;
  state.scenarioId = btn.dataset.openScenario;
  setView("single");
  render();
});

const EYE_ICON = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>`;
const EYE_OFF_ICON = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>`;

function setCleanMode(enabled) {
  if (!el.cleanModeBtn) return;
  state.cleanMode = Boolean(enabled);
  document.body.classList.toggle("is-clean-mode", state.cleanMode);
  el.cleanModeBtn.setAttribute("aria-pressed", String(state.cleanMode));
  if (state.cleanMode) {
    setView("single");
    el.cleanModeBtn.innerHTML = EYE_ICON;
    el.cleanModeBtn.setAttribute("aria-label", "Показать панель состояний");
    el.cleanModeBtn.title = "Показать панель состояний (H)";
  } else {
    el.cleanModeBtn.innerHTML = EYE_OFF_ICON;
    el.cleanModeBtn.setAttribute("aria-label", "Скрыть панель состояний и показать полный экран");
    el.cleanModeBtn.title = "Скрыть панель состояний (H)";
  }
}

el.cleanModeBtn?.addEventListener("click", () => setCleanMode(!state.cleanMode));

window.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
  if (el.cleanModeBtn && (e.key === "h" || e.key === "H" || e.key === "р" || e.key === "Р")) {
    setCleanMode(!state.cleanMode);
    return;
  }
  if (el.scenarioBar) {
    if (e.key === "0") {
      state.scenarioId = "live";
      setView("single");
      render();
      return;
    }
    const idx = Number(e.key) - 1;
    if (idx >= 0 && idx < SCENARIOS.length) {
      state.scenarioId = SCENARIOS[idx].id;
      setView("single");
      render();
    }
  }
});

if (el.liveCallerInput) {
  el.liveCallerInput.value = "";
}
document.documentElement.setAttribute("data-theme", "light");
analyticsCtrl.init();
setTheme("light");
setView(state.view);
if (el.cleanModeBtn) setCleanMode(state.cleanMode);
if (el.boardGrid) renderBoard();
render();
loadHealth();
analyticsCtrl.refreshPulse();
