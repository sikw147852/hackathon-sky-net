"""Download and validate SkyNet public apartment address registry (skynet.ru/data/addresses.json)."""
from __future__ import annotations

import argparse
import collections
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

import httpx

SKYNET_ADDRESSES_URL = "https://skynet.ru/data/addresses.json"
DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "runtime" / "skynet_addresses.json"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def validate_skynet_addresses_payload(data: Any) -> tuple[list[str], list[list[dict[str, Any]]]]:
    if not isinstance(data, dict):
        raise ValueError("Expected top-level JSON object")
    raw_streets = data.get("streets")
    step = data.get("streets_max_length")
    homes_lists = data.get("homes")
    if not isinstance(raw_streets, str) or not isinstance(step, int) or step <= 0:
        raise ValueError("Missing or invalid 'streets' / 'streets_max_length'")
    if not isinstance(homes_lists, list):
        raise ValueError("Missing or invalid 'homes' list")
    if len(raw_streets) != step * len(homes_lists):
        raise ValueError(
            f"Length mismatch: len(streets)={len(raw_streets)} != {step} * {len(homes_lists)}"
        )
    streets = [raw_streets[i * step : (i + 1) * step].strip() for i in range(len(homes_lists))]
    return streets, homes_lists


def _download_via_httpx(url: str, timeout: float) -> bytes:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Encoding": "gzip, deflate",
    }
    with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=True) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.content


def _download_via_curl(url: str, timeout: float) -> bytes:
    proc = subprocess.run(
        [
            "curl",
            "-fsSL",
            "--compressed",
            "--connect-timeout",
            str(min(10, int(timeout))),
            "--max-time",
            str(int(timeout)),
            "-A",
            USER_AGENT,
            url,
        ],
        capture_output=True,
        check=True,
    )
    return proc.stdout


def download_skynet_addresses(url: str = SKYNET_ADDRESSES_URL, *, timeout: float = 20.0, attempts: int = 4) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        for method_name, fn in (("httpx", _download_via_httpx), ("curl", _download_via_curl)):
            try:
                raw_bytes = fn(url, timeout)
                data = json.loads(raw_bytes.decode("utf-8"))
                validate_skynet_addresses_payload(data)
                return data
            except Exception as exc:
                last_err = exc
                print(f"[attempt {attempt}/{attempts} via {method_name}] failed: {exc}", file=sys.stderr)
        if attempt < attempts:
            time.sleep(min(6, attempt * 2))
    raise RuntimeError(f"Could not download {url}: {last_err}")


def print_stats(data: dict[str, Any]) -> None:
    streets, homes_lists = validate_skynet_addresses_payload(data)
    combos: collections.Counter[tuple[Any, Any, Any, Any]] = collections.Counter()
    status_cnt: collections.Counter[Any] = collections.Counter()
    total_homes = 0
    for hlist in homes_lists:
        for h in hlist:
            total_homes += 1
            status_cnt[h.get("s")] += 1
            combos[(h.get("s"), h.get("ir"), h.get("ipa"), h.get("iro"))] += 1

    print(f"Streets: {len(streets)} | Homes: {total_homes}")
    print(f"Status 's' distribution: {dict(status_cnt)}")
    print(f"Top (s, ir, ipa, iro) combos: {combos.most_common(10)}")

    for q in ("комендант", "парашютн", "менделеева", "невск", "садовая"):
        found = [(st, hl) for st, hl in zip(streets, homes_lists) if q in st.casefold()]
        if found:
            st, hl = found[0]
            sample = [h for h in hl if str(h.get("t", "")).startswith(("17", "18", "24", "100", "129"))][:6]
            print(f"Sample '{st}' (total={len(hl)}): {sample or hl[:4]}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync SkyNet public addresses.json into local runtime cache.")
    default_out = Path(os.environ.get("SKYNET_ADDRESSES_PATH") or DEFAULT_OUTPUT_PATH)
    parser.add_argument("--url", default=SKYNET_ADDRESSES_URL)
    parser.add_argument("--output", type=Path, default=default_out)
    parser.add_argument("--timeout", type=float, default=18.0)
    parser.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args()

    try:
        data = download_skynet_addresses(args.url, timeout=args.timeout, attempts=args.attempts)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print(
            "Hint: skynet.ru may block foreign VPN IPs; disable VPN or run from a Russian IP and retry.",
            file=sys.stderr,
        )
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = args.output.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(args.output)
    print(f"Saved {args.output} ({args.output.stat().st_size:,} bytes)")
    print_stats(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
