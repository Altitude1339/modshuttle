"""Mods in the old PSP data of an Unreal remaster: put only the mod's own changes in the PS4's file.

Such a game keeps the old game's data in two plain files:
- discimg.pkg  "FGKP": count at 8, then per entry (flag, unpacked size, offset); entries are zlib pieces, sizes in front;
- system.bin   count, then per section (offset, size) counted from the first 64-byte step after the table.
A PC mod brings both whole. The PS4's have another name (_jefigs) and other texts, so a plain swap would put PC
data in the PS4 game. Here every entry is compared. data/old-data-<ID>.json holds, for each entry where the
untouched PC and PS4 games already differ, the sha1 of the PC's (only checksums, no game data):
  same as the PS4's                    → nothing to do
  same as the untouched PC game's      → a version difference, the PS4 keeps its own
  changed, PC and PS4 were equal       → the mod's, taken over
  changed, but PC and PS4 differ there → left out and counted (mostly texts)
Seen working on the PS4 2026-12-24 with a shop mod (one entry and two sections; built by the script this came from).
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ("discimg.pkg", "system.bin")


def known(tid):
    """→ {file: {entry number: sha1}} or None for a game this was never measured for."""
    try:
        with open(os.path.join(HERE, "data", f"old-data-{tid}.json"), encoding="ascii") as fh:
            return {f: {int(k): v for k, v in rows.items()} for f, rows in json.load(fh).items()}
    except FileNotFoundError:
        return None


def twin(name, names):
    """→ the game's own path for a mod's discimg.pkg / system.bin, or None."""
    folder, _, base = name.rpartition("/")
    if base.lower() not in FILES:
        return None
    stem, ext = os.path.splitext(base)
    there = f"{folder}/{stem}_jefigs{ext}"
    return there if there.lower() in names else None


def unpack(x):
    k = next((k for k in range(4, min(len(x), 8192), 4) if x[k:k + 2] == b"\x78\x5e"), None)
    if k is None:
        return bytes(x)
    out, p = [], k
    for size in struct.unpack_from(f"<{k // 4}I", x):
        out.append(zlib.decompress(x[p:p + size]))
        p += size
    return b"".join(out)


def entries(b):
    """→ [(flag, size, packed bytes)] in table order, and the order in which they lie in the file."""
    if b[:4] != b"FGKP":
        raise ValueError("not a disc file")
    n = struct.unpack_from("<I", b, 8)[0]
    rows = [struct.unpack_from("<IIQ", b, 16 + 16 * i) for i in range(n)]
    order = sorted((i for i in range(n) if rows[i][1]), key=lambda i: rows[i][2])
    ends = [rows[i][2] for i in order[1:]] + [len(b)]
    if not order or rows[order[0]][2] != 16 + 16 * n or any(rows[i][2] >= e for i, e in zip(order, ends)):
        raise ValueError("another disc layout")
    view, packed = memoryview(b), {}
    for i, end in zip(order, ends):
        packed[i] = view[rows[i][2]:end]
    return [(f, s, packed.get(i, b"")) for i, (f, s, _) in enumerate(rows)], order


def disc_pieces(head, rows, order):
    at, where = 16 + 16 * len(rows), {}
    for i in order:
        where[i], at = at, at + len(rows[i][2])
    return [head + b"".join(struct.pack("<IIQ", f, s, where.get(i, 0)) for i, (f, s, _) in enumerate(rows)),
            *(rows[i][2] for i in order)]


def sections(b):
    n = struct.unpack_from("<I", b)[0]
    base = (4 + 8 * n + 63) // 64 * 64
    out = [(base + o, s) for o, s in (struct.unpack_from("<II", b, 4 + 8 * i) for i in range(n))]
    if not 0 < n < 1000 or any(o + s > len(b) for o, s in out):
        raise ValueError("another system layout")
    return out


def sha(b):
    return hashlib.sha1(b).hexdigest()


def merge(file, mod, own, base):
    """→ (pieces of the PS4's file with the mod's changes in it, changed entries, entries left out)."""
    taken, left = [], []
    if file == "discimg.pkg":
        (theirs, _), (rows, order) = entries(mod), entries(own)
        if len(theirs) != len(rows) or any(bool(a[1]) != bool(b[1]) for a, b in zip(theirs, rows)):
            raise ValueError("another disc")
        for i, (a, b) in enumerate(zip(theirs, rows)):
            if a[2] == b[2]:
                continue
            new = unpack(a[2])
            if len(new) != a[1]:
                raise ValueError("damaged entry")
            if new == unpack(b[2]) or sha(new) == base.get(i):
                continue
            if i in base:
                left.append(i)
            else:
                rows[i] = a
                taken.append(i)
        return disc_pieces(own[:16], rows, order), taken, left
    out, (a, b) = bytearray(own), (sections(mod), sections(own))
    if len(a) != len(b):
        raise ValueError("another system file")
    for i, ((at, size), (to, room)) in enumerate(zip(a, b)):
        new = mod[at:at + size]
        if new == own[to:to + room] or sha(new) == base.get(i):
            continue
        if i in base or size != room:
            left.append(i)
        else:
            out[to:to + room] = new
            taken.append(i)
    return [bytes(out)], taken, left
