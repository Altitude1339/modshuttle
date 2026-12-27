#!/usr/bin/env python3
"""PC mods for Unreal games that run as an unpacked FOLDER on the PS5.

The work on the PS5 is in ps5.py (how and why: its first lines), through ps5upload's engine.
This module keeps the mods, says beforehand what it can see, and runs one job at a time.

  <games>/**/eboot.bin                      your unpacked games, only read
  <root>/<TITLE ID> <title>/<mod>.zip       one mod: exactly one .pak, .ucas and .utoc
  <root>/<TITLE ID> <title>/.removed/       what was removed on the page
  <root>/<TITLE ID> <title>/.originals/     the PC version of a mod whose pictures were converted
  <root>/.ps5-folder-mods.json              order, what is wanted, what was put on
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import struct
import tempfile
import threading
import time
import zipfile

from . import ps5 as tool
from . import unreal_assets as assets

No = tool.No
TID = re.compile(r"PPSA\d{5}")
BOX = re.compile(r"([A-Z]{4}\d{5})_\d+")  # a running game's folder in /mnt/sandbox
DATA = ".ps5-folder-mods.json"
PICTURES = {"icon": ("icon0.png",), "pic": ("pic1.png", "pic0.png")}
HEAVY = {3, 4, 5}  # kinds of piece that hold the big data of pictures, models and sound
CONVERTER = 7  # one higher when unreal_assets.py learns more: mods it could not convert are tried again
MARKS = ("", "works", "broken")
MENU = assets.class_id("/Script/UMG/WidgetBlueprintGeneratedClass")
KINDS = "LAPGHWCBMUSVXO"  # loader and menus, armor (outfits), pictures and materials, gameplay; the rest as on the PS4 page, by hand only
AWAY = "PS5 not reachable. Is it on, with the ps5upload helper running?"


def piece_ids(path):
    """The ids in a game's .utoc without its other lists: these can be 10 MB each."""
    with open(path, "rb") as fh:
        head = fh.read(144)
        if len(head) < 144 or head[:16] != tool.MAGIC:
            what = "is empty or not completely copied" if not head.strip(b"\0") else f"starts with {head[:8].hex()}, not what I expect"
            raise No(f"{os.path.basename(path)} ({os.path.getsize(path)} bytes) {what}")
        size, n = struct.unpack_from("<2I", head, 20)
        fh.seek(size)
        b = fh.read(12 * n)
    return {b[i:i + 12] for i in range(0, len(b), 12)}, head[80]


def triples(found):
    """[files] → [path without its ending] that has all of .pak, .ucas and .utoc"""
    have = {}
    for f in found:
        stem, end = os.path.splitext(f)
        if end.lower() in tool.PARTS:
            have.setdefault(stem, set()).add(end.lower())
    return sorted(s for s, ends in have.items() if len(ends) == 3)


def plugin_file(found, stem):
    """<X>/Content/Paks/…/<stem> with one .uplugin in <X>: a mod that adds things of its own → that file, or None."""
    if stem == "mod":  # a zip this page made itself, with the .uplugin beside it
        hits = [f for f in found if f.lower().endswith(".uplugin") and "/" not in f]
        return hits[0] if len(hits) == 1 else None
    top = re.split(r"(?:^|/)content/paks/", stem, maxsplit=1, flags=re.I)
    if len(top) != 2:
        return None
    hits = [f for f in found if f.lower().endswith(".uplugin") and os.path.dirname(f) == top[0]]
    return hits[0] if len(hits) == 1 else None


def why_not(found):
    low = [f.lower() for f in found]
    if any(f.rsplit("/", 1)[-1] == "modconfig.json" for f in low):
        return "this mod is made for Reloaded II, a Windows program. That can't run on the PS5. Look for a version with .pak, .ucas and .utoc files"
    if any(f.endswith(".pak") for f in low):
        return "this mod has a .pak, but not the .ucas and .utoc that belong with it. This page needs all three"
    if any(f.endswith((".uasset", ".uexp")) for f in low):
        return "this mod is loose game files (.uasset), not packed. Look for a version with .pak, .ucas and .utoc files"
    return "there is no .pak, .ucas and .utoc in this download, so it is not a mod this page can use"


def plain(title):
    return re.sub(r"[^a-z0-9]+", " ", title.lower().replace("™", "").replace("®", "")).strip()


class FolderMods:
    PATIENCE = 45  # seconds

    def __init__(self, root, lib, unpack, sm):
        self.root, self.lib, self.unpack, self.sm = root, lib, unpack, sm
        self.lock, self.ps5 = threading.RLock(), threading.Lock()  # the saved list; one job on the PS5
        self.job = {"state": "idle"}
        self.found, self.looked, self.known = {}, 0, {}
        self.last, self.played = {}, set()
        tool.LISTS = root
        try:
            with open(os.path.join(root, DATA), encoding="utf-8") as fh:
                self.data = json.load(fh)
        except FileNotFoundError:
            self.data = {}

    def save(self):
        path = os.path.join(self.root, DATA)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1, ensure_ascii=False)
        os.replace(path + ".tmp", path)

    # -- the games on this computer
    def games(self):
        """→ {title ID: {title, top, paks}}; only games packed the way these mods need."""
        with self.lock:
            if time.time() - self.looked < 60:
                return self.found
            out = {}
            for top, dirs, names in os.walk(self.lib):
                if "eboot.bin" in names:
                    dirs[:] = []
                    with contextlib.suppress(OSError, ValueError, AttributeError, No):
                        with open(os.path.join(top, "sce_sys", "param.json"), encoding="utf-8-sig") as fh:
                            info = json.load(fh)
                        tid, words = str(info.get("titleId")), info.get("localizedParameters") or {}
                        words = words.get(words.get("defaultLanguage")) or {}
                        folder, files = tool.paks(top)
                        if TID.fullmatch(tid) and tid not in out and any(f.lower().endswith(".utoc") for f in files):
                            out[tid] = {"title": str(words.get("titleName") or tid), "top": top, "paks": folder}
                elif top[len(self.lib):].count(os.sep) >= 4:
                    dirs[:] = []
            self.found, self.looked = out, time.time()
            return out

    def one(self, tid):
        g = self.games().get(tid)
        if not g:
            raise No("this game is not in your folder with unpacked PS5 games")
        return g

    def pieces(self, tid):
        """→ (every piece the game has, signed?, [files that can't be read]); one bad file must not stop the rest"""
        folder = self.one(tid)["paks"]
        files = [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.lower().endswith(".utoc")]
        stamp = [(f, os.stat(f).st_mtime, os.stat(f).st_size) for f in files]
        with self.lock:
            if self.known.get(tid, (None,))[0] != stamp:
                all_, signed, bad = set(), False, []
                for f in files:
                    try:
                        ids, flags = piece_ids(f)
                    except (No, OSError, struct.error) as e:
                        bad.append(str(e))
                        continue
                    all_ |= ids
                    signed = signed or bool(flags & 4)
                self.known[tid] = (stamp, all_, signed, bad)  # about 10 MB for a big game
            return self.known[tid][1:]

    def picture(self, tid, which):
        g = self.games().get(tid)
        for name in PICTURES.get(which, ()) if g else ():
            path = os.path.join(g["top"], "sce_sys", name)
            if os.path.isfile(path) and os.path.getsize(path) < 12 << 20:
                return path
        return None

    # -- the mods
    def folder(self, tid):
        """<TITLE ID> <title>, found by its ID, so a renamed folder still counts."""
        with contextlib.suppress(OSError):
            for name in sorted(os.listdir(self.root)):
                if name.startswith(tid + " ") and os.path.isdir(os.path.join(self.root, name)):
                    return os.path.join(self.root, name)
        return os.path.join(self.root, f"{tid} {self.sm.fat_safe(self.found.get(tid, {}).get('title', 'game'))}")

    def twins(self, tid):
        """The same title under another ID: another region or edition of one game."""
        all_ = self.games()
        return [t for t in all_ if t != tid and plain(all_[t]["title"]) == plain(all_[tid]["title"])]

    def match(self, root, found):
        """Which games have pieces of the mods in this unpacked download? → [title IDs], the best only, or None: no such mod."""
        sets, hits = triples(found), {}
        if not sets:
            return None
        mine, homes = set(), set()
        for stem in sets:
            toc = next(f for f in found if os.path.splitext(f)[0] == stem and f.lower().endswith(".utoc"))
            with open(os.path.join(root, toc), "rb") as fh:
                b = fh.read()
            t = tool.Toc(b)
            mine |= {i for i in t.ids if i[11] != 10}
            if plugin_file(found, stem):
                homes |= {n.lower().replace("../", "").split("/")[0] for n in tool.names_of(b, t).values()}
        for tid in self.games():
            hits[tid] = len(mine & self.pieces(tid)[0])
        best = max(hits.values(), default=0)
        good = [t for t, n in hits.items() if best and n * 2 > best]
        if not best and homes:  # only things of its own: then the name of the game's own folder says it
            good = [t for t, g in self.games().items() if os.path.relpath(g["paks"], g["top"]).split("/")[0].lower() in homes]
        seen = [t for t in good if os.path.exists(tool.saved(t))]
        for t in seen:  # of two editions, the one that was seen on the PS5
            good = [x for x in good if x == t or x in seen or x not in self.twins(t)]
        return good

    def move(self, tid, to):
        """The mods of one edition to the other one, which is the one the PS5 has."""
        with self.lock:
            if to not in self.twins(tid):
                raise No("these are not two editions of one game")
            rec = self.mods(tid)
            if rec["on"] or self.job["state"] == "working":
                raise No("take the mods off the PS5 first")
            there, want = self.mods(to), list(rec["want"])
            for n in list(rec["order"]):
                if n not in there["order"]:
                    os.makedirs(self.folder(to), exist_ok=True)
                    os.rename(self.zip(tid, n), self.zip(to, n))
                rec["mods"].pop(n, None)
            self.mods(tid)
            there = self.mods(to)
            there["want"] = [n for n in there["order"] if n in there["want"] or n in want]
            self.save()

    def mods(self, tid):
        """→ the saved record, with its list equal to the zips that are really there."""
        with self.lock:
            rec = self.data.setdefault(tid, {})
            for k, empty in (("mods", {}), ("order", []), ("want", []), ("on", []), ("files", [])):
                rec.setdefault(k, empty)
            there = []
            with contextlib.suppress(OSError):
                there = sorted(f[:-4] for f in os.listdir(self.folder(tid)) if f.endswith(".zip") and not f.startswith("."))
            rec["order"] = [n for n in rec["order"] if n in there] + [n for n in there if n not in rec["order"]]
            rec["want"] = [n for n in rec["order"] if n in rec["want"]]
            return rec

    def zip(self, tid, name):
        return os.path.join(self.folder(tid), name + ".zip")

    def convert(self, tid, name):
        """Pictures in the PS5's own order (unreal_assets.py), once per mod; the PC version is kept. → what to remember."""
        path, folder = self.zip(tid, name), self.folder(tid)
        with tempfile.TemporaryDirectory(prefix="ps5-mods-") as tmp:
            with zipfile.ZipFile(path) as z:
                plugin = tool.plugin_of(z)
                plugin = plugin and (plugin.filename, z.read(plugin))
                for end, i in tool.parts_of(z).items():
                    with z.open(i) as src, open(os.path.join(tmp, "mod" + end), "wb") as out:
                        shutil.copyfileobj(src, out, 1 << 20)
            try:
                done = assets.run(os.path.join(tmp, "mod.utoc"), os.path.join(tmp, "new"), ps5=True, old=self.old(tid))
            except assets.No as e:
                done = {"pictures": 0, "left": 0, "why": f"This mod {e}"}
            if "why" in done or done.get("listed"):  # in the game's own file is the surest way, when it fits
                done = self.numbers(tid, tmp) or done
            if not done["pictures"] and not done.get("numbers") and not done.get("listed"):
                return done
            part, keep = os.path.join(folder, f".{name}.part"), os.path.join(folder, ".originals")
            try:
                with zipfile.ZipFile(part, "w") as z:
                    for file, end in (("mod", ".pak"), ("new", ".ucas"), ("new", ".utoc")):
                        z.write(os.path.join(tmp, file + end), "mod" + end)
                    if plugin:
                        z.writestr(*plugin)
                os.makedirs(keep, exist_ok=True)
                os.replace(path, os.path.join(keep, f"{int(time.time())} {name}.zip"))
                os.rename(part, path)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(part)
        return done

    def original(self, tid, name):
        """→ the newest PC version kept of a converted mod, or None."""
        keep = os.path.join(self.folder(tid), ".originals")
        found = [f for f in os.listdir(keep) if re.fullmatch(r"\d+ " + re.escape(name) + r"\.zip", f)] if os.path.isdir(keep) else []
        return os.path.join(keep, max(found, key=lambda f: int(f.split()[0]))) if found else None

    def old(self, tid):
        """Are the game's own containers of version 2 (Unreal 4.26)?"""
        folder = self.one(tid)["paks"]
        for f in sorted(os.listdir(folder)):
            if f.lower().endswith(".utoc"):
                with open(os.path.join(folder, f), "rb") as fh:
                    head = fh.read(17)
                if head[:16] == tool.MAGIC and len(head) == 17:
                    return head[16] == 2
        return False

    def menu_pictures(self, tid, name):
        """Converted before 2026-12-25 23:00 with pictures that stay scrambled (assets.in_steps)? Then the PC version is put back, to be
        converted again. → was it?"""
        path, first = self.zip(tid, name), self.original(tid, name)
        if not first:
            return False
        with zipfile.ZipFile(path) as z, z.open(tool.parts_of(z)[".ucas"]) as fh:
            last = b""
            while block := fh.read(1 << 20):
                if any(x in last + block for x in (b"NeverStream", b"TEXTUREGROUP_UI")):
                    break
                last = block[-20:]
            else:
                return False
        os.replace(first, path)
        return True

    def settle(self, tid, name):
        """A mod with a .uplugin: its .pak with nothing packed (assets.Pak says why). → was there anything to do?"""
        path, part = self.zip(tid, name), os.path.join(self.folder(tid), f".{name}.part")
        with tempfile.TemporaryDirectory(prefix="ps5-mods-") as tmp, zipfile.ZipFile(path) as z:
            if not tool.plugin_of(z):
                return False
            pak, old, new = tool.parts_of(z)[".pak"], os.path.join(tmp, "old.pak"), os.path.join(tmp, "new.pak")
            with z.open(pak) as src, open(old, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            if not assets.run(old, new, pak=True)["plain"]:
                return False
            try:
                with zipfile.ZipFile(part, "w") as to:
                    for i in z.infolist():
                        with (open(new, "rb") if i is pak else z.open(i)) as src, to.open(i.filename, "w", force_zip64=True) as out:
                            shutil.copyfileobj(src, out, 1 << 20)
                os.replace(part, path)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(part)
        return True

    def sorted_as(self, tid, name, info):
        """→ letter of KINDS, from the types of the parts only, never from a name."""
        types = set()
        with contextlib.suppress(No, OSError, ValueError, IndexError, struct.error, zipfile.BadZipFile), zipfile.ZipFile(self.zip(tid, name)) as z:
            found = tool.parts_of(z)
            toc = tool.Toc(z.read(found[".utoc"]))
            with z.open(found[".ucas"]) as fh:
                for i, k in enumerate(toc.ids):
                    lies = toc.lies(i)[:1]
                    if k[11] != 2 or toc.flags & 2 or toc.parts > 1 or not lies or lies[0][3]:
                        continue
                    fh.seek(lies[0][0])
                    pkg = fh.read(lies[0][1])  # the list of parts is at the start; a model is 20 MB
                    with contextlib.suppress(assets.No, struct.error):
                        rows, end = struct.unpack_from("<2i", pkg, 44)
                        if 0 < rows < end <= len(pkg):
                            types |= {pkg[x + 32:x + 40] for x in range(rows, end - 71, 72)}
        if MENU in types and info.get("plugin"):
            return "L"
        return "A" if assets.MODEL in types else "G" if info.get("numbers") else "P" if types & {assets.TEXTURE, assets.MATERIAL} else "O"

    def fill(self, tid, name, nowhere):
        """Materials with a picture that is in no mod here and not in the game get a neutral one (assets.filled), in the converted copy only.
        Nothing in the container moves: the same sizes, new checksums. → how many materials"""
        path, part, count = self.zip(tid, name), os.path.join(self.folder(tid), f".{name}.part"), 0
        if not self.original(tid, name):
            return 0
        with tempfile.TemporaryDirectory(prefix="ps5-mods-") as tmp, zipfile.ZipFile(path) as z:
            found, cas = tool.parts_of(z), os.path.join(tmp, "mod.ucas")
            utoc = z.read(found[".utoc"])
            toc = tool.Toc(utoc)
            if toc.version != 2 or toc.flags & 2 or toc.parts > 1 or any(b[3] for b in toc.blocks):
                return 0
            new, needs, lists = {}, {}, []
            with z.open(found[".ucas"]) as fh:  # most mods have nothing to fill: look first, unpack later
                for i, k in enumerate(toc.ids):
                    if k[11] == 10:
                        lists.append(i)
                    elif k[11] == 2 and toc.where[i][1] < 1 << 20:  # a material is small
                        old = tool.piece(toc, i, fh)
                        done, change = assets.filled(old, nowhere)
                        if change:
                            new[i], needs[k[:8]], count = (old, done), change, count + 1
                if not needs:
                    return 0
                for i in lists:
                    old = tool.piece(toc, i, fh)
                    lst = tool.List(old)
                    for pid, row in zip(lst.ids, lst.rows):
                        if pid in needs:
                            row[5] = b"".join(needs[pid].get(row[5][x:x + 8], row[5][x:x + 8]) for x in range(0, len(row[5]), 8))
                    new[i] = old, lst.to_bytes()[:len(old)]
            with z.open(found[".ucas"]) as src, open(cas, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            with open(cas, "r+b") as fh:
                for i, (old, done) in new.items():
                    was = hashlib.sha1(old).digest()
                    if len(done) != len(old) or utoc.count(was) != 1:
                        raise No("the checksums of this mod are not where I expect them")
                    utoc, at = utoc.replace(was, hashlib.sha1(done).digest()), 0
                    for start, small, *_ in toc.lies(i):
                        fh.seek(start)
                        fh.write(done[at:at + small])
                        at += small
            try:
                with zipfile.ZipFile(part, "w") as to:
                    for i in z.infolist():
                        with (io.BytesIO(utoc) if i is found[".utoc"] else open(cas, "rb") if i is found[".ucas"] else z.open(i)) as src, \
                                to.open(i.filename, "w", force_zip64=True) as out:
                            shutil.copyfileobj(src, out, 1 << 20)
                os.replace(part, path)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(part)
        return count

    def fill_all(self, tid, rec, infos):
        """fill() once per mod and per set of missing parts; only when every mod's own parts are known, or one could be called missing wrongly."""
        if any("needs" not in i or i.get("bad") for i in infos.values()):
            return
        made = {i[:16] for info in infos.values() for i in info["ids"] if i.endswith("02")}
        for n, info in infos.items():
            nowhere = sorted(set(info["needs"]) - made)
            if not nowhere or info.get("looked_for") == nowhere:
                continue
            try:
                count = self.fill(tid, n, {bytes.fromhex(x) for x in nowhere})
            except (No, assets.No, OSError, ValueError, IndexError, struct.error, zipfile.BadZipFile):
                count = 0  # it goes over as it is, as before
            info["looked_for"] = nowhere
            if count:
                info["filled"] = info.get("filled", 0) + count
                info.pop("parts", None)
                info.pop("mark", None)
                rec["on"] = [x for x in rec["on"] if x != n]  # what is on the PS5 is the old one
                infos[n] = self.look(tid, n)
            self.save()

    def numbers(self, tid, tmp):
        """A mod that only changes numbers in the game's tables → tmp/new.*, or None: then it stays as it is."""
        try:
            toc = assets.Toc(os.path.join(tmp, "mod.utoc"))
            with open(os.path.join(tmp, "mod.ucas"), "rb") as fh:
                items = [(k, toc.read(fh, i)) for i, k in enumerate(toc.ids) if toc.kind(i) != assets.HEADER]  # its own list is not needed
            made = tool.in_the_games_file(self.one(tid)["paks"], items)
        except (No, assets.No, OSError, struct.error, ValueError, StopIteration):
            return None
        for end, data in zip((".utoc", ".ucas"), made):
            with open(os.path.join(tmp, "new" + end), "wb") as fh:
                fh.write(data)
        return {"pictures": 0, "left": 0, "numbers": sum(k[11] == 2 for k, _ in items)}

    def look(self, tid, name):
        """What can be seen without the PS5; kept, because the game's lists take a moment to read."""
        rec = self.mods(tid)
        info = rec["mods"].setdefault(name, {})
        if info.get("pictures") and info.get("tried", 0) < 5:  # 5 = the menu pictures
            if self.menu_pictures(tid, name):
                rec["mods"][name] = info = {k: info[k] for k in ("added",) if k in info}
            else:
                info["tried"] = CONVERTER
        if not info.get("pictures") and info.get("tried") != CONVERTER:
            info.pop("why", None)
            done = self.convert(tid, name)
            if assets.DONE in done.get("why", ""):  # the page stopped between converting it and writing that down: from the PC version again
                first = self.original(tid, name)
                if first:
                    os.replace(first, self.zip(tid, name))
                    done = self.convert(tid, name)
                else:
                    done["why"] += ". Remove it here and add the PC version again"
            info.update(done, tried=CONVERTER)
            if info["pictures"] or done.get("numbers") or done.get("listed"):
                info.pop("parts", None)
                info.pop("mark", None)
                rec["on"] = [n for n in rec["on"] if n != name]  # what is on the PS5 is the old one
            self.save()
        if not info.get("settled"):
            info.pop("settings", None)
            try:
                if self.settle(tid, name):
                    rec["on"] = [n for n in rec["on"] if n != name]
                    info.pop("mark", None)
            except assets.No as e:  # goes over as it is
                info["settings"] = f"The settings of this mod could not be checked, so it may do nothing. It {e}"
            info["settled"] = True
            self.save()
        if "parts" not in info or "needs" not in info or info.get("bad") and info["bad"] != len(self.pieces(tid)[2]):
            with zipfile.ZipFile(self.zip(tid, name)) as z:
                found = tool.parts_of(z)
                toc = tool.Toc(z.read(found[".utoc"]))
                size, plugin = sum(i.file_size for i in found.values()), bool(tool.plugin_of(z))
                needs = set()
                with contextlib.suppress(No, IndexError, struct.error), z.open(found[".ucas"]) as fh:  # its own list says what it needs
                    for i, k in enumerate(toc.ids):
                        if k[11] == 10:
                            needs |= {row[5][at:at + 8] for row in tool.List(tool.piece(toc, i, fh)).rows for at in range(0, len(row[5]), 8)}
            mine = {i for i in toc.ids if i[11] != 10}  # 10 = the container's own header
            game, signed, bad = self.pieces(tid)
            info.update(parts=len(mine), hits=len(mine & game), locked=bool(toc.flags & 2), signed=signed, bad=len(bad), size=size, plugin=plugin,
                        heavy=any(i[11] in HEAVY for i in mine), ids=sorted(i.hex() for i in mine),
                        needs=[] if bad else sorted(n.hex() for n in needs - {i[:8] for i in mine | game if i[11] == 2}))
            info.setdefault("added", int(time.time()))
            info.pop("auto", None)
            self.save()
        if "auto" not in info:
            info["auto"] = self.sorted_as(tid, name, info)
            self.save()
        return info

    def state(self):
        out = []
        for tid, g in sorted(self.games().items(), key=lambda x: x[1]["title"].lower()):
            with self.lock:
                rec, mods = self.mods(tid), []
                twins = self.twins(tid)
                # the edition the PS5 does not use: out of sight, its files stay
                unused = not (rec["order"] or rec["on"] or tid in self.played or os.path.exists(tool.saved(tid))) \
                    and any(os.path.exists(tool.saved(t)) for t in twins)
                infos, bad = {}, []
                try:
                    bad = self.pieces(tid)[2]
                except OSError as e:
                    bad = [str(e)]
                for n in rec["order"]:
                    try:
                        infos[n] = self.look(tid, n)
                    except (No, OSError, zipfile.BadZipFile) as e:
                        infos[n] = {"problem": str(e)}
                self.fill_all(tid, rec, infos)
                ids = {n: set(i.get("ids", [])) for n, i in infos.items()}
                made = {n: {i[:16] for i in ids[n] if i.endswith("02")} for n in ids}
                for n, i in infos.items():
                    # what it needs that the game does not have: in which other mod is it, and is that one on?
                    need, also = set(i.get("needs", [])), []
                    nowhere = need.difference(*(made[o] for o in made))
                    open_ = need.difference(nowhere, *(made[o] for o in rec["want"] if o in made))
                    while open_:
                        also.append(max((o for o in made if o != n), key=lambda o: len(open_ & made[o])))
                        open_ -= made[also[-1]]
                    mods.append({"name": n, **{k: v for k, v in i.items() if k not in ("ids", "needs")}, "also": also, "nowhere": len(nowhere),
                                 "for": [o for o in infos if o != n and made[n] & set(infos[o].get("needs", []))],
                                 "same": [[o, len(ids[n] & ids[o])] for o in ids if o != n and ids[n] & ids[o]]})
                parts = {}  # the same part in more than one mod: who has it, and how many such parts. The last one that is on wins
                for n in rec["order"]:
                    for i in ids[n]:
                        parts.setdefault(i, []).append(n)
                shared = {}
                for who in parts.values():
                    if len(who) > 1:
                        shared[tuple(who)] = shared.get(tuple(who), 0) + 1
                out.append({"shared": [[list(k), v] for k, v in shared.items()], "tid": tid, "title": g["title"], "twin": bool(twins), "hidden": unused, "where": os.path.relpath(g["top"], self.lib), "bad": bad, "mods": mods, "on": list(rec["want"]),
                            "icon": bool(self.picture(tid, "icon")), "pic": bool(self.picture(tid, "pic"))})
        return {"games": out}

    def add(self, tid, name, stream, length, limit):
        """A download → one zip per mod inside it. Never overwrites."""
        self.one(tid)
        if name != os.path.basename(name) or "\\" in name or name.startswith(".") or not name.isprintable() \
                or not name.lower().endswith(self.sm.ARCHIVE_EXT):
            raise No("only .zip, .rar and .7z files")
        if not 0 < length <= limit:
            raise No("empty file, or larger than 4 GB")
        folder = self.folder(tid)
        os.makedirs(folder, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="ps5-mods-") as tmp:
            got, inside = os.path.join(tmp, name), os.path.join(tmp, "in")
            with open(got, "wb") as fh:
                left = length
                while left:
                    block = stream.read(min(left, 1 << 20))
                    if not block:
                        raise No("the upload stopped halfway")
                    fh.write(block)
                    left -= len(block)
            os.mkdir(inside)
            self.unpack(got, inside)
            os.remove(got)
            found = self.sm.list_files(inside)
            sets = triples(found)
            if not sets:
                raise No(why_not(found))
            base, ready = self.sm.mod_name(name), []
            for stem in sets:
                files = {os.path.splitext(f)[1].lower(): f for f in found if os.path.splitext(f)[0] == stem}
                with open(os.path.join(inside, files[".utoc"]), "rb") as fh:
                    tool.Toc(fh.read())  # refuses what is not one
                mod, plugin = base, plugin_file(found, stem)
                if plugin and len(sets) > 1:
                    mod = self.sm.fat_safe(f"{base[:40]} ({os.path.basename(plugin)[:-8][:35]})")
                elif len(sets) > 1:  # several versions in one download: the folder says which, else the file
                    up = os.path.dirname(stem)
                    alone = up and sum(os.path.dirname(s) == up for s in sets) == 1
                    mod = self.sm.fat_safe(f"{base[:40]} ({os.path.basename(up if alone else stem)[:35]})")
                if mod in [m for m, _ in ready] or mod.startswith("."):
                    raise No("two mods in this download have the same name, so I can't tell them apart")
                if os.path.exists(self.zip(tid, mod)):
                    raise No(f"there is already a mod called '{mod}' for this game. Remove that one first")
                ready.append((mod, {**files, **({os.path.basename(plugin): plugin} if plugin else {})}))
            for mod, files in ready:
                part = os.path.join(folder, f".{mod}.part")
                try:
                    with zipfile.ZipFile(part, "w") as z:
                        for end, f in sorted(files.items()):
                            z.write(os.path.join(inside, f), "mod" + end if end in tool.PARTS else end)
                        tool.plugin_of(z)
                    os.rename(part, self.zip(tid, mod))
                finally:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(part)
        with self.lock:
            rec = self.mods(tid)
            for mod, _ in ready:
                rec["mods"].pop(mod, None)  # what was known of an older one with this name
            for mod, _ in ready:
                self.look(tid, mod)
            if any(assets.DONE in self.mods(tid)["mods"].get(m, {}).get("why", "") for m, _ in ready):
                for mod, _ in ready:  # only what was added just now
                    os.remove(self.zip(tid, mod))
                    self.mods(tid)["mods"].pop(mod, None)
                self.mods(tid)
                self.save()
                raise No("this is a copy that a mods page already converted, and it can miss parts. Add the original download")
            together = [m for m, files in ready if len(files) > 3]  # parts that belong together, not versions of one thing
            new = [m for m, _ in ready] if len(ready) == 1 else together
            if new:  # added = wanted; with more versions he picks
                rec = self.mods(tid)
                rec["want"] = [n for n in rec["order"] if n in rec["want"] or n in new]
            self.save()
        if len(together) == len(ready) > 1:
            return f"{len(ready)} parts added and switched on. They belong together"
        return f"'{ready[0][0]}' added and switched on" if len(ready) == 1 else f"{len(ready)} versions added. Usually you switch on only one"

    def choose(self, tid, order, on):
        with self.lock:
            rec = self.mods(tid)
            if sorted(order) != sorted(rec["order"]) or not set(on) <= set(order):
                raise No("the list changed meanwhile; refresh the page")
            rec["order"], rec["want"] = list(order), [n for n in order if n in on]
            self.save()

    def mark(self, tid, name, mark):
        with self.lock:
            rec = self.mods(tid)
            if name not in rec["order"] or mark not in MARKS:
                raise No("this mod is gone; refresh the page")
            rec["mods"].setdefault(name, {})["mark"] = mark
            self.save()

    def sort_as(self, tid, name, kind):
        with self.lock:
            rec = self.mods(tid)
            if name not in rec["order"] or kind not in ("", *KINDS):
                raise No("this mod is gone; refresh the page")
            rec["mods"].setdefault(name, {})["kind"] = kind
            self.save()

    def remove(self, tid, name):
        with self.lock:
            rec = self.mods(tid)
            if name not in rec["order"]:
                raise No("this mod is already gone")
            if name in rec["on"] or self.job["state"] == "working":
                raise No("take it off the PS5 first")
            bin_ = os.path.join(self.folder(tid), ".removed")
            os.makedirs(bin_, exist_ok=True)
            os.rename(self.zip(tid, name), os.path.join(bin_, f"{int(time.time())} {name}.zip"))
            rec["mods"].pop(name, None)
            self.mods(tid)
            self.save()
        return f"'{name}' moved to the .removed folder"

    # -- the PS5
    def now(self, tid):
        """→ what the PS5 says about this game. While a job runs only the job: it has the line."""
        self.one(tid)
        if not self.ps5.acquire(blocking=False):
            return {**self.last.get(tid, {"up": True, "running": False, "on": []}), "job": dict(self.job)}
        try:
            games = self.games()
            play = [m[1] for m in map(BOX.fullmatch, tool.ls("/mnt/sandbox", 8) or {}) if m and not m[1].startswith("NPXS")]  # NPXS = the PS5's own apps
            self.played.update(play)
            out = {"up": True, "running": tid in play, "listed": os.path.exists(tool.saved(tid)),
                   "playing": [{"tid": t, "title": games.get(t, {}).get("title", t)} for t in play]}
            there, strange = tool.laid_over(tid)
            twins = self.twins(tid)
            other = [t for t in twins if t in play]
            if not other and twins and not (out["running"] or out["listed"] or there):
                other = [t for t in twins if os.path.exists(tool.saved(t)) or tool.ls(f"{tool.OVER}/{t}") is not None]
            if len(other) == 1 and not out["running"]:
                out["other"] = other[0]
            rec = self.mods(tid)
            if strange:
                out.update(on=["?"], strange=strange[:3])
            elif not there:
                out["on"] = []
            else:  # all of it, and nothing else, or it was cut off / put there with the command
                out["on"] = list(rec["on"]) if rec["on"] and sorted(there) == sorted(rec["files"]) else ["?"]
        except No as e:
            out = {"up": False, "problem": AWAY if str(e).startswith("no answer") else f"{AWAY} It said: {e}"}
        finally:
            self.ps5.release()
        self.last[tid] = out
        return {**out, "job": dict(self.job)}

    def start(self, tid, what):
        g = self.one(tid)
        if what not in ("list", "on", "off"):
            raise No("unknown action")
        before = self.job
        # A page that only looks (now) holds the lock for a few seconds: wait for it. A real job: refuse.
        if before["state"] == "working" or not self.ps5.acquire(timeout=self.PATIENCE):
            raise No("still busy with the PS5, try again in a moment")
        if self.job is not before:  # someone else's job ran while this one waited
            self.ps5.release()
            raise No("still busy with the PS5, try again in a moment")
        self.job = {"state": "working", "tid": tid, "what": what, "text": "Asking the PS5"}
        threading.Thread(target=self.work, args=(tid, what, os.path.relpath(g["paks"], g["top"]).replace(os.sep, "/")), daemon=True).start()

    def work(self, tid, what, folder):
        tool.say = lambda text: self.job.update(text=str(text).strip(" =✅"))
        end = {"state": "failed", "why": "it stopped unexpectedly. Please report this"}
        try:
            if what == "list":
                tool.save_list(tid)
                end = {"state": "done", "text": "File list read. You can close the game now"}
                return
            with self.lock:
                rec = self.mods(tid)
                want = list(rec["want"]) if what == "on" else []
            files = tool.put_on(tid, folder, [(n, self.zip(tid, n)) for n in want], self.one(tid)["paks"]) if want else tool.switch_off(tid) or []
            with self.lock:
                rec = self.mods(tid)
                rec["on"], rec["files"] = want, files
                self.save()
            end = {"state": "done", "text": f"{len(want)} mod{'s are' if len(want) > 1 else ' is'} on. Start the game" if want
                   else "All mods are off. The game is as it was"}
        except (No, OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            end = {"state": "failed", "why": str(e)}
        finally:
            self.last.pop(tid, None)
            self.ps5.release()
            self.job = {"tid": tid, "what": what, "id": time.time(), **end}
