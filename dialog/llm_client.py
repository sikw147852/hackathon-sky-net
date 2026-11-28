"""OpenAI / xAI Grok compatible turn extractor with deterministic heuristic fallback."""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from contracts.schemas import ConsultState, ExtractedTurn, IntentType
from dialog.prompts import MARINA_SYSTEM_PROMPT, NODE_SYSTEM_HINTS
from geo.spb_resolver import extract_corpus_only_update


def heuristic_extract(user_text: str, state: ConsultState) -> ExtractedTurn:
    """Zero-latency offline NLU fallback for deterministic tests and API-less runs."""
    raw = str(user_text or "").strip()
    low = raw.casefold().replace("ё", "е")
    turn = ExtractedTurn()

    # Intent routing on greeting
    if state.intent == IntentType.UNKNOWN:
        if re.search(r"\b(?:не\s+работает|пропал|упал|нет\s+интернета|мигает|обрыв|техподдержк\w*)\b", low):
            turn.intent = IntentType.TECH_SUPPORT
        elif re.search(r"\b(?:оплат\w*|баланс|обещанн\w*|отложенн\w*|списали|плат[её]ж)\b", low):
            turn.intent = IntentType.BILLING
        elif re.search(r"\b(?:офис|юрлиц\w*|юридическ\w*|компани\w*|бизнес)\b", low):
            turn.intent = IntentType.B2B
        else:
            turn.intent = IntentType.NEW_CONNECTION

    # Corpus-only update ("Переезжаю во второй!", "корпус 2")
    corpus_upd = extract_corpus_only_update(raw)
    has_street_hint = bool(
        re.search(
            r"\b(?:улиц\w*|ул\.?|проспект\w*|пр\.?|бульвар\w*|переулок\w*|шоссе|набережная|"
            r"комендантск\w*|парашютн\w*|садов\w*|невск\w*|ленинск\w*|лиговск\w*|говорова|ветеранов|менделеева)\b",
            low,
        )
    )
    if has_street_hint:
        turn.raw_address = raw
    elif corpus_upd and state.address.street and state.address.house:
        turn.corpus_only = corpus_upd

    if m := re.search(r"\b(?:этаж|эт\.?)\s*(\d{1,2})\b|\b(\d{1,2})\s*(?:этаж|эт\.?)\b", low):
        turn.floor = int(m.group(1) or m.group(2))
    if m := re.search(r"\b(?:кв\.?|квартира|квартиру)\s*(\d{1,4}[а-яa-z]?)\b", low):
        turn.flat = m.group(1)

    # Needs extraction
    if re.search(r"\b(?:вдво[её]м|с\s+муж\w*|с\s+жен\w*|с\s+девушк\w*|с\s+парн\w*|нас\s+двое|2\s+человек)\b", low):
        turn.people_count = 2
    elif m := re.search(r"\b(\d{1,2})\s*(?:человек\w*|жильц\w*|людей)\b", low):
        turn.people_count = int(m.group(1))
    elif re.search(r"\b(?:восемь|8)\s*(?:человек|людей)\b", low):
        turn.people_count = 8

    if re.search(r"\bоднушк\w*|однокомнатн\w*\b", low):
        turn.rooms_count = 1
    elif re.search(r"\bдвушк\w*|двухкомнатн\w*\b", low):
        turn.rooms_count = 2
    elif re.search(r"\bтр[её]шк\w*|тр[её]хкомнатн\w*\b", low):
        turn.rooms_count = 3
    elif m := re.search(r"\b(\d{1,2})\s*(?:комнат\w*|комн)\b", low):
        turn.rooms_count = int(m.group(1))

    if re.search(r"\b(?:созвон\w*|зум|zoom|teams|встреч\w*\s+по\s+видео|видеосвяз\w*|удаленк\w*|из\s+дома)\b", low):
        turn.work_from_home = True
        if re.search(r"\b(?:одновременн\w*|вдво[её]м|оба|параллельн\w*|несколько\s+созвон)\b", low):
            turn.simultaneous_calls = max(2, turn.people_count or 2)
        elif turn.simultaneous_calls is None:
            turn.simultaneous_calls = 1

    if re.search(r"\b(?:игр\w*|4k|4к|торрент\w*|стрим\w*)\b", low):
        turn.gaming_or_4k = True

    if re.search(r"\b(?:телевизор\w*|тв|кино|фильм\w*|каналы)\b", low) and not re.search(r"\bбез\s+тв\b|\bтв\s+не\s+нужн", low):
        turn.needs_tv = True
        if re.search(r"\b(?:смарт|smart)\b", low):
            turn.tv_is_smart = True
        elif re.search(r"\b(?:обычн\w*|старый\s+телевизор|без\s+смарт)\b", low):
            turn.tv_is_smart = False

    if re.search(r"\b(?:белый\s+ip|внешний\s+ip|статический\s+ip)\b", low):
        turn.needs_external_ip = True

    if re.search(r"\b(?:после\s+акции|после\s+промо|когда\s+акция\s+законч\w*|сколько\s+будем\s+платить|потом\s+сколько)\b", low):
        turn.asks_post_promo = True

    if m := re.search(r"(?:до|не\s+дороже|бюджет\s*(?:до)?|максимум)\s*(\d{3,4})\s*(?:руб\w*|₽)?", low):
        turn.budget_post_promo_max_rub = int(m.group(1))

    if m := re.search(r"\bна\s*(\d{1,2})\s*месяц\w*\b", low):
        turn.stay_months = int(m.group(1))

    if re.search(r"\bстарый\s+роутер\b|\bроутер\w*\s+(?:лет\s+)?([4-9]|1\d)\b", low):
        turn.has_own_router = True
        turn.router_gigabit = False
    elif re.search(r"\bроутер\s+нужен\b|\bнужен\s+(?:ваш\s+)?роутер\b|\bнет\s+роутера\b", low):
        turn.has_own_router = False
    elif re.search(r"\bсвой\s+роутер\b|\bроутер\s+уже\s+есть\b", low):
        turn.has_own_router = True

    # Customer explicitly names a tariff
    if re.search(r"\bхочу\s*(?:скайнэт\s*)?100\b|\bтариф\s*(?:на\s*)?100\b", low) and "1000" not in low:
        turn.requested_tariff_id = "hochu_100"
    elif re.search(r"\bхочу\s*(?:скайнэт\s*)?400\b|\bтариф\s*(?:на\s*)?400\b", low):
        turn.requested_tariff_id = "hochu_400"
    elif re.search(r"\bхочу\s*(?:скайнэт\s*)?1000\b|\bгигабит\w*\s+тариф\b", low):
        turn.requested_tariff_id = "hochu_1000"

    if m := re.search(r"(\+7[\d\-\s\(\)]{9,16}|8\d{10})", raw):
        digits = re.sub(r"\D", "", m.group(1))
        if len(digits) == 11:
            turn.phone = "+7" + digits[1:]

    if re.search(r"\b(?:утром|первая\s+половина)\b", low):
        turn.work_time = "10:00–13:00"
    elif re.search(r"\b(?:дн[её]м|после\s+обеда)\b", low):
        turn.work_time = "13:00–17:00"
    elif re.search(r"\b(?:вечером|после\s+работы)\b", low):
        turn.work_time = "17:00–21:00"

    if re.search(r"\b(?:завтра)\b", low):
        turn.work_date = "Завтра"
    elif re.search(r"\b(?:выходн\w*|суббот\w*|воскресен\w*)\b", low):
        turn.work_date = "Выходные"

    if m := re.search(r"\bменя\s+зовут\s+([А-ЯЁ][а-яё]+)(?:\s+([А-ЯЁ][а-яё]+))?", raw):
        turn.first_name = m.group(1)
        if m.group(2):
            turn.last_name = m.group(2)

    if re.search(
        r"\b(?:оформля\w*|оформи\w*|подключа\w*|подключи\w*|передава\w*|передай\w*|остав\w*|"
        r"давайте\s+этот|бер[её]м|подходит|соглас\w*|да,\s+вс[её]\s+верно)\b",
        low,
    ) and "?" not in raw:
        turn.confirm_order = True
    if re.search(r"\b(?:дорого|не\s+подходит|давайте\s+дешевле|другой\s+тариф)\b", low):
        turn.reject_offer = True

    return turn


class OpenAICompatibleExtractor:
    """Async OpenAI / xAI Grok JSON extractor with automatic fallback and offline heuristic."""

    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4.1-mini",
        fallback_api_key: str = "",
        fallback_base_url: str = "",
        fallback_model: str = "",
        timeout: float = 5.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model.strip() or "gpt-4.1-mini"
        self.fallback_api_key = fallback_api_key.strip()
        self.fallback_base_url = fallback_base_url.rstrip("/")
        self.fallback_model = fallback_model.strip()
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def warmup(self) -> None:
        if not self.api_key:
            return
        try:
            client = self._ensure_client()
            await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={"model": self.model, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 4},
                timeout=3.0,
            )
        except Exception:
            pass

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout, trust_env=False)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __call__(
        self,
        user_text: str,
        state: ConsultState,
        recent_turns: list[dict[str, str]],
        *,
        catalog_context: dict[str, Any] | None = None,
    ) -> ExtractedTurn:
        if not self.api_key and not (self.fallback_api_key and self.fallback_base_url and self.fallback_model):
            return heuristic_extract(user_text, state)

        node_hint = NODE_SYSTEM_HINTS.get(state.node, "")
        ctx = {
            "node": state.node.value,
            "address": state.address.model_dump(include={"city", "street", "house", "corpus", "verified", "status"}),
            "needs": state.needs.model_dump(exclude_none=True),
            "catalog_context": catalog_context or {},
        }
        messages = [
            {
                "role": "system",
                "content": (
                    f"{MARINA_SYSTEM_PROMPT}\n"
                    f"Текущий шаг: {node_hint}\n"
                    f"Верни строгий JSON с непустыми полями схемы ExtractedTurn и коротким живым полем reply.\n"
                    f"Контекст: {json.dumps(ctx, ensure_ascii=False)}"
                ),
            },
            *recent_turns[-6:],
            {"role": "user", "content": user_text},
        ]

        client = self._ensure_client()
        endpoints = []
        if self.api_key:
            endpoints.append((self.base_url, self.api_key, self.model))
        if self.fallback_api_key and self.fallback_base_url and self.fallback_model:
            endpoints.append((self.fallback_base_url, self.fallback_api_key, self.fallback_model))

        for base_url, key, model in endpoints:
            try:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": messages,
                        "response_format": {"type": "json_object"},
                        "max_tokens": 220,
                        "temperature": 0.2,
                    },
                )
                if resp.status_code == 200:
                    content = resp.json()["choices"][0]["message"]["content"]
                    parsed = json.loads(content)
                    heur = heuristic_extract(user_text, state)
                    merged = {**heur.model_dump(exclude_none=True), **{k: v for k, v in parsed.items() if v not in (None, "")}}
                    return ExtractedTurn.model_validate(merged)
            except Exception:
                continue

        return heuristic_extract(user_text, state)
