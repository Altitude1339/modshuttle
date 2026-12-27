"""Start the page and show it in its own window."""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--convert"]:  # this program, started by itself for one conversion: see unreal_assets.run
        from .unreal_assets import main as convert
        return convert(argv[1:])
    from . import __version__, window
    from .server import PORT, serve
    ap = argparse.ArgumentParser(prog="modshuttle", description="PC mods on your own PS4 and PS5, from one window.")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--lan", action="store_true", help="let phones and other computers at home open the page, with a key")
    ap.add_argument("--no-browser", action="store_true", help="don't open the page by itself")
    ap.add_argument("--browser", action="store_true", help="use a normal browser tab, not a window of its own")
    ap.add_argument("--version", action="version", version=__version__)
    readable = window.console()
    args = ap.parse_args(argv)
    try:
        server, url, key = serve(args.port, args.lan)
    except OSError as e:
        if window.already_running(args.port):
            print("ModShuttle is already running.")
            if not args.no_browser and not args.browser and window.qt():
                window.tell("ModShuttle is already running. Look for its window.")
            elif not args.no_browser:
                window.show(f"http://localhost:{args.port}/")
            return 0
        text = f"Can't start on port {args.port}: {e}."
        print(text)
        if not readable:
            window.tell(text)
        return 2
    print(f"ModShuttle {__version__}: {url}")
    if key:
        print(f"On another device: http://{address()}:{args.port}/?key={key}")
        print("Whoever has that address can change mods and settings. Don't share it.")
    own, parts = False, None if args.browser or args.no_browser or args.lan else window.qt()
    if parts:
        return window.run(parts, url, server.app, server)
    if args.browser:  # the port is open already, so the page waits for serve_forever()
        webbrowser.open(url)
    elif not args.no_browser:
        own = window.show(url)
    if (own or not readable) and not args.lan and not args.no_browser:
        threading.Thread(target=window.stop_when_closed, args=(server.app, server), daemon=True).start()
        print("Close its window to stop.", flush=True)
    else:
        print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


def address():
    """This machine's own address at home. Nothing is sent: a UDP socket only picks the way out."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return os.environ.get("HOSTNAME") or "this-computer"


if __name__ == "__main__":
    sys.exit(main())
