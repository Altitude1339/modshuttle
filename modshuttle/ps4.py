"""PS4 mods: copy them to the console and switch them on and off. Used by the page; also a small command.

  python3 -m modshuttle.ps4 --drop <folder> --host <PS4 address>            # menu
  python3 -m modshuttle.ps4 --drop <folder> --host <PS4 address> list | send [--go] | on | off

The PS4 needs GoldHEN loaded with its FTP server on. Close the game before on/off.

Mods folder: <TITLE ID> <any name>/<mod>.zip|.rar|.7z
The title ID is YOUR copy's (CUSA + 5 digits). An ID inside an archive is ignored:
mods are often packed for another region, and only your own ID loads.

How it works: GoldHEN's AFR plugin serves /app0/<path> from
/data/GoldHEN/AFR/<TITLE ID>/<path> when that file exists, else the game's own file.
Mods wait in /data/GoldHEN/AFR-mods/<TITLE ID>/<Mod>/; on/off is one folder rename.
So: one mod at a time per game, and the installed game is never written to.

Which folder of an archive is /app0? The one holding dvdroot_ps4/, or the inside of
a CUSA…/ or app0/ folder. A FromSoftware mod packed from menu/, parts/, map/ …
down (with .dcx files) goes under dvdroot_ps4/. Anything else is refused with a hint: --under <folder>
says where the files belong (e.g. send --only "<archive>" --under dvdroot_ps4).

Safety: never deletes in the mods folder or on the PS4. plugins.ini is only added to, after a
copy to plugins.ini.bak. AFR files not put there by this script block on/off.
"""
from __future__ import annotations

import argparse
import ftplib
import io
import os
import re
import sys
import tempfile
import zipfile

from . import archive as sm

Refused = sm.Refused

FTP_PORT = 2121
HEN = "/data/GoldHEN"
AFR, STORE = f"{HEN}/AFR", f"{HEN}/AFR-mods"
INI, PLUGIN = f"{HEN}/plugins.ini", f"{HEN}/plugins/afr.prx"
SET = "ps4-mods-set.tsv"  # written by server.py: several mods are on, file by file
MARKER = "ps4-mods.txt"  # uploaded last → its presence means "complete"
GAME_RE = re.compile(r"^(CUSA\d{5})\b", re.I)
INNER_ID_RE = re.compile(r"^CUSA\d{5}([-_ ].*)?$", re.I)
# Folders right below dvdroot_ps4/ in FromSoftware's PS4 games.
FROMSOFT = {"action", "chr", "event", "facegen", "map", "menu", "movie", "msg", "mtd", "obj",
            "other", "param", "paramdef", "parts", "remo", "script", "sfx", "shader", "sound"}
HAND_ONLY_EXT = (".zip", ".rar", ".7z", ".pkg", ".xml")


# ---------------------------------------------------------------- the mods folder
def read_drop(drop: str):
    """→ ([(tid, folder, [archive paths])], [folders without a title ID])."""
    games, bad = [], []
    for name in sorted(os.listdir(drop)):
        path = os.path.join(drop, name)
        if not os.path.isdir(path) or name.startswith((".", "@", "#")):
            continue
        m = GAME_RE.match(name)
        if not m:
            bad.append(name)
            continue
        games.append((m.group(1).upper(), name, [
            os.path.join(path, f) for f in sorted(os.listdir(path))
            if f.lower().endswith(sm.ARCHIVE_EXT) and os.path.isfile(os.path.join(path, f))]))
    return games, bad


def layout(files: list[str], under: str | None = None):
    """→ ([(src_rel, path below /app0)], [other files]). Raises Refused."""
    hand = [f for f in files if f.lower().endswith(HAND_ONLY_EXT)]
    if hand:
        raise Refused(f"contains {hand[0]!r} (archive/package/patch) — do this one by hand")
    if under:
        under = under.strip("/")
        if not under or ".." in under.split("/"):
            raise Refused("--under must be a folder inside the game")
        top = {f.split("/")[0] for f in files if "/" in f}
        if not top:
            raise Refused("no folders inside the archive")
        return [(f, f"{under}/{f}") for f in files if "/" in f], [f for f in files if "/" not in f]
    payload, extras, roots = [], [], set()
    for f in files:
        parts = f.split("/")
        cut = next((i for i, p in enumerate(parts[:-1]) if p.lower() == "dvdroot_ps4"), None)
        if cut is None:
            i = next((i for i, p in enumerate(parts[:-1])
                      if p.lower() == "app0" or INNER_ID_RE.match(p)), None)
            cut = None if i is None else i + 1
            if cut is not None and parts[cut].lower() == "app0" and cut < len(parts) - 1:
                cut += 1
        if cut is None:
            extras.append(f)
            continue
        roots.add("/".join(parts[:cut]))
        payload.append((f, "/".join(parts[cut:])))
    if not payload and any(f.lower().endswith(".dcx") for f in files):
        extras = []
        for f in files:
            parts = f.split("/")
            cut = next((i for i, p in enumerate(parts[:-1]) if p.lower() in FROMSOFT), None)
            if cut is None:
                extras.append(f)
                continue
            roots.add("/".join(parts[:cut]))
            payload.append((f, "dvdroot_ps4/" + "/".join(parts[cut:])))
        if any(f.lower().endswith(".dcx") for f in extras):
            raise Refused("some game files are outside a known folder — read the mod's page, then use --under")
    if len(roots) > 1:
        raise Refused(f"holds {len(roots)} variants ({', '.join(sorted(roots))[:150]}) "
                      "— re-pack only the one you want")
    if not payload:
        raise Refused("can't tell where the files belong — read the mod's page, then use --under")
    return payload, extras


# ---------------------------------------------------------------- PS4 side
class Console:
    """The FTP verbs GoldHEN's small server is expected to have. No directory listing needed."""

    def __init__(self, ftp):
        self.ftp, self.made = ftp, set()

    def size(self, path):
        try:
            return self.ftp.size(path)
        except ftplib.error_perm:
            return None

    def read(self, path):
        buf = io.BytesIO()
        try:
            self.ftp.retrbinary("RETR " + path, buf.write)
        except ftplib.error_perm:
            return None
        return buf.getvalue().decode("utf-8", "replace")

    def mkdirs(self, path):
        cur = ""
        for part in path.strip("/").split("/"):
            cur += "/" + part
            if cur not in self.made:
                try:
                    self.ftp.mkd(cur)
                except ftplib.error_perm:
                    pass  # exists; a real failure shows at STOR / rename
                self.made.add(cur)

    def put(self, path, fh):
        self.mkdirs(os.path.dirname(path))
        self.ftp.storbinary("STOR " + path, fh, blocksize=256 * 1024)

    def write(self, path, text):
        data = text.encode("utf-8")
        self.put(path, io.BytesIO(data))
        if self.read(path) != text:
            raise Refused(f"{path} reads back different after writing")

    def rename(self, src, dst):
        self.mkdirs(os.path.dirname(dst))
        self.ftp.rename(src, dst)

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            self.ftp.close()


def marker_name(text):
    return text.split("\t")[0].strip() if text else None


def active(ps4, tid):
    """Name of the mod that is on, or None."""
    return marker_name(ps4.read(f"{AFR}/{tid}/{MARKER}"))


def with_afr(ini: str, tid: str):
    """→ plugins.ini text that loads afr.prx for tid, or None if it already does."""
    section, header = None, None
    lines = ini.splitlines()
    for n, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section.upper() == tid:
                header = n
        elif section and (section.lower() == "default" or section.upper() == tid):
            if not line.startswith(";") and line.lower().endswith("/afr.prx"):
                return None
    if header is not None:
        lines.insert(header + 1, PLUGIN)
    else:
        lines += ([""] if lines else []) + [f"[{tid}]", PLUGIN]
    return "\n".join(lines) + "\n"


def ensure_plugin(ps4, tid):
    if ps4.size(PLUGIN) is None:
        raise Refused(f"{PLUGIN} is not on the PS4 — in GoldHEN Cheat Manager, update the plugins first")
    old = ps4.read(INI)
    if old is None and ps4.size(INI) is not None:
        raise Refused("plugins.ini exists but can't be read — not touching it")
    new = with_afr(old or "", tid)
    if new is None:
        return False
    if old:
        ps4.write(INI + ".bak", old)
    ps4.write(INI, new)
    return True


def no_set(ps4, tid):
    if ps4.size(f"{AFR}/{tid}/{SET}") is not None:
        raise Refused("this game's mods are switched on by the mod manager page — turn them all off there first")


def switch_off(ps4, tid):
    """→ name of the mod that was on, or None."""
    no_set(ps4, tid)
    name = active(ps4, tid)
    if name is None:
        return None
    if ps4.size(f"{STORE}/{tid}/{name}/{MARKER}") is not None:
        raise Refused(f"'{name}' exists both on and in the store — sort this out by hand")
    ps4.rename(f"{AFR}/{tid}", f"{STORE}/{tid}/{name}")
    if active(ps4, tid) is not None or marker_name(ps4.read(f"{STORE}/{tid}/{name}/{MARKER}")) != name:
        raise Refused(f"the PS4 did not move '{name}' as asked — run list")
    return name


def switch_on(ps4, tid, name):
    no_set(ps4, tid)
    if active(ps4, tid) == name:
        return "already"
    if ps4.size(f"{STORE}/{tid}/{name}/{MARKER}") is None:
        raise Refused(f"'{name}' is not (completely) on the PS4 — run: send --go")
    added = ensure_plugin(ps4, tid)
    switch_off(ps4, tid)
    try:
        ps4.rename(f"{STORE}/{tid}/{name}", f"{AFR}/{tid}")
    except ftplib.Error as e:
        raise Refused(f"could not switch on ({e}). Does {AFR}/{tid}/ already hold files "
                      "you put there by hand? Move those away first") from e
    if active(ps4, tid) != name:
        raise Refused(f"the PS4 did not move '{name}' as asked — run list")
    return "ini" if added else "ok"


# ---------------------------------------------------------------- commands
def pick(what, wanted, names):
    """Exact (case-insensitive) match, else the only name containing all wanted words."""
    exact = [n for n in names if n.lower() == wanted.lower()]
    hits = exact or [n for n in names if set(sm.tokens(wanted)) <= set(sm.tokens(n))]
    if len(hits) != 1:
        raise Refused(f"{what} '{wanted}': {'no match' if not hits else 'more than one match'} "
                      f"— choose from: {', '.join(hits or names) or '(nothing)'}")
    return hits[0]


def cmd_list(ps4, games):
    for tid, folder, archives in games:
        on = active(ps4, tid)
        print(f"\n{folder}")
        names = [sm.mod_name(a) for a in archives]
        for n in names:
            stored = on == n or ps4.size(f"{STORE}/{tid}/{n}/{MARKER}") is not None
            print(f"   {'🟢 ON     ' if on == n else '⚪ off    ' if stored else '⬆  not sent'}  {n}")
        if on and on not in names:
            print(f"   🟢 ON       {on}  (archive no longer in the drop folder)")
        if not on:
            print("   → original game")
    return 0


def send_one(ps4, tid, archive, go, under):
    """→ 'done' | 'new'. Uploads to the store, marker last."""
    name = sm.mod_name(archive)
    stamp = f"{name}\t{os.path.basename(archive)}\t{os.path.getsize(archive)}\n"
    dest = f"{STORE}/{tid}/{name}"
    there = ps4.read(f"{AFR}/{tid}/{MARKER}")
    if marker_name(there) != name:
        there = ps4.read(f"{dest}/{MARKER}")
    if there is not None:
        if there != stamp:
            raise Refused(f"a different '{name}' is already on the PS4 — rename this archive to send it too")
        return "done"
    with tempfile.TemporaryDirectory(prefix="ps4-mods-") as tmp:
        sm.extract(archive, tmp)
        payload, extras = layout(sm.list_files(tmp), under)
        size = sum(os.path.getsize(os.path.join(tmp, s)) for s, _ in payload)
        tops = sorted({"/".join(p.split("/")[:2]) for _, p in payload})
        print(f"✅ {'sending' if go else 'would send'}  {tid} / {name}: {len(payload)} files, {size / 1e6:.1f} MB "
              f"→ {', '.join(tops[:4])}{' …' if len(tops) > 4 else ''}"
              + (f"  ({len(extras)} readme/extra left out)" if extras else ""))
        if not go:
            return "new"
        for i, (src, rel) in enumerate(payload, 1):
            local, remote = os.path.join(tmp, src), f"{dest}/{rel}"
            if ps4.size(remote) != os.path.getsize(local):
                with open(local, "rb") as fh:
                    ps4.put(remote, fh)
            if i % 50 == 0:
                print(f"   {i}/{len(payload)} files")
        bad = [r for s, r in payload if ps4.size(f"{dest}/{r}") != os.path.getsize(os.path.join(tmp, s))]
        if bad:
            raise Refused(f"{len(bad)} file(s) have the wrong size on the PS4, e.g. {bad[0]} — run send --go again")
        ps4.write(f"{dest}/{MARKER}", stamp)
    return "new"


def cmd_send(ps4, games, go, only, under):
    counts = {"new": 0, "done": 0, "refused": 0}
    for tid, _, archives in games:
        seen = set()
        for a in archives:
            base = os.path.basename(a)
            if only and only.lower() not in base.lower():
                continue
            try:
                name = sm.mod_name(a)
                if name in seen:
                    raise Refused(f"two archives both become '{name}' — rename one")
                seen.add(name)
                state = send_one(ps4, tid, a, go, under)
                if state == "done":
                    print(f"⏭  already there  {tid} / {name}")
                counts[state] += 1
            except (Refused, zipfile.BadZipFile, ftplib.Error) as e:
                counts["refused"] += 1
                print(f"⛔ {base}: {e}")
    print(f"\n{'sent' if go else 'to send'} {counts['new']} · already there {counts['done']} · refused {counts['refused']}")
    if counts["new"]:
        print("→ next: on \"<game>\" \"<mod>\"" if go else "→ DRY RUN. Looks right? Run again with --go")
    return 1 if counts["refused"] else 0


def menu_rows(ps4, games):
    """→ [(tid, folder, archive or None, mod name, 'on' | 'off' | 'new')]."""
    rows = []
    for tid, folder, archives in games:
        on = active(ps4, tid)
        names = [sm.mod_name(a) for a in archives]
        for a, n in zip(archives, names):
            state = ("on" if n == on else
                     "off" if ps4.size(f"{STORE}/{tid}/{n}/{MARKER}") is not None else "new")
            rows.append((tid, folder, a, n, state))
        if on and on not in names:
            rows.append((tid, folder, None, on, "on"))
    return rows


def toggle(ps4, row):
    """Do the one sensible thing for a menu row. → line to print."""
    tid, _, archive, name, state = row
    if state == "on":
        switch_off(ps4, tid)
        return f"⚪ '{name}' is off → original game"
    if state == "new":
        send_one(ps4, tid, archive, True, None)
    how = switch_on(ps4, tid, name)
    return f"🟢 '{name}' is on. Start the game." + (
        " (AFR added to plugins.ini: GoldHEN's plugin loading must be on)" if how == "ini" else "")


def cmd_menu(connect, drop) -> int:
    """Numbered list; a number switches that mod. A fresh connection per step: the
    PS4 may drop one that sits idle while the menu waits for a key."""
    icon = {"on": "🟢 ON ", "off": "⚪ off", "new": "🆕 new"}
    while True:
        ps4 = connect()
        try:
            rows = menu_rows(ps4, read_drop(drop)[0])
        finally:
            ps4.close()
        shown = None
        for n, (_, folder, _, name, state) in enumerate(rows, 1):
            if folder != shown:
                print(f"\n{folder}")
                shown = folder
            print(f"  {n:>2}  {icon[state]}  {name}")
        if not rows:
            print("\nNo mods yet: put a mod's .zip in the game's folder.")
        print("\n⚠ Close the game first. One mod at a time per game.")
        try:
            answer = input("Number = switch on/off, Enter = refresh, q = quit: ").strip().lower()
        except EOFError:
            return 0
        if answer in ("q", "quit"):
            return 0
        if not answer:
            continue
        if not answer.isdigit() or not 1 <= int(answer) <= len(rows):
            print(f"⛔ '{answer}' is not in the list")
            continue
        ps4 = connect()
        try:
            print(toggle(ps4, rows[int(answer) - 1]))
        except (Refused, zipfile.BadZipFile, ftplib.Error) as e:
            print(f"⛔ {e}")
        finally:
            ps4.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--drop", required=True, help="the mods folder")
    ap.add_argument("--host", required=True, help="the PS4's address")
    ap.add_argument("--port", type=int, default=FTP_PORT)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("menu", help="numbered list, type a number to switch a mod (default)")
    sub.add_parser("list", help="mods in the folder and their state on the PS4")
    s = sub.add_parser("send", help="copy new mods to the PS4, switched off")
    s.add_argument("--go", action="store_true", help="copy (default: dry run)")
    s.add_argument("--only", help="only archives with this in their name")
    s.add_argument("--under", help="game folder the archive's folders belong in (needs --only)")
    o = sub.add_parser("on", help="switch one mod on")
    o.add_argument("game")
    o.add_argument("mod")
    f = sub.add_parser("off", help="back to the original game")
    f.add_argument("game")
    args = ap.parse_args(argv)
    if args.cmd == "send" and args.under and not args.only:
        ap.error("--under needs --only, so it can't hit the wrong mod")
    if not os.path.isdir(args.drop):
        print(f"⛔ drop folder not found: {args.drop}  (not created yet?)")
        return 2
    games, bad = read_drop(args.drop)
    for b in bad:
        print(f"⚠ folder '{b}' ignored: its name must start with the title ID (CUSA + 5 digits)")
    if not games:
        print(f"⛔ no '<TITLE ID> <name>' folder in {args.drop}")
        return 2

    def connect():
        return Console(sm.connect_ftp([args.host], args.port, "anonymous", "", timeout=20)[1])

    no_ftp = "⛔ PS4 FTP not reachable. Is the PS4 awake, GoldHEN loaded, and its FTP server on?"
    if args.cmd in (None, "menu"):
        try:
            return cmd_menu(connect, args.drop)
        except ConnectionError:
            print(no_ftp)
            return 3
        except (OSError, EOFError, ftplib.Error) as e:
            print(f"⛔ PS4 connection problem: {e} — start the menu again to see the state")
            return 5
        except KeyboardInterrupt:
            print()
            return 0
    try:
        ps4 = connect()
    except ConnectionError:
        print(no_ftp)
        return 3
    try:
        if args.cmd == "list":
            return cmd_list(ps4, games)
        if args.cmd == "send":
            return cmd_send(ps4, games, args.go, args.only, args.under)
        folder = pick("game", args.game, [g[1] for g in games])
        tid, _, archives = next(g for g in games if g[1] == folder)
        if args.cmd == "off":
            was = switch_off(ps4, tid)
            print(f"⚪ {folder}: '{was}' is off → original game" if was else f"⚪ {folder}: no mod was on")
            return 0
        mod = pick("mod", args.mod, [sm.mod_name(a) for a in archives])
        how = switch_on(ps4, tid, mod)
        print(f"🟢 {folder}: '{mod}' is {'already ' if how == 'already' else ''}on. Start the game.")
        if how == "ini":
            print("   Added the AFR plugin for this game to plugins.ini. "
                  "GoldHEN's plugin loading must be enabled in its menu.")
        return 0
    except Refused as e:
        print(f"⛔ {e}")
        return 4
    except (OSError, EOFError, ftplib.Error) as e:
        print(f"⛔ PS4 connection problem: {e} — run list to see the state, then try again")
        return 5
    finally:
        ps4.close()


if __name__ == "__main__":
    sys.exit(main())
