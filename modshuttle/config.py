"""The settings, in one small file outside the mods folder."""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import tempfile
from urllib.parse import urlsplit

from .archive import Refused


def home():
    if os.environ.get("MODSHUTTLE_HOME"):
        return os.environ["MODSHUTTLE_HOME"]
    if os.name == "nt":
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ModShuttle")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/ModShuttle")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "modshuttle")


HOME = home()
STAGE = os.path.join(tempfile.gettempdir(), "modshuttle-stage")
DEFAULTS = {
    "mods": os.path.join(os.path.expanduser("~"), "ModShuttle"),  # PS4/ and PS5/ are made in it
    "ps4": "", "ps4_port": 2121,
    "ps5": "", "ps5_games": "", "engine": "http://127.0.0.1:19113",
    "stage": "", "stage_seen": "",  # only when ps5upload runs in a container: a shared folder, here and as ps5upload sees it
}


def file():
    return os.path.join(HOME, "settings.json")


def read():
    try:
        with open(file(), encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def load():
    saved = read()
    return {k: saved.get(k, v) for k, v in DEFAULTS.items()}


def write(data):
    os.makedirs(HOME, exist_ok=True)
    part = file() + ".tmp"
    # 0600 from the first byte: the key is in it
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(part, file())


def save(cfg):
    write({**read(), **cfg})


def key():
    """What another device must know to open the page; made once, so a bookmark keeps working."""
    saved = read()
    if not saved.get("key"):
        saved["key"] = secrets.token_urlsafe(12)
        write(saved)
    return saved["key"]


def check(new):
    """Settings from the page → settings that can be used, or Refused with the reason."""
    out = {**load(), **{k: str(new[k]).strip() for k in DEFAULTS if k in new}}
    for k, name in (("ps4", "PS4"), ("ps5", "PS5")):
        if out[k] and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]*", out[k]):
            raise Refused(f"the {name} address looks like 192.168.1.20, without http or a port")
    try:
        out["ps4_port"] = int(out["ps4_port"])
    except ValueError:
        out["ps4_port"] = 0
    if not 0 < out["ps4_port"] < 65536:
        raise Refused("the FTP port is a number; GoldHEN uses 2121")
    if not out["mods"] or not os.path.isabs(out["mods"]):
        raise Refused("give the whole path of the mods folder")
    for k, name in (("ps5_games", "PS5 games"), ("stage", "shared")):
        if out[k] and not (os.path.isabs(out[k]) and os.path.isdir(out[k])):
            raise Refused(f"the {name} folder does not exist: {out[k]}")
    url = urlsplit(out["engine"])
    if url.scheme not in ("http", "https") or not url.hostname or url.path.strip("/") or url.query:
        raise Refused("ps5upload's address looks like http://127.0.0.1:19113")
    out["engine"] = out["engine"].rstrip("/")
    return out
