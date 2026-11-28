let ws = null;
let sessionId = null;

const el = (id) => document.getElementById(id);

function appendMsg(role, text) {
  const box = el("transcript");
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

function renderState(state) {
  if (!state) return;
  el("nodeBadge").textContent = state.node || "UNKNOWN";

  const a = state.address || {};
  const cov = state.coverage || {};
  el("addressBox").innerHTML = a.street
    ? `<strong>${a.normalized_label || a.street}</strong><br/>Статус: <b>${a.status}</b> (${cov.tech || "—"}, до ${cov.max_mbps || 0} Мбит/с)`
    : "Ожидаем адрес...";

  const n = state.needs || {};
  const tags = [];
  if (n.people_count) tags.push(`Людей: ${n.people_count}`);
  if (n.rooms_count) tags.push(`Комнат: ${n.rooms_count}`);
  if (n.work_from_home) tags.push("Удалёнка / созвоны");
  if (n.budget_post_promo_max_rub) tags.push(`Бюджет после акции ≤ ${n.budget_post_promo_max_rub} ₽`);
  if (n.has_own_router !== null && n.has_own_router !== undefined) tags.push(n.has_own_router ? "Свой роутер" : "Нужен роутер");
  el("needsBox").innerHTML = tags.length ? tags.map((t) => `• ${t}`).join("<br/>") : "Собираем вводные...";

  const rec = state.recommendations;
  if (rec && rec.all_scored_tariffs) {
    el("scoringBars").innerHTML = rec.all_scored_tariffs
      .slice(0, 4)
      .map(
        (t) => `
        <div class="bar-row">
          <div class="bar-label"><span>${t.name}</span><span>${t.score_pct}%</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:${t.score_pct}%"></div></div>
        </div>`
      )
      .join("");
    el("tariffCards").innerHTML = (rec.top_tariffs || [])
      .map(
        (t) => `
        <div class="card">
          <h3>${t.name} (${t.speed_mbps} Мбит/с)</h3>
          <div class="muted">
            Сейчас: <b>${t.price.promo_monthly_rub ?? t.price.post_promo_monthly_rub} ₽/мес</b><br/>
            После акции: <b>${t.price.post_promo_monthly_rub} ₽/мес</b> (абонемент от <b>${t.price.post_promo_365d_monthly_rub ?? t.price.post_promo_monthly_rub} ₽</b>)<br/>
            <a href="${t.source_url}" target="_blank" style="color:var(--accent)">Источник SkyNet (${t.verified_at})</a>
          </div>
        </div>`
      )
      .join("");
  }
}

async function refreshTickets() {
  const r = await fetch("/api/tickets?limit=5");
  const data = await r.json();
  const items = data.items || [];
  el("ticketsList").innerHTML = items.length
    ? items
        .map((t) => `<div><b>${t.ticket_id}</b> · ${t.agreement_status}<br/><span class="muted">${t.address.normalized_label || ""}</span></div>`)
        .join("<hr style='border-color:var(--border)'/>")
    : "Пока нет заявок";
}

function connectCall() {
  if (ws) ws.close();
  sessionId = Math.random().toString(16).slice(2, 12);
  el("transcript").innerHTML = "";
  const callerId = encodeURIComponent(el("callerIdInput").value.trim());
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/voice/${sessionId}?caller_id=${callerId}`);
  ws.onmessage = (ev) => {
    if (typeof ev.data !== "string") return;
    const msg = JSON.parse(ev.data);
    if (msg.type === "filler_start") appendMsg("filler", msg.payload.text);
    if (msg.type === "agent_reply") appendMsg("assistant", msg.payload.text);
    if (msg.type === "state_update") renderState(msg.payload);
    if (msg.type === "ticket_created") refreshTickets();
    if (msg.type === "audit_report") {
      el("auditBox").innerHTML = `<b>${msg.payload.score}/100</b><br/><span class="muted">${msg.payload.summary_ru}</span>`;
    }
  };
}

el("btnCall").addEventListener("click", connectCall);
el("btnDrop").addEventListener("click", () => {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "simulate_drop" }));
    setTimeout(connectCall, 350);
  }
});

el("turnForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = el("turnInput").value.trim();
  if (!text || !ws || ws.readyState !== WebSocket.OPEN) return;
  appendMsg("user", text);
  ws.send(JSON.stringify({ type: "text_turn", text }));
  el("turnInput").value = "";
});

document.querySelectorAll(".chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    const scen = btn.getAttribute("data-scen");
    if (!ws || ws.readyState !== WebSocket.OPEN) connectCall();
    const lines =
      scen === "1"
        ? [
            "Здравствуйте! Хотим подключить интернет на Комендантском проспекте, дом 17 корпус 1. Работаем из дома вдвоём, одновременные созвоны.",
            "А когда акция закончится, сколько мы будем платить? Нам важно после акции не дороже 800 рублей в месяц.",
            "Давайте, подходит, оформляйте заявку! Завтра днём, меня зовут Анна Иванова, телефон +79991112233.",
          ]
        : [
            "Здравствуйте, мне интернет на Парашютную улицу, дом восемнадцать корпус один, мы работаем из дома вдвоём.",
            "Ой, секунду, это я сейчас тут живу. Переезжаю во второй корпус!",
            "Да, оформите запрос на проверку адреса, телефон +79994445566.",
          ];
    let delay = 500;
    lines.forEach((line) => {
      setTimeout(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          appendMsg("user", line);
          ws.send(JSON.stringify({ type: "text_turn", text: line }));
        }
      }, delay);
      delay += 700;
    });
  });
});

refreshTickets();
