"""PC mods with Unreal models and pictures (.utoc + .ucas + .pak) → the PS4's own form.

Started by the page as a program of its own for the converting itself: unpacking
uses compiled code (ooz) on a file from the internet, so a damaged one ends that program, not the page.

Read from the game's own files on both machines, Unreal 4.27, and seen working on the PS4 2026-12-24
(an outfit of 8 containers, CUSA31349):
- a model (SkeletalMesh) has the same layout on both and goes over unchanged;
- a picture (Texture2D) has the same header and compression, but the PS4 keeps blocks of pixels in
  tiles of 8x8, every size padded to whole tiles. So offsets and sizes change with it;
- the PS4's containers are not packed, encrypted or signed, in pieces of 64 KB;
- a container has a number. Unreal keeps ONE container per number and mods share them (three of the
  first 14 had the same), so each gets a new number here.

The PS5 (24 pictures of an unlocked Unreal 4.27 game, 2026-12-24, all rebuilt byte for byte): tiles of 64 KB, 4 KB or 256 bytes,
the largest that fits in the picture; inside a tile AMD's "standard" order; the smallest sizes share one tile; the header
says which tile (9, 5 or 1) and how many sizes share. Order and shared tile as in AMD's open address library (addrlib, SW_*_S).

Anything else (materials, maps, scripts) can hold programs for the PC's graphics card. Refused,
unless asked to try anyway: then it goes over unchanged.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib

SEEN = {"CUSA31349"}      # games whose models and pictures were compared, PC against PS4
MAGIC, BLOCK, META = b"-==--==--==--==-", 1 << 16, 33
MAX_TOC, MAX_RAW = 64 << 20, 1200 << 20  # one piece at a time in memory, the rest in a file next to the result
PACKAGE, BULK, HEADER = 2, 3, 10
TEXTURE, MODEL = bytes.fromhex("6ffad196a7bc935b"), bytes.fromhex("6118cecf6a3ed942")  # Unreal's own numbers for the two types
MATERIAL = bytes.fromhex("8fe47055ab53727f")  # MaterialInstanceConstant; looked up in PPSA08668's global.utoc
BLOCKS = {"PF_DXT1": 8, "PF_BC4": 8, "PF_DXT3": 16, "PF_DXT5": 16, "PF_BC5": 16, "PF_BC7": 16}
TILE = [((n & 1) | (n >> 1 & 2) | (n >> 2 & 4), (n >> 1 & 1) | (n >> 2 & 2) | (n >> 3 & 4)) for n in range(64)]
INLINE, BESIDE = 0x48, 0x10501
DAMAGED = "is damaged, or packed in a way I don't know"
CRASHES = "is packed in a way that crashes this game at its start, and this page can't rebuild that yet"


# The packed app has no Python beside it: it starts itself again as the converter (see __main__.py).
WORKER = [sys.executable, "--convert"] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class No(Exception):
    """Why this can't work; reads on after "This mod "."""


# ---------------------------------------------------------------- reading a container
class Toc:
    def __init__(self, path):
        if os.path.getsize(path) > MAX_TOC:
            raise No(DAMAGED)
        with open(path, "rb") as fh:
            b = fh.read()
        if len(b) < 144 or b[:16] != MAGIC or not 1 <= b[16] <= 3:
            raise No("is packed by a version of Unreal I don't know")
        size, n, blocks, row, methods, width, self.block, folder, parts = struct.unpack_from("<9I", b, 20)
        self.id, flags, self.version = b[56:64], b[80], b[16]
        if flags & 2:
            raise No("is locked with a key")
        if row != 12 or parts > 1 or not self.block or size + 22 * n + 12 * blocks > len(b):
            raise No(DAMAGED)
        self.path, self.head, p = path, b[:size], size
        self.ids = [b[p + 12 * i:p + 12 * i + 12] for i in range(n)]
        p += 12 * n
        self.where = [(int.from_bytes(b[p + 10 * i:p + 10 * i + 5], "big"), int.from_bytes(b[p + 10 * i + 5:p + 10 * i + 10], "big"))
                      for i in range(n)]
        p += 10 * n
        self.blocks = [(int.from_bytes(b[p + 12 * i:p + 12 * i + 5], "little"), int.from_bytes(b[p + 12 * i + 5:p + 12 * i + 8], "little"),
                        int.from_bytes(b[p + 12 * i + 8:p + 12 * i + 11], "little"), b[p + 12 * i + 11]) for i in range(blocks)]
        p += 12 * blocks
        self.methods = ["None"] + [b[p + width * i:p + width * (i + 1)].rstrip(b"\0").decode("latin1").capitalize() for i in range(methods)]
        p += width * methods
        if flags & 4:  # signed: two signatures and a hash per block, not needed on the PS4
            p += 4 + 2 * struct.unpack_from("<I", b, p)[0] + 20 * blocks
        self.folder = b[p:p + folder]
        self.names = self.tree() if folder else {}

    def text(self, p):
        n, = struct.unpack_from("<i", self.folder, p)
        p += 4
        if n >= 0:
            return self.folder[p:p + n].rstrip(b"\0").decode("latin1"), p + n
        return self.folder[p:p - 2 * n].decode("utf-16-le").rstrip("\0"), p - 2 * n

    def tree(self):
        """→ {place in the container: path}."""
        def table(p, width):
            n, = struct.unpack_from("<I", self.folder, p)
            if p + 4 + 4 * width * n > len(self.folder):
                raise No(DAMAGED)
            return [struct.unpack_from(f"<{width}I", self.folder, p + 4 + 4 * width * i) for i in range(n)], p + 4 + 4 * width * n
        top, p = self.text(0)
        folders, p = table(p, 4)
        files, p = table(p, 3)
        n, = struct.unpack_from("<I", self.folder, p)
        p, words = p + 4, []
        for _ in range(n):
            word, p = self.text(p)
            words.append(word)
        out, todo, end, steps = {}, [(0, top)], 0xFFFFFFFF, 0
        while todo:
            at, path = todo.pop()
            name, child, sibling, file = folders[at]
            here = path + (words[name] + "/" if name != end else "")
            while file != end:
                word, following, place = files[file]
                out[place], file, steps = here + words[word], following, steps + 1
                if steps > len(files) + len(folders):
                    raise No(DAMAGED)
            todo += [(x, y) for x, y in ((sibling, path), (child, here)) if x != end]
            steps += 1
            if steps > len(files) + len(folders):
                raise No(DAMAGED)
        return out

    def kind(self, i):
        return self.ids[i][11]

    def packed(self):
        return any(m for _, _, _, m in self.blocks)

    def read(self, fh, i):
        at, size = self.where[i]
        out = []
        for start, small, raw, how in self.blocks[at // self.block:(at + size + self.block - 1) // self.block]:
            fh.seek(start)
            data, how = fh.read(small), self.methods[how]
            if len(data) != small or raw > self.block:
                raise No(DAMAGED)
            data = opened(data, raw, how)
            out.append(data[:raw])
        data = b"".join(out)[at % self.block:][:size]
        if len(data) != size:
            raise No(DAMAGED)
        return data


ERRORS = (No, ValueError, IndexError, struct.error, OSError)
DONE = "is converted for the PS5 already"


def tocs(files):
    return [f for f in files if f.lower().endswith(".utoc")]


def for_pc(root, files):
    """Does one of these containers still need converting? The PS4's own are never packed."""
    for f in tocs(files):
        try:
            if Toc(os.path.join(root, f)).packed():
                return True
        except ERRORS:
            return True
    return False


def names(path):
    """What a container replaces, one way of writing it for every mod: content/… in lower case."""
    try:
        toc = Toc(path)
    except ERRORS:
        return ["unreadable container"]
    return sorted({re.sub(r"^(\.\./)*[^/]+/content/", "content/", toc.names[i].lower()) if i in toc.names else toc.ids[i].hex()
                   for i in range(len(toc.ids)) if toc.kind(i) != HEADER})


# ---------------------------------------------------------------- converting
def tiled(data, wide, high, block):
    """Rows of blocks → tiles of 8x8 blocks, padded with zeros."""
    if wide % 8 or high % 8:
        full, tall, row = (wide + 7) // 8 * 8, (high + 7) // 8 * 8, wide * block
        data = b"".join(data[y * row:(y + 1) * row].ljust(full * block, b"\0") for y in range(high)).ljust(full * tall * block, b"\0")
        wide, high = full, tall
    pair = 2 * block  # two neighbours at a time: the order goes sideways first
    steps = [(y * wide + x) * block for x, y in TILE[::2]]
    return b"".join([data[at + s:at + s + pair] for top in range(0, high, 8)
                     for at in range(top * wide * block, (top + 1) * wide * block, 8 * block) for s in steps])


# The PS5. Address bits from one block of pixels upwards: does the next one count columns or rows?
# 8 and 16 bytes: seen in real pictures. 1 and 4: from the published order only.
ORDER = {1: "xxxxyyyyyxyxyxyx", 4: "xxyyyxyxyxyxyx", 8: "xyyxxyxyxyxyx", 16: "yyxxyxyxyxyx"}
ALSO5 = {"PF_BC6H": (16, 4), "PF_B8G8R8A8": (4, 1), "PF_G8": (1, 1), "PF_FloatRGBA": (8, 1)}  # PS5 only: (bytes, pixels a side) of one block
TILES = {9: 16, 5: 12, 1: 8}  # the number in the header → bytes in a tile, as a power of two


def tile_of(kind, block):
    """→ ([place of each column], [place of each row]) in bytes, inside one tile."""
    bits = ORDER[block][:TILES[kind] - block.bit_length() + 1]
    out = {"x": [0], "y": [0]}
    for n, way in enumerate(bits):
        out[way] += [v | block << n for v in out[way]]
    return out["x"], out["y"]


def shared_spot(kind, block, n):
    """Where the n-th smallest size sits in the shared tile → (column, row)."""
    at, small = (16 << n) if n > 6 else n << 8, tile_of(1, block)
    return (sum((at >> 9 + 2 * i & 1) << i for i in range(6)) * len(small[0]),
            sum((at >> 8 + 2 * i & 1) << i for i in range(6)) * len(small[1]))


def tiled5(levels, block, most=9):
    """most: the largest kind of tile that may be used.  [(blocks wide, blocks high, rows of blocks)] → (kind of tile, [one piece per size; the last can be the shared tile], sizes in it)."""
    wide, high = levels[0][:2]
    kind = next((k for k in TILES if k <= most and wide >= len(tile_of(k, block)[0]) and high >= len(tile_of(k, block)[1])), 1)
    cols, rows = tile_of(kind, block)
    across, down, size = len(cols), len(rows), 1 << TILES[kind]
    out, first = [], len(levels)
    if kind != 1 and len(levels) > 1:
        first = next((i for i, (w, h, _) in enumerate(levels) if w <= across // 2 and h <= down and len(levels) - i <= TILES[kind] - 4), first)
    shared = bytearray(size)
    for i, (w, h, data) in enumerate(levels):
        if i < first:
            row_of = (w + across - 1) // across
            piece, left, top = bytearray(row_of * ((h + down - 1) // down) * size), 0, 0
        else:
            piece, row_of = shared, 1
            left, top = shared_spot(kind, block, TILES[kind] - 5 - (i - first))
        xs = [(x // across) * size | cols[(x + left) % across] for x in range(w)]
        for y in range(h):
            base, line = (y // down) * row_of * size + rows[(y + top) % down], y * w * block
            for x, at in enumerate(xs):
                piece[base + at:base + at + block] = data[line + x * block:line + (x + 1) * block]
        if i <= first:
            out.append(piece)
    return kind, [bytes(p) for p in out], len(levels) - first


def spot(pkg):
    """→ (size of the old header, place of the only export's row, start of the data)."""
    header, = struct.unpack_from("<I", pkg, 20)
    rows, end, graph, size = struct.unpack_from("<4i", pkg, 44)
    if not 0 < rows < end or (end - rows) % 72 or end > len(pkg):
        raise No(DAMAGED)
    return header, rows, (end - rows) // 72, graph + size


def one_block(levels, block):
    """The PS5, Unreal 4.26 (PPSA08668, 2026-12-25: 64 of its own pictures rebuilt byte for byte): all sizes in ONE piece beside the package,
    tiles of 4 KB, the shared tile first and then from small to large; after it the shared tile once more.
    → (kind of tile, sizes in the shared tile, the large piece, the shared tile, [(flags, size, start or None = inside) per size])"""
    kind, pieces, together = tiled5(levels, block, 5)
    if not together:
        raise No("has a very small picture, or one of a single size, and I don't know how this game keeps those")
    first = len(levels) - together
    tile, large = pieces[first], b"".join(reversed(pieces))
    if not first:
        raise No("has a very small picture, or one of a single size, and I don't know how this game keeps those")
    rows = [(0x10501, len(large), 0)] + [(0x10521, 0, len(large))] * (first - 1) + [(0x10511, len(tile), len(large))]
    return kind, together, large, tile, rows + [(0x68, 0, None)] * (together - 1)


def smaller_sizes(data, w, h, most=1024):
    """A picture of one size, 4 bytes per point → (w, h, [every size down to 1 x 1]) with sides that are powers of two. This game's own menu
    pictures always have all sizes; how it would keep a single one is not known. The place in a picture is a share of its sides, so a
    changed size shows the same."""
    to = [min(most, 1 << max(0, side - 1).bit_length()) for side in (w, h)]
    to = [t // 2 if t > 1 and t - side > side - t // 2 else t for t, side in zip(to, (w, h))]
    if to != [w, h]:
        steps = [[((2 * i + 1) * side // (2 * t)) for i in range(t)] for t, side in zip(to, (w, h))]
        near = min(2, max(1, w // to[0])), min(2, max(1, h // to[1]))  # shrinking a lot: the middle of 2 x 2 points
        rows, out = {}, bytearray()
        for y in steps[1]:
            ys = tuple(min(h - 1, y + d) for d in range(-(near[1] // 2), near[1] - near[1] // 2))
            if ys not in rows:
                line = bytearray(4 * to[0])
                xs = [[4 * max(0, min(w - 1, x + d)) for d in range(-(near[0] // 2), near[0] - near[0] // 2)] for x in steps[0]]
                for c in range(4):
                    lines = [data[4 * w * max(0, r):4 * w * (max(0, r) + 1)][c::4] for r in ys]
                    n = len(lines) * near[0]
                    line[c::4] = bytes(sum(one[x // 4] for one in lines for x in some) // n for some in xs)
                rows = {ys: bytes(line)}
            out += rows[ys]
        data = bytes(out)
    w, h = to
    out = [data]
    while w > 1 or h > 1:
        nw, nh = max(1, w // 2), max(1, h // 2)
        new, right, down = bytearray(4 * nw * nh), 1 if w > 1 else 0, 4 * w if h > 1 else 0
        for c in range(4):
            one = data[c::4]
            at = [(y * (2 if down else 1)) * w + x * (1 + right) for y in range(nh) for x in range(nw)]
            new[c::4] = bytes((one[i] + one[i + right] + one[i + down // 4] + one[i + right + down // 4] + 2) // 4 for i in at)
        data, w, h = bytes(new), nw, nh
        out.append(data)
    return *to, out


def eight_bits(data, curve):
    """Four half floats per point → 4 bytes per point. Unreal never bends floats, but does bend bytes, unless the picture says SRGB = no:
    then that is undone beforehand (curve)."""
    known = {}
    for v, in struct.iter_unpack("<H", data):
        if v not in known:
            x, = struct.unpack("<e", struct.pack("<H", v))
            x = min(1.0, max(0.0, x)) if x == x else 0.0
            known[v] = round(255 * x), round(255 * (12.92 * x if x < 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055))
    out, all_ = bytearray(len(data) // 2), memoryview(data).cast("H")
    for to, which in ((2, 0), (1, 1), (0, 2), (3, 3)):
        out[to::4] = bytes(known[v][curve and which < 3] for v in all_[which::4])
    return bytes(out)


def ramp(eight):
    """8 bytes of a BC picture → 16 values, one per point."""
    a, b, bits = eight[0], eight[1], int.from_bytes(eight[2:8], "little")
    steps = [a, b] + ([((7 - i) * a + i * b) // 7 for i in range(1, 7)] if a > b else [((5 - i) * a + i * b) // 5 for i in range(1, 5)] + [0, 255])
    return [steps[bits >> 3 * i & 7] for i in range(16)]


def unpacked(data, w, h, form="PF_DXT5"):
    """PF_DXT5, PF_DXT1 or PF_BC5 → 4 bytes per point (blue, green, red, how solid)."""
    across, out, step, known = (w + 3) // 4, bytearray(4 * w * h), 8 if form == "PF_DXT1" else 16, {}
    for n in range(0, len(data), step):
        one = data[n:n + step]
        rows = known.get(one)
        if rows is None:
            rows = known[one] = four_rows(one, form)
        left, top = n // step % across * 4, n // step // across * 4
        wide = 4 * min(4, w - left)
        for y in range(min(4, h - top)):
            at = 4 * ((top + y) * w + left)
            out[at:at + wide] = rows[y][:wide]
    return bytes(out)


def four_rows(one, form):
    if form == "PF_BC5":  # a direction: red and green; blue follows from them
        points = [(max(0, 255 * 255 - (2 * r - 255) ** 2 - (2 * g - 255) ** 2) ** 0.5, g, r, 255) for r, g in zip(ramp(one[:8]), ramp(one[8:]))]
        points = [bytes((int(b + 255) // 2, g, r, a)) for b, g, r, a in points]
    else:
        solid = [255] * 16 if form == "PF_DXT1" else ramp(one[:8])
        c0, c1, picks = struct.unpack_from("<2HI", one, len(one) - 8)
        ends = [((c & 31) * 255 // 31, (c >> 5 & 63) * 255 // 63, (c >> 11) * 255 // 31) for c in (c0, c1)]
        between = [[(2 * x + y) // 3 for x, y in zip(*ends)], [(x + 2 * y) // 3 for x, y in zip(*ends)]]
        if form == "PF_DXT1" and c0 <= c1:
            between = [[(x + y) // 2 for x, y in zip(*ends)], [0, 0, 0]]
            solid = [0 if picks >> 2 * i & 3 == 3 else 255 for i in range(16)]
        paint = [bytes(v) for v in (*ends, *between)]
        points = [paint[picks >> 2 * i & 3] + bytes([solid[i]]) for i in range(16)]
    return [b"".join(points[y:y + 4]) for y in range(0, 16, 4)]


def words(pkg):
    """The names a package uses, in order: everything else in it counts places in this list."""
    p, size = struct.unpack_from("<2I", pkg, 24)
    end, out = p + size, []
    while p < end:
        n = (pkg[p] & 127) << 8 | pkg[p + 1]
        wide = pkg[p] >> 7
        p += 2 + (wide and p & 1)
        out.append(pkg[p:p + n * (1 + wide)].decode("utf-16-le" if wide else "latin1"))
        p += n * (1 + wide)
    return out


def in_steps(pkg):
    """A picture without its settings "never load in steps" (NeverStream) and "belongs to the menus" (the same, for Unreal).

    With those the PS5 game shows whatever was in memory: it only fetches sizes that lie beside the package for pictures it loads in
    steps (seen 2026-12-25: every menu picture of three mods scrambled, every other one right). The setting gets a name that no picture
    has, which Unreal skips; so nothing moves."""
    if not any(x in pkg for x in (b"NeverStream", b"TEXTUREGROUP_UI")) or struct.unpack_from("<I", pkg, 16)[0] & 0x2000:  # 0x2000: settings without names
        return pkg
    known, out, p = words(pkg), bytearray(pkg), spot(pkg)[3]

    def word(at):
        i, = struct.unpack_from("<I", pkg, at)
        if i >= len(known):
            raise No("has a picture in a form I don't know")
        return known[i]
    while (name := word(p)) != "None":
        kind, (size,), q = word(p + 8), struct.unpack_from("<I", pkg, p + 16), p + 24
        q += {"StructProperty": 24, "BoolProperty": 1, "ByteProperty": 8, "EnumProperty": 8, "ArrayProperty": 8, "SetProperty": 8, "MapProperty": 16}.get(kind, 0)
        q += 17 if pkg[q] else 1
        if name == "NeverStream" or name == "LODGroup" and size == 8 and word(q) == "TEXTUREGROUP_UI":
            struct.pack_into("<I", out, p, known.index("Package"))
        p = q + size
    return bytes(out)


def picture(pkg, beside, ps5=False, packed=False):
    """A Texture2D package and its .ubulk (or None) → both for the PS4 or the PS5."""
    header, row, _, body = spot(pkg)
    odd = No("has a picture in a form I don't know")
    if struct.unpack_from("<Q", pkg, row + 8)[0] != len(pkg) - body or pkg.count(b"PF_", body) != 1:
        raise odd
    at = pkg.index(b"PF_", body)
    n, = struct.unpack_from("<i", pkg, at - 4)
    form = pkg[at:at + n - 1].decode("latin1")
    block, side_of = (ALSO5 if ps5 and form in ALSO5 else {f: (n, 4) for f, n in BLOCKS.items()}).get(form, (0, 4))
    if not block or form == "PF_FloatRGBA" and not packed:
        raise No(f"has a picture in a pixel format I can't convert ({form[:20]})")
    w, h, flat = struct.unpack_from("<3I", pkg, at - 16)
    end, = struct.unpack_from("<Q", pkg, at - 24)
    p = at + n
    first, mips = struct.unpack_from("<ii", pkg, p)
    p += 8
    if flat == 0x40000001:
        raise No(DONE)
    if flat != 1 or first or not 0 < mips < 16:
        raise odd
    out, big, levels = bytearray(pkg[:p]), b"", []
    for level in range(mips):
        cooked, flags, count, size, start = struct.unpack_from("<4Iq", pkg, p)
        p += 24
        wide, high = ((max(1, side >> level) + side_of - 1) // side_of for side in (w, h))
        if cooked != 1 or count != size or size != wide * high * block:
            raise odd
        if flags == INLINE and start == p - body + header:
            data, p = pkg[p:p + size], p + size
        elif flags == BESIDE and beside is not None and start >= 0:
            data = beside[start:start + size]
        else:
            raise odd
        if len(data) != size or struct.unpack_from("<I", pkg, p + 8)[0] != 1:
            raise odd
        if ps5:
            levels.append((wide, high, data, flags, pkg[p:p + 12]))
            p += 12
            continue
        data = tiled(data, wide, high, block)
        where = len(big) if flags == BESIDE else len(out) + 24 - body + header
        out += struct.pack("<4Iq", 1, flags, len(data), len(data), where)
        if flags == BESIDE:
            big += data
        else:
            out += data
        out += pkg[p:p + 12]
        p += 12
    if packed and (form == "PF_FloatRGBA" or mips == 1 and form in ("PF_B8G8R8A8", "PF_DXT5", "PF_DXT1", "PF_BC5")) and max(w, h) > 4:
        level = next((i for i in range(mips) if max(w, h) >> i <= 1024), mips - 1)  # with all sizes there: start from a small one
        sides, block, one, w, h = levels[0][4], 4, levels[level][2], max(1, w >> level), max(1, h >> level)
        if form != "PF_B8G8R8A8":
            one = eight_bits(one, b"SRGB" not in pkg[:body]) if form == "PF_FloatRGBA" else unpacked(one, w, h, form)
            form, name = "PF_B8G8R8A8", b"PF_B8G8R8A8\0"
            out[at - 4:at + n] = struct.pack("<i", len(name)) + name
            n = len(name)
        w, h, all_ = smaller_sizes(one, w, h)
        levels = [(max(1, w >> i), max(1, h >> i), one, BESIDE, sides) for i, one in enumerate(all_)]
        struct.pack_into("<2I", out, at - 16, w, h)
        struct.pack_into("<i", out, at + n + 4, len(levels))
    if ps5:
        if mips > 1 and (w & (w - 1) or h & (h - 1)):
            raise No("has a picture whose size is no power of two, and I don't know how the PS5 keeps its smaller sizes")
        if packed:
            kind, together, large, tile, places = one_block([x[:3] for x in levels], block)
            struct.pack_into("<I", out, at - 8, 0x40000001)
            out[at + n:at + n] = struct.pack("<2I", kind, together)
            for level, (flags, size, start) in enumerate(places):
                out += struct.pack("<4Iq", 1, flags, size, size, len(out) + 24 - body + header if start is None else start)
                out += struct.pack("<3I", max(1, w >> level), max(1, h >> level), 1)
            # this game reads one list more here than the PC's: the shared tile, a third time
            if end - (p - body + header) not in (0, 4) or struct.unpack_from("<I", pkg, p)[0]:
                raise odd
            out += struct.pack("<2I", 0, len(tile)) + tile
            struct.pack_into("<Q", out, at - 24, len(out) - body + header)
            out += pkg[p + 4:]
            struct.pack_into("<Q", out, row + 8, len(out) - body)
            return bytes(out), large + tile
        kind, pieces, together = tiled5([x[:3] for x in levels], block)
        struct.pack_into("<I", out, at - 8, 0x40000001)
        out[at + n:at + n] = struct.pack("<2I", kind, together)
        for i, (_, _, _, flags, sides) in enumerate(levels):
            data = pieces[i] if i < len(pieces) else b""
            if together and i >= mips - together:
                flags = INLINE
            out += struct.pack("<4Iq", 1, flags, len(data), len(data), len(big) if flags == BESIDE else len(out) + 24 - body + header)
            if flags == BESIDE:
                big += data
            else:
                out += data
            out += sides
    tail = end - (p - body + header)
    if tail not in (0, 4):
        raise odd
    struct.pack_into("<Q", out, at - 24, len(out) - body + header + tail)
    out += pkg[p:]
    struct.pack_into("<Q", out, row + 8, len(out) - body)
    return bytes(out), None if beside is None else big


class Walk:
    """Reads a piece of an Unreal file from front to back."""

    def __init__(self, data, at=0):
        self.data, self.at = data, at

    def get(self, form):
        out = struct.unpack_from("<" + form, self.data, self.at)
        self.at += struct.calcsize("<" + form)
        return out

    def raw(self, size):
        if size < 0 or self.at + size > len(self.data):
            raise No(DAMAGED)
        self.at += size
        return self.data[self.at - size:self.at]

    def rows(self, size):
        n, = self.get("I")
        return self.raw(n * size)

    def block(self):  # bytes per row, number of rows, the rows
        size, n = self.get("2I")
        return self.raw(size * n)


def geometry_table(corners, wide, uvs, points, painted=False):
    """What a PS5 model of this game has instead of its geometry (12 of its own levels rebuilt byte for byte): sizes, then (start, length) of each
    block beside the package: places, normals, picture coordinates, colours, bones, three more (none), triangles. With colours: not
    seen in this game, but the fields are the engine's own (bytes per colour, number of colours, their block)."""
    paint = 4 if painted else 0
    out, at = struct.pack("<B16I", wide, corners, uvs, points, 0, 0, 12, points, paint, points if painted else 0, 0, 4, 4 * points, points, 0, 0, 0), 0
    for size in (12 * points, 8 * points, 4 * uvs * points, paint * points, 8 * points, 0, 0, 0, 0, wide * corners):
        out += struct.pack("<2I", at if size else 0xFFFFFFFF, size)
        at += size
    return out + bytes(16), at


def wider(directions):
    """4 bytes per point → the 8 bytes this game's own PS5 models have. Newer PC mods pack the direction a point faces and the direction of its
    picture in one number (read from a mod with 198,075 points 2026-12-25: 0.9999 the same as the shape itself says, the sign bit in 99.6 %):
    x + y and y - x on a folded half ball (10 bits each); how far round, as a share of two sides (8 bits) with their signs; up or down; mirrored."""
    known, out = {}, bytearray()
    for w, in struct.iter_unpack("<I", directions):
        both = known.get(w)
        if both is None:
            u, v = (w & 1023) / 511.5 - 1, (w >> 10 & 1023) / 511.5 - 1
            x, y = (u - v) / 2, (u + v) / 2
            z, side = max(0.0, 1 - abs(x) - abs(y)), 1 if w >> 30 & 1 else -1
            size = math.sqrt(x * x + y * y + z * z)
            x, y, z = x / size, y / size, side * z / size
            k = -1 / (side + z)
            first, second = (1 + side * x * x * k, side * x * y * k, -side * x), (x * y * k, side + y * y * k, -y)
            share = (w >> 20 & 255) / 255
            a, b = share if w >> 28 & 1 else -share, share - 1 if w >> 29 & 1 else 1 - share
            size = math.sqrt(a * a + b * b)
            both = known[w] = struct.pack("8b", *(round(127 * (a * i + b * j) / size) for i, j in zip(first, second)), 127,
                                          round(127 * x), round(127 * y), round(127 * z), 127 if w >> 31 else -127)
        out += both
    return bytes(out)


def model(mesh):
    """A SkeletalMesh with its geometry inside, as PC mods have it → (the PS5's form for Unreal 4.26 games, the geometry beside it)."""
    odd = No("has a model in a form I don't know")
    start = None
    for at in range(min(len(mesh) - 60, 60000)):  # after the properties: flags, the box around it, the number of materials
        if mesh[at] == 1 and mesh[at + 1] < 4:
            box, (count,) = struct.unpack_from("<7f", mesh, at + 2), struct.unpack_from("<i", mesh, at + 30)
            if 0 < count < 200 and all(abs(v) < 1e5 for v in box) and all(1e-3 < v for v in box[3:]):
                bones, = struct.unpack_from("<i", mesh, at + 34 + 40 * count) if at + 50 + 40 * count < len(mesh) else (0,)
                if 0 < bones < 5000 and struct.unpack_from("<i", mesh, at + 46 + 40 * count)[0] == -1:
                    start = at + 34 + 40 * count
                    break
    if start is None:
        raise odd
    w = Walk(mesh, start)
    if len({len(w.rows(12)) // 12, len(w.rows(40)) // 40, len(w.rows(12)) // 12}) != 1:
        raise odd
    if w.get("2I") != (1, 1):
        raise No("has a model with more than one level of detail, and I can't convert those yet")
    out = bytearray(mesh[:w.at])
    flags, left_out, inside = w.get("HII")
    if left_out or inside != 1:
        raise odd
    out += struct.pack("<HII", flags, 0, 0)
    used = w.at
    w.rows(2)
    sections, = w.get("I")
    out += mesh[used:w.at]
    for _ in range(sections):
        used = w.at
        w.raw(29)
        if w.get("I")[0]:
            raise No("has a model with cloth, and I can't convert that yet")
        w.rows(2)
        w.raw(4)
        bones, = w.get("I")
        w.raw(22)
        body = bytearray(mesh[used:w.at])
        struct.pack_into("<I", body, len(body) - 26, min(bones, 4))
        if not body[1] & 1:  # doubled points: only for a calculation this game leaves out on the PS5
            w.rows(4)
            w.rows(8)
            body[1] |= 1
        out += body + w.raw(4)
    used = w.at
    w.rows(2)
    out += mesh[used:w.at]
    w.raw(4)
    _, wide = w.get("HB")
    corners = w.block()
    stride, points = w.get("2I")
    places = w.block()
    _, uvs, again, full, fine = w.get("H4I")
    normals, coords = w.block(), w.block()
    _, varies, each, _, third, two = w.get("H5I")
    weights = w.block()
    if fine == 1 and len(normals) == 16 * points:  # a model saved with extra precision: this game's own never are
        normals, fine = coarser(normals), 0
    elif len(normals) == 4 * points:
        normals = wider(normals)
    if full == 1 and len(coords) == 8 * uvs * points:
        try:
            coords, full = b"".join(struct.pack("<e", x) for x, in struct.iter_unpack("<f", coords)), 0
        except OverflowError:
            raise odd from None
    if (stride, len(places), again, third, full, fine, varies, two) != (12, 12 * points, points, points, 0, 0, 0, 0) or wide not in (2, 4) \
            or len(normals) != 8 * points or len(coords) != 4 * uvs * points or each not in (4, 8) or len(weights) != 2 * each * points:
        raise odd
    if each == 8:
        slim = bytearray(8 * points)
        for i in range(4):
            slim[i::8], slim[4 + i::8] = weights[i::16], weights[8 + i::16]
        more = [i for i in range(points) if weights[16 * i + 12:16 * i + 16] != b"\0\0\0\0"]
        for i in more:  # this form has room for 4 bones per point: the 4 that pull hardest, together as strong as before
            row = weights[16 * i:16 * i + 16]
            best = sorted(range(8), key=lambda k: -row[8 + k])[:4]
            whole, kept = sum(row[8:]), sum(row[8 + k] for k in best)
            pull = [row[8 + k] * whole // kept for k in best]
            pull[0] += whole - sum(pull)
            slim[8 * i:8 * i + 8] = bytes([row[k] for k in best] + pull)
        weights = bytes(slim)
    paint = b""
    if w.raw(14) != struct.pack("<H3I", 1, 0, 4, 0):  # more than one row of bones per point
        raise odd
    if mesh[w.at:w.at + 10] == struct.pack("<H2I", 1, 4, points):  # a colour per point
        w.get("H2I")
        paint = w.block()
        if len(paint) != 4 * points:
            raise odd
        # none counts as white. This game's own 14 models that were looked at have none, so a few stray ones are left out
        if sum(paint[i:i + 4] != b"\xff\xff\xff\xff" for i in range(0, len(paint), 4)) * 1000 <= points:
            paint = b""
    end = w.raw(10)
    left = mesh[w.at:]  # a tool that made the file shorter can leave its old last bytes behind
    if end != b"\0\0\0\0\1\1\0\0\0\0" or left and (len(left) != 4 * points or left != mesh[w.at - len(left):w.at]):
        raise odd
    table, size = geometry_table(len(corners) // wide, wide, uvs, points, bool(paint))
    beside = places + normals + coords + paint + weights + corners
    if size != len(beside):
        raise odd
    out += struct.pack("<I", size + 109) + struct.pack("<3Iq", BESIDE, size, size, 0) + table + end[4:]
    return bytes(out), beside


def coarser(directions):
    """16 bytes of direction per point → 8. Compared 2026-12-25 with a coarse model at 3,014 shared points: 75 % of the numbers at most one
    step (of 127) off, the signs right, the rest a shape that differs."""
    return bytes(max(-127, min(127, round(x * 127 / 32767))) & 255 for x, in struct.iter_unpack("<h", directions))


def with_model(pkg):
    """A package with one SkeletalMesh among its parts → (the same with the model in the PS5's form, its geometry)."""
    header, = struct.unpack_from("<I", pkg, 20)
    first, end, graph, size = struct.unpack_from("<4i", pkg, 44)
    if not 0 < first < end or (end - first) % 72 or end > len(pkg):
        raise No(DAMAGED)
    body, out, beside = graph + size, bytearray(pkg), None
    parts = sorted((*struct.unpack_from("<2Q", pkg, at), at) for at in range(first, end, 72))
    if parts[0][0] != header or any(a[0] + a[1] != b[0] for a, b in zip(parts, parts[1:])) or sum(parts[-1][:2]) - header + body != len(pkg):
        raise No(DAMAGED)
    del out[body:]
    for start, length, at in parts:
        data = pkg[start - header + body:start - header + body + length]
        if pkg[at + 32:at + 40] == MODEL:
            if beside is not None:
                raise No("has two models in one file, and I can't convert that yet")
            data, beside = model(data)
        struct.pack_into("<2Q", out, at, len(out) - body + header, len(data))
        out += data
    return bytes(out), beside


def sizes_in(data, sizes, version=3):
    """The container's own list repeats every package's size: {id: (was, is)} → the list with the new ones."""
    p = 16 + struct.unpack_from("<I", data, 12)[0] + (4 if version == 2 else 0)  # one number more in Unreal 4.26's list
    p += 4 + struct.unpack_from("<I", data, p)[0]
    n, = struct.unpack_from("<I", data, p)
    p += 4
    ids, p, out = [data[p + 8 * i:p + 8 * i + 8] for i in range(n)], p + 8 * n + 4, bytearray(data)
    for i, k in enumerate(ids):
        size, = struct.unpack_from("<Q", data, p + 32 * i)
        mark = size >> 56 << 56 if version == 2 else 0  # the 4.26 game's own have a mark in the highest byte
        if k not in sizes or size - mark != sizes[k][0]:
            raise No(DAMAGED)
        struct.pack_into("<Q", out, p + 32 * i, mark | sizes[k][1])
    return bytes(out)


def own_row(pkg):
    """What a list says about a package, read from the package → (parts, steps it loads in, [ids of the packages it needs]).

    Unreal 4.26. Compared 2026-12-25 with 567 entries of right lists, of the game and of mods: parts and steps 567 times the same, needs 566."""
    exports, steps, graph, size = struct.unpack_from("<4i", pkg, 44)
    parts, b, g, p, seen = (steps - exports) // 72, pkg[steps:graph], pkg[graph:graph + size], 0, 0
    while p < len(b) - 8 * seen:
        first, count = struct.unpack_from("<2I", b, p)
        if first != seen or not count:
            raise No(DAMAGED)
        p, seen = p + 8, seen + count
    n, = struct.unpack_from("<I", g)
    q, needs = 4, []
    for _ in range(n):
        needs.append(g[q:q + 8])
        q += 12 + 8 * struct.unpack_from("<I", g, q + 8)[0]
    if p + 8 * seen != len(b) or seen != 2 * parts or q != len(g):
        raise No(DAMAGED)
    return parts, p // 8, needs


# ---------------------------------------------------------------- a material with an empty picture slot (Unreal 4.26)
NEUTRAL = "/Engine/EngineResources/WhiteSquareTexture", "/Engine/EngineMaterials/BaseFlattenNormalMap"  # white; for a slot "…Normal" no bumps
U64 = (1 << 64) - 1
K0, K1, K2 = 0xC3A5C85C97CB3127, 0xB492B66FBE98F273, 0x9AE16A3B2F90404F


def city64(s):
    """CityHash64, Google's published function: Unreal makes its numbers for packages and their parts with it."""
    def q(i):
        return struct.unpack_from("<Q", s, i)[0]

    def turn(v, by):
        v &= U64
        return (v >> by | v << 64 - by) & U64

    def mixed(v):
        return v ^ v >> 47

    def two(u, v, mul=0x9DDFEA08EB382D69):
        a = mixed((u ^ v) * mul & U64)
        return mixed((v ^ a) * mul & U64) * mul & U64

    def back(v):
        return int.from_bytes((v & U64).to_bytes(8, "little"), "big")

    def four(i, a, b):
        a = a + q(i) & U64
        b, c = turn(b + a + q(i + 24), 21), a
        a = a + q(i + 8) + q(i + 16) & U64
        return a + q(i + 24) & U64, b + turn(a, 44) + c & U64
    n = len(s)
    mul = K2 + 2 * n & U64
    if n < 8:
        if n >= 4:
            return two(n + (struct.unpack_from("<I", s)[0] << 3), struct.unpack_from("<I", s, n - 4)[0], mul)
        return mixed((s[0] + (s[n >> 1] << 8)) * K2 & U64 ^ (n + (s[-1] << 2)) * K0 & U64) * K2 & U64 if n else K2
    if n <= 16:
        a, b = q(0) + K2 & U64, q(n - 8)
        return two(turn(b, 37) * mul + a & U64, (turn(a, 25) + b) * mul & U64, mul)
    if n <= 32:
        a, b, c, d = q(0) * K1 & U64, q(8), q(n - 8) * mul & U64, q(n - 16) * K2 & U64
        return two(turn(a + b, 43) + turn(c, 30) + d & U64, a + turn(b + K2, 18) + c & U64, mul)
    if n <= 64:
        a, b, c, d = q(0) * K2 & U64, q(8), q(n - 24), q(n - 32)
        e, f, g, h = q(16) * K2 & U64, q(24) * 9 & U64, q(n - 8), q(n - 16) * mul & U64
        u, v = turn(a + g, 43) + (turn(b, 30) + c) * 9 & U64, (a + g & U64 ^ d) + f + 1 & U64
        w, x = back((u + v) * mul) + h & U64, turn(e + f, 42) + c & U64
        y, z = (back((v + w) * mul) + g) * mul & U64, e + f + c & U64
        a = back((x + z) * mul + y) + b & U64
        return mixed((z + a) * mul + d + h & U64) * mul + x & U64
    x, y = q(n - 40), q(n - 16) + q(n - 56) & U64
    z = two(q(n - 48) + n & U64, q(n - 24))
    v, w, x = four(n - 64, n, z), four(n - 32, y + K1 & U64, x), x * K1 + q(0) & U64
    for i in range(0, (n - 1) // 64 * 64, 64):
        x, y = turn(x + y + v[0] + q(i + 8), 37) * K1 & U64, turn(y + v[1] + q(i + 48), 42) * K1 & U64
        x, y, z = x ^ w[1], y + v[0] + q(i + 40) & U64, turn(z + w[0], 33) * K1 & U64
        v, w = four(i, v[1] * K1 & U64, x + w[0] & U64), four(i + 32, z + w[1] & U64, y + q(i + 16) & U64)
        z, x = x, z
    return two(two(v[0], w[0]) + mixed(y) * K1 + z & U64, two(v[1], w[1]) + x & U64)


def package_id(path):
    return struct.pack("<Q", city64(path.lower().encode("utf-16-le")))


def part_id(path):
    """The number of the one thing in a package that has the package's own name (2 on top = in another package)."""
    return struct.pack("<Q", city64(f"{path}/{path.rsplit('/', 1)[-1]}".lower().encode("utf-16-le")) & (1 << 62) - 1 | 2 << 62)


def class_id(path):
    """Unreal's number for one of its own types, /Script/Module/Name (1 on top)."""
    return struct.pack("<Q", city64(path.lower().encode("utf-16-le")) & (1 << 62) - 1 | 1 << 62)


def filled(pkg, nowhere):
    """A material whose picture slot points at a package in `nowhere` → (the same with a neutral picture there, {old id: new id}).

    An empty slot shows what the material below it has, and in PPSA08668 that list ends in Unreal's own DefaultTexture: a grey checkerboard
    (2026-12-26: one of about 25 materials that models use had such a slot, in the mod with the grey part). Nothing moves: a number for a number. The old
    name stays in the list of names, where nothing uses it. Two slots that would get the same picture: left alone."""
    gone = [n for n in own_row(pkg)[2] if n in nowhere] if MATERIAL in pkg else []
    if not gone:
        return pkg, {}
    known, (first, end, _, graph, size) = words(pkg), struct.unpack_from("<5i", pkg, 40)
    paths = {package_id(w): w for w in known if w.startswith("/")}
    at = {pkg[x:x + 8]: (x - first) // 8 for x in range(first, end, 8)}
    where = {at.get(part_id(paths[n])): n for n in gone if n in paths}
    place = {w: i for i, w in enumerate(known)}
    tag = [struct.pack("<4I", place.get(a, U64 >> 32), 0, place.get(b, U64 >> 32), 0) for a, b in (("Name", "NameProperty"), ("ParameterValue", "ObjectProperty"))]
    slot, p, change = "", spot(pkg)[3], {}
    while p < len(pkg) - 28:
        if pkg[p:p + 16] == tag[0]:
            i, = struct.unpack_from("<I", pkg, p + 25)
            slot = known[i] if i < len(known) else ""
        elif pkg[p:p + 16] == tag[1]:
            n = where.get(-struct.unpack_from("<i", pkg, p + 25)[0] - 1)
            if n:
                change[n] = NEUTRAL["normal" in slot.lower()]
        p += 1
    new = {n: package_id(path) for n, path in change.items()}
    if not new or len(set(new.values())) < len(new) or set(new.values()) & set(own_row(pkg)[2]):
        return pkg, {}
    out, q = bytearray(pkg), graph + 4
    for n, path in change.items():
        struct.pack_into("8s", out, first + 8 * at[part_id(paths[n])], part_id(path))
    while q < graph + size:
        n, steps = pkg[q:q + 8], struct.unpack_from("<I", pkg, q + 8)[0]
        if n in new:
            struct.pack_into("8s", out, q, new[n])
            for x in range(steps):
                struct.pack_into("<I", out, q + 12 + 8 * x, 0xFFFFFFFF)  # after the last step of that package, whatever their number
        q += 12 + 8 * steps
    return bytes(out), new


def one_step(pkg):
    """A package that needs no others, loaded in one step instead of several: the game's own never have more than two."""
    parts, steps, needs = own_row(pkg)
    if needs or steps == 1:
        return pkg
    at, graph = struct.unpack_from("<2i", pkg, 48)
    out = bytearray(pkg[:at] + struct.pack("<2I", 0, 2 * parts) + pkg[at + 8 * steps:])
    struct.pack_into("<i", out, 52, graph - 8 * (steps - 1))
    return bytes(out)


def own_list(number, packages):
    """{id: package} → a container's list as Unreal 4.26 has it, made from the packages themselves."""
    rows, needs, n = b"", b"", len(packages)
    for i, pkg in enumerate(packages.values()):
        parts, steps, need = own_row(pkg)
        rows += struct.pack("<Q6I", len(pkg), parts, steps, 0, 0xFFFFFFFF, len(need), 32 * (n - i) - 24 + len(needs) if need else 0)
        needs += b"".join(need)
    b = (number + struct.pack("<4I", n, 0, 0, 8) + struct.pack("<Q", 0xC1640000) + struct.pack("<I", n) + b"".join(packages)
         + struct.pack("<I", len(rows + needs)) + rows + needs + bytes(12))
    return b + bytes(-len(b) % BLOCK)


def listed(toc, base, new):
    """A mod without pictures or models whose list is wrong, or that is packed (the game has no unpacker for Oodle) → the same with a list
    made from the packages, unpacked."""
    keep = [i for i in range(len(toc.ids)) if toc.kind(i) != HEADER]
    if any(toc.kind(i) != PACKAGE for i in keep):
        raise No(CRASHES)
    try:
        done = {toc.ids[i][:8]: one_step(new[i]) for i in keep}
    except ERRORS:
        raise No(CRASHES) from None
    number = hashlib.sha1(b"".join(done) + b"".join(done.values())).digest()[:8]
    ids = [toc.ids[i] for i in keep] + [number + bytes(3) + bytes([HEADER])]
    toc.folder = b""  # its places in the container changed; the game goes by the ids
    write(base, toc, ids, number, [*done.values(), own_list(number, done)], 2)


def write(base, toc, ids, number, chunks, version=3):
    """version 2 (Unreal 4.26 games, seen 2026-12-25) knows no parts: the game's own have zeros there."""
    where, blocks, metas, at, pos = [], [], [], 0, 0
    with open(base + ".ucas", "wb") as fh:
        for data in chunks:
            where.append(at.to_bytes(5, "big") + len(data).to_bytes(5, "big"))
            for i in range(0, len(data), BLOCK):
                piece = data[i:i + BLOCK]
                fh.write(bytes(-pos % 16))
                pos += -pos % 16
                blocks.append(pos.to_bytes(5, "little") + len(piece).to_bytes(3, "little") * 2 + b"\0")
                fh.write(piece)
                pos, at = pos + len(piece), at + BLOCK
            metas.append(hashlib.sha1(data).digest() + bytes(META - 20))
    head = bytearray(toc.head)
    head[16] = version
    struct.pack_into("<9I", head, 20, len(head), len(ids), len(blocks), 12, 0, 32, BLOCK, len(toc.folder), int(version > 2))
    if version < 3:
        head[84:] = bytes(len(head) - 84)
    head[56:64], head[80] = number, 8
    with open(base + ".utoc", "wb") as fh:
        fh.write(bytes(head) + b"".join(ids) + b"".join(where) + b"".join(blocks) + toc.folder + b"".join(metas))


class Pieces:
    """The pieces of a container as a list that is not in memory: read when asked for, changed ones kept in a file."""

    def __init__(self, count, read, keep):
        self.where, self.read, self.keep = [None] * count, read, keep

    def __len__(self):
        return len(self.where)

    def __getitem__(self, i):
        if self.where[i] is None:
            return self.read(i)
        self.keep.seek(self.where[i][0])
        return self.keep.read(self.where[i][1])

    def __setitem__(self, i, data):
        self.where[i] = self.keep.seek(0, 2), len(data)
        self.keep.write(data)

    def append(self, data):
        self.where.append(None)
        self[len(self) - 1] = data


def once(toc, new):
    """Some mods hold the same piece two or three times (seen 2026-12-25) → every piece once."""
    first = {}
    for i, k in enumerate(toc.ids):
        if toc.kind(i) != HEADER and new[first.setdefault(k, i)] != new[i]:
            raise No("holds two different versions of one file")
        first.setdefault(k, i)
    toc.ids, toc.where = list(first), [toc.where[i] for i in first.values()]
    toc.folder, toc.names = b"", {}  # counts places; the game goes by the ids


def convert(path, base, anyway=False, ps5=False, old=False):
    """One .utoc with its .ucas → base.utoc and base.ucas for the PS4. → {files, unknown}.

    ps5: only pictures change, all else goes over as it is; without pictures nothing is written. → {pictures, left}
    old: the game's own containers are of version 2 (Unreal 4.26), so a mod in a newer one is made version 2.
    """
    toc = Toc(path)
    if sum(size for _, size in toc.where) > MAX_RAW:
        raise No("is too large to convert here")
    with open(path[:-4] + ("ucas" if path.endswith("utoc") else "UCAS"), "rb") as fh, tempfile.TemporaryFile(dir=os.path.dirname(os.path.abspath(base))) as keep:
        def pieces():
            return Pieces(len(toc.ids), lambda i: toc.read(fh, i), keep)
        if ps5 and len(set(toc.ids)) < len(toc.ids):
            once(toc, pieces())
        return changed(toc, base, pieces(), anyway, ps5, old)


def changed(toc, base, new, anyway, ps5, old=False):
    place, sizes, unknown = {k: i for i, k in enumerate(toc.ids)}, {}, []
    pictures, models, more, packed = 0, 0, [], ps5 and (old or toc.version == 2)
    for i, k in enumerate(toc.ids):
        if toc.kind(i) != PACKAGE:
            continue
        pkg = done = new[i]
        _, row, exports, _ = spot(pkg)
        kinds = {pkg[row + 72 * x + 32:row + 72 * x + 40] for x in range(exports)}
        if kinds == {TEXTURE} and exports == 1:
            bulk = place.get(k[:11] + bytes([BULK]))
            done, big = picture(in_steps(pkg) if packed else pkg, None if bulk is None else new[bulk], ps5, packed)
            pictures += 1
            if bulk is not None:
                new[bulk] = big
            elif big is not None:
                more.append(k[:11] + bytes([BULK]))
                new.append(big)
        elif packed and MODEL in kinds:
            if k[:11] + bytes([BULK]) in place:
                size = len(new[place[k[:11] + bytes([BULK])]])
                raise No(DONE if struct.pack("<I3Iq", size + 109, BESIDE, size, size, 0) in pkg else "has a model in a form I don't know")
            done, big = with_model(pkg)
            models += 1
            more.append(k[:11] + bytes([BULK]))
            new.append(big)
        elif kinds != {MODEL} and (not ps5 or TEXTURE in kinds):
            unknown.append(toc.names.get(i, k.hex()).rsplit("/", 1)[-1])
        if done is not pkg:
            new[i] = done
        sizes[k[:8]] = len(pkg), len(done)
    if not sizes:
        raise No("holds no models or pictures")
    if ps5 and not pictures and not models:
        lists = [i for i in range(len(toc.ids)) if toc.kind(i) == HEADER]
        if not packed:
            [new[i] for i in lists]  # one that can't be unpacked is refused here
        wrong = packed and (toc.packed() or toc.version != 2)
        try:
            if packed and not wrong:
                sizes_in(new[lists[0]], sizes, toc.version)
        except ERRORS:  # seen 2026-12-25: a mod whose list leaves the sizes at 0 crashed the game at its start; with the right ones it worked
            wrong = True
        if wrong:
            listed(toc, base, new)
        return {"pictures": 0, "left": len(unknown), **({"listed": True} if wrong else {})}
    if unknown and not anyway and not ps5:
        raise No(f"holds {len(unknown)} file(s) that are no model or picture, such as {unknown[0]}. Those can be made for the PC only")
    lists = [i for i in range(len(toc.ids)) if toc.kind(i) == HEADER]
    if len(lists) != 1:
        raise No(DAMAGED)
    one, ids = lists[0], list(toc.ids)
    try:
        if packed and toc.version != 2 or new[one][:8] != toc.id or toc.ids[one][:8] != toc.id:
            raise No(DAMAGED)
        new[one] = sizes_in(new[one], sizes, toc.version)
    except ERRORS:
        if not packed:
            raise
        new[one] = own_list(toc.id, {k[:8]: new[i] for i, k in enumerate(toc.ids) if toc.kind(i) == PACKAGE})
    number = hashlib.sha1(b"".join(hashlib.sha1(new[i]).digest() for i in range(len(toc.ids))) + b"".join(ids)).digest()[:8]
    new[one], ids[one] = number + new[one][8:], number + ids[one][8:]
    ids += more  # at the end, as in new: the folder list counts places
    write(base, toc, ids, number, new, 2 if packed else 3)
    return {"pictures": pictures + models, "left": len(unknown)} if ps5 else {"files": len(sizes), "unknown": len(unknown)}


# ---------------------------------------------------------------- the .pak next to a container
class Pak:
    """A small .pak as Unreal 4.26 writes it (version 11): a mod's settings and its list of contents (AssetRegistry.bin).

    A PC mod packs those with Oodle. A console game can be built without the unpacker: then the list is not there and
    the mod does nothing, without any message (read in a PS5 game's program 2026-12-25). plain() stores them unpacked;
    names, places in the lists and their hashes stay as they are."""
    MARK, ENTRY = struct.pack("<2I", 0x5A6F12E1, 11), struct.Struct("<QQQI20s")

    def __init__(self, b):
        self.b, foot = b, len(b) - 221
        if foot < 0 or b[foot + 17:foot + 25] != self.MARK:
            raise No(DAMAGED)
        self.foot, (at, size) = b[foot:], struct.unpack_from("<2Q", b, foot + 25)
        if b[foot + 16]:
            raise No("is locked with a key")
        index = self.part(at, size, b[foot + 41:foot + 61])
        self.methods = ["None"] + [b[foot + 61 + 32 * i:foot + 93 + 32 * i].rstrip(b"\0").decode("latin1").capitalize() for i in range(5)]
        n, = struct.unpack_from("<i", index)
        if not 0 < n < 4096:
            raise No(DAMAGED)
        self.top, p, self.lists = index[:n + 16], n + 16, []  # the folder it stands for, number of files, seed of the hashes
        for _ in range(2):  # a list by hash and a list by folder; each may be missing
            there, = struct.unpack_from("<I", index, p)
            p += 4
            self.lists.append(self.part(*struct.unpack_from("<2Q", index, p), index[p + 16:p + 36]) if there else None)
            p += 36 if there else 0
        size, = struct.unpack_from("<i", index, p)
        self.packed, p = index[p + 4:p + 4 + size], p + 4 + size
        if size < 0 or index[p:] != bytes(4):  # files listed in the older way
            raise No(DAMAGED)
        self.spots = [self.places(x, by_hash) if x else [] for x, by_hash in zip(self.lists, (True, False))]
        self.files = {at: self.entry(at) for at in sorted({v for x in self.spots for _, v in x})}

    def part(self, at, size, digest):
        got = self.b[at:at + size]
        if len(got) != size or hashlib.sha1(got).digest() != digest:
            raise No(DAMAGED)
        return got

    @staticmethod
    def places(b, by_hash):
        """→ [(where in b a file's place stands, that place)]"""
        def number(p):
            n, = struct.unpack_from("<i", b, p)
            if not 0 <= n <= len(b):
                raise No(DAMAGED)
            return n, p + 4

        def word(p):
            n, = struct.unpack_from("<i", b, p)
            return p + 4 + (n if n >= 0 else -2 * n)
        out, p = [], 0
        if by_hash:
            n, p = number(p)
            out, p = [p + 12 * i + 8 for i in range(n)], p + 12 * n
        folders, p = number(p)
        for _ in range(folders):
            files, p = number(word(p))
            for _ in range(files):
                p = word(p)
                out.append(p)
                p += 4
        if p != len(b):
            raise No(DAMAGED)
        out = [(q, struct.unpack_from("<i", b, q)[0]) for q in out]
        if any(v < 0 for _, v in out):
            raise No(DAMAGED)
        return out

    def entry(self, p):
        """→ (where the file starts, its real size, how it is packed)"""
        flags, = struct.unpack_from("<I", self.packed, p)
        p += 8 if flags & 63 == 63 else 4
        at, = struct.unpack_from("<I" if flags >> 31 else "<Q", self.packed, p)
        p += 4 if flags >> 31 else 8
        real, = struct.unpack_from("<I" if flags >> 30 & 1 else "<Q", self.packed, p)
        if flags >> 22 & 1:
            raise No("is locked with a key")
        return at, real, flags >> 23 & 63

    def read(self, at, real, how):
        _, small, size, method, digest = self.ENTRY.unpack_from(self.b, at)
        p, blocks = at + 48, [(53, 53 + small)]
        if (size, method) != (real, how) or how >= len(self.methods):
            raise No(DAMAGED)
        if how:
            n, = struct.unpack_from("<I", self.b, p)
            if 16 * n > len(self.b):
                raise No(DAMAGED)
            blocks, p = [struct.unpack_from("<2Q", self.b, p + 4 + 16 * i) for i in range(n)], p + 4 + 16 * n
        locked, step = struct.unpack_from("<BI", self.b, p)
        if locked or hashlib.sha1(self.b[p + 5:p + 5 + small]).digest() != digest:
            raise No(DAMAGED)
        out = []
        for start, end in blocks:
            data, left = self.b[at + start:at + end], real - sum(map(len, out))
            out.append(opened(data, min(step or left, left), self.methods[how]))
        out = b"".join(out)
        if len(out) != real:
            raise No(DAMAGED)
        return out

    def plain(self):
        """→ the same .pak with nothing packed, or None: it already is."""
        if not any(how for _, _, how in self.files.values()):
            return None
        if sum(real for _, real, _ in self.files.values()) > 256 << 20:
            raise No("is too large to convert here")
        out, packed, moved = b"", b"", {}
        for old, (at, real, how) in self.files.items():
            data = self.read(at, real, how)
            moved[old] = len(packed)
            packed += struct.pack("<3I", 7 << 29, len(out), real)
            out += self.ENTRY.pack(0, real, real, 0, hashlib.sha1(data).digest()) + bytes(5) + data
        lists = []
        for b, spots in zip(self.lists, self.spots):
            b = b and bytearray(b)
            for q, old in spots:
                struct.pack_into("<i", b, q, moved[old])
            lists.append(b)
        # the index stands first, the two lists after it
        size = len(self.top) + sum(4 + 36 * (b is not None) for b in lists) + 4 + len(packed) + 4
        index, at, tail = self.top, len(out) + size, b""
        for b in lists:
            index += struct.pack("<I", b is not None)
            if b is not None:
                index += struct.pack("<2Q", at + len(tail), len(b)) + hashlib.sha1(b).digest()
                tail += b
        index += struct.pack("<i", len(packed)) + packed + bytes(4)
        foot = self.foot[:25] + struct.pack("<2Q", len(out), len(index)) + hashlib.sha1(index).digest() + bytes(160)
        return out + index + tail + foot


def opened(data, raw, how):
    if how == "Oodle":
        try:
            import ooz  # noqa: PLC0415 - only the converting needs it
        except ImportError:
            raise No("needs the unpacker 'pyooz', which is not installed here") from None
        unpack = ooz.decompress
    if how == "Zlib":
        unpack = zlib.decompressobj().decompress
    if how in ("Oodle", "Zlib"):
        try:
            return unpack(data, raw)
        except (RuntimeError, zlib.error):
            raise No("holds a piece that can't be unpacked: its maker's program wrote it wrong, or the download is incomplete") from None
    if how != "None":
        raise No(f"is packed with {how}, which I can't open")
    return data


def plain_pak(path, out):
    """→ {"plain": True}: out is path with nothing packed. False: nothing to do."""
    with open(path, "rb") as fh:
        data = Pak(fh.read(MAX_RAW)).plain()
    if data is None:
        return {"plain": False}
    if any(how for _, _, how in Pak(data).files.values()):
        raise No(DAMAGED)
    with open(out, "wb") as fh:
        fh.write(data)
    return {"plain": True}


def run(path, base, anyway=False, ps5=False, pak=False, old=False):
    """convert(), or with pak plain_pak(), in a program of its own."""
    fd, answer = tempfile.mkstemp(prefix="modshuttle-", suffix=".json")  # the Windows app has no output to read
    os.close(fd)
    try:
        flags = [name for name, on in (("--anyway", anyway), ("--ps5", ps5), ("--old", old), ("--pak", pak)) if on]
        done = subprocess.run([*WORKER, path, base, *flags, "--answer=" + answer],
                              capture_output=True, text=True, timeout=900, check=False, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise No("takes too long to convert") from None
    else:
        with open(answer, encoding="utf-8") as fh:
            said = fh.read()
    finally:
        os.remove(answer)
    if done.returncode == 3:
        raise No(json.loads(said)["no"])
    if done.returncode:
        raise No(f"{DAMAGED} (code {(re.findall(r'^([A-Za-z_.]+)(?=:|$)', done.stderr, re.M) or ['stopped'])[-1]} {(re.findall(r'line ([0-9]+)', done.stderr) or [abs(done.returncode)])[-1]})")
    return json.loads(said)


def main(argv):
    code = 0
    try:
        said = plain_pak(*argv[:2]) if "--pak" in argv[2:] else convert(argv[0], argv[1], "--anyway" in argv[2:], "--ps5" in argv[2:], "--old" in argv[2:])
    except No as e:
        step = e.__traceback__
        while step.tb_next:
            step = step.tb_next
        # which check it was: enough to find the reason without the file
        said = {"no": f"{e} (code {step.tb_frame.f_code.co_name} {step.tb_lineno})" if str(e) in (DAMAGED, CRASHES) or "I don't know" in str(e) else str(e)}
        code = 3
    for a in argv[2:]:
        if a.startswith("--answer="):
            with open(a[9:], "w", encoding="utf-8") as fh:
                json.dump(said, fh)
            return code
    print(json.dumps(said))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
