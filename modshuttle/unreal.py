"""Unreal .pak and loose files: PC mods that replace whole files of the game: find each file's twin on the PS4.

Two kinds of download:
- an Unreal Engine .pak holding sound, video, text or settings;
- loose files of any engine, when the PS4 game has files with the same names.

The RUNNING game is asked (GoldHEN's FTP shows it under /mnt/sandbox/<ID>_000/app0) which files it
has. A mod's file is accepted only when the game has that file and both are of the same kind: same
type, same sound format, same number of sounds. Nothing is written to the PS4 here.

Unreal, seen working on the PS4 2026-12-23: GoldHEN's AFR plugin redirects folder LISTINGS too, so
one mod file in <game>/content/paks hides all the game's own paks ("Failed to open descriptor
file"). Unreal also reads engine/content/paks. A pak there called <name>_<N>_p.pak outranks the
game's paks (order +100 x (N+1)) and nothing of the game is hidden or copied.

The pak written here holds only the mod's files, uncompressed. Its index is checked in the tests
against bytes from a real UnrealPak file (version 11). Versions 3-9 follow the older, simpler
index and have not been seen on a PS4.

The old game's data inside a remaster (discimg.pkg, system.bin) is not swapped but merged: old_data.py.

What can't: .uasset / .umap in a .pak (models, pictures, menus, scripts). In a .utoc + .ucas the
models and pictures can: unreal_assets.py.
"""
from __future__ import annotations

import collections
import ftplib
import hashlib
import os
import re
import struct
import zlib

from . import old_data as disc

MAGIC = 0x5A6F12E1
FOLDER, FIRST = "engine/content/paks", 50  # 50: above the game's own patch paks
HEAD = 1 << 20            # enough for the table of a 100 000-voice sound bank
ALIGN = 1 << 16
MAX_MERGE = 256 << 20     # two of these are in memory at once
MAX_FILE, MAX_INDEX, MAX_FOLDERS = 8 << 30, 64 << 20, 3000
ASSET = re.compile(r"\.(uasset|uexp|ubulk|uptnl|umap|ucas|utoc)$", re.I)
# Written per machine and never what a mod is about: the PC's would break the PS4 game.
PC_ONLY = re.compile(r"(^|/)(assetregistry\.bin|globalshadercache[^/]*|shaderassetinfo[^/]*|[^/]*\.(ushaderbytecode|upluginmanifest|upipelinecache))$", re.I)
SOUND = re.compile(r"\.(awb|acb|wem|bnk|hca|adx|at9|wav|ogg|fsb|bank)$", re.I)
MOVIE = re.compile(r"\.(usm|mp4|bk2|bik|webm)$", re.I)
TEXT = re.compile(r"\.(locres|locmeta)$", re.I)
ASSETS = ("holds Unreal models, pictures or scripts inside a .pak, a form I can't convert yet. "
          "Its author can make them for the PS4")


class No(Exception):
    """Why this can't work; reads on after "This mod "."""


class NotRunning(Exception):
    pass


class Choose(Exception):
    def __init__(self, ids):
        super().__init__()
        self.ids = ids


# ---------------------------------------------------------------- reading a pak
class Reader:
    def __init__(self, data):
        self.b, self.p = data, 0

    def u(self, fmt):
        v = struct.unpack_from("<" + fmt, self.b, self.p)
        self.p += struct.calcsize("<" + fmt)
        return v[0] if len(v) == 1 else v

    def text(self):
        n = self.u("i")
        size = n if n >= 0 else -2 * n
        if size > 1 << 16 or self.p + size > len(self.b):
            raise ValueError("bad name")
        raw = self.b[self.p:self.p + size]
        self.p += size
        return raw.decode("latin-1" if n >= 0 else "utf-16-le").rstrip("\0")


Foot = collections.namedtuple("Foot", "version offset size locked tail methods")


def footer(fh, end):
    """→ Foot, or None when this is not an Unreal pak."""
    fh.seek(max(0, end - 300))
    t = fh.read(300)
    i = t.rfind(struct.pack("<I", MAGIC))
    if i < 1 or len(t) - i < 44:
        return None
    version, offset, size = struct.unpack_from("<IQQ", t, i + 4)
    if not 1 <= version <= 11 or offset + size > end:
        return None
    tail = t[i + 44:]
    names = tail[len(tail) % 32:]
    return Foot(version, offset, size, version >= 4 and t[i - 1] == 1, len(tail),
                [names[k:k + 32].rstrip(b"\0").decode("latin-1") for k in range(0, len(names), 32)])


def comp_format(foot):
    return "B" if foot.version == 8 and foot.tail == 128 else "I"  # Unreal 4.22 only


def encoded(data, at):
    r = Reader(data)
    r.p = at
    f = r.u("I")
    if f & 0x3F == 0x3F:
        r.u("I")
    off = r.u("I" if f >> 31 & 1 else "Q")
    raw = r.u("I" if f >> 30 & 1 else "Q")
    return {"off": off, "raw": raw, "comp": f >> 23 & 0x3F, "enc": f >> 22 & 1}


def index(fh, end):
    """→ (Foot, {full path: entry}). Raises ValueError / struct.error on damage, No when locked."""
    foot = footer(fh, end)
    if foot is None:
        raise ValueError("not a pak")
    if foot.locked:
        raise No("is locked with a key")
    if foot.version < 3 or foot.size > MAX_INDEX:
        raise ValueError("unknown pak")
    fh.seek(foot.offset)
    r = Reader(fh.read(foot.size))
    mount, count, out = r.text(), r.u("I"), {}
    if foot.version >= 10:
        r.u("Q")
        if r.u("I"):
            r.u("QQ20s")
        if not r.u("I"):
            raise ValueError("no list of names")
        at, size, _ = r.u("QQ20s")
        n = r.u("I")
        table = r.b[r.p:r.p + n]
        if size > MAX_INDEX:
            raise ValueError("unknown pak")
        fh.seek(at)
        d = Reader(fh.read(size))
        for _ in range(d.u("I")):
            folder = d.text().lstrip("/")
            for _ in range(d.u("I")):
                name, where = d.text(), d.u("i")
                if where >= 0:
                    out[folder + name] = encoded(table, where)
    else:
        for _ in range(count):
            name = r.text()
            off, _, raw = r.u("QQQ")
            comp = r.u(comp_format(foot))
            r.u("20s")
            if comp:
                blocks = r.u("I")  # first: "r.p += 16 * r.u()" would forget the 4 bytes just read
                r.p += 16 * blocks
            enc, _ = r.u("BI")
            out[name] = {"off": off, "raw": raw, "comp": comp, "enc": enc & 1}
    return foot, {re.sub(r"^(\.\./)+", "", mount + name).lstrip("/"): e for name, e in out.items()}


def chunks(fh, foot, e):
    """A file's bytes, piece by piece."""
    if e["enc"]:
        raise No("is locked with a key")
    if e["raw"] > MAX_FILE:
        raise No("holds a file larger than 8 GB")
    fixed, left = 24 + struct.calcsize("<" + comp_format(foot)) + 20, e["raw"]
    if not e["comp"]:
        fh.seek(e["off"] + fixed + 5)
        while left:
            b = fh.read(min(left, HEAD))
            if not b:
                raise ValueError("cut off")
            left -= len(b)
            yield b
        return
    if (foot.methods[e["comp"] - 1] if foot.version >= 8 else {1: "Zlib", 2: "Gzip"}.get(e["comp"], "?")) not in ("Zlib", "Gzip"):
        raise No("is packed with a method I can't open (Oodle)")
    fh.seek(e["off"] + fixed)
    n = struct.unpack("<I", fh.read(4))[0]
    if n > e["raw"] // 1024 + 2:
        raise ValueError("bad block list")
    table = struct.unpack(f"<{2 * n}Q", fh.read(16 * n))
    for a, b in zip(table[::2], table[1::2]):
        fh.seek(a + (e["off"] if foot.version >= 5 else 0))
        data = zlib.decompressobj(47).decompress(fh.read(b - a), left + 1)
        left -= len(data)
        if left < 0:
            break
        yield data
    if left:
        raise ValueError("wrong size")


def is_pak(path):
    with open(path, "rb") as fh:
        return footer(fh, os.path.getsize(path)) is not None


def names(path):
    """Full lower-case names in a pak; [] when they can't be read."""
    try:
        with open(path, "rb") as fh:
            return sorted(n.lower() for n in index(fh, os.path.getsize(path))[1])
    except (No, ValueError, IndexError, struct.error, OSError):
        return []


def kind_of(paths):
    """→ letter of the page's KINDS for what most of these files are."""
    found = collections.Counter("S" if SOUND.search(p) else "V" if MOVIE.search(p) else "U" if TEXT.search(p) else "" for p in paths)
    return found.most_common(1)[0][0] if found else ""


# ---------------------------------------------------------------- writing a pak
def text(t):
    raw = t.encode("ascii", "ignore")
    return struct.pack("<i", len(t) + 1) + raw + b"\0" if len(raw) == len(t) else \
        struct.pack("<i", -len(t) - 1) + t.encode("utf-16-le") + b"\0\0"


def name_hash(rel, seed):
    h = (0xCBF29CE484222325 + seed) & (1 << 64) - 1
    for b in rel.lower().encode("utf-16-le"):
        h = (h ^ b) * 0x100000001B3 & (1 << 64) - 1
    return h


def name_tables(rows, seed):
    """[(name below the mount, position in the entry table)] → (hash table, folder table) of version 11."""
    folders = {"/": []}
    for rel, at in rows:
        folder, _, name = rel.rpartition("/")
        parts = folder.split("/") if folder else []
        for i in range(1, len(parts) + 1):
            folders.setdefault("/".join(parts[:i]) + "/", [])
        folders[folder + "/"].append((name, at))
    hashes = struct.pack("<I", len(rows)) + b"".join(struct.pack("<Qi", name_hash(r, seed), at) for r, at in rows) + bytes(4)
    full = struct.pack("<I", len(folders)) + b"".join(
        text(f) + struct.pack("<I", len(found)) + b"".join(text(n) + struct.pack("<i", at) for n, at in found)
        for f, found in folders.items())
    return hashes, full


def main_index(mount, count, seed, start, hashes, full, table):
    """Version 11's index; `start` = where it will stand, the two name tables come right behind it."""
    def make(at):
        return b"".join((text(mount), struct.pack("<IQ", count, seed),
                         struct.pack("<IQQ", 1, at, len(hashes)), hashlib.sha1(hashes).digest(),
                         struct.pack("<IQQ", 1, at + len(hashes), len(full)), hashlib.sha1(full).digest(),
                         struct.pack("<I", len(table)), table, bytes(4)))
    return make(start + len(make(0)))


def write_pak(path, files, foot):
    """files = [(full path, size, pieces)] → a pak of the same version as the game's own."""
    if foot.version == 10:
        raise No("is for a game with a rare Unreal version (pak 10) that I can't write")
    top = os.path.commonpath([os.path.dirname(n) or "." for n, _, _ in files]) if all("/" in n for n, _, _ in files) else ""
    mount, cut = "../../../" + (top + "/" if top else ""), len(top) + 1 if top else 0
    comp, table, rows, old = comp_format(foot), b"", [], []
    with open(path, "wb") as out:
        for name, size, pieces in files:
            out.write(bytes(-out.tell() % ALIGN))
            off, sha, done = out.tell(), hashlib.sha1(), 0
            blank = struct.pack("<QQQ" + comp, 0, size, size, 0) + bytes(25)
            out.write(blank)
            for b in pieces:
                sha.update(b)
                out.write(b)
                done += len(b)
            if done != size:
                raise ValueError("wrong size")
            end = out.tell()
            out.seek(off + len(blank) - 25)
            out.write(sha.digest())
            out.seek(end)
            rows.append((name[cut:], len(table)))
            small = off < 1 << 32 and size < 1 << 32
            table += struct.pack("<III", 7 << 29, off, size) if small else struct.pack("<IQQ", 0, off, size)
            old.append(text(name[cut:]) + struct.pack("<QQQ" + comp, off, size, size, 0) + sha.digest() + bytes(5))
        start = out.tell()
        if foot.version == 11:
            seed = zlib.crc32(os.path.basename(path).lower().encode("utf-16-le"))
            hashes, full = name_tables(rows, seed)
            main = main_index(mount, len(rows), seed, start, hashes, full, table)
        else:
            main, hashes, full = text(mount) + struct.pack("<I", len(old)) + b"".join(old), b"", b""
        out.write(main + hashes + full)
        out.write(bytes(17 if foot.version >= 7 else 1 if foot.version >= 4 else 0)
                  + struct.pack("<IIQQ", MAGIC, foot.version, start, len(main)) + hashlib.sha1(main).digest() + bytes(foot.tail))


# ---------------------------------------------------------------- is it the same kind of file?
def sound(b):
    """Name of the sound format at the start of b, or None."""
    m = bytes(x & 0x7F for x in b[:256])
    if m[:4] == b"HCA\0":
        at = m.find(b"ciph")
        locked = at >= 0 and b[at + 4:at + 6] not in (b"\0\0", b"\0\1")
        return "HCA, locked" if locked else "HCA"
    if b[:2] == b"\x80\0":
        return "ADX"
    if b[:4] in (b"RIFF", b"RIFX"):
        at = b.find(b"fmt ", 0, 4096)
        return f"RIFF {struct.unpack_from('<H', b, at + 8)[0]:x}" if 0 < at < len(b) - 10 else "RIFF"
    return None


def looks(b):
    """What must be equal before one file may stand in for another."""
    if b[:4] == b"AFS2" and len(b) > 16:
        width, ids, count = b[5], struct.unpack_from("<H", b, 6)[0], struct.unpack_from("<I", b, 8)[0]
        align, at = struct.unpack_from("<H", b, 12)[0] or 1, 16 + count * ids
        first = -(-int.from_bytes(b[at:at + width], "little") // align) * align
        return f"{count} sounds, {sound(b[first:first + 256]) or 'unknown format'}"
    if sound(b):
        return sound(b)
    if b[:4] == b"BKHD" and len(b) > 12:
        at = b.find(b"RIFF")
        return f"Wwise bank {struct.unpack_from('<I', b, 8)[0]}" + (f", {sound(b[at:at + 4096])}" if at > 0 else "")
    if b[4:8] == b"ftyp":
        return "MP4"
    if b[:2] in (b"\xff\xfe", b"\xfe\xff") or not re.search(rb"[\0-\x08\x0e-\x1a]", b[:4096]):
        return "text"
    return "type " + b[:4].hex()


def start_of(pieces):
    out = b""
    for b in pieces:
        out += b
        if len(out) >= HEAD:
            break
    return out[:HEAD]


# ---------------------------------------------------------------- the running game
class Remote:
    """A file on the PS4, read a piece at a time. Each piece is its own connection: the
    small FTP server has no other way to stop halfway a file."""

    def __init__(self, connect, path):
        self.connect, self.path, self.at = connect, path, 0

    def seek(self, at):
        self.at = at

    def read(self, n):
        ftp, out = self.connect(), bytearray()
        try:
            ftp.voidcmd("TYPE I")
            line = ftp.transfercmd("RETR " + self.path, rest=self.at or None)
            try:
                while len(out) < n:
                    b = line.recv(min(1 << 18, n - len(out)))
                    if not b:
                        break
                    out += b
            finally:
                line.close()
        finally:
            ftp.close()
        self.at += len(out)
        return bytes(out)


class Game:
    """The files of the game that is running now."""

    def __init__(self, connect, tid):
        self.connect, self.root, self.tid = connect, None, tid
        for name, folder, _ in self.ls("/mnt/sandbox"):
            if folder and re.fullmatch(re.escape(tid) + r"_\d+", name):
                self.root = f"/mnt/sandbox/{name}/app0"
        if not self.root:
            raise NotRunning
        self._paks = self._loose = None
        self.unread, self.why = 0, ""

    def ls(self, path):
        ftp, rows, out = self.connect(), [], []
        try:
            ftp.cwd(path)
            ftp.retrlines("LIST", rows.append)
        except ftplib.error_perm:
            return []
        finally:
            ftp.close()
        for r in rows:
            p = r.split(None, 8)
            if len(p) == 9 and p[8] not in (".", ".."):
                out.append((p[8], r[0] == "d", int(p[4]) if p[4].isdigit() else 0))
        return out

    def paks(self):
        """→ {lower-case path: (path on the PS4, Foot, entry)} for everything in the game's Unreal paks."""
        if self._paks is None:
            self._paks, signed = {}, False
            for top, folder, _ in self.ls(self.root):
                for name, inner, size in self.ls(f"{self.root}/{top}/content/paks") if folder else []:
                    signed = signed or name.lower().endswith(".sig")
                    if inner or not name.lower().endswith(".pak"):
                        continue
                    path = f"{self.root}/{top}/content/paks/{name}"
                    try:
                        foot, found = index(Remote(self.connect, path), size)
                    except (No, ValueError, IndexError, struct.error, OSError, EOFError, ftplib.Error) as e:
                        # The PS4's FTP server can't read far into a file over 4 GB: go on with the others.
                        self.unread, self.why = self.unread + 1, f"{name}: {e or type(e).__name__}"
                        continue
                    self._paks.update({n.lower(): (path, foot, e) for n, e in found.items()})
            if self.unread and not self._paks:
                raise OSError(f"none of the game's packs could be read ({self.why})")
            if signed:
                raise No("can't be added: this game only accepts packs signed by its maker")
        return self._paks

    def loose(self):
        """→ {lower-case path below app0: path below app0}."""
        if self._loose is None:
            self._loose, todo, seen = {}, [""], 0
            while todo:
                here, seen = todo.pop(), seen + 1
                if seen > MAX_FOLDERS:
                    raise No("is for a game with too many folders to search")
                for name, folder, _ in self.ls(f"{self.root}/{here}".rstrip("/")):
                    path = f"{here}/{name}".lstrip("/")
                    if folder:
                        todo.append(path)
                    else:
                        self._loose[path.lower()] = path
        return self._loose

    def start(self, path):
        """The first bytes of a file in a pak or beside it."""
        if path in self.paks():
            where, foot, e = self.paks()[path]
            try:
                return start_of(chunks(Remote(self.connect, where), foot, e))
            except No:
                raise No(f"can't be checked: the game's own {os.path.basename(path)} is locked or packed in an unknown way") from None
        return Remote(self.connect, f"{self.root}/{self.loose()[path]}").read(HEAD)


    def whole(self, path):
        """All of a file in a pak. Uncompressed = one connection, not one per megabyte."""
        where, foot, e = self.paks()[path]
        fh = Remote(self.connect, where)
        if e["enc"] or e["comp"] or e["raw"] > MAX_MERGE:
            raise No(f"can't be put in: the game's own {os.path.basename(path)} is packed in an unknown way")
        fh.seek(e["off"] + 24 + struct.calcsize("<" + comp_format(foot)) + 25)
        out = fh.read(e["raw"])
        if len(out) != e["raw"]:
            raise OSError("the PS4 stopped halfway")
        return out


# ---------------------------------------------------------------- a mod
def paks_in(root, files):
    return [f for f in files if f.lower().endswith(".pak") and is_pak(os.path.join(root, f))]


def verdict(root, files):
    """Without the PS4: None = no Unreal mod, "" = worth trying, else why not."""
    paks = paks_in(root, files)
    if any(re.search(r"\.(ucas|utoc)$", f, re.I) for f in files):
        return ASSETS
    if not paks:
        return None
    inside = [n for p in paks for n in names(os.path.join(root, p))]
    if not inside:
        return "is an Unreal pack that is locked, damaged or empty"
    return ASSETS if any(ASSET.search(n) for n in inside) else ""


def twin(name, known, exact):
    """→ the game's path for a mod's file: the same path, or the only one with the longest same ending."""
    low = name.lower()
    if low in known or exact:
        return low if low in known else None
    base = low.rsplit("/", 1)[-1]
    same = [k for k in known if k.rsplit("/", 1)[-1] == base]
    parts = low.split("/")
    for i in range(1, len(parts)):
        hit = [k for k in same if k.endswith("/" + "/".join(parts[i:])) or k == "/".join(parts[i:])]
        if hit:
            return hit[0] if len(hit) == 1 else None
    return same[0] if len(same) == 1 else None


def check(name, mod, game):
    a, b = looks(mod), looks(game)
    if a != b or "unknown" in a:
        raise No(f"does not match the PS4 version: {os.path.basename(name)} is '{a}', the game has '{b}'")


def slug(label):
    return re.sub(r"[^a-z0-9]+", "_", re.sub(r"(_\d+)?_p$", "", label.lower())).strip("_")[:40] or "mod"


def into_disc(name, there, size, pieces, game, anyway):
    """A mod's old-game data → ((name, size, pieces) with only its changes in the PS4's own file, some left out?)."""
    base, file = disc.known(game.tid), name.rsplit("/", 1)[-1].lower()
    if base is None:
        raise No("changes the old game's data, and I don't know yet how this game's PC and PS4 versions differ there")
    if size > MAX_MERGE:
        raise No("holds a file that is too large to compare")
    new, taken, left = disc.merge(file, b"".join(pieces), game.whole(there.lower()), base[file])
    if left and not anyway:
        raise No(f"also changes {len(left)} part(s) of {file} that are different on the PS4, mostly texts. Those must stay out")
    return (there, sum(map(len, new)), new) if taken else None, bool(left)


def convert(root, files, game, work, label, anyway=False, only=None, skip=lambda f: False):
    """→ {label, files, missing, left, parts: [(path below app0, finished file)]}.

    skip(f) = this loose file is a readme or can't run on a PS4. work = folder for the finished files.
    """
    paks = paks_in(root, files)
    if len(paks) > 1 and only is None:
        raise Choose(paks)
    if only is not None:
        paks = [p for p in paks if p == only]
        if not paks:
            raise No("does not hold that version any more; refresh the page")
    into, beside, missing, left, opened, same = [], [], [], False, [], 0
    try:
        if paks:
            label = os.path.splitext(os.path.basename(paks[0]))[0] if only else label
            fh = open(os.path.join(root, paks[0]), "rb")  # noqa: SIM115 - read while the new pak is written
            opened.append(fh)
            foot, found = index(fh, os.path.getsize(fh.name))
            mine = {n: e for n, e in found.items() if not ASSET.search(n) and not PC_ONLY.search(n)}
            left = any(ASSET.search(n) for n in found)
            if left and (not anyway or not mine):
                raise No(ASSETS)
            known = game.paks()
            for n, e in mine.items():
                if n.lower() not in known:
                    there = disc.twin(n, known)
                    if there:
                        part, some = into_disc(n, there, e["raw"], chunks(fh, foot, e), game, anyway)
                        left, same = left or some, same + (part is None)
                        into += [part] if part else []
                    else:
                        missing.append(n)
                    continue
                check(n, start_of(chunks(fh, foot, e)), game.start(n.lower()))
                into.append((n, e["raw"], chunks(fh, foot, e)))
        else:
            mine = [f for f in files if not skip(f)]
            left = len(mine) < len(files) and anyway
            known = {**dict.fromkeys(game.loose()), **dict.fromkeys(game.paks())}
            for f in mine:
                full, there = os.path.join(root, f), twin(f, known, False)
                if there is None:
                    missing.append(f)
                    continue
                with open(full, "rb") as fh:
                    check(f, fh.read(HEAD), game.start(there))
                if there in game.paks():
                    fh = open(full, "rb")  # noqa: SIM115
                    opened.append(fh)
                    into.append((there, os.path.getsize(full), iter(lambda fh=fh: fh.read(HEAD), b"")))
                elif "/content/paks/" in "/" + there:
                    raise No("replaces one of the game's own packs, which hides all the others and stops the game from starting")
                else:
                    beside.append((game.loose()[there], full))
        if same and not into and not beside:
            raise No("changes nothing that can be used on the PS4")
        if not into and not beside or missing and not paks and not anyway:
            more = f" ({game.unread} of the game's packs could not be read)" if game.unread else ""
            raise No(f"brings {os.path.basename(missing[0])}, and the PS4 game has no such file{more}" if missing else "is empty")
        targets = [n.lower() for n, _, _ in into] + [d.lower() for d, _ in beside]
        if len(set(targets)) < len(targets):
            raise No("holds the same file more than once, so it has several versions in one. Add only the one you want")
        parts = beside
        if into:
            like = game.paks()[into[0][0].lower()][1]
            done = os.path.join(work, f"{slug(label)}_{FIRST}_p.pak")
            write_pak(done, into, like)
            parts = [*beside, (f"{FOLDER}/{os.path.basename(done)}", done)]
        return {"label": label, "files": len(targets), "missing": len(missing), "left": left, "parts": parts}
    except (ValueError, IndexError, struct.error, zlib.error):
        raise No("is damaged, or packed in a way I don't know") from None
    finally:
        for fh in opened:
            fh.close()
