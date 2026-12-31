#!/usr/bin/env python3
"""Minimal AVM2 (DoABC2) inspector for Scaleform MenuLib3.gfx.

Parses constant pool, method info, class/instance info, and method bodies,
and prints all string constants and multiname properties referenced by target
classes (e.g. MenuTile, MissionTile, MessageContainerTile, BriefingHeaderTile).
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path


class Reader:
    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def u30(self) -> int:
        res = 0
        shift = 0
        for _ in range(5):
            b = self.u8()
            res |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        return res

    def s24(self) -> int:
        b = self.data[self.pos : self.pos + 3]
        self.pos += 3
        v = b[0] | (b[1] << 8) | (b[2] << 16)
        if v & 0x800000:
            v -= 0x1000000
        return v

    def skip_s32_arr(self, n: int) -> None:
        for _ in range(max(0, n - 1)):
            self.u30()

    def skip_f64_arr(self, n: int) -> None:
        if n > 1:
            self.pos += 8 * (n - 1)


def extract_abc(gfx_path: Path) -> bytes:
    data = gfx_path.read_bytes()
    pos = 8
    nbits = data[pos] >> 3
    rect_bytes = ((5 + 4 * nbits) + 7) // 8
    pos += rect_bytes + 4
    while pos + 2 <= len(data):
        hdr = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        tag = hdr >> 6
        ln = hdr & 0x3F
        if ln == 0x3F:
            ln = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        if tag == 82:
            body = data[pos : pos + ln]
            z = body.find(b"\x00", 4)
            return body[z + 1 :]
        pos += ln
        if tag == 0:
            break
    raise RuntimeError("No DoABC2 tag found")


def parse_abc(abc: bytes):
    r = Reader(abc)
    _minor = r.u16()
    _major = r.u16()

    # Constant pool
    r.skip_s32_arr(r.u30())  # ints
    r.skip_s32_arr(r.u30())  # uints
    r.skip_f64_arr(r.u30())  # doubles

    scnt = r.u30()
    strings = [""]
    for _ in range(max(0, scnt - 1)):
        slen = r.u30()
        strings.append(r.data[r.pos : r.pos + slen].decode("utf-8", errors="replace"))
        r.pos += slen

    nscnt = r.u30()
    namespaces = [("", 0)]
    for _ in range(max(0, nscnt - 1)):
        kind = r.u8()
        name_idx = r.u30()
        namespaces.append((strings[name_idx] if name_idx < len(strings) else "", kind))

    nsscnt = r.u30()
    for _ in range(max(0, nsscnt - 1)):
        cnt = r.u30()
        for _ in range(cnt):
            r.u30()

    mncnt = r.u30()
    multinames = [""]
    for _ in range(max(0, mncnt - 1)):
        kind = r.u8()
        if kind in (0x07, 0x0D):  # QName, QNameA
            ns = r.u30()
            nm = r.u30()
            ns_s = namespaces[ns][0] if ns < len(namespaces) else ""
            nm_s = strings[nm] if nm < len(strings) else ""
            multinames.append(f"{ns_s}.{nm_s}" if ns_s else nm_s)
        elif kind in (0x0F, 0x10):  # RTQName, RTQNameA
            nm = r.u30()
            multinames.append(strings[nm] if nm < len(strings) else "")
        elif kind in (0x11, 0x12):  # RTQNameL
            multinames.append("[]")
        elif kind in (0x09, 0x0E):  # Multiname, MultinameA
            nm = r.u30()
            _nss = r.u30()
            multinames.append(strings[nm] if nm < len(strings) else "")
        elif kind in (0x1B, 0x1C):  # MultinameL
            _nss = r.u30()
            multinames.append("[]")
        elif kind == 0x1D:  # TypeName
            base = r.u30()
            pc = r.u30()
            for _ in range(pc):
                r.u30()
            multinames.append(multinames[base] if base < len(multinames) else "TypeName")
        else:
            multinames.append(f"?{kind:x}")

    # Methods
    mcnt = r.u30()
    methods = []
    for _ in range(mcnt):
        pc = r.u30()
        ret = r.u30()
        params = [r.u30() for _ in range(pc)]
        name_idx = r.u30()
        flags = r.u8()
        if flags & 0x08:  # HAS_OPTIONAL
            oc = r.u30()
            for _ in range(oc):
                r.u30()
                r.u8()
        if flags & 0x80:  # HAS_PARAM_NAMES
            for _ in range(pc):
                r.u30()
        methods.append(strings[name_idx] if name_idx < len(strings) else "")

    # Metadata
    mdcnt = r.u30()
    for _ in range(mdcnt):
        r.u30()
        ic = r.u30()
        for _ in range(ic):
            r.u30()
            r.u30()

    def read_traits():
        tc = r.u30()
        traits = []
        for _ in range(tc):
            nm = r.u30()
            kind_byte = r.u8()
            kind = kind_byte & 0x0F
            tname = multinames[nm] if nm < len(multinames) else "?"
            mid = None
            if kind in (0, 6):  # slot, const
                r.u30()  # slot_id
                r.u30()  # type_name
                vidx = r.u30()
                if vidx != 0:
                    r.u8()
            elif kind in (1, 2, 3):  # method, getter, setter
                r.u30()  # disp_id
                mid = r.u30()
            elif kind == 4:  # class
                r.u30()
                r.u30()
            elif kind == 5:  # function
                r.u30()
                mid = r.u30()
            if (kind_byte >> 4) & 0x04:  # ATTR_Metadata
                mc = r.u30()
                for _ in range(mc):
                    r.u30()
            traits.append((kind, tname, mid))
        return traits

    # Instances
    ccnt = r.u30()
    instances = []
    for _ in range(ccnt):
        nm = r.u30()
        sup = r.u30()
        flags = r.u8()
        if flags & 0x08:
            r.u30()  # protectedNs
        ic = r.u30()
        for _ in range(ic):
            r.u30()
        iinit = r.u30()
        traits = read_traits()
        instances.append((multinames[nm], multinames[sup], iinit, traits))

    # Classes
    for _ in range(ccnt):
        _cinit = r.u30()
        read_traits()

    # Scripts
    scnt2 = r.u30()
    for _ in range(scnt2):
        _sinit = r.u30()
        read_traits()

    # Method bodies
    bcnt = r.u30()
    bodies: dict[int, bytes] = {}
    for _ in range(bcnt):
        mid = r.u30()
        r.u30()  # max_stack
        r.u30()  # local_count
        r.u30()  # init_scope
        r.u30()  # max_scope
        clen = r.u30()
        code = r.data[r.pos : r.pos + clen]
        r.pos += clen
        ec = r.u30()
        for _ in range(ec):
            r.u30(); r.u30(); r.u30(); r.u30(); r.u30()
        read_traits()
        bodies[mid] = code

    return strings, multinames, methods, instances, bodies


def scan_code(code: bytes, strings: list[str], multinames: list[str]) -> tuple[list[str], list[str]]:
    r = Reader(code)
    s_refs: list[str] = []
    m_refs: list[str] = []
    # Minimal opcode length walker for pushstring (0x2c) and getproperty/callproperty/etc.
    while r.pos < len(code):
        op = r.u8()
        if op == 0x2C:  # pushstring
            idx = r.u30()
            if idx < len(strings):
                s_refs.append(strings[idx])
        elif op in (0x66, 0x46, 0x4A, 0x4F, 0x4C, 0x60, 0x61, 0x68, 0x5D, 0x5E, 0x5F, 0x80, 0x86, 0xB2, 0xB3):
            idx = r.u30()
            if idx < len(multinames):
                m_refs.append(multinames[idx])
            if op in (0x46, 0x4A, 0x4F, 0x4C):
                r.u30()  # arg_count
        elif op in (0x24, 0x25, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x62, 0x63, 0x6C, 0x6D, 0x92, 0x94, 0xC2, 0xC3, 0xEF, 0xF0, 0xF1):
            if op == 0xEF:
                r.u8(); r.u30(); r.u8(); r.u30()
            elif op == 0x24:
                r.u8()
            else:
                r.u30()
        elif op in (0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A):
            r.s24()
        elif op == 0x1B:  # lookupswitch
            r.s24()
            cnt = r.u30()
            for _ in range(cnt + 1):
                r.s24()
        elif op in (0x41, 0x42, 0x43, 0x44, 0x55, 0x56, 0x58, 0x65):
            if op in (0x43, 0x44):
                r.u30(); r.u30()
            else:
                r.u30()
        elif op == 0x59:
            r.u30()
    return s_refs, m_refs


def main() -> None:
    gfx = Path(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].endswith(".gfx") else Path("dump_all/GFXF_decompressed/004A314BA75429D7.gfx")
    arg_start = 2 if len(sys.argv) > 1 and sys.argv[1].endswith(".gfx") else 1
    targets = set(sys.argv[arg_start:]) if len(sys.argv) > arg_start else {"MenuTile", "MissionTile", "MessageContainerTile", "MessageElement", "PreviewTile"}
    abc = extract_abc(gfx)
    strings, multinames, methods, instances, bodies = parse_abc(abc)
    for cname, sup, iinit, traits in instances:
        short = cname.split(".")[-1]
        if short not in targets and cname not in targets:
            continue
        print(f"\n=== CLASS {cname} extends {sup} ===")
        for kind, tname, mid in traits:
            if mid is None:
                continue
            code = bodies.get(mid)
            if not code:
                continue
            s_refs, m_refs = scan_code(code, strings, multinames)
            interesting_s = [s for s in dict.fromkeys(s_refs) if s]
            interesting_m = [m for m in dict.fromkeys(m_refs) if m and not m.startswith("?")]
            print(f"  method {tname}:")
            if interesting_s:
                print(f"    STRS: {interesting_s}")
            if interesting_m:
                print(f"    PROPS: {interesting_m[:40]}")


if __name__ == "__main__":
    main()
