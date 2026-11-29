// Adapter translating live backend ConsultState / TicketRecord / AuditReport
// into teammate's CallSnapshot contract + actualized SkyNet showcase SCENARIOS.

export const FLAG_TITLES = [
  "Приветствие и цель",
  "Проверка адреса",
  "Нагрузка и устройства",
  "Тариф и роутер",
  "Время визита мастера",
];

export const SCENARIOS = [
  {
    id: "active",
    key: "1",
    shortLabel: "Активный звонок",
    boardTitle: "Активный звонок",
    boardDesc: "Живой разговор в процессе: видно историю, 5 флагов и честную цену после акции.",
    boardDot: "#38bdf8",
    meta: "+7 (921) 482-19-04 · 01:18",
    headline: "Согласует тариф 400 Мбит/с и роутер",
    orbMode: "voice",
    messages: [
      {
        who: "agent",
        time: "00:04",
        text: "Здравствуйте, меня зовут Марина, консультант компании СкайНэт. Назовите ваш адрес подключения — проверю техническую возможность.",
      },
      {
        who: "client",
        time: "00:14",
        text: "Привет, нужно провести интернет домой. Комендантский проспект, 34, корпус 1.",
      },
      {
        who: "agent",
        time: "00:22",
        text: "Дом подключён к нашей сети. Сколько устройств будет одновременно и для каких задач?",
      },
      {
        who: "client",
        time: "00:38",
        text: "Двое на удалёнке с видеозвонками, 4K-телевизор и два телефона.",
      },
      {
        who: "agent",
        time: "00:52",
        text: "Подойдёт «Хочу СкайНэт 400»: первые 120 дней по 575 ₽ в месяц (взнос 2 300 ₽, монтаж 0 ₽), а после акции по Т-400 — 1 700 ₽ помесячно или от 850 ₽ по годовому абонементу. Нужен наш гигабитный роутер за 3 500 ₽ или есть свой?",
      },
      {
        who: "client",
        time: "01:12",
        text: "Да, 400 подходит отлично. Роутер давайте сразу от мастера, чтобы не ездить в магазин.",
      },
      {
        who: "agent",
        time: "01:17",
        text: "Добавила роутер к заявке. Когда вам удобно принять монтажника — завтра днём или с учётом графика УК до 18:00?",
      },
    ],
    flags: [
      { status: "done", note: "Подключение" },
      { status: "done", note: "Оптика есть" },
      { status: "done", note: "5 устройств · 4K" },
      { status: "active", note: "400 + Cudy WR3000" },
      { status: "pending", note: "Выбор слота" },
    ],
    tariffs: {
      mode: "ranked",
      items: [
        {
          name: "Хочу СкайНэт 400",
          price: "400 Мбит/с · 575 ₽ → 850 ₽ аб.",
          bars: 5,
          cue: "Подтверждён клиентом",
        },
        {
          name: "Хочу СкайНэт 100",
          price: "100 Мбит/с · 325 ₽ → 700 ₽ аб.",
          bars: 3,
        },
        {
          name: "Хочу СкайНэт 1000",
          price: "1000 Мбит/с · 540 ₽ → 1 000 ₽ аб.",
          bars: 1,
        },
      ],
    },
    manager: {
      dot: "#38bdf8",
      statusText: "Собрано 4 из 5",
      rows: [
        { k: "Адрес", v: "Комендантский пр., д. 34, корп. 1" },
        { k: "Услуга", v: "Интернет + настройка Wi-Fi" },
        { k: "Тариф", v: "Хочу СкайНэт 400 · 575 ₽/мес (далее от 850 ₽)" },
        { k: "Роутер", v: "Cudy WR3000 · 3 500 ₽" },
        { k: "Контакт", v: "+7 (921) 482-19-04 · слот уточняется" },
        { k: "Комментарий", v: "Привезти роутер; проверить 8-жильный кабель" },
      ],
      outcome: {
        code: "IN_PROGRESS",
        label: "Идёт разговор",
        tone: "accent",
        icon: "live",
        flags: { connected: true, has_messages: true },
      },
      summary: "Идёт разговор",
      cta: { tone: "primary", label: "Перехватить звонок", doneLabel: "В работе ✓" },
    },
  },
  {
    id: "success",
    key: "2",
    shortLabel: "Заявка собрана",
    boardTitle: "Заявка собрана",
    boardDesc: "Эталонный исход: все 5 этапов закрыты, свой роутер учтён, заявка SKY-2026-0042.",
    boardDot: "#5eead4",
    meta: "+7 (911) 704-33-12 · 01:48",
    headline: "Заявка SKY-2026-0042 полностью собрана",
    orbMode: "success",
    messages: [
      {
        who: "agent",
        time: "00:05",
        text: "Здравствуйте, меня зовут Марина, консультант компании СкайНэт. Назовите, пожалуйста, адрес и задачи для интернета.",
      },
      {
        who: "client",
        time: "00:18",
        text: "Улица Оптиков, 45, корпус 2, квартира 84, этаж 7. Хочу 400 мегабит сразу по абонементу на полгода.",
      },
      {
        who: "agent",
        time: "00:34",
        text: "Дом в сети. По тарифу Т-400 полугодовой абонемент выходит по 900 ₽ в месяц (подключение 0 ₽; помесячно было бы 1 700 ₽). Роутер у вас свой или нужен наш?",
      },
      {
        who: "client",
        time: "00:52",
        text: "Роутер уже есть, с гигабитными портами.",
      },
      {
        who: "agent",
        time: "01:10",
        text: "Хорошо, покупать новый не нужно — мастер настроит ваш бесплатно. Назовите удобный день и время визита.",
      },
      {
        who: "client",
        time: "01:28",
        text: "В субботу с 11:00 до 14:00, только не звоните раньше 10:30.",
      },
      {
        who: "agent",
        time: "01:42",
        text: "Заявка SKY-2026-0042 оформлена на субботу с 11 до 14. Накануне придёт СМС; мастер на месте создаст ЛК и поможет с безналичной оплатой — понадобится паспорт.",
      },
      { who: "system", tone: "success", text: "Заявка SKY-2026-0042 сформирована · Аудит 100/100" },
    ],
    flags: [
      { status: "done", note: "Абонемент 180 дн." },
      { status: "done", note: "ул. Оптиков, 45к2" },
      { status: "done", note: "400 Мбит/с · запрос" },
      { status: "done", note: "Т-400 · свой роутер" },
      { status: "done", note: "Сб 11:00–14:00" },
    ],
    tariffs: {
      mode: "ranked",
      items: [
        {
          name: "Тариф Т-400 / Т-500",
          price: "400 Мбит/с · 900 ₽/мес (180 дн.)",
          bars: 5,
          cue: "Оформлен в заявке SKY-2026-0042",
        },
        {
          name: "Хочу СкайНэт 400",
          price: "400 Мбит/с · 575 ₽ (120 дн.) → от 850 ₽",
          bars: 3,
        },
        {
          name: "Тариф Т-100 / Т-250",
          price: "100 Мбит/с · 750 ₽/мес (180 дн.)",
          bars: 2,
        },
      ],
    },
    manager: {
      dot: "#5eead4",
      statusText: "Готово к CRM · SKY-2026-0042",
      rows: [
        { k: "Адрес", v: "ул. Оптиков, д. 45, корп. 2, эт. 7, кв. 84" },
        { k: "Услуга", v: "Интернет · абонемент 180 дн. (подкл. 0 ₽)" },
        { k: "Тариф", v: "Т-400 / Т-500 · 900 ₽/мес (к оплате 5 400 ₽)" },
        { k: "Роутер", v: "Свой гигабитный (настройка бесплатно)" },
        { k: "Контакт", v: "+7 (911) 704-33-12 · Сб 11:00–14:00" },
        { k: "Комментарий", v: "Не звонить раньше 10:30; оплата безналом" },
      ],
      outcome: {
        code: "AGREED",
        label: "Договорились",
        tone: "success",
        icon: "check",
        flags: { has_ticket: true, ticket_type: "ORDER" },
      },
      summary: "Договорились",
      cta: { tone: "primary", label: "Передать в CRM", doneLabel: "Передано в CRM ✓" },
    },
  },
  {
    id: "dropped",
    key: "3",
    shortLabel: "Клиент сбросил",
    boardTitle: "Клиент сбросил звонок",
    boardDesc: "Обрыв на 01:18 после цены роутера 3 500 ₽ — чекпоинт сохранён на 30 минут.",
    boardDot: "#a78bfa",
    meta: "+7 (952) 319-88-40 · 01:18",
    headline: "Клиент прервал вызов при обсуждении роутера",
    orbMode: "calm_warn",
    messages: [
      {
        who: "agent",
        time: "00:04",
        text: "Здравствуйте, меня зовут Марина, консультант СкайНэт. Назовите адрес подключения, проверю ваш дом.",
      },
      { who: "client", time: "00:18", text: "Проспект Просвещения, 62, квартира 210." },
      {
        who: "agent",
        time: "00:28",
        text: "Дом подключён к нашей сети. Сколько устройств будет в сети одновременно?",
      },
      { who: "client", time: "00:41", text: "Ноутбук, телевизор и два телефона, часто видеозвонки." },
      {
        who: "agent",
        time: "00:54",
        text: "Подойдёт «Хочу СкайНэт 400» по 575 ₽ на 120 дней (далее 1 700 ₽ помесячно или от 850 ₽ по абонементу). Плюс для 400 мегабит нужен гигабитный роутер — аренды у нас нет, новый стоит 3 500 ₽ и остаётся у вас навсегда.",
      },
      { who: "client", time: "01:14", text: "Ого, три с половиной сразу… ладно, я подумаю…" },
      { who: "system", tone: "warn", text: "Абонент положил трубку · Чекпоинт сохранён на 30 мин" },
    ],
    flags: [
      { status: "done", note: "Подключение" },
      { status: "done", note: "пр. Просвещения, 62" },
      { status: "done", note: "4 устройства · звонки" },
      { status: "stopped", note: "Пауза на 3 500 ₽" },
      { status: "pending", note: "Чекпоинт 30 мин" },
    ],
    tariffs: {
      mode: "ranked",
      items: [
        {
          name: "Хочу СкайНэт 400",
          price: "400 Мбит/с · 575 ₽ → 850 ₽ аб.",
          bars: 4,
          cue: "Не успели согласовать",
        },
        {
          name: "Хочу СкайНэт 100",
          price: "100 Мбит/с · 325 ₽ → 700 ₽ аб.",
          bars: 3,
        },
        {
          name: "Хочу СкайНэт 1000",
          price: "1000 Мбит/с · 540 ₽ → 1 000 ₽ аб.",
          bars: 1,
        },
      ],
    },
    manager: {
      dot: "#c4b5fd",
      statusText: "Сброс на 4-м шаге · Resume 30м",
      rows: [
        { k: "Адрес", v: "пр. Просвещения, д. 62, кв. 210" },
        { k: "Услуга", v: "Домашний интернет" },
        { k: "Тариф", v: "Хочу СкайНэт 400 (предварительно)" },
        { k: "Роутер", v: "Сомнение по цене 3 500 ₽ (аренды/рассрочки нет)", tone: "warn" },
        { k: "Контакт", v: "+7 (952) 319-88-40 · слот не выбран", tone: "muted" },
        { k: "Комментарий", v: "Чекпоинт 30 мин: предложить свой роутер или старт со 100 Мбит/с" },
      ],
      outcome: {
        code: "PAUSED",
        label: "Пауза · ждёт перезвона",
        tone: "warn",
        icon: "pause",
        flags: { dropped: true },
      },
      summary: "Пауза · ждёт перезвона",
      cta: { tone: "primary", label: "Перезвонить с оффером", doneLabel: "Перезвон назначен ✓" },
    },
  },
  {
    id: "escalation",
    key: "4",
    shortLabel: "Эскалация",
    boardTitle: "Эскалация в техподдержку",
    boardDesc: "Конфликт по повторной аварии — быстрый входной роутер переводит инженеру за 1 реплику.",
    boardDot: "#fb7185",
    meta: "+7 (904) 611-05-77 · 00:58",
    headline: "Обращение SUP-2026-0018 — передано дежурному инженеру",
    orbMode: "danger",
    messages: [
      {
        who: "agent",
        time: "00:05",
        text: "Здравствуйте, меня зовут Марина, консультант компании СкайНэт. Чем могу вам помочь?",
      },
      {
        who: "client",
        time: "00:18",
        isTense: true,
        text: "Второй день вечером пропадает интернет на Будапештской, 19! Роутер уже перезагружал, соедините с человеком!",
      },
      {
        who: "agent",
        time: "00:34",
        text: "Хорошо, чтобы не терять время, сразу передала ваше обращение SUP-2026-0018 в службу техподдержки с полным описанием — профильный специалист свяжется в ближайшее время.",
      },
      { who: "client", time: "00:46", isTense: true, text: "Хорошо, жду звонка." },
      { who: "system", tone: "danger", text: "Обращение SUP-2026-0018 передано в техподдержку" },
    ],
    flags: [
      { status: "done", note: "Техподдержка" },
      { status: "done", note: "ул. Будапештская, 19" },
      { status: "escalated", note: "Запрос специалиста" },
      { status: "pending", note: "Передано" },
      { status: "pending", note: "Передано" },
    ],
    tariffs: {
      mode: "notice",
      text: "Подбор тарифа отключён — обращение действующего абонента по обрывам связи.",
    },
    manager: {
      dot: "#fda4af",
      statusText: "Срочный перехват · SUP-2026-0018",
      rows: [
        { k: "Адрес", v: "ул. Будапештская, д. 19" },
        { k: "Услуга", v: "Техподдержка · вечерние обрывы", tone: "danger" },
        { k: "Тариф", v: "Не применимо", tone: "muted" },
        { k: "Роутер", v: "Клиент уже перезагружал" },
        { k: "Контакт", v: "+7 (904) 611-05-77 · приоритет", tone: "danger" },
        { k: "Комментарий", v: "Раздражение из-за повторного сбоя" },
      ],
      outcome: {
        code: "TRANSFERRED",
        label: "Передали в обработку",
        tone: "warn",
        icon: "forward",
        flags: { has_ticket: true, ticket_type: "TECH_SUPPORT" },
      },
      summary: "Передали в обработку",
      cta: { tone: "danger", label: "Перехватить звонок", doneLabel: "Звонок перехвачен ✓" },
    },
  },
  {
    id: "no_coverage",
    key: "5",
    shortLabel: "Нет покрытия",
    boardTitle: "Неподтверждённый адрес",
    boardDesc: "Адрес не подтверждён в реестре — без ложных обещаний оформляется запрос CHK-2026-0009.",
    boardDot: "#98a0b3",
    meta: "+7 (921) 880-14-55 · 01:05",
    headline: "Адрес не подтверждён — оформлен запрос CHK-2026-0009",
    orbMode: "calm_warn",
    messages: [
      {
        who: "agent",
        time: "00:05",
        text: "Здравствуйте, меня зовут Марина, консультант СкайНэт. Назовите адрес подключения, проверю ваш дом.",
      },
      { who: "client", time: "00:18", text: "Красное Село, улица Свободы, 18." },
      {
        who: "agent",
        time: "00:32",
        text: "По этому адресу в базе пока нет сведений, поэтому подключение сразу подтвердить не могу. Оформить запрос на проверку технической возможности?",
      },
      { who: "client", time: "01:01", text: "Да, оформите, меня зовут Олег, +79218801455." },
      {
        who: "agent",
        time: "01:05",
        text: "Оформила запрос на проверку адреса CHK-2026-0009. Подключение пока не подтверждено — специалисты проверят возможность и свяжутся с вами.",
      },
      { who: "system", tone: "warn", text: "Запрос проверки CHK-2026-0009 сформирован" },
    ],
    flags: [
      { status: "done", note: "Подключение" },
      { status: "stopped", note: "Нужна проверка" },
      { status: "pending", note: "Пропущено" },
      { status: "pending", note: "Пропущено" },
      { status: "done", note: "Запрос CHK-2026-0009" },
    ],
    tariffs: {
      mode: "notice",
      text: "Подключение по адресу Красное Село, ул. Свободы, д. 18 не подтверждено — тарифы не предлагаются до ответа инженеров.",
    },
    manager: {
      dot: "#c4b5fd",
      statusText: "Запрос CHK-2026-0009",
      rows: [
        { k: "Адрес", v: "Красное Село, ул. Свободы, д. 18", tone: "warn" },
        { k: "Услуга", v: "Запрос на проверку техвозможности" },
        { k: "Тариф", v: "Не подбирался (статус UNKNOWN)", tone: "muted" },
        { k: "Роутер", v: "—", tone: "muted" },
        { k: "Контакт", v: "Олег · +7 (921) 880-14-55" },
        { k: "Комментарий", v: "Уточнить возможность подключения по адресу" },
      ],
      outcome: {
        code: "NEEDS_CHECK",
        label: "Передали на проверку",
        tone: "warn",
        icon: "clock",
        flags: { has_ticket: true, ticket_type: "ADDRESS_CHECK" },
      },
      summary: "Передали на проверку",
      cta: { tone: "primary", label: "Передать инженерам", doneLabel: "Передано ✓" },
    },
  },
  {
    id: "tech_error",
    key: "6",
    shortLabel: "Плохая связь",
    boardTitle: "Шум и защита от угадывания",
    boardDesc: "Низкая разборчивость речи — автостоп без угадывания адреса и чекпоинт на 30 минут.",
    boardDot: "#a78bfa",
    meta: "+7 (981) 205-71-90 · 00:44",
    headline: "Помехи на линии — адрес не угадывается, чекпоинт сохранён",
    orbMode: "calm_warn",
    messages: [
      {
        who: "agent",
        time: "00:04",
        text: "Здравствуйте, меня зовут Марина, консультант СкайНэт. Назовите, пожалуйста, адрес подключения.",
      },
      { who: "client", time: "00:12", text: "Алло, я в метро захожу… улица Сав… [шум]… подключить…" },
      {
        who: "agent",
        time: "00:22",
        text: "Плохо слышно из-за шума на линии. Не буду угадывать адрес — могу перезвонить через 15 минут или вы назовёте адрес чуть тише?",
      },
      { who: "client", time: "00:36", text: "Лучше перезвоните через 15 минут." },
      { who: "system", tone: "warn", text: "Silero VAD / STT: низкая разборчивость · Без галлюцинаций" },
    ],
    flags: [
      { status: "done", note: "Подключение" },
      { status: "stopped", note: "Шум на линии" },
      { status: "pending", note: "Отложено" },
      { status: "pending", note: "Отложено" },
      { status: "done", note: "Чекпоинт 30 мин" },
    ],
    tariffs: {
      mode: "notice",
      text: "Подбор на паузе — адрес не подтверждён из-за шума на линии.",
    },
    manager: {
      dot: "#c4b5fd",
      statusText: "Нужен перезвон",
      rows: [
        { k: "Адрес", v: "Фрагмент «улица Сав…» (не подтверждён)", tone: "warn" },
        { k: "Услуга", v: "Новое подключение" },
        { k: "Тариф", v: "На паузе", tone: "muted" },
        { k: "Роутер", v: "—", tone: "muted" },
        { k: "Контакт", v: "+7 (981) 205-71-90 · через 15 мин" },
        { k: "Комментарий", v: "Звонил из метро, плохая слышимость" },
      ],
      outcome: {
        code: "PAUSED",
        label: "Пауза · ждёт перезвона",
        tone: "warn",
        icon: "pause",
        flags: { dropped: true },
      },
      summary: "Пауза · ждёт перезвона",
      cta: { tone: "primary", label: "Поставить перезвон", doneLabel: "Запланировано ✓" },
    },
  },
  {
    id: "idle",
    key: "7",
    shortLabel: "Ожидание",
    boardTitle: "Ожидание звонка",
    boardDesc: "Дежурный режим до поступления вызова.",
    boardDot: "#64748b",
    meta: "Линия SkyNet · PCM16 16 кГц · 00:00",
    headline: "Марина свободна и ждёт звонок",
    orbMode: "idle",
    messages: [],
    flags: [
      { status: "pending", note: "" },
      { status: "pending", note: "" },
      { status: "pending", note: "" },
      { status: "pending", note: "" },
      { status: "pending", note: "" },
    ],
    tariffs: {
      mode: "notice",
      text: "Подходящие тарифы SkyNet появятся здесь по ходу живого диалога.",
    },
    manager: {
      dot: "#98a0b3",
      statusText: "Нет активного звонка",
      rows: [
        { k: "Адрес", v: "—", tone: "muted" },
        { k: "Услуга", v: "—", tone: "muted" },
        { k: "Тариф", v: "—", tone: "muted" },
        { k: "Роутер", v: "—", tone: "muted" },
        { k: "Контакт", v: "—", tone: "muted" },
        { k: "Комментарий", v: "—", tone: "muted" },
      ],
      outcome: {
        code: "IDLE",
        label: "Ожидает звонка",
        tone: "muted",
        icon: "idle",
        flags: {},
      },
      summary: "Ожидает звонка",
      cta: { tone: "primary", label: "Позвонить Марине", startLiveCall: true },
    },
  },
];

export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtElapsed(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function formatRub(val) {
  if (val === null || val === undefined || val === "") return "—";
  return `${Number(val).toLocaleString("ru-RU")} ₽`;
}

function formatAddress(a) {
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

function hasAnyNeeds(n) {
  if (!n) return false;
  return Boolean(
    n.people_count ||
      n.rooms_count ||
      n.simultaneous_calls ||
      n.work_from_home ||
      n.gaming_or_4k ||
      n.needs_tv ||
      n.needs_external_ip ||
      n.stay_months ||
      n.budget_post_promo_max_rub ||
      n.requested_tariff_id ||
      n.has_own_router !== null && n.has_own_router !== undefined
  );
}

function summarizeNeedsNote(n) {
  if (!n) return "";
  const parts = [];
  if (n.people_count) parts.push(`${n.people_count} чел.`);
  if (n.rooms_count) parts.push(`${n.rooms_count} комн.`);
  if (n.simultaneous_calls && n.simultaneous_calls >= 2) parts.push(`${n.simultaneous_calls} созвона`);
  else if (n.work_from_home) parts.push("удалёнка");
  if (n.gaming_or_4k) parts.push("4K/игры");
  if (n.budget_post_promo_max_rub) parts.push(`≤ ${n.budget_post_promo_max_rub} ₽`);
  else if (n.stay_months) parts.push(`на ${n.stay_months} мес.`);
  if (n.needs_external_ip) parts.push("белый IP");
  return parts.slice(0, 3).join(" · ") || "Параметры собраны";
}

function tariffToBars(t) {
  if (t.fit_verdict === "UNAVAILABLE") return 1;
  if (t.fit_verdict === "OVER_BUDGET" || t.fit_verdict === "UNDERPOWERED") return 2;
  if (t.fit_verdict === "TIGHT_FIT") return 3;
  if (t.score_pct >= 84 || t.fit_verdict === "IDEAL") return 5;
  if (t.score_pct >= 68 || t.fit_verdict === "GOOD_WITH_HEADROOM") return 4;
  if (t.score_pct >= 50) return 3;
  return 2;
}

function formatTariffPriceLine(t) {
  const p = t.price || {};
  const abon =
    p.post_promo_365d_monthly_rub ||
    p.post_promo_180d_monthly_rub ||
    p.post_promo_90d_monthly_rub ||
    p.post_promo_monthly_rub;
  if (t.is_promo && p.promo_monthly_rub !== null && p.promo_monthly_rub !== undefined) {
    return `${t.speed_mbps} Мбит/с · сейчас ${p.promo_monthly_rub} ₽ (${p.promo_days || 120} дн.) · после ${p.post_promo_monthly_rub} ₽ / от ${abon} ₽ аб.`;
  }
  return `${t.speed_mbps} Мбит/с · ${p.post_promo_monthly_rub} ₽/мес · от ${abon} ₽ аб.`;
}

function computeHeadline({ connected, dropped, ticket, consultState, voiceMode }) {
  if (!connected && !ticket && !dropped && !consultState) {
    return "Марина готова к голосовому звонку";
  }
  if (dropped) {
    return "Обрыв связи — чекпоинт сохранён на 30 минут";
  }
  if (ticket) {
    if (ticket.ticket_type === "ORDER") return `Заявка ${ticket.ticket_id} оформлена`;
    if (ticket.ticket_type === "ADDRESS_CHECK") return `Запрос проверки ${ticket.ticket_id} оформлен`;
    if (ticket.ticket_type === "PLANNED_LEAD") return `Обращение ${ticket.ticket_id} по планируемому дому`;
    return `Обращение ${ticket.ticket_id} передано специалисту`;
  }
  const st = consultState || {};
  if (st.intent === "TECH_SUPPORT") return "Передача обращения в техподдержку";
  if (st.intent === "BILLING") return "Передача вопроса по оплате в биллинг";
  if (st.intent === "B2B" || st.coverage?.status === "B2B_ONLY") return "Адрес только для юридических лиц (B2B)";
  if (st.coverage?.status === "UNKNOWN") return "Адрес не подтверждён — оформляем запрос на проверку";
  if (st.coverage?.status === "PLANNED") return "Дом в плане подключения — фиксируем контакт";
  if (st.node === "CONFIRM_AND_SLOT") return "Согласует слот мастера и данные заявки";
  if (st.recommendations?.top_tariffs?.length) return "Подбирает тариф с честной ценой после акции";
  if (st.node === "NEEDS_DISCOVERY") return "Выявляет задачи и нагрузку семьи";
  if (st.node === "ADDRESS_CHECK") return "Проверяет адрес в реестре SkyNet";
  if (voiceMode === "speaking") return "Марина консультирует абонента";
  if (connected) return "Живой голосовой звонок — уточняем запрос";
  return "Звонок завершён";
}

function computeFlags(consultState, ticket, dropped, connected, messages) {
  const st = consultState || {};
  const cov = st.coverage;
  const n = st.needs || {};
  const of = st.order_fields || {};
  const rec = st.recommendations;
  const msgs = Array.isArray(messages) ? messages : [];
  const nonConn = ["TECH_SUPPORT", "BILLING"].includes(st.intent);
  const nonReadyCov = cov && ["UNKNOWN", "PLANNED", "B2B_ONLY"].includes(cov.status);

  // 1. Приветствие и цель
  let f0 = { status: "pending", note: "" };
  if (st.intent === "NEW_CONNECTION") f0 = { status: "done", note: "Подключение" };
  else if (st.intent === "TECH_SUPPORT") f0 = { status: "done", note: "Техподдержка" };
  else if (st.intent === "BILLING") f0 = { status: "done", note: "Оплата / ЛК" };
  else if (st.intent === "B2B") f0 = { status: "done", note: "Для бизнеса" };
  else if (connected || msgs.length > 0) f0 = { status: "active", note: "На линии" };

  // 2. Проверка адреса
  let f1 = { status: "pending", note: connected ? "Ожидает" : "" };
  if (cov && ((st.address?.street && st.address?.house) || (!st.address?.street && cov.status))) {
    if (cov.status === "READY") {
      const note = cov.promo_eligible
        ? `READY · до ${cov.max_mbps} Мбит`
        : "READY · без промо";
      f1 = { status: "done", note };
    } else if (cov.status === "UNKNOWN") {
      f1 = { status: "warn", note: "Требует проверки" };
    } else if (cov.status === "PLANNED") {
      f1 = { status: "warn", note: "Дом в плане УК" };
    } else if (cov.status === "B2B_ONLY") {
      f1 = { status: "failed", note: "Только юрлица" };
    }
  } else if (nonConn) {
    f1 = st.address?.street
      ? { status: "done", note: st.address.street }
      : { status: "pending", note: "Передано" };
  } else if (st.address?.street && !st.address?.house) {
    f1 = { status: "active", note: "Уточняем дом" };
  } else if (st.node === "ADDRESS_CHECK") {
    f1 = { status: "active", note: "Запрос адреса" };
  }

  // 3. Нагрузка и устройства
  let f2 = { status: "pending", note: connected ? "Ожидает" : "" };
  if (nonConn) {
    f2 = { status: "escalated", note: "Запрос специалиста" };
  } else if (nonReadyCov) {
    f2 = { status: "pending", note: "Пропущено" };
  } else if (hasAnyNeeds(n)) {
    const note = summarizeNeedsNote(n);
    const done = Boolean(
      rec ||
        st.node === "RECOMMEND_COMPARE" ||
        st.node === "REFINE_AND_OBJECTIONS" ||
        st.node === "CONFIRM_AND_SLOT" ||
        ticket
    );
    f2 = { status: done ? "done" : "active", note };
  } else if (st.node === "NEEDS_DISCOVERY") {
    f2 = { status: "active", note: "Сбор задач" };
  }

  // 4. Тариф и роутер
  let f3 = { status: "pending", note: connected ? "Ожидает" : "" };
  if (nonConn) {
    f3 = { status: "pending", note: "Передано" };
  } else if (nonReadyCov) {
    f3 = { status: "pending", note: "Пропущено" };
  } else if (rec?.top_tariffs?.length || rec?.all_scored_tariffs?.length) {
    const pool = rec.all_scored_tariffs?.length ? rec.all_scored_tariffs : rec.top_tariffs;
    const chosen =
      (of.selected_tariff_id && pool.find((x) => x.tariff_id === of.selected_tariff_id)) ||
      rec.top_tariffs?.[0] ||
      pool[0];
    const speedPart = chosen?.speed_mbps ? `${chosen.speed_mbps} Мбит` : "";
    const routerPart =
      n.has_own_router === true
        ? n.router_gigabit === false
          ? "старый роутер"
          : "свой роутер"
        : n.has_own_router === false
        ? "+ роутер"
        : rec.equipment?.some((e) => e.needed === "RECOMMENDED") || of.selected_device_ids?.length > 0
        ? "+ оборуд."
        : "";
    const unavailableTariff =
      chosen?.fit_verdict === "UNAVAILABLE" ||
      rec.requested_tariff_check?.verdict_code === "UNAVAILABLE_AT_ADDRESS";
    const budgetOrSpeedWarn =
      chosen?.fit_verdict === "OVER_BUDGET" ||
      chosen?.fit_verdict === "UNDERPOWERED" ||
      rec.requested_tariff_check?.verdict_code === "UNDERPOWERED";
    const routerWarn =
      Boolean(rec.router_warning) ||
      (n.has_own_router === true && n.router_gigabit === false);

    if (unavailableTariff) {
      f3 = { status: "failed", note: "Тариф недоступен" };
    } else if (dropped) {
      f3 = { status: "warn", note: [speedPart, "Пауза"].filter(Boolean).join(" · ") };
    } else if (st.conditions_confirmed || ticket) {
      f3 = { status: "done", note: [speedPart, routerPart].filter(Boolean).join(" · ") };
    } else if (budgetOrSpeedWarn || routerWarn) {
      let warnReason = "";
      if (chosen?.fit_verdict === "OVER_BUDGET") warnReason = "Выше бюджета";
      else if (
        chosen?.fit_verdict === "UNDERPOWERED" ||
        rec.requested_tariff_check?.verdict_code === "UNDERPOWERED"
      ) {
        warnReason = "Мало скорости";
      } else if (routerWarn) {
        warnReason = "Нужен 1G роутер";
      }
      f3 = { status: "warn", note: [speedPart, warnReason].filter(Boolean).join(" · ") };
    } else {
      f3 = { status: "active", note: [speedPart, routerPart].filter(Boolean).join(" · ") };
    }
  } else if (st.node === "RECOMMEND_COMPARE" || st.node === "REFINE_AND_OBJECTIONS") {
    f3 = { status: "warn", note: "Подбор тарифа" };
  }

  // 5. Время визита мастера
  let f4 = { status: "pending", note: connected ? "Выбор слота" : "" };
  if (ticket) {
    const slot = [of.work_date, of.work_time].filter(Boolean).join(" ");
    f4 = { status: "done", note: slot || ticket.ticket_id };
  } else if (dropped && rec) {
    f4 = { status: "warn", note: "Чекпоинт 30 мин" };
  } else if (st.node === "CONFIRM_AND_SLOT") {
    const slot = [of.work_date, of.work_time].filter(Boolean).join(" ");
    f4 = {
      status: "active",
      note: slot || (nonReadyCov ? "Контакты проверки" : "Выбор слота"),
    };
  }

  return [f0, f1, f2, f3, f4];
}

function effectiveTariffPostPrice(t, stayMonths) {
  const p = t?.price || {};
  if (stayMonths !== null && stayMonths !== undefined && stayMonths < 6) {
    return Number(p.post_promo_monthly_rub || 0);
  }
  return Number(
    p.post_promo_365d_monthly_rub ||
      p.post_promo_180d_monthly_rub ||
      p.post_promo_90d_monthly_rub ||
      p.post_promo_monthly_rub ||
      0
  );
}

function classifyNonLeaderTariff(t, leaderSpeed, st, { forceContrast = false } = {}) {
  const stayMonths = st?.needs?.stay_months ?? null;
  const budgetCap = st?.needs?.budget_post_promo_max_rub ?? st?.needs?.budget_monthly_rub ?? null;
  const effPost = effectiveTariffPostPrice(t, stayMonths);
  const verdict = t.fit_verdict;

  if (verdict === "UNAVAILABLE") {
    return { tier: "low", bars: 1, fillPct: 18, badge: "Недоступен" };
  }
  if (verdict === "OVER_BUDGET") {
    const closeMiss = Boolean(budgetCap && effPost && effPost - budgetCap <= 100);
    return { tier: "low", bars: 2, fillPct: closeMiss ? 34 : 24, badge: "Выше бюджета" };
  }
  if (verdict === "UNDERPOWERED") {
    return { tier: "low", bars: 2, fillPct: 30, badge: "Слабоват" };
  }
  const overkill = t.speed_mbps >= leaderSpeed * 2 && (forceContrast || (t.speed_mbps >= 800 && leaderSpeed <= 100));
  if (overkill) {
    return { tier: "low", bars: 1, fillPct: 26, badge: "Избыточно" };
  }
  const fillPct = Math.max(50, Math.min(68, Math.round((Number(t.score_pct) || 70) * 0.72)));
  return {
    tier: "mid",
    bars: 3,
    fillPct,
    badge: t.speed_mbps > leaderSpeed ? "С запасом" : "Эконом",
  };
}

function computeTariffs(consultState, ticket) {
  const st = consultState || {};
  const rec = st.recommendations;
  if (rec?.all_scored_tariffs?.length || rec?.top_tariffs?.length) {
    const selectedId = st.order_fields?.selected_tariff_id;
    const pool = rec.all_scored_tariffs?.length ? rec.all_scored_tariffs : rec.top_tariffs;
    const leader =
      (selectedId && pool.find((t) => t.tariff_id === selectedId)) ||
      (rec.top_tariffs && rec.top_tariffs[0]) ||
      pool[0];
    if (!leader) {
      return {
        mode: "notice",
        text: "Подходящие тарифы SkyNet с ценой сейчас и после акции появятся после проверки адреса и задач.",
      };
    }

    const promoEligible = st.coverage?.promo_eligible !== false;
    const bySpeed = new Map();
    for (const cand of pool) {
      if (cand.tariff_id === leader.tariff_id || cand.speed_mbps === leader.speed_mbps) continue;
      const prev = bySpeed.get(cand.speed_mbps);
      if (!prev) {
        bySpeed.set(cand.speed_mbps, cand);
        continue;
      }
      const candKey = [
        cand.fit_verdict !== "UNAVAILABLE" ? 1 : 0,
        Boolean(cand.is_promo) === promoEligible ? 1 : 0,
        Number(cand.score_pct || 0),
      ];
      const prevKey = [
        prev.fit_verdict !== "UNAVAILABLE" ? 1 : 0,
        Boolean(prev.is_promo) === promoEligible ? 1 : 0,
        Number(prev.score_pct || 0),
      ];
      if (
        candKey[0] > prevKey[0] ||
        (candKey[0] === prevKey[0] && (candKey[1] > prevKey[1] || (candKey[1] === prevKey[1] && candKey[2] > prevKey[2])))
      ) {
        bySpeed.set(cand.speed_mbps, cand);
      }
    }

    const others = [...bySpeed.values()];
    const usedIds = new Set([leader.tariff_id]);

    const underpowered = others
      .filter((t) => t.fit_verdict === "UNDERPOWERED")
      .sort((a, b) => b.score_pct - a.score_pct);
    const overBudget = others
      .filter((t) => t.fit_verdict === "OVER_BUDGET")
      .sort((a, b) => b.speed_mbps - a.speed_mbps);
    const unavailable = others
      .filter((t) => t.fit_verdict === "UNAVAILABLE")
      .sort((a, b) => a.speed_mbps - b.speed_mbps);
    const overkillOthers = others
      .filter((t) => t.speed_mbps >= leader.speed_mbps * 2)
      .sort((a, b) => b.speed_mbps - a.speed_mbps);

    const mismatchPick =
      underpowered[0] ||
      overBudget[0] ||
      unavailable[0] ||
      overkillOthers[0] ||
      null;
    if (mismatchPick) usedIds.add(mismatchPick.tariff_id);

    const viableOthers = others
      .filter(
        (t) =>
          !usedIds.has(t.tariff_id) &&
          t.fit_verdict !== "UNAVAILABLE" &&
          t.fit_verdict !== "OVER_BUDGET" &&
          t.fit_verdict !== "UNDERPOWERED"
      )
      .sort((a, b) => {
        const aAbove = a.speed_mbps > leader.speed_mbps ? 0 : 1;
        const bAbove = b.speed_mbps > leader.speed_mbps ? 0 : 1;
        if (aAbove !== bAbove) return aAbove - bAbove;
        return Math.abs(a.speed_mbps - leader.speed_mbps) - Math.abs(b.speed_mbps - leader.speed_mbps);
      });

    const fallbackOthers = others
      .filter((t) => !usedIds.has(t.tariff_id))
      .sort((a, b) => Math.abs(a.speed_mbps - leader.speed_mbps) - Math.abs(b.speed_mbps - leader.speed_mbps));

    const altPick = viableOthers[0] || fallbackOthers[0] || null;
    if (altPick) usedIds.add(altPick.tariff_id);

    const extraNonLeader = [];
    if (altPick) {
      extraNonLeader.push({
        tariff: altPick,
        meta: classifyNonLeaderTariff(altPick, leader.speed_mbps, st, { forceContrast: false }),
      });
    }
    if (mismatchPick) {
      extraNonLeader.push({
        tariff: mismatchPick,
        meta: classifyNonLeaderTariff(mismatchPick, leader.speed_mbps, st, { forceContrast: true }),
      });
    }
    if (extraNonLeader.length < 2) {
      for (const cand of pool) {
        if (usedIds.has(cand.tariff_id)) continue;
        usedIds.add(cand.tariff_id);
        extraNonLeader.push({
          tariff: cand,
          meta: classifyNonLeaderTariff(cand, leader.speed_mbps, st, { forceContrast: extraNonLeader.length === 1 }),
        });
        if (extraNonLeader.length >= 2) break;
      }
    }

    extraNonLeader.sort((a, b) => {
      const tierRank = { mid: 0, low: 1 };
      const ra = tierRank[a.meta.tier] ?? 2;
      const rb = tierRank[b.meta.tier] ?? 2;
      if (ra !== rb) return ra - rb;
      return b.meta.fillPct - a.meta.fillPct;
    });

    let leaderCue = "";
    if (ticket?.ticket_id) leaderCue = `Оформлен в заявке ${ticket.ticket_id}`;
    else if (st.conditions_confirmed) leaderCue = "Подтверждён клиентом";
    else if (leader.fit_verdict === "UNAVAILABLE") {
      leaderCue = leader.human_reasons?.[0] || "Недоступен по данному адресу";
    } else if (leader.fit_verdict === "OVER_BUDGET") {
      leaderCue = leader.human_reasons?.find((r) => r.includes("бюджет")) || "После акции дороже указанного бюджета";
    } else if (leader.fit_verdict === "UNDERPOWERED") {
      leaderCue = leader.human_reasons?.find((r) => r.includes("Мбит")) || "Недостаточно скорости для задач";
    } else if (rec.requested_tariff_check && rec.requested_tariff_check.verdict_code !== "FITS_WITH_HEADROOM") {
      leaderCue = `Альтернатива с запасом · ${leader.score_pct}%`;
    } else if (leader.human_reasons?.length) {
      leaderCue = `${leader.score_pct}% совпадение · пост-промо учтено`;
    } else {
      leaderCue = `${leader.score_pct}% совпадение`;
    }

    let leaderMeta;
    if (leader.fit_verdict === "UNAVAILABLE") {
      leaderMeta = { tier: "low", bars: 1, fillPct: 24, badge: "Недоступен" };
    } else if (leader.fit_verdict === "OVER_BUDGET") {
      leaderMeta = { tier: "mid", bars: 2, fillPct: 56, badge: "Выше бюджета" };
    } else if (leader.fit_verdict === "UNDERPOWERED") {
      leaderMeta = { tier: "mid", bars: 2, fillPct: 52, badge: "Слабоват" };
    } else {
      const isSelected =
        Boolean(st.order_fields?.selected_tariff_id) &&
        st.order_fields.selected_tariff_id === leader.tariff_id;
      leaderMeta = {
        tier: "high",
        bars: 4,
        fillPct: 92,
        badge: isSelected ? "Выбран" : "Оптимально",
      };
    }

    const leaderItem = {
      name: leader.name,
      price: formatTariffPriceLine(leader),
      bars: leaderMeta.bars,
      tier: leaderMeta.tier,
      fillPct: leaderMeta.fillPct,
      badge: leaderMeta.badge,
      cue: leaderCue,
    };

    const items = [
      leaderItem,
      ...extraNonLeader.slice(0, 2).map(({ tariff: t, meta }) => ({
        name: t.name,
        price: formatTariffPriceLine(t),
        bars: meta.bars,
        tier: meta.tier,
        fillPct: meta.fillPct,
        badge: meta.badge,
        cue: "",
      })),
    ];

    let routerHint = null;
    const n = st.needs || {};
    const selectedDeviceIds = st.order_fields?.selected_device_ids || [];
    const selectedDevices = selectedDeviceIds
      .map((id) => rec.equipment?.find((e) => e.device_id === id))
      .filter(Boolean);

    if (rec.router_warning || (n.has_own_router === true && n.router_gigabit === false)) {
      routerHint = {
        tone: "warn",
        text:
          rec.router_warning ||
          "Свой роутер до 100 Мбит/с — для высокой скорости нужен гигабитный роутер (наш за 3 500 ₽)",
      };
    } else if (n.has_own_router === true && n.router_gigabit !== false) {
      routerHint = { tone: "ok", text: "Свой гигабитный роутер — настройка мастером 0 ₽" };
    } else if (selectedDeviceIds.length > 0 || n.has_own_router === false) {
      const deviceSummary = selectedDevices
        .map((e) => `${e.model_name.replace(/^Роутер\s+|^Mesh-система\s+/i, "")} (${formatRub(e.price_rub)})`)
        .join(", ");
      routerHint = {
        tone: "ok",
        text: deviceSummary
          ? `Выбрано оборудование: ${deviceSummary} — настройка мастером 0 ₽`
          : "Добавим гигабитный роутер за 3 500 ₽ (настройка мастером 0 ₽)",
      };
    } else if (leader && leader.speed_mbps >= 400) {
      routerHint = {
        tone: "info",
        text: "Для 400+ Мбит/с нужен гигабитный роутер (свой настроим за 0 ₽ или наш за 3 500 ₽)",
      };
    }

    return { mode: "ranked", items, routerHint };
  }

  if (st.intent === "TECH_SUPPORT" || st.intent === "BILLING") {
    return { mode: "notice", text: "Подбор тарифа отключён — обращение передаётся в профильный отдел." };
  }
  if (st.coverage?.status === "UNKNOWN") {
    return {
      mode: "notice",
      text: `По адресу ${formatAddress(st.address) || "клиента"} нет сведений — прежние тарифы сброшены, оформляем запрос на проверку.`,
    };
  }
  if (st.coverage?.status === "PLANNED") {
    return { mode: "notice", text: "Дом в стадии подключения — фиксируем контакт для звонка после запуска." };
  }
  if (st.coverage?.status === "B2B_ONLY") {
    return { mode: "notice", text: "В здании подключаются только юридические лица — нужен другой домашний адрес или Б2Б-менеджер." };
  }
  return {
    mode: "notice",
    text: "Подходящие тарифы SkyNet с ценой сейчас и после акции появятся после проверки адреса и задач.",
  };
}

const CALL_OUTCOME_META = {
  AGREED: { code: "AGREED", label: "Договорились", tone: "success", icon: "check" },
  NEEDS_CHECK: { code: "NEEDS_CHECK", label: "Передали на проверку", tone: "warn", icon: "clock" },
  TRANSFERRED: { code: "TRANSFERRED", label: "Передали в обработку", tone: "warn", icon: "forward" },
  PAUSED: { code: "PAUSED", label: "Пауза · ждёт перезвона", tone: "warn", icon: "pause" },
  NOT_AGREED: { code: "NOT_AGREED", label: "Не договорились", tone: "danger", icon: "cross" },
  IN_PROGRESS: { code: "IN_PROGRESS", label: "Идёт разговор", tone: "accent", icon: "live" },
  IDLE: { code: "IDLE", label: "Ожидает звонка", tone: "muted", icon: "idle" },
};

const OUTCOME_DOT_MAP = {
  success: "var(--success)",
  warn: "var(--warn)",
  danger: "var(--danger)",
  accent: "var(--accent-bar)",
  muted: "var(--fg-muted)",
};

function buildCallOutcome(code, overrides = {}, hasTicket = false) {
  const meta = CALL_OUTCOME_META[code];
  const resolvedCode = meta ? meta.code : String(code || "IDLE");
  const flags = {
    agreed: resolvedCode === "AGREED",
    needs_check: resolvedCode === "NEEDS_CHECK",
    transferred: resolvedCode === "TRANSFERRED",
    paused: resolvedCode === "PAUSED",
    not_agreed: resolvedCode === "NOT_AGREED",
    has_ticket: Boolean(hasTicket),
    ...(overrides.flags || {}),
  };
  return {
    code: resolvedCode,
    label: overrides.label || meta?.label || "Ожидает звонка",
    tone: overrides.tone || meta?.tone || "muted",
    icon: overrides.icon || meta?.icon || "idle",
    flags,
  };
}

export function computeCallOutcome(liveCtx) {
  const {
    connected = false,
    dropped = false,
    consultState = null,
    ticket = null,
    messages = [],
    callOutcome = null,
    lastCallAnalysis = null,
  } = liveCtx || {};

  const st = consultState || {};
  const cov = st.coverage || null;
  const msgs = Array.isArray(messages) ? messages : [];
  const hasTicket = Boolean(ticket || st.ticket_id);

  const backendOutcome =
    callOutcome && callOutcome.code && callOutcome.label
      ? callOutcome
      : lastCallAnalysis?.call_outcome?.code && lastCallAnalysis?.call_outcome?.label
      ? lastCallAnalysis.call_outcome
      : null;

  if (dropped && !ticket) {
    const pausedOverrides = backendOutcome?.code === "PAUSED" ? backendOutcome : {};
    return buildCallOutcome("PAUSED", pausedOverrides, hasTicket);
  }

  if (ticket) {
    const ticketCode =
      ticket.ticket_type === "ORDER"
        ? "AGREED"
        : ticket.ticket_type === "ADDRESS_CHECK" || ticket.ticket_type === "PLANNED_LEAD"
        ? "NEEDS_CHECK"
        : "TRANSFERRED";
    if (backendOutcome && backendOutcome.code && !["IDLE", "IN_PROGRESS"].includes(backendOutcome.code)) {
      return buildCallOutcome(backendOutcome.code, backendOutcome, hasTicket);
    }
    return buildCallOutcome(ticketCode, {}, hasTicket);
  }

  const usableBackend =
    backendOutcome &&
    !(!connected && backendOutcome.code === "IN_PROGRESS") &&
    !(connected && backendOutcome.code === "IDLE");
  if (usableBackend) {
    return buildCallOutcome(backendOutcome.code, backendOutcome, hasTicket);
  }

  if (st.conditions_confirmed) {
    return buildCallOutcome("AGREED", {}, hasTicket);
  }
  if (cov?.status === "UNKNOWN" || cov?.status === "PLANNED") {
    return buildCallOutcome("NEEDS_CHECK", {}, hasTicket);
  }
  if (
    ["TECH_SUPPORT", "BILLING", "B2B"].includes(st.intent) ||
    cov?.status === "B2B_ONLY"
  ) {
    return buildCallOutcome("TRANSFERRED", {}, hasTicket);
  }
  if (connected) {
    return buildCallOutcome("IN_PROGRESS", {}, hasTicket);
  }
  if (msgs.length > 0) {
    return buildCallOutcome("NOT_AGREED", {}, hasTicket);
  }
  return buildCallOutcome("IDLE", {}, hasTicket);
}

function computeManager(liveCtx, flags) {
  const { connected, dropped, consultState, ticket, audit } = liveCtx;
  const st = consultState || {};
  const of = st.order_fields || {};
  const cov = st.coverage;
  const addrStr = formatAddress(st.address);
  const floorFlat = [of.floor ?? st.address?.floor ? `эт. ${of.floor ?? st.address?.floor}` : "", of.flat || st.address?.flat ? `кв. ${of.flat || st.address?.flat}` : ""]
    .filter(Boolean)
    .join(", ");
  const statusTag = cov?.status ? ` [${cov.status}]` : "";
  const fullAddr = ([addrStr, floorFlat].filter(Boolean).join(", ") + statusTag).trim() || (connected ? "Уточняется…" : "—");

  let serviceText = "Домашний интернет";
  if (st.intent === "TECH_SUPPORT") serviceText = "Техподдержка (входной роутер)";
  else if (st.intent === "BILLING") serviceText = "Оплата и расчёты (входной роутер)";
  else if (st.intent === "B2B" || cov?.status === "B2B_ONLY") serviceText = "B2B / корпоративное подключение";
  else if (cov?.status === "UNKNOWN") serviceText = "Запрос на проверку адреса";
  else if (cov?.status === "PLANNED") serviceText = "Лист ожидания запуска дома";
  else if (!connected && !addrStr && !ticket) serviceText = "—";

  let tariffText = "—";
  if (of.selected_tariff_id && st.recommendations) {
    const pool = st.recommendations.all_scored_tariffs?.length
      ? st.recommendations.all_scored_tariffs
      : st.recommendations.top_tariffs;
    const chosen = (pool || []).find((x) => x.tariff_id === of.selected_tariff_id);
    if (chosen) {
      const due = of.total_due_on_connect_rub !== null && of.total_due_on_connect_rub !== undefined
        ? ` · взнос ${formatRub(of.total_due_on_connect_rub)}`
        : "";
      tariffText = `${chosen.name}${due}`;
    }
  } else if (cov?.status === "UNKNOWN") {
    tariffText = "Не подтверждено (проверка)";
  }

  let routerText = "—";
  const recEq = (st.recommendations?.equipment || []).filter((e) => e.needed === "RECOMMENDED");
  if (of.selected_device_ids?.length && st.recommendations?.equipment) {
    const names = of.selected_device_ids
      .map((id) => st.recommendations.equipment.find((e) => e.device_id === id))
      .filter(Boolean)
      .map((e) => `${e.model_name.replace(/^Роутер\s+|^Mesh-система\s+/i, "")} · ${formatRub(e.price_rub)}`);
    if (names.length) routerText = names.join("; ");
  } else if (st.needs?.has_own_router === true) {
    routerText = st.needs.router_gigabit === false ? "Свой старый (до 100 Мбит)" : "Свой гигабитный";
  } else if (recEq.length) {
    routerText = `${recEq[0].model_name} · ${formatRub(recEq[0].price_rub)}`;
  }

  const nameStr = [of.first_name, of.last_name].filter(Boolean).join(" ").trim();
  const slotStr = [of.work_date, of.work_time].filter(Boolean).join(" ");
  const contactStr = [nameStr, of.phone || liveCtx.callerId, slotStr].filter(Boolean).join(" · ") || "—";

  const commentParts = [];
  if (of.comment_for_installer) commentParts.push(of.comment_for_installer);
  if (of.post_promo_summary && cov?.status === "READY") commentParts.push(of.post_promo_summary);
  const commentStr = commentParts.join(" · ") || (connected ? "Собирается по ходу диалога…" : "—");

  const outcome = computeCallOutcome(liveCtx);
  const doneCount = flags.filter((f) => f.status === "done").length;
  let dot = OUTCOME_DOT_MAP[outcome.tone] || "var(--fg-muted)";
  let statusText = "Нет активного звонка";
  if (dropped) {
    dot = "var(--warn)";
    statusText = "Чекпоинт сохранён (30 мин)";
  } else if (ticket) {
    const isErr = ticket.ticket_type === "TECH_SUPPORT" || ticket.ticket_type === "BILLING";
    dot = isErr ? "var(--danger)" : ticket.ticket_type === "ORDER" ? "var(--success)" : "var(--warn)";
    const kindLabel = ticket.ticket_type === "ORDER" ? "Заявка SKY" : ticket.ticket_type === "ADDRESS_CHECK" ? "Проверка CHK" : "Зафиксировано";
    const auditSuffix = audit ? ` · Аудит ${audit.score}/100` : "";
    statusText = `${kindLabel} · ${ticket.ticket_id}${auditSuffix}`;
  } else if (connected) {
    dot = "var(--accent-bar)";
    statusText = `Собрано ${doneCount} из ${flags.length}`;
  } else if (outcome.code !== "IDLE") {
    statusText = outcome.code === "NOT_AGREED" ? "Звонок завершён" : outcome.label;
  }

  const summary = outcome.label;

  let cta = { tone: "primary", label: "Позвонить Марине", action: "start_call" };
  if (dropped) {
    cta = { tone: "primary", label: "Перезвонить (Resume 30м)", action: "resume_call" };
  } else if (ticket) {
    if (ticket.ticket_type === "TECH_SUPPORT" || ticket.ticket_type === "BILLING") {
      cta = { tone: "danger", label: "Перехватить обращение", doneLabel: "Перехвачено ✓", action: "toggle_crm" };
    } else {
      cta = { tone: "primary", label: "Передать в CRM", doneLabel: "Передано в CRM ✓", action: "toggle_crm" };
    }
  } else if (connected) {
    cta = { tone: "primary", label: "Завершить звонок", action: "end_call" };
  }

  return {
    dot,
    isLive: Boolean(connected && !dropped && !ticket),
    statusText,
    rows: [
      { k: "Адрес", v: fullAddr, tone: cov?.status === "UNKNOWN" ? "warn" : (!addrStr && !connected ? "muted" : undefined) },
      { k: "Услуга", v: serviceText, tone: st.intent === "TECH_SUPPORT" ? "danger" : (!connected && !addrStr ? "muted" : undefined) },
      { k: "Тариф", v: tariffText, tone: tariffText === "—" ? "muted" : undefined },
      { k: "Роутер", v: routerText, tone: routerText === "—" ? "muted" : (st.needs?.router_gigabit === false ? "warn" : undefined) },
      { k: "Контакт", v: contactStr, tone: contactStr === "—" ? "muted" : undefined },
      { k: "Комментарий", v: commentStr, tone: commentStr === "—" ? "muted" : undefined },
    ],
    outcome,
    summary,
    cta,
  };
}

export function buildLiveSnapshot(liveCtx) {
  const {
    connected = false,
    voiceMode = "idle",
    callerId = "",
    elapsedSec = 0,
    health = null,
    messages = [],
    consultState = null,
    ticket = null,
    dropped = false,
    lastCallAnalysis = null,
    callOutcome = null,
  } = liveCtx || {};

  let orbMode = "idle";
  if (!connected && !ticket && !dropped && messages.length === 0) {
    orbMode = "idle";
  } else if (ticket?.ticket_type === "ORDER") {
    orbMode = "success";
  } else if (
    consultState?.intent === "TECH_SUPPORT" ||
    consultState?.intent === "BILLING" ||
    ticket?.ticket_type === "TECH_SUPPORT" ||
    ticket?.ticket_type === "BILLING"
  ) {
    orbMode = "danger";
  } else if (
    dropped ||
    ["UNKNOWN", "PLANNED", "B2B_ONLY"].includes(consultState?.coverage?.status)
  ) {
    orbMode = "calm_warn";
  } else {
    orbMode = "voice";
  }

  const techParts = [];
  if (health?.tts_configured) techParts.push("ElevenLabs");
  if (health?.stt_local_available) techParts.push("GigaAM-v3 ONNX");
  else if (health?.stt_provider === "local" && !health?.stt_error) techParts.push("STT загрузка…");
  if (health?.coverage_public_records > 0) {
    techParts.push(`${Number(health.coverage_public_records).toLocaleString("ru-RU")} домов`);
  }
  techParts.push(health?.llm_configured ? (health.llm_model || "LLM") : "Offline NLU");

  const metaLeft = `${callerId || "Линия SkyNet"} · ${fmtElapsed(elapsedSec)}`;
  const meta = techParts.length ? `${metaLeft} · ${techParts.join(" · ")}` : metaLeft;

  const flags = computeFlags(consultState, ticket, dropped, connected, messages);
  const tariffs = computeTariffs(consultState, ticket);
  const manager = computeManager({ ...liveCtx, callOutcome, lastCallAnalysis }, flags);

  return {
    id: "live",
    headline: computeHeadline({ connected, dropped, ticket, consultState, voiceMode }),
    meta,
    orbMode,
    messages,
    flags,
    tariffs,
    manager,
  };
}
