# Design System — SkyNet AI (Voice Support Workspace)

> **Format:** Open Design (`DESIGN.md`) + `design-craft` / `design-acceptance`  
> **Aesthetic:** Airy translucent Apple Pro surfaces (**Midnight Slate** & **Soft Porcelain**) with a large `244×244px` React Bits Sound Lab–inspired glass silk-wave Orb above a vertically scrollable call transcript, divider-free `Сценарий` flags, proportional semantic `Заливка` tariff fit rows, and a tabular manager handoff card.

---

## 1. Key Design Decisions
1. **Glass Silk-Wave Voice Orb (`244×244px` / `488×488` Retina `<canvas>`):** Pinned centered above the transcript with zero surrounding text badges or borders. Renders 4 layered sinusoidal silk ribbons (`drawSilkRibbon`) with 5 behavioral modes:
   - `voice` — active call (sky/indigo/pearl silk waves)
   - `success` — booking confirmed (teal/sky/mint silk waves)
   - `calm_warn` — drop-off / no coverage / noisy line (violet/slate calm waves)
   - `danger` — urgent human escalation (rose/violet faster energetic waves)
   - `idle` — standby waiting line (low-amplitude slate waves)
2. **Vertically Scrollable Transcript (`232px` height):** Full multi-turn conversation scrolls naturally up and down with a vertical fade mask (`mask-image`). Agent turns use open left hairline phrasing (`.msg-row.agent .msg-bubble`), client turns sit in soft sky-tinted right pills (`--bubble-client-bg`), and tense escalation turns switch to `--danger-bg`.
3. **Typography & Visual Softness (`--type-alpha: 0.80`):** Locked standard system SF typography (`--font-display`, `--font-body`, `--font-mono`) with softened 80% ink alpha (`--fg-strong`, `--fg`, `--fg-muted`) across both themes.
4. **Minimalist `Сценарий` Flag List (Zero Dividers, Zero Overlays):** 5 fixed qualification steps separated purely by spacing (`4px` gap), clean status glyphs (`✓`, `●`, `1..5`, `×`, `!`), subtle row background tint only for `active` (`--surface-tint`), `stopped` (`--warn-bg`), and `escalated` (`--danger-bg`), plus concise right-aligned outcome notes.
5. **Semantic Proportional `Тариф` Fill (`Заливка`):** Proportional horizontal background fill inside each tariff row (emerald `rgba(16, 185, 129, 0.19)`, amber `rgba(245, 158, 11, 0.18)`, coral-red `rgba(239, 68, 68, 0.16)`) mapped to width (`92% / 78% / 54% / 34% / 20%` for `bars: 5..1`) with right-aligned semantic verdicts (`Идеально`, `Подходит`, `Средне`, `Слабее`, `Лишнее`) and **no bottom progress bars**.
6. **Tabular `Карточка менеджера` & Clean Fullscreen Mode (`#cleanModeBtn`):** Left key-value table (`Адрес`, `Услуга`, `Тариф`, `Роутер`, `Контакт`, `Комментарий`), right call summary + monochrome Apple Pro CTA (`#primaryActionBtn`, crimson `#c92a2a`/`#be123c` only on `danger` escalation) + copy button. Floating bottom-right eye toggle hides top tabs and scenario switcher (`?clean=1` or key `H`).
