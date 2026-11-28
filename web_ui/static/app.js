import { VoiceAudioEngine, VoiceWaveCanvas } from "/static/voice-audio.js";

const el = (id) => document.getElementById(id);

const STEP_ORDER = [
  "GREETING_ROUTER",
  "ADDRESS_CHECK",
  "NEEDS_DISCOVERY",
  "RECOMMEND_COMPARE",
  "REFINE_AND_OBJECTIONS",
  "CONFIRM_AND_SLOT",
];

const PAYMENT_LABELS = {
  promo: "Промо-период",
  "30d": "Помесячно (30 дн.)",
  "90d": "Абонемент 90 дн.",
  "180d": "Абонемент 180 дн.",
  "365d": "Абонемент 365 дн.",
};

const AGREEMENT_LABELS = {
  CONDITIONS_AGREED: "Условия согласованы",
  TECH_CHECK_REQUIRED: "Нужна проверка адреса",
  ROUTED_TO_DEPARTMENT: "Передано в отдел",
};

const FILLER_STATUS = {
  check_address: "Проверяет базу адресов…",
  recommend_tariffs: "Подбирает тарифы…",
  recalc_post_promo: "Пересчитывает после акции…",
  create_ticket: "Оформляет заявку…",
};

const SCENARIOS = {
  "1": [
    "Здравствуйте! Хотим подключить интернет на Комендантском проспекте, дом 17 корпус 1, квартира 42, этаж 5. Работаем из дома вдвоём, одновременные созвоны.",
    "А когда акция закончится, сколько мы будем платить? Нам важно после акции не дороже 800 рублей в месяц.",
    "Давайте, подходит, оформляйте заявку! Завтра днём, меня зовут Анна Иванова, телефон +79991112233.",
  ],
  "2": [
    "Здравствуйте, мне интернет на Парашютную улицу, дом восемнадцать корпус один, мы работаем из дома вдвоём.",
    "Ой, секунду, это я сейчас тут живу. Переезжаю во второй корпус!",
    "Да, оформите запрос на проверку адреса, меня зовут Илья Петров, телефон +79994445566.",
  ],
  "3": [
    "Здравствуйте! Хочу СкайНэт 100 на Комендантский проспект, дом 17 корпус 1. У нас трёшка, 4 человека, одновременные созвоны и старый роутер 5 лет.",
    "Понял, а после акции сколько выйдет по абонементу? И нужен ваш новый роутер.",
    "Отлично, давайте оформляем на выходные утром, меня зовут Максим Соколов, телефон +79995556677.",
  ],
};

let ws = null;
let sessionId = null;
let connectionSeq = 0;
let prevState = null;
let lastAudit = null;
let auditExpanded = false;
let scenarioRunToken = 0;
let currentVoiceMode = "idle";
let speakFallbackTimer = null;
let interimEl = null;
let lastSentText = "";
let lastSentAt = 0;
let pendingReadyResolve = null;
let pendingReplyResolve = null;
let pendingPlaybackResolve = null;
let ttsConfigured = false;
let receivedBinaryAudioThisTurn = false;

const wave = new VoiceWaveCanvas(el("voiceWave"));
wave.start();

const audio = new VoiceAudioEngine({
  onMicFrame(pcm16) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(pcm16);
    }
  },
  onLevel({ micRms, playbackRms, playing }) {
    wave.setLevels(micRms, playbackRms);
    if (playing && currentVoiceMode !== "speaking") {
      setVoiceState("speaking", "Марина говорит…");
    }
  },
  onPlaybackState(playing, flushed) {
    if (playing) {
      clearTimeout(speakFallbackTimer);
      setVoiceState("speaking", "Марина говорит…");
    } else {
      if (pendingPlaybackResolve) {
        const res = pendingPlaybackResolve;
        pendingPlaybackResolve = null;
        res();
      }
      if (!flushed && ws && ws.readyState === WebSocket.OPEN && currentVoiceMode === "speaking") {
        setVoiceState("listening", audio.micAvailable && !audio.muted ? "Слушает вас…" : "Ждёт вашу реплику…");
      }
    }
  },
  onVoiceBargeIn() {
    sendBargeIn("voice");
  },
  onStatus(info) {
    updateVoiceMeta(info);
  },
});

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeUrl(url) {
  const s = String(url || "").trim();
  return /^https?:\/\//i.test(s) ? s : "https://skynet.ru";
}

function formatRub(val) {
  if (val === null || val === undefined || val === "") return "—";
  return `${Number(val).toLocaleString("ru-RU")} ₽`;
}

function formatAddressLabel(a) {
  if (!a) return "";
  if (a.normalized_label) return a.normalized_label;
  const parts = [];
  if (a.city && a.city !== "Санкт-Петербург") parts.push(a.city);
  if (a.street) parts.push(a.street);
  if (a.house) parts.push(`д. ${a.house}`);
  if (a.corpus) parts.push(`корп. ${a.corpus}`);
  if (a.building) parts.push(`стр. ${a.building}`);
  if (a.literal) parts.push(`лит. ${a.literal}`);
  return parts.join(", ");
}

function nowTime() {
  return new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function updateVoiceMeta(info = {}) {
  const metaEl = el("voiceMeta");
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    metaEl.textContent = "Нажмите «Позвонить Марине» или выберите сценарий";
    return;
  }
  if (audio.micAvailable) {
    metaEl.textContent = audio.muted ? "Микрофон заглушен · доступен ввод текстом" : "PCM16 16 кГц · микрофон активен (barge-in вкл)";
  } else {
    metaEl.textContent = info.reason ? `${info.reason} · текстовый режим активен` : "Текстовый режим + воспроизведение 16 кГц";
  }
}

function setVoiceState(mode, labelText) {
  currentVoiceMode = mode;
  const strip = el("voiceStrip");
  strip.setAttribute("data-mode", mode);
  el("voiceStatusLabel").textContent = labelText;
  wave.setMode(mode);

  const callActive = Boolean(ws && ws.readyState === WebSocket.OPEN);
  el("btnBargeIn").disabled = !callActive || (mode !== "speaking" && !audio.isPlaying);
  el("btnMute").disabled = !callActive || !audio.micAvailable;
  el("btnMute").textContent = audio.muted ? "Микрофон выкл" : "Микрофон вкл";
}

function updateCallButtons(connected) {
  const btn = el("btnCall");
  if (connected) {
    btn.textContent = "Завершить звонок";
    btn.classList.remove("primary");
    btn.classList.add("danger");
  } else {
    btn.textContent = "Позвонить Марине";
    btn.classList.remove("danger");
    btn.classList.add("primary");
  }
}

function clearTranscriptPlaceholder() {
  const empty = el("transcript").querySelector(".transcript-empty");
  if (empty) empty.remove();
}

function appendMsg(role, text, customTag = null) {
  clearTranscriptPlaceholder();
  const box = el("transcript");
  const div = document.createElement("div");
  div.className = `msg ${role}`;

  if (role === "system") {
    div.textContent = text;
  } else {
    const speaker =
      customTag ||
      (role === "user"
        ? "Клиент"
        : role === "assistant"
        ? "Марина · SkyNet"
        : role === "filler"
        ? "⚡ RAM-мостик"
        : "Распознавание…");
    div.innerHTML = `<div class="msg-head"><span>${escapeHtml(speaker)}</span><span>${nowTime()}</span></div><div>${escapeHtml(text)}</div>`;
  }

  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

function showInterimTranscript(text) {
  clearTranscriptPlaceholder();
  if (!interimEl) {
    interimEl = appendMsg("interim", text, "Клиент (речь…)");
  } else {
    const body = interimEl.lastElementChild;
    if (body) body.textContent = text;
  }
  const box = el("transcript");
  box.scrollTop = box.scrollHeight;
}

function clearInterimTranscript() {
  if (interimEl) {
    interimEl.remove();
    interimEl = null;
  }
}

function flashElement(elm) {
  if (!elm) return;
  elm.classList.remove("flash");
  void elm.offsetWidth;
  elm.classList.add("flash");
}

function sendBargeIn(source = "button") {
  audio.flushPlayback(40, 900);
  clearTimeout(speakFallbackTimer);
  if (pendingPlaybackResolve) {
    const res = pendingPlaybackResolve;
    pendingPlaybackResolve = null;
    res();
  }
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "barge_in" }));
  }
  setVoiceState("interrupted", source === "voice" ? "Перебито голосом — слушаю вас" : "Речь остановлена — слушаю вас");
  setTimeout(() => {
    if (ws && ws.readyState === WebSocket.OPEN && currentVoiceMode === "interrupted") {
      setVoiceState("listening", audio.micAvailable && !audio.muted ? "Слушает вас…" : "Ждёт вашу реплику…");
    }
  }, 900);
}

function renderStepper(node) {
  const items = Array.from(el("nodeStepper").querySelectorAll("li"));
  const idx = node === "EXIT" ? STEP_ORDER.length : STEP_ORDER.indexOf(node);
  items.forEach((li, i) => {
    li.classList.remove("active", "done");
    if (idx >= 0) {
      if (i < idx) li.classList.add("done");
      else if (i === idx) li.classList.add("active");
    }
  });
}

function verdictMeta(verdict) {
  switch (verdict) {
    case "IDEAL":
      return { label: "Идеально", barClass: "", pillClass: "ok" };
    case "GOOD_WITH_HEADROOM":
      return { label: "С запасом", barClass: "good", pillClass: "" };
    case "TIGHT_FIT":
      return { label: "Впритык", barClass: "tight", pillClass: "warn" };
    case "OVER_BUDGET":
      return { label: "Выше бюджета", barClass: "tight", pillClass: "warn" };
    case "UNDERPOWERED":
      return { label: "Слабоват", barClass: "bad", pillClass: "bad" };
    case "UNAVAILABLE":
      return { label: "Недоступен", barClass: "bad", pillClass: "bad" };
    default:
      return { label: verdict || "—", barClass: "", pillClass: "muted-pill" };
  }
}

function renderState(state) {
  if (!state) return;

  const prev = prevState;
  const node = state.node || "GREETING_ROUTER";
  el("nodeBadge").textContent = node;
  renderStepper(node);

  // 1. Address & Coverage
  const a = state.address || {};
  const cov = state.coverage || {};
  const status = a.status || cov.status || "UNKNOWN";
  const prevAddrKey = prev ? `${prev.address?.street}|${prev.address?.house}|${prev.address?.corpus}|${prev.address?.status}` : "";
  const curAddrKey = `${a.street}|${a.house}|${a.corpus}|${status}`;
  const addressChanged = Boolean(prev && prevAddrKey !== curAddrKey);

  const badge = el("coverageStatusBadge");
  badge.className = "status-badge";
  if (!a.street) {
    badge.classList.add("neutral");
    badge.textContent = "ОЖИДАНИЕ";
    el("addressBox").innerHTML = `<span class="muted">Ожидаем улицу, дом и корпус...</span>`;
  } else {
    const statusMap = {
      READY: ["ready", "READY · ПОДКЛЮЧЁН"],
      UNKNOWN: ["unknown", "UNKNOWN · ПРОВЕРКА"],
      PLANNED: ["planned", "PLANNED · В ПЛАНЕ"],
      B2B_ONLY: ["b2b", "B2B_ONLY · ТОЛЬКО ЮРЛИЦА"],
    };
    const [cls, lbl] = statusMap[status] || ["neutral", status];
    badge.classList.add(cls);
    badge.textContent = lbl;

    const techText = cov.tech ? `${String(cov.tech).toUpperCase()}, до ${cov.max_mbps || 0} Мбит/с` : "требует проверки";
    const promoText =
      status === "READY"
        ? cov.promo_eligible
          ? "Промо «Хочу» доступно"
          : "Промо не действует (только базовые)"
        : "Промо не подтверждено";
    el("addressBox").innerHTML = `
      <div><strong>${escapeHtml(formatAddressLabel(a))}</strong></div>
      <div class="muted" style="margin-top:4px;">
        Технология: <b>${escapeHtml(techText)}</b><br/>
        Акции: <b>${escapeHtml(promoText)}</b>
      </div>
      ${cov.note ? `<div class="muted" style="margin-top:4px;font-size:12px;">${escapeHtml(cov.note)}</div>` : ""}
    `;
    if (addressChanged) flashElement(el("addressCard"));
  }

  // 2. Needs flags with pop-in animation for newly detected keys
  const n = state.needs || {};
  const flagEntries = [];
  if (n.property_type === "house") flagEntries.push(["property_type", "Частный дом", ""]);
  if (n.people_count) flagEntries.push(["people_count", `Людей: ${n.people_count}`, ""]);
  if (n.rooms_count) flagEntries.push(["rooms_count", `Комнат: ${n.rooms_count}`, ""]);
  if (n.simultaneous_calls) flagEntries.push(["simultaneous_calls", `Созвонов: ${n.simultaneous_calls}`, "green"]);
  if (n.work_from_home) flagEntries.push(["work_from_home", "Удалёнка / созвоны", "green"]);
  if (n.gaming_or_4k) flagEntries.push(["gaming_or_4k", "Игры / 4K", ""]);
  if (n.needs_tv) flagEntries.push(["needs_tv", n.tv_is_smart === false ? "ТВ (без Smart)" : "Нужно ТВ", ""]);
  if (n.needs_external_ip) flagEntries.push(["needs_external_ip", "Белый IP", ""]);
  if (n.budget_post_promo_max_rub) flagEntries.push(["budget", `После акции ≤ ${n.budget_post_promo_max_rub} ₽`, "amber"]);
  if (n.stay_months) flagEntries.push(["stay_months", `Срок: ${n.stay_months} мес.`, ""]);
  if (n.has_own_router !== null && n.has_own_router !== undefined) {
    const routerTxt = n.has_own_router
      ? n.router_gigabit === false
        ? "Старый роутер (<100 Мбит)"
        : "Свой роутер"
      : "Нужен роутер SkyNet";
    flagEntries.push(["router", routerTxt, n.router_gigabit === false ? "amber" : ""]);
  }
  if (n.requested_tariff_id) flagEntries.push(["req_tariff", `Запрос: ${n.requested_tariff_id}`, "amber"]);

  const prevNeedSet = new Set(window.__prevNeedKeys || []);
  window.__prevNeedKeys = flagEntries.map(([k]) => k);
  el("needsBox").innerHTML = flagEntries.length
    ? flagEntries
        .map(([k, label, tone]) => {
          const isNew = !prevNeedSet.has(k);
          return `<span class="flag-chip ${tone} ${isNew ? "flag-pop" : ""}">${escapeHtml(label)}</span>`;
        })
        .join("")
    : `<span class="muted">Собираем вводные...</span>`;

  const ppFlag = el("postPromoFlag");
  if (state.post_promo_explained) {
    ppFlag.textContent = "Пост-промо озвучено";
    ppFlag.className = "mini-pill ok";
  } else {
    ppFlag.textContent = "Пост-промо не озвучено";
    ppFlag.className = "mini-pill muted-pill";
  }

  // 3. Recommendations: Client Tariff Cards + Alerts + CRM Scoring Bars
  const rec = state.recommendations;
  const bwBadge = el("bandwidthBadge");
  const checkAlert = el("tariffCheckAlert");
  const routerAlert = el("routerWarningAlert");

  if (!rec) {
    bwBadge.classList.add("hidden");
    checkAlert.classList.add("hidden");
    routerAlert.classList.add("hidden");
    el("scoringBars").innerHTML = `<span class="muted">${
      status === "UNKNOWN"
        ? "Прежний подбор сброшен — ждём проверку нового адреса/корпуса."
        : "Ожидаем расчёт после проверки адреса..."
    }</span>`;
    el("equipmentScoring").classList.add("hidden");
    el("tariffCards").innerHTML = `<div class="empty-card">${
      addressChanged && status === "UNKNOWN"
        ? `<strong>Адрес изменён (${escapeHtml(formatAddressLabel(a))}).</strong> Прежние тарифы сброшены — подключение по новому корпусу пока не подтверждено, оформляем запрос на проверку.`
        : "Назовите адрес в Санкт-Петербурге или ЛО и расскажите о задачах семьи — здесь появится сравнение 1–2 подходящих вариантов."
    }</div>`;
  } else {
    bwBadge.classList.remove("hidden");
    bwBadge.textContent = `Пик семьи ~${rec.estimated_bandwidth_mbps} Мбит/с · нужно ≥ ${rec.recommended_min_mbps} Мбит/с`;

    if (rec.requested_tariff_check) {
      const rc = rec.requested_tariff_check;
      checkAlert.classList.remove("hidden");
      checkAlert.innerHTML = `<strong>Проверка вашего варианта «${escapeHtml(rc.requested_tariff_name)}»:</strong> ${escapeHtml(rc.spoken_explanation)}`;
    } else {
      checkAlert.classList.add("hidden");
    }

    if (rec.router_warning) {
      routerAlert.classList.remove("hidden");
      routerAlert.innerHTML = `<strong>Проверка роутера:</strong> ${escapeHtml(rec.router_warning)}`;
    } else {
      routerAlert.classList.add("hidden");
    }

    const prevTopIds = (prev?.recommendations?.top_tariffs || []).map((x) => x.tariff_id).join(",");
    const curTopIds = (rec.top_tariffs || []).map((x) => x.tariff_id).join(",");
    const topChanged = prevTopIds !== curTopIds;

    el("tariffCards").innerHTML = (rec.top_tariffs || []).length
      ? rec.top_tariffs
          .map((t, idx) => {
            const p = t.price || {};
            const nowRub = t.is_promo && p.promo_monthly_rub !== null ? p.promo_monthly_rub : p.post_promo_monthly_rub;
            const abonRub = p.post_promo_365d_monthly_rub || p.post_promo_180d_monthly_rub || p.post_promo_monthly_rub;
            const nowSub = t.is_promo
              ? `Промо ${p.promo_days} дн. · взнос ${formatRub(p.activation_deposit_rub)}`
              : `Монтаж ${formatRub(p.connection_fee_30d_rub)}`;
            const vm = verdictMeta(t.fit_verdict);

            return `
            <article class="tariff-card ${idx === 0 ? "best-pick" : ""} ${topChanged ? "card-updated" : ""}">
              <div class="tariff-top">
                <div>
                  <div class="tariff-name">${escapeHtml(t.name)}</div>
                  <div class="tariff-speed">${t.speed_mbps} Мбит/с · ${t.score_pct}% совпадение</div>
                </div>
                <span class="mini-pill ${vm.pillClass}">${idx === 0 ? "Рекомендуем" : vm.label}</span>
              </div>

              <div class="price-grid">
                <div class="price-cell">
                  <div class="price-label">Сейчас</div>
                  <div class="price-value">${formatRub(nowRub)}/мес</div>
                  <div class="price-sub">${escapeHtml(nowSub)}</div>
                </div>
                <div class="price-cell highlight-post">
                  <div class="price-label">После акции</div>
                  <div class="price-value">${formatRub(p.post_promo_monthly_rub)}/мес</div>
                  <div class="price-sub">${escapeHtml(t.post_promo_tariff_name)} (помесячно)</div>
                </div>
                <div class="price-cell">
                  <div class="price-label">Абонемент 365 дн.</div>
                  <div class="price-value">${formatRub(abonRub)}/мес</div>
                  <div class="price-sub">Итог 1 год: ${formatRub(p.first_year_total_abonement_post_rub)}</div>
                </div>
                <div class="price-cell highlight-save">
                  <div class="price-label">Экономия за год</div>
                  <div class="price-value">${formatRub(p.annual_savings_with_abonement_rub)}</div>
                  <div class="price-sub">vs помесячной оплаты</div>
                </div>
              </div>

              <div class="tariff-notes">
                <div>${escapeHtml(t.human_speed_explainer)}</div>
                ${(t.included_extras || []).length ? `<div><b>Бонусы:</b> ${escapeHtml(t.included_extras.slice(0, 2).join(" · "))}</div>` : ""}
              </div>

              <div class="tariff-footer">
                <a class="source-link" href="${safeUrl(t.source_url)}" target="_blank" rel="noopener noreferrer">skynet.ru ↗</a>
                <span class="muted">Проверено ${escapeHtml(t.verified_at)}</span>
              </div>
            </article>`;
          })
          .join("")
      : `<div class="empty-card">Нет доступных тарифов по текущим ограничениям дома.</div>`;

    // CRM Scoring Bars
    el("scoringBars").innerHTML = (rec.all_scored_tariffs || [])
      .slice(0, 5)
      .map((t) => {
        const vm = verdictMeta(t.fit_verdict);
        return `
        <div class="bar-row">
          <div class="bar-label">
            <span>${escapeHtml(t.name)} <span class="mini-pill ${vm.pillClass}">${escapeHtml(vm.label)}</span></span>
            <span class="bar-score">${t.score_pct}%</span>
          </div>
          <div class="bar-track"><div class="bar-fill ${vm.barClass}" style="width:${t.score_pct}%"></div></div>
          ${(t.human_reasons || []).length ? `<div class="bar-reason">${escapeHtml(t.human_reasons[0])}</div>` : ""}
        </div>`;
      })
      .join("");

    // Equipment Scoring
    const eqBox = el("equipmentScoring");
    const eqList = (rec.equipment || []).slice(0, 3);
    if (eqList.length) {
      eqBox.classList.remove("hidden");
      eqBox.innerHTML =
        `<div class="eq-title">Скоринг оборудования</div>` +
        eqList
          .map(
            (eq) => `
          <div class="bar-row">
            <div class="bar-label">
              <span>${escapeHtml(eq.model_name)} <span class="mini-pill ${eq.needed === "RECOMMENDED" ? "ok" : "muted-pill"}">${
                eq.needed === "RECOMMENDED" ? "Рекомендовано" : "Опционально"
              }</span></span>
              <span class="bar-score">${eq.score_pct}% · ${formatRub(eq.price_rub)}</span>
            </div>
            <div class="bar-track"><div class="bar-fill ${eq.needed === "RECOMMENDED" ? "" : "good"}" style="width:${eq.score_pct}%"></div></div>
            <div class="bar-reason">
              ${escapeHtml(eq.human_reason)} · <a class="source-link" href="${safeUrl(eq.source_url)}" target="_blank" rel="noopener noreferrer">skynet.ru (${escapeHtml(eq.verified_at)})</a>
            </div>
          </div>`
          )
          .join("");
    } else {
      eqBox.classList.add("hidden");
    }
  }

  // 4. Order Form Fields (/order/)
  const of = state.order_fields || {};
  const prevOf = prev?.order_fields || {};
  const condBadge = el("conditionsBadge");
  if (state.conditions_confirmed) {
    condBadge.textContent = "Условия согласованы ✓";
    condBadge.className = "mini-pill ok";
  } else {
    condBadge.textContent = "Ожидает подтверждения";
    condBadge.className = "mini-pill muted-pill";
  }

  const fullName = [of.first_name, of.last_name].filter(Boolean).join(" ").trim();
  const prevFullName = [prevOf.first_name, prevOf.last_name].filter(Boolean).join(" ").trim();
  const flatFloor = [of.floor ? `эт. ${of.floor}` : "", of.flat ? `кв. ${of.flat}` : ""].filter(Boolean).join(", ");
  const prevFlatFloor = [prevOf.floor ? `эт. ${prevOf.floor}` : "", prevOf.flat ? `кв. ${prevOf.flat}` : ""].filter(Boolean).join(", ");
  const slot = [of.work_date, of.work_time].filter(Boolean).join(" · ");
  const prevSlot = [prevOf.work_date, prevOf.work_time].filter(Boolean).join(" · ");

  const orderCells = [
    ["Имя и фамилия", fullName, prevFullName, false],
    ["Телефон", of.phone, prevOf.phone, false],
    ["Этаж / квартира", flatFloor, prevFlatFloor, false],
    ["Удобный слот", slot, prevSlot, false],
    ["Тариф", of.selected_tariff_id, prevOf.selected_tariff_id, false],
    ["Оплата", of.selected_tariff_id ? PAYMENT_LABELS[of.selected_payment_period] || of.selected_payment_period : "", prevOf.selected_tariff_id ? prevOf.selected_payment_period : "", false],
    ["При подключении", of.total_due_on_connect_rub !== null && of.total_due_on_connect_rub !== undefined ? formatRub(of.total_due_on_connect_rub) : "", prevOf.total_due_on_connect_rub, false],
    ["Комментарий", of.comment_for_installer, prevOf.comment_for_installer, false],
    ["После акции", of.post_promo_summary, prevOf.post_promo_summary, true],
  ];

  el("orderFieldsBox").innerHTML = orderCells
    .map(([k, val, prevVal, wide]) => {
      const filled = Boolean(val);
      const changed = Boolean(prev && String(val || "") !== String(prevVal || "") && filled);
      return `
      <div class="order-cell ${wide ? "wide" : ""} ${filled ? "filled" : ""} ${changed ? "flash" : ""}">
        <div class="order-k">${escapeHtml(k)}</div>
        <div class="order-v">${filled ? escapeHtml(val) : "—"}</div>
      </div>`;
    })
    .join("");

  prevState = structuredClone(state);
}

function renderActiveTicket(ticket) {
  const box = el("activeTicketBox");
  if (!ticket) {
    box.classList.add("hidden");
    return;
  }
  const isCheck = ticket.ticket_type !== "ORDER";
  const citations = (ticket.source_citations || [])
    .map((c) => `<a class="source-link" href="${safeUrl(c.url)}" target="_blank" rel="noopener noreferrer">Тариф (${escapeHtml(c.verified_at || "")}) ↗</a>`)
    .join(" · ");

  box.className = `active-ticket ${isCheck ? "check-type" : ""}`;
  box.innerHTML = `
    <div class="ticket-head">
      <span class="ticket-id">${escapeHtml(ticket.ticket_id)}</span>
      <span class="mini-pill ${isCheck ? "warn" : "ok"}">${escapeHtml(AGREEMENT_LABELS[ticket.agreement_status] || ticket.agreement_status)}</span>
    </div>
    <div style="font-size:13px;"><strong>${escapeHtml(formatAddressLabel(ticket.address) || "Адрес уточняется")}</strong></div>
    <div class="muted" style="font-size:12.5px;">${escapeHtml(ticket.needs_summary || "")}</div>
    ${ticket.tariff_snapshot?.name ? `<div style="font-size:12.5px;">Тариф: <b>${escapeHtml(ticket.tariff_snapshot.name)}</b> ${citations ? `· ${citations}` : ""}</div>` : ""}
    <div class="installer-reminder">
      <b>Памятка монтажника:</b> ${escapeHtml(ticket.payment_reminder)}
    </div>
  `;
}

function renderAuditReport(report) {
  lastAudit = report;
  if (!report) return;

  const pill = el("auditScorePill");
  pill.textContent = `${report.score}/100`;
  pill.className = `mini-pill ${report.passed_all_critical ? "ok" : "warn"}`;

  const checksHtml = (report.checks || [])
    .map(
      (c) => `
      <div class="audit-item">
        <span class="audit-mark ${c.passed ? "ok" : "fail"}">${c.passed ? "✓" : "✗"}</span>
        <div>
          <div><strong>${escapeHtml(c.title)}</strong> ${c.critical ? `<span class="mini-pill muted-pill">Критично</span>` : ""}</div>
          <div class="muted" style="font-size:12px;">${escapeHtml(c.detail)}</div>
        </div>
      </div>`
    )
    .join("");

  const fixesHtml = (report.suggested_fixes || []).length
    ? `<div class="muted" style="margin-top:6px;font-size:12px;"><b>Рекомендации:</b> ${escapeHtml(report.suggested_fixes.join("; "))}</div>`
    : "";

  el("auditBox").innerHTML = `
    <div class="audit-hero">
      <div class="audit-score-circle ${report.passed_all_critical ? "" : "warn"}">${report.score}/100</div>
      <div>
        <div style="font-weight:750;font-size:13.5px;color:var(--text);">${escapeHtml(report.summary_ru)}</div>
        <button id="btnToggleAudit" class="btn small ghost" type="button" style="margin-top:6px;">
          ${auditExpanded ? "Скрыть чеклист (7 правил)" : "Показать чеклист (7 правил)"}
        </button>
      </div>
    </div>
    <div id="auditChecksList" class="audit-checks ${auditExpanded ? "" : "hidden"}">
      ${checksHtml}
      ${fixesHtml}
    </div>
  `;

  el("btnToggleAudit")?.addEventListener("click", () => {
    auditExpanded = !auditExpanded;
    el("auditChecksList")?.classList.toggle("hidden", !auditExpanded);
    const btn = el("btnToggleAudit");
    if (btn) btn.textContent = auditExpanded ? "Скрыть чеклист (7 правил)" : "Показать чеклист (7 правил)";
  });
}

async function refreshTickets(selectLatest = false) {
  try {
    const r = await fetch("/api/tickets?limit=6");
    if (!r.ok) return;
    const data = await r.json();
    const items = data.items || [];
    if (selectLatest && items.length > 0) {
      renderActiveTicket(items[0]);
    }
    el("ticketsList").innerHTML = items.length
      ? items
          .map(
            (t) => `
          <button class="ticket-row" type="button" data-ticket-id="${escapeHtml(t.ticket_id)}">
            <div style="display:flex;justify-content:space-between;gap:6px;">
              <strong>${escapeHtml(t.ticket_id)}</strong>
              <span class="muted" style="font-size:11.5px;">${escapeHtml(AGREEMENT_LABELS[t.agreement_status] || t.agreement_status)}</span>
            </div>
            <div class="muted" style="font-size:12px;">${escapeHtml(formatAddressLabel(t.address) || t.needs_summary || "")}</div>
          </button>`
          )
          .join("")
      : "Пока нет заявок";

    el("ticketsList").querySelectorAll(".ticket-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tid = btn.getAttribute("data-ticket-id");
        if (!tid) return;
        const resp = await fetch(`/api/tickets/${encodeURIComponent(tid)}`);
        if (resp.ok) {
          renderActiveTicket(await resp.json());
        }
      });
    });
  } catch {}
}

async function loadHealth(retryCount = 0) {
  try {
    const r = await fetch("/health");
    if (!r.ok) return;
    const h = await r.json();
    ttsConfigured = Boolean(h.tts_configured);

    const healthBadge = el("healthBadge");
    if (healthBadge) {
      healthBadge.textContent = h.tts_configured
        ? `PCM16 · 16 кГц · ElevenLabs (${h.cached_phrases || 0} в кэше)`
        : "PCM16 · 16 кГц · Демо без TTS-ключа";
      healthBadge.className = `telemetry-pill ${h.tts_configured ? "ok" : "mock"}`;
    }

    const sttBadge = el("sttBadge");
    if (sttBadge) {
      if (h.stt_local_available) {
        sttBadge.textContent = "STT: GigaAM-v3 ONNX";
        sttBadge.className = "telemetry-pill ok";
      } else if (h.stt_error) {
        sttBadge.textContent = "STT: недоступен (текст)";
        sttBadge.className = "telemetry-pill mock";
        sttBadge.title = h.stt_error;
      } else {
        sttBadge.textContent = "STT: загрузка…";
        sttBadge.className = "telemetry-pill";
      }
    }

    const llmBadge = el("llmBadge");
    if (llmBadge) {
      if (h.llm_configured) {
        llmBadge.textContent = `LLM: ${h.llm_model || h.llm_provider || "API"}`;
        llmBadge.className = "telemetry-pill ok";
      } else {
        llmBadge.textContent = "NLU: Offline-эвристики";
        llmBadge.className = "telemetry-pill mock";
      }
    }

    const coverageBadge = el("coverageBadge");
    if (coverageBadge) {
      if (Number(h.coverage_public_records) > 0) {
        coverageBadge.textContent = `База: ${Number(h.coverage_public_records).toLocaleString("ru-RU")} домов + оверрайды`;
        coverageBadge.className = "telemetry-pill ok";
      } else {
        coverageBadge.textContent = "Учебные данные покрытия";
        coverageBadge.className = "telemetry-pill mock";
      }
    }

    if (h.stt_provider === "local" && !h.stt_local_available && !h.stt_error && retryCount < 15) {
      setTimeout(() => loadHealth(retryCount + 1), 2000);
    }
  } catch {}
}

function resetUiForFreshCall() {
  prevState = null;
  window.__prevNeedKeys = [];
  auditExpanded = false;
  lastAudit = null;
  el("transcript").innerHTML = `<div class="transcript-empty">Устанавливаем соединение с Мариной…</div>`;
  el("resumeBanner").classList.add("hidden");
  el("activeTicketBox").classList.add("hidden");
  el("auditScorePill").textContent = "Ожидание";
  el("auditScorePill").className = "mini-pill muted-pill";
  el("auditBox").innerHTML = "Запустится автоматически после оформления заявки или завершения звонка.";
  renderState({
    node: "GREETING_ROUTER",
    address: {},
    coverage: null,
    needs: {},
    recommendations: null,
    order_fields: {},
    post_promo_explained: false,
    conditions_confirmed: false,
  });
}

async function disconnectCall(reasonText = "Звонок завершён") {
  scenarioRunToken++;
  clearTimeout(speakFallbackTimer);
  audio.flushPlayback(30, 300);
  await audio.stop();
  if (ws) {
    const old = ws;
    ws = null;
    old.onclose = null;
    old.onmessage = null;
    try {
      old.close();
    } catch {}
  }
  updateCallButtons(false);
  setVoiceState("idle", reasonText);
  updateVoiceMeta();
}

async function connectCall({ preserveTranscript = false } = {}) {
  const seq = ++connectionSeq;
  if (ws) {
    const prevWs = ws;
    ws = null;
    prevWs.onclose = null;
    prevWs.onmessage = null;
    try {
      prevWs.close();
    } catch {}
  }

  audio.flushPlayback(20, 200);
  if (!preserveTranscript) {
    resetUiForFreshCall();
  }

  sessionId = Math.random().toString(16).slice(2, 12);
  setVoiceState("connecting", "Соединяем с Мариной…");

  await audio.start();
  if (seq !== connectionSeq) return;

  const callerId = encodeURIComponent(el("callerIdInput").value.trim());
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${proto}://${location.host}/ws/voice/${sessionId}?caller_id=${callerId}`);
  socket.binaryType = "arraybuffer";
  ws = socket;

  socket.onopen = () => {
    if (seq !== connectionSeq) return;
    updateCallButtons(true);
    updateVoiceMeta();
  };

  socket.onclose = () => {
    if (seq !== connectionSeq) return;
    ws = null;
    updateCallButtons(false);
    setVoiceState("idle", "Соединение закрыто");
    updateVoiceMeta();
  };

  socket.onerror = () => {
    if (seq !== connectionSeq) return;
    appendMsg("system", "Ошибка WebSocket-соединения с сервером.");
  };

  socket.onmessage = (ev) => {
    if (seq !== connectionSeq) return;

    if (ev.data instanceof ArrayBuffer) {
      receivedBinaryAudioThisTurn = true;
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
      if (msg.payload?.dropped_saved) {
        return;
      }
      if (!preserveTranscript) {
        el("resumeBanner").classList.add("hidden");
      }
      setVoiceState("listening", audio.micAvailable && !audio.muted ? "Слушает вас…" : "Ждёт вашу реплику…");
      if (pendingReadyResolve) {
        const res = pendingReadyResolve;
        pendingReadyResolve = null;
        res("ready");
      }
    } else if (msg.type === "session_resumed") {
      el("resumeBanner").classList.remove("hidden");
      el("resumeBannerText").textContent = `Абонент ${el("callerIdInput").value.trim()} — диалог восстановлен из чекпоинта (TTL 30 мин).`;
      appendMsg("system", "Соединение восстановлено · Продолжаем консультацию с сохранённого шага");
      setVoiceState("listening", audio.micAvailable && !audio.muted ? "Слушает вас…" : "Ждёт вашу реплику…");
      if (pendingReadyResolve) {
        const res = pendingReadyResolve;
        pendingReadyResolve = null;
        res("session_resumed");
      }
    } else if (msg.type === "transcript") {
      const role = msg.payload?.role || "user";
      const text = msg.payload?.text || "";
      const isFinal = msg.payload?.is_final !== false;
      const speechFinal = msg.payload?.speech_final !== false;
      if (!text) return;
      if (!isFinal || !speechFinal) {
        showInterimTranscript(text);
        return;
      }
      clearInterimTranscript();
      const duplicateLocal = role === "user" && text === lastSentText && Date.now() - lastSentAt < 4000;
      if (!duplicateLocal) {
        appendMsg(role, text);
      }
    } else if (msg.type === "filler_start") {
      audio.openInboundAudioGate();
      receivedBinaryAudioThisTurn = false;
      const cat = msg.payload?.category || "";
      appendMsg("filler", msg.payload?.text || "");
      setVoiceState("thinking", FILLER_STATUS[cat] || "Проверяет данные…");
    } else if (msg.type === "agent_reply") {
      clearInterimTranscript();
      audio.openInboundAudioGate();
      receivedBinaryAudioThisTurn = false;
      appendMsg("assistant", msg.payload?.text || "");
      setVoiceState("speaking", "Марина говорит…");

      clearTimeout(speakFallbackTimer);
      speakFallbackTimer = setTimeout(() => {
        if (!receivedBinaryAudioThisTurn && !audio.isPlaying) {
          if (pendingPlaybackResolve) {
            const res = pendingPlaybackResolve;
            pendingPlaybackResolve = null;
            res();
          }
          if (ws && ws.readyState === WebSocket.OPEN) {
            setVoiceState("listening", audio.micAvailable && !audio.muted ? "Слушает вас…" : "Ждёт вашу реплику…");
          }
        }
      }, ttsConfigured ? 2400 : 1100);

      if (pendingReplyResolve) {
        const res = pendingReplyResolve;
        pendingReplyResolve = null;
        res(msg.payload);
      }
    } else if (msg.type === "state_update") {
      renderState(msg.payload);
    } else if (msg.type === "ticket_created") {
      renderActiveTicket(msg.payload);
      refreshTickets(false);
    } else if (msg.type === "audit_report") {
      renderAuditReport(msg.payload);
    } else if (msg.type === "error") {
      appendMsg("system", `Ошибка: ${msg.payload?.detail || "неизвестный сбой"}`);
    }
  };
}

function sendTextTurn(text) {
  const clean = String(text || "").trim();
  if (!clean || !ws || ws.readyState !== WebSocket.OPEN) return false;
  if (audio.isPlaying || currentVoiceMode === "speaking") {
    sendBargeIn("text");
  }
  lastSentText = clean;
  lastSentAt = Date.now();
  appendMsg("user", clean);
  setVoiceState("thinking", "Обрабатывает реплику…");
  ws.send(JSON.stringify({ type: "text_turn", text: clean }));
  return true;
}

function waitForReady(timeoutMs = 5000) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (pendingReadyResolve) pendingReadyResolve = null;
      resolve("timeout");
    }, timeoutMs);
    pendingReadyResolve = (kind) => {
      clearTimeout(timer);
      resolve(kind);
    };
  });
}

function waitForReply(timeoutMs = 12000) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (pendingReplyResolve) pendingReplyResolve = null;
      resolve(null);
    }, timeoutMs);
    pendingReplyResolve = (payload) => {
      clearTimeout(timer);
      resolve(payload);
    };
  });
}

function waitForPlaybackOrPause(pauseMs = 650) {
  return new Promise((resolve) => {
    const done = () => setTimeout(resolve, pauseMs);
    if (!ttsConfigured && !audio.isPlaying) {
      done();
      return;
    }
    const timer = setTimeout(() => {
      if (pendingPlaybackResolve) pendingPlaybackResolve = null;
      done();
    }, 8000);
    pendingPlaybackResolve = () => {
      clearTimeout(timer);
      done();
    };
  });
}

async function runScenario(scenId) {
  const lines = SCENARIOS[scenId];
  if (!lines) return;

  const token = ++scenarioRunToken;
  document.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active-chip", c.getAttribute("data-scen") === scenId));

  // Fresh caller ID so consecutive demo scenarios start cleanly instead of resuming a previous scenario
  el("callerIdInput").value = `+7999${scenId}${String(Math.floor(100000 + Math.random() * 899999))}`;

  const readyPromise = waitForReady();
  const greetingPromise = waitForReply();
  await connectCall({ preserveTranscript: false });
  if (token !== scenarioRunToken) return;

  await readyPromise;
  await greetingPromise;
  if (token !== scenarioRunToken) return;
  await waitForPlaybackOrPause(450);

  for (const line of lines) {
    if (token !== scenarioRunToken || !ws || ws.readyState !== WebSocket.OPEN) return;
    const replyPromise = waitForReply();
    sendTextTurn(line);
    await replyPromise;
    if (token !== scenarioRunToken) return;
    await waitForPlaybackOrPause(550);
  }
}

el("btnCall").addEventListener("click", () => {
  document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active-chip"));
  if (ws && ws.readyState === WebSocket.OPEN) {
    disconnectCall("Звонок завершён");
  } else {
    connectCall({ preserveTranscript: false });
  }
});

el("btnNewCaller").addEventListener("click", () => {
  document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active-chip"));
  el("callerIdInput").value = `+7999${String(Math.floor(1000000 + Math.random() * 8999999))}`;
});

el("btnMute").addEventListener("click", () => {
  audio.setMuted(!audio.muted);
  setVoiceState(currentVoiceMode, el("voiceStatusLabel").textContent);
  updateVoiceMeta();
});

el("btnBargeIn").addEventListener("click", () => {
  sendBargeIn("button");
});

el("btnDrop").addEventListener("click", async () => {
  scenarioRunToken++;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "simulate_drop" }));
    audio.flushPlayback(20, 400);
    appendMsg("system", "⚡ Обрыв связи · Чекпоинт сохранён (30 мин) — перезваниваем…");
    setVoiceState("dropped", "Обрыв связи · Перезвон через 0.7 сек…");
    const prevWs = ws;
    ws = null;
    prevWs.onclose = null;
    prevWs.onmessage = null;
    setTimeout(() => {
      try {
        prevWs.close();
      } catch {}
      connectCall({ preserveTranscript: true });
    }, 650);
  } else {
    appendMsg("system", "Перезваниваем с тем же номером для восстановления сессии…");
    connectCall({ preserveTranscript: true });
  }
});

el("turnForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = el("turnInput").value.trim();
  if (!text) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    appendMsg("system", "Сначала нажмите «Позвонить Марине», чтобы начать разговор.");
    return;
  }
  if (sendTextTurn(text)) {
    el("turnInput").value = "";
  }
});

document.querySelectorAll(".chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    const scen = btn.getAttribute("data-scen");
    runScenario(scen);
  });
});

loadHealth();
refreshTickets(false);
setVoiceState("idle", "Готова к звонку");
