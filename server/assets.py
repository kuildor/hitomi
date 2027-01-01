"""Optional first-run extractor for game assets served from static/."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from tools.extract_pc_package import parse_entries

from .config import ASSETS_STATE_LOG, DEFAULT_PKG_PATH, EXTRACT_ASSETS_ENV, LOGS_DIR, STATIC_DIR

REQUIRED_ASSETS: tuple[tuple[str, str, Path], ...] = (
    ("00DC2B2ABEFD1481", "GFXI", STATIC_DIR / "images" / "ui" / "grid_assembled.png"),
)

_TRUE_VALUES = {"1", "true", "yes", "y"}
_FALSE_VALUES = {"0", "false", "no", "n"}


def _load_state() -> dict[str, str]:
    if not ASSETS_STATE_LOG.is_file():
        return {}
    try:
        data = json.loads(ASSETS_STATE_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def _save_state(state: dict[str, str]) -> None:
    tmp_path = ASSETS_STATE_LOG.with_suffix(".json.tmp")
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, ASSETS_STATE_LOG)
    except OSError as exc:
        print(f"[assets] WARNING: could not write {ASSETS_STATE_LOG}: {exc}")


def extract_assets(
    pkg_path: Path,
    assets: tuple[tuple[str, str, Path], ...] = REQUIRED_ASSETS,
) -> list[Path]:
    """Read-only extraction of specific resources by hash/type into target paths."""
    missing = [(h, t, p) for h, t, p in assets if not p.is_file()]
    if not missing:
        return []

    print(f"[assets] Reading index of {pkg_path} (read-only)...")
    entries, _ = parse_entries(pkg_path)
    by_key = {(e["hash"].upper(), e["type"].upper()): e for e in entries}

    extracted: list[Path] = []
    with pkg_path.open("rb") as src:
        for res_hash, res_type, dst_path in missing:
            entry = by_key.get((res_hash.upper(), res_type.upper()))
            if entry is None:
                print(f"[assets] WARNING: {res_hash}.{res_type} not found in archive.")
                continue
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = dst_path.with_suffix(dst_path.suffix + ".tmp")
            src.seek(entry["offset"])
            remaining = entry["size"]
            with tmp_path.open("wb") as dst:
                while remaining > 0:
                    chunk = src.read(min(4 * 1024 * 1024, remaining))
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)
            if remaining != 0:
                tmp_path.unlink(missing_ok=True)
                print(f"[assets] WARNING: truncated read for {res_hash}.{res_type}.")
                continue
            os.replace(tmp_path, dst_path)
            extracted.append(dst_path)
            print(f"[assets] Extracted {dst_path} ({entry['size']} B).")

    return extracted


def _prompt_package_path(initial: Path) -> Path | None:
    if initial.is_file():
        return initial
    print(f"[assets] Default archive not found: {initial}")
    try:
        raw = input("[assets] Path to .pc_package (empty to skip): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not raw:
        return None
    candidate = Path(raw.strip("\"'")).expanduser()
    if not candidate.is_file():
        print(f"[assets] WARNING: file not found: {candidate}")
        return None
    return candidate


def _do_extract(pkg_path: Path, missing: tuple[tuple[str, str, Path], ...]) -> bool:
    if not pkg_path.is_file():
        print(f"[assets] WARNING: archive not found: {pkg_path}; using dark fallback.")
        return False
    try:
        extracted = extract_assets(pkg_path, missing)
    except (OSError, ValueError) as exc:
        print(f"[assets] ERROR extracting from {pkg_path}: {exc}")
        return False
    if extracted:
        _save_state({"choice": "extract", "package": str(pkg_path)})
        return True
    return False


def ensure_assets_on_startup() -> None:
    """Prompt (on first run in a TTY) whether to extract optional static assets."""
    missing = tuple((h, t, p) for h, t, p in REQUIRED_ASSETS if not p.is_file())
    if not missing:
        return

    state = _load_state()
    env_choice = EXTRACT_ASSETS_ENV

    if env_choice in _TRUE_VALUES:
        _do_extract(DEFAULT_PKG_PATH, missing)
        return
    if env_choice in _FALSE_VALUES:
        _save_state({"choice": "skip"})
        print("[assets] Skipping optional asset extraction (HITOMI_EXTRACT_ASSETS=0).")
        return

    if state.get("choice") == "skip":
        return

    if not sys.stdin.isatty():
        print(
            f"[assets] {len(missing)} optional UI asset(s) missing; using fallback. "
            "Set HITOMI_EXTRACT_ASSETS=1 or run interactively to extract."
        )
        return

    print("[assets] It is recommended to extract the following optional UI asset(s):")
    for res_hash, res_type, dst_path in missing:
        rel = dst_path
        try:
            rel = dst_path.relative_to(STATIC_DIR.parent)
        except ValueError:
            pass
        print(f"  - {rel} ({res_hash}.{res_type})")
    print("[assets] Needed for better readability in some menus (read-only extraction).")
    print('[assets] If you prefer the server "as is", you can decline.')

    try:
        answer = input("[assets] Extract now? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\n[assets] Cancelled; continuing with dark fallback.")
        return

    if answer in _TRUE_VALUES:
        pkg_path = _prompt_package_path(DEFAULT_PKG_PATH)
        if pkg_path is None:
            print("[assets] Skipping extraction; continuing with dark fallback.")
            return
        _do_extract(pkg_path, missing)
    else:
        _save_state({"choice": "skip"})
        print(
            "[assets] Skipped. Using dark fallback. "
            "To extract later, delete logs/assets_setup.json or run with HITOMI_EXTRACT_ASSETS=1."
        )
