"""ps4.py: made-up games and a made-up PS4."""
import contextlib
import ftplib
import importlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TID = "CUSA99901"
GAME = f"{TID} Space Goat"
HEN = "/data/GoldHEN"


def load(name):
    """The module, newly loaded with everything it uses: tests change their settings."""
    for m in [m for m in sys.modules if m.split(".")[0] == "modshuttle"]:
        del sys.modules[m]
    return importlib.import_module("modshuttle." + name)


class FakeFtp:
    """Files and folders in memory; rename onto a non-empty folder fails, like the PS4's kernel."""

    def __init__(self):
        self.files, self.dirs, self.fail_after = {}, {"/", "/data", HEN}, None

    def size(self, p):
        if p not in self.files:
            raise ftplib.error_perm("550 no file")
        return len(self.files[p])

    def retrbinary(self, cmd, cb):
        p = cmd[5:]
        if p not in self.files:
            raise ftplib.error_perm("550 no file")
        cb(self.files[p])

    def mkd(self, p):
        if p in self.dirs or os.path.dirname(p) not in self.dirs:
            raise ftplib.error_perm("550 mkd")
        self.dirs.add(p)

    def storbinary(self, cmd, fh, blocksize=8192):
        p = cmd[5:]
        if self.fail_after is not None:
            if self.fail_after == 0:
                raise ftplib.error_temp("426 gone")
            self.fail_after -= 1
        if os.path.dirname(p) not in self.dirs:
            raise ftplib.error_perm("550 no folder")
        self.files[p] = fh.read()

    def rename(self, a, b):
        if a not in self.dirs or os.path.dirname(b) not in self.dirs:
            raise ftplib.error_perm("550 rename")
        if any(x.startswith(b + "/") for x in [*self.files, *self.dirs]):
            raise ftplib.error_perm("550 not empty")

        def move(x):
            return b + x[len(a):] if x == a or x.startswith(a + "/") else x
        self.files = {move(k): v for k, v in self.files.items()}
        self.dirs = {move(d) for d in self.dirs}

    def quit(self):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.m = load("ps4")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.drop = os.path.join(tmp.name, "ps4 mods")
        os.makedirs(os.path.join(self.drop, GAME))
        self.ftp = FakeFtp()
        self.ftp.dirs.add(f"{HEN}/plugins")
        self.ftp.files[f"{HEN}/plugins/afr.prx"] = b"prx"

    def zip(self, name, members, game=GAME):
        with zipfile.ZipFile(os.path.join(self.drop, game, name), "w") as z:
            for k, v in members.items():
                z.writestr(k, v)

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(self.m.sm, "connect_ftp", return_value=("ps4", self.ftp)):
            rc = self.m.main(["--drop", self.drop, "--host", "ps4", *argv])
        return rc, out.getvalue()

    def two_mods(self):
        self.zip("Red Hat.zip", {"dvdroot_ps4/parts/a.bin": "red", "readme.txt": "hi"})
        self.zip("Blue Hat.zip", {"dvdroot_ps4/parts/a.bin": "blue!"})
        rc, out = self.cli("send", "--go")
        self.assertEqual(rc, 0, out)


class SendTests(Base):
    def test_dry_run_writes_nothing(self):
        self.zip("Red Hat.zip", {"dvdroot_ps4/parts/a.bin": "red"})
        before = dict(self.ftp.files)
        rc, out = self.cli("send")
        self.assertEqual((rc, self.ftp.files), (0, before))
        self.assertIn("to send 1", out)

    def test_send_lands_in_store_and_stays_off(self):
        self.two_mods()
        self.assertEqual(self.ftp.files[f"{HEN}/AFR-mods/{TID}/Red Hat/dvdroot_ps4/parts/a.bin"], b"red")
        self.assertFalse([f for f in self.ftp.files if f.startswith(f"{HEN}/AFR/") or f.endswith("readme.txt")])
        self.assertIn("already there 2", self.cli("send", "--go")[1])

    def test_already_there_also_when_switched_on(self):
        self.two_mods()
        self.cli("on", "goat", "red")
        self.assertIn("already there 2", self.cli("send", "--go")[1])

    def test_interrupted_send_is_not_usable_then_completes(self):
        self.zip("Red Hat.zip", {"dvdroot_ps4/a": "1", "dvdroot_ps4/b": "22"})
        self.ftp.fail_after = 1
        self.assertEqual(self.cli("send", "--go")[0], 1)
        self.ftp.fail_after = None
        self.assertEqual(self.cli("on", "goat", "red")[0], 4)
        self.assertEqual(self.cli("send", "--go")[0], 0)
        self.assertEqual(self.cli("on", "goat", "red")[0], 0)

    def test_changed_archive_is_refused(self):
        self.two_mods()
        self.zip("Red Hat.zip", {"dvdroot_ps4/parts/a.bin": "something else entirely"})
        rc, out = self.cli("send", "--go")
        self.assertEqual(rc, 1)
        self.assertIn("different 'Red Hat'", out)

    def test_unknown_layout_refused_then_under_fixes_it(self):
        self.zip("Red Hat.zip", {"stuff/a.bin": "red"})
        self.assertIn("--under", self.cli("send", "--go")[1])
        rc, _ = self.cli("send", "--go", "--only", "red", "--under", "dvdroot_ps4")
        self.assertEqual(rc, 0)
        self.assertIn(f"{HEN}/AFR-mods/{TID}/Red Hat/dvdroot_ps4/stuff/a.bin", self.ftp.files)

    def test_path_traversal_refused(self):
        self.zip("Bad.zip", {"dvdroot_ps4/../../../x": "x"})
        self.assertEqual(self.cli("send", "--go")[0], 1)

    def test_folder_without_title_id_is_reported(self):
        os.makedirs(os.path.join(self.drop, "Space Goat"))
        self.assertIn("'Space Goat' ignored", self.cli("list")[1])


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.m = load("ps4")

    def paths(self, *files):
        return [p for _, p in self.m.layout(list(files))[0]]

    def test_roots(self):
        self.assertEqual(self.paths("My Mod/dvdroot_ps4/x"), ["dvdroot_ps4/x"])
        self.assertEqual(self.paths("CUSA00001/dvdroot_ps4/x"), ["dvdroot_ps4/x"])
        self.assertEqual(self.paths("CUSA00001/data/x"), ["data/x"])
        self.assertEqual(self.paths("CUSA00001-app0/data/x"), ["data/x"])
        self.assertEqual(self.paths("CUSA00001/app0/data/x"), ["data/x"])
        self.assertEqual(self.paths("app0/eboot.txt"), ["eboot.txt"])

    def test_fromsoft_folders_go_under_dvdroot(self):
        self.assertEqual(self.paths("menu/title.tpf.dcx"), ["dvdroot_ps4/menu/title.tpf.dcx"])
        self.assertEqual(self.paths("My Mod/parts/a.dcx", "My Mod/readme.txt"), ["dvdroot_ps4/parts/a.dcx"])
        for files in (["menu/a.bin"], ["title.tpf.dcx"], ["menu/a.dcx", "loose.dcx"],
                      ["A/menu/a.dcx", "B/menu/a.dcx"]):
            with self.assertRaises(self.m.Refused, msg=files):
                self.m.layout(files)

    def test_variants_and_packages_refused(self):
        for files in (["A/dvdroot_ps4/x", "B/dvdroot_ps4/x"], ["dvdroot_ps4/x", "patch.pkg"], ["readme.txt"]):
            with self.assertRaises(self.m.Refused):
                self.m.layout(files)


class SwitchTests(Base):
    def active_file(self):
        return self.ftp.files.get(f"{HEN}/AFR/{TID}/dvdroot_ps4/parts/a.bin")

    def test_on_swap_off_round_trip(self):
        self.two_mods()
        stored = {k: v for k, v in self.ftp.files.items() if "/AFR-mods/" in k}
        self.assertEqual(self.cli("on", "goat", "red")[0], 0)
        self.assertEqual(self.active_file(), b"red")
        self.assertEqual(self.cli("on", "goat", "blue")[0], 0)
        self.assertEqual(self.active_file(), b"blue!")
        self.assertIn("🟢 ON       Blue Hat", self.cli("list")[1])
        self.assertEqual(self.cli("off", "goat")[0], 0)
        self.assertIsNone(self.active_file())
        self.assertEqual({k: v for k, v in self.ftp.files.items() if "/AFR-mods/" in k}, stored)

    def test_hand_placed_files_are_not_touched(self):
        self.two_mods()
        self.ftp.dirs |= {f"{HEN}/AFR", f"{HEN}/AFR/{TID}"}
        self.ftp.files[f"{HEN}/AFR/{TID}/mine.bin"] = b"mine"
        rc, out = self.cli("on", "goat", "red")
        self.assertEqual(rc, 4)
        self.assertIn("by hand", out)
        self.assertEqual(self.ftp.files[f"{HEN}/AFR/{TID}/mine.bin"], b"mine")

    def test_missing_plugin_stops_before_any_change(self):
        self.two_mods()
        del self.ftp.files[f"{HEN}/plugins/afr.prx"]
        before = dict(self.ftp.files)
        self.assertEqual(self.cli("on", "goat", "red")[0], 4)
        self.assertEqual(self.ftp.files, before)

    def test_ini_is_extended_once_with_backup(self):
        self.two_mods()
        old = b"[default]\n/data/GoldHEN/plugins/game_patch.prx\n"
        self.ftp.files[f"{HEN}/plugins.ini"] = old
        self.cli("on", "goat", "red")
        new = self.ftp.files[f"{HEN}/plugins.ini"]
        self.assertTrue(new.startswith(old))
        self.assertIn(f"[{TID}]\n/data/GoldHEN/plugins/afr.prx".encode(), new)
        self.assertEqual(self.ftp.files[f"{HEN}/plugins.ini.bak"], old)
        self.cli("on", "goat", "blue")
        self.assertEqual(self.ftp.files[f"{HEN}/plugins.ini"], new)

    def test_with_afr(self):
        w = self.m.with_afr
        self.assertIsNone(w("[default]\n/data/GoldHEN/plugins/afr.prx\n", TID))
        self.assertIsNone(w(f"[{TID}]\n/data/GoldHEN/plugins/afr.prx\n", TID))
        self.assertIsNotNone(w("[default]\n;/data/GoldHEN/plugins/afr.prx\n", TID))
        self.assertIsNotNone(w("[CUSA00001]\n/data/GoldHEN/plugins/afr.prx\n", TID))
        self.assertEqual(w(f"[{TID}]\n/x.prx\n", TID).count(f"[{TID}]"), 1)


class MenuTests(Base):
    def menu(self, *keys):
        with mock.patch("builtins.input", side_effect=[*keys, "q"]):
            return self.cli()

    def files_on(self):
        return [f for f in self.ftp.files if f.startswith(f"{HEN}/AFR/") and f.endswith(".dcx")]

    def test_number_sends_switches_on_then_off(self):
        self.zip("Red Hat.zip", {"menu/a.dcx": "red"})
        rc, out = self.menu("1")
        self.assertEqual((rc, len(self.files_on())), (0, 1), out)
        self.assertIn("🆕 new  Red Hat", out)
        self.assertIn("🟢 ON   Red Hat", out)
        rc, out = self.menu("1")
        self.assertEqual((rc, self.files_on()), (0, []), out)
        self.assertIn("⚪ off  Red Hat", out)

    def test_picking_another_mod_swaps(self):
        self.zip("Blue Hat.zip", {"menu/a.dcx": "blue"})
        self.zip("Red Hat.zip", {"menu/a.dcx": "red"})
        self.menu("1", "2")
        self.assertEqual([self.ftp.files[f] for f in self.files_on()], [b"red"])

    def test_wrong_keys_and_refused_mods_change_nothing(self):
        self.zip("Odd.zip", {"stuff/a.bin": "x"})
        before = dict(self.ftp.files)
        rc, out = self.menu("9", "0", "x", "", "1")
        self.assertEqual((rc, self.ftp.files), (0, before))
        self.assertIn("not in the list", out)
        self.assertIn("--under", out)

    def test_no_connection(self):
        with mock.patch.object(self.m.sm, "connect_ftp", side_effect=ConnectionError("x")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.main(["--drop", self.drop, "--host", "ps4"]), 3)


if __name__ == "__main__":
    unittest.main()
