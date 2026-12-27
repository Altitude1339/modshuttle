"""Settings, the key for other devices, adding a game, unpackers, and starting the program."""
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ps4 as base  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class App(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"MODSHUTTLE_HOME": str(self.top / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.w = base.load("server")
        self.w.config.DEFAULTS["mods"] = str(self.top / "mods")

    def start(self, lan=False):
        with mock.patch.object(self.w, "ThreadingHTTPServer", side_effect=lambda at, h: self.w_server(h)):
            srv, _, key = self.w.serve(0, lan)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_port
        return key

    @staticmethod
    def w_server(h):
        from http.server import ThreadingHTTPServer
        return ThreadingHTTPServer(("127.0.0.1", 0), h)  # never open to the network in a test

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {**({"X-ModShuttle": "1"} if method == "POST" else {}), **headers})
        r = c.getresponse()
        data = r.read()
        return r, json.loads(data) if "json" in r.headers.get("Content-Type", "") else data

    def test_first_start_then_settings_are_used_and_kept(self):
        self.start()
        s = self.ask("GET", "/api/state")[1]
        self.assertEqual((s["games"], s["ps4"], s["folder"]), ([], False, False))
        self.assertIn("Settings", self.ask("GET", "/api/ps4")[1]["problem"])
        self.assertIn("Settings", self.ask("GET", "/api/ps5-mods")[1]["error"])
        games = self.top / "my dumps"
        games.mkdir()
        r, d = self.ask("POST", "/api/settings", {"ps4": " 192.168.1.20 ", "ps5": "192.168.1.21", "ps5_games": str(games), "ps4_port": "2121"})
        self.assertEqual(r.status, 200, d)
        s = self.ask("GET", "/api/state")[1]
        self.assertEqual((s["ps4"], s["folder"]), (True, True))
        self.assertEqual(self.ask("GET", "/api/ps5-mods")[1], {"games": []})
        self.assertEqual(self.w.pf.tool.ADDR, "192.168.1.21")
        self.assertEqual(self.w.config.load()["ps4"], "192.168.1.20")
        if os.name != "nt":
            self.assertEqual(os.stat(self.w.config.file()).st_mode & 0o777, 0o600)

    def test_bad_settings_change_nothing(self):
        self.start()
        for bad in ({"ps4": "http://192.168.1.20"}, {"ps5": "a b"}, {"ps4_port": "x"}, {"ps4_port": 0}, {"mods": "here"}, {"mods": ""},
                    {"ps5_games": str(self.top / "nothing")}, {"engine": "file:///etc"}, {"engine": "http://a/b?c"}):
            r, d = self.ask("POST", "/api/settings", bad)
            self.assertEqual(r.status, 400, (bad, d))
        self.assertFalse(os.path.exists(self.w.config.file()))

    def test_add_a_game(self):
        self.start()
        self.assertEqual(self.ask("POST", "/api/add-game", {"tid": "cusa99901", "title": "Goat: The/Game™"})[0].status, 200)
        self.assertEqual([(g["tid"], g["title"]) for g in self.ask("GET", "/api/state")[1]["games"]], [("CUSA99901", "Goat- The-GameTM")])
        for tid, title in (("CUSA99901", "Again"), ("PPSA00001", "x"), ("../CUSA1", "x"), ("CUSA99902", " ")):
            self.assertEqual(self.ask("POST", "/api/add-game", {"tid": tid, "title": title})[0].status, 400, (tid, title))

    def test_other_devices_need_the_key(self):
        key = self.start(lan=True)
        self.assertGreater(len(key), 12)
        self.assertEqual(self.ask("GET", "/api/state")[0].status, 200)  # this machine
        with mock.patch.object(self.w.ipaddress.IPv4Address, "is_loopback", new=False):
            for path in ("/", "/?key=wrong", "/?key=", "/api/state", "/api/settings", "/api/state?key=" + key):
                self.assertEqual(self.ask("GET", path)[0].status, 403, path)
            self.assertEqual(self.ask("POST", "/api/add-game", {"tid": "CUSA99901", "title": "x"})[0].status, 403)
            r, _ = self.ask("GET", "/?key=" + key)
            self.assertEqual((r.status, r.headers["Location"]), (303, "/"))
            cookie = r.headers["Set-Cookie"].split(";")[0]
            self.assertIn("HttpOnly", r.headers["Set-Cookie"])
            self.assertEqual(self.ask("GET", "/", Cookie="a=b; " + cookie)[0].status, 200)
            self.assertEqual(self.ask("GET", "/api/state", Cookie="modshuttle=nope")[0].status, 403)
        self.assertEqual(self.w.config.key(), key)  # a bookmark keeps working
        self.assertNotIn("key", self.ask("GET", "/api/settings")[1])

    def test_unpackers(self):
        a = base.load("archive")
        tools = {"unrar": "/x/unrar", "7z": "/x/7z"}
        done, tried = [2, 0], []

        def run(cmd, **_):
            tried.append(cmd[0])
            dest = next(c for c in cmd if str(self.top) in c).removeprefix("-o")
            with open(os.path.join(dest, f"left-{len(tried)}"), "w", encoding="ascii"):
                pass
            return subprocess.CompletedProcess(cmd, done.pop(0), "", "can't")
        out = self.top / "out"
        out.mkdir()
        with mock.patch.object(a.shutil, "which", tools.get), mock.patch.object(a.os.path, "isfile", return_value=True), \
                mock.patch.object(a.subprocess, "run", run):
            a.run_unpacker("a.rar", str(out))
        self.assertEqual((tried, os.listdir(out)), (["/x/unrar", "/x/7z"], ["left-2"]))
        with mock.patch.object(a, "unpackers", return_value=[]), self.assertRaisesRegex(a.Refused, "7-Zip"):
            a.run_unpacker("a.7z", str(out))

    def test_the_program_starts_and_converts(self):
        env = {**os.environ, "MODSHUTTLE_HOME": str(self.top / "h2"), "HOME": str(self.top), "USERPROFILE": str(self.top)}
        run = [sys.executable, "-m", "modshuttle"]
        p = subprocess.Popen([*run, "--port", "0", "--no-browser"], cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.port = int(re.search(r"localhost:(\d+)", p.stdout.readline())[1])
        r, page = self.ask("GET", "/")
        self.assertEqual((r.status, b"ModShuttle" in page), (200, True))
        r = subprocess.run([*run, "--convert", str(self.top / "no.utoc"), str(self.top / "x")], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        self.assertNotEqual(r.returncode, 0)  # the converter answered, not the page

    @unittest.skipIf(os.name == "nt", "the stand-in browser is a shell script")
    def test_own_window_and_stop_when_it_closes(self):
        bin_ = self.top / "bin"
        bin_.mkdir()
        fake = bin_ / "chromium"  # opens the page, reloads it once, and is closed after two seconds
        fake.write_text(f"""#!{sys.executable}
import sys, time, urllib.request
url = sys.argv[1].removeprefix("--app=")
open({str(self.top / "args")!r}, "w").write(" ".join(sys.argv[1:]))
for _ in range(2):
    r = urllib.request.urlopen(url + "api/here"); r.read(1); time.sleep(1); r.close()
""", encoding="utf-8")
        fake.chmod(0o755)
        env = {**os.environ, "MODSHUTTLE_HOME": str(self.top / "h3"), "HOME": str(self.top), "PATH": str(bin_)}
        code = "import modshuttle.window as w, modshuttle.__main__ as m; w.GRACE = 3; w.qt = lambda: None; raise SystemExit(m.main(['--port', '0']))"
        start = time.monotonic()
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(time.monotonic() - start, 4)  # the reload did not stop it
        self.assertIn("Close its window", r.stdout)
        self.assertIn("--user-data-dir=" + str(self.top / "h3" / "window"), (self.top / "args").read_text(encoding="utf-8"))

    def test_the_packed_in_window(self):
        """Only where PySide6 is installed: the page loads, other sites go elsewhere, closing stops the program."""
        code = """
import sys
import modshuttle.window as w, modshuttle.__main__ as m
if not w.qt():
    raise SystemExit(77)
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
went, app, state = [], [], {"busy": True, "asked": 0}
w.elsewhere = went.append
real = w.run
def run(parts, url, a, server):
    box = parts[4].QMessageBox
    def question(*_):
        state["asked"] += 1
        return box.StandardButton.No
    box.question = question
    a.busy = lambda: state["busy"]
    def look():
        window = [x for x in QApplication.topLevelWidgets() if type(x).__name__ == "Window"][0]
        view = window.centralWidget()
        view.page().runJavaScript("document.querySelectorAll('header button').length + '|' + document.title", 0, seen)
    def seen(text):
        window = [x for x in QApplication.topLevelWidgets() if type(x).__name__ == "Window"][0]
        view = window.centralWidget()
        print("PAGE", text, window.windowTitle(), flush=True)
        view.page().runJavaScript("location.href = 'https://example.com/a'")
        QTimer.singleShot(1500, lambda: end(window))
    def end(window):
        window.close()
        print("STILL OPEN", window.isVisible(), state["asked"], went, window.centralWidget().url().host(), flush=True)
        state["busy"] = False
        window.close()
    start = QApplication.exec
    QApplication.exec = lambda *_: (QTimer.singleShot(5000, look), start())[1]
    return real(parts, url, a, server)
w.run = run
code = m.main(["--port", "0"])
print("ENDED", code, flush=True)
"""
        env = {"QT_QPA_PLATFORM": "offscreen", **os.environ, "MODSHUTTLE_HOME": str(self.top / "h4")}
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, check=False)
        if r.returncode == 77:
            self.skipTest("PySide6 is not installed")
        self.assertRegex(r.stdout, r"PAGE [1-9]\d*\|.*ModShuttle", r.stderr)
        self.assertIn("STILL OPEN True 1 ['https://example.com/a'] localhost", r.stdout, r.stderr)
        self.assertIn("ENDED 0", r.stdout, r.stderr)

    def test_it_does_not_stop_while_it_works(self):
        from modshuttle import window
        app, server = mock.Mock(seen=1.0, pages=0), mock.Mock()
        app.busy.side_effect = [True, True, False]
        window.stop_when_closed(app, server, grace=0, step=0)
        self.assertEqual((app.busy.call_count, server.shutdown.call_count), (3, 1))

    def test_a_second_start_shows_the_first(self):
        from modshuttle import __main__ as m, window
        self.start()
        port = self.port
        with mock.patch.object(window, "show") as show, mock.patch.object(window, "qt", return_value=None), mock.patch("builtins.print"):
            self.assertEqual(m.main(["--port", str(port)]), 0)
        show.assert_called_once_with(f"http://localhost:{port}/")

    def test_the_build_scripts_install_what_the_project_needs(self):
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        needs = [x for line in re.findall(r"(?m)^(?:dependencies|window) = \[(.*)\]", project) for x in re.findall(r'"([^"]+)"', line)]
        self.assertEqual(len(needs), 3)
        for script in ("build-linux.sh", "build-windows.bat"):
            text = (ROOT / script).read_text(encoding="utf-8")
            for need in needs:
                self.assertIn(f'"{need}"', text, script)

    def test_photos_carry_no_place_or_time(self):
        for f in (ROOT / "docs" / "pictures").iterdir():
            for mark in (b"Exif", b"eXIf"):
                self.assertNotIn(mark, f.read_bytes(), f.name)


if __name__ == "__main__":
    unittest.main()
