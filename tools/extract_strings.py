#!/usr/bin/env python3
"""Read-only static extractor for archival dev-build binaries.

Extracts ASCII/UTF-16LE strings related to networking, URLs, API paths,
online_* console commands, TLS/SSL/crypto/auth, and scene paths from
selected DLLs/EXEs in BUILD_DIR, without modifying any source files.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BUILD_DIR = Path(__file__).resolve().parents[2]
CATALOG_DIR = Path(__file__).resolve().parents[1] / "catalog"

TARGET_BINARIES = [
    "engine.exe",
    "game.online.dll",
    "game.contracts.dll",
    "game.ui.dll",
    "game.cards.dll",
    "game.intel.dll",
    "game.metrics.dll",
    "system.net.dll",
    "system.connection.dll",
    "runtime.security.dll",
    "runtime.repository.dll",
]

ASCII_RE = re.compile(rb"[\x20-\x7e]{5,}")
UTF16_RE = re.compile(rb"(?:[\x20-\x7e]\x00){5,}")

PATTERNS = {
    "urls": re.compile(r"https?://[^\s\"'<>\\]+|wss?://[^\s\"'<>\\]+", re.I),
    "ips": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"),
    "api_paths": re.compile(
        r"(?:^|[\s\"'(=])(?:/(?:api|v\d+|auth|oauth|token|login|session|profile|user|users|"
        r"contract|contracts|mission|missions|briefing|challenge|challenges|leaderboard|"
        r"unlock|unlockable|inventory|loadout|metric|metrics|telemetry|crash|error|config|"
        r"version|file|files|resource|resources|image|images|media|static|pc_package|"
        r"news|message|messages|menu|tile|tiles|hub|live|online|steam|status|health|ping|"
        r"echo|time|event|events|report|log|logs|save|cloud|sync|reward|score|stats)[a-zA-Z0-9_\-/{}.:?&=%]*)",
        re.I,
    ),
    "online_cvars": re.compile(
        r"\b(?:online_[a-zA-Z0-9_]+|Online[A-Z][a-zA-Z0-9_]+|ForceSteam[a-zA-Z0-9_]+|"
        r"VersionConfig[a-zA-Z0-9_]*|ContractsEnabled)\b"
    ),
    "scenes": re.compile(r"assembly:/[^\s\"'<>\\]+\.(?:entity|packagedefinition|pc_package)", re.I),
    "tls_crypto": re.compile(
        r"\b(?:ssl|tls|cert(?:ificate)?|pin(?:ning)?|hmac|sha\d+|rsa|ecdsa|x509|verify|signature|"
        r"CURLOPT_[A-Z0-9_]+|WINHTTP_[A-Z0-9_]+|SECURITY_FLAG_[A-Z0-9_]+|InternetSetOption|"
        r"WinHttpSetOption|SCHANNEL|OpenSSL|https)\b",
        re.I,
    ),
    "version_config_keys": re.compile(r"ZOnlineVersionConfig|onlineversionconfig", re.I),
    "auth_keywords": re.compile(
        r"\b(?:Authorization|Bearer|Cookie|Set-Cookie|X-[A-Za-z0-9\-]+|SteamTicket|"
        r"GetAuthSessionTicket|auth_token|session_id|SessionId|Token|Ticket)\b"
    ),
}


def extract_all_strings(path: Path) -> list[str]:
    data = path.read_bytes()
    seen: set[str] = set()
    out: list[str] = []
    for m in ASCII_RE.finditer(data):
        s = m.group(0).decode("ascii", errors="ignore")
        if s not in seen:
            seen.add(s)
            out.append(s)
    for m in UTF16_RE.finditer(data):
        s = m.group(0).decode("utf-16le", errors="ignore")
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def main() -> None:
    CATALOG_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, dict[str, list[str]]] = {}
    summary_lines = [
        "# Статическая сводка строк",
        "",
        "Источник: read-only анализ DLL/EXE из `<build-dir>/`.",
        "",
    ]

    for name in TARGET_BINARIES:
        path = BUILD_DIR / name
        if not path.exists():
            continue
        strings = extract_all_strings(path)
        cats: dict[str, list[str]] = {k: [] for k in PATTERNS}
        for s in strings:
            # Skip huge mangled C++ names for noisy categories
            is_mangled = s.startswith("?") and "@@" in s
            for key, pat in PATTERNS.items():
                if key in ("urls", "ips", "api_paths", "scenes", "auth_keywords") and is_mangled:
                    continue
                if pat.search(s):
                    if len(s) <= 300:
                        cats[key].append(s)
        # Deduplicate while preserving order
        cats = {k: sorted(set(v)) for k, v in cats.items() if v}
        report[name] = cats

        summary_lines.append(f"## {name}")
        for key, vals in cats.items():
            summary_lines.append(f"- **{key}**: {len(vals)}")
            for sample in vals[:20]:
                summary_lines.append(f"  - `{sample}`")
            if len(vals) > 20:
                summary_lines.append(f"  - ... (+{len(vals) - 20} more, см. `catalog/strings_report.json`)")
        summary_lines.append("")

    out_json = CATALOG_DIR / "strings_report.json"
    out_md = CATALOG_DIR / "STRINGS_SUMMARY.md"
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    out_md.write_text("\n".join(summary_lines), encoding="utf-8")
    print(f"Wrote {out_json} and {out_md}")


if __name__ == "__main__":
    main()
