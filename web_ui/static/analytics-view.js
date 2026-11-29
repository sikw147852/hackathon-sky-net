import { escapeHtml } from "/static/snapshot-adapter.js";

function isNum(val) {
  return val !== null && val !== undefined && val !== "" && Number.isFinite(Number(val));
}

function fmtInt(val) {
  if (!isNum(val)) return "—";
  return Math.round(Number(val)).toLocaleString("ru-RU");
}

function fmtNum(val, maxFrac = 1) {
  if (!isNum(val)) return "—";
  return Number(val).toLocaleString("ru-RU", { maximumFractionDigits: maxFrac });
}

function fmtPct(val) {
  if (!isNum(val)) return "—";
  return `${Number(val).toLocaleString("ru-RU", { maximumFractionDigits: 1 })}%`;
}

function fmtRub(val) {
  if (!isNum(val)) return "—";
  return `${Math.round(Number(val)).toLocaleString("ru-RU")} ₽`;
}

function fmtMs(val) {
  if (!isNum(val)) return "—";
  return `${Math.round(Number(val)).toLocaleString("ru-RU")} мс`;
}

function fmtDuration(sec) {
  if (!isNum(sec)) return "—";
  const total = Math.max(0, Math.round(Number(sec)));
  const mm = String(Math.floor(total / 60)).padStart(2, "0");
  const ss = String(total % 60).padStart(2, "0");
  return `${mm}:${ss} (${total} с)`;
}

function clampPct(val) {
  if (!isNum(val)) return 0;
  return Math.max(0, Math.min(100, Number(val)));
}

function computeUncoveredTotal(data) {
  const dc = data?.demand_and_coverage || {};
  const byDistrict = Array.isArray(dc.by_district) ? dc.by_district : [];
  if (byDistrict.length > 0) {
    return byDistrict.reduce(
      (acc, d) => acc + (Number(d.uncovered) || 0) + (Number(d.planned) || 0),
      0
    );
  }
  const statuses = Array.isArray(dc.building_statuses) ? dc.building_statuses : [];
  if (statuses.length > 0) {
    return statuses
      .filter((s) => ["UNKNOWN", "PLANNED", "UNCOVERED"].includes(String(s.status || "").toUpperCase()))
      .reduce((acc, s) => acc + (Number(s.count) || 0), 0);
  }
  const ov = data?.overview || {};
  return (Number(ov.address_checks_count) || 0) + (Number(ov.planned_leads_count) || 0);
}

function outcomeTone(key) {
  const k = String(key || "").toUpperCase();
  if (k === "ORDER") return "is-success";
  if (k === "ADDRESS_CHECK" || k === "PLANNED_LEAD") return "is-warn";
  if (k === "ABANDONED") return "is-danger";
  return "is-accent";
}

function buildingStatusTone(status) {
  const s = String(status || "").toUpperCase();
  if (s === "READY") return "is-success";
  if (s === "UNKNOWN") return "is-warn";
  if (s === "PLANNED") return "is-accent";
  if (s === "B2B_ONLY") return "is-danger";
  return "";
}

function uncoveredBadgeInfo(item) {
  const s = String(item?.status || "").toUpperCase();
  const tickets = Array.isArray(item?.ticket_ids) ? item.ticket_ids : [];
  if (s === "PLANNED" || tickets.some((t) => String(t).startsWith("PLN-"))) {
    return { code: "PLN", tone: "is-accent" };
  }
  if (s === "UNKNOWN" || tickets.some((t) => String(t).startsWith("CHK-"))) {
    return { code: "CHK", tone: "is-warn" };
  }
  return { code: s || "CHK", tone: "is-warn" };
}

export function createAnalyticsController({ onGoToCall, onOpenAnalytics } = {}) {
  const state = {
    source: "all",
    loading: false,
    mutating: false,
    dirty: true,
    summary: null,
    pulseSummary: null,
    lastError: "",
    reqSeq: 0,
    pulseSeq: 0,
    initialized: false,
  };

  function getEls() {
    return {
      tabBadge: document.getElementById("analyticsTabBadge"),
      pulseMetrics: document.getElementById("analyticsPulseMetrics"),
      btnOpenAnalytics: document.getElementById("btnOpenAnalytics"),
      filterAll: document.getElementById("anFilterAll"),
      filterLive: document.getElementById("anFilterLive"),
      filterDemo: document.getElementById("anFilterDemo"),
      countAll: document.getElementById("anCountAll"),
      countLive: document.getElementById("anCountLive"),
      countDemo: document.getElementById("anCountDemo"),
      btnRefresh: document.getElementById("btnAnRefresh"),
      btnSeed: document.getElementById("btnAnSeedDemo"),
      btnClear: document.getElementById("btnAnClearDemo"),
      btnCsv: document.getElementById("btnAnExportCsv"),
      btnReturn: document.getElementById("btnAnReturnSingle"),
      emptyBanner: document.getElementById("anEmptyBanner"),
      kpiRow: document.getElementById("anKpiRow"),
      funnelMeta: document.getElementById("anFunnelMeta"),
      funnelBody: document.getElementById("anFunnelBody"),
      tariffMeta: document.getElementById("anTariffMeta"),
      tariffBody: document.getElementById("anTariffBody"),
      coverageMeta: document.getElementById("anCoverageMeta"),
      coverageBody: document.getElementById("anCoverageBody"),
      insightsMeta: document.getElementById("anInsightsMeta"),
      insightsBody: document.getElementById("anInsightsBody"),
      auditMeta: document.getElementById("anAuditMeta"),
      auditBody: document.getElementById("anAuditBody"),
      voiceOpsMeta: document.getElementById("anVoiceOpsMeta"),
      voiceOpsBody: document.getElementById("anVoiceOpsBody"),
    };
  }

  function updateControls(els) {
    const counts = state.summary?.counts_by_source || state.pulseSummary?.counts_by_source || null;

    if (els.filterAll) els.filterAll.setAttribute("aria-pressed", String(state.source === "all"));
    if (els.filterLive) els.filterLive.setAttribute("aria-pressed", String(state.source === "live"));
    if (els.filterDemo) els.filterDemo.setAttribute("aria-pressed", String(state.source === "arena_demo"));

    if (els.countAll) els.countAll.textContent = counts ? fmtInt(counts.total) : "";
    if (els.countLive) els.countLive.textContent = counts ? fmtInt(counts.live) : "";
    if (els.countDemo) els.countDemo.textContent = counts ? fmtInt(counts.arena_demo) : "";

    if (els.tabBadge) {
      els.tabBadge.textContent = counts && Number(counts.total) > 0 ? String(counts.total) : "";
    }

    const busy = state.loading || state.mutating;
    if (els.btnRefresh) els.btnRefresh.disabled = busy;
    if (els.btnSeed) els.btnSeed.disabled = state.mutating;
    if (els.btnClear) {
      const noDemo = counts ? Number(counts.arena_demo || 0) === 0 : false;
      els.btnClear.disabled = state.mutating || noDemo;
    }
    if (els.btnCsv) {
      const noRows = counts ? Number(counts.total || 0) === 0 : false;
      els.btnCsv.disabled = state.mutating || noRows;
    }
  }

  function renderPulseStrip(data) {
    const els = getEls();
    if (!els.pulseMetrics) return;

    const counts = data?.counts_by_source || null;
    if (els.tabBadge && counts) {
      els.tabBadge.textContent = Number(counts.total) > 0 ? String(counts.total) : "";
    }

    const ov = data?.overview || {};
    const tm = data?.tariff_mix || {};
    const qa = data?.quality_audit || {};
    const topTariff = Array.isArray(tm.tariffs) && tm.tariffs.length > 0 ? tm.tariffs[0] : null;
    const uncoveredTotal = data ? computeUncoveredTotal(data) : null;

    const metrics = [
      {
        k: "Обращения",
        v: data ? fmtInt(ov.total_sessions ?? 0) : "—",
        tone: "",
      },
      {
        k: "Конверсия SKY",
        v: data && Number(ov.target_new_connection) > 0 ? fmtPct(ov.conversion_to_order_pct) : "—",
        tone: data && Number(ov.orders_count) > 0 ? "is-success" : "",
      },
      {
        k: "Топ тариф",
        v: topTariff ? `${topTariff.name} (${fmtPct(topTariff.share_pct)})` : "—",
        tone: topTariff ? "is-accent" : "",
      },
      {
        k: "Непокрытые",
        v: data ? fmtInt(uncoveredTotal) : "—",
        tone: uncoveredTotal > 0 ? "is-warn" : "",
      },
      {
        k: "Аудит",
        v: data && Number(qa.audited_sessions) > 0 && isNum(ov.avg_audit_score) ? `${fmtNum(ov.avg_audit_score)}/100` : "—",
        tone: data && Number(qa.audited_sessions) > 0 ? "is-success" : "",
      },
    ];

    els.pulseMetrics.innerHTML = metrics
      .map(
        (m) => `
          <div class="an-pulse-item">
            <span class="an-pulse-k">${escapeHtml(m.k)}</span>
            <span class="an-pulse-v ${m.tone}">${escapeHtml(m.v)}</span>
          </div>
        `
      )
      .join("");
  }

  function renderEmptyBanner(els, data) {
    if (!els.emptyBanner) return;

    if (state.lastError) {
      els.emptyBanner.classList.remove("is-hidden");
      els.emptyBanner.innerHTML = `
        <div>
          <p class="an-empty-title">Не удалось загрузить аналитику</p>
          <p class="an-empty-text">${escapeHtml(state.lastError)}</p>
        </div>
        <button class="btn btn-secondary btn-sm" type="button" data-an-inline-retry>Повторить</button>
      `;
      return;
    }

    const total = Number(data?.overview?.total_sessions || 0);
    if (data && total === 0) {
      els.emptyBanner.classList.remove("is-hidden");
      const text =
        state.source === "live"
          ? "В живых звонках пока нет сохранённых сессий. Начните звонок во вкладке «Звонок» или переключитесь на «Все»."
          : "В выбранном источнике пока нет данных. Нажмите «Прогнать демо (36)», чтобы заполнить 36 эталонных сценариев по районам СПб и ЛО.";
      els.emptyBanner.innerHTML = `
        <div>
          <p class="an-empty-title">Нет данных в выбранном срезе</p>
          <p class="an-empty-text">${escapeHtml(text)}</p>
        </div>
        <button class="btn btn-primary btn-sm" type="button" data-an-inline-seed>Прогнать демо (36)</button>
      `;
      return;
    }

    els.emptyBanner.classList.add("is-hidden");
    els.emptyBanner.innerHTML = "";
  }

  function renderKpis(els, data) {
    if (!els.kpiRow) return;
    const ov = data?.overview || {};
    const qa = data?.quality_audit || {};
    const hasOrders = Number(ov.orders_count || 0) > 0;
    const hasTargets = Number(ov.target_new_connection || 0) > 0;
    const hasAudits = Number(qa.audited_sessions || 0) > 0 && isNum(ov.avg_audit_score);
    const hasResume = Number(ov.resumed_sessions_count || 0) > 0;

    const tiles = [
      {
        label: "Обращения (всего)",
        value: data ? fmtInt(ov.total_sessions ?? 0) : "—",
        tone: "",
        sub: data
          ? `Подключение: ${fmtInt(ov.target_new_connection ?? 0)} · отделы: ${fmtInt(ov.routed_other_dept ?? 0)}${
              hasResume ? ` · Resume: ${fmtInt(ov.resumed_converted_count ?? 0)}/${fmtInt(ov.resumed_sessions_count)}` : ""
            }`
          : "—",
      },
      {
        label: "Конверсия в заявку SKY",
        value: data && hasTargets ? fmtPct(ov.conversion_to_order_pct) : "—",
        tone: hasOrders ? "is-success" : "",
        sub: data
          ? `Заявок: ${fmtInt(ov.orders_count ?? 0)} · от всех звонков: ${
              Number(ov.total_sessions || 0) > 0 ? fmtPct(ov.conversion_all_sessions_pct) : "—"
            }`
          : "—",
      },
      {
        label: "Средний чек подключения",
        value: data && hasOrders ? fmtRub(ov.avg_connect_check_rub) : "—",
        tone: hasOrders ? "is-accent" : "",
        sub: data
          ? `Пост-промо: ${hasOrders ? `${fmtRub(ov.avg_post_promo_arpu_rub)}/мес` : "—"} · LTV 12м: ${
              hasOrders ? fmtRub(ov.estimated_first_year_ltv_rub) : "—"
            }`
          : "—",
      },
      {
        label: "Доля роутеров (Attach Rate)",
        value: data && hasOrders ? fmtPct(ov.router_attach_rate_pct) : "—",
        tone: "",
        sub: data
          ? `${fmtInt(ov.router_attach_count ?? 0)} из ${fmtInt(ov.orders_count ?? 0)} заявок · ${fmtRub(
              ov.equipment_revenue_rub ?? 0
            )}`
          : "—",
      },
      {
        label: "Комплаенс PostCallAuditor",
        value: hasAudits ? `${fmtNum(ov.avg_audit_score)}/100` : "—",
        tone: hasAudits ? "is-success" : "",
        sub: data
          ? `Без критич.: ${hasAudits ? fmtPct(ov.audit_pass_critical_pct) : "—"} · сбор подкл.: ${fmtRub(
              ov.total_connect_revenue_rub ?? 0
            )}`
          : "—",
      },
    ];

    els.kpiRow.innerHTML = tiles
      .map(
        (t) => `
          <article class="surface-card an-kpi-card">
            <div class="an-kpi-label">${escapeHtml(t.label)}</div>
            <div class="an-kpi-value ${t.tone}">${escapeHtml(t.value)}</div>
            <div class="an-kpi-sub">${escapeHtml(t.sub)}</div>
          </article>
        `
      )
      .join("");
  }

  function renderFunnel(els, data) {
    if (!els.funnelBody) return;
    const ov = data?.overview || {};
    const funnel = data?.funnel || {};
    const steps = Array.isArray(funnel.steps) ? funnel.steps : [];
    const outcomes = Array.isArray(funnel.outcomes) ? funnel.outcomes : [];
    const dropOffs = Array.isArray(funnel.drop_offs) ? funnel.drop_offs : [];

    if (els.funnelMeta) {
      els.funnelMeta.textContent = data ? `Старт: ${fmtInt(ov.total_sessions ?? 0)} · ORDER: ${fmtInt(ov.orders_count ?? 0)}` : "—";
    }

    if (!data || steps.length === 0) {
      els.funnelBody.innerHTML = `<div class="an-empty-inline">Данные воронки появятся после первого обращения.</div>`;
      return;
    }

    const stepsHtml = steps
      .map((s, idx) => {
        const pctStart = clampPct(s.pct_of_start);
        const pctPrev = isNum(s.pct_of_prev) ? Number(s.pct_of_prev) : null;
        let tone = "is-accent";
        if (String(s.key || "").toLowerCase().includes("order") || (pctPrev !== null && pctPrev >= 75 && idx > 0)) {
          tone = "is-success";
        } else if (pctPrev !== null && pctPrev < 45) {
          tone = "is-warn";
        }
        const prevText = idx === 0 || pctPrev === null ? "старт" : `шаг ${fmtPct(pctPrev)}`;
        return `
          <div class="an-bar-row ${tone}">
            <div class="an-bar-fill" style="width:${pctStart}%;"></div>
            <div class="an-bar-content">
              <div class="an-bar-left">
                <div class="an-bar-title">${escapeHtml(s.label)}</div>
              </div>
              <div class="an-bar-right">
                <span class="an-bar-val">${escapeHtml(fmtInt(s.count))}</span>
                <span class="an-bar-pct">${escapeHtml(fmtPct(s.pct_of_start))} · ${escapeHtml(prevText)}</span>
              </div>
            </div>
          </div>
        `;
      })
      .join("");

    const outcomesHtml = outcomes.length
      ? `
        <div class="an-subsection">
          <div class="an-section-label">Итоговые исходы</div>
          <div class="an-pill-row">
            ${outcomes
              .map(
                (o) => `
                  <span class="an-pill ${Number(o.count) > 0 ? outcomeTone(o.key) : "is-muted"}">
                    <span>${escapeHtml(o.label)}</span>
                    <strong>${escapeHtml(fmtInt(o.count))}</strong>
                    <span>(${escapeHtml(fmtPct(o.pct))})</span>
                  </span>
                `
              )
              .join("")}
          </div>
        </div>
      `
      : "";

    const resumePill =
      Number(ov.resumed_sessions_count || 0) > 0
        ? `<div class="an-pill-row"><span class="an-pill is-accent"><span>Session Resume 30 мин</span><strong>${escapeHtml(
            `${fmtInt(ov.resumed_converted_count ?? 0)} / ${fmtInt(ov.resumed_sessions_count)}`
          )}</strong><span>доведено после обрыва</span></span></div>`
        : "";

    const dropsHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Точки отвала</div>
        ${
          dropOffs.length > 0
            ? `
              <div class="flags-list an-flag-compact">
                ${dropOffs
                  .map(
                    (d) => `
                      <div class="flag-row stopped">
                        <div class="flag-left">
                          <span class="flag-glyph" aria-hidden="true">×</span>
                          <span class="flag-label">${escapeHtml(d.label || d.node)}</span>
                        </div>
                        <span class="flag-note">${escapeHtml(`${fmtInt(d.count)} · ${fmtPct(d.pct)}`)}</span>
                      </div>
                    `
                  )
                  .join("")}
              </div>
            `
            : `<div class="an-empty-inline">Потерь по этапам воронки не зафиксировано.</div>`
        }
        ${resumePill}
      </div>
    `;

    els.funnelBody.innerHTML = `
      <div class="an-subsection">
        <div class="an-bar-stack">${stepsHtml}</div>
      </div>
      ${outcomesHtml}
      ${dropsHtml}
    `;
  }

  function renderTariffMix(els, data) {
    if (!els.tariffBody) return;
    const tm = data?.tariff_mix || {};
    const tariffs = Array.isArray(tm.tariffs) ? tm.tariffs : [];
    const periods = Array.isArray(tm.payment_periods) ? tm.payment_periods : [];
    const equipment = Array.isArray(tm.equipment) ? tm.equipment : [];
    const ci = tm.consultant_impact || {};

    if (els.tariffMeta) {
      els.tariffMeta.textContent = data ? `Подтверждено ORDER: ${fmtInt(tm.orders_total ?? 0)}` : "—";
    }

    if (!data) {
      els.tariffBody.innerHTML = `<div class="an-empty-inline">Нет данных по подтверждённым заказам.</div>`;
      return;
    }

    const tariffsHtml =
      tariffs.length > 0
        ? `
          <div class="an-bar-stack">
            ${tariffs
              .map((t, idx) => {
                const widthPct = clampPct(t.share_pct);
                const tone = idx === 0 ? "is-success" : "is-accent";
                const promoTag = t.is_promo ? "Промо 120д" : "Базовый";
                const sub = [
                  `Чек: ${fmtRub(t.avg_connect_check_rub)}`,
                  `пост-промо: ${fmtRub(t.post_promo_monthly_rub)}/мес`,
                  `аб.: ${fmtRub(t.post_promo_abon_rub)}`,
                  `год: ${fmtRub(t.first_year_potential_rub)}`,
                ].join(" · ");
                return `
                  <div class="an-bar-row ${tone}">
                    <div class="an-bar-fill" style="width:${widthPct}%;"></div>
                    <div class="an-bar-content">
                      <div class="an-bar-left">
                        <div class="an-bar-title">
                          <span>${escapeHtml(t.name)}</span>
                          <span class="an-tag">${escapeHtml(`${fmtInt(t.speed_mbps)} Мбит/с`)}</span>
                          <span class="an-tag ${t.is_promo ? "is-accent" : ""}">${escapeHtml(promoTag)}</span>
                        </div>
                        <div class="an-bar-sub">${escapeHtml(sub)}</div>
                      </div>
                      <div class="an-bar-right">
                        <span class="an-bar-val">${escapeHtml(fmtInt(t.count))}</span>
                        <span class="an-bar-pct">${escapeHtml(fmtPct(t.share_pct))}</span>
                      </div>
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
        `
        : `<div class="an-empty-inline">Подтверждённых заявок ORDER пока нет — срез тарифов появится после первого оформления.</div>`;

    const periodsHtml = periods.length
      ? `
        <div class="an-subsection">
          <div class="an-section-label">Периоды оплаты в заказах</div>
          <div class="an-pill-row">
            ${periods
              .map(
                (p) => `
                  <span class="an-pill ${Number(p.count) > 0 ? "is-accent" : "is-muted"}">
                    <span>${escapeHtml(p.label)}</span>
                    <strong>${escapeHtml(fmtInt(p.count))}</strong>
                    <span>(${escapeHtml(fmtPct(p.share_pct))})</span>
                  </span>
                `
              )
              .join("")}
          </div>
        </div>
      `
      : "";

    const eqHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Оборудование в заказах</div>
        ${
          equipment.length > 0
            ? `
              <div class="an-table-wrap">
                <table class="an-table">
                  <thead>
                    <tr>
                      <th>Модель</th>
                      <th class="is-num">Шт.</th>
                      <th class="is-num">Доля ORDER</th>
                      <th class="is-num">Выручка</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${equipment
                      .map(
                        (e) => `
                          <tr>
                            <td><span class="an-table-primary">${escapeHtml(e.name)}</span></td>
                            <td class="is-num">${escapeHtml(fmtInt(e.count))}</td>
                            <td class="is-num">${escapeHtml(fmtPct(e.share_of_orders_pct))}</td>
                            <td class="is-num"><strong>${escapeHtml(fmtRub(e.revenue_rub))}</strong></td>
                          </tr>
                        `
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>
            `
            : `<div class="an-empty-inline">Оборудование в подтверждённых заказах пока не выбиралось.</div>`
        }
      </div>
    `;

    const impactHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Влияние ИИ-консультанта</div>
        <div class="an-stat-grid">
          <div class="an-stat-box">
            <span class="an-stat-box-k">Смена тарифа Мариной</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(ci.tariff_switched_count ?? 0))}</span>
          </div>
          <div class="an-stat-box">
            <span class="an-stat-box-k">Перехват слабого тарифа</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(ci.requested_underpowered_caught ?? 0))}</span>
          </div>
          <div class="an-stat-box">
            <span class="an-stat-box-k">Недоступно на доме</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(ci.requested_unavailable_caught ?? 0))}</span>
          </div>
          <div class="an-stat-box">
            <span class="an-stat-box-k">Предупреждений по роутеру</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(ci.router_warnings_issued ?? 0))}</span>
          </div>
        </div>
      </div>
    `;

    els.tariffBody.innerHTML = `${tariffsHtml}${periodsHtml}${eqHtml}${impactHtml}`;
  }

  function renderCoverage(els, data) {
    if (!els.coverageBody) return;
    const dc = data?.demand_and_coverage || {};
    const statuses = Array.isArray(dc.building_statuses) ? dc.building_statuses : [];
    const districts = Array.isArray(dc.by_district) ? dc.by_district : [];
    const uncovered = Array.isArray(dc.top_uncovered_addresses) ? dc.top_uncovered_addresses : [];
    const saved = dc.saved_truck_rolls || {};

    const uncoveredSum = data ? computeUncoveredTotal(data) : 0;
    if (els.coverageMeta) {
      els.coverageMeta.textContent = data ? `Непокрытых запросов: ${fmtInt(uncoveredSum)}` : "—";
    }

    if (!data) {
      els.coverageBody.innerHTML = `<div class="an-empty-inline">Данные по адресам и районам появятся после проверок.</div>`;
      return;
    }

    const statusesHtml = statuses.length
      ? `
        <div class="an-pill-row">
          ${statuses
            .map(
              (s) => `
                <span class="an-pill ${Number(s.count) > 0 ? buildingStatusTone(s.status) : "is-muted"}">
                  <span>${escapeHtml(s.label || s.status)}</span>
                  <strong>${escapeHtml(fmtInt(s.count))}</strong>
                  <span>(${escapeHtml(fmtPct(s.pct))})</span>
                </span>
              `
            )
            .join("")}
        </div>
      `
      : "";

    const districtsHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Спрос по районам СПб и ЛО</div>
        ${
          districts.length > 0
            ? `
              <div class="an-table-wrap">
                <table class="an-table">
                  <thead>
                    <tr>
                      <th>Район / Метро</th>
                      <th class="is-num">Всего</th>
                      <th class="is-num">Покрыто</th>
                      <th class="is-num">Непокрыто</th>
                      <th class="is-num">Заявки</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${districts
                      .map((d) => {
                        const uncov = (Number(d.uncovered) || 0) + (Number(d.planned) || 0);
                        const uncovSub = Number(d.planned) > 0 ? ` (${fmtInt(d.uncovered)} + ${fmtInt(d.planned)} PLN)` : "";
                        const b2bSub = Number(d.b2b_only) > 0 ? ` · ${fmtInt(d.b2b_only)} B2B` : "";
                        return `
                          <tr>
                            <td>
                              <div class="an-table-primary">${escapeHtml(d.district)}</div>
                              ${
                                d.sample_metro
                                  ? `<div class="an-table-sub">м. ${escapeHtml(d.sample_metro)}</div>`
                                  : ""
                              }
                            </td>
                            <td class="is-num">${escapeHtml(fmtInt(d.total))}</td>
                            <td class="is-num">${escapeHtml(fmtInt(d.ready))}${escapeHtml(b2bSub)}</td>
                            <td class="is-num">${escapeHtml(fmtInt(uncov))}${escapeHtml(uncovSub)}</td>
                            <td class="is-num"><strong>${escapeHtml(fmtInt(d.orders))}</strong></td>
                          </tr>
                        `;
                      })
                      .join("")}
                  </tbody>
                </table>
              </div>
            `
            : `<div class="an-empty-inline">Проверок по районам пока не было.</div>`
        }
      </div>
    `;

    const uncoveredHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Топ непокрытых адресов (CHK / PLN)</div>
        ${
          uncovered.length > 0
            ? `
              <div class="flags-list an-flag-compact">
                ${uncovered
                  .map((u) => {
                    const badge = uncoveredBadgeInfo(u);
                    const cityPrefix = u.city && u.city !== "Санкт-Петербург" ? `${u.city}, ` : "";
                    const tickets = Array.isArray(u.ticket_ids) && u.ticket_ids.length ? ` · ${u.ticket_ids.join(", ")}` : "";
                    const metro = u.nearest_metro ? ` · м. ${u.nearest_metro}` : "";
                    return `
                      <div class="flag-row ${badge.code === "PLN" ? "active" : "stopped"}">
                        <div class="flag-left">
                          <span class="an-tag ${badge.tone}">${escapeHtml(badge.code)}</span>
                          <div>
                            <div class="flag-label">${escapeHtml(`${cityPrefix}${u.address}`)}</div>
                            <div class="an-table-sub">${escapeHtml(`${u.district || "СПб/ЛО"}${metro}${tickets}`)}</div>
                          </div>
                        </div>
                        <span class="flag-note">${escapeHtml(`${fmtInt(u.requests_count)} зап.`)}</span>
                      </div>
                    `;
                  })
                  .join("")}
              </div>
            `
            : `<div class="an-empty-inline">Запросов по непокрытым адресам пока нет.</div>`
        }
      </div>
    `;

    const truckRollsHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Предотвращённые холостые выезды</div>
        <div class="an-stat-grid">
          <div class="an-stat-box">
            <span class="an-stat-box-k">Смены корпуса / адреса</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(saved.address_switches_caught ?? 0))}</span>
          </div>
          <div class="an-stat-box">
            <span class="an-stat-box-k">Старые роутеры &lt;100 Мбит</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(saved.old_routers_caught ?? 0))}</span>
          </div>
          <div class="an-stat-box">
            <span class="an-stat-box-k">Дома без промо</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(saved.non_promo_houses ?? 0))}</span>
          </div>
          <div class="an-stat-box">
            <span class="an-stat-box-k">Лимит порта на доме</span>
            <span class="an-stat-box-v">${escapeHtml(fmtInt(saved.speed_capped_houses ?? 0))}</span>
          </div>
        </div>
      </div>
    `;

    els.coverageBody.innerHTML = `${statusesHtml}${districtsHtml}${uncoveredHtml}${truckRollsHtml}`;
  }

  function renderInsights(els, data) {
    if (!els.insightsBody) return;
    const ci = data?.customer_insights || {};
    const segments = Array.isArray(ci.segments) ? ci.segments : [];
    const objections = Array.isArray(ci.top_objections) ? ci.top_objections : [];

    if (els.insightsMeta) {
      els.insightsMeta.textContent = data ? `С потребностями: ${fmtInt(ci.sessions_with_needs ?? 0)}` : "—";
    }

    if (!data) {
      els.insightsBody.innerHTML = `<div class="an-empty-inline">Профиль клиентов появится после первых диалогов.</div>`;
      return;
    }

    const statsHtml = `
      <div class="an-stat-grid">
        <div class="an-stat-box">
          <span class="an-stat-box-k">Средний размер семьи</span>
          <span class="an-stat-box-v">${escapeHtml(isNum(ci.avg_people_count) ? `${fmtNum(ci.avg_people_count, 1)} чел.` : "—")}</span>
        </div>
        <div class="an-stat-box">
          <span class="an-stat-box-k">Средняя расчётная нагрузка</span>
          <span class="an-stat-box-v">${escapeHtml(isNum(ci.avg_estimated_mbps) ? `${fmtInt(ci.avg_estimated_mbps)} Мбит/с` : "—")}</span>
        </div>
      </div>
    `;

    const segmentsHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Сегменты и сценарии использования</div>
        ${
          segments.length > 0
            ? `
              <div class="an-bar-stack">
                ${segments
                  .map(
                    (seg, idx) => `
                      <div class="an-bar-row ${idx < 2 ? "is-accent" : "is-success"}">
                        <div class="an-bar-fill" style="width:${clampPct(seg.pct)}%;"></div>
                        <div class="an-bar-content">
                          <div class="an-bar-left">
                            <div class="an-bar-title">${escapeHtml(seg.label)}</div>
                          </div>
                          <div class="an-bar-right">
                            <span class="an-bar-val">${escapeHtml(fmtInt(seg.count))}</span>
                            <span class="an-bar-pct">${escapeHtml(fmtPct(seg.pct))}</span>
                          </div>
                        </div>
                      </div>
                    `
                  )
                  .join("")}
              </div>
            `
            : `<div class="an-empty-inline">Сегменты потребностей ещё не собраны.</div>`
        }
      </div>
    `;

    const objectionsHtml = `
      <div class="an-subsection">
        <div class="an-section-label">Топ возражений и частых вопросов</div>
        ${
          objections.length > 0
            ? `
              <div class="flags-list an-flag-compact">
                ${objections
                  .map(
                    (o, idx) => `
                      <div class="flag-row ${idx === 0 ? "active" : ""}">
                        <div class="flag-left">
                          <span class="flag-glyph" aria-hidden="true">${idx + 1}</span>
                          <span class="flag-label">${escapeHtml(o.label || o.code)}</span>
                        </div>
                        <span class="flag-note">${escapeHtml(`${fmtInt(o.count)} · ${fmtPct(o.pct)}`)}</span>
                      </div>
                    `
                  )
                  .join("")}
              </div>
            `
            : `<div class="an-empty-inline">Возражений в выбранных звонках не зафиксировано.</div>`
        }
      </div>
    `;

    els.insightsBody.innerHTML = `${statsHtml}${segmentsHtml}${objectionsHtml}`;
  }

  function renderQualityAudit(els, data) {
    if (!els.auditBody) return;
    const qa = data?.quality_audit || {};
    const audited = Number(qa.audited_sessions || 0);
    const checks = Array.isArray(qa.checks) ? qa.checks : [];

    if (els.auditMeta) {
      els.auditMeta.textContent = audited > 0 && isNum(qa.avg_score) ? `${fmtNum(qa.avg_score)} / 100` : "—";
    }

    if (!data) {
      els.auditBody.innerHTML = `<div class="an-empty-inline">Отчёты PostCallAuditor появятся после завершённых звонков.</div>`;
      return;
    }

    const hallCount = Number(qa.price_hallucinations_count || 0);
    const jargonCount = Number(qa.jargon_leaks_count || 0);

    const summaryPills = `
      <div class="an-pill-row">
        <span class="an-pill ${audited > 0 ? "is-accent" : "is-muted"}">
          <span>Проверено</span>
          <strong>${escapeHtml(fmtInt(audited))}</strong>
        </span>
        <span class="an-pill ${audited > 0 ? "is-success" : "is-muted"}">
          <span>Критич. пройдены</span>
          <strong>${escapeHtml(audited > 0 ? fmtPct(qa.passed_all_critical_pct) : "—")}</strong>
        </span>
        <span class="an-pill ${audited === 0 ? "is-muted" : hallCount === 0 ? "is-success" : "is-danger"}">
          <span>Галлюцинации цен</span>
          <strong>${escapeHtml(fmtInt(hallCount))}</strong>
        </span>
        <span class="an-pill ${audited === 0 ? "is-muted" : jargonCount === 0 ? "is-success" : "is-warn"}">
          <span>Утечки жаргона</span>
          <strong>${escapeHtml(fmtInt(jargonCount))}</strong>
        </span>
      </div>
    `;

    const checksHtml =
      checks.length > 0
        ? `
          <div class="flags-list an-flag-compact">
            ${checks
              .map((chk, idx) => {
                const total = Number(chk.total || 0);
                const passed = Number(chk.passed || 0);
                const rate = Number(chk.pass_rate_pct || 0);
                let rowCls = "pending";
                let glyph = String(idx + 1);
                if (total > 0) {
                  if (rate >= 99.9) {
                    rowCls = "done";
                    glyph = "✓";
                  } else if (chk.critical) {
                    rowCls = "escalated";
                    glyph = "!";
                  } else {
                    rowCls = "stopped";
                    glyph = "×";
                  }
                }
                const critBadge = chk.critical ? `<span class="an-tag is-warn">критично</span>` : "";
                const noteText = total > 0 ? `${fmtInt(passed)}/${fmtInt(total)} · ${fmtPct(rate)}` : "—";
                return `
                  <div class="flag-row ${rowCls}">
                    <div class="flag-left">
                      <span class="flag-glyph" aria-hidden="true">${escapeHtml(glyph)}</span>
                      <span class="flag-label">${escapeHtml(chk.title || chk.code)} ${critBadge}</span>
                    </div>
                    <span class="flag-note">${escapeHtml(noteText)}</span>
                  </div>
                `;
              })
              .join("")}
          </div>
        `
        : `<div class="an-empty-inline">Аудит 7 правил появится после первого завершённого диалога.</div>`;

    els.auditBody.innerHTML = `${summaryPills}${checksHtml}`;
  }

  function renderVoiceOps(els, data) {
    if (!els.voiceOpsBody) return;
    const vo = data?.voice_ops || {};
    const recorded = Number(vo.recorded_calls || 0);

    if (els.voiceOpsMeta) {
      els.voiceOpsMeta.textContent = data ? `Аудиозаписей: ${fmtInt(recorded)}` : "—";
    }

    if (!data) {
      els.voiceOpsBody.innerHTML = `<div class="an-empty-inline">Телеметрия Voice Ops появится после первого аудиозвонка.</div>`;
      return;
    }

    const e2eValue =
      isNum(vo.latency_p50_e2e_ms) || isNum(vo.latency_p95_e2e_ms)
        ? `${fmtMs(vo.latency_p50_e2e_ms)} / ${fmtMs(vo.latency_p95_e2e_ms)}`
        : "—";

    const sttCost = isNum(vo.stt_cost_per_min_rub) ? `${fmtNum(vo.stt_cost_per_min_rub, 0)} ₽/мин` : "0 ₽/мин";
    const sttValue = isNum(vo.avg_asr_ms) ? `${fmtMs(vo.avg_asr_ms)} · ${sttCost}` : `${sttCost} · —`;

    const cacheValue = isNum(vo.cache_hit_pct)
      ? `${fmtPct(vo.cache_hit_pct)} (${fmtInt(vo.cached_replies ?? 0)}/${fmtInt(vo.total_replies ?? 0)})`
      : "—";

    const rows = [
      { k: "Аудиозвонков (Live)", v: fmtInt(recorded) },
      { k: "Средняя длительность (AHT)", v: fmtDuration(vo.avg_duration_s) },
      { k: "Задержка E2E (p50 / p95)", v: e2eValue },
      { k: "STT GigaAM-v3 ONNX", v: sttValue },
      { k: "TTS ElevenLabs TTFB", v: fmtMs(vo.avg_tts_ttfb_ms) },
      { k: "RAM-кэш мостиков (hit)", v: cacheValue },
      { k: "Перебивания (Barge-In)", v: isNum(vo.avg_barge_ins) ? `${fmtNum(vo.avg_barge_ins, 1)} за звонок` : "—" },
      { k: "Чистота речи (без сбоев STT)", v: fmtPct(vo.clean_audio_pct) },
    ];

    const tableHtml = `
      <table class="kv-table an-kv-compact">
        <tbody>
          ${rows
            .map(
              (r) => `
                <tr class="kv-row">
                  <td class="kv-key">${escapeHtml(r.k)}</td>
                  <td class="kv-val ${r.v === "—" ? "is-muted" : ""}">${escapeHtml(r.v)}</td>
                </tr>
              `
            )
            .join("")}
        </tbody>
      </table>
    `;

    const noteHtml = vo.scope_note ? `<p class="an-scope-note">${escapeHtml(vo.scope_note)}</p>` : "";
    els.voiceOpsBody.innerHTML = `${tableHtml}${noteHtml}`;
  }

  function renderAll(data) {
    const els = getEls();
    updateControls(els);
    renderEmptyBanner(els, data);
    renderKpis(els, data);
    renderFunnel(els, data);
    renderTariffMix(els, data);
    renderCoverage(els, data);
    renderInsights(els, data);
    renderQualityAudit(els, data);
    renderVoiceOps(els, data);
  }

  function assertApiOk(resp) {
    if (resp.ok) return;
    if (resp.status === 404) {
      throw new Error("HTTP 404 — сервер запущен на старом коде, перезапустите uvicorn");
    }
    throw new Error(`HTTP ${resp.status}`);
  }

  async function fetchSummary(source) {
    const resp = await fetch(`/api/analytics/summary?source=${encodeURIComponent(source)}`);
    assertApiOk(resp);
    return resp.json();
  }

  async function load({ force = false } = {}) {
    if (!force && !state.dirty && state.summary) {
      renderAll(state.summary);
      return state.summary;
    }

    const seq = ++state.reqSeq;
    const requestedSource = state.source;
    state.loading = true;
    state.lastError = "";
    updateControls(getEls());

    try {
      const data = await fetchSummary(requestedSource);
      if (seq !== state.reqSeq) return state.summary;
      state.summary = data;
      state.dirty = false;
      if (requestedSource === "all") {
        state.pulseSummary = data;
        renderPulseStrip(data);
      }
      renderAll(data);
      return data;
    } catch (err) {
      if (seq !== state.reqSeq) return state.summary;
      state.lastError = err instanceof Error ? err.message : "Ошибка сети";
      renderAll(state.summary);
      return null;
    } finally {
      if (seq === state.reqSeq) {
        state.loading = false;
        updateControls(getEls());
      }
    }
  }

  async function refreshPulse() {
    const seq = ++state.pulseSeq;
    try {
      const data = await fetchSummary("all");
      if (seq !== state.pulseSeq) return data;
      state.pulseSummary = data;
      renderPulseStrip(data);
      if (state.source === "all") {
        state.summary = data;
        state.dirty = false;
        const viewEl = document.getElementById("analyticsView");
        if (viewEl && !viewEl.classList.contains("is-hidden")) {
          renderAll(data);
        }
      }
      updateControls(getEls());
      return data;
    } catch {
      renderPulseStrip(state.pulseSummary);
      return null;
    }
  }

  async function handleSeedDemo() {
    const els = getEls();
    if (state.mutating) return;
    state.mutating = true;
    state.lastError = "";
    const prevText = els.btnSeed ? els.btnSeed.textContent : "Прогнать демо (36)";
    if (els.btnSeed) els.btnSeed.textContent = "Прогоняю…";
    updateControls(els);

    try {
      const resp = await fetch("/api/analytics/seed-demo", { method: "POST" });
      assertApiOk(resp);
      const payload = await resp.json();
      if (state.source === "live") {
        state.source = "all";
      }
      if (payload?.summary && state.source === "all") {
        state.summary = payload.summary;
        state.pulseSummary = payload.summary;
        state.dirty = false;
        renderPulseStrip(payload.summary);
        renderAll(payload.summary);
      } else {
        state.dirty = true;
        await Promise.all([load({ force: true }), refreshPulse()]);
      }
    } catch (err) {
      state.lastError = err instanceof Error ? err.message : "Ошибка при генерации демо-данных";
      renderAll(state.summary);
    } finally {
      state.mutating = false;
      if (els.btnSeed) els.btnSeed.textContent = prevText;
      updateControls(els);
    }
  }

  async function handleClearDemo() {
    const els = getEls();
    if (state.mutating) return;
    state.mutating = true;
    state.lastError = "";
    const prevText = els.btnClear ? els.btnClear.textContent : "Очистить демо";
    if (els.btnClear) els.btnClear.textContent = "Очищаю…";
    updateControls(els);

    try {
      const resp = await fetch("/api/analytics/demo", { method: "DELETE" });
      assertApiOk(resp);
      state.dirty = true;
      await Promise.all([load({ force: true }), refreshPulse()]);
    } catch (err) {
      state.lastError = err instanceof Error ? err.message : "Ошибка при очистке демо-данных";
      renderAll(state.summary);
    } finally {
      state.mutating = false;
      if (els.btnClear) els.btnClear.textContent = prevText;
      updateControls(els);
    }
  }

  function handleExportCsv() {
    const url = `/api/analytics/export.csv?source=${encodeURIComponent(state.source)}`;
    const link = document.createElement("a");
    link.href = url;
    link.download = `skynet-analytics-${state.source}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function setSource(nextSource) {
    if (!["all", "live", "arena_demo"].includes(nextSource)) return;
    if (state.source === nextSource && !state.dirty && state.summary) {
      updateControls(getEls());
      return;
    }
    state.source = nextSource;
    state.dirty = true;
    load({ force: true });
  }

  function init() {
    if (state.initialized) return;
    state.initialized = true;
    const els = getEls();

    els.filterAll?.addEventListener("click", () => setSource("all"));
    els.filterLive?.addEventListener("click", () => setSource("live"));
    els.filterDemo?.addEventListener("click", () => setSource("arena_demo"));

    els.btnRefresh?.addEventListener("click", () => {
      state.dirty = true;
      load({ force: true });
      refreshPulse();
    });
    els.btnSeed?.addEventListener("click", handleSeedDemo);
    els.btnClear?.addEventListener("click", handleClearDemo);
    els.btnCsv?.addEventListener("click", handleExportCsv);
    els.btnReturn?.addEventListener("click", () => onGoToCall?.());
    els.btnOpenAnalytics?.addEventListener("click", () => onOpenAnalytics?.());

    els.emptyBanner?.addEventListener("click", (e) => {
      if (e.target.closest("[data-an-inline-seed]")) {
        handleSeedDemo();
      } else if (e.target.closest("[data-an-inline-retry]")) {
        state.dirty = true;
        load({ force: true });
      }
    });

    renderPulseStrip(null);
    updateControls(els);
  }

  return {
    init,
    load,
    refreshPulse,
    markDirty() {
      state.dirty = true;
    },
    setSource,
  };
}
