"""The page: a mod manager for the PS4 (load order, clashes, profiles, art), and mods for unpacked PS5 games.

Never two at once on one mods folder: each keeps the list in memory, and the last one to save wins.

One folder per game: <mods folder>/PS4/<TITLE ID> <title>/
  <mod>.zip     what the PS4 can use (or a download that is about to be converted)
  originals/    downloads as they came, once converted
  .art/ .removed/

How several mods are on at once: each mod waits complete in AFR-mods/<ID>/<Mod>/. Apply
MOVES single files (FTP rename, no copy) into AFR/<ID>/, where GoldHEN's AFR plugin serves
them. Two mods with the same file: the one lower in the list wins, the other's file stays
where it is. RE Engine paks (re_chunk_NNN.pak.patch_MMM.pak) are renumbered in list order,
because the game reads them as one unbroken series and the highest number wins.

AFR/<ID>/ps4-mods-set.tsv says which file came from which mod. It is written before each
phase (all out, then all in), so an Apply that was cut off is repaired by the next one.

Safety: the installed game is never touched. On the PS4 only that list file and folders
that are already empty are ever removed. In the mods folder nothing is deleted: "Remove" moves the
archive to .removed/. Library data = .mod-manager.json in the same folder.

Only this machine can open the page by default. With --lan other devices need the key that is printed at the start.
A changing request needs a header other websites cannot send, and the page answers only to
an IP address or localhost as host name (DNS rebinding).
"""
from __future__ import annotations

import collections
import contextlib
import ftplib
import functools
import gzip
import hmac
import http.client
import io
import ipaddress
import json
import os
import re
import shutil
import struct
import tempfile
import threading
import time
import urllib.request
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from . import archive as sm
from . import config, ps5_mods as pf, re_engine as cv, unreal as ue, unreal_assets as assets
from . import ps4 as pm

HERE = os.path.dirname(os.path.abspath(__file__))
Refused = pm.Refused

PORT = 8797
KINDS = "AHWCBMGUSVXO"  # armor, hair, weapons, characters, buddies, monsters, gameplay, menus, sound, effects, world, other
PAGE = os.path.join(HERE, "page.html")
FONT = os.path.join(HERE, "data", "onest.woff2")  # Onest, SIL Open Font License
DATA = ".mod-manager.json"
MAX_UPLOAD, MAX_ART, MAX_LIST = 4 * 1024 ** 3, 12 * 1024 ** 2, 64 * 1024 ** 2
STATUS = ("", "works", "broken")
APPMETA = ("/user/appmeta", "/user/appmeta/external")
INSTALLED = ("/user/app", "/mnt/ext0/user/app")  # the PS4's own disk, and a USB disk used for games
SFO = ("/system_data/priv/appmeta", "/system_data/priv/appmeta/external", *APPMETA)  # where a game's param.sfo can be
NO_GAME = ("gda", "gdc", "gdd", "gde")  # param.sfo CATEGORY of system and media apps
PAK_RE = re.compile(r"^re_chunk_(\d{3})\.pak\.patch_(\d{3})\.pak$", re.I)
UE_RE = re.compile(r"^(?:.+/)?content/paks/(?:.+/)?([^/]+)\.(pak|ucas|utoc|sig)$", re.I)
UE_NAME = re.compile(r"^(.*?)(?:(?:_(\d+))?_p)?$")
START = "start the game on the PS4, turn on the FTP Server and press Try converting"
AGAIN = "Then press Try converting"
NEXUS_RE = re.compile(r"-(\d{1,6})-([0-9][0-9a-zA-Z-]*?)-(\d{9,11})(?: ?\(\d+\))?$")
SORTING = "modshuttle-sort-"
COOKIE = "modshuttle"
NO_FTP = "PS4 not reachable. Is it awake, with GoldHEN loaded and its FTP Server on?"


# ---------------------------------------------------------------- what is inside a mod
def pak_names(path):
    """Name hashes in an unencrypted RE Engine pak, to see clashes inside it."""
    with open(path, "rb") as fh:
        head = fh.read(16)
        if len(head) < 16 or head[:4] != b"KPKA":
            raise Refused(f"{os.path.basename(path)} is not a valid game archive")
        major, _, flags, count = struct.unpack("<BBhI", head[4:12])
        if major != 4 or flags or count > 500_000:
            return []
        table = fh.read(count * 48)
    if len(table) != count * 48:
        raise Refused(f"{os.path.basename(path)} is cut off")
    return [f"{struct.unpack_from('<Q', table, i * 48)[0]:016x}" for i in range(count)]


def unpack(archive, dest):
    """Unpack, and once more for archives inside it (each into a folder of its own name)."""
    sm.extract(archive, dest)
    for f in [f for f in sm.list_files(dest) if f.lower().endswith(sm.ARCHIVE_EXT)]:
        inner = os.path.join(dest, f)
        folder = os.path.splitext(inner)[0]
        if not os.path.exists(folder):
            os.makedirs(folder)
            sm.extract(inner, folder)
            os.remove(inner)


def inspect(archive):
    """→ {files: [path below /app0], size, inside: {pak: [hashes]}} or {problem}."""
    try:
        with tempfile.TemporaryDirectory(prefix="modshuttle-") as tmp:
            unpack(archive, tmp)
            found = sm.list_files(tmp)
            if cv.is_native(found) or any(cv.is_pc_pak(os.path.join(tmp, f)) for f in found if f.lower().endswith(".pak")):
                return {"problem": "needs converting for the PS4 first", "convert": True}
            if assets.for_pc(tmp, found):
                return {"problem": "needs converting for the PS4 first", "convert": True}
            try:
                payload, _ = pm.layout(found)
            except Refused as e:
                if assets.tocs(found):
                    return {"problem": "needs converting for the PS4 first", "convert": True}
                if any(cv.is_engine_pak(os.path.join(tmp, f)) for f in found if f.lower().endswith(".pak")):
                    return {"problem": "needs converting for the PS4 first", "convert": True}
                why = ue.verdict(tmp, found)
                if why is None:
                    why = cv.diagnose(found)
                    if why is None and ("can't tell" not in str(e) or all(f.lower().endswith(cv.IGNORE) for f in found)):
                        raise
                if not why:
                    return {"problem": f"needs a look at the game first: {START}", "convert": True}
                return {"problem": f"This mod {why}.", "blocked": True}
            return {"files": [rel for _, rel in payload],
                    "size": sum(os.path.getsize(os.path.join(tmp, src)) for src, _ in payload),
                    "inside": {rel: pak_names(os.path.join(tmp, src)) if PAK_RE.match(rel) else unreal_names(os.path.join(tmp, src))
                               for src, rel in payload if PAK_RE.match(rel) or is_unreal(rel)}}
    except (Refused, zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
        return {"problem": str(e) or "can't unpack this archive"}


def unreal_names(pak):
    """What an Unreal pak replaces, with the models and pictures in the .utoc beside it."""
    beside = pak[:-3] + "utoc"
    return sorted({*ue.names(pak), *(assets.names(beside) if os.path.exists(beside) else [])})


def is_unreal(rel):
    return bool(UE_RE.match(rel)) and rel.lower().endswith(".pak")


def outdated(info):
    """Looked at before this page knew Unreal mods: look again."""
    known, files = info.get("inside", {}), info.get("files", [])
    return any(old in info.get("problem", "") for old in ("I don't know this game's file names", "Unreal Engine mod packed for the PC", "which Unreal builds separately for each machine")) \
        or any(is_unreal(f) and (f not in known or not known[f] and f[:-3] + "utoc" in files) for f in files)


def plan(order, mods, first=None):
    """[mod names, low → high] → [(mod, file in the mod, file for the game)]; last one wins.

    Unreal paks always go to engine/content/paks, wherever the mod has them: one file in the
    game's own paks folder hides all the others and the game does not start.
    """
    owner, nxt = {}, dict(first or {})
    for name in order:
        same = {}  # .pak, .ucas and .utoc with one name stay together
        for src in sorted(mods[name]["files"]):
            m, dst = PAK_RE.match(src), src
            u = UE_RE.match(src)
            if u:
                stem = u[1].lower()
                if stem not in same:
                    slug, n = UE_NAME.match(stem).groups()
                    n = nxt.setdefault("unreal", int(n or ue.FIRST))
                    nxt["unreal"], same[stem] = n + 1, f"{slug}_{n}_p"
                dst = f"{ue.FOLDER}/{same[stem]}.{u[2].lower()}"
            if m:
                n = nxt.setdefault(m[1], int(m[2]))
                nxt[m[1]] = n + 1
                dst = f"re_chunk_{m[1]}.pak.patch_{n:03d}.pak"
            owner[dst] = (name, src, dst)
    return sorted(owner.values())


def first_free(mods):
    """Per chunk: the number the first pak mod gets = the lowest any of this game's mods was built for."""
    low = {}
    for info in mods.values():
        for m in filter(None, map(PAK_RE.match, info.get("files", []))):
            low[m[1]] = min(low.get(m[1], 999), int(m[2]))
        for m in filter(None, map(UE_RE.match, info.get("files", []))):
            low["unreal"] = min(low.get("unreal", ue.FIRST), int(UE_NAME.match(m[1].lower())[2] or ue.FIRST))
    return low


def contents(info):
    """Everything a mod changes, as comparable keys."""
    out = {f for f in info.get("files", []) if not PAK_RE.match(f) and not UE_RE.match(f)}
    for pak, names in info.get("inside", {}).items():
        m = PAK_RE.match(pak)
        out |= {f"{m[1]}:{n}" for n in names} if m else {f"unreal:{n}" for n in names}
    return out


def projects(names):
    """The game's own folder name in Unreal paths: <project>/content/… ("engine" is in every game)."""
    return {m[1].lower() for n in names if (m := re.search(r"(?:^|[/:])([^/:]+)/content/", n, re.I))} - {"engine"}


@functools.lru_cache(maxsize=4)
def kinds(tid):
    """→ {lower half of a PS4 name hash: letter of KINDS} for a game whose file names we know, else {}."""
    try:
        with gzip.open(os.path.join(HERE, "data", f"kinds-{tid}.bin.gz")) as fh:
            return dict(struct.iter_unpack("<Ic", fh.read()))
    except (OSError, struct.error):
        return {}


def kind_of(tid, info):
    """What most of a mod's files are: armor, weapons, gameplay … "" when nothing is known."""
    if not any(map(PAK_RE.match, info.get("inside", {}))):
        return ue.kind_of([*(n for names in info.get("inside", {}).values() for n in names),
                           *(f for f in info.get("files", []) if not UE_RE.match(f))])
    known = kinds(tid)
    found = collections.Counter(known.get(int(n[8:], 16)) for names in info.get("inside", {}).values() for n in names)
    del found[None]
    return found.most_common(1)[0][0].decode() if found else ""


def packs_of(mods):
    """→ {mod: pack} for versions that came out of one archive.

    Conversions since 2026-12-23 say so themselves; older ones are known by "Pack (version)" names.
    """
    out, base = {}, {}
    for n, m in mods.items():
        if m.get("choose"):
            out[n] = n
        elif m["saved"].get("pack"):
            out[n] = m["saved"]["pack"]
        elif "files" in m and " (" in n and n.endswith(")"):
            base.setdefault(n.split(" (")[0], []).append(n)
    for pack, names in base.items():
        if len(names) > 1 or pack in out.values():
            out.update(dict.fromkeys(names, pack))
    return out


def together(order, packs):
    """The same order with each pack's versions behind each other, where the first of them stands."""
    out, done = [], set()
    for n in order:
        if n not in done:
            same = [n] if n not in packs else [x for x in order if packs.get(x) == packs[n]]
            out += same
            done.update(same)
    return out


def clashes(order, mods):
    """→ {mod: {"loses": [[other, files]], "wins": [[other, files]]}} for the mods that are on."""
    has = {n: contents(mods[n]) for n in order}
    out = {n: {"loses": [], "wins": []} for n in order}
    for i, low in enumerate(order):
        for high in order[i + 1:]:
            same = len(has[low] & has[high])
            if same:
                out[low]["loses"].append([high, same])
                out[high]["wins"].append([low, same])
    return out


# ---------------------------------------------------------------- PS4 side
class Console(pm.Console):
    """Counts bytes for the progress bar; adds the three verbs a set of mods needs."""
    report = staticmethod(lambda n: None)

    def put(self, path, fh):
        self.mkdirs(os.path.dirname(path))
        self.ftp.storbinary("STOR " + path, fh, blocksize=256 * 1024, callback=lambda b: self.report(len(b)))

    def data(self, path, limit):
        size = self.size(path)
        if not size or size > limit:
            return None
        buf = io.BytesIO()
        self.ftp.retrbinary("RETR " + path, buf.write)
        return buf.getvalue()

    def ids(self, folder):
        """→ the title IDs that have a folder here; only the end of each line is read, servers differ in the rest."""
        lines = []
        try:
            self.ftp.cwd(folder)
            self.ftp.retrlines("LIST", lines.append)
        except ftplib.error_perm:
            return set()
        return {m[1] for m in (re.search(r"(?:^|\s)(CUSA\d{5})/?\s*$", line) for line in lines) if m}

    def tidy(self, tid, dsts):
        """Remove our list file and the folders that are now empty (RMD refuses a full one)."""
        self.ftp.delete(f"{pm.AFR}/{tid}/{pm.SET}")
        self.sweep(tid, dsts)

    def sweep(self, tid, dsts):
        """An empty folder left behind still hides the game's own folder of that name."""
        root = f"{pm.AFR}/{tid}"
        dirs = {root}
        for d in dsts:
            parts = d.split("/")[:-1]
            dirs |= {root + "/" + "/".join(parts[:i]) for i in range(1, len(parts) + 1)}
        for d in sorted(dirs, key=len, reverse=True):
            with contextlib.suppress(ftplib.error_perm):
                self.ftp.rmd(d)
        self.made.clear()


def read_set(ps4, tid):
    """→ (phase, [mods in order], [(mod, src, dst)]) or None."""
    text = ps4.read(f"{pm.AFR}/{tid}/{pm.SET}")
    if text is None:
        return None
    rows = [line.split("\t") for line in text.splitlines()]
    if not rows or rows[0][0] != "ps4-mods-set" or len(rows[0]) != 2:
        raise Refused(f"{pm.SET} on the PS4 is damaged; not touching this game")
    return rows[0][1], [r[1] for r in rows if r[0] == "mod"], [tuple(r[1:4]) for r in rows if r[0] == "file"]


def write_set(ps4, tid, phase, order, entries):
    lines = [f"ps4-mods-set\t{phase}"] + [f"mod\t{n}" for n in order] + ["file\t" + "\t".join(e) for e in entries]
    ps4.write(f"{pm.AFR}/{tid}/{pm.SET}", "\n".join(lines) + "\n")


def apply_set(ps4, tid, order, mods, say=lambda text: None):
    """Make exactly these mods live. mods = {name: {files, archive}} for all of `order`."""
    live = lambda e: f"{pm.AFR}/{tid}/{e[2]}"  # noqa: E731
    home = lambda e: f"{pm.STORE}/{tid}/{e[0]}/{e[1]}"  # noqa: E731
    if order:
        pm.ensure_plugin(ps4, tid)
    for name in order:
        say(f"Copying {name}")
        with contextlib.redirect_stdout(io.StringIO()):
            if ps4.size(f"{pm.AFR}/{tid}/{pm.MARKER}") is None or pm.active(ps4, tid) != name:
                pm.send_one(ps4, tid, mods[name]["archive"], True, None)
    now = read_set(ps4, tid)
    if now is None:
        pm.switch_off(ps4, tid)  # a mod that the command (ps4.py) switched on goes back whole
        old_order, old = [], []
    else:
        phase, old_order, old = now
        if phase != "done":  # cut off last time: keep only what really is live
            old = [e for e in old if ps4.size(home(e)) is None and ps4.size(live(e)) is not None]
    new = plan(order, mods, mods and first_free(mods))
    stay = set(old) & set(new)
    out, into = [e for e in old if e not in stay], [e for e in new if e not in stay]
    taken = {e[2] for e in old}
    leaving = {(e[0], e[1]) for e in out}
    for e in into:  # look before anything moves
        if e[2] not in taken and ps4.size(live(e)) is not None:
            raise Refused(f"{e[2]} was put on the PS4 by hand; move it away first")
        if (e[0], e[1]) not in leaving and ps4.size(home(e)) is None:
            raise Refused(f"'{e[0]}' is not complete on the PS4 ({e[1]} is missing)")
    say("Switching")
    if out:
        write_set(ps4, tid, "out", old_order, old)
        for e in out:
            ps4.rename(live(e), home(e))
    if not new:
        if now is not None:
            ps4.tidy(tid, {e[2] for e in (now[2] if now else [])})
        return
    write_set(ps4, tid, "in", order, new)
    for e in into:
        ps4.rename(home(e), live(e))
    lost = [e[2] for e in into if ps4.size(live(e)) is None]
    if lost:
        raise Refused(f"{len(lost)} file(s) did not arrive, e.g. {lost[0]}. Press Apply again")
    ps4.sweep(tid, {e[2] for e in out})
    write_set(ps4, tid, "done", order, new)


def sfo(data):
    """param.sfo → {key: text}; {} when it is something else."""
    try:
        magic, _, keys, values, count = struct.unpack_from("<4s4I", data)
        if magic != b"\0PSF" or count > 500:
            return {}
        out = {}
        for i in range(count):
            key, kind, used, _, at = struct.unpack_from("<HHIII", data, 20 + 16 * i)
            if kind == 0x0204:  # text; the others are numbers
                name = data[keys + key:data.index(b"\0", keys + key)].decode()
                out[name] = data[values + at:values + at + used].split(b"\0")[0].decode()
        return out
    except (struct.error, ValueError):
        return {}


# ---------------------------------------------------------------- the library
def picture(data):
    """→ file extension, or None when this is not a picture we show."""
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    return ".webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


class App:
    def __init__(self, drop, host="", port=pm.FTP_PORT, folder=None, key=""):
        self.drop, self.host, self.port = drop, host, port
        self.folder = folder       # mods for unpacked PS5 games, or None
        self.key = key             # what other devices must know, or "" when only this machine can connect
        self.console = threading.Lock()  # one PS4 job at a time
        self.files = threading.RLock()   # library data
        self.job = {"text": "", "done": 0, "total": 0}
        self.no_art = set()
        self.covers = threading.Lock()
        self.pages, self.seen = 0, 0.0  # pages that are open now, and when the last one opened or closed
        self.titles = {}           # {title ID: name on the PS4, "" = unknown, None = not a game}
        self.pending = {}          # {token: (folder, file name)}: uploads that wait for "which game?"
        for e in os.scandir(tempfile.gettempdir()):  # left behind by a restart
            with contextlib.suppress(OSError):
                if e.name.startswith(SORTING) and time.time() - e.stat().st_mtime > 86400:
                    shutil.rmtree(e.path)
        self.load()

    def load(self):
        try:
            with open(os.path.join(self.drop, DATA), encoding="utf-8") as fh:
                self.data = json.load(fh)
        except FileNotFoundError:
            self.data = {}

    # -- settings
    def settings(self, new=None):
        """→ the settings; with new = check, save and use them."""
        if new is None:
            return config.load()
        busy = self.job["text"] or self.folder and self.folder.job["state"] == "working"
        if busy or not self.console.acquire(blocking=False):
            raise Refused("wait until the console is done, then save again")
        try:
            with self.files:
                cfg = config.check(new)
                use(self, cfg)
                config.save(cfg)
        finally:
            self.console.release()
        return "Settings saved"

    def busy(self):
        return bool(self.job["text"]) or self.console.locked() or bool(self.folder and self.folder.job["state"] == "working")

    def page_open(self, write):
        """Lasts as long as the page is open; that is how the program knows when it can stop."""
        with self.files:
            self.pages, self.seen = self.pages + 1, time.monotonic()
        try:
            while True:
                write(b"\n")
                time.sleep(3)
        except OSError:
            pass
        finally:
            with self.files:
                self.pages, self.seen = self.pages - 1, time.monotonic()

    def installed(self):
        """→ the games on the PS4, for the wall of covers. Only reads. A game without a readable name has title ""."""
        if not self.console.acquire(timeout=15):
            raise Refused("still busy with the PS4")
        try:
            with self.ps4() as ps4:
                found = set().union(*map(ps4.ids, INSTALLED))
                for tid in sorted(found - set(self.titles)):
                    info = {}
                    for root in SFO:
                        with contextlib.suppress(ftplib.error_perm):
                            info = sfo(ps4.data(f"{root}/{tid}/param.sfo", 1 << 16) or b"")
                        if info:
                            break
                    self.titles[tid] = None if info.get("CATEGORY") in NO_GAME else " ".join(info.get("TITLE", "").split())
        except (ConnectionError, OSError, EOFError, ftplib.Error) as e:
            raise Refused("the PS4 does not answer. Is GoldHEN's FTP Server on?") from e
        finally:
            self.console.release()
        have = {t for t, _, _ in pm.read_drop(self.drop)[0]}
        games = [{"tid": t, "title": self.titles[t], "added": t in have} for t in found if self.titles[t] is not None]
        return {"games": sorted(games, key=lambda g: (not g["title"], g["title"].lower(), g["tid"]))}

    def ps4_cover(self, tid):
        """→ path of an installed game's cover: read from the PS4 once, then kept beside the mods."""
        if not self.titles.get(tid) and self.titles.get(tid) != "":
            return None  # only games installed() has seen
        path = os.path.join(self.drop, ".covers", tid + ".png")
        with self.covers:  # one at a time; the page asks for a whole wall of them
            if os.path.exists(path):
                return path
            if (tid, "cover") in self.no_art:
                return None
            data = None
            try:
                with self.ps4(timeout=10) as ps4:
                    for root in APPMETA:
                        with contextlib.suppress(ftplib.error_perm):
                            data = data or ps4.data(f"{root}/{tid}/icon0.png", MAX_ART)
            except (OSError, EOFError, ftplib.Error):
                return None  # no connection: asked again next time
            if not data or picture(data) != ".png":
                self.no_art.add((tid, "cover"))
                return None
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".new", "wb") as fh:
                fh.write(data)
            os.replace(path + ".new", path)
            return path

    def add_game(self, tid, title):
        """A PS4 game gets its folder; that is all the page needs to know about it."""
        tid, title = str(tid).strip().upper(), sm.fat_safe(str(title).strip())
        if not re.fullmatch(r"CUSA\d{5}", tid):
            raise Refused("the title ID is CUSA and 5 digits, for example CUSA12345")
        if any(t == tid for t, _, _ in pm.read_drop(self.drop)[0]):
            raise Refused("this game is already in the list")
        if title == "Mod":
            raise Refused("give the game a name")
        os.makedirs(os.path.join(self.drop, f"{tid} {title}"))
        return f"{title} added"

    def save(self):
        path = os.path.join(self.drop, DATA)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1, ensure_ascii=False)
        os.replace(path + ".tmp", path)

    @contextlib.contextmanager
    def ps4(self, timeout=20):
        if not self.host:
            raise ConnectionError("no address")
        with contextlib.redirect_stdout(io.StringIO()):
            ftp = sm.connect_ftp([self.host], self.port, "anonymous", "", timeout=timeout)[1]
        ps4 = Console(ftp)
        try:
            yield ps4
        finally:
            ps4.close()

    # -- reading
    def game(self, tid):
        """→ (folder path, saved data, {mod: info}) for one game."""
        for t, folder, archives in pm.read_drop(self.drop)[0]:
            if t == tid:
                return os.path.join(self.drop, folder), *self.library(tid, folder, archives)
        raise Refused(f"no game folder for {tid}")

    def library(self, tid, folder, archives):
        with self.files:
            game = self.data.setdefault(tid, {})
            for k, empty in (("mods", {}), ("order", []), ("on", []), ("profiles", {})):
                game.setdefault(k, empty)
            mods, changed = {}, False
            for a in archives:
                name, st = sm.mod_name(a), os.stat(a)
                if name in mods:
                    continue
                saved = game["mods"].setdefault(name, {})
                stamp = [os.path.basename(a), st.st_size, int(st.st_mtime)]
                if saved.get("stamp") != stamp or outdated(saved["inside"]):
                    saved.update(stamp=stamp, inside=inspect(a))
                    saved.setdefault("added", int(time.time()))
                    self.guess(saved, os.path.basename(a), folder[len(tid):])
                    changed = True
                if "files" in saved["inside"] and "kind" not in saved["inside"]:
                    saved["inside"]["kind"], changed = kind_of(tid, saved["inside"]), True
                mods[name] = {**saved["inside"], "archive": a, "saved": saved}
            order = [n for n in game["order"] if n in mods] + [n for n in mods if n not in game["order"]]
            order = together(order, packs_of(mods))
            on = [n for n in order if n in game["on"] and "files" in mods[n]]
            if changed or order != game["order"] or on != game["on"]:
                game["order"], game["on"] = order, on
                self.save()
            return game, mods

    @staticmethod
    def guess(saved, filename, title):
        """Nexus names a download 'Name-<mod id>-<version>-<time>.zip'."""
        m = NEXUS_RE.search(os.path.splitext(filename)[0])
        if m:
            saved.setdefault("version", m[2].replace("-", "."))
            saved.setdefault("link", f"https://www.nexusmods.com/{re.sub(r'[^a-z0-9]', '', title.lower())}/mods/{m[1]}")

    def state(self):
        """All from the mods folder, so the page is there at once; the PS4 is asked separately."""
        out = []
        for tid, folder, archives in pm.read_drop(self.drop)[0]:
            game, mods = self.library(tid, folder, archives)
            hits, packs = clashes(game["on"], mods), packs_of(mods)
            out.append({
                "tid": tid, "title": folder[len(tid):].strip(" -_") or tid, "on": game["on"],
                "cover": self.art(tid, "_cover", True), "hero": self.art(tid, "_hero", True),
                "applied": game.get("applied"), "profiles": game["profiles"],
                "mods": [{"name": n, "files": len(mods[n].get("files", [])), "size": mods[n].get("size", 0),
                          "list": mods[n].get("files", [])[:40], "problem": mods[n].get("problem"),
                          "convert": bool(mods[n].get("convert")), "blocked": bool(mods[n].get("blocked")),
                          "names": bool(mods[n].get("names")),
                          "choose": mods[n].get("choose"), "pack": packs.get(n),
                          "kind": mods[n]["saved"].get("kind") or mods[n].get("kind", ""), "auto": mods[n].get("kind", ""),
                          # equal = these versions replace exactly the same files, so only one can show
                          "same": zlib.crc32(repr(sorted(contents(mods[n]))).encode()) if n in packs and "files" in mods[n] else None,
                          "anyway": bool(mods[n].get("anyway")), "art": self.art(tid, n, True),
                          "clash": hits.get(n), **{k: mods[n]["saved"].get(k, "") for k in
                                                   ("version", "link", "about", "notes", "status", "added")}}
                         for n in game["order"]]})
        return {"games": out, "drop": self.drop, "folder": bool(self.folder), "ps4": bool(self.host), "version": __version__}

    def ask_ps4(self):
        """What is live right now; also picks up the games' own artwork once."""
        if not self.host:
            return {"up": False, "problem": "Enter your PS4's address in Settings"}
        if not self.console.acquire(blocking=False):
            return {"up": True, "busy": True}
        try:
            with self.ps4(timeout=5) as ps4:
                for tid, folder, archives in pm.read_drop(self.drop)[0]:
                    now = read_set(ps4, tid)
                    one = pm.active(ps4, tid) if now is None else None
                    applied = now[1] if now else [one] if one else []
                    with self.files:
                        game, mods = self.library(tid, folder, archives)
                        first = "applied" not in game
                        game["applied"] = applied if not now or now[0] == "done" else ["?"]
                        if first:
                            game["on"] = [n for n in game["order"] if n in applied]
                        self.save()
                    self.fetch_art(ps4, tid)
            return {"up": True}
        except ConnectionError:
            return {"up": False, "problem": NO_FTP}
        except (OSError, EOFError, ftplib.Error, Refused) as e:
            return {"up": False, "problem": f"PS4 connection problem: {e}"}
        finally:
            self.console.release()

    # -- pictures
    def art_base(self, tid, name):
        if "/" in name or name.startswith("."):
            raise Refused("bad name")
        for t, folder, _ in pm.read_drop(self.drop)[0]:
            if t == tid:
                return os.path.join(self.drop, folder, ".art", name)
        raise Refused(f"no game folder for {tid}")

    def art(self, tid, name, stamp=False):
        """→ path, or with stamp a number that changes when the picture does (0 = none)."""
        base = self.art_base(tid, name)
        for ext in (".jpg", ".png", ".webp"):
            with contextlib.suppress(OSError):
                when = int(os.stat(base + ext).st_mtime)
                return when if stamp else base + ext
        return 0 if stamp else None

    def set_art(self, tid, name, data):
        ext = picture(data)
        if ext is None:
            raise Refused("use a JPG, PNG or WebP picture")
        base = self.art_base(tid, name)
        os.makedirs(os.path.dirname(base), exist_ok=True)
        with open(base + ".new", "wb") as fh:
            fh.write(data)
        os.replace(base + ".new", base + ext)
        for other in {".jpg", ".png", ".webp"} - {ext}:  # the picture this one replaces
            with contextlib.suppress(FileNotFoundError):
                os.remove(base + other)
        return "Picture saved"

    def fetch_art(self, ps4, tid):
        for name, source in (("_cover", "icon0.png"), ("_hero", "pic1.png")):
            if (tid, name) in self.no_art or self.art(tid, name):
                continue
            self.no_art.add((tid, name))
            for root in APPMETA:
                with contextlib.suppress(ftplib.Error, Refused):
                    data = ps4.data(f"{root}/{tid}/{source}", MAX_ART)
                    if data:
                        self.set_art(tid, name, data)
                        break

    # -- changing
    def choose(self, tid, order, on):
        """Save the wanted list. Nothing happens on the PS4 before Apply."""
        with self.files:
            _, game, mods = self.game(tid)
            if sorted(order) != sorted(mods) or not set(on) <= set(mods):
                raise Refused("the list changed meanwhile; refresh the page")
            bad = [n for n in on if "files" not in mods[n]]
            if bad:
                raise Refused(f"'{bad[0]}' can't be switched on: {mods[bad[0]]['problem']}")
            game["order"], game["on"] = list(order), [n for n in order if n in on]
            self.save()

    def apply(self, tid):
        if not self.console.acquire(blocking=False):
            raise Refused("still busy with the PS4")
        try:
            _, game, mods = self.game(tid)
            order = list(game["on"])
            usable = {n: m for n, m in mods.items() if "files" in m}
            self.job = {"text": "Connecting", "done": 0, "total": 0}
            with self.ps4() as ps4:
                new = [n for n in order if ps4.size(f"{pm.STORE}/{tid}/{n}/{pm.MARKER}") is None
                       and pm.active(ps4, tid) != n]
                self.job["total"] = sum(usable[n]["size"] for n in new)
                ps4.report = lambda n: self.job.update(done=self.job["done"] + n)
                with self.files:
                    game["applied"] = ["?"]  # until it is really done
                    self.save()
                apply_set(ps4, tid, order, usable, lambda text: self.job.update(text=text))
            with self.files:
                game["applied"] = order
                self.save()
            return "Original game is back. Start it on the PS4." if not order else \
                f"{len(order)} mod{'s are' if len(order) > 1 else ' is'} live. Start the game on the PS4."
        finally:
            self.job = {"text": "", "done": 0, "total": 0}
            self.console.release()

    def edit(self, tid, name, values):
        with self.files:
            _, _, mods = self.game(tid)
            if name not in mods:
                raise Refused("this mod is gone; refresh the page")
            clean = {k: str(values[k]).strip()[:4000] for k in ("version", "link", "about", "notes", "status")
                     if k in values}
            if clean.get("link") and urlsplit(clean["link"]).scheme not in ("http", "https"):
                raise Refused("the link must start with https://")
            if "kind" in values:
                if values["kind"] not in ("", *KINDS):
                    raise Refused("unknown type")
                clean["kind"] = values["kind"]
            if clean.get("status", "") not in STATUS:
                raise Refused("unknown status")
            mods[name]["saved"].update(clean)
            self.save()
        return "Saved"

    def profile(self, tid, action, name):
        name = str(name).strip()[:40]
        with self.files:
            _, game, mods = self.game(tid)
            if not name:
                raise Refused("give the profile a name")
            if action == "save":
                game["profiles"][name] = list(game["on"])
                text = f"Profile '{name}' saved"
            elif name not in game["profiles"]:
                raise Refused("this profile is gone; refresh the page")
            elif action == "delete":
                del game["profiles"][name]
                text = f"Profile '{name}' removed; its mods stay"
            elif action == "use":
                want = [n for n in game["profiles"][name] if "files" in mods.get(n, {})]
                gone = len(game["profiles"][name]) - len(want)
                rest = [n for n in game["order"] if n not in want]
                game["order"], game["on"] = rest + want, want
                text = f"'{name}' chosen" + (f"; {gone} of its mods no longer here" if gone else "")
            else:
                raise Refused("unknown action")
            self.save()
        return text

    # -- the PS5: mods beside an unpacked game
    def beside(self, job):
        if not self.folder:
            raise Refused("choose the folder with your unpacked PS5 games in Settings first")
        try:
            return job(self.folder)
        except pf.No as e:
            raise Refused(str(e)) from e

    def remove(self, tid, name):
        with self.files:
            folder, game, mods = self.game(tid)
            if name not in mods:
                raise Refused("this mod is already gone")
            if name in game["on"] or name in (game.get("applied") or []) or "?" in (game.get("applied") or []):
                raise Refused("switch it off and press Apply first")
            bin_ = os.path.join(folder, ".removed")
            os.makedirs(bin_, exist_ok=True)
            target = os.path.join(bin_, os.path.basename(mods[name]["archive"]))
            if os.path.exists(target):
                target = os.path.join(bin_, f"{int(time.time())} {os.path.basename(target)}")
            os.rename(mods[name]["archive"], target)
        return f"'{name}' moved to the .removed folder"

    # -- one button for every download: find its game
    def ps4_games(self):
        """→ {title ID: title}: the games with a mods folder"""
        return {tid: folder[len(tid):].strip(" -_") or tid for tid, folder, _ in pm.read_drop(self.drop)[0]}

    def which(self, name, path, hint):
        """→ [(place, title ID)] this download can belong to. Only what its contents or its name show."""
        ps4, ps5g = self.ps4_games(), self.folder.games() if self.folder else {}
        with tempfile.TemporaryDirectory(prefix="modshuttle-") as tmp:
            unpack(path, tmp)
            found = sm.list_files(tmp)
            native = self.beside(lambda f: f.match(tmp, found)) if self.folder else None
            if native:  # the same parts as a PS5 game here; the PS4 edition of that game is possible too
                same = {pf.plain(ps5g[t]["title"]) for t in native}
                return [("ps5", t) for t in native] + [("ps4", t) for t, title in ps4.items() if pf.plain(title) in same]
            if native == [] and hint and hint[0] == "ps5" and hint[1] in ps5g:  # no game here has its parts: the open one, its card says so
                return [hint]
            ids = {p.upper() for f in found for p in f.split("/")} & set(ps4)
            if ids:
                return [("ps4", t) for t in sorted(ids)]
            inside = [n for f in found for n in (unreal_names(os.path.join(tmp, f)) if f.lower().endswith(".pak") else ())]
        keys, roots = contents(inspect(path)), projects(inside)
        good = {}
        for tid, _, _ in pm.read_drop(self.drop)[0]:
            other = [contents(m) for m in self.game(tid)[2].values()]
            n = max((len(keys & k) for k in other), default=0)
            if n or roots and any(roots & projects(k) for k in other):
                good[tid] = n
        if good:
            return [("ps4", t) for t, n in good.items() if n * 2 >= max(good.values())]
        said = f" {pf.plain(name)} "
        named = [("ps4", t) for t, title in ps4.items() if len(pf.plain(title)) > 5 and f" {pf.plain(title)} " in said]
        return named or ([hint] if hint and hint[0] == "ps4" and hint[1] in ps4 else [])

    def sort_in(self, name, stream, length, hint=None):
        """Any download → into the folder of its game; or, when that can't be seen, the question which game."""
        if name != os.path.basename(name) or "\\" in name or name.startswith(".") or not name.isprintable() \
                or not name.lower().endswith(sm.ARCHIVE_EXT):
            raise Refused("only .zip, .rar and .7z files")
        if not 0 < length <= MAX_UPLOAD:
            raise Refused("empty file, or larger than 4 GB")
        folder = tempfile.mkdtemp(prefix=SORTING)
        keep = False
        try:
            path = os.path.join(folder, name)
            with open(path, "wb") as fh:
                left = length
                while left:
                    block = stream.read(min(left, 1 << 20))
                    if not block:
                        raise Refused("the upload stopped halfway")
                    fh.write(block)
                    left -= len(block)
            can = self.which(name, path, hint)
            if hint in can:
                can = [hint]
            if len(can) == 1:
                return self.put_in(can[0], name, path)
            ps4 = self.ps4_games()
            ps5g = self.folder.games() if self.folder else {}
            can = can or [*(("ps5", t) for t in ps5g), *(("ps4", t) for t in ps4)]
            if not can:
                raise Refused("add the game first: Other game, then Add a PS4 game")
            token, keep = os.path.basename(folder), True
            self.pending[token] = (folder, name)
            rows = [{"place": p, "tid": t, "title": ps4[t] if p == "ps4" else ps5g[t]["title"]} for p, t in can]
            return {"ask": token, "games": sorted(rows, key=lambda r: ((r["place"], r["tid"]) != hint, r["title"].lower()))}
        finally:
            if not keep:
                shutil.rmtree(folder)

    def sort_to(self, token, place, tid):
        """The answer to "which game?"; no place = never mind."""
        folder, name = self.pending.pop(token, (None, None))
        if not folder:
            raise Refused("this upload is gone; add it again")
        try:
            return self.put_in((place, tid), name, os.path.join(folder, name)) if place else {"message": f"'{name}' was not added"}
        finally:
            shutil.rmtree(folder)

    def put_in(self, where, name, path):
        place, tid = where
        with open(path, "rb") as fh:
            size = os.path.getsize(path)
            if place == "ps5":
                text = self.beside(lambda f: f.add(tid, name, fh, size, MAX_UPLOAD))
                title = self.folder.games()[tid]["title"]
            elif tid in (games := self.ps4_games()):
                text, title = self.upload(tid, name, fh, size), games[tid]
            else:
                raise Refused("this game is not here")
        return {"message": f"{title} ({place.upper()}): {text}", "place": place, "tid": tid}

    def upload(self, tid, name, stream, length):
        """Check the archive first, then give it its real name. Never overwrites."""
        if name != os.path.basename(name) or "\\" in name or name.startswith(".") or not name.isprintable() \
                or not name.lower().endswith(sm.ARCHIVE_EXT):
            raise Refused("only .zip, .rar and .7z files")
        if not 0 < length <= MAX_UPLOAD:
            raise Refused("empty file, or larger than 4 GB")
        folder, _, mods = self.game(tid)
        final, mod = os.path.join(folder, name), sm.mod_name(name)
        if os.path.exists(final) or mod in mods or mod.startswith((".", "_")):
            raise Refused(f"there is already a mod called '{mod}' for this game")
        with tempfile.TemporaryDirectory(prefix=".upload-", dir=folder) as tmp:
            part = os.path.join(tmp, name)
            with open(part, "wb") as fh:
                left = length
                while left:
                    block = stream.read(min(left, 1 << 20))
                    if not block:
                        raise Refused("the upload stopped halfway")
                    fh.write(block)
                    left -= len(block)
            info = inspect(part)
            if "problem" in info and not info.get("convert") and not info.get("blocked"):
                raise Refused(info["problem"])
            if os.path.exists(final):
                raise Refused(f"'{name}' appeared meanwhile")
            os.rename(part, final)
        self.game(tid)
        if info.get("convert"):
            return self.convert(tid, mod)
        return f"'{mod}' can't work: {info['problem']}" if info.get("blocked") else f"'{mod}' added. Switch it on when you like."

    def first_patch(self, tid, game):
        """The game's first free patch number: known, remembered, or counted on the PS4 while the game runs."""
        if tid in cv.GAMES or game.get("first"):
            return game.get("first")
        pak = f"/mnt/sandbox/{tid}_000/app0/re_chunk_000.pak"
        with contextlib.suppress(ConnectionError, OSError, EOFError, ftplib.Error):
            with self.console, self.ps4(timeout=5) as ps4:
                if ps4.size(pak) is not None:
                    n = next((i for i in range(1, 1000) if ps4.size(f"{pak}.patch_{i:03d}.pak") is None), None)
                    game["first"] = n
        return game.get("first")

    @contextlib.contextmanager
    def running(self, tid):
        """The game that is running on the PS4 now, to look up its files."""
        connect = lambda: sm.connect_ftp([self.host], self.port, "anonymous", "", timeout=20)[1]  # noqa: E731
        try:
            with self.console, contextlib.redirect_stdout(io.StringIO()):
                yield ue.Game(connect, tid)
        except ue.NotRunning:
            raise cv.AskPs4(f"the PS4 answers, but this game ({tid}) is not running. Start it and wait for the title screen. {AGAIN}") from None
        except ConnectionError as e:
            raise cv.AskPs4(f"the PS4 does not answer ({e}). Turn on GoldHEN's FTP Server and start the game. {AGAIN}") from None
        except (OSError, EOFError, ftplib.Error) as e:
            raise cv.AskPs4(f"reading the game on the PS4 went wrong ({e or type(e).__name__}). {AGAIN}") from None

    def from_game(self, tmp, found, tid, name, anyway, only):
        """Unreal paks and loose files → what cv.convert returns, but with finished files instead of bytes."""
        skip = lambda f: f.lower().endswith(cv.IGNORE) or cv.diagnose([f]) is not None  # noqa: E731
        why = cv.diagnose([f for f in found if not f.lower().endswith(".pak")])
        if why and (not anyway or not ue.paks_in(tmp, found) and all(map(skip, found))):
            raise cv.CannotConvert(why)
        try:
            with self.running(tid) as game:
                made = ue.convert(tmp, found, game, tempfile.mkdtemp(dir=tmp), name, anyway, only, skip)
        except ue.Choose as e:
            raise cv.Choose({i: (os.path.splitext(os.path.basename(i))[0], {}) for i in e.ids}) from None
        except ue.No as e:
            raise cv.CannotConvert(str(e)) from None
        bad = [d for d, _ in made["parts"] if d.lower().endswith(pm.HAND_ONLY_EXT)]
        if bad:
            raise cv.CannotConvert(f"replaces {bad[0]}, which this page can't switch on and off")
        return [{"info": {}, **made, "left": made["left"] or bool(why)}], []

    def from_containers(self, tmp, found, tid, name, anyway, only):
        """Unreal models and pictures (.utoc + .ucas + .pak) → like from_game. The game need not run."""
        ours = {f[:-5].lower(): f for f in assets.tocs(found)}
        paks = {f[:-4].lower(): f for f in found if f.lower().endswith(".pak")}
        choices = sorted([*ours.values(), *(f for stem, f in paks.items() if stem not in ours)])
        why = cv.diagnose([f for f in found if not f.lower().endswith((".pak", ".utoc", ".ucas"))])
        if why and not anyway:
            raise cv.CannotConvert(why)
        if only is None and len(choices) > 1:
            raise cv.Choose({f: (os.path.splitext(os.path.basename(f))[0],
                                 {"about": os.path.basename(os.path.dirname(f))}) for f in choices})
        pick = choices[0] if only is None else only
        if pick not in choices:
            raise cv.CannotConvert("does not hold that version any more; refresh the page")
        stem = os.path.splitext(pick)[0]
        if stem.lower() not in ours:
            return self.from_game(tmp, [pick], tid, name, anyway, pick)
        if tid not in assets.SEEN and not anyway:
            raise cv.CannotConvert("brings Unreal models or pictures, and I have not compared this game's PC and PS4 versions yet")
        pak = paks.get(stem.lower())
        if not pak:
            raise cv.CannotConvert(f"misses the .pak that belongs with {os.path.basename(pick)}")
        if ue.names(os.path.join(tmp, pak)):
            raise cv.CannotConvert(f"also has files inside {os.path.basename(pak)}, and I can't convert the two together yet")
        label = os.path.basename(stem) if only is not None else name
        base = os.path.join(tempfile.mkdtemp(dir=tmp), f"{ue.slug(label)}_{ue.FIRST}_p")
        try:
            done = assets.run(os.path.join(tmp, pick), base, anyway)
        except assets.No as e:
            raise cv.CannotConvert(str(e)) from None
        parts = [(f"{ue.FOLDER}/{os.path.basename(base)}{end}", src) for end, src in (
            (".pak", os.path.join(tmp, pak)), (".ucas", base + ".ucas"), (".utoc", base + ".utoc"))]
        return [{"info": {}, "label": label, "files": done["files"], "missing": 0, "left": bool(why),
                 "unknown": done["unknown"], "parts": parts}], []

    def get_names(self, tid):
        """The list of a game's file names, from the project that makes it. Only when the user asks for it."""
        folder, _, mods = self.game(tid)
        url = cv.list_url(tid, os.path.basename(folder), self.titles.get(tid))
        if not url:
            raise Refused("I don't know a list for this game. The guide says how to add one yourself")
        self.job = {"text": "Getting the list of file names", "done": 0, "total": 0}
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                data = r.read(MAX_LIST + 1)
            if len(data) > MAX_LIST:
                raise Refused("that list is far too big to be right")
            self.job["text"] = "Preparing the list"
            n = cv.save_names(tid, data.decode("utf-8", "replace"))
        except (OSError, http.client.HTTPException) as e:
            raise Refused(f"the list did not arrive ({e}). Is this computer online?") from e
        except cv.CannotConvert as e:
            raise Refused(f"The {e}") from e
        finally:
            self.job = {"text": "", "done": 0, "total": 0}
        with self.files:
            for m in mods.values():  # everything that waited for it can be tried again
                if m.get("names"):
                    m["saved"]["inside"] = {"problem": "needs converting for the PS4 first", "convert": True}
            self.save()
        return {"message": f"{n:,} file names ready"}

    def convert(self, tid, name, anyway=False, only=None):
        """PC download → PS4 mod(s) beside it; the download moves to originals/. Or the reason why not.

        anyway = leave out what the PS4 can't run and convert the rest.
        only = the versions picked from a big pack; the pack stays in the list, to pick more later.
        """
        folder, game, mods = self.game(tid)
        if name not in mods or not any(mods[name].get(k) for k in ("convert", "blocked", "choose", "names")):
            raise Refused("nothing to convert here; refresh the page")
        if only is not None and (not isinstance(only, list) or not only or not mods[name].get("choose")):
            raise Refused("tick at least one version")
        archive, saved = mods[name]["archive"], mods[name]["saved"]
        names, skipped, missing, left, unknown = [], [], 0, False, 0
        with tempfile.TemporaryDirectory(prefix="modshuttle-") as tmp:
            unpack(archive, tmp)
            found = sm.list_files(tmp)
            engine = cv.is_native(found) or any(cv.is_pc_pak(p) or cv.is_engine_pak(p) for p in (
                os.path.join(tmp, f) for f in found if f.lower().endswith(".pak")))
            files = not engine and (anyway or not cv.diagnose(found) or ue.verdict(tmp, found) == "")
            containers = not engine and bool(assets.tocs(found))
            first = None if files or containers else self.first_patch(tid, game)
            for pick in [None] if only is None else only:  # one at a time: a big pack doesn't fit in memory
                try:
                    made, no = self.from_containers(tmp, found, tid, name, anyway, pick) if containers else \
                        self.from_game(tmp, found, tid, name, anyway, pick) if files else \
                        cv.convert(tmp, found, tid, first, anyway, None if pick is None else [pick])
                except cv.Choose as e:
                    with self.files:
                        saved["inside"] = {"problem": str(e), "choose": e.versions, "anyway": anyway}
                        self.save()
                    return f"'{name}': {e}"
                except cv.AskPs4 as e:
                    if pick is None:
                        with self.files:
                            saved["inside"] = {"problem": str(e), "convert": True, "blocked": False}
                            self.save()
                    return f"'{name}' is not converted: {e}"
                except cv.CannotConvert as e:
                    if pick is not None:
                        skipped.append(str(e))
                        continue
                    with self.files:
                        saved["inside"] = {"problem": f"This mod {e}.", "convert": False,
                                           "blocked": not isinstance(e, cv.NeedList), "names": isinstance(e, cv.NeedList)}
                        self.save()
                    return f"'{name}' is not converted: This mod {e}."
                skipped += no
                new = self.keep_converted(tid, folder, game, name, saved, made, pick is not None or len(made) > 1)
                names += new
                missing += sum(m["missing"] for m in made)
                left = left or any(m["left"] for m in made)
                unknown += sum(m.get("unknown", 0) for m in made)
                if pick is not None:
                    with self.files:
                        for v in saved["inside"]["choose"]:
                            if v["id"] == pick:
                                v["made"] = new[0]
                        self.save()
        if only is None:
            with self.files:
                keep = os.path.join(folder, "originals")
                os.makedirs(keep, exist_ok=True)
                target = os.path.join(keep, os.path.basename(archive))
                if os.path.exists(target):
                    target = os.path.join(keep, f"{int(time.time())} {os.path.basename(archive)}")
                os.rename(archive, target)
                self.save()
        self.game(tid)
        if not names:
            return f"'{name}' is not converted: it {skipped[0]}"
        text = f"Converted: '{names[0]}'" if len(names) == 1 else f"Converted {len(names)} versions; switch on what you want"
        text += f". {missing} file(s) without a known name are left out" if missing else ""
        text += f". {unknown} file(s) of a kind I don't know went over unchanged, so it may hang the game" if unknown else ""
        return text + (f". {len(skipped)} other version(s) can't work: it {skipped[0]}" if skipped
                       else ". Windows parts are left out, so it may do nothing or hang the game." if left
                       else ". Not tested on the PS4 yet.")

    def keep_converted(self, tid, folder, game, name, saved, made, several):
        """Write converted mods into the game's folder → their names. Never overwrites."""
        names = []
        for m in made:
            label = m["label"] if several else ""
            label = label[len(name):].strip(" -_") if label.lower().startswith(name.lower()) else label
            label = sm.fat_safe(label or "PS4")[:56].strip()
            for n in range(1, 1000):  # names are cut at 80 characters, so two long ones can become the same
                end = f" ({label}{f' {n}' if n > 1 else ''})"
                new = sm.fat_safe(name[:80 - len(end)].strip() + end)
                if new not in names and not os.path.exists(os.path.join(folder, new + ".zip")):
                    break
                if not several:
                    raise Refused(f"'{new}' is already in the library; remove it first")
            names.append(new)
        with self.files:
            for new, m in zip(names, made):
                part = os.path.join(folder, f".{new}.part")
                with zipfile.ZipFile(part, "w") as z:
                    if "pak" in m:
                        z.writestr(f"{tid}/{m['name']}", m["pak"])
                    for dst, path in m.get("parts", []):
                        z.write(path, f"{tid}/{dst}")
                os.rename(part, os.path.join(folder, new + ".zip"))
                info = m["info"]
                game["mods"][new] = {"version": info.get("version") or saved.get("version", ""),
                                     "link": saved.get("link", ""), "about": info.get("about", "")[:300],
                                     **({"pack": name} if several else {})}
                with contextlib.suppress(OSError, Refused):
                    if os.path.getsize(info.get("picture", "")) <= MAX_ART:
                        with open(info["picture"], "rb") as fh:
                            self.set_art(tid, new, fh.read())
            self.save()
        return names


# ---------------------------------------------------------------- HTTP
def local_name(host: str) -> bool:
    host = urlsplit("//" + host).hostname or ""
    try:
        return host == "localhost" or bool(ipaddress.ip_address(host))
    except ValueError:
        return False


def handler(app):
    class Handler(BaseHTTPRequestHandler):
        timeout = 60

        def log_message(self, *args):
            pass

        def send(self, code, body, ctype="application/json", cache="no-store"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", cache),
                         ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
                                                     "frame-ancestors 'none'"), ("Connection", "close")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def allowed(self):
            """This machine always; another device only with the key."""
            if not app.key or ipaddress.ip_address(self.client_address[0]).is_loopback:
                return True
            mine = [c.strip().partition("=")[2] for c in self.headers.get("Cookie", "").split(";") if c.strip().startswith(COOKIE + "=")]
            return any(hmac.compare_digest(c.encode(), app.key.encode()) for c in mine)

        def run(self, job):
            try:
                self.send(200, job())
            except ConnectionError:
                self.send(503, {"error": NO_FTP})
            except (OSError, EOFError, ftplib.Error) as e:
                self.send(502, {"error": f"Problem: {e}. Nothing is lost; press Apply again."})
            except (Refused, zipfile.BadZipFile, ValueError, KeyError, TypeError, AttributeError) as e:
                self.send(400, {"error": str(e)})

        def do_GET(self):
            path = urlsplit(self.path).path
            if not local_name(self.headers.get("Host", "")):
                return self.send(403, {"error": "open this page by IP address or localhost"})
            if not self.allowed():
                given = parse_qs(urlsplit(self.path).query).get("key", [""])[0]
                if path == "/" and hmac.compare_digest(given.encode(), app.key.encode()):
                    self.send_response(303)
                    for k, v in (("Location", "/"), ("Set-Cookie", f"{COOKIE}={app.key}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000"),
                                 ("Content-Length", "0"), ("Referrer-Policy", "no-referrer"), ("Connection", "close")):
                        self.send_header(k, v)
                    self.close_connection = True
                    return self.end_headers()
                return self.send(403, {"error": "open the page with the whole address ModShuttle printed at its start, with ?key= in it"})
            if path == "/":
                with open(PAGE, "rb") as fh:
                    return self.send(200, fh.read(), "text/html; charset=utf-8")
            if path == "/font" and os.path.isfile(FONT):
                with open(FONT, "rb") as fh:
                    return self.send(200, fh.read(), "font/woff2", "private, max-age=604800")
            if path == "/api/here":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                def write(data):
                    self.wfile.write(data)
                    self.wfile.flush()
                return app.page_open(write)
            if path == "/api/ps5-mods":
                return self.run(lambda: app.beside(lambda f: f.state()))
            if path == "/api/ps5-mods-now":
                return self.run(lambda: app.beside(lambda f: f.now(parse_qs(urlsplit(self.path).query)["tid"][0])))
            jobs = {"/api/state": app.state, "/api/settings": app.settings, "/api/ps4": app.ask_ps4, "/api/ps4-games": app.installed, "/api/job": lambda: app.job}
            if path in jobs:
                return self.run(jobs[path])
            parts = [unquote(p) for p in path.split("/")]
            if len(parts) == 4 and parts[1] == "art":
                with contextlib.suppress(Refused, OSError):
                    found = app.art(parts[2], parts[3])
                    if found:
                        with open(found, "rb") as fh:
                            kind = {"jpg": "jpeg"}.get(found.rsplit(".", 1)[1], found.rsplit(".", 1)[1])
                            return self.send(200, fh.read(), "image/" + kind, "private, max-age=31536000")
            if len(parts) == 3 and parts[1] == "ps4art":
                with contextlib.suppress(OSError):
                    found = app.ps4_cover(parts[2])
                    if found:
                        with open(found, "rb") as fh:
                            return self.send(200, fh.read(), "image/png", "private, max-age=604800")
            if len(parts) == 4 and parts[1] == "ps5art" and app.folder:
                with contextlib.suppress(OSError):
                    found = app.folder.picture(parts[2], parts[3])
                    if found:
                        with open(found, "rb") as fh:
                            return self.send(200, fh.read(), "image/png", "private, max-age=604800")
            return self.send(404, {"error": "not found"})

        def do_POST(self):
            url = urlsplit(self.path)
            if not local_name(self.headers.get("Host", "")) or self.headers.get("X-ModShuttle") != "1" or not self.allowed():
                return self.send(403, {"error": "not from this page"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self.send(411, {"error": "no length"})
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/upload":
                return self.run(lambda: {"message": app.upload(q["tid"], q["name"], self.rfile, length)})
            if url.path == "/api/sort":
                hint = (q["place"], q["on"]) if q.get("place") in ("ps4", "ps5") and q.get("on") else None
                return self.run(lambda: app.sort_in(q["name"], self.rfile, length, hint))
            if url.path == "/api/ps5-mods-add":
                return self.run(lambda: {"message": app.beside(lambda f: f.add(q["tid"], q["name"], self.rfile, length, MAX_UPLOAD))})
            if url.path == "/api/art":
                if not 0 < length <= MAX_ART:
                    return self.send(400, {"error": "picture is empty or larger than 12 MB"})
                return self.run(lambda: {"message": app.set_art(q["tid"], q["name"], self.rfile.read(length))})
            jobs = {"/api/choose": lambda d: app.choose(d["tid"], d["order"], d["on"]),
                    "/api/apply": lambda d: app.apply(d["tid"]),
                    "/api/edit": lambda d: app.edit(d["tid"], d["name"], d["values"]),
                    "/api/profile": lambda d: app.profile(d["tid"], d["action"], d["name"]),
                    "/api/convert": lambda d: app.convert(d["tid"], d["name"], d.get("anyway") is True, d.get("only")),
                    "/api/settings": app.settings,
                    "/api/names": lambda d: app.get_names(d["tid"])["message"],
                    "/api/add-game": lambda d: app.add_game(d["tid"], d["title"]),
                    "/api/ps5-mods-choose": lambda d: app.beside(lambda f: f.choose(d["tid"], d["order"], d["on"])),
                    "/api/ps5-mods-do": lambda d: app.beside(lambda f: f.start(d["tid"], d["what"])),
                    "/api/ps5-mods-move": lambda d: app.beside(lambda f: f.move(d["tid"], d["to"])),
                    "/api/ps5-mods-mark": lambda d: app.beside(lambda f: f.mark(d["tid"], d["name"], d["mark"])),
                    "/api/ps5-mods-kind": lambda d: app.beside(lambda f: f.sort_as(d["tid"], d["name"], d["kind"])),
                    "/api/ps5-mods-remove": lambda d: app.beside(lambda f: f.remove(d["tid"], d["name"])),
                    "/api/remove": lambda d: app.remove(d["tid"], d["name"])}
            if url.path == "/api/sort-to" and 0 < length < 2000:
                d = json.loads(self.rfile.read(length))
                return self.run(lambda: app.sort_to(d["token"], d.get("place"), d.get("tid")))
            if url.path in jobs and 0 < length < 200_000:
                return self.run(lambda: {"message": jobs[url.path](json.loads(self.rfile.read(length)))})
            return self.send(404, {"error": "not found"})
    return Handler


def use(app, cfg):
    """Point the page at these consoles and folders. Folders of our own are made, the games folder is not."""
    ps4, ps5 = os.path.join(cfg["mods"], "PS4"), os.path.join(cfg["mods"], "PS5")
    try:
        os.makedirs(ps4, exist_ok=True)
        folder = None
        if cfg["ps5"] and cfg["ps5_games"]:
            os.makedirs(ps5, exist_ok=True)
            pf.tool.ADDR, pf.tool.ENGINE = cfg["ps5"], cfg["engine"]
            pf.tool.STAGE, pf.tool.SEES = cfg["stage"] or config.STAGE, cfg["stage_seen"]
            folder = pf.FolderMods(ps5, cfg["ps5_games"], unpack, sm)
    except OSError as e:
        raise Refused(f"can't use this folder: {e}") from e
    app.drop, app.host, app.port, app.folder = ps4, cfg["ps4"], cfg["ps4_port"], folder
    app.no_art.clear()
    app.titles.clear()
    app.load()


def serve(port=PORT, lan=False):
    """→ (server, address for this machine, key). The caller runs serve_forever()."""
    cfg = config.load()
    cv.NAMES = config.HOME
    os.makedirs(os.path.join(cfg["mods"], "PS4"), exist_ok=True)
    app = App(os.path.join(cfg["mods"], "PS4"), key=config.key() if lan else "")
    use(app, cfg)
    server = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), handler(app))
    server.daemon_threads = True
    server.app = app
    return server, f"http://localhost:{server.server_port}/", app.key
