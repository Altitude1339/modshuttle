"""Unpacking downloads safely, names that every console accepts, and the FTP connection."""
from __future__ import annotations

import ftplib
import os
import re
import shutil
import subprocess
import unicodedata
import zipfile

ARCHIVE_EXT = (".zip", ".rar", ".7z")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows: no black window for every helper program


class Refused(Exception):
    pass


def tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.findall(r"[a-z0-9]+", t)


def fat_safe(name: str) -> str:
    """ASCII only (é→e): ftpd + the SD's FAT/exFAT + SimpleModManager's font all cope."""
    name = unicodedata.normalize("NFKD", name)
    name = "".join(c for c in name if not unicodedata.combining(c)).encode("ascii", "ignore").decode()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    return name[:80] or "Mod"


def mod_name(archive: str) -> str:
    stem = os.path.splitext(os.path.basename(archive))[0]
    cut = re.sub(r"[-_ ]\d[\d-]*$", "", stem)  # GameBanana "-5-1-9-6-1672363873"
    return fat_safe(cut or stem)


def _check_member(name: str):
    p = name.replace("\\", "/")
    if p.startswith("/") or re.match(r"^[a-zA-Z]:", p) or ".." in p.split("/"):
        raise Refused(f"unsafe path inside archive: {name}")


def unpackers(rar):
    """The programs that may open this, best first → [(path, arguments before the archive, how the folder is given)]."""
    seven = [shutil.which(n) for n in ("7zz", "7z")]
    for base in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"))):
        seven.append(os.path.join(base, "7-Zip", "7z.exe"))
    out = [(shutil.which("unrar"), ["x", "-y"], "unrar")] if rar else []  # Debian's 7z can't read every .rar
    out += [(p, ["x", "-y"], "7z") for p in seven]
    out += [(shutil.which("bsdtar"), ["-xf"], "tar")]
    if os.name == "nt":  # Windows 11 brings a tar that reads .7z and .rar
        out += [(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe"), ["-xf"], "tar")]
    return [x for x in out if x[0] and os.path.isfile(x[0])]


def run_unpacker(archive, dest):
    tools, why = unpackers(archive.lower().endswith(".rar")), ""
    if not tools:
        raise Refused("no program here can open .rar and .7z. Install 7-Zip, or repack the mod as a .zip")
    for tool, args, kind in tools:
        end = {"unrar": [archive, dest + os.sep], "7z": ["-o" + dest, archive], "tar": [archive, "-C", dest]}[kind]
        r = subprocess.run([tool, *args, *end], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           text=True, errors="replace", creationflags=NO_WINDOW)
        if r.returncode == 0:
            return
        why = why or r.stderr.strip()[:200]
        for name in os.listdir(dest):  # what a failed try left behind; dest is always our own temporary folder
            path = os.path.join(dest, name)
            shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)
    raise Refused(f"can't unpack this archive: {why or 'unknown reason'}")


def extract(archive: str, dest: str):
    if archive.lower().endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                _check_member(info.filename)
            for info in z.infolist():
                if info.is_dir():
                    continue
                target = os.path.join(dest, *info.filename.replace("\\", "/").split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
    else:
        run_unpacker(archive, dest)
    real = os.path.realpath(dest)
    for dirpath, dirnames, filenames in os.walk(dest):
        for n in dirnames + filenames:
            p = os.path.join(dirpath, n)
            if os.path.islink(p) or not os.path.realpath(p).startswith(real + os.sep):
                raise Refused(f"link or escaping path inside archive: {n}")


def list_files(root: str) -> list[str]:
    out = []
    for dirpath, _, filenames in os.walk(root):
        for n in filenames:
            out.append(os.path.relpath(os.path.join(dirpath, n), root).replace(os.sep, "/"))
    return sorted(out)


def connect_ftp(hosts, port, user, password, timeout=5):
    last = None
    for h in hosts:
        try:
            ftp = ftplib.FTP(timeout=timeout)
            ftp.connect(h, port)
            ftp.login(user, password)
            ftp.voidcmd("TYPE I")
            return h, ftp
        except (OSError, ftplib.Error) as e:
            last = f"{h}:{port} → {e}"
            print(f"   no answer from {last}")
    raise ConnectionError(last)
