"""The mods page's "PS5 mods" screen: real HTTP, a made-up unpacked game, and the made-up PS5 from test_ps5."""
import io
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import test_unreal_assets as made  # noqa: E402
import test_server as web  # noqa: E402
import test_ps5 as con  # noqa: E402

TID = "PPSA00001"
BOX = f"/mnt/sandbox/{TID}_000"


def mod(*pieces, flags=2, stem="Paks/~mods/my_P", extra=()):
    toc, cas = con.container([(p, b"new") for p in pieces], flags)
    return web.packed({f"{stem}.utoc": toc, f"{stem}.ucas": cas, f"{stem}.pak": b"pak", **dict(extra)})


class Base(web.Web):
    def setUp(self):
        super().setUp()
        top = Path(self.drop).parent
        self.root, lib, stage = top / "ps5-mods", top / "folders", top / "stage"
        for d in (self.root, stage, lib / "Name/app/sce_sys", lib / "Name/app/thing/content/paks", lib / "Other/sce_sys"):
            d.mkdir(parents=True)
        for app, tid in (("Name/app", TID), ("Other", "PPSA00002")):  # Other is no Unreal game
            (lib / app / "eboot.bin").write_bytes(b"x")
            (lib / app / "sce_sys/param.json").write_text(json.dumps(
                {"titleId": tid, "localizedParameters": {"defaultLanguage": "en-US", "en-US": {"titleName": "Some Game"}}}))
        (lib / "Name/app/sce_sys/icon0.png").write_bytes(web.PNG)
        (lib / "Name/app/thing/content/paks/chunk0.utoc").write_bytes(con.container([(con.A, b"a"), (con.C, b"c")], 2)[0])
        s = self.ps5 = con.ThreadingHTTPServer(("127.0.0.1", 0), con.Ps5)
        s.asked, s.job, s.damage, s.titles, s.files = [], "done", False, [], {}
        s.dirs = {"/mnt/sandbox", con.MC.OVER}
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        tool = self.w.pf.tool
        tool.ENGINE, tool.STAGE = f"http://127.0.0.1:{s.server_port}", str(stage)
        con.MC.STAGE = str(stage)  # where the made-up PS5 takes its files from
        self.stage = stage
        self.app.folder = self.w.pf.FolderMods(str(self.root), str(lib), self.w.unpack, self.w.sm)

    def add(self, name, data):
        return self.ask("POST", "/api/ps5-mods-add?" + urlencode({"tid": TID, "name": name}), data)

    def one(self):
        code, s = self.ask("GET", "/api/ps5-mods")
        self.assertEqual((code, [g["title"] for g in s["games"]]), (200, ["Some Game"]), s)
        return s["games"][0]

    def now(self):
        code, n = self.ask("GET", f"/api/ps5-mods-now?tid={TID}")
        self.assertEqual(code, 200, n)
        return n

    def do(self, what):
        self.assertEqual(self.ask("POST", "/api/ps5-mods-do", json.dumps({"tid": TID, "what": what}))[0], 200)
        for _ in range(400):
            n = self.now()
            if n["job"]["state"] != "working":
                return n
            time.sleep(0.01)
        self.fail(n)

    def play(self, on):
        if on:
            self.ps5.dirs |= {BOX, f"{BOX}/app0", f"{BOX}/app0/thing"}
            self.ps5.files |= {f"{BOX}/app0/eboot.bin": b"123", f"{BOX}/app0/ampr_emu.index": b"locked"}
        else:
            self.ps5.dirs = {d for d in self.ps5.dirs if not d.startswith(BOX)}
            self.ps5.files = {f: b for f, b in self.ps5.files.items() if not f.startswith(BOX)}

    def choose(self, order, on):
        self.assertEqual(self.post("ps5-mods-choose", tid=TID, order=order, on=on)[0], 200)


class FolderMods(Base):
    def test_a_job_waits_for_a_page_that_only_looks(self):
        folder = self.app.folder
        self.assertTrue(folder.ps5.acquire(blocking=False))
        threading.Timer(0.4, folder.ps5.release).start()
        self.do("list")
        while folder.job["state"] == "working":
            time.sleep(0.01)
        self.assertTrue(folder.ps5.acquire(timeout=5))
        self.addCleanup(folder.ps5.release)
        with mock.patch.object(type(folder), "PATIENCE", 0.1):
            code, body = self.ask("POST", "/api/ps5-mods-do", json.dumps({"tid": TID, "what": "list"}))[:2]
        self.assertNotEqual(code, 200)
        self.assertIn("still busy", str(body))

    def test_a_copy_the_page_made_itself(self):
        """2026-12-26: a loader added from converted copies lost its .uplugin, so the mods that need it did nothing."""
        plug = (("Thing.uplugin", b"{}"),)
        self.assertEqual(self.add("Own.zip", mod(con.A, con.HEAD, stem="mod", extra=plug))[0], 200)
        with zipfile.ZipFile(next(self.root.glob("*/Own.zip"))) as z:
            self.assertIn("Thing.uplugin", z.namelist())
        with mock.patch.object(type(self.app.folder), "convert", return_value={"pictures": 0, "left": 0, "why": "This mod is converted for the PS5 already"}):
            code, said = self.add("Again.zip", mod(con.A, con.HEAD, stem="mod"))[:2]
        self.assertEqual(code, 400)
        self.assertIn("original download", str(said))
        self.assertEqual(([m["name"] for m in self.one()["mods"]], list(self.root.glob("*/Again.zip"))), (["Own"], []))

    def test_the_whole_way(self):
        self.assertEqual(self.add("First.zip", mod(con.A, con.B, con.HEAD))[1]["message"], "'First' added and switched on")
        self.assertEqual(self.add("Second.zip", mod(con.A, flags=0))[0], 200)
        a, b = self.one()["mods"]
        self.assertEqual((a["name"], a["parts"], a["hits"], a["locked"], a["same"]), ("First", 2, 1, True, [["Second", 1]]))
        self.assertEqual((b["parts"], b["hits"], b["locked"], b["signed"]), (1, 1, False, False))
        self.choose(["Second", "First"], ["First", "Second"])
        n = self.do("on")  # the game's files were never seen
        self.assertEqual((n["listed"], n["on"], n["job"]["state"]), (False, [], "failed"))
        self.assertIn("only visible while it runs", n["job"]["why"])
        self.play(True)
        self.assertTrue(self.now()["running"])
        self.assertEqual(self.do("list")["job"]["state"], "done")
        self.assertIn("is running", self.do("on")["job"]["why"])
        self.play(False)
        n = self.do("on")
        self.assertEqual((n["on"], n["running"], n["job"]["state"]), (["Second", "First"], False, "done"), n)
        over = f"{con.MC.OVER}/{TID}"
        self.assertEqual({f for f in self.ps5.files if f.startswith(over)}, {f"{over}/ampr_emu.index"} | {
            f"{over}/thing/content/paks/mod_{m}_p{e}" for m in ("second_1", "first_2") for e in con.MC.PARTS})
        self.assertEqual(os.listdir(self.stage), [])
        self.assertEqual(self.post("ps5-mods-remove", tid=TID, name="First")[0], 400)  # it is on
        fresh = self.w.pf.FolderMods(str(self.root), self.app.folder.lib, self.w.unpack, self.w.sm)  # a restart
        self.assertEqual(fresh.now(TID)["on"], ["Second", "First"])
        self.assertEqual(self.do("off")["on"], [])
        self.assertEqual(self.ps5.files, {})
        self.assertEqual(self.post("ps5-mods-remove", tid=TID, name="First")[0], 200)
        self.assertEqual([m["name"] for m in self.one()["mods"]], ["Second"])
        self.assertEqual(len(list((self.root / f"{TID} Some Game/.removed").iterdir())), 1)

    def test_cut_off_and_someone_elses_files_are_seen(self):
        self.add("First.zip", mod(con.A))
        self.choose(["First"], ["First"])
        self.play(True)
        self.do("list")
        self.play(False)
        self.ps5.damage = True
        n = self.do("on")
        self.assertEqual((n["on"], n["job"]["state"]), (["?"], "failed"))
        self.ps5.damage = False
        self.assertEqual(self.do("on")["on"], ["First"])
        self.ps5.files[f"{con.MC.OVER}/{TID}/eboot.bin"] = b"x"
        before = dict(self.ps5.files)
        self.assertEqual(self.now()["strange"], [f"{con.MC.OVER}/{TID}/eboot.bin"])
        for what in ("on", "off"):
            self.assertIn("something else", self.do(what)["job"]["why"])
        self.assertEqual(self.ps5.files, before)

    def test_ps5_away(self):
        self.w.pf.tool.ENGINE = "http://127.0.0.1:9"
        n = self.now()
        self.assertFalse(n["up"])
        self.assertIn("Is it on", n["problem"])

    def test_downloads_it_cannot_use_say_why(self):
        for files, why in (({"a/ModConfig.json": "{}", "a/x.uasset": "x"}, "Reloaded II"), ({"x.pak": "x"}, "all three"),
                           ({"x.uasset": "x"}, "loose game files"), ({"readme.txt": "x"}, "not a mod")):
            code, r = self.add("Mod.zip", web.packed(files))
            self.assertEqual(code, 400)
            self.assertIn(why, r["error"])
        self.assertEqual(self.add("Mod.zip", web.packed({"x.pak": b"p", "x.ucas": b"c", "x.utoc": b"no"}))[0], 400)
        self.assertEqual(self.add("../Mod.zip", mod(con.A))[0], 400)
        self.assertEqual(self.one()["mods"], [])

    def test_versions_become_separate_mods(self):
        both = {}
        for v in ("Gold", "Red"):
            with zipfile.ZipFile(io.BytesIO(mod(con.A, stem=f"{v}/same_P"))) as z:
                both.update({n: z.read(n) for n in z.namelist()})
        self.assertIn("2 versions", self.add("Pack.zip", web.packed(both))[1]["message"])
        self.assertEqual([m["name"] for m in self.one()["mods"]], ["Pack (Gold)", "Pack (Red)"])
        self.assertEqual(self.add("Pack.zip", web.packed(both))[0], 400)  # never over another

    def test_parts_with_a_plugin_file_belong_together(self):
        new = bytes([77] * 11) + b"\2"
        both = {"Loader/Loader.uplugin": "{}", "Menu/Menu.uplugin": "{}"}
        for v, piece in (("Loader", new), ("Menu", con.B)):
            with zipfile.ZipFile(io.BytesIO(mod(piece, flags=0, stem=f"{v}/Content/Paks/PC/{v}End"))) as z:
                both.update({n: z.read(n) for n in z.namelist()})
            both[f"{v}/Content/Paks/PC/{v}End.pak"] = made.pak({"AssetRegistry.bin": (b"what is in it " * 9, v == "Loader"), "Config/Engine.ini": (b"[A]", False)})
        self.assertIn("2 parts added and switched on", str(self.add("Pack.zip", web.packed(both))[1]))
        mods = self.one()
        self.assertEqual([(m["name"], m["plugin"]) for m in mods["mods"]], [("Pack (Loader)", True), ("Pack (Menu)", True)])
        self.assertEqual(mods["on"], ["Pack (Loader)", "Pack (Menu)"])
        with zipfile.ZipFile(self.root / f"{TID} Some Game/Pack (Loader).zip") as z:
            self.assertEqual(sorted(z.namelist()), ["Loader.uplugin", "mod.pak", "mod.ucas", "mod.utoc"])
            self.assertIn(b"what is in it " * 9, z.read("mod.pak"))  # was packed: such a list this game can't open
        self.play(True)
        self.do("list")
        self.play(False)
        self.assertEqual(self.do("on")["on"], ["Pack (Loader)", "Pack (Menu)"])
        self.assertIn(f"{con.MC.OVER}/{TID}/thing/mods/menu/menu.uplugin", self.ps5.files)
        paks = [b for f, b in self.ps5.files.items() if f.endswith(".pak") and "/mod_pack" in f]
        self.assertEqual([b"what is in it " * 9 in b for b in paks], [True, True])

    def test_a_plugin_from_before_is_settled_and_goes_on_again(self):
        parts = {"Hat.uplugin": b"{}", "mod.pak": made.pak({"AssetRegistry.bin": (b"list " * 30, True)})}
        with zipfile.ZipFile(io.BytesIO(mod(con.A, flags=0, stem="mod"))) as z:
            parts |= {n: z.read(n) for n in z.namelist() if n != "mod.pak"}
        self.add("Hat.zip", mod(con.A, flags=0))
        (self.root / f"{TID} Some Game/Hat.zip").write_bytes(web.packed(parts))
        pf = self.app.folder
        rec = pf.mods(TID)
        rec["on"] = ["Hat"]
        rec["mods"]["Hat"].pop("settled")
        self.assertNotIn("problem", self.one()["mods"][0])
        self.assertEqual(pf.mods(TID)["on"], [])  # what is on the PS5 is the old one
        with zipfile.ZipFile(self.root / f"{TID} Some Game/Hat.zip") as z:
            self.assertIn(b"list " * 30, z.read("mod.pak"))
            self.assertEqual({n: z.read(n) for n in z.namelist() if n != "mod.pak"}, {n: b for n, b in parts.items() if n != "mod.pak"})
        with mock.patch.object(pf, "settle") as again:
            self.one()
        again.assert_not_called()
        (self.root / f"{TID} Some Game/Hat.zip").write_bytes(web.packed({**parts, "mod.pak": b"pak"}))
        rec["mods"]["Hat"].pop("settled")
        m = self.one()["mods"][0]
        self.assertIn("could not be checked", m["settings"])
        self.assertNotIn("problem", m)

    def test_a_number_mod_is_rebuilt_and_the_original_kept(self):
        pf, made = self.w.pf, con.container([(con.A, b"rebuilt")])
        crash = mock.patch.object(pf.assets, "run", side_effect=pf.assets.No("is packed in a way that crashes this game at its start, and more"))
        with crash, mock.patch.object(pf.tool, "in_the_games_file", return_value=made) as rebuild:
            self.add("Rich.zip", mod(con.A, flags=0))
        self.assertEqual([k for k, _ in rebuild.call_args[0][1]], [con.A])
        m = self.one()["mods"][0]
        self.assertEqual((m["numbers"], m.get("why")), (1, None))
        folder = self.root / f"{TID} Some Game"
        with zipfile.ZipFile(folder / "Rich.zip") as z:
            self.assertEqual((z.read("mod.utoc"), z.read("mod.ucas"), z.read("mod.pak")), (*made, b"pak"))
        self.assertEqual(len(list((folder / ".originals").iterdir())), 1)
        with crash:  # not possible: said, and the mod stays as it was
            self.add("Poor.zip", mod(con.B, flags=0))
        self.assertIn("crashes this game", self.one()["mods"][1]["why"])
        self.assertEqual(len(list((folder / ".originals").iterdir())), 1)

    def test_marks_pictures_and_only_from_this_page(self):
        self.add("First.zip", mod(con.A))
        self.assertEqual(self.post("ps5-mods-mark", tid=TID, name="First", mark="works")[0], 200)
        self.assertEqual(self.one()["mods"][0]["mark"], "works")
        self.assertEqual(self.ask("GET", f"/ps5art/{TID}/icon"), (200, web.PNG))
        self.assertEqual(self.ask("GET", f"/ps5art/{TID}/pic")[0], 404)
        self.assertEqual(self.ask("POST", "/api/ps5-mods-do", json.dumps({"tid": TID, "what": "off"}), {})[0], 403)
        self.app.folder = None
        self.assertEqual(self.ask("GET", "/api/ps5-mods")[0], 400)
        self.assertFalse(self.ask("GET", "/api/state")[1]["folder"])


class Sorting(Base):
    """One button for every download."""
    TWIN = "PPSA00003"

    def twin(self, *pieces, title="Some Game™"):
        top = Path(self.app.folder.lib) / "Twin"
        (top / "sce_sys").mkdir(parents=True)
        (top / "thing/content/paks").mkdir(parents=True)
        (top / "eboot.bin").write_bytes(b"x")
        (top / "sce_sys/param.json").write_text(json.dumps(
            {"titleId": self.TWIN, "localizedParameters": {"defaultLanguage": "en", "en": {"titleName": title}}}))
        (top / "thing/content/paks/c.utoc").write_bytes(con.container([(p, b"a") for p in pieces])[0])
        self.app.folder.looked = 0

    def sort(self, name, data, **hint):
        return self.ask("POST", "/api/sort?" + urlencode({"name": name, **hint}), data)

    def left(self):
        return [n for n in os.listdir(tempfile.gettempdir()) if n.startswith(self.w.SORTING)]

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        swap = mock.patch.object(tempfile, "tempdir", tmp.name)
        swap.start()
        self.addCleanup(swap.stop)

    def test_goes_to_the_game_that_has_its_pieces_and_is_switched_on(self):
        self.twin(con.B, title="Another")
        code, r = self.sort("My mod.zip", mod(con.A), place="ps4", on=web.TID)  # another game open does not matter
        self.assertEqual((code, r["place"], r["tid"]), (200, "ps5", TID), r)
        self.assertTrue((self.root / f"{TID} Some Game/My mod.zip").exists())
        s = self.ask("GET", "/api/ps5-mods")[1]["games"]
        self.assertEqual({g["tid"]: g["on"] for g in s}, {TID: ["My mod"], self.TWIN: []})
        self.assertEqual(self.left(), [])

    def test_a_plugin_with_only_new_things_goes_by_the_games_own_folder_name(self):
        new = bytes([77] * 11) + b"\2"
        for word, tid in (("Thing", TID), ("Else", None)):
            with zipfile.ZipFile(io.BytesIO(mod(new, flags=0, stem="Hat/Content/Paks/PC/Hat"))) as z:
                files = {n: z.read(n) for n in z.namelist()}
            text = lambda t: struct.pack("<i", len(t) + 1) + t.encode() + b"\0"  # noqa: E731
            end = 0xFFFFFFFF
            names = text(f"../../../{word}/Mods/Hat/") + struct.pack("<I4I", 1, end, end, end, 0) + struct.pack("<I3I", 1, 0, end, 0) + struct.pack("<I", 1) + text("a.uasset")
            toc = bytearray(files["Hat/Content/Paks/PC/Hat.utoc"])
            struct.pack_into("<I", toc, 48, len(names))
            files["Hat/Content/Paks/PC/Hat.utoc"] = bytes(toc) + names
            r = self.sort(f"{word}.zip", web.packed({**files, "Hat/Hat.uplugin": "{}"}))[1]
            self.assertEqual(r.get("tid"), tid, r)

    def test_ps4_download_by_its_title_id_or_by_a_mod_that_is_there(self):
        for name, files in (("a.zip", {f"{web.TID}/data/x.bin": "x"}), ("b.zip", {"dvdroot_ps4/parts/a.bin": "z"})):
            code, r = self.sort(name, web.packed(files), place="ps5", on=TID)
            self.assertEqual((code, r.get("place"), r.get("tid")), (200, "ps4", web.TID), r)
            self.assertIn(name[0], self.mods())

    def test_asks_when_it_cannot_tell_then_does_what_he_says(self):
        code, r = self.sort("x.zip", mod(bytes([99] * 11) + b"\2"))
        self.assertEqual((code, sorted(g["tid"] for g in r["games"])), (200, sorted([TID, web.TID])), r)
        self.assertEqual(len(self.left()), 1)
        to = lambda **d: self.ask("POST", "/api/sort-to", json.dumps(d))  # noqa: E731
        self.assertEqual(to(token=r["ask"], place="ps5", tid=TID)[1]["tid"], TID)
        self.assertEqual(to(token=r["ask"], place="ps5", tid=TID)[0], 400)  # only once
        r = self.sort("y.zip", mod(bytes([98] * 11) + b"\2"))[1]
        self.assertIn("not added", to(token=r["ask"])[1]["message"])
        self.assertEqual(([m["name"] for m in self.one()["mods"]], self.left()), (["x"], []))
        for name, data in (("../z.zip", b"x"), ("z.exe", b"x"), ("z.zip", b"")):
            self.assertEqual(self.sort(name, data)[0], 400)

    def test_the_open_ps5_game_when_the_parts_say_nothing(self):
        r = self.sort("x.zip", mod(bytes([99] * 11) + b"\2"), place="ps5", on=TID)[1]
        self.assertEqual((r["tid"], [m["name"] for m in self.one()["mods"]], self.left()), (TID, ["x"], []))

    def test_two_editions_the_one_on_the_ps5_counts(self):
        self.twin(con.A)
        r = self.sort("m.zip", mod(con.A), place="ps5", on=TID)[1]  # nothing known yet: the open one
        self.assertEqual(r["tid"], TID)
        self.assertNotIn("other", self.now())
        self.ps5.dirs |= {BOX.replace(TID, self.TWIN), "/mnt/sandbox/NPXS40000_000"}  # the PS5's own apps are no games
        n = self.now()
        self.assertEqual((n["running"], n["other"], [p["tid"] for p in n["playing"]]), (False, self.TWIN, [self.TWIN]))
        code, r = self.ask("POST", "/api/ps5-mods-move", json.dumps({"tid": TID, "to": self.TWIN}))
        self.assertEqual(code, 200, r)
        s = {g["tid"]: ([m["name"] for m in g["mods"]], g["on"], g["twin"]) for g in self.ask("GET", "/api/ps5-mods")[1]["games"]}
        self.assertEqual(s, {TID: ([], [], True), self.TWIN: (["m"], ["m"], True)})
        self.ps5.dirs = {"/mnt/sandbox", con.MC.OVER}
        (self.root / f"files-{self.TWIN}.json").write_text("null")  # seen before: also with the game closed
        self.assertEqual(self.now()["other"], self.TWIN)
        self.assertEqual(self.sort("n.zip", mod(con.A))[1]["tid"], self.TWIN)
        hidden = lambda: {g["tid"]: g["hidden"] for g in self.ask("GET", "/api/ps5-mods")[1]["games"]}  # noqa: E731
        self.assertEqual(hidden(), {TID: True, self.TWIN: False})
        self.ps5.dirs.add(BOX)
        self.now()
        self.assertEqual(hidden(), {TID: False, self.TWIN: False})  # he plays it after all

    def test_pictures_are_converted_and_the_pc_version_is_kept(self):
        a = self.w.pf.assets
        pkg, bulk, plain = made.texture(a, 1024, 512, 4)
        model = made.package(a.MODEL, b"model" * 99)
        toc, cas = made.container([("SK.uasset", 2, model), ("T.uasset", 2, pkg), ("T.ubulk", 3, bulk)])
        data = web.packed({"Dress.utoc": toc, "Dress.ucas": cas, "Dress.pak": b"pak"})
        self.assertEqual(self.add("Dress.zip", data)[0], 200)
        m = self.one()["mods"][0]
        self.assertEqual((m["pictures"], m["left"], m["parts"]), (1, 0, 3))
        folder = self.root / f"{TID} Some Game"
        self.assertEqual(len(list((folder / ".originals").iterdir())), 1)
        with zipfile.ZipFile(folder / "Dress.zip") as z, tempfile.TemporaryDirectory() as tmp:
            z.extractall(tmp)
            t = a.Toc(os.path.join(tmp, "mod.utoc"))
            with open(os.path.join(tmp, "mod.ucas"), "rb") as fh:
                got = {t.names.get(i, "").rsplit("/", 1)[-1]: t.read(fh, i) for i in range(len(t.ids))}
        self.assertEqual(got["SK.uasset"], model)
        self.assertEqual(len(got["T.ubulk"]), 5 << 16)  # 1024x512: 4 tiles + 1; 256x128 and smaller share one, in the package
        p = got["T.uasset"].index(b"PF_") + 8
        self.assertEqual(struct.unpack_from("<4i", got["T.uasset"], p), (9, 9, 0, 11))
        # block (column, row) → place, worked out from the order that rebuilt 24 real pictures byte for byte
        for (x, y), at in {(1, 0): 8, (0, 1): 16, (0, 2): 32, (2, 0): 64, (4, 0): 128, (0, 4): 256, (127, 63): 65528, (128, 0): 65536}.items():
            self.assertEqual(got["T.ubulk"][at:at + 8], plain[0][(y * 256 + x) * 8:][:8], (x, y))
        self.assertEqual(self.one()["mods"][0]["pictures"], 1)  # not once more
        self.assertEqual(len(list((folder / ".originals").iterdir())), 1)

    def test_unpacked_pictures_and_a_second_try(self):
        a = self.w.pf.assets
        w, h, rows = 128, 128, b"".join(struct.pack("<I", i) for i in range(128 * 128))
        kind, (tile,), together = a.tiled5([(w, h, rows)], 4)
        self.assertEqual((kind, together, len(tile)), (9, 0, 65536))
        self.assertEqual(sorted(struct.unpack("<16384I", tile)), list(range(16384)))  # every pixel once
        for (x, y), at in {(1, 0): 4, (3, 0): 12, (0, 1): 16, (0, 4): 64, (4, 0): 128, (0, 8): 256, (8, 0): 512, (64, 0): 32768}.items():
            self.assertEqual(struct.unpack_from("<I", tile, at)[0], y * w + x)
        # a package as Unreal makes it, one size, 4 bytes per pixel
        front, form = b"PROPS" * 3, b"PF_B8G8R8A8\0"
        body = bytearray(front + bytes(8) + struct.pack("<4I", w, h, 1, len(form)) + form + struct.pack("<2i", 0, 1))
        body += struct.pack("<4Iq", 1, a.INLINE, len(rows), len(rows), len(body) + 24 + 500) + rows + struct.pack("<3I", w, h, 1)
        struct.pack_into("<Q", body, len(front), len(body) + 500)
        toc, cas = made.container([("T.uasset", 2, made.package(a.TEXTURE, bytes(body) + b"NONE\0\0\0\0"))])
        data = web.packed({"D.utoc": toc, "D.ucas": cas, "D.pak": b"pak"})
        with mock.patch.object(a, "run", side_effect=a.No("has a picture I can't convert")):
            self.add("D.zip", data)
        self.assertEqual(self.one()["mods"][0]["pictures"], 0)
        with mock.patch.object(self.w.pf, "CONVERTER", 99):  # it learned something: tried again by itself
            m = self.one()["mods"][0]
        self.assertEqual((m["pictures"], m.get("why")), (1, None))

    def test_an_outfit_from_before_is_converted_and_goes_on_again(self):
        a = self.w.pf.assets
        pkg, bulk, _ = made.texture(a, 256, 256, 2)
        toc, cas = made.container([("T.uasset", 2, pkg), ("T.ubulk", 3, bulk)])
        folder = self.root / f"{TID} Some Game"
        folder.mkdir()
        (folder / "Old.zip").write_bytes(web.packed({"mod.utoc": toc, "mod.ucas": cas, "mod.pak": b"p"}))
        (self.root / f"files-{TID}.json").write_text("null")
        self.app.folder.data = {TID: {"mods": {"Old": {"parts": 2, "hits": 0}}, "order": ["Old"], "want": ["Old"], "on": ["Old"], "files": []}}
        g = self.one()
        self.assertEqual((g["mods"][0]["pictures"], g["on"]), (1, ["Old"]))
        self.assertNotIn("Old", self.now()["on"])
        self.assertEqual(self.do("on")["on"], ["Old"])

    def test_scrambled_menu_pictures_from_before_are_made_again(self):
        a, pf, folder = self.w.pf.assets, self.app.folder, self.root / f"{TID} Some Game"
        pkg, bulk, _ = made.texture(a, 256, 256, 2)
        for name, inside in (("Menu", b"NeverStream"), ("Plain", b"nothing")):
            toc, cas = made.container([("SK.uasset", 2, made.package(a.MODEL, inside * 9)), ("T.uasset", 2, pkg), ("T.ubulk", 3, bulk)])
            self.assertEqual(self.add(f"{name}.zip", web.packed({"x.utoc": toc, "x.ucas": cas, "x.pak": b"p"}))[0], 200)
        rec, first = pf.mods(TID), {n: (folder / f"{n}.zip").read_bytes() for n in ("Menu", "Plain")}
        rec["on"] = ["Menu", "Plain"]
        for n in first:
            rec["mods"][n]["tried"] = 4
        with mock.patch.object(pf, "convert", wraps=pf.convert) as again:
            mods = self.one()["mods"]
            self.one()
        self.assertEqual([c.args[1] for c in again.call_args_list], ["Menu"])
        self.assertEqual([(m["pictures"], m["tried"]) for m in mods], [(1, self.w.pf.CONVERTER)] * 2)
        self.assertEqual(pf.mods(TID)["on"], ["Plain"])
        self.assertEqual((folder / "Plain.zip").read_bytes(), first["Plain"])
        self.assertEqual(len(list((folder / ".originals").iterdir())), 2)  # the PC version, once for each

    def test_mods_that_need_each_other(self):
        """2026-12-26: 7 pictures that two other mods use were called 'for another game', and without them an outfit turned grey."""
        a, b = b"MATERIAL", b"PICTURES"

        def packed(*rows):
            size = 90
            lst = con.package_list(b"LISTLIST", {k: (size, 1, 0, 0xFFFFFFFF, need) for k, need in rows})
            toc, cas = self.w.pf.tool.plain_container(b"LISTLIST", [(k + bytes(3) + b"\2", bytes(size)) for k, _ in rows] + [(b"LISTLIST" + bytes(3) + b"\x0a", lst)])
            return web.packed({"x.utoc": toc, "x.ucas": cas, "x.pak": b"p"})
        with mock.patch.object(self.app.folder, "convert", return_value={"pictures": 0, "left": 0}):
            self.assertEqual(self.add("Uses.zip", packed((a, b + b"NOWHERE!" + con.A[:8])))[0], 200)
            self.assertEqual(self.add("Pack.zip", packed((b, b"")))[0], 200)
            see = lambda: [(m["name"], m["also"], m["for"], m["nowhere"]) for m in self.one()["mods"]]  # noqa: E731
            self.assertEqual(see(), [("Uses", [], [], 1), ("Pack", [], ["Uses"], 0)])
            self.choose(["Uses", "Pack"], ["Uses"])
            self.assertEqual(see(), [("Uses", ["Pack"], [], 1), ("Pack", [], ["Uses"], 0)])
        self.assertNotIn("needs", self.one()["mods"][0])

    def test_a_material_with_a_picture_that_is_nowhere(self):
        """2026-12-26: a grey checkerboard on one part of an outfit; its material named a picture that no mod and not the game has."""
        a, pf = self.w.pf.assets, self.app.folder
        self.assertEqual(a.package_id("/Engine/EngineResources/DefaultTexture").hex(), "6baf53cf79c0948b")
        gone, there, bump = "/Game/Made/Up/Gone_O", "/Game/Made/Up/There_C", "/Game/Made/Up/Gone_N"

        def material(slots):
            words = ["Name", "NameProperty", "ParameterValue", "ObjectProperty", "None", *(s for s, _ in slots), *(p for _, p in slots)]
            names = b"".join(struct.pack(">H", len(w)) + w.encode() for w in words)
            names += bytes(-len(names) % 8)
            first = 64 + len(names)
            row = first + 8 * len(slots)
            graph = struct.pack("<I", len(slots)) + b"".join(a.package_id(p) + struct.pack("<3I", 1, 0, 0) for _, p in slots)
            head = bytearray(64)
            struct.pack_into("<2I", head, 24, 64, len(names))
            struct.pack_into("<5i", head, 40, first, row, row + 72, row + 96, len(graph))
            export = bytearray(72)
            export[32:40] = a.MATERIAL
            body = b"".join(struct.pack("<4I2iBI", 0, 0, 1, 0, 8, 0, 0, words.index(s)) + bytes(4) + struct.pack("<4I2iBi", 2, 0, 3, 0, 4, 0, 0, -i - 1)
                            for i, (s, _) in enumerate(slots))
            return bytes(head) + names + b"".join(a.part_id(p) for _, p in slots) + bytes(export) + struct.pack("<2I", 0, 2) + bytes(16) + graph + body + bytes(40)
        pkg = material([("Color", there), ("WideOcclusion", gone)])
        lost = {a.package_id(gone), a.package_id(bump)}
        done, change = a.filled(pkg, lost)
        white = a.package_id(a.NEUTRAL[0])
        self.assertEqual((len(done), a.own_row(done)[2], change), (len(pkg), [a.package_id(there), white], {a.package_id(gone): white}))
        self.assertIn(a.part_id(a.NEUTRAL[0]), done)
        self.assertNotIn(a.part_id(gone), done)
        self.assertEqual(a.filled(done, lost), (done, {}))
        self.assertEqual(a.own_row(a.filled(material([("DetailNormal", bump)]), lost)[0])[2], [a.package_id(a.NEUTRAL[1])])
        two = material([("Color", gone), ("WideOcclusion", bump)])  # both would get the same picture
        self.assertEqual(a.filled(two, lost), (two, {}))
        self.assertEqual(a.filled(pkg, set()), (pkg, {}))

        def packed(*rows):
            lst = con.package_list(b"LISTLIST", {k: (len(d), 1, 0, 0xFFFFFFFF, need) for k, d, need in rows})
            toc, cas = pf_tool.plain_container(b"LISTLIST", [(k + bytes(3) + b"\2", d) for k, d, _ in rows] + [(b"LISTLIST" + bytes(3) + b"\x0a", lst)])
            return web.packed({"x.utoc": toc, "x.ucas": cas, "x.pak": b"p"})
        pf_tool = self.w.pf.tool
        with mock.patch.object(pf, "convert", return_value={"pictures": 1, "left": 0}), mock.patch.object(pf, "original", return_value="kept"):
            self.assertEqual(self.add("Pants.zip", packed((b"MATERIAL", pkg, a.package_id(there) + a.package_id(gone)), (a.package_id(there), bytes(90), b"")))[0], 200)
            pf.mods(TID)["on"] = ["Pants"]
            m = self.one()["mods"][0]
            self.assertEqual((m.get("filled"), pf.mods(TID)["on"]), (1, []))
            self.one()  # this made-up game has no white picture, so that is "nowhere" once more; the real one has it
            with mock.patch.object(pf, "fill", side_effect=AssertionError("looked again")):
                self.one()
        with zipfile.ZipFile(pf.zip(TID, "Pants")) as z:
            found = pf_tool.parts_of(z)
            toc, cas = pf_tool.Toc(z.read(found[".utoc"])), io.BytesIO(z.read(found[".ucas"]))
            self.assertEqual(pf_tool.piece(toc, 0, cas), done)
            self.assertEqual(pf_tool.List(pf_tool.piece(toc, 2, cas)).rows[0][5], a.package_id(there) + white)

    def test_who_has_the_same_parts_and_what_kind_a_mod_is(self):
        """The page's "Who wins" and its groups; the kind comes from the types of the parts, never from a name."""
        a, pf, tool = self.w.pf.assets, self.app.folder, self.w.pf.tool

        def packed(*rows):
            toc, cas = tool.plain_container(b"LISTLIST", [(k + bytes(3) + b"\2", made.package(kind, b"BODY" * 9)) for k, kind in rows])
            return web.packed({"x.utoc": toc, "x.ucas": cas, "x.pak": b"p"})
        with mock.patch.object(pf, "convert", return_value={"pictures": 1, "left": 0}):
            for name, rows in (("One", [(con.A[:8], a.MODEL), (b"SHAREDSH", a.TEXTURE)]), ("Two", [(b"SHAREDSH", a.TEXTURE)]), ("Three", [(b"SHAREDSH", bytes(8))])):
                self.assertEqual(self.add(name + ".zip", packed(*rows))[0], 200)
        game = self.one()
        self.assertEqual({m["name"]: m["auto"] for m in game["mods"]}, {"One": "A", "Two": "P", "Three": "O"})
        self.assertEqual(game["shared"], [[["One", "Two", "Three"], 1]])
        self.choose(["Two", "Three", "One"], ["One"])
        self.assertEqual(self.one()["shared"], [[["Two", "Three", "One"], 1]])
        pf.sort_as(TID, "Two", "H")
        self.assertEqual([m.get("kind") for m in self.one()["mods"]], ["H", None, None])
        for bad in (("Two", "?"), ("Nobody", "H")):
            with self.assertRaises(self.w.pf.No):
                pf.sort_as(TID, *bad)

    def test_a_converted_mod_the_page_lost_track_of(self):
        a, pf, folder = self.w.pf.assets, self.app.folder, self.root / f"{TID} Some Game"
        pkg, bulk, _ = made.texture(a, 256, 256, 2)
        toc, cas = made.container([("T.uasset", 2, pkg), ("T.ubulk", 3, bulk)])
        self.assertEqual(self.add("Hat.zip", web.packed({"x.utoc": toc, "x.ucas": cas, "x.pak": b"p"}))[0], 200)

        def inside():  # not the raw bytes: a zip stores the time in steps of 2 seconds
            with zipfile.ZipFile(folder / "Hat.zip") as z:
                return [(i.filename, z.read(i)) for i in z.infolist()]
        first = inside()
        self.assertEqual(self.one()["mods"][0]["pictures"], 1)
        pf.mods(TID)["mods"]["Hat"] = {}
        self.assertEqual(self.one()["mods"][0]["pictures"], 1)
        self.assertEqual(inside(), first)
        for f in (folder / ".originals").iterdir():
            f.unlink()
        pf.mods(TID)["mods"]["Hat"] = {}
        self.assertIn("add the PC version again", self.one()["mods"][0]["why"])

    def test_a_broken_file_in_one_game_does_not_stop_a_mod(self):
        self.twin(con.B, title="Another")
        bad = Path(self.app.folder.lib) / "Twin/thing/content/paks/c2.utoc"
        bad.write_bytes(bytes(400))
        self.assertEqual(self.sort("m.zip", mod(con.A))[1]["tid"], TID)
        self.assertEqual(self.sort("n.zip", mod(con.B))[1]["tid"], self.TWIN)
        s = {g["tid"]: g["bad"] for g in self.ask("GET", "/api/ps5-mods")[1]["games"]}
        self.assertEqual(s, {TID: [], self.TWIN: ["c2.utoc (400 bytes) is empty or not completely copied"]})
        bad.write_bytes(con.container([(con.C, b"c")])[0])  # complete later: looked at again
        s = {g["tid"]: g for g in self.ask("GET", "/api/ps5-mods")[1]["games"]}[self.TWIN]
        self.assertEqual((s["bad"], s["mods"][0]["bad"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
