"""Download public Pipecat Smart Turn v3 CPU ONNX model from Hugging Face without API keys."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_REPO = "pipecat-ai/smart-turn-v3"
DEFAULT_FILENAME = "smart-turn-v3.2-cpu.onnx"
DEFAULT_OUTPUT = ROOT / "models" / "smart-turn" / DEFAULT_FILENAME


def download_model(
    output_path: Path = DEFAULT_OUTPUT,
    *,
    repo: str = DEFAULT_REPO,
    filename: str = DEFAULT_FILENAME,
    force: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> Path:
    """Download public Smart Turn ONNX weights atomically to output_path without requiring tokens."""
    dest = Path(output_path)
    if dest.is_file() and dest.stat().st_size > 0 and not force:
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{repo.strip('/')}/resolve/main/{filename.lstrip('/')}"
    tmp_path = dest.with_suffix(dest.suffix + ".part")

    try:
        with httpx.Client(follow_redirects=True, timeout=120.0, trust_env=False, transport=transport) as client:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                written = 0
                with tmp_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if chunk:
                            fh.write(chunk)
                            written += len(chunk)
        if written < 1024:
            raise RuntimeError(f"Downloaded file too small ({written} bytes) from {url}")
        os.replace(tmp_path, dest)
        return dest
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Download Pipecat Smart Turn v3 ONNX model (public HF, no keys).")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Target ONNX path.")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="Hugging Face model repo.")
    parser.add_argument("--filename", default=DEFAULT_FILENAME, help="ONNX file inside repo.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing model file.")
    parser.add_argument("--verify", action="store_true", help="Load and run ONNX warmup after download.")
    args = parser.parse_args()

    out = download_model(
        args.output,
        repo=args.repo,
        filename=args.filename,
        force=args.force,
    )
    size_mb = out.stat().st_size / (1024 * 1024)
    print(f"Smart Turn model ready: {out} ({size_mb:.2f} MB)")

    if args.verify:
        from voice_core.smart_turn import SmartTurnV3Detector

        det = SmartTurnV3Detector(out, enabled=True)
        warm_ms = det.warmup()
        print(f"Smart Turn mode={det.mode}, warmup_ms={warm_ms}")
        if not det.available:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
