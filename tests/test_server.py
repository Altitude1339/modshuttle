"""server.py: real HTTP, a made-up PS4 (from test_ps4)."""
import ftplib
import gzip
import http.client
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import zipfile
import zlib
from unittest import mock
from urllib.parse import quote, urlencode

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ps4 as base  # noqa: E402

TID, HEN = base.TID, base.HEN
LIVE = f"{HEN}/AFR/{TID}/"
PNG = b"\x89PNG\r\n\x1a\nrest"


def load():
    return base.load("server")


def packed(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in members.items():
            z.writestr(k, v)
    return buf.getvalue()


def pak(*hashes):
    return struct.pack("<4sBBhII", b"KPKA", 4, 0, 0, len(hashes), 0) + b"".join(
        struct.pack("<6Q", h, 64, 1, 1, 0, 0) for h in hashes)


class FakeFtp(base.FakeFtp):
    """Adds single-file rename, delete, rmd, and a line that drops after N renames."""
    renames_left = None

    def storbinary(self, cmd, fh, blocksize=8192, callback=None):
        super().storbinary(cmd, fh, blocksize)
        if callback:
            callback(self.files[cmd[5:]])

    def rename(self, a, b):
        if self.renames_left is not None:
            if self.renames_left == 0:
                raise ftplib.error_temp("426 gone")
            self.renames_left -= 1
        if a not in self.files:
            return super().rename(a, b)
        if os.path.dirname(b) not in self.dirs or b in self.files:
            raise ftplib.error_perm("550 rename")
        self.files[b] = self.files.pop(a)

    def delete(self, p):
        if p not in self.files:
            raise ftplib.error_perm("550 no file")
        del self.files[p]

    def cwd(self, p):
        self.here = p
        if p not in self.dirs and not any(f.startswith(p + "/") for f in self.files):
            raise ftplib.error_perm("550 no folder")

    def retrlines(self, _, cb):
        found = {}
        for f, data in self.files.items():
            if f.startswith(self.here + "/"):
                top, _, rest = f[len(self.here) + 1:].partition("/")
                found[top] = (bool(rest), len(data))
        for n, (folder, size) in found.items():
            cb(f"{'d' if folder else '-'}rwxr-xr-x 1 0 0 {0 if folder else size} Dec 23 12:00 {n}")

    def voidcmd(self, _):
        pass

    def close(self):
        pass

    def transfercmd(self, cmd, rest=None):
        if cmd[5:] not in self.files or "too-big" in cmd:
            raise ftplib.error_perm("550 no file")
        line = io.BytesIO(self.files[cmd[5:]][rest or 0:])
        return mock.Mock(recv=line.read, close=line.close)

    def rmd(self, p):
        if p not in self.dirs or any(x.startswith(p + "/") for x in [*self.files, *self.dirs]):
            raise ftplib.error_perm("550 rmd")
        self.dirs.remove(p)


class Web(base.Base):
    def setUp(self):
        super().setUp()
        self.ftp = FakeFtp()
        self.ftp.dirs.add(f"{HEN}/plugins")
        self.ftp.files[f"{HEN}/plugins/afr.prx"] = b"prx"
        self.w = load()
        self.connect = mock.patch.object(self.w.sm, "connect_ftp", return_value=("ps4", self.ftp)).start()
        self.addCleanup(mock.patch.stopall)
        self.app = self.w.App(self.drop, "ps4")
        self.srv = self.w.ThreadingHTTPServer(("127.0.0.1", 0), self.w.handler(self.app))
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.zip("Red.zip", {"dvdroot_ps4/parts/a.bin": "red", "dvdroot_ps4/parts/r.bin": "r"})
        self.zip("Blue.zip", {"dvdroot_ps4/parts/a.bin": "blue!", "dvdroot_ps4/parts/b.bin": "b"})
        self.folder = os.path.join(self.drop, base.GAME)

    def ask(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request(method, path, body, {"X-ModShuttle": "1"} if headers is None else headers)
        r = c.getresponse()
        data = r.read()
        return r.status, json.loads(data) if "json" in r.headers["Content-Type"] else data

    def post(self, what, **d):
        return self.ask("POST", f"/api/{what}", json.dumps({"tid": TID, **d}))

    def game(self):
        code, s = self.ask("GET", "/api/state")
        self.assertEqual(code, 200, s)
        return s["games"][0]

    def mods(self):
        return {m["name"]: m for m in self.game()["mods"]}

    def wear(self, *on, ok=200):
        rest = [n for n in self.mods() if n not in on]
        self.assertEqual(self.post("choose", order=rest + list(on), on=list(on)), (200, {"message": None}))
        code, r = self.post("apply")
        self.assertEqual(code, ok, r)
        return r

    def live(self):
        return {k[len(LIVE):]: v for k, v in self.ftp.files.items() if k.startswith(LIVE) and not k.endswith(".tsv")}

    def upload(self, name, data):
        return self.ask("POST", "/api/upload?" + urlencode({"tid": TID, "name": name}), data)


def bank(*sounds, codec=b"HCA\0"):
    """A sound bank in the AFS2 layout."""
    head = 16 + 2 * len(sounds) + 4 * (len(sounds) + 1)
    offs, out = [head], b""
    for x in sounds:
        out += codec + x
        offs.append(head + len(out))
    return b"AFS2" + struct.pack("<BBHIHH", 2, 4, 2, len(sounds), 1, 0) \
        + b"".join(struct.pack("<H", i) for i in range(len(sounds))) + b"".join(struct.pack("<I", o) for o in offs) + out


class UnrealTests(Web):
    ROOT = f"/mnt/sandbox/{TID}_000/app0"
    VOICES = "Cat/Content/Media/sound/Vo.awb"

    def setUp(self):
        super().setUp()
        self.ue = self.w.ue
        self.old, self.new = bank(b"one", b"two"), bank(b"uno!", b"dos!")

    def pak(self, files, version=11, tail=160, squeeze=False, locked=False):
        path = os.path.join(os.path.dirname(self.drop), "x_1_p.pak")
        foot = self.ue.Foot(version, 0, 0, False, tail, ["Zlib"])
        self.ue.write_pak(path, [(n, len(d), [d]) for n, d in files.items()], foot)
        with open(path, "rb") as fh:
            data = bytearray(fh.read())
        os.remove(path)
        if squeeze:  # one zlib block, as PC mods have; old index layout
            (name, raw), = files.items()
            z = zlib.compress(raw)
            head = struct.pack("<QQQI", 0, len(z), len(raw), 1) + bytes(20) + struct.pack("<IQQ", 1, 73, 73 + len(z)) + bytes(5)
            i = self.ue.text("../../../") + struct.pack("<I", 1) + self.ue.text(name) + head
            data = bytearray(head + z + i + bytes(17) + struct.pack("<IIQQ", self.ue.MAGIC, 8, len(head + z), len(i))
                             + bytes(20) + b"Zlib".ljust(160, b"\0"))
        if locked:
            data[-tail - 45] = 1
        return bytes(data)

    def run_game(self, **more):
        self.ftp.files.update({
            f"{self.ROOT}/eboot.bin": b"x", f"{self.ROOT}/cat/data/table.bin": b"TBL1old", f"{self.ROOT}/cat/a/same.bin": b"TBL1",
            f"{self.ROOT}/cat/b/same.bin": b"TBL1",
            f"{self.ROOT}/cat/content/paks/pakchunk0-ps4.pak": self.pak({self.VOICES: self.old, "Cat/Content/L/en.locres": b"\x0e\x14en"}, **more)})

    def add(self, name, members):
        code, out = self.upload(name + ".zip", packed(members))
        self.assertEqual(code, 200, out)
        return out["message"]

    def made(self, name):
        with zipfile.ZipFile(os.path.join(self.folder, name + ".zip")) as z:
            return {n: z.read(n) for n in z.namelist()}

    def read(self, data):
        fh = io.BytesIO(data)
        foot, found = self.ue.index(fh, len(data))
        return {n: b"".join(self.ue.chunks(fh, foot, e)) for n, e in found.items()}

    def test_index_is_what_unrealpak_writes(self):
        """The two name tables of a real version 11 pak, byte for byte."""
        hashes, full = self.ue.name_tables([("Vo.awb", 0)], 0xC890A6FD)
        self.assertEqual(hashes.hex(), "0100000071dec84c988ebd730000000000000000")
        self.assertEqual(full.hex(), "01000000020000002f000100000007000000566f2e6177620000000000")

    def test_every_version_reads_back(self):
        files = {"Cat/Content/a.txt": b"hello", "Cat/Content/deep/er/b.bin": bytes(200_000), "Cat/c": b""}
        for version, tail in ((3, 0), (4, 0), (5, 0), (7, 0), (8, 128), (8, 160), (9, 161), (11, 160)):
            self.assertEqual(self.read(self.pak(files, version, tail)), files, (version, tail))
        with self.assertRaises(self.ue.No):
            self.pak(files, 10)

    def test_old_compressed_pak_with_two_files(self):
        """Version 3, as a real 2023 mod has it: the block list sits between the names."""
        files, body, rows = {"disc/a.pkg": b"abc" * 90_000, "disc/b.bin": b"xyz" * 500}, b"", b""
        for name, raw in files.items():
            parts = [zlib.compress(raw[i:i + 65536]) for i in range(0, len(raw), 65536)]
            at, start, spans = len(body), len(body) + 52 + 16 * len(parts), []
            for z in parts:
                spans += [start + 5, start + 5 + len(z)]
                start += len(z)
            meta = struct.pack("<QQI", sum(map(len, parts)), len(raw), 1) + bytes(20) \
                + struct.pack(f"<I{len(spans)}Q", len(parts), *spans) + struct.pack("<BI", 0, 65536)
            head = struct.pack("<Q", 0) + meta
            body += head.ljust(spans[0] - at, b"\0") + b"".join(parts)
            rows += self.ue.text(name) + struct.pack("<Q", at) + meta
        table = self.ue.text("../../../Cat/") + struct.pack("<I", len(files)) + rows
        data = body + table + struct.pack("<IIQQ", self.ue.MAGIC, 3, len(body), len(table)) + bytes(20)
        self.assertEqual(self.read(data), {"Cat/" + n: raw for n, raw in files.items()})

    def test_sound_mod_waits_for_the_game_then_converts_and_goes_live(self):
        mod = {"~mods/Voices_P.pak": self.pak({self.VOICES: self.new}, squeeze=True), "readme.txt": "hi"}
        self.assertIn("is not running", self.add("Voices", mod))
        self.assertTrue(self.mods()["Voices"]["convert"])
        self.run_game()
        self.assertEqual(self.post("convert", name="Voices")[0], 200)
        m = self.mods()["Voices (PS4)"]
        self.assertEqual((m["list"], m["kind"]), (["engine/content/paks/voices_50_p.pak"], "S"))
        self.wear("Voices (PS4)")
        self.assertEqual(self.read(self.ftp.files[LIVE + "engine/content/paks/voices_50_p.pak"]), {self.VOICES: self.new})
        self.wear()
        self.assertFalse([d for d in self.ftp.dirs if d.startswith(LIVE.rstrip("/"))])

    def disc(self, *entries):
        """An old-game archive: zlib entries, an empty one between them."""
        rows, body, at = b"", b"", 16 + 16 * (len(entries) + 1)
        for i, raw in enumerate(entries):
            z = zlib.compress(raw, 9)
            z = b"\x78\x5e" + z[2:]  # the header the real files carry
            blob = struct.pack("<I", len(z)) + z
            rows += struct.pack("<IIQ", 0x8000, len(raw), at + len(body)) + (bytes(16) if i == 0 else b"")
            body += blob
        return b"FGKP" + struct.pack("<III", 16, len(entries) + 1, 0) + rows + body

    def system(self, *parts):
        table, body = struct.pack("<I", len(parts)), b""
        for x in parts:
            table += struct.pack("<II", len(body), len(x))
            body += x + bytes(-len(x) % 64)
        return table + bytes(-len(table) % 64) + body

    def test_old_game_data_gets_only_the_mods_changes(self):
        folder, d = "Cat/Content/PSP/Discimg/", self.ue.disc
        ps4 = {folder + "discimg_jefigs.pkg": self.disc(b"shop: hat", b"text PS4", b"same"),
               folder + "system_jefigs.bin": self.system(b"names: hat", b"PS4 words!")}
        base = {"discimg.pkg": {2: d.sha(b"text PC")}, "system.bin": {1: d.sha(b"PC words")}}
        mock.patch.object(d, "known", side_effect=lambda tid: base if tid == TID else None).start()
        self.run_game()
        self.ftp.files[f"{self.ROOT}/cat/content/paks/pakchunk1-ps4.pak"] = self.pak(ps4)
        out = f"{TID}/engine/content/paks/shop_50_p.pak"

        def mod(*disc, system=(b"names: cap", b"PC words")):
            return {"x_P.pak": self.pak({folder + "discimg.pkg": self.disc(*disc), folder + "system.bin": self.system(*system)})}
        self.assertIn("Converted", self.add("Shop", mod(b"shop: cap, bow", b"text PC", b"same")))
        got = self.read(self.made("Shop (PS4)")[out])
        self.assertEqual(got, {folder + "discimg_jefigs.pkg": self.disc(b"shop: cap, bow", b"text PS4", b"same"),
                               folder + "system_jefigs.bin": self.system(b"names: cap", b"PS4 words!")})
        # Changes a text that differs between PC and PS4: only on request, and then without that text.
        self.assertIn("1 part(s) of discimg.pkg", self.add("Text", mod(b"shop: cap", b"text mod", b"same")))
        self.assertIn("Converted", self.post("convert", name="Text", anyway=True)[1]["message"])
        got = self.read(self.made("Text (PS4)")[out.replace("shop", "text")])
        self.assertEqual(got[folder + "discimg_jefigs.pkg"], self.disc(b"shop: cap", b"text PS4", b"same"))
        # The untouched PC game is not a mod.
        self.assertIn("changes nothing", self.add("Nothing", mod(b"shop: hat", b"text PC", b"same", system=(b"names: hat", b"PC words"))))
        d.known.side_effect = lambda tid: None
        self.assertIn("don't know yet", self.add("New", mod(b"shop: cap", b"text PC", b"same")))

    def test_only_the_same_kind_of_file(self):
        self.run_game()
        for name, files, word in (("Short", {self.VOICES: bank(b"uno")}, "1 sounds"),
                                  ("Codec", {self.VOICES: bank(b"a", b"b", codec=b"\x80\0")}, "ADX"),
                                  ("Model", {"Cat/Content/hat.uasset": b"x", self.VOICES: self.new}, "models"),
                                  ("Else", {"Dog/x.awb": self.new}, "no such file")):
            self.assertIn(word, self.add(name, {"x_P.pak": self.pak(files)}))
            self.assertTrue(self.mods()[name]["blocked"])
        self.assertIn("locked", self.add("Key", {"x_P.pak": self.pak({self.VOICES: self.new}, locked=True)}))
        self.assertIn("models", self.add("Io", {"x_P.pak": self.pak({self.VOICES: self.new}), "x_P.ucas": "x", "x_P.utoc": "x"}))
        self.assertIn("UE4SS", self.add("Script", {"Mods/a/Scripts/main.lua": "x"}))
        self.assertIn("Converted", self.post("convert", name="Model", anyway=True)[1]["message"])
        self.assertEqual(list(self.read(self.made("Model (PS4)")[f"{TID}/engine/content/paks/model_50_p.pak"])), [self.VOICES])

    def test_a_game_that_wants_signed_packs(self):
        self.run_game()
        self.ftp.files[f"{self.ROOT}/cat/content/paks/pakchunk0-ps4.sig"] = b"x"
        self.assertIn("signed", self.add("V", {"x_P.pak": self.pak({self.VOICES: self.new})}))

    def test_a_pack_the_ps4_cannot_read_does_not_stop_the_rest(self):
        """Seen 2026-12-23: a 6.5 GB pack made every conversion say "start the game"."""
        self.run_game()
        folder = f"{self.ROOT}/cat/content/paks/"
        self.ftp.files[folder + "too-big.pak"] = b"x" * 400
        self.assertIn("Converted", self.add("V", {"x_P.pak": self.pak({self.VOICES: self.new})}))
        del self.ftp.files[folder + "pakchunk0-ps4.pak"]
        self.assertIn("too-big.pak: 550", self.add("W", {"x_P.pak": self.pak({self.VOICES: self.new})}))
        self.assertTrue(self.mods()["W"]["convert"])
        self.connect.side_effect = ConnectionError("no answer")
        self.assertIn("does not answer", self.post("convert", name="W")[1]["message"])

    def test_two_packs_in_one_download_ask_which(self):
        self.run_game()
        self.add("Two", {"Loud_P.pak": self.pak({self.VOICES: self.new}), "Soft_P.pak": self.pak({self.VOICES: self.old})})
        ids = [v["id"] for v in self.mods()["Two"]["choose"]]
        self.assertEqual(self.post("convert", name="Two", only=ids[1:])[0], 200)
        self.assertEqual([n for n in self.mods() if n.startswith("Two (")], ["Two (Soft_P)"])

    def test_loose_files_find_their_place(self):
        self.run_game()
        self.assertIn("Converted", self.add("Table", {"My mod/data/table.bin": "TBL1new", "My mod/Vo.awb": self.new}))
        got = self.made("Table (PS4)")
        self.assertEqual(got.pop(f"{TID}/cat/data/table.bin"), b"TBL1new")
        self.assertEqual([self.read(x) for x in got.values()], [{self.VOICES.lower(): self.new}])
        self.assertIn("does not match", self.add("Other", {"table.bin": b"PC\0\1"}))
        self.assertIn("no such file", self.add("Unsure", {"same.bin": "TBL1"}))

    def test_packs_in_the_games_own_folder_are_moved_out_of_it(self):
        """One file there hides the game's own packs, and so does an empty folder left behind."""
        self.zip("Old.zip", {f"{TID}/cat/content/paks/pakchunk3-ps4.pak": self.pak({self.VOICES: self.new})})
        self.zip("Mine.zip", {f"{TID}/engine/content/paks/my_voices_1_p.pak": self.pak({self.VOICES: self.old})})
        self.wear("Mine", "Old")
        self.assertEqual(self.live(), {"engine/content/paks/my_voices_1_p.pak": mock.ANY, "engine/content/paks/pakchunk3-ps4_2_p.pak": mock.ANY})
        self.assertEqual(self.mods()["Old"]["clash"]["wins"], [["Mine", 1]])
        self.assertNotIn(LIVE + "cat", self.ftp.dirs)
        self.wear("Red")
        self.assertNotIn(LIVE + "engine", self.ftp.dirs)

    def test_a_no_from_before_is_looked_at_again(self):
        self.run_game()
        self.zip("V.zip", {"x_P.pak": self.pak({self.VOICES: self.new})})
        self.mods()
        for g in self.app.data.values():
            g["mods"]["V"]["inside"] = {"problem": "This mod is an Unreal Engine mod packed for the PC. It", "blocked": True}
        self.assertTrue(self.mods()["V"]["convert"])


class ApplyTests(Web):
    both = {"dvdroot_ps4/parts/a.bin": b"blue!", "dvdroot_ps4/parts/b.bin": b"b", "dvdroot_ps4/parts/r.bin": b"r"}

    def test_two_mods_lower_one_wins_then_order_flips(self):
        self.wear("Red", "Blue")
        self.assertEqual(self.live(), self.both)
        self.assertEqual(self.mods()["Red"]["clash"]["loses"], [["Blue", 1]])
        self.assertEqual(self.mods()["Blue"]["clash"]["wins"], [["Red", 1]])
        self.wear("Blue", "Red")
        self.assertEqual(self.live(), {**self.both, "dvdroot_ps4/parts/a.bin": b"red"})

    def test_all_off_leaves_no_trace_and_the_old_tool_works_again(self):
        self.wear("Red", "Blue")
        self.assertEqual(self.cli("on", "goat", "red")[0], 4)  # refuses while the page is in charge
        self.wear()
        self.assertFalse([p for p in [*self.ftp.files, *self.ftp.dirs] if p.startswith(LIVE[:-1])])
        rc, out = self.cli("on", "goat", "red")
        self.assertEqual(rc, 0, out)

    def test_takes_over_a_mod_the_old_tool_switched_on(self):
        self.assertEqual(self.cli("send", "--go")[0], 0)
        self.assertEqual(self.cli("on", "goat", "red")[0], 0)
        self.assertEqual(self.ask("GET", "/api/ps4")[1], {"up": True})
        self.assertEqual((self.game()["on"], self.game()["applied"]), (["Red"], ["Red"]))
        self.wear("Red", "Blue")
        self.assertEqual(self.live(), self.both)

    def test_paks_are_numbered_in_list_order_without_a_gap(self):
        name = "re_chunk_000.pak.patch_011.pak"
        for n, h in (("P1", (1, 2)), ("P2", (2, 3)), ("P3", (9,))):
            self.zip(n + ".zip", {f"{TID}/{name}": pak(*h)})
        self.wear("P1", "P2", "P3")
        of = lambda n: name.replace("011", n)  # noqa: E731
        self.assertEqual(self.live(), {of("011"): pak(1, 2), of("012"): pak(2, 3), of("013"): pak(9)})
        self.assertEqual(self.mods()["P1"]["clash"]["loses"], [["P2", 1]])
        self.assertEqual(self.mods()["P3"]["clash"], {"loses": [], "wins": []})
        self.wear("P3", "P2")
        self.assertEqual(self.live(), {of("011"): pak(9), of("012"): pak(2, 3)})

    def test_cut_off_anywhere_then_apply_again(self):
        self.zip("P1.zip", {f"{TID}/re_chunk_000.pak.patch_011.pak": pak(1)})
        self.zip("P2.zip", {f"{TID}/re_chunk_000.pak.patch_011.pak": pak(2)})
        for cut in range(0, 9):
            with self.subTest(cut=cut):
                self.wear("P1", "P2", "Red")
                before = sorted(self.ftp.files.values())
                self.ftp.renames_left = cut
                self.post("choose", order=["Red", "Blue", "P2", "P1"], on=["Red", "Blue", "P2", "P1"])
                self.post("apply")
                self.ftp.renames_left = None
                self.wear("P2", "P1")
                self.assertEqual(self.live(), {"re_chunk_000.pak.patch_011.pak": pak(2),
                                               "re_chunk_000.pak.patch_012.pak": pak(1)})
                self.wear("P1", "P2", "Red")
                if cut:  # nothing lost or doubled on the PS4 (Blue is only copied once)
                    self.assertEqual(before, sorted(self.ftp.files.values()))

    def test_hand_placed_file_stops_before_anything_moves(self):
        self.ftp.dirs |= {f"{HEN}/AFR", LIVE[:-1], LIVE + "dvdroot_ps4", LIVE + "dvdroot_ps4/parts"}
        self.ftp.files[LIVE + "dvdroot_ps4/parts/b.bin"] = b"mine"
        r = self.wear("Blue", ok=400)
        self.assertIn("by hand", r["error"])
        self.assertEqual(self.live(), {"dvdroot_ps4/parts/b.bin": b"mine"})

    def test_ps4_away_keeps_the_library(self):
        self.connect.side_effect = ConnectionError("no answer")
        self.assertFalse(self.ask("GET", "/api/ps4")[1]["up"])
        self.assertEqual(set(self.mods()), {"Red", "Blue"})
        self.wear("Red", ok=503)
        self.assertEqual(self.game()["applied"] or [], [])


class LibraryTests(Web):
    def test_notes_and_profiles_survive_a_restart(self):
        self.assertEqual(self.post("edit", name="Red", values={"notes": "nice", "status": "works"})[0], 200)
        self.wear("Red", "Blue")
        self.post("profile", action="save", name="Both")
        self.wear()
        self.assertEqual(self.post("profile", action="use", name="Both")[0], 200)
        g = self.w.App(self.drop).state()["games"][0]
        self.assertEqual((g["on"], g["applied"]), (["Red", "Blue"], []))
        self.assertEqual([m["notes"] for m in g["mods"] if m["name"] == "Red"], ["nice"])

    def test_bad_values(self):
        for v in ({"link": "javascript:alert(1)"}, {"status": "x"}):
            self.assertEqual(self.post("edit", name="Red", values=v)[0], 400)
        self.assertEqual(self.post("choose", order=["Red"], on=[])[0], 400)

    MESH = "natives/STM/npc/mod/npc002_00/npc002_00_body/npc002_00_body.mesh.2109148288"
    RISE = "CUSA34119"

    def rise(self):
        os.makedirs(os.path.join(self.drop, self.RISE + " Goat Rise"))

    def send_rise(self, name, members, tid=None):
        code, r = self.ask("POST", "/api/upload?" + urlencode({"tid": tid or self.RISE, "name": name}), packed(members))
        self.assertEqual(code, 200, r)
        s = self.ask("GET", "/api/state")[1]
        return r["message"], {m["name"]: m for g in s["games"] if g["tid"] == (tid or self.RISE) for m in g["mods"]}

    def test_pc_mod_becomes_a_pak_the_game_knows(self):
        self.rise()
        body = b"MESH" * 500
        text, mods = self.send_rise("Hat-123-1-2-1690000000.zip", {
            self.MESH: body, "natives/stm/gui/x.gui.430033.stm": b"g", "shot.png": PNG,
            "modinfo.ini": "name=Hat\nversion=v3\ndescription=A hat\nscreenshot=shot.png"})
        self.assertIn("Converted", text)
        hat = mods["Hat (PS4)"]
        self.assertEqual((hat["files"], hat["version"], hat["about"], hat["problem"]), (1, "3", "A hat", None))
        self.assertEqual(hat["link"], "https://www.nexusmods.com/goatrise/mods/123")
        self.assertTrue(hat["art"])
        folder = os.path.join(self.drop, self.RISE + " Goat Rise")
        self.assertEqual(os.listdir(os.path.join(folder, "originals")), ["Hat-123-1-2-1690000000.zip"])
        with zipfile.ZipFile(os.path.join(folder, "Hat (PS4).zip")) as z:
            data = z.read(self.RISE + "/re_chunk_000.pak.patch_011.pak")
        got = {}
        for i in range(struct.unpack_from("<I", data, 8)[0]):
            h, off, small, size, kind, _ = struct.unpack_from("<6Q", data, 16 + 48 * i)
            raw = data[off:off + small]
            got[h] = zlib.decompress(raw, -15) if kind else raw
            self.assertEqual(len(got[h]), size)
        # the hash the real game's own index has for this file (read from the PS4, 2026-12-23)
        self.assertEqual(got[0xf1c6745fde761ca7], body)
        self.assertIn(self.w.cv.name_hash("natives/ps4/gui/x.gui.430033.ps4"), got)

    def test_two_versions_already_ask_which(self):
        self.rise()
        long = "Bigger rewards from breaking parts and also from every other thing you do, "
        text, mods = self.send_rise("Hat.zip", {f"{long}{k}/" + self.MESH: k for k in ("low", "high")} | {
            "Blue/natives/stm/a.tex.28": "t"})
        self.assertIn("3 versions", text)
        self.assertEqual(set(mods), {"Hat"})
        ids = [v["id"] for v in mods["Hat"]["choose"]]
        self.assertIn("1 other version", self.post("convert", tid=self.RISE, name="Hat", only=ids)[1]["message"])
        mods = [m for g in self.ask("GET", "/api/state")[1]["games"] if g["tid"] == self.RISE for m in g["mods"]]
        self.assertEqual(len(mods), 3)  # long names are cut, yet both versions exist
        self.assertEqual({m["pack"] for m in mods}, {"Hat"})
        self.assertEqual(mods[1]["same"], mods[2]["same"])
        names = [m["name"] for m in mods]
        self.assertTrue(all(len(n) <= 80 for n in names))
        self.assertEqual(self.post("choose", tid=self.RISE, order=names, on=names[1:])[0], 200)

    def test_type_comes_from_the_files_and_can_be_changed(self):
        self.rise()
        self.send_rise("Bow.zip", {"natives/stm/weapon/bow/bow001/bow001.mesh.2109148288": "x",
                                   "natives/stm/npc/mod/npc002_00/npc002_00_body/npc002_00_body.mesh.2109148288": "x",
                                   "natives/stm/npc/mod/npc002_00/npc002_00_body/npc002_00_body.mdf2.23": "x"})
        get = lambda: next(m for g in self.ask("GET", "/api/state")[1]["games"] for m in g["mods"] if m["name"] == "Bow (PS4)")
        self.assertEqual((get()["kind"], get()["auto"]), ("C", "C"))
        self.assertEqual(self.post("edit", tid=self.RISE, name="Bow (PS4)", values={"kind": "W"})[0], 200)
        self.assertEqual((get()["kind"], get()["auto"]), ("W", "C"))
        self.post("edit", tid=self.RISE, name="Bow (PS4)", values={"notes": "hi"})
        self.assertEqual(get()["kind"], "W")
        self.assertEqual(self.post("edit", tid=self.RISE, name="Bow (PS4)", values={"kind": "?"})[0], 400)
        self.assertEqual(self.w.kind_of("CUSA00000", {"inside": {"re_chunk_000.pak.patch_011.pak": ["0" * 16]}}), "")

    def test_older_versions_are_one_pack_and_stay_together(self):
        w, saved = self.w, {"saved": {}}
        f = {**saved, "files": []}
        mods = {"A (x1)": f, "Other": f, "A (x2)": f, "Fox (PS4)": f, "B": {**saved, "choose": [1]}, "C": {"files": [], "saved": {"pack": "B"}}}
        packs = w.packs_of(mods)
        self.assertEqual(packs, {"A (x1)": "A", "A (x2)": "A", "B": "B", "C": "B"})
        self.assertEqual(w.together(["C", "A (x1)", "Other", "A (x2)", "Fox (PS4)", "B"], packs),
                         ["C", "B", "A (x1)", "A (x2)", "Other", "Fox (PS4)"])

    def test_reasons_are_said_and_shown(self):
        self.rise()
        for i, (member, word) in enumerate((
                ("reframework/autorun/a.lua", "REFramework"), ("natives/stm/a.tex.28", "damaged picture"),
                ("natives/stm/a.tex.30", "another version"),
                ("natives/stm/a.mesh.2008058288", "another version"), ("BepInEx/plugins/a.dll", "Unity"),
                ("mod/Setup.exe", "Windows"), ("Game/Content/Paks/~mods/a_P.pak", "Unreal"), ("x/a.dds", "picture"))):
            name = f"Bad{chr(65 + i)}"
            text, mods = self.send_rise(name + ".zip", {member: "x"})
            self.assertIn(word, text)
            self.assertIn(word, mods[name]["problem"])
            self.assertTrue(mods[name]["blocked"])
            self.assertEqual(self.ask("POST", "/api/choose", json.dumps(
                {"tid": self.RISE, "order": list(mods), "on": [name]}))[0], 400)

    def test_picture_gets_the_ps4_name_and_block_order(self):
        conv = load().cv
        # 64×32 BC1 with 2 mips: 16×8 blocks (two tiles), then 8×4 (one tile, half padding)
        head = b"TEX\0" + struct.pack("<IHHHBBIII12x", 28, 64, 32, 1, 1, 2 << 4, 71, 0xFFFFFFFF, 0)
        big = [struct.pack("<Q", n) for n in range(1, 129)]
        small = [struct.pack("<Q", n) for n in range(201, 233)]
        pc = head + struct.pack("<QIIQII", 72, 128, 1024, 1096, 64, 256) + b"".join(big + small)
        ps4 = conv.convert_tex(pc, "28", "143221028")
        self.assertEqual(struct.unpack_from("<I", ps4, 4)[0], 143221028)
        self.assertEqual(struct.unpack_from("<I", ps4, 20)[0], 13)
        self.assertEqual(struct.unpack_from("<QIIQII", ps4, 40), (72, 128, 1024, 1096, 64, 256))
        self.assertEqual(len(ps4), 1096 + 512)
        blocks = struct.unpack_from("<192Q", ps4, 72)
        self.assertEqual(blocks[:6], (1, 2, 17, 18, 3, 4))   # x, y, x, y …
        self.assertEqual(blocks[64:67], (9, 10, 25))         # second tile starts at column 8
        self.assertEqual(blocks[128:132], (201, 202, 209, 210))
        self.assertEqual(blocks[160:], (0,) * 32)            # rows 4–7 don't exist
        for bad in (pc[:-1], pc[:60], pc[:16] + struct.pack("<I", 28) + pc[20:], pc[:8] + b"\x41" + pc[9:]):
            with self.assertRaises(conv.CannotConvert):
                conv.convert_tex(bad, "28", "143221028")
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "natives/stm"))
            with open(os.path.join(root, "natives/stm/a.tex.28"), "wb") as fh:
                fh.write(pc)
            pak = conv.convert(root, ["natives/stm/a.tex.28"], self.RISE)[0][0]["pak"]
        self.assertEqual(struct.unpack_from("<Q", pak, 16)[0], conv.name_hash("natives/ps4/a.tex.143221028"))

    def test_odd_picture_shapes_only_when_there_is_one_way(self):
        conv = load().cv
        for shape, ok in (((1024, 1008, 11), True), ((512, 512, 10), True), ((1920, 1080, 1), True), ((1024, 2048, 12), True),
                          ((1920, 1080, 11), False), ((768, 512, 10), False)):
            self.assertEqual(conv.known_layout(*shape), ok, shape)
        # 1024×1008 BC7, one size: 256×252 blocks become 256×256, the last 4 rows empty
        head = b"TEX\0" + struct.pack("<IHHHBBIII12x", 28, 1024, 1008, 1, 1, 1 << 4, 98, 0xFFFFFFFF, 0)
        ps4 = conv.convert_tex(head + struct.pack("<QII", 56, 4096, 4096 * 252) + b"\x07" * 4096 * 252, "28", "143221028")
        self.assertEqual((len(ps4), ps4[56:].count(0)), (56 + 4096 * 256, 4096 * 4))

    def test_mesh_plus_script_is_refused_whole(self):
        self.rise()
        self.assertIn("REFramework", self.send_rise("Hat.zip", {self.MESH: "x", "reframework/autorun/a.lua": "y"})[0])

    def test_try_anyway_converts_only_the_game_files(self):
        self.rise()
        self.send_rise("Hat.zip", {self.MESH: "x", "Setup.exe": "MZ", "reframework/autorun/a.lua": "y"})
        self.post("convert", tid=self.RISE, name="Hat")
        self.assertIn("Hat", {m["name"] for g in self.ask("GET", "/api/state")[1]["games"] for m in g["mods"]})
        code, r = self.post("convert", tid=self.RISE, name="Hat", anyway=True)
        self.assertEqual(code, 200, r)
        self.assertIn("left out", r["message"])
        with zipfile.ZipFile(os.path.join(self.drop, self.RISE + " Goat Rise", "Hat (PS4).zip")) as z:
            self.assertEqual(len(z.namelist()), 1)
            self.assertEqual(struct.unpack_from("<I", z.read(z.namelist()[0]), 8)[0], 1)
        # nothing but a program: still no
        self.send_rise("Tool.zip", {"Setup.exe": "MZ"})
        self.assertIn("Windows program", self.post("convert", tid=self.RISE, name="Tool", anyway=True)[1]["message"])

    def test_packed_pc_pak_is_opened_and_renamed(self):
        self.rise()
        cv = self.w.cv
        listed, material = "npc/goat/goat_body.mesh.2109148288", "npc/goat/goat_body.mdf2.23"
        cv.NAMES = os.path.dirname(self.drop)  # the list of names is the user's own
        with gzip.open(os.path.join(cv.NAMES, f"names-{self.RISE}.txt.gz"), "wt", encoding="utf-8") as fh:
            for n in (listed, material):
                low = [cv.name_hash("natives/stm/" + n + end) & 0xFFFFFFFF for end in ("", ".stm")]
                fh.write(f"{low[0]:08x}{low[1]:08x} {n}\n")
        body = "\0x/my_new.gui\0".encode("utf-16-le")  # names a file that is in no list
        packed_pak = cv.build_pak([("natives/stm/" + listed, b"MESH" * 99), ("natives/stm/" + material, body),
                                   ("natives/stm/x/my_new.gui.430033", b"g"), ("natives/stm/no/idea.gui.430033", b"?"),
                                   ("__MANIFEST/MANIFEST.TXT", b"note")])
        text, mods = self.send_rise("Hat.zip", {"Red.pak": packed_pak, "readme.txt": "x"})
        self.assertIn("1 file(s) without a known name", text)
        with zipfile.ZipFile(os.path.join(self.drop, self.RISE + " Goat Rise", next(iter(mods)) + ".zip")) as z:
            out = z.read(z.namelist()[0])
        self.assertEqual({struct.unpack_from("<Q", out, 16 + 48 * i)[0] for i in range(struct.unpack_from("<I", out, 8)[0])},
                         {cv.name_hash("natives/ps4/" + n) for n in (listed, material, "x/my_new.gui.430033")})
        text, _ = self.send_rise("Odd.zip", {"a.pak": cv.build_pak([("natives/stm/no/idea.gui.430033", b"?")])})
        self.assertIn("can't find the names", text)
        for name, bad in (("Cut.zip", packed_pak[:200]), ("Junk.zip", b"KPKA")):
            self.assertRegex(self.send_rise(name, {"a.pak": bad})[0], "can't work|not converted")

    def test_the_list_of_names_is_fetched_only_when_asked(self):
        self.rise()
        cv = self.w.cv
        cv.NAMES = os.path.join(os.path.dirname(self.drop), "settings")
        cv.pc_names.cache_clear(), cv.pc_root.cache_clear()
        names = [f"npc/goat/goat_{i}.mesh.2109148288" for i in range(200)]
        pak = cv.build_pak([("natives/stm/" + names[7], b"MESH" * 99)])
        with mock.patch.object(self.w.urllib.request, "urlopen", side_effect=OSError("no network")) as net:
            text, mods = self.send_rise("Hat.zip", {"Red.pak": pak})
            net.assert_not_called()
            self.assertIn("get the list", text)
            self.assertEqual((mods["Hat"]["names"], mods["Hat"]["blocked"]), (True, False))
            self.assertIn("did not arrive", self.post("names", tid=self.RISE)[1]["error"])
            net.side_effect = lambda url, timeout: io.BytesIO(b"<html>")
            self.assertEqual(self.post("names", tid=self.RISE)[0], 400)
            net.side_effect = lambda url, timeout: io.BytesIO("\r\n".join("natives/STM/" + n for n in names).encode())
            self.assertEqual(self.post("names", tid=self.RISE), (200, {"message": "200 file names ready"}))
            self.assertIn("REE.PAK.Tool/main/Projects/MHR_STM_Release.list", net.call_args[0][0])
        self.assertIn("Hat", self.post("convert", tid=self.RISE, name="Hat")[1]["message"])
        self.assertTrue(any("(PS4)" in m["name"] and not m["problem"] for g in self.ask("GET", "/api/state")[1]["games"] if g["tid"] == self.RISE for m in g["mods"]))
        self.assertEqual(self.post("names", tid=TID)[0], 400)  # a game without a list

    def test_lists_of_other_and_older_games(self):
        cv = self.w.cv
        self.assertIn("/DMC5_STM_", cv.list_url("CUSA99901", "Devil May Cry™ 5"))
        self.assertIn("/RE2_STM_", cv.list_url("CUSA99901", "RESIDENT EVIL 2"))
        self.assertIsNone(cv.list_url("CUSA99901", "Resident Evil 20", "Space Goat"))
        cv.NAMES = os.path.join(os.path.dirname(self.drop), "settings")
        for c in (cv.pc_names, cv.pc_root, cv.list_versions):
            c.cache_clear()
        names = [f"npc/goat_{i}.mesh.1808" for i in range(200)]
        self.assertEqual(cv.save_names("CUSA99905", "\n".join("natives/x64/" + n for n in names) + "\nnatives/x64/../../bad.mesh.1"), 200)
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "a.pak"), "wb") as fh:
                fh.write(cv.build_pak([("natives/x64/" + names[3], b"m"), ("natives/x64/" + names[4] + ".x64", b"n")]))
            made = cv.convert(tmp, ["a.pak"], "CUSA99905", 5)[0][0]
        self.assertEqual((made["name"], made["files"], made["missing"]), ("re_chunk_000.pak.patch_005.pak", 2, 0))
        self.assertIn(struct.pack("<Q", cv.name_hash("natives/ps4/" + names[4] + ".ps4")), made["pak"])

    def test_zstd_pieces_in_a_pak(self):
        cv = self.w.cv
        try:
            import zstandard
        except ImportError:
            with self.assertRaisesRegex(cv.CannotConvert, "zstandard"):
                cv.unzstd(b"x", 1)
            self.skipTest("zstandard is not installed")
        self.assertEqual(cv.unzstd(zstandard.ZstdCompressor().compress(b"goat" * 99), 396), b"goat" * 99)
        self.assertEqual(cv.unzstd(b"broken", 9), b"")

    def test_big_pack_lets_you_pick(self):
        self.rise()
        pack = {f"Colour {i:02d}/" + self.MESH: f"m{i}" for i in range(20)}
        for i in range(20):  # the first two carry the same name in modinfo
            pack[f"Colour {i:02d}/modinfo.ini"] = f"name={'Same' if i < 2 else f'Look {i}'}\ndescription=about {i}"
        text, mods = self.send_rise("Pack.zip", pack)
        self.assertIn("20 versions", text)
        choose = mods["Pack"]["choose"]
        self.assertEqual(len({v["label"] for v in choose}), 20)
        self.assertEqual(choose[0]["label"], "Same - Colour 00")
        for bad in ([], "x"):
            self.assertEqual(self.post("convert", tid=self.RISE, name="Pack", only=bad)[0], 400)
        two = [choose[0]["id"], choose[5]["id"]]
        code, r = self.post("convert", tid=self.RISE, name="Pack", only=two)
        self.assertEqual((code, "2 versions" in r["message"]), (200, True), r)
        mods = {m["name"]: m for g in self.ask("GET", "/api/state")[1]["games"] for m in g["mods"] if g["tid"] == self.RISE}
        self.assertEqual(set(mods), {"Pack", "Pack (Same - Colour 00)", "Pack (Look 5)"})
        self.assertEqual(mods["Pack"]["choose"][5]["made"], "Pack (Look 5)")
        rest = [v["id"] for v in choose if v["id"] not in two]
        self.assertIn("18 versions", self.post("convert", tid=self.RISE, name="Pack", only=rest)[1]["message"])
        self.assertIn("not converted", self.post("convert", tid=self.RISE, name="Pack", only=["../x"])[1]["message"])

    def test_archive_inside_an_archive(self):
        self.rise()
        self.assertIn("Converted", self.send_rise("Hat.zip", {"Main.zip": packed({self.MESH: "x"})})[0])

    def test_unknown_game_counts_its_patches_on_the_ps4(self):
        text, mods = self.send_rise("Hat.zip", {self.MESH: "x"}, TID)
        self.assertIn("start the game", text)
        self.assertTrue(mods["Hat"]["convert"])
        pak = f"/mnt/sandbox/{TID}_000/app0/re_chunk_000.pak"
        self.ftp.files.update({pak: b"x", pak + ".patch_001.pak": b"x", pak + ".patch_002.pak": b"x"})
        self.assertEqual(self.post("convert", name="Hat")[0], 200)
        self.assertEqual(self.mods()["Hat (PS4)"]["list"], ["re_chunk_000.pak.patch_003.pak"])

    def test_bad_uploads_leave_nothing(self):
        good, before = packed({"dvdroot_ps4/parts/a.bin": "x"}), sorted(os.listdir(self.folder))
        for name, data in (("Red.zip", good), ("../out.zip", good), (".hid.zip", good), ("a.exe", good),
                           ("broken.zip", b"not a zip"), ("empty.zip", b""), ("_cover.zip", good),
                           ("escape.zip", packed({"../../evil": "x"})), ("what.zip", packed({"readme.txt": "x"}))):
            self.assertEqual(self.upload(name, data)[0], 400, name)
        self.assertEqual(sorted(os.listdir(self.folder)), before)

    def test_remove_moves_and_only_when_off(self):
        self.wear("Red")
        self.assertEqual(self.post("remove", name="Red")[0], 400)
        self.wear()
        self.assertEqual(self.post("remove", name="Red")[0], 200)
        self.assertTrue(os.path.exists(os.path.join(self.folder, ".removed", "Red.zip")))
        self.assertEqual(set(self.mods()), {"Blue"})

    def test_art(self):
        self.ftp.files[f"/user/appmeta/external/{TID}/icon0.png"] = PNG
        self.ask("GET", "/api/ps4")
        self.assertTrue(self.game()["cover"])
        self.assertEqual(self.ask("GET", f"/art/{TID}/_cover"), (200, PNG))
        url = "/api/art?" + urlencode({"tid": TID, "name": "Red"})
        self.assertEqual(self.ask("POST", url, b"<svg>")[0], 400)
        self.assertEqual(self.ask("POST", url, PNG)[0], 200)
        self.assertEqual(self.ask("GET", f"/art/{TID}/Red")[1], PNG)
        self.assertEqual(self.ask("GET", f"/art/{TID}/" + quote("../Red", safe=""))[0], 404)

    def test_games_on_the_ps4(self):
        def sfo(**texts):
            keys, values, rows = b"", b"", b""
            for k, v in sorted(texts.items()):
                v = v.encode() + b"\0"
                rows += struct.pack("<HHIII", len(keys), 0x0204, len(v), len(v), len(values))
                keys, values = keys + k.encode() + b"\0", values + v
            start = 20 + len(rows)
            return struct.pack("<4s4I", b"\0PSF", 0x101, start, start + len(keys), len(texts)) + rows + keys + values
        files = self.ftp.files
        for path in ("/user/app/CUSA99905", "/user/app/CUSA99902", "/user/app/CUSA99904", "/user/app/NPXS20001", "/mnt/ext0/user/app/CUSA99903"):
            files[path + "/app.pkg"] = b"x"
        files["/system_data/priv/appmeta/CUSA99905/param.sfo"] = sfo(CATEGORY="gd", TITLE="Space\nGoat™")
        files["/system_data/priv/appmeta/CUSA99902/param.sfo"] = sfo(CATEGORY="gde", TITLE="A video app")
        files["/user/appmeta/external/CUSA99903/param.sfo"] = sfo(CATEGORY="gd", TITLE="Another Goat")
        files["/system_data/priv/appmeta/CUSA99904/param.sfo"] = b"\0PSF damaged"
        before = dict(files)
        code, r = self.ask("GET", "/api/ps4-games")
        self.assertEqual((code, [(g["tid"], g["title"], g["added"]) for g in r["games"]]), (200, [
            ("CUSA99903", "Another Goat", False), ("CUSA99905", "Space Goat™", False), ("CUSA99904", "", False)]))
        self.assertEqual(files, before)  # it only looks
        self.assertEqual(self.post("add-game", tid="CUSA99905", title="Space Goat™")[0], 200)
        self.assertEqual([g["tid"] for g in self.ask("GET", "/api/ps4-games")[1]["games"] if g["added"]], ["CUSA99905"])
        files["/user/appmeta/external/CUSA99903/icon0.png"] = PNG
        files["/user/appmeta/CUSA99902/icon0.png"] = files["/user/appmeta/CUSA99906/icon0.png"] = PNG
        self.assertEqual(self.ask("GET", "/ps4art/CUSA99903"), (200, PNG))
        for tid in ("CUSA99904", "CUSA99902", "CUSA99906", "..", quote("../x", safe="")):  # no cover, an app, not in the list, nonsense
            self.assertEqual(self.ask("GET", "/ps4art/" + tid)[0], 404, tid)
        self.connect.side_effect = ConnectionError("no")
        self.assertEqual(self.ask("GET", "/ps4art/CUSA99903"), (200, PNG))  # kept
        code, r = self.ask("GET", "/api/ps4-games")
        self.assertEqual(code, 400)
        self.assertIn("FTP Server", r["error"])

    def test_other_websites_are_refused(self):
        body = json.dumps({"tid": TID})
        self.assertEqual(self.ask("POST", "/api/apply", body, {})[0], 403)
        self.assertEqual(self.ask("POST", "/api/apply", body, {"X-ModShuttle": "1", "Host": "evil.example"})[0], 403)
        self.assertEqual(self.ask("GET", "/api/state", None, {"Host": "evil.example"})[0], 403)
        self.assertIn(b"<title>ModShuttle", self.ask("GET", "/", None, {})[1])
        self.assertEqual(self.ask("GET", "/font", None, {})[1][:4], b"wOF2")


if __name__ == "__main__":
    unittest.main()
