"""ps5.py against a made-up library, mod and PS5."""
import base64
import contextlib
import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlparse
import zipfile
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from modshuttle import ps5 as MC  # noqa: E402

A, B, C, HEAD = (bytes([n] * 11) + bytes([k]) for n, k in ((1, 2), (2, 2), (3, 2), (9, 10)))


def container(pieces, flags=0):
    """[(id, bytes)] → .utoc, .ucas; one block of 64 KiB per piece."""
    head = bytearray(144)
    head[:16], head[16], head[80] = MC.MAGIC, 3, flags
    struct.pack_into("<9I", head, 20, 144, len(pieces), len(pieces), 12, 0, 32, 65536, 0, 1)
    where = blocks = cas = b""
    for i, (_, data) in enumerate(pieces):
        where += (i * 65536).to_bytes(5, "big") + len(data).to_bytes(5, "big")
        blocks += len(cas).to_bytes(5, "little") + len(data).to_bytes(3, "little") * 2 + b"\0"
        cas += data + bytes(-len(data) % 16)
    return bytes(head) + b"".join(i for i, _ in pieces) + where + blocks, cas


class Compare(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        MC.LIB, MC.SHARE = f"{tmp.name}/lib", f"{tmp.name}/share"
        self.paks = Path(MC.LIB, "ps5-folders/Some Name/app/thing/content/paks")
        self.paks.mkdir(parents=True)
        Path(MC.SHARE).mkdir()
        app = Path(MC.LIB, "ps5-folders/Some Name/app")
        (app / "sce_sys").mkdir()
        (app / "eboot.bin").write_bytes(b"x")
        (app / "sce_sys/param.json").write_text(json.dumps({"titleId": "PPSA00001"}))
        toc, cas = container([(A, b"the game's A"), (C, b"other")])
        (self.paks / "chunk0.utoc").write_bytes(toc)
        (self.paks / "chunk0.ucas").write_bytes(cas)
        with zipfile.ZipFile(Path(MC.SHARE, "My Mod 1.zip"), "w") as z:
            z.writestr("m_P.utoc", container([(A, b"new A"), (B, b"new B"), (HEAD, b"h")], flags=2)[0])
            z.writestr("m_P.ucas", b"u" * 300000)
            z.writestr("m_P.pak", b"pak")

    def run_it(self, *argv):
        before = {p: p.read_bytes() for p in Path(MC.LIB).rglob("*") if p.is_file()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = MC.main(list(argv))
        self.assertEqual(before, {p: p.read_bytes() for p in Path(MC.LIB).rglob("*") if p.is_file()})
        return rc, out.getvalue()


class Ps5(BaseHTTPRequestHandler):
    """A PS5 behind ps5upload: folders, files, and what was asked of it."""

    def log_message(self, *args):
        pass

    def reply(self, obj, code=200):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())

    def do_GET(self):
        if self.path.startswith("/api/jobs/"):
            return self.reply({"status": self.server.job})
        if self.path.startswith("/api/ps5/apps/installed"):
            return self.reply({"titles": self.server.titles})
        path = parse_qs(urlparse(self.path).query)["path"][0]
        files, dirs = self.server.files, self.server.dirs
        if path not in dirs:
            return self.reply({"error": "not found"}, 404)
        rows = [{"name": p.rsplit("/", 1)[1], "kind": "dir" if p in dirs else "file", "size": len(files.get(p, b""))}
                for p in sorted([*dirs, *files]) if p.rsplit("/", 1)[0] == path]
        at = int(parse_qs(urlparse(self.path).query)["offset"][0])
        self.reply({"entries": rows[at:at + 2], "truncated": at + 2 < len(rows)})

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s, what = self.server, self.path.rsplit("/", 1)[1]
        s.asked.append((what, q.get("path") or q.get("dest")))
        if what == "mkdir":
            s.dirs.add(q["path"])
        elif what == "file":
            data = Path(q["src"].replace("/seen", MC.STAGE, 1) if q["src"].startswith("/seen/") else q["src"]).read_bytes()
            s.files[q["dest"]] = data[:-1] + b"?" if s.damage else data
            return self.reply({"job_id": "j"})
        elif what == "read-preview" and q["path"].startswith("/mnt/sandbox"):
            return self.reply({"error": "fs_read_path_not_allowed"}, 502)
        elif what == "read-preview":
            return self.reply({"base64": base64.b64encode(s.files[q["path"]][q["offset"]:][:q["max_bytes"]]).decode()})
        elif what == "delete":
            s.dirs = {d for d in s.dirs if d != q["path"] and not d.startswith(q["path"] + "/")}
            s.files = {f: b for f, b in s.files.items() if not f.startswith(q["path"] + "/")}
        self.reply({"ok": True})


def package_list(cid, rows):
    """{package id: (size, parts, order, extra, needs)} → the list as the game has it, written out by hand here."""
    n, needs, out = len(rows), b"", b""
    for i, (size, parts, order, extra, need) in enumerate(rows.values()):
        out += struct.pack("<Q6I", size, parts, 1, order, extra, len(need) // 8, 32 * (n - i) - 24 + len(needs) if need else 0)
        needs += need
    extras = sum(r[3] != 0xFFFFFFFF for r in rows.values())
    b = (cid + struct.pack("<4I", n, extras, 0, 8) + bytes.fromhex("000064c100000000") + struct.pack("<I", n) + b"".join(rows)
         + struct.pack("<I", len(out + needs)) + out + needs + struct.pack("<3I", 0, 0, 5 * extras) + b"extra" * extras)
    return b + bytes(-len(b) % 65536)


def as_the_game_reads(files):
    """[(utoc, ucas)] in rising order → {package: (its list entry, its data)}: data from the highest, entry from the FIRST list."""
    data, entries = {}, {}
    for toc, cas in files:
        t = MC.Toc(toc)
        data.update({k: b"".join(cas[a:a + n] for a, n, _, _ in t.lies(i))[:t.where[i][1]] for i, k in enumerate(t.ids)})
    for toc, _ in files:
        lst = MC.List(data[toc[56:64] + b"\0\0\0\x0a"])
        for pid, row in zip(lst.ids, lst.rows):
            entries.setdefault(pid, row)
    return {p: (row, data[p + b"\0\0\0\2"]) for p, row in entries.items()}


class Lists(unittest.TestCase):
    """Two containers that list one package: the game takes the entry it reads first, its own, with the mod's data."""
    X, Y, Z = b"packageX", b"packageY", b"packageZ"
    NONE = 0xFFFFFFFF

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paks, self.mods = Path(tmp.name, "paks"), Path(tmp.name, "mods")
        self.paks.mkdir()
        self.mods.mkdir()
        x, y, z = self.X, self.Y, self.Z
        self.put(self.paks / "chunk1", b"GAMEONE1", {x: (40 << 56 | 6, 4, 7, 0, y + z), y: (6, 1, 8, self.NONE, b""), z: (6, 2, 9, 1, x)}, b"game's")
        self.put(self.paks / "chunk2", b"GAMETWO2", {b"packageQ": (6, 1, 0, self.NONE, b"")}, b"game's")
        self.put(self.mods / "a_1_p", b"MODMODM1", {x: (0, 3, 0, self.NONE, z)}, b"the mod's X")

    def put(self, base, cid, rows, data):
        items = [(p + b"\0\0\0\2", data) for p in rows] + [(cid + b"\0\0\0\x0a", package_list(cid, rows))]
        toc, cas = MC.plain_container(cid, items)
        base.with_suffix(".utoc").write_bytes(toc)
        base.with_suffix(".ucas").write_bytes(cas)

    def files(self, *names):
        return [(p.with_suffix(".utoc").read_bytes(), p.with_suffix(".ucas").read_bytes()) for p in names]

    def fixed(self, *mods, rows=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return MC.corrected_lists(str(self.paks), [str(self.mods / m) for m in mods], rows)

    def test_the_replaced_package_gets_the_mods_numbers_and_the_rest_stays(self):
        game, mod = self.files(self.paks / "chunk1", self.paks / "chunk2"), self.files(self.mods / "a_1_p")
        before, wrong = as_the_game_reads(game), as_the_game_reads(game + mod)
        self.assertEqual((wrong[self.X][0][1], wrong[self.X][1]), (4, b"the mod's X"))  # the crash of 2026-12-25
        fixed = self.fixed("a_1_p")
        after = as_the_game_reads(game + mod + [fixed])
        self.assertEqual(after.pop(self.X), ([40 << 56 | 11, 3, 1, 7, self.NONE, self.Z], b"the mod's X"))
        before.pop(self.X)
        self.assertEqual(after, before)
        self.assertEqual(as_the_game_reads([fixed, *game])[self.X][0][1], 3)  # its own list read first: also right
        self.assertNotIn(b"GAMETWO2\0\0\0\x0a", MC.Toc(fixed[0]).ids)

    def test_the_last_mod_wins(self):
        self.put(self.mods / "b_2_p", b"MODMODM2", {self.X: (0, 8, 0, self.NONE, b"")}, b"2nd")
        game = self.files(self.paks / "chunk1", self.paks / "chunk2", self.mods / "a_1_p", self.mods / "b_2_p")
        self.assertEqual(as_the_game_reads([*game, self.fixed("a_1_p", "b_2_p")])[self.X], ([40 << 56 | 3, 8, 1, 7, self.NONE, b""], b"2nd"))

    def test_nothing_to_correct(self):
        self.put(self.mods / "new", b"MODMODM3", {b"packageN": (0, 1, 0, self.NONE, b"")}, b"n")
        self.assertIsNone(self.fixed("new"))
        for f in self.paks.glob("*.utoc"):  # another engine version: left alone
            f.write_bytes(f.read_bytes()[:16] + b"\3" + f.read_bytes()[17:])
        self.assertIsNone(self.fixed("a_1_p"))

    def table(self, names, start, values, pad=0):
        head = struct.pack("<2Q12I", 0, 0, 0, 64 + len(names), 64, len(names), 0, 0, 0, 0, 0, 64 + len(names), pad, 0)
        return head + names + bytes(pad) + start * 24 + values

    def test_changed_numbers_go_into_the_games_own_file(self):
        x, values = self.X, b"n" * 40
        self.put(self.paks / "chunk1", b"GAMEONE1", {x: (128, 4, 7, 0, self.Z), self.Z: (128, 1, 8, self.NONE, b"")}, self.table(b"names", b"G", b"o" * 40, 8))
        broken = [(x + b"\0\0\0\2", self.table(b"names", b"M", values)), (b"MODMODM1\0\0\0\x0a", b"size 0 in here")]
        toc, cas = MC.in_the_games_file(str(self.paks), broken)
        t = MC.Toc(toc)
        got = [b"".join(cas[a:a + n] for a, n, _, _ in t.lies(i)) for i in range(2)]
        self.assertEqual(got[0], self.table(b"names", b"G", values, 8))
        self.assertEqual((MC.List(got[1]).ids, MC.List(got[1]).rows), ([x], [[128, 4, 1, 7, self.NONE, self.Z]]))
        self.assertEqual(got[1][:8], toc[56:64])
        for pid, bad in ((x, self.table(b"other", b"M", values)), (x, self.table(b"names", b"M", values + b"n")), (b"packageN", broken[0][1])):
            with self.assertRaises(MC.No):
                MC.in_the_games_file(str(self.paks), [(pid + b"\0\0\0\2", bad)])
        with self.assertRaises(MC.No):  # big data next to it: no table
            MC.in_the_games_file(str(self.paks), [*broken, (x + b"\0\0\0\3", b"x")])

    def test_stops_when_the_ps5_has_another_version_of_the_game(self):
        rows = [(f"/app0/thing/{f.name.upper()}".encode(), f.stat().st_size, 0) for f in self.paks.iterdir()]
        self.assertIsNotNone(self.fixed("a_1_p", rows=rows))
        rows = [(p, n + (b"CHUNK1.UTOC" in p), t) for p, n, t in rows]
        with self.assertRaisesRegex(MC.No, "not the same as in"):
            self.fixed("a_1_p", rows=rows)

    def test_a_list_it_does_not_fully_understand_stops_it(self):
        good = package_list(b"GAMEONE1", {self.X: (6, 4, 7, self.NONE, self.Y)})
        MC.List(good)
        end = 48 + 32 + 8
        for at in (end, end + 4, 12, len(good) - 1):  # languages, moved packages, count of extras, something behind it
            bad = bytearray(good)
            bad[at] = 1
            with self.subTest(at), self.assertRaises(MC.No):
                MC.List(bytes(bad))
        with self.assertRaises(MC.No):  # says it has 4 billion packages: refused at once
            MC.List(good[:32] + b"\xff" * 4 + good[36:])


class Switch(Compare):
    def setUp(self):
        super().setUp()
        s = self.ps5 = ThreadingHTTPServer(("127.0.0.1", 0), Ps5)
        s.asked, s.job, s.damage, s.titles = [], "done", False, []
        s.dirs = {"/mnt/sandbox", MC.OVER, "/data/homebrew", "/data/homebrew/Game", "/data/homebrew/Game/sce_sys"}
        self.index = MC.index_bytes([(b"/app0/eboot.bin", 1, 5), (b"/app0/Thing/a.pak", 2, 6)])
        s.files = {"/data/homebrew/Game/eboot.bin": b"123", "/data/homebrew/Game/sce_sys/param.json": b'{"titleId": "PPSA00001"}',
                   "/data/homebrew/Game/ampr_emu.index": self.index}
        self.before = set(s.dirs), dict(s.files)
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        MC.ENGINE, MC.STAGE = f"http://127.0.0.1:{s.server_port}", f"{Path(MC.SHARE).parent}/stage"

    def test_on_then_off(self):
        rc, text = self.run_it("on", "PPSA00001", "My Mod")
        self.assertEqual(rc, 0, text)
        root = f"{MC.OVER}/PPSA00001/thing/content/paks/mod_my_mod_1_p"
        mine = f"{MC.OVER}/PPSA00001/ampr_emu.index"
        self.assertEqual(set(self.ps5.files) - set(self.before[1]), {root + e for e in MC.PARTS} | {mine})
        self.assertEqual({(p, s) for p, s, _ in MC.index_rows(self.ps5.files[mine])}, {
            (b"/app0/eboot.bin", 1), (b"/app0/Thing/a.pak", 2), *((f"/app0/thing/content/paks/mod_my_mod_1_p{e}".encode(), n)
                                                                    for e, n in ((".pak", 3), (".ucas", 300000), (".utoc", 246)))})
        self.assertEqual(self.ps5.files[root + ".ucas"], b"u" * 300000)
        self.assertFalse(Path(MC.STAGE).exists())
        self.assertEqual(self.run_it("on", "PPSA00001", "My Mod")[0], 0)  # again = off and on
        rc, text = self.run_it("off", "PPSA00001")
        self.assertEqual((rc, self.ps5.dirs, self.ps5.files), (0, *self.before), text)
        self.assertIn("no mod was on", self.run_it("off", "PPSA00001")[1])

    def test_ps5upload_in_a_container_gets_its_own_path(self):
        with mock.patch.object(MC, "SEES", "/seen"):
            rc, text = self.run_it("on", "PPSA00001", "My Mod")
        self.assertEqual(rc, 0, text)
        self.assertTrue([a for a in self.ps5.asked if a[0] == "file"])

    def test_two_mods_the_last_one_gets_the_highest_number(self):
        zip_ = str(Path(MC.SHARE, "My Mod 1.zip"))
        Path(MC.STAGE).mkdir()  # the mods page has it mounted, so it must stay
        with contextlib.redirect_stdout(io.StringIO()):
            done = MC.put_on("PPSA00001", "thing/content/paks", [("Low one!", zip_), ("High", zip_)], str(self.paks))
        self.assertEqual(sorted(done), sorted(set(self.ps5.files) - set(self.before[1])))
        self.assertEqual([d.rsplit("/", 1)[1] for d in done if d.endswith(".pak")], ["mod_low_one_1_p.pak", "mod_high_2_p.pak"])
        self.assertEqual(list(Path(MC.STAGE).iterdir()), [])
        self.assertEqual(self.run_it("off", "PPSA00001")[0], 0)
        self.assertEqual(self.ps5.files, self.before[1])

    def test_a_mod_with_a_plugin_file_puts_it_where_unreal_looks(self):
        path = str(Path(MC.SHARE, "My Mod 1.zip"))
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("Cat_Hats.uplugin", "{}")
        with contextlib.redirect_stdout(io.StringIO()):
            done = MC.put_on("PPSA00001", "thing/content/paks", [("Hats", path)], str(self.paks))
        plugin = "thing/mods/cat_hats/cat_hats.uplugin"
        self.assertIn(f"{MC.OVER}/PPSA00001/{plugin}", done)
        self.assertEqual(self.ps5.files[f"{MC.OVER}/PPSA00001/{plugin}"], b"{}")
        self.assertIn((f"/app0/{plugin}".encode(), 2), {(p, s) for p, s, _ in MC.index_rows(self.ps5.files[f"{MC.OVER}/PPSA00001/ampr_emu.index"])})
        self.assertEqual(MC.laid_over("PPSA00001"), (MC.laid_over("PPSA00001")[0], []))  # all ours
        before = dict(self.ps5.files)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(MC.No, "two of these mods"):
            MC.put_on("PPSA00001", "thing/content/paks", [("a", path), ("b", path)], str(self.paks))
        self.assertEqual(self.ps5.files, before)
        self.assertEqual(self.run_it("off", "PPSA00001")[0], 0)
        self.assertEqual((self.ps5.dirs, self.ps5.files), self.before)
        for bad in ("a/../cat hats.uplugin", "Second.uplugin"):
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(bad, "{}")
            with zipfile.ZipFile(path) as z, self.assertRaises(MC.No):
                MC.plugin_of(z)

    def test_leaves_someone_elses_folder_and_a_running_game_alone(self):
        over = f"{MC.OVER}/PPSA00001"
        for dirs, files, say in (({"/mnt/sandbox/PPSA00001_000"}, {}, "is running"),
                                 ({over}, {f"{over}/eboot.bin": b"x"}, "something else"),
                                 ({over + " fix"}, {}, "something else")):
            self.ps5.dirs, self.ps5.files, self.ps5.asked = {"/mnt/sandbox", MC.OVER, over} | dirs, dict(files), []
            for argv in (("on", "PPSA00001", "My Mod"), ("off", "PPSA00001")):
                rc, text = self.run_it(*argv)
                self.assertEqual((rc, [a for a in self.ps5.asked if a[0] != "read-preview"]), (1, []), text)
                self.assertIn(say, text)

    def test_a_list_it_cannot_rebuild_stops_it_and_nothing_is_written(self):
        mine = "/data/homebrew/Game/ampr_emu.index"
        for bad in (b"other", self.index[:-1] + b"?", b"AMPRIDX4" + self.index[8:]):
            self.ps5.files[mine], self.ps5.asked = bad, []
            rc, text = self.run_it("on", "PPSA00001", "My Mod")
            self.assertEqual((rc, {a[0] for a in self.ps5.asked}), (1, {"read-preview"}), text)
        del self.ps5.files[mine]  # a game without such a list needs none
        self.assertEqual(self.run_it("on", "PPSA00001", "My Mod")[0], 0)
        self.assertNotIn(f"{MC.OVER}/PPSA00001/ampr_emu.index", self.ps5.files)

    def move_game(self, to):
        for old in [d for d in self.ps5.dirs if d.startswith("/data/homebrew/Game")]:
            self.ps5.dirs.remove(old)
            self.ps5.dirs.add(old.replace("/data/homebrew/Game", to))
        self.ps5.files = {f.replace("/data/homebrew/Game", to): b for f, b in self.ps5.files.items()}

    def test_finds_the_game_elsewhere(self):
        for to, titles in (("/mnt/usb1/homebrew/Name/PPSA00001-app", []), ("/odd/place", [{"title_id": "PPSA00001", "source": "/odd/place"}])):
            with self.subTest(to):
                self.setUp()
                self.move_game(to)
                self.ps5.dirs |= {to.rsplit("/", n)[0] for n in range(1, to.count("/"))}
                self.ps5.titles = titles
                rc, text = self.run_it("on", "PPSA00001", "My Mod")
                self.assertEqual(rc, 0, text)
                self.assertIn("rebuilt exactly", text)

    def test_a_game_that_is_only_there_while_it_runs(self):
        self.assertIn("not running", self.run_it("list", "PPSA00001")[1])
        box = "/mnt/sandbox/PPSA00001_000"
        self.move_game(f"{box}/app0")
        self.ps5.dirs |= {box, f"{box}/app0/thing"}
        self.ps5.files |= {f"{box}/app0/eboot.bin": b"123", f"{box}/app0/thing/a.pak": b"12", f"{box}/app0/thing/mod_old_1_p.pak": b"1"}
        rc, text = self.run_it("list", "PPSA00001")
        self.assertEqual(rc, 0, text)
        self.assertEqual({a[0] for a in self.ps5.asked}, {"read-preview"})
        self.ps5.dirs, self.ps5.files = {"/mnt/sandbox", MC.OVER}, {}  # closed: the game is gone from sight
        rc, text = self.run_it("on", "PPSA00001", "My Mod")
        self.assertEqual(rc, 0, text)
        rows = {p.decode(): n for p, n, _ in MC.index_rows(self.ps5.files[f"{MC.OVER}/PPSA00001/ampr_emu.index"])}
        self.assertEqual({p: n for p, n in rows.items() if "mod_my_mod" not in p},
                         {"/app0/eboot.bin": 3, "/app0/thing/a.pak": 2, "/app0/sce_sys/param.json": 24})
        self.assertEqual(len(rows), 6)

    def test_game_nowhere_changes_nothing(self):
        self.ps5.dirs, self.ps5.files = {"/mnt/sandbox", MC.OVER}, {}
        rc, text = self.run_it("on", "PPSA00001", "My Mod")
        self.assertEqual((rc, self.ps5.asked), (1, []), text)

    def test_damaged_or_failed_transfer_is_said(self):
        self.ps5.damage = True
        self.assertIn("arrived damaged", self.run_it("on", "PPSA00001", "My Mod")[1])
        self.ps5.damage, self.ps5.job = False, "failed"
        self.run_it("off", "PPSA00001")
        rc, text = self.run_it("on", "PPSA00001", "My Mod")
        self.assertEqual(rc, 1)
        self.assertIn("did not finish", text)
        self.assertFalse(Path(MC.STAGE).exists())


if __name__ == "__main__":
    unittest.main()
