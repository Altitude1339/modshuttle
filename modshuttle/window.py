"""ModShuttle in a window of its own.

The packed app brings its own browser engine (Qt WebEngine), like many desktop apps do. Without it: Edge or Chrome
without tabs and address bar, and without those a normal browser tab.
"""
from __future__ import annotations

import ctypes
import http.client
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser

from . import config

GRACE = 15  # seconds without any open page before the program stops; a reload takes one or two
LINUX = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "microsoft-edge-stable",
         "brave-browser", "vivaldi")
WINDOWS = (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
           r"BraveSoftware\Brave-Browser\Application\brave.exe")


def qt():
    """→ the parts of Qt we use, or None when this computer can't show them."""
    try:
        from PySide6 import QtCore, QtGui, QtWebEngineCore, QtWebEngineWidgets, QtWidgets
    except ImportError:
        return None
    if sys.platform.startswith("linux"):
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
            return None
        try:
            ctypes.CDLL("libxcb-cursor.so.0")  # without it Qt ends the whole program
        except OSError:
            return None
    return QtCore, QtGui, QtWebEngineCore, QtWebEngineWidgets, QtWidgets


def outside_env():
    """The environment for other programs: the packed app's own libraries are not for them."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and os.name != "nt":
        env.pop("LD_LIBRARY_PATH", None)
        if env.get("LD_LIBRARY_PATH_ORIG"):
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
    return env


def elsewhere(url):
    """Another site: in the normal browser, not in our window."""
    if sys.platform.startswith("linux") and shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", url], env=outside_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)


def no_sandbox_here():
    """Ubuntu 24.04 and its relatives forbid the engine's sandbox to unknown programs; then it would not start at all.
    The window only ever loads our own page: every other address goes to the normal browser."""
    try:
        with open("/proc/sys/kernel/apparmor_restrict_unprivileged_userns", encoding="ascii") as fh:
            return fh.read().strip() == "1"
    except OSError:
        return False


def run(parts, url, app, server):
    """The page in our own window, the server beside it. Returns when the window is closed."""
    core, gui, engine, view_, widgets = parts
    if no_sandbox_here():
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    home = core.QUrl(url)

    class Page(engine.QWebEnginePage):
        def acceptNavigationRequest(self, to, kind, main):  # noqa: N802
            if (to.host(), to.port()) == (home.host(), home.port()) or to.scheme() in ("about", "blob", "data"):
                return True
            if to.scheme() in ("http", "https"):
                elsewhere(to.toString())
            return False

        # The page's questions, without the engine's "Javascript - http://localhost" as their title.
        def javaScriptConfirm(self, _from, text):  # noqa: N802
            yes = widgets.QMessageBox.StandardButton
            return widgets.QMessageBox.question(window, "ModShuttle", text, yes.Ok | yes.Cancel) == yes.Ok

        def javaScriptPrompt(self, _from, text, default):  # noqa: N802
            answer, ok = widgets.QInputDialog.getText(window, "ModShuttle", text, widgets.QLineEdit.EchoMode.Normal, default)
            return ok, answer

    class Window(widgets.QMainWindow):
        def closeEvent(self, event):  # noqa: N802
            yes = widgets.QMessageBox.StandardButton
            if app.busy() and widgets.QMessageBox.question(
                    self, "ModShuttle", "ModShuttle is still working. Stop it anyway?", yes.Yes | yes.No, yes.No) != yes.Yes:
                event.ignore()
            else:
                event.accept()

    def new_window(request):
        if request.requestedUrl().scheme() in ("http", "https"):
            elsewhere(request.requestedUrl().toString())

    program = widgets.QApplication(["ModShuttle"])
    program.setApplicationName("ModShuttle")
    program.setWindowIcon(gui.QIcon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "icon.png")))
    if sys.platform.startswith("linux") and not gui.QOpenGLContext().create():
        os.environ["QT_QUICK_BACKEND"] = "software"  # no graphics driver, as in some virtual machines: Qt would end the program
    profile = engine.QWebEngineProfile("modshuttle")
    profile.setPersistentStoragePath(os.path.join(config.HOME, "window"))
    profile.setCachePath(os.path.join(config.HOME, "window", "cache"))
    page, window, view = Page(profile), Window(), view_.QWebEngineView()
    page.newWindowRequested.connect(new_window)
    page.setBackgroundColor(gui.QColor("#35242c"))
    view.setPage(page)
    view.titleChanged.connect(lambda t: window.setWindowTitle(t if "ModShuttle" in t else f"{t} - ModShuttle"))
    window.setCentralWidget(view)
    window.resize(1320, 900)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    view.load(home)
    window.show()
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Qt never gives Python a turn to notice Ctrl+C
    try:
        return program.exec()
    finally:
        server.shutdown()
        view.setPage(None)  # the page must go before its profile
        page.deleteLater()
        program.sendPostedEvents(page, core.QEvent.Type.DeferredDelete)


def find():
    if os.name != "nt":
        return next(filter(None, map(shutil.which, LINUX)), None)
    roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    paths = (os.path.join(root, *tail.split("\\")) for tail in WINDOWS for root in roots if root)
    return next(filter(os.path.isfile, paths), None)


def show(url):
    """→ True when it has its own window, False for a normal browser tab."""
    program = find()
    if program:
        try:
            subprocess.Popen([program, "--app=" + url, "--user-data-dir=" + os.path.join(config.HOME, "window"), "--no-first-run",
                              "--no-default-browser-check", "--window-size=1320,900"], env=outside_env(),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass
    webbrowser.open(url)
    return False


def stop_when_closed(app, server, grace=None, step=1.0):
    """Runs beside the server: stops it when the last page is closed and nothing is being done."""
    grace = GRACE if grace is None else grace
    while True:
        time.sleep(step)
        if app.seen and not app.pages and not app.busy() and time.monotonic() - app.seen > grace:
            server.shutdown()
            return


def already_running(port):
    """Is it our own page that has this port? Then a second start only shows it."""
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        c.request("GET", "/")
        return b"<title>ModShuttle" in c.getresponse().read(4000)
    except (OSError, http.client.HTTPException):
        return False


def console():
    """The Windows app has no black window. Started from a command line it still writes there. → can anybody read it?"""
    if sys.stdout is not None:
        return True
    if os.name == "nt":
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
            return True
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    return False


def tell(text):
    """A message for somebody who can't see the command line."""
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, text, "ModShuttle", 0x30)
