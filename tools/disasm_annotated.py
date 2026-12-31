#!/usr/bin/env python3
"""Annotated disassembler helper for x64 game DLLs.

Resolves IAT import names (including MSVC demangled names if c++filt available),
RIP-relative string literals in .rdata, and jmp-thunk targets.
"""

from __future__ import annotations

import re
import struct
import subprocess
import sys
from pathlib import Path


def load_pe_info(dll_path: Path):
    data = dll_path.read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    num_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    image_base = struct.unpack_from("<Q", data, pe_off + 24 + 24)[0]
    sec_off = pe_off + 24 + opt_size
    sections = []
    for i in range(num_sec):
        o = sec_off + i * 40
        name = data[o : o + 8].rstrip(b"\x00").decode(errors="ignore")
        vsize, va, rsize, raw = struct.unpack_from("<IIII", data, o + 8)
        sections.append((name, va, vsize, raw, rsize))

    def rva2off(rva: int) -> int | None:
        for n, va, vs, raw, rs in sections:
            if va <= rva < va + max(vs, rs):
                off = raw + (rva - va)
                return off if off < len(data) else None
        return None

    def read_cstr(rva: int) -> str | None:
        off = rva2off(rva)
        if off is None:
            return None
        z = data.find(b"\x00", off, off + 200)
        if z == -1 or z == off:
            return None
        b = data[off:z]
        if all(32 <= x < 127 for x in b):
            return b.decode("ascii")
        return None

    rdata_ranges = [(va, va + vs) for n, va, vs, raw, rs in sections if n == ".rdata"]

    imp_rva, _ = struct.unpack_from("<II", data, pe_off + 24 + 112 + 8)
    iat_map: dict[int, str] = {}
    imp_off = rva2off(imp_rva)
    if imp_off is not None:
        while True:
            ilt, ts, fwd, name_rva, ft = struct.unpack_from("<IIIII", data, imp_off)
            if name_rva == 0:
                break
            dll_name = read_cstr(name_rva) or "?"
            thunk_rva = ilt if ilt else ft
            idx = 0
            while True:
                to = rva2off(thunk_rva + idx * 8)
                if to is None:
                    break
                val = struct.unpack_from("<Q", data, to)[0]
                if val == 0:
                    break
                if val & (1 << 63):
                    fn = f"ord_{val & 0xFFFF}"
                else:
                    fn = read_cstr((val & 0x7FFFFFFF) + 2) or "?"
                iat_map[image_base + ft + idx * 8] = f"{dll_name}!{fn}"
                idx += 1
            imp_off += 20

    return data, image_base, sections, rdata_ranges, rva2off, read_cstr, iat_map


def annotate(dll_path: Path, start_va: int, end_va: int) -> None:
    data, image_base, sections, rdata_ranges, rva2off, read_cstr, iat_map = load_pe_info(dll_path)
    out = subprocess.check_output(
        [
            "objdump",
            "-d",
            "-M",
            "intel",
            f"--start-address=0x{start_va:x}",
            f"--stop-address=0x{end_va:x}",
            str(dll_path),
        ],
        text=True,
    )
    hash_re = re.compile(r"#\s*(0x[0-9a-fA-F]+)")
    call_re = re.compile(r"\b(?:call|jmp)\s+(0x[0-9a-fA-F]+)")

    for line in out.splitlines():
        if not line.strip().startswith("18"):
            continue
        extra = []
        m = hash_re.search(line)
        if m:
            addr = int(m.group(1), 16)
            if addr in iat_map:
                extra.append(f"IAT: {iat_map[addr]}")
            else:
                rva = addr - image_base
                if any(lo <= rva < hi for lo, hi in rdata_ranges):
                    s = read_cstr(rva)
                    if s is not None:
                        extra.append(f"STR: {s!r}")
                    else:
                        off = rva2off(rva)
                        if off is not None and data[off : off + 1] == b"\x00":
                            extra.append("STR: ''")
        else:
            m2 = call_re.search(line)
            if m2:
                tgt = int(m2.group(1), 16)
                off = rva2off(tgt - image_base)
                if off is not None and data[off] == 0xE9:
                    disp = struct.unpack_from("<i", data, off + 1)[0]
                    real = tgt + 5 + disp
                    extra.append(f"THUNK -> 0x{real:x}")
        if extra:
            print(f"{line}   ;; {' | '.join(extra)}")
        else:
            print(line)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("Usage: disasm_annotated.py <dll> <start_hex> <end_hex>")
        sys.exit(1)
    annotate(Path(sys.argv[1]), int(sys.argv[2], 16), int(sys.argv[3], 16))
