"""PS5: a PC mod for an Unreal game that runs as an unpacked FOLDER. Used by the page; also a small command.

  list ID                            reads only, GAME RUNNING: saves the list of the game's files for `on`
  on   ID "part of the zip's name"   puts the mod in a folder that ShadowMount+ lays over the game
  off  ID                            removes that folder
  (python3 -m modshuttle.ps5 …, with PS5_ADDR, PS5_GAMES and PS5_MODS set)

Everything goes through ps5upload's engine. The game's own files are never touched, on the computer or on the PS5:
only /data/homebrew/backports/<ID>/ is written, and it stops when something is in there that ModShuttle did not put
there. ShadowMount+ lays that folder over a folder game when it starts; for an INSTALLED package it works
differently, not tried with added files. A mod that is locked with the PC game's key goes over unchanged and only
works when the PS5 game has the same key.

A prepared folder game can carry `ampr_emu.index`, a list of all its files. Its loader (drakmor/ampr_emu) treats a
file that is not on that list as not there. So `on` also puts a copy of the list, with the mod's files added, in the
same folder. It must first rebuild the game's own list byte for byte, or it stops; when that list can't be read, it
makes one from the names and sizes in the game's folder.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

LIB = os.environ.get("PS5_GAMES", "")    # folder with your unpacked games
SHARE = os.environ.get("PS5_MODS", "")   # folder with mod zips
MAGIC = b"-==--==--==--==-"
ENGINE = os.environ.get("PS5_ENGINE", "http://127.0.0.1:19113")
ADDR = os.environ.get("PS5_ADDR", "")
STAGE = os.environ.get("PS5_STAGE", os.path.join(tempfile.gettempdir(), "modshuttle-stage"))  # files wait here for ps5upload
SEES = os.environ.get("PS5_STAGE_SEEN", "")  # the same folder as ps5upload sees it, when that runs in a container; "" = the same path
OVER = "/data/homebrew/backports"
PARTS = (".pak", ".ucas", ".utoc")
OURS = re.compile(r"mod_[a-z0-9_]+_\d+_p\.(pak|ucas|utoc)")
PLUGIN = re.compile(r"[a-z0-9_]+/mods/([a-z0-9_]{1,60})/\1\.uplugin")  # <project>/mods/…: where Unreal looks for added plugins
LISTS = None  # where `list` keeps its result; None = SHARE
say = print   # the mods page shows these lines itself


class No(Exception):
    """Why it stops; printed as it is."""


class Toc:
    """The lists of an Unreal .utoc: which pieces (12-byte ids), and where their blocks lie in the .ucas."""

    def __init__(self, b):
        if len(b) < 144 or b[:16] != MAGIC:
            raise No("not a .utoc")
        size, n, blocks, row, methods, width, self.block, self.folder, self.parts = struct.unpack_from("<9I", b, 20)
        self.version, self.flags = b[16], b[80]
        self.partition = struct.unpack_from("<Q", b, 88)[0]
        if row != 12 or not self.block or size + 22 * n + 12 * blocks > len(b):
            raise No("a .utoc in a form I don't know")
        p = size
        self.ids = [b[p + 12 * i:p + 12 * i + 12] for i in range(n)]
        p += 12 * n
        self.where = [(int.from_bytes(b[p + 10 * i:p + 10 * i + 5], "big"), int.from_bytes(b[p + 10 * i + 5:p + 10 * i + 10], "big"))
                      for i in range(n)]
        p += 10 * n
        self.blocks = [(int.from_bytes(b[p + 12 * i:p + 12 * i + 5], "little"), int.from_bytes(b[p + 12 * i + 5:p + 12 * i + 8], "little"),
                        int.from_bytes(b[p + 12 * i + 8:p + 12 * i + 11], "little"), b[p + 12 * i + 11]) for i in range(blocks)]
        p += 12 * blocks
        self.methods = [b[p + width * i:p + width * (i + 1)].rstrip(b"\0").decode("latin1") for i in range(methods)]

    def says(self):
        f = self.flags
        return (f"version {self.version}, {len(self.ids)} pieces, packed {'/'.join(self.methods) or 'no'}, "
                f"ENCRYPTED {'YES' if f & 2 else 'no'}, SIGNED {'YES' if f & 4 else 'no'}, file names {'yes' if f & 8 else 'NO'}")

    def lies(self, i):
        at, size = self.where[i]
        return self.blocks[at // self.block:(at + size + self.block - 1) // self.block]


def games(tid):
    """Unpacked folders of this game → [folder]; and files that carry the ID in their name."""
    found, files = [], []
    for top, dirs, names in os.walk(LIB):
        deep = top[len(LIB):].count(os.sep)
        if "eboot.bin" in names:
            try:
                with open(os.path.join(top, "sce_sys", "param.json"), encoding="utf-8-sig") as fh:
                    if json.load(fh).get("titleId") == tid:
                        found.append(top)
            except (OSError, ValueError):
                pass
            dirs[:] = []
        files += [os.path.join(top, n) for n in names if tid in n]
        if deep >= 4:
            dirs[:] = []
    return found, files


def paks(root):
    for top, dirs, names in os.walk(root):
        if os.path.basename(top).lower() == "paks":
            return top, sorted(names)
        if top[len(root):].count(os.sep) >= 4:
            dirs[:] = []
    raise No("this game has no folder 'paks'")


def names_of(b, t):
    """{place in the container: path}, from the .utoc's own folder list."""
    p = struct.unpack_from("<I", b, 20)[0] + 22 * len(t.ids) + 12 * len(t.blocks) + struct.unpack_from("<I", b, 40)[0] * struct.unpack_from("<I", b, 36)[0]
    d, end = b[p:p + t.folder], 0xFFFFFFFF
    if not d:
        return {}

    def text(at):
        n, = struct.unpack_from("<i", d, at)
        at += 4
        return (d[at:at + n].rstrip(b"\0").decode("latin1"), at + n) if n >= 0 else (d[at:at - 2 * n].decode("utf-16-le").rstrip("\0"), at - 2 * n)

    top, at = text(0)
    n, = struct.unpack_from("<I", d, at)
    folders, at = list(struct.iter_unpack("<4I", d[at + 4:at + 4 + 16 * n])), at + 4 + 16 * n
    n, = struct.unpack_from("<I", d, at)
    files, at = list(struct.iter_unpack("<3I", d[at + 4:at + 4 + 12 * n])), at + 4 + 12 * n
    n, = struct.unpack_from("<I", d, at)
    at, words = at + 4, []
    for _ in range(n):
        word, at = text(at)
        words.append(word)
    out, todo, steps = {}, [(0, top)], 0
    while todo:
        i, path = todo.pop()
        name, child, sibling, file = folders[i]
        here = path + (words[name] + "/" if name != end else "")
        while file != end:
            word, file, place = files[file]
            out[place] = here + words[word]
            steps += 1
            if steps > len(files):
                raise No("a folder list that goes in circles")
        todo += [(x, y) for x, y in ((sibling, path), (child, here)) if x != end]
        steps += 0 if todo else 1
        if len(todo) > len(folders):
            raise No("a folder list that goes in circles")
    return out


def mod_zip(part):
    if os.path.isabs(part):
        return part
    hits = [n for n in os.listdir(SHARE) if n.lower().endswith(".zip") and part.lower() in n.lower()]
    if len(hits) != 1:
        raise No(f"{len(hits)} zips in the mods folder have '{part}' in their name, I need exactly 1")
    return os.path.join(SHARE, hits[0])


# ---------------------------------------------------------------- the PS5, through ps5upload
def call(path, body=None, wait=60):
    req = urllib.request.Request(ENGINE + path, json.dumps(body).encode() if body else None,
                                 {"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=wait) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise No(f"{e.code} {e.read(200).decode('utf-8', 'replace')}") from e
    except (OSError, ValueError) as e:
        raise No(f"no answer from ps5upload ({e}). PS5 on, helper running?") from e


def ls(path, wait=60):
    """→ {name: (is folder, size)}, or None when the folder is not there."""
    out, seen = {}, 0
    while True:
        try:
            page = call("/api/ps5/list-dir?" + urllib.parse.urlencode({"addr": ADDR, "path": path, "offset": seen, "limit": 256}), wait=wait)
        except No as e:
            if str(e).startswith("404"):
                return None
            raise
        rows = page.get("entries", [])
        seen += len(rows)
        out.update({x["name"]: (x.get("kind") == "dir", x.get("size", 0)) for x in rows if x["name"] not in (".", "..")})
        if not rows or not page.get("truncated"):
            return out


def files_in(path, deep=8):
    out = []
    for name, (folder, _) in (ls(path) or {}).items():
        if folder and not deep:
            raise No(f"{path} is deeper than I expect")
        out += files_in(f"{path}/{name}", deep - 1) if folder else [f"{path}/{name}"]
    return out


def running(tid, wait=60):
    return any(n.startswith(tid + "_") for n in ls("/mnt/sandbox", wait) or {})


def ours(path):
    """A path below the game's top folder."""
    return bool(OURS.fullmatch(path.rsplit("/", 1)[-1]) or PLUGIN.fullmatch(path))


def laid_over(tid):
    """→ (files in the folder over this game, those that are not ours)"""
    others = [n for n in ls(OVER) or {} if n.startswith(tid) and n != tid]
    there = files_in(f"{OVER}/{tid}")
    top = f"{OVER}/{tid}/"
    strange = others + [f for f in there if not ours(f[len(top):]) and f != top + INDEX]
    if not strange and there and not any(ours(f[len(top):]) for f in there):
        strange = there
    return there, strange


def ready(tid):
    """Game closed, and only our own files in its folder → those files."""
    if running(tid):
        raise No("the game is running. Close it first (Options → Close game)")
    there, strange = laid_over(tid)
    if strange:
        raise No(f"{OVER} already has something else for {tid}: {', '.join(strange[:5])}. Nothing changed")
    return there


def send(src, dest):
    job = call("/api/transfer/file", {"addr": ADDR, "src": src, "dest": dest}).get("job_id")
    for _ in range(1800):
        now = call(f"/api/jobs/{job}")
        if now.get("status") != "running":
            break
        time.sleep(1)
    if now.get("status") != "done":
        raise No(f"sending {dest.rsplit('/', 1)[1]} did not finish: {str(now.get('error') or now.get('status'))[:200]}")


def same_there(path, local):
    with open(local, "rb") as fh:
        left = os.path.getsize(local)
        while left:
            got = base64.b64decode(call("/api/ps5/fs/read-preview", {"addr": ADDR, "path": path, "offset": fh.tell(), "max_bytes": 262144})["base64"])
            if not got or fh.read(len(got)) != got:
                return False
            left -= len(got)
    return True


INDEX, HEAD, ROW, SLOT = "ampr_emu.index", struct.Struct("<8sIIQQQII"), struct.Struct("<IIQq"), struct.Struct("<QII")


def low(path):
    return bytes(b + 32 if 65 <= b <= 90 else b for b in path)


def index_rows(b):
    """ampr_emu.index → [(path, size, time)]"""
    if len(b) < HEAD.size:
        raise No(f"{INDEX} is damaged")
    magic, version, row, n, text, _, slot, _ = HEAD.unpack_from(b)
    if (magic, version, row, slot) != (b"AMPRIDX3", 3, ROW.size, SLOT.size) or HEAD.size + n * ROW.size + text > len(b):
        raise No(f"{INDEX} has a form I don't know")
    names, out = HEAD.size + n * ROW.size, []
    for i in range(n):
        at, size_of_name, size, when = ROW.unpack_from(b, HEAD.size + i * ROW.size)
        out.append((b[names + at:names + at + size_of_name], size, when))
    return out


def index_bytes(rows):
    rows = sorted(rows, key=lambda r: low(r[0]))
    table, text = b"", b""
    for path, size, when in rows:
        table += ROW.pack(len(text), len(path), size, when)
        text += path + b"\0"
    count = 2
    while count < 2 * len(rows):
        count *= 2
    slots = [(0, 0, 0)] * count
    for i, (path, _, _) in enumerate(rows):
        h = 1469598103934665603
        for c in low(path):
            h = (h ^ c) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
        h, at, twice = h or 1, (h or 1) & (count - 1), 0
        while slots[at][1]:
            if slots[at][0] == h:
                slots[at], twice = (h, slots[at][1], 1), 1
            at = (at + 1) & (count - 1)
        slots[at] = (h, i + 1, twice)
    end = HEAD.size + len(table) + len(text)
    start = (end + SLOT.size - 1) & -SLOT.size
    return (HEAD.pack(b"AMPRIDX3", 3, ROW.size, len(rows), len(text), start, SLOT.size, count) + table + text
            + bytes(start - end) + b"".join(SLOT.pack(*x) for x in slots))


def fetch(path, size):
    out = b""
    while len(out) < size:
        got = base64.b64decode(call("/api/ps5/fs/read-preview", {"addr": ADDR, "path": path, "offset": len(out), "max_bytes": 262144})["base64"])
        if not got:
            break
        out += got
    if len(out) != size:
        raise No(f"could not read all of {path}")
    return out


DRIVES = [f"/mnt/{d}" for d in ("ext0", "ext1", *(f"usb{n}" for n in range(8)))]
PLACES = ["/data/homebrew", "/data/etaHEN/games", "/data/games", "/mnt/shadowmnt", "/mnt/shadowmnt/pfsc",
          *(d + sub for d in DRIVES for sub in ("/homebrew", "/etaHEN/games", ""))]


def peek(path):
    """ls that never stops the search: a folder that is not there or not allowed is empty."""
    try:
        return ls(path) or {}
    except No:
        return {}


def is_game(top, tid):
    info = peek(f"{top}/sce_sys").get("param.json")
    try:
        return bool(info) and json.loads(fetch(f"{top}/sce_sys/param.json", info[1]).decode("utf-8-sig")).get("titleId") == tid
    except (No, ValueError):
        return False


def find_game(tid):
    """The game's own folder on the PS5 → (folder or None, folders looked in)."""
    try:
        known = [x.get("source") or "" for x in call("/api/ps5/apps/installed?" + urllib.parse.urlencode({"addr": ADDR})).get("titles", [])
                 if x.get("title_id") == tid]
    except No:
        known = []
    seen = 0
    for top in known:
        if top.startswith("/") and is_game(top, tid):
            return top, 1
    for base in PLACES:
        for name, (folder, _) in peek(base).items():
            if not folder or f"{base}/{name}" in (OVER, "/mnt/shadowmnt/pfsc"):
                continue
            seen += 1
            top = f"{base}/{name}"
            if is_game(top, tid):
                return top, seen
            if base.endswith(("homebrew", "games")):  # one folder deeper: Name/PPSA12345-app
                for sub, (deeper, _) in peek(top).items():
                    if deeper and sub not in ("sce_sys", "sce_module", "fakelib") and is_game(f"{top}/{sub}", tid):
                        return f"{top}/{sub}", seen
    return None, seen


def listed(top, limit=50000):
    """Every file under a folder → rows for the list; the listing gives no times, the loader only passes them on."""
    rows, todo = [], [""]
    while todo:
        at = todo.pop()
        for name, (folder, size) in (ls(f"{top}{at}") or {}).items():
            path = f"{at}/{name}"
            if folder:
                todo.append(path)
            elif path != f"/{INDEX}" and not ours(path[1:]) and path not in ("/ampr_commands.bin", "/apr_emu.log"):
                rows.append((f"/app0{path}".encode(), size, 0))
        if len(rows) > limit:
            raise No(f"more than {limit} files, that is not a list I should make")
    return rows


def read_rows(top):
    """The file list for the game in <top>: its own one, or made from its folder → rows, or None when it has none."""
    there = ls(top) or {}
    if "eboot.bin" not in there:
        raise No(f"no game in {top}")
    if "ampr_assets.index" in there:
        raise No("this game's files are repacked (ampr_assets.index), adding to its list would break it")
    if INDEX not in there:
        say(f"  no {INDEX} in the game, so none is needed")
        return None
    try:
        b = fetch(f"{top}/{INDEX}", there[INDEX][1])
    except No:
        rows = listed(top)
        say(f"  the game's own list can't be read there, so I made one from its folder: {len(rows)} files")
        return rows
    rows = index_rows(b)
    if index_bytes(rows) != b:
        raise No(f"I can't rebuild the game's own {INDEX} exactly, so I don't change it")
    say(f"  the game's own list: {len(rows)} files, rebuilt exactly")
    return rows


def saved(tid):
    return os.path.join(LISTS or SHARE, f"files-{tid}.json")


def save_list(tid):
    """An image is only mounted while its game runs, so its files can only be listed then."""
    boxes = [n for n in ls("/mnt/sandbox") or {} if n.startswith(tid + "_")]
    if not boxes:
        raise No("the game is not running. Start it, wait for the title screen, and run this again")
    top, _ = find_game(tid)
    rows = read_rows(top or f"/mnt/sandbox/{boxes[0]}/app0")
    with open(saved(tid), "w", encoding="utf-8") as fh:
        json.dump(None if rows is None else [[p.decode("utf-8", "surrogateescape"), size, when] for p, size, when in rows], fh)
    say(f"== saved: {os.path.basename(saved(tid))}. Now close the game and run 'on'.")


def game_rows(tid):
    top, _ = find_game(tid)
    if top:
        return read_rows(top)
    try:
        with open(saved(tid), encoding="utf-8") as fh:
            rows = json.load(fh)
    except FileNotFoundError:
        raise No("step missed: the game's files are only visible while it runs. Start the game, wait until its file list is read (command: 'list'), close it, then put the mod on. Nothing changed") from None
    say("  using the file list saved while the game was running")
    return None if rows is None else [(p.encode("utf-8", "surrogateescape"), size, when) for p, size, when in rows]


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:60].strip("_") or "mod"


def parts_of(z):
    """The one .pak, .ucas and .utoc in an open zip → {".pak": its ZipInfo, …}"""
    inside = [i for i in z.infolist() if i.filename.lower().endswith(PARTS)]
    if sorted(os.path.splitext(i.filename.lower())[1] for i in inside) != list(PARTS):
        raise No("I need exactly one .pak, one .ucas and one .utoc in the zip")
    return {os.path.splitext(i.filename.lower())[1]: i for i in inside}


class List:
    """A container's own list of its packages (kind 10), as Unreal 4.26 has it: per package its size, its number of
    parts and which packages it needs. to_bytes() gives an unchanged list back byte for byte."""

    def __init__(self, b):
        self.top, n = b[:32], struct.unpack_from("<I", b, 32)[0]
        if 40 + 40 * n > len(b):  # a damaged or newer list can say billions here
            raise No("a package list in a form I don't know")
        self.ids = [b[36 + 8 * i:44 + 8 * i] for i in range(n)]
        at = 40 + 8 * n
        end = at + struct.unpack_from("<I", b, at - 4)[0]
        self.rows = []
        for i in range(n):
            size, parts, bundles, order, extra, needs, off = struct.unpack_from("<Q6I", b, at + 32 * i)
            off += at + 32 * i + 24
            self.rows.append([size, parts, bundles, order, extra, b[off:off + 8 * needs]])
            if needs and off + 8 * needs > end:
                raise No("a package list in a form I don't know")
        languages, moved, extra = struct.unpack_from("<3I", b, end) if len(b) >= end + 12 else (1, 1, 0)
        self.tail = b[end:end + 12 + extra]
        if languages or moved or self.to_bytes() != b:
            raise No("a package list in a form I don't know")

    def to_bytes(self):
        n, rows, needs = len(self.ids), [], b""
        for i, (size, parts, bundles, order, extra, need) in enumerate(self.rows):
            off = 32 * (n - i) - 24 + len(needs) if need else 0
            rows.append(struct.pack("<Q6I", size, parts, bundles, order, extra, len(need) // 8, off))
            needs += need
        extras = sum(r[4] != 0xFFFFFFFF for r in self.rows)
        b = (self.top[:8] + struct.pack("<2I", n, extras) + self.top[16:] + struct.pack("<I", n) + b"".join(self.ids)
             + struct.pack("<I", 32 * n + len(needs)) + b"".join(rows) + needs + self.tail)
        return b + bytes(-len(b) % 65536)


def piece(t, i, fh):
    """One piece out of an open .ucas, only when it is neither locked nor packed."""
    if t.flags & 2 or t.parts > 1 or any(way for *_, way in t.lies(i)):
        raise No("a package list I can't read (locked, packed or spread over files)")
    out = b""
    for start, small, _, _ in t.lies(i):
        fh.seek(start)
        out += fh.read(small)
    return out[:t.where[i][1]]


def plain_container(cid, items):
    """[(id, bytes)] → .utoc, .ucas of version 2, not packed, no file names (as the game's own global.utoc)."""
    where = blocks = cas = meta = b""
    count = 0
    for _, data in items:
        where += (count * 65536).to_bytes(5, "big") + len(data).to_bytes(5, "big")
        for k in range(0, len(data), 65536):
            part = data[k:k + 65536]
            blocks += len(cas).to_bytes(5, "little") + len(part).to_bytes(3, "little") * 2 + b"\0"
            cas += part + bytes(-len(part) % 16)
            count += 1
        meta += hashlib.sha1(data).digest() + bytes(13)
    head = bytearray(144)
    head[:16], head[16], head[56:64] = MAGIC, 2, cid
    struct.pack_into("<9I", head, 20, 144, len(items), count, 12, 0, 32, 65536, 0, 0)
    return bytes(head) + b"".join(i for i, _ in items) + where + blocks + meta, cas


def corrected_lists(paks_, mods, rows=None):
    """Unreal 4.26 only: → (.utoc, .ucas) with the game's own package lists, corrected for what these mods replace; or None.

    Found 2026-12-25 in PPSA08668's program: when two containers list the same package, the list that is read FIRST counts,
    and that is the game's; the package itself does come from the mod. A model with 3 parts was so read as the game's
    with 4: crash at the start. The lists are read by id like any other piece, so a corrected copy on top is what it gets.
    paks_ = your own copy of the game's paks; mods = [folder/name without ending], the last one wins; rows = the PS5's files."""
    here, tocs = {}, []
    for base in mods:
        with open(base + ".utoc", "rb") as fh:
            tocs.append(Toc(fh.read()))
        here.update({k: len(tocs) - 1 for k in tocs[-1].ids if k[11] == 2})
    hits = []
    for n in sorted(os.listdir(paks_)):
        if not n.lower().endswith(".utoc"):
            continue
        with open(os.path.join(paks_, n), "rb") as fh:
            head = fh.read(144)
            if len(head) < 144 or head[:16] != MAGIC or head[16] != 2:
                continue
            size, count = struct.unpack_from("<2I", head, 20)
            fh.seek(size)
            ids = fh.read(12 * count)
            if any(ids[i:i + 12] in here for i in range(0, len(ids), 12)):
                fh.seek(0)
                hits.append((n, Toc(fh.read())))
    if not hits:
        return None
    entries = {}
    for base, t in zip(mods, tocs):
        with open(base + ".ucas", "rb") as fh:
            own = {}
            for i, k in enumerate(t.ids):
                if k[11] == 10:
                    lst = List(piece(t, i, fh))
                    own.update(zip(lst.ids, lst.rows))
        for i, k in enumerate(t.ids):
            if k[11] == 2:
                if k[:8] not in own:
                    raise No(f"{os.path.basename(base)} does not list all its packages")
                entries[k[:8]] = [t.where[i][1], *own[k[:8]][1:]]
    on_ps5 = {p.decode("utf-8", "replace").rsplit("/", 1)[-1].lower(): size for p, size, _ in rows or []}
    items, replaced = [], {}
    for n, t in hits:
        for f in (n, n[:-5] + ".ucas"):
            if rows is not None and on_ps5.get(f.lower()) != os.path.getsize(os.path.join(paks_, f)):
                raise No(f"{f} on the PS5 is not the same as in your own copy of this game, so I can't correct its list. Nothing changed")
        with open(os.path.join(paks_, n[:-5] + ".ucas"), "rb") as fh:
            for i, k in enumerate(t.ids):
                if k[11] != 10:
                    continue
                lst = List(piece(t, i, fh))
                for j, pid in enumerate(lst.ids):
                    if pid in entries:
                        size, parts, bundles, _, _, needs = entries[pid]
                        old = lst.rows[j]
                        lst.rows[j] = [old[0] >> 32 << 32 | size, parts, bundles, old[3], 0xFFFFFFFF, needs]
                        replaced[pid] = lst.rows[j]
                items.append((k, lst.to_bytes()))
    if not replaced:
        raise No("the game has these packages but does not list them. Please report this")
    # its own list: the same packages with the same numbers, so it is right whichever is read first
    cid = hashlib.sha1(b"corrected lists" + b"".join(sorted(replaced))).digest()[:8]
    mine = List.__new__(List)
    mine.top = cid + struct.pack("<4I", 0, 0, 0, 8) + items[0][1][24:32]
    mine.ids, mine.rows, mine.tail = list(replaced), list(replaced.values()), bytes(12)
    items.append((cid + bytes(3) + b"\x0a", mine.to_bytes()))
    say(f"  {len(replaced)} package(s) corrected in {len(hits)} of the game's lists")
    return plain_container(cid, items)


def in_the_games_file(paks_, items):
    """[(id, bytes)] of a mod that only changes numbers, listed in a way that crashes the game → (.utoc, .ucas): the PS5's own files with the mod's
    numbers in them, listed as the PS5 lists them. Seen working 2026-12-25 with one made by hand this way. Only when names and sizes are the same."""
    want, out, rows, algo = {k[:8]: x for k, x in items if k[11] == 2}, [], {}, b""
    if not want or any(k[11] not in (2, 10) for k, _ in items):
        raise No("more than changed numbers")

    def split(x):  # a package: names at [4], [5]; its head ends where the last table in it ends, [11] + [12]
        h = struct.unpack_from("<2Q12I", x)
        return x[h[4]:h[4] + h[5]], x[:h[11] + h[12]], x[h[11] + h[12]:]

    for n in sorted(os.listdir(paks_)):
        if not n.lower().endswith(".utoc"):
            continue
        with open(os.path.join(paks_, n), "rb") as fh:
            head = fh.read(144)
            if len(head) < 144 or head[:16] != MAGIC or head[16] != 2:
                continue
            size, count = struct.unpack_from("<2I", head, 20)
            fh.seek(size)
            ids = fh.read(12 * count)
            if not any(ids[i:i + 8] in want and ids[i + 11] == 2 for i in range(0, len(ids), 12)):
                continue
            fh.seek(0)
            t = Toc(fh.read())
        with open(os.path.join(paks_, n[:-5] + ".ucas"), "rb") as fh:
            lst = next(List(piece(t, i, fh)) for i, k in enumerate(t.ids) if k[11] == 10)
            for i, k in enumerate(t.ids):
                if k[11] == 2 and k[:8] in want and k[:8] not in rows:
                    (names, top, game), (names2, _, mod_) = split(piece(t, i, fh)), split(want[k[:8]])
                    if names != names2 or len(game) != len(mod_) or len(game) < 32:
                        raise No("other names or sizes than the game's")
                    out.append((k, top + game[:24] + mod_[24:]))  # the first 24: how the table is written, each its own
                    rows[k[:8]], algo = lst.rows[lst.ids.index(k[:8])], lst.top[24:32]
    if len(rows) != len(want):
        raise No("not all in the game")
    cid = hashlib.sha1(b"".join(x for _, x in out)).digest()[:8]
    mine = List.__new__(List)
    mine.top, mine.tail = cid + struct.pack("<4I", 0, 0, 0, 8) + algo, bytes(12)
    mine.ids, mine.rows = list(rows), [[*r[:4], 0xFFFFFFFF, r[5]] for r in rows.values()]
    return plain_container(cid, [*out, (cid + bytes(3) + b"\x0a", mine.to_bytes())])


def plugin_of(z):
    """The .uplugin in an open zip, for a mod that adds things of its own instead of replacing the game's → its ZipInfo or None."""
    found = [i for i in z.infolist() if i.filename.lower().endswith(".uplugin")]
    if not found:
        return None
    if len(found) > 1 or not re.fullmatch(r"[A-Za-z0-9_]{1,60}\.uplugin", found[0].filename.rsplit("/", 1)[-1]) or found[0].file_size > 65536:
        raise No("I need exactly one .uplugin, with a plain name")
    return found[0]


def switch_on(tid, part):
    roots, _ = games(tid)
    if not roots:
        raise No(f"no unpacked folder of {tid} in your games folder, so I don't know where its paks folder is")
    at = paks(roots[0])[0]
    put_on(tid, os.path.relpath(at, roots[0]).replace(os.sep, "/"), [(part, mod_zip(part))], at)


def put_on(tid, folder, mods, paks_):
    """Exactly these mods over the game, [(name, zip)], the last one wins → the files now on the PS5. paks_ = your own copy of folder."""
    sizes = []
    for _, path in mods:
        with zipfile.ZipFile(path) as z:
            sizes.append({end: i.file_size for end, i in parts_of(z).items()})
    if sum(sum(x.values()) for x in sizes) > 2 << 30:
        raise No("these mods are over 2 GiB together")
    ready(tid)
    # never 'pakchunk…': a game may wait for that chunk to be installed. _p at the end = goes over the game's own,
    # and the number before it decides between two mods: the highest wins.
    names = [f"mod_{slug(name)}_{n}_p" for n, (name, _) in enumerate(mods, 1)]
    rows = game_rows(tid)
    made = not os.path.isdir(STAGE)
    os.makedirs(STAGE, exist_ok=True)
    here = tempfile.mkdtemp(dir=STAGE)
    try:
        if made:
            os.chmod(STAGE, 0o755)
        os.chmod(here, 0o755)
        put = []
        for name, (_, path) in zip(names, mods):
            with zipfile.ZipFile(path) as z:
                found = parts_of(z)
                for end in (".ucas", ".utoc", ".pak"):
                    with z.open(found[end]) as src, open(os.path.join(here, name + end), "wb") as out:
                        shutil.copyfileobj(src, out, 1 << 20)
                    put.append((folder, name + end))
                plugin = plugin_of(z)
                if plugin:  # its .pak holds its settings and list of contents, unpacked by the page, and is open from the start; Unreal only has to find the plugin
                    file = plugin.filename.rsplit("/", 1)[-1].lower()
                    where = f"{folder.split('/')[0]}/mods/{file[:-8]}"
                    if (where, file) in put or not PLUGIN.fullmatch(f"{where}/{file}"):
                        raise No(f"{file} is in two of these mods, or this game has its folders in another way")
                    with open(os.path.join(here, file), "wb") as out:
                        out.write(z.read(plugin))
                    put.append((where, file))
        fixed = corrected_lists(paks_, [os.path.join(here, n) for n in names], rows)
        if fixed:
            top = f"mod_lists_{len(names) + 1}_p"
            for end, data in ((".ucas", fixed[1]), (".utoc", fixed[0])):
                with open(os.path.join(here, top + end), "wb") as fh:
                    fh.write(data)
            shutil.copyfile(os.path.join(here, names[-1] + ".pak"), os.path.join(here, top + ".pak"))
            put += [(folder, top + end) for end in (".ucas", ".utoc", ".pak")]
        if rows is not None:
            rows = [x for x in rows if not ours(x[0].decode("utf-8", "replace").removeprefix("/app0/"))]
            new = [(f"/app0/{d}/{n}".encode(), os.path.getsize(os.path.join(here, n)), int(time.time())) for d, n in put]
            say(f"  the mod's list: {len(rows)} files + {len(new)} of the mod")
            with open(os.path.join(here, INDEX), "wb") as fh:
                fh.write(index_bytes(rows + new))
            put.append(("", INDEX))  # last: without it the game does not see a half-copied mod
        switch_off(tid)
        made_ = set()
        for where in dict.fromkeys([folder, *(d for d, _ in put if d)]):
            at = f"{OVER}/{tid}"
            for step in ["", *where.split("/")]:
                at = f"{at}/{step}".rstrip("/")
                if at not in made_ and ls(at) is None:
                    call("/api/ps5/fs/mkdir", {"addr": ADDR, "path": at})
                made_.add(at)
        done = []
        for where, file in put:
            staged, dest = os.path.join(here, file), "/".join(x for x in (OVER, tid, where, file) if x)
            os.chmod(staged, 0o644)
            say(f"  sending {file}")
            send(f"{SEES}/{os.path.basename(here)}/{file}" if SEES else staged, dest)
            if not same_there(dest, staged):
                raise No(f"{file} arrived damaged. Run 'off' and try again")
            say(f"  ✅ {file}  {os.path.getsize(staged)} bytes, read back the same")
            done.append(dest)
    finally:
        shutil.rmtree(here)
        if made:
            os.rmdir(STAGE)
    say(f"== ON: {OVER}/{tid}. The game's own files were not touched. Start the game.")
    return done


def switch_off(tid):
    if ls(f"{OVER}/{tid}") is None:
        say("  no mod was on")
        return
    there = ready(tid)
    call("/api/ps5/fs/delete", {"addr": ADDR, "path": f"{OVER}/{tid}"})
    if ls(f"{OVER}/{tid}") is not None:
        raise No("the folder is still there")
    say(f"== OFF: {len(there)} files of ours removed. The game is as it was.")


def main(argv):
    if len(argv) != (2 if argv[:1] in (["off"], ["list"]) else 3) or argv[0] not in ("list", "on", "off") \
            or not re.fullmatch(r"PPSA\d{5}", argv[1].upper()):
        print(__doc__)
        return 2
    try:
        {"list": save_list, "on": switch_on, "off": switch_off}[argv[0]](argv[1].upper(), *argv[2:])
    except (No, OSError, re.error, zipfile.BadZipFile) as e:
        print(f"❌ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
