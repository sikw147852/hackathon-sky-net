# Отчёт об изменениях: хостинг в Хельсинки и подготовка GitHub к релизу (2026-11-29)

- **Автор:** Ростик (`feat/night-integration`)
- **Задача:** временно остановить фоновые сервисы AutoBuy на VPS в Хельсинки (без удаления/изменения кода), развернуть веб-прототип Clodex × SkyNet Signal по прямому HTTPS без VPN и подготовить ветку `main` в GitHub (сохранив приватность репозитория до отдельной команды).

## 1. Обратимая пауза AutoBuy (без изменения файлов)
- Остановлены и отключены из автозапуска (`systemctl disable --now`) 6 юнитов: `autobuy-core.service`, `autobuy-employee.service`, `autobuy-employee-tunnel.service`, `autobuy-voice.service`, `autobuy-xvfb.service`, `autobuy-voice-retention.timer`, а также остановлены `autobuy-novnc.service`, `autobuy-vnc.service`, `autobuy-voice-retention.service`.
- Файлы в `/opt/autobuy-*`, `/etc/autobuy-*`, `/var/lib/autobuy-*`, юниты `/etc/systemd/system/autobuy-*` и `wg-quick@wg0.service` не изменялись и не удалялись.
- Создан скрипт восстановления `/root/RESTORE_AUTOBUY.sh` (`chmod 700`), который останавливает `skynet-demo.service` и включает обратно все 6 юнитов AutoBuy.

## 2. Деплой SkyNet Demo и прямой HTTPS без VPN
- **Окружение:** выделенный системный пользователь `skynet-demo`, директория `/opt/skynet-demo` (`repo/`, `.venv/` на Python 3.12, `data/runtime/skynet_addresses.json` с 27 580 адресами, `models/smart-turn/smart-turn-v3.2-cpu.onnx`, кэш `GigaAM-v3` + `Silero VAD`), секреты изолированы в `/etc/skynet-demo/app.env` (`640 root:skynet-demo`).
- **Сеть без прокси и VPN:** сервер в Хельсинки (`89.125.81.58`, FI) подключается напрямую к `api.openai.com` (~15 мс TCP), `api.elevenlabs.io` (~23 мс TCP) и `skynet.ru` (~39 мс TCP); прокси-переменные исключены, в коде используется `trust_env=False` + HTTP/2.
- **Systemd и HTTPS:** настроен `skynet-demo.service` (`uvicorn app.server:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers`) и reverse proxy `Caddy` с автоматическим TLS-сертификатом Let's Encrypt для `https://skynet.89-125-81-58.sslip.io` (порты `80/tcp` и `443/tcp` открыты в UFW; `http://89.125.81.58` редиректит на HTTPS для работы микрофона и `wss://`).

## 3. Проверки и готовность GitHub
- **Живой сервер (`https://skynet.89-125-81-58.sslip.io`):**
  - `GET /health`: `status=ok`, `tts_configured=true`, `llm_configured=true`, `stt_local_available=true`, `smart_turn_mode=onnx`, `coverage_public_records=27580`.
  - `GET /`: HTTP/2 200; `GET /api/analytics/summary`: 200.
  - `POST /api/chat/start` + `POST /api/chat/turn`: подбор `hochu_400`, `hochu_1000` (2705.9 мс).
  - `WSS /ws/voice/deploy-smoke`: рукопожатие 581.1 мс, получены `ready`, `agent_reply`, `state_update`, `call_outcome`, `audio_bytes:640`.
  - Память VPS: занято ~1.4 ГБ из 3.8 ГБ (процесс `skynet-demo` ~704 МБ), свободно ~2.4 ГБ.
- **Аудит секретов Git (`git log --all`):** реальных API-ключей, `.env` или runtime-данных в истории коммитов нет; репозиторий остаётся `PRIVATE` до ручного переключения перед публикацией.
