"""Playwright real-app capture pipeline for Clodex x SkyNet Signal promo video."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import time
from typing import Any

import httpx
from playwright.sync_api import Page, sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = Path(__file__).resolve().parent / "public" / "captures"
CHROME_PATH = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
BASE_URL = "http://127.0.0.1:8000"
VIEWPORT = {"width": 1440, "height": 900}
SCALE = 2

CAPTURE_CSS = """
.prev-ui-link { display: none !important; }
#transcriptFeed { scroll-behavior: auto !important; }
* { -webkit-font-smoothing: antialiased !important; }
"""


def assert_server_healthy() -> dict[str, Any]:
    r = httpx.get(f"{BASE_URL}/health", timeout=5.0, trust_env=False)
    r.raise_for_status()
    data = r.json()
    if data.get("status") != "ok":
        raise RuntimeError(f"Unexpected /health status: {data}")
    return data


def inject_capture_css(page: Page) -> None:
    page.add_style_tag(content=CAPTURE_CSS)


def scroll_feed_bottom(page: Page) -> None:
    page.evaluate(
        """() => {
            const feed = document.getElementById('transcriptFeed');
            if (feed) feed.scrollTop = feed.scrollHeight;
        }"""
    )


def get_messages(page: Page) -> list[dict[str, str]]:
    return page.evaluate(
        """() => {
            const rows = Array.from(document.querySelectorAll('#transcriptFeed > *'));
            return rows.map((el) => {
                if (el.classList.contains('system-line')) {
                    return { who: 'system', text: (el.textContent || '').trim() };
                }
                const who = el.classList.contains('agent') ? 'agent' : 'client';
                const bubble = el.querySelector('.msg-bubble');
                return { who, text: (bubble ? bubble.textContent : el.textContent || '').trim() };
            });
        }"""
    )


def get_agent_messages(page: Page) -> list[str]:
    return [m["text"] for m in get_messages(page) if m["who"] == "agent" and m["text"]]


def get_full_ui_text(page: Page) -> str:
    return page.evaluate(
        """() => {
            const parts = [
                document.getElementById('transcriptFeed')?.innerText || '',
                document.getElementById('managerStatus')?.innerText || '',
                document.getElementById('managerTable')?.innerText || '',
                document.getElementById('aiDiagnosisText')?.innerText || '',
            ];
            return parts.join('\\n');
        }"""
    )


def extract_ticket_id(text: str, prefix: str) -> str | None:
    m = re.search(rf"\b({re.escape(prefix)}-\d{{4}}-\d+)\b", text)
    return m.group(1) if m else None


def get_boxes(page: Page, selectors: dict[str, str]) -> dict[str, dict[str, float]]:
    return page.evaluate(
        """(sels) => {
            const out = {};
            for (const [key, sel] of Object.entries(sels)) {
                const el = document.querySelector(sel);
                if (!el) continue;
                const r = el.getBoundingClientRect();
                out[key] = {
                    x: Math.round((r.left + window.scrollX) * 100) / 100,
                    y: Math.round((r.top + window.scrollY) * 100) / 100,
                    w: Math.round(r.width * 100) / 100,
                    h: Math.round(r.height * 100) / 100,
                };
            }
            out._document = {
                x: 0,
                y: 0,
                w: document.documentElement.scrollWidth,
                h: document.documentElement.scrollHeight,
            };
            return out;
        }""",
        selectors,
    )


def wait_for_new_agent_reply(page: Page, prev_count: int, timeout_s: float = 35.0) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        agents = get_agent_messages(page)
        if len(agents) > prev_count:
            # Allow browser TTS audio playback to start (.is-speaking) and finish (.is-listening/.is-ended/.is-idle)
            page.wait_for_timeout(450)
            page.wait_for_function(
                """() => {
                    const dot = document.getElementById('voiceStatusDot');
                    if (!dot) return true;
                    return (
                        dot.classList.contains('is-listening') ||
                        dot.classList.contains('is-ended') ||
                        dot.classList.contains('is-idle')
                    );
                }""",
                timeout=30000,
            )
            # Wait briefly for server-side _on_utterance_complete + state_update + CSS bar/flag animations
            page.wait_for_timeout(800)
            scroll_feed_bottom(page)
            page.wait_for_timeout(120)
            agents = get_agent_messages(page)
            return agents[-1]
        page.wait_for_timeout(100)
    raise TimeoutError(f"Timed out waiting for agent reply > {prev_count}")


def send_user_turn(page: Page, text: str, user_shot: Path, agent_shot: Path) -> tuple[str, str]:
    prev_agent_count = len(get_agent_messages(page))
    page.fill("#liveTurnInput", text)
    page.click("#btnLiveSend")
    # Capture shortly after client bubble renders
    page.wait_for_timeout(320)
    scroll_feed_bottom(page)
    page.wait_for_timeout(80)
    page.screenshot(path=str(user_shot), full_page=True)

    reply_text = wait_for_new_agent_reply(page, prev_agent_count, timeout_s=28.0)
    page.screenshot(path=str(agent_shot), full_page=True)
    return text, reply_text


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    health = assert_server_healthy()
    print(f"[capture] Server OK: model={health.get('llm_model')}, voice={health.get('voice_id')}, addresses={health.get('coverage_public_records')}")

    launch_kwargs: dict[str, Any] = {
        "headless": True,
        "args": [
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
            "--mute-audio",
        ],
    }
    if CHROME_PATH.is_file():
        launch_kwargs["executable_path"] = str(CHROME_PATH)

    manifest: dict[str, Any] = {
        "viewport": VIEWPORT,
        "deviceScaleFactor": SCALE,
        "health": health,
        "act1": {"turns": [], "ticket_id": None, "boxes": {}},
        "act2": {"turns": [], "ticket_id": None, "boxes": {}},
        "act3": {"boxes": {}, "fullHeight": 0},
    }

    selectors = {
        "voiceCard": "#voiceCard",
        "orbCanvas": "#orbCanvas",
        "btnLiveCall": "#btnLiveCall",
        "transcriptFeed": "#transcriptFeed",
        "scenarioFlags": "[data-od-id='scenario-flags']",
        "tariffMatch": "[data-od-id='tariff-match']",
        "managerCard": "[data-od-id='manager-card']",
        "managerOutcome": "#aiDiagnosisText",
        "analyticsPulse": "#analyticsPulseStrip",
        "btnOpenAnalytics": "#btnOpenAnalytics",
    }

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kwargs)
        context = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=SCALE,
            permissions=["microphone"],
        )
        page = context.new_page()

        # ─────────────────────────────────────────────────────────────
        # ACT 1: Consultative 5-Step Flow -> Real SKY-... Ticket
        # ─────────────────────────────────────────────────────────────
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        inject_capture_css(page)
        page.wait_for_timeout(500)

        idle_boxes = get_boxes(page, selectors)
        manifest["act1"]["idle_boxes"] = idle_boxes
        page.screenshot(path=str(OUT_DIR / "s1_idle.png"), full_page=True)
        print("[capture] Captured s1_idle.png")

        # Start live call
        page.click("#btnLiveCall")
        greeting = wait_for_new_agent_reply(page, 0, timeout_s=20.0)
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT_DIR / "s1_greeting.png"), full_page=True)
        manifest["act1"]["active_boxes"] = get_boxes(page, selectors)
        manifest["act1"]["turns"].append({
            "id": "s1_greeting",
            "who": "agent",
            "text": greeting,
            "image": "captures/s1_greeting.png",
        })
        print(f"[capture] Greeting: {greeting}")

        act1_base_turns = [
            "Привет! Хочу подключить домашний интернет.",
            "Комендантский проспект, 32, корпус 1.",
            "Вдвоём с женой на удалёнке, постоянные созвоны, и вечером смотрим фильмы в 4K.",
            "Старенький роутер не потянет — добавляйте ваш гигабитный роутер за 3500 рублей, оформляем!",
        ]

        turn_idx = 0
        for u_text in act1_base_turns:
            turn_idx += 1
            u_img = OUT_DIR / f"s1_u{turn_idx}.png"
            a_img = OUT_DIR / f"s1_a{turn_idx}.png"
            _, reply = send_user_turn(page, u_text, u_img, a_img)
            manifest["act1"]["turns"].append({
                "id": f"s1_u{turn_idx}",
                "who": "client",
                "text": u_text,
                "image": f"captures/s1_u{turn_idx}.png",
            })
            manifest["act1"]["turns"].append({
                "id": f"s1_a{turn_idx}",
                "who": "agent",
                "text": reply,
                "image": f"captures/s1_a{turn_idx}.png",
            })
            print(f"[capture] Act1 Turn {turn_idx} Marina: {reply}")

        # If Marina asks to confirm router/offer before asking contacts, confirm briefly
        last_reply_low = manifest["act1"]["turns"][-1]["text"].casefold()
        asks_contacts = any(k in last_reply_low for k in ("имя", "этаж", "квартир", "телефон", "время"))
        if not asks_contacts:
            turn_idx += 1
            c_text = "Да, добавляйте роутер, оформляем заявку!"
            _, reply_c = send_user_turn(
                page, c_text, OUT_DIR / f"s1_u{turn_idx}.png", OUT_DIR / f"s1_a{turn_idx}.png"
            )
            manifest["act1"]["turns"].append({
                "id": f"s1_u{turn_idx}",
                "who": "client",
                "text": c_text,
                "image": f"captures/s1_u{turn_idx}.png",
            })
            manifest["act1"]["turns"].append({
                "id": f"s1_a{turn_idx}",
                "who": "agent",
                "text": reply_c,
                "image": f"captures/s1_a{turn_idx}.png",
            })
            print(f"[capture] Act1 Turn {turn_idx} Marina: {reply_c}")

        # Provide concrete contact & time slot (16:00 tomorrow)
        turn_idx += 1
        contacts_text = "Ростислав Курский, четвёртый этаж, сто шестьдесят первая квартира, плюс семь 921 482 19 04, завтра в 16:00 удобно."
        _, reply_contacts = send_user_turn(
            page, contacts_text, OUT_DIR / f"s1_u{turn_idx}.png", OUT_DIR / f"s1_a{turn_idx}.png"
        )
        manifest["act1"]["turns"].append({
            "id": f"s1_u{turn_idx}",
            "who": "client",
            "text": contacts_text,
            "image": f"captures/s1_u{turn_idx}.png",
        })
        manifest["act1"]["turns"].append({
            "id": f"s1_a{turn_idx}",
            "who": "agent",
            "text": reply_contacts,
            "image": f"captures/s1_a{turn_idx}.png",
        })
        print(f"[capture] Act1 Turn {turn_idx} Marina: {reply_contacts}")

        # Check if SKY- ticket was created; if not, send one confirmation turn
        ui_text = get_full_ui_text(page)
        sky_id = extract_ticket_id(ui_text, "SKY")
        if not sky_id:
            turn_idx += 1
            confirm_text = "Да, всё верно, подтверждаю заявку!"
            _, reply6 = send_user_turn(
                page, confirm_text, OUT_DIR / f"s1_u{turn_idx}.png", OUT_DIR / f"s1_a{turn_idx}.png"
            )
            manifest["act1"]["turns"].append({
                "id": f"s1_u{turn_idx}",
                "who": "client",
                "text": confirm_text,
                "image": f"captures/s1_u{turn_idx}.png",
            })
            manifest["act1"]["turns"].append({
                "id": f"s1_a{turn_idx}",
                "who": "agent",
                "text": reply6,
                "image": f"captures/s1_a{turn_idx}.png",
            })
            print(f"[capture] Act1 Turn {turn_idx} Marina: {reply6}")

        # Wait briefly for audit_report & call_outcome events to land
        page.wait_for_timeout(1200)
        scroll_feed_bottom(page)
        page.screenshot(path=str(OUT_DIR / "s1_final.png"), full_page=True)
        manifest["act1"]["final_boxes"] = get_boxes(page, selectors)
        sky_id = extract_ticket_id(get_full_ui_text(page), "SKY")
        if not sky_id:
            raise RuntimeError(f"Expected SKY-... ticket after Act 1, got UI text:\n{get_full_ui_text(page)}")
        manifest["act1"]["ticket_id"] = sky_id
        print(f"[capture] Act 1 Ticket confirmed: {sky_id}")

        # End call cleanly before starting Act 2
        if page.locator("#btnLiveHangup").is_visible():
            page.click("#btnLiveHangup")
            page.wait_for_timeout(500)

        # ─────────────────────────────────────────────────────────────
        # ACT 2: Address Change Safety -> Real CHK-... Ticket
        # ─────────────────────────────────────────────────────────────
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        inject_capture_css(page)
        page.wait_for_timeout(400)
        page.click("#btnLiveCall")
        s2_greet = wait_for_new_agent_reply(page, 0, timeout_s=20.0)
        print(f"[capture] Act 2 Greeting: {s2_greet}")

        _, s2_a1 = send_user_turn(
            page,
            "Хочу подключить интернет на Парашютную улицу, дом 18, корпус 1, работаем из дома вдвоём.",
            OUT_DIR / "s2_u1.png",
            OUT_DIR / "s2_ready.png",
        )
        print(f"[capture] Act 2 ready: {s2_a1}")

        u2_corps = "Ой, секунду, это я сейчас тут живу. Переезжаю во второй корпус!"
        _, s2_a2 = send_user_turn(
            page,
            u2_corps,
            OUT_DIR / "s2_u2_corps.png",
            OUT_DIR / "s2_a2_reset.png",
        )
        print(f"[capture] Act 2 reset: {s2_a2}")
        mgr_text = page.locator("#managerTable").inner_text()
        if "корп. 2" not in mgr_text and "UNKNOWN" not in mgr_text:
            raise RuntimeError(f"Expected address reset to корп. 2 / UNKNOWN, got ManagerCard:\n{mgr_text}")

        u2_confirm = "Да, оформите проверку адреса, меня зовут Ростислав, телефон плюс семь 921 482 19 04."
        _, s2_a3 = send_user_turn(
            page,
            u2_confirm,
            OUT_DIR / "s2_u3.png",
            OUT_DIR / "s2_a3_chk.png",
        )
        print(f"[capture] Act 2 CHK reply: {s2_a3}")

        chk_id = extract_ticket_id(get_full_ui_text(page), "CHK")
        if not chk_id:
            # Do NOT repeat address/corpus words so offer_confirmable stays True
            _, s2_a4 = send_user_turn(
                page,
                "Да, оформляйте заявку на проверку!",
                OUT_DIR / "s2_u4.png",
                OUT_DIR / "s2_a4_chk.png",
            )
            print(f"[capture] Act 2 CHK reply 4: {s2_a4}")
            s2_final_reply = s2_a4
            s2_final_img = "captures/s2_a4_chk.png"
        else:
            s2_final_reply = s2_a3
            s2_final_img = "captures/s2_a3_chk.png"

        chk_id = extract_ticket_id(get_full_ui_text(page), "CHK")
        if not chk_id:
            _, s2_a5 = send_user_turn(
                page,
                "Да, подтверждаю!",
                OUT_DIR / "s2_u5.png",
                OUT_DIR / "s2_a5_chk.png",
            )
            print(f"[capture] Act 2 CHK reply 5: {s2_a5}")
            s2_final_reply = s2_a5
            s2_final_img = "captures/s2_a5_chk.png"

        page.wait_for_timeout(1000)
        scroll_feed_bottom(page)
        page.screenshot(path=str(OUT_DIR / "s2_final.png"), full_page=True)
        chk_id = extract_ticket_id(get_full_ui_text(page), "CHK")
        if not chk_id:
            raise RuntimeError(f"Expected CHK-... ticket after Act 2, got UI text:\n{get_full_ui_text(page)}")
        manifest["act2"]["ticket_id"] = chk_id
        manifest["act2"]["boxes"] = get_boxes(page, selectors)
        manifest["act2"]["turns"] = [
            {"id": "s2_ready", "who": "agent", "text": s2_a1, "image": "captures/s2_ready.png"},
            {"id": "s2_u2_corps", "who": "client", "text": u2_corps, "image": "captures/s2_u2_corps.png"},
            {"id": "s2_a2_reset", "who": "agent", "text": s2_a2, "image": "captures/s2_a2_reset.png"},
            {"id": "s2_a3_chk", "who": "agent", "text": s2_final_reply, "image": "captures/s2_final.png", "raw_image": s2_final_img},
        ]
        print(f"[capture] Act 2 Ticket confirmed: {chk_id}")

        if page.locator("#btnLiveHangup").is_visible():
            page.click("#btnLiveHangup")
            page.wait_for_timeout(400)

        # ─────────────────────────────────────────────────────────────
        # ACT 3: 6-Block Product Analytics Dashboard
        # ─────────────────────────────────────────────────────────────
        page.click("#btnOpenAnalytics")
        page.wait_for_selector("#analyticsView:not(.is-hidden)", timeout=10000)
        page.wait_for_timeout(900)

        demo_count_text = (page.locator("#anCountDemo").text_content() or "").strip()
        demo_count_num = int(re.sub(r"\D+", "", demo_count_text) or "0")
        if demo_count_num < 30:
            print(f"[capture] Seeding 36 demo calls for analytics (current demo={demo_count_num})...")
            page.click("#btnAnSeedDemo")
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                txt = (page.locator("#anCountDemo").text_content() or "").strip()
                n = int(re.sub(r"\D+", "", txt) or "0")
                if n >= 30 and page.locator("#anKpiRow .an-kpi-card").count() >= 5:
                    break
                page.wait_for_timeout(300)
            page.wait_for_timeout(1200)

        page.wait_for_selector("#anKpiRow .an-kpi-card", timeout=10000)
        page.wait_for_timeout(700)
        page.screenshot(path=str(OUT_DIR / "s3_analytics_top.png"), full_page=False)
        page.screenshot(path=str(OUT_DIR / "s3_analytics_full.png"), full_page=True)

        an_boxes = get_boxes(
            page,
            {
                "anHeader": ".an-header",
                "anKpiRow": "#anKpiRow",
                "anBentoGrid": "#anBentoGrid",
            },
        )
        manifest["act3"]["boxes"] = an_boxes
        manifest["act3"]["fullHeight"] = an_boxes.get("_document", {}).get("h", 1400)
        print(f"[capture] Act 3 Analytics captured (fullHeight={manifest['act3']['fullHeight']})")

        browser.close()

    manifest_path = OUT_DIR / "capture_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[capture] Saved manifest to {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
