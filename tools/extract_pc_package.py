#!/usr/bin/env python3
"""Read-only full extractor for GKPR (RPKG v1) .pc_package archives.

Extracts resources grouped by 4-byte resource type into OUT_DIR/<TYPE>/<HASH>.<TYPE>,
writes a full manifest.json, and NEVER modifies the source .pc_package.

Usage:
  python3 tools/extract_pc_package.py --pkg <path-to-archive.pc_package> --out <out-dir>
  python3 tools/extract_pc_package.py --types GFXF,GFXI,LOCR,LOCM,UICT,UICB,ERES
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from collections import Counter
from pathlib import Path

DEFAULT_PKG = Path(
    "../Runtime/common/"
    "fullgame_temp.packagedefinition/2A247F1062907D0772723DC39FD64A36.pc_package"
)
DEFAULT_OUT = Path("../../dump_all")


def parse_entries(pkg_path: Path) -> tuple[list[dict], int]:
    file_size = pkg_path.stat().st_size
    with pkg_path.open("rb") as f:
        magic = f.read(4)
        if magic != b"GKPR":
            raise ValueError(f"Unsupported magic {magic!r}, expected b'GKPR'")
        hdr = f.read(0x24)
        count = struct.unpack_from("<I", hdr, 0x18)[0]
        t1_size = struct.unpack_from("<I", hdr, 0x1C)[0]
        meta_size = struct.unpack_from("<I", hdr, 0x20)[0]
        t1 = f.read(t1_size)
        meta = f.read(meta_size)

    offsets = [struct.unpack_from("<QQ", t1, i * 16) for i in range(count)]

    # Compute exact stored size from sorted offsets (last entry ends at EOF)
    entries: list[dict] = []
    pos = 0
    for i in range(count):
        rid, off = offsets[i]
        next_off = offsets[i + 1][1] if i + 1 < count else file_size
        stored_size = next_off - off

        rtype = meta[pos : pos + 4][::-1].decode("ascii", errors="replace")
        dep_sz, num_unknown, sys_mem, vid_mem, gpu_mem = struct.unpack_from("<IIIII", meta, pos + 4)
        pos += 24 + dep_sz

        # Sanitize directory/extension name
        safe_type = "".join(c if c.isalnum() else "_" for c in rtype)
        entries.append(
            {
                "index": i,
                "hash": f"{rid:016X}",
                "type": safe_type,
                "offset": off,
                "size": stored_size,
                "dep_size": dep_sz,
                "sys_mem": sys_mem,
                "vid_mem": vid_mem,
                "gpu_mem": gpu_mem,
            }
        )

    if pos != len(meta):
        print(f"WARNING: metadata cursor 0x{pos:x} != meta_size 0x{len(meta):x}", file=sys.stderr)

    return entries, file_size


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract GKPR .pc_package assets (read-only)")
    parser.add_argument("--pkg", type=Path, default=DEFAULT_PKG, help="Path to .pc_package file")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output directory")
    parser.add_argument(
        "--types",
        type=str,
        default="",
        help="Optional comma-separated list of resource types (e.g. GFXF,LOCR,UICT). Empty = extract ALL.",
    )
    parser.add_argument("--manifest-only", action="store_true", help="Only write manifest.json without extracting files")
    args = parser.parse_args()

    pkg_path: Path = args.pkg
    out_dir: Path = args.out
    type_filter = {t.strip().upper() for t in args.types.split(",") if t.strip()} if args.types else None

    if not pkg_path.is_file():
        print(f"ERROR: package not found: {pkg_path}", file=sys.stderr)
        sys.exit(1)

    t0 = time.time()
    print(f"Parsing header/metadata of {pkg_path.name}...")
    entries, file_size = parse_entries(pkg_path)
    counts = Counter(e["type"] for e in entries)
    print(f"Found {len(entries)} resources across {len(counts)} types (package size: {file_size / (1024**3):.2f} GB)")

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "package": str(pkg_path),
                "package_size": file_size,
                "total_entries": len(entries),
                "type_counts": dict(counts.most_common()),
                "entries": entries,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Wrote manifest: {manifest_path}")

    if args.manifest_only:
        return

    selected = [e for e in entries if (type_filter is None or e["type"].upper() in type_filter)]
    print(f"Extracting {len(selected)} files to {out_dir}...")

    created_dirs: set[Path] = set()
    extracted_bytes = 0
    with pkg_path.open("rb") as src:
        for idx, e in enumerate(selected, 1):
            tdir = out_dir / e["type"]
            if tdir not in created_dirs:
                tdir.mkdir(parents=True, exist_ok=True)
                created_dirs.add(tdir)
            dst_path = tdir / f"{e['hash']}.{e['type']}"
            src.seek(e["offset"])
            remaining = e["size"]
            with dst_path.open("wb") as dst:
                while remaining > 0:
                    chunk = src.read(min(4 * 1024 * 1024, remaining))
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)
            extracted_bytes += e["size"] - remaining

            if idx % 5000 == 0 or idx == len(selected):
                elapsed = time.time() - t0
                pct = (idx / len(selected)) * 100
                print(
                    f"  [{idx}/{len(selected)}] {pct:5.1f}% | "
                    f"{extracted_bytes / (1024**3):.2f} GB | {elapsed:.1f}s"
                )

    print(f"Done in {time.time() - t0:.1f}s! Extracted {len(selected)} files ({extracted_bytes / (1024**3):.2f} GB).")


if __name__ == "__main__":
    main()
