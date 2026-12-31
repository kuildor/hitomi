#!/usr/bin/env python3
"""Optional local patcher to replace the HUD Session ID debug text in game.ui.dll.

Usage:
    python3 tools/patch_hud_banner.py --dll ../game.ui.dll --apply
    python3 tools/patch_hud_banner.py --dll ../game.ui.dll --text "example.com" --apply
    python3 tools/patch_hud_banner.py --dll ../game.ui.dll --revert
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import struct
import sys
from pathlib import Path

DEFAULT_TEXT = "github.com/kuildor/hitomi"
CODE_VA = 0x1800529FE
CODE_END_VA = 0x180052A49
CODE_LEN = CODE_END_VA - CODE_VA  # 0x4b (75 bytes)
MAX_TEXT_LEN = 47  # fits in 0x39-byte .rdata tail slack starting at 16B-aligned offset

EXPECTED_ORIG_CODE = bytes.fromhex(
    "488d051b9f1300"
    "c74424200c000080"
    "488d542440"
    "4889442428"
    "488b01"
    "ff9090000000"
    "488d542420"
    "488d4c2430"
    "4c8bc0"
    "ff1505261d00"
    "488d4c2420"
    "ff15d2271d00"
    "488d4c2440"
    "ff15c7271d00"
)
assert len(EXPECTED_ORIG_CODE) == CODE_LEN


def _parse_pe(data: bytes) -> tuple[int, list[tuple[str, int, int, int, int, int]]]:
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, e_lfanew + 6)[0]
    opthdr_sz = struct.unpack_from("<H", data, e_lfanew + 20)[0]
    imgbase = struct.unpack_from("<Q", data, e_lfanew + 24 + 24)[0]
    sec_off = e_lfanew + 24 + opthdr_sz
    secs = []
    for i in range(nsec):
        hdr_pos = sec_off + i * 40
        name = data[hdr_pos : hdr_pos + 8].rstrip(b"\x00").decode("latin1")
        vsz, va, rsz, rptr = struct.unpack_from("<IIII", data, hdr_pos + 8)
        secs.append((name, hdr_pos, vsz, va, rsz, rptr))
    return imgbase, secs


def _va_to_file_offset(imgbase: int, secs: list[tuple[str, int, int, int, int, int]], va_addr: int) -> int:
    rva = va_addr - imgbase
    for _, _, _, va, rsz, rptr in secs:
        if va <= rva < va + rsz:
            return rptr + (rva - va)
    raise ValueError(f"VA {hex(va_addr)} not found in any section")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apply_patch(dll_path: Path, backup_path: Path, text: str) -> None:
    encoded = text.encode("ascii")
    if not encoded or len(encoded) > MAX_TEXT_LEN:
        raise ValueError(f"Text must be 1..{MAX_TEXT_LEN} ASCII bytes, got {len(encoded)}")

    if not backup_path.exists():
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dll_path, backup_path)
        print(f"[backup] saved original to {backup_path}")
    else:
        print(f"[backup] using existing {backup_path}")

    raw = bytearray(backup_path.read_bytes())
    imgbase, secs = _parse_pe(raw)
    code_fo = _va_to_file_offset(imgbase, secs, CODE_VA)
    actual_code = bytes(raw[code_fo : code_fo + CODE_LEN])
    if actual_code != EXPECTED_ORIG_CODE:
        raise RuntimeError(
            f"Unexpected bytes at {hex(CODE_VA)} (file {hex(code_fo)}); refusing to patch"
        )

    rdata = next((s for s in secs if s[0] == ".rdata"), None)
    if rdata is None:
        raise RuntimeError(".rdata section not found")
    _, rdata_hdr, rdata_vsz, rdata_va, rdata_rsz, rdata_rptr = rdata

    str_rva_off = (rdata_vsz + 15) & ~15
    needed = len(encoded) + 1
    if str_rva_off + needed > rdata_rsz:
        raise RuntimeError(
            f"Not enough .rdata tail slack: need {needed}B at +{hex(str_rva_off)}, max {hex(rdata_rsz)}"
        )

    str_fo = rdata_rptr + str_rva_off
    str_va = imgbase + rdata_va + str_rva_off
    if any(b != 0 for b in raw[str_fo : str_fo + needed]):
        raise RuntimeError(f".rdata tail slack at file {hex(str_fo)} is not zero-filled")

    raw[str_fo : str_fo + needed] = encoded + b"\x00"
    new_vsz = str_rva_off + needed
    struct.pack_into("<I", raw, rdata_hdr + 8, new_vsz)

    disp = str_va - (CODE_VA + 7)
    stub = bytearray()
    stub += b"\x48\x8d\x05" + struct.pack("<i", disp)  # lea rax, [rip+disp]
    stub += b"\xc7\x44\x24\x30" + struct.pack("<I", 0x80000000 | len(encoded))  # mov dword [rsp+0x30], 0x80000000|len
    stub += b"\x48\x89\x44\x24\x38"  # mov qword [rsp+0x38], rax
    rem = CODE_LEN - len(stub)
    stub += b"\xeb" + struct.pack("B", rem - 2)  # jmp CODE_END_VA
    stub += b"\x90" * (rem - 2)
    assert len(stub) == CODE_LEN
    raw[code_fo : code_fo + CODE_LEN] = stub

    dll_path.write_bytes(raw)
    print(f"[patch] applied text={text!r} ({len(encoded)}B)")
    print(f"[patch] code VA={hex(CODE_VA)} (file {hex(code_fo)}, len={CODE_LEN})")
    print(f"[patch] str  VA={hex(str_va)} (file {hex(str_fo)}, len={needed})")
    print(f"[patch] .rdata VirtualSize {hex(rdata_vsz)} -> {hex(new_vsz)}")
    print(f"[patch] sha256 orig={_sha256(backup_path)}")
    print(f"[patch] sha256 new ={_sha256(dll_path)}")


def revert_patch(dll_path: Path, backup_path: Path) -> None:
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup not found: {backup_path}")
    shutil.copy2(backup_path, dll_path)
    print(f"[revert] restored {dll_path} from {backup_path} (sha256={_sha256(dll_path)})")


def main() -> int:
    parser = argparse.ArgumentParser(description="Patch HUD Session ID text in game.ui.dll")
    parser.add_argument("--dll", type=Path, default=Path("../game.ui.dll"), help="Path to game.ui.dll")
    parser.add_argument(
        "--backup",
        type=Path,
        default=Path("backups/game.ui.dll.orig"),
        help="Path to original backup",
    )
    parser.add_argument("--text", default=DEFAULT_TEXT, help="Replacement ASCII string")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--apply", action="store_true", help="Apply patch")
    group.add_argument("--revert", action="store_true", help="Restore original backup")
    args = parser.parse_args()

    if args.apply:
        apply_patch(args.dll, args.backup, args.text)
    else:
        revert_patch(args.dll, args.backup)
    return 0


if __name__ == "__main__":
    sys.exit(main())
