"""RE Engine: turn a PC mod into a PS4 mod, or say in plain words why not.

No PS4 work here, only files.

What converts: RE Engine mods that are loose files under natives/stm/ or natives/x64/.
The PS4 game asks for the same names under natives/ps4/, so each version in the archive
becomes one re_chunk_000.pak.patch_NNN.pak holding the files under their PS4 name hashes.
Checked 2026-12-23 on CUSA34119: a PC and a PS4 model have the same structure and
vertex layout, and a converted mod with models and pictures shows correctly on the PS4.

Loose files already under natives/ps4/ are only packed.

Pictures (.tex) are converted too: convert_tex() puts the pixel blocks in the PS4's order.

A packed PC .pak is opened first (open_pak): it holds only name hashes, so the names come from
names-<title ID>.txt.gz (a list of the game's files, not included; see docs/how-it-works.md) and from paths inside the mod's files.

What does not: uncompressed or odd-sized pictures, scripts, Windows programs, other engines' packed files. diagnose()
names the reason. A mod is refused as a whole: a model without its texture looks broken.
"""
from __future__ import annotations

import functools
import gzip
import os
import re
import struct
import zlib
from collections import Counter

# File versions the PS4 game itself uses (read from CUSA34119 16.01's own index). A mod with
# another number was made for an older or newer version of the game and would crash or be ignored.
RISE = {
    "chain": "48", "clip": "43", "efx": "2818730", "fbxskel": "4", "fsmv2": "41", "gui": "430033",
    "jcns": "21", "jmap": "19", "mcol": "13020", "mdf2": "23", "mesh": "2109148288", "mmtr": "220427553",
    "mot": "495", "motbank": "3", "motfsm2": "43", "motlist": "528", "msg": "539100710", "pfb": "17",
    "rcol": "20", "rtex": "5", "scn": "20", "ucurve": "43", "user": "2", "uvar": "3", "uvs": "7",
    "wcc": "2", "wel": "11"}
# title ID → (first free patch number, file versions). Other games: the number is asked from the PS4.
GAMES = {"CUSA34119": (11, RISE)}
# title ID → (PC picture version, PS4 picture version)
TEX = {"CUSA34119": ("28", "143221028")}
NATIVE = re.compile(r"^(.*?)(?:^|/)natives/(stm|x64|ps4)/(.+)$", re.I)
IGNORE = (".txt", ".md", ".ini", ".url", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".html")
MAX_UNPACKED = 4 << 30
NAMES = "."  # folder with the lists of file names; the page sets it
UNPACKED = ".unpacked"
PACKED = "is one packed .pak, and such a file doesn't say which files of the game it replaces. " \
         "Click it to get the list of names, or look for a version with loose files"
# The lists are made and kept by the REE.PAK.Tool project. They are not ours to hand out, so each user gets them there.
LISTS = "https://raw.githubusercontent.com/Ekey/REE.PAK.Tool/main/Projects/{}_Release.list"
# (part of the game's name on the PS4, a title ID we are sure of, the PC game's list)
LIST_FOR = (
    (r"monster hunter rise", "CUSA34119", "MHR_STM"), (r"devil may cry 5", "CUSA08161", "DMC5_STM"),
    (r"(resident evil|biohazard re:?) ?2\b", "CUSA09171", "RE2_STM"), (r"(resident evil|biohazard re:?) ?3\b", "CUSA14123", "RE3_STM"),
    (r"(resident evil|biohazard re:?) ?4\b", "CUSA33388", "RE4_STM"), (r"(resident evil|biohazard) ?7\b", "CUSA03842", "RE7_STM"),
    (r"(resident evil|biohazard) village", None, "RE8_STM"), (r"street fighter 6", "CUSA31498", "SF6_STM"),
    (r"apollo justice", "CUSA37737", "AJ_AAT_STM"), (r"ghost trick", "CUSA34041", "GTPD_STM"),
    (r"ghosts .n goblins resurrection", "CUSA24159", "GGR_STM"))
PATHS = re.compile(rb"(?:[\w\-./@ ]\x00){6,200}")


class CannotConvert(Exception):
    pass


class NeedList(CannotConvert):
    """Not a "no": a list of the game's file names is needed first (save_names)."""


class AskPs4(CannotConvert):
    """Not a "no": the game's patch count is needed first."""


class Choose(CannotConvert):
    """Not a "no": the archive holds several versions; the owner picks. versions = [{id, label, about}]."""

    def __init__(self, labels):
        super().__init__(f"Holds {len(labels)} versions. Open it and tick the ones you want")
        self.versions = [{"id": k, "label": label, "about": info.get("about", "")[:160]}
                         for k, (label, info) in labels.items()]


# (what a file path looks like, why that cannot work on the PS4). First hit wins.
REASONS = (
    (r"(^|/)(reframework|autorun)/|(?<!scripts/main)\.lua$|(^|/)dinput8\.dll$",
     "needs REFramework, a Windows program that hooks into the PC game. It does not exist for the PS4"),
    (r"(^|/)ue4ss|(^|/)scripts/main\.lua$|(^|/)(xinput1_3|dsound)\.dll$",
     "needs UE4SS, a Windows program that hooks into the PC game. It does not exist for the PS4"),
    (r"(^|/)bepinex/|(^|/)melonloader/|(^|/)(winhttp|doorstop_config)\.",
     "needs a Unity mod loader (BepInEx / MelonLoader), which only runs on a PC"),
    (r"(^|/)reshade|\.fx$|\.addon(64)?$|(^|/)(dxgi|d3d1[12]|d3d9)\.dll$",
     "is a graphics add-on for Windows (ReShade / DirectX). The PS4 can't load it"),
    (r"\.(exe|msi|bat|cmd|ps1|asi|dll|jar)$", "contains a Windows program. The PS4 can't run it"),
    (r"\.(ct|1337)$", "is a PC cheat table. For cheats use GoldHEN's own Cheat Manager"),
    (r"\.(ucas|utoc)$|(^|/)~?mods/[^/]+\.pak$|_p\.pak$",
     "is an Unreal mod I can't open. If it brings models or pictures, only its author can make them for the PS4"),
    (r"\.(esp|esm|esl|bsa|ba2)$", "is a Bethesda plugin for the PC. Its models and pictures are in PC format"),
    (r"\.(assets|unity3d|bundle|ress)$", "is a Unity mod built for the PC. It must be rebuilt for the PS4 by its author"),
    (r"\.(xdelta3?|bps|ips|ppf)$", "is a patch for one exact PC file, which the PS4 does not have"),
    (r"(^|/)(sdimpt|sce_sys|savedata)|\.sav$|(^|/)win64_save/", "is a save file, not a mod"),
    (r"\.dds$", "has PC pictures (.dds). The PS4 stores pictures differently and I can't convert them yet"),
)


def diagnose(files):
    """→ why these files can't work on the PS4, or None when no known reason fits."""
    for pattern, why in REASONS:
        if any(re.search(pattern, f, re.I) for f in files):
            return why
    if any(f.lower().endswith(".pak") for f in files):
        return PACKED
    return None


def is_native(files):
    return any(NATIVE.match(f) for f in files)


def murmur(text):
    """RE Engine's name hash: murmur3-32 over UTF-16, seed ffffffff."""
    data, mask = text.encode("utf-16-le"), 0xFFFFFFFF
    h, whole = mask, len(data) // 4 * 4
    for i in range(0, len(data), 4):
        k = int.from_bytes(data[i:i + 4], "little") * 0xCC9E2D51 & mask
        h ^= ((k << 15 | k >> 17) & mask) * 0x1B873593 & mask
        if i < whole:
            h = ((h << 13 | h >> 19) & mask) * 5 + 0xE6546B64 & mask
    h ^= len(data)
    h = (h ^ h >> 16) * 0x85EBCA6B & mask
    h = (h ^ h >> 13) * 0xC2B2AE35 & mask
    return h ^ h >> 16


def name_hash(path):
    return murmur(path.upper()) << 32 | murmur(path.lower())


MANIFEST = name_hash("__MANIFEST/MANIFEST.TXT")  # a packer's note, not a game file


def ps4_name(rel):
    """PC path below natives/stm/ → full PS4 name (…/a.gui.430033.stm → …/a.gui.430033.ps4)."""
    return "natives/ps4/" + re.sub(r"\.(stm|x64)$", ".ps4", rel, flags=re.I)


def tile_order():
    """Where block 0…63 of a PS4 tile sits: x and y take turns, lowest bit first (Morton order)."""
    return [(sum((k >> 2 * i & 1) << i for i in range(3)), sum((k >> 2 * i + 1 & 1) << i for i in range(3)))
            for k in range(64)]


def known_layout(w, h, mips):
    """Is there only one way the PS4 can have padded this picture?

    Every size is padded to whole tiles. For sides that are no power of two, the smaller sizes may
    be rounded up to a power of two first; not seen in the game's files, so not guessed. 1024×1008
    is fine: both ways give the same.
    """
    def tiles(side, level):
        return ((max(1, side >> level) + 3) // 4 + 7) // 8

    return all(tiles(side, level) == tiles(1 << (side - 1).bit_length(), level) for side in (w, h) for level in range(1, mips))


def convert_tex(data, pc, ps4):
    """PC .tex → PS4 .tex. Same header and compression; the PS4 keeps blocks in tiles of 8×8.

    Read from the game's own pictures: tile mode 13, every size padded to whole tiles, while the
    pitch and size fields keep the unpadded numbers.
    """
    if len(data) < 56 or data[:4] != b"TEX\0" or struct.unpack_from("<I", data, 4)[0] != int(pc):
        raise CannotConvert("has a damaged picture (.tex), or one from another version of the game")
    w, h, depth, images, mips, fmt = struct.unpack_from("<HHHBBI", data, 8)
    mips >>= 4
    if not (70 <= fmt <= 84 or 94 <= fmt <= 99):
        raise CannotConvert(f"has a picture (.tex) in a pixel format I can't convert (number {fmt})")
    if depth != 1 or images != 1 or not mips or not w or not h or not known_layout(w, h, mips):
        raise CannotConvert(f"has a picture (.tex) with a shape I can't convert ({w}×{h}, {images} image(s), depth {depth})")
    block = 8 if fmt in (70, 71, 72, 79, 80, 81) else 16
    head, body, pos, order = bytearray(data[:40]), [], 40 + 16 * mips, tile_order()
    struct.pack_into("<I", head, 4, int(ps4))
    struct.pack_into("<I", head, 20, 13)
    for level in range(mips):
        try:
            start, pitch, size = struct.unpack_from("<QII", data, 40 + 16 * level)
        except struct.error:
            raise CannotConvert("has a damaged picture (.tex)") from None
        wide, high = (max(1, (max(1, side >> level) + 3) // 4) for side in (w, h))
        if pitch < wide * block or start + pitch * (high - 1) + wide * block > len(data):
            raise CannotConvert("has a damaged picture (.tex)")
        out = []
        for top in range(0, high, 8):
            for left in range(0, wide, 8):
                for x, y in order:
                    at = start + (top + y) * pitch + (left + x) * block
                    out.append(data[at:at + block] if top + y < high and left + x < wide else bytes(block))
        tiled = b"".join(out)
        head += struct.pack("<QII", pos, wide * block, wide * high * block)
        body.append(tiled)
        pos += len(tiled)
    return bytes(head) + b"".join(body)


def build_pak(entries):
    """[(PS4 name, bytes)] → an unencrypted KPKA 4.0 archive, the format of the game's own patches."""
    blobs = {}
    for name, data in entries:
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        small = c.compress(data) + c.flush()
        packed = len(small) < len(data)
        blobs[name_hash(name)] = (small if packed else data, len(data), int(packed),
                                  zlib.crc32(data) << 32 | zlib.adler32(data))
    pos, table, body = 16 + 48 * len(blobs), [], []
    for h, (blob, size, kind, check) in sorted(blobs.items()):
        table.append(struct.pack("<6Q", h, pos, len(blob), size, kind, check))
        body.append(blob)
        pos += len(blob)
    return b"KPKA" + struct.pack("<II", 4, len(blobs)) + bytes.fromhex("c582b751") + b"".join(table) + b"".join(body)


@functools.lru_cache(maxsize=2)
def pc_names(tid):
    """→ {lower half of the PC name hash: [paths below natives/stm/]} for a game whose names we know, else {}.

    Each line of the list: hash of the name, hash of the name + .stm (8 hex digits each), the name.
    """
    out = {}
    try:
        with gzip.open(os.path.join(NAMES, f"names-{tid}.txt.gz"), "rt",
                       encoding="utf-8") as fh:
            root = "stm"
            for line in fh:
                if line.startswith("root "):
                    root = line[5:].strip()
                    continue
                name = line[17:].rstrip()
                out.setdefault(int(line[:8], 16), []).append(name)
                out.setdefault(int(line[8:16], 16), []).append(f"{name}.{root}")
    except OSError:
        pass
    return out


def pc_name(h, tid):
    root = pc_root(tid)
    return next((n for n in pc_names(tid).get(h & 0xFFFFFFFF, ()) if name_hash(f"natives/{root}/{n}") == h), None)


@functools.lru_cache(maxsize=2)
def pc_root(tid):
    """Older PC games keep their files under natives/x64/, later ones under natives/stm/."""
    try:
        with gzip.open(os.path.join(NAMES, f"names-{tid}.txt.gz"), "rt", encoding="utf-8") as fh:
            return "x64" if fh.readline().strip() == "root x64" else "stm"
    except OSError:
        return "stm"


def list_url(tid, *titles):
    """→ where the list for this game is, or None."""
    plain = [re.sub(r"[™®]", "", t).lower() for t in titles if t]
    for name, known, tag in LIST_FOR:
        if tid == known or any(re.search(name, t) for t in plain):
            return LISTS.format(tag)
    return None


def save_names(tid, text):
    """A list of full PC paths, one per line → names-<title ID>.txt.gz in the form pc_names() reads. → how many."""
    found = re.findall(r"^natives/(stm|x64)/([^\r\n]{3,300}?)[ \r]*$", text, re.M | re.I)
    if len(found) < 100:
        raise CannotConvert("list of names is empty or in a form I don't know")
    root = Counter(r.lower() for r, _ in found).most_common(1)[0][0]
    names = sorted({n for r, n in found if r.lower() == root and ".." not in n.split("/")})
    path = os.path.join(NAMES, f"names-{tid}.txt.gz")
    os.makedirs(NAMES, exist_ok=True)
    with gzip.open(path + ".new", "wt", encoding="utf-8", compresslevel=6) as fh:
        if root != "stm":
            fh.write(f"root {root}\n")
        for n in names:
            full = f"natives/{root}/{n}".lower()
            fh.write(f"{murmur(full):08x}{murmur(full + '.' + root):08x} {n}\n")
    os.replace(path + ".new", path)
    pc_names.cache_clear()
    pc_root.cache_clear()
    list_versions.cache_clear()
    return len(names)


@functools.lru_cache(maxsize=2)
def list_versions(tid):
    """→ {file type: its version in the PC game}, read from the list, for a game not in GAMES."""
    count = {}
    for names in pc_names(tid).values():
        for n in names:
            parts = n.rsplit("/", 1)[-1].lower().split(".")
            if len(parts) > 2 and parts[2].isdigit():
                count.setdefault(parts[1], Counter())[parts[2]] += 1
    return {ext: c.most_common(1)[0][0] for ext, c in count.items()}


def unzstd(data, size):
    try:
        import zstandard
    except ImportError:
        raise CannotConvert("needs the unpacker 'zstandard', which is not installed here") from None
    try:
        return zstandard.ZstdDecompressor().decompress(data, max_output_size=size)
    except zstandard.ZstdError:
        return b""


def read_pak(path):
    """Unencrypted KPKA 4.x → [(name hash, bytes)]."""
    total = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(16)
        if len(head) < 16 or head[:4] != b"KPKA":
            raise CannotConvert("is a packed .pak of another kind than this game uses")
        major, _, flags, count = struct.unpack_from("<BBhI", head, 4)
        if major != 4 or flags or 16 + 48 * count > total:
            raise CannotConvert("is a packed .pak that is locked, cut off or from another game")
        table, out, room = fh.read(48 * count), [], MAX_UNPACKED
        for i in range(count):
            h, pos, packed, size, attr, _ = struct.unpack_from("<6Q", table, 48 * i)
            room -= size
            if room < 0 or pos + packed > total:
                raise CannotConvert("is a packed .pak that is damaged or far too big")
            fh.seek(pos)
            data = fh.read(packed)
            try:
                if attr & 15 == 1:
                    data = zlib.decompressobj(-15).decompress(data, size + 1)
                elif attr & 15 == 2:
                    data = unzstd(data, size)
            except zlib.error:
                data = b""
            if len(data) != size:
                raise CannotConvert("is a packed .pak with a damaged file inside")
            out.append((h, data))
    return out


def names_inside(blobs, versions, tex, root="stm"):
    """New files (say, an extra picture) are in no list, but the mod's own materials name them."""
    out = {}
    versions = {**versions, **({"tex": tex[0]} if tex else {})}
    for data in blobs:
        for raw in PATHS.findall(data):
            path = raw.decode("utf-16-le").lstrip("@")
            ext = path.rsplit(".", 1)[-1].lower()
            if ext in versions and ".." not in path and not path.startswith("/"):
                for where in ("", "streaming/"):
                    for end in ("", "." + root):
                        rel = f"{where}{path}.{versions[ext]}{end}"
                        out[name_hash(f"natives/{root}/{rel}")] = rel
    return out


def open_pak(path, dest, tid):
    """Packed PC .pak → loose files in dest/natives/stm/ (or x64), so the rest works as for any other mod.

    → how many files have no known name. A few are left out: when the mod's own files don't name
    a new picture, nothing in the mod uses it (seen in Fox Ears: 4 leftovers).
    """
    versions, tex, root = GAMES[tid][1] if tid in GAMES else list_versions(tid), TEX.get(tid), pc_root(tid)
    entries = read_pak(path)
    known = {h: pc_name(h, tid) for h, _ in entries}
    if not all(known.values()):
        extra = names_inside([d for _, d in entries], versions, tex, root)
        known = {h: n or extra.get(h) for h, n in known.items()}
    lost = 0
    for h, data in entries:
        if h == MANIFEST:
            continue
        if not known[h]:
            lost += 1
            continue
        target = os.path.join(dest, "natives", root, *known[h].split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(data)
    if lost * 2 > len(entries) or lost == len(entries):
        raise CannotConvert(f"is a packed .pak and I can't find the names of {lost} of its {len(entries)} files. "
                            "Look for a version with loose files")
    return lost


def is_engine_pak(path):
    with open(path, "rb") as fh:
        return fh.read(4) == b"KPKA"


def is_pc_pak(path):
    """A PC pak may carry the same file name as a PS4 one. PC pictures inside give it away."""
    try:
        return any(d[:8] == b"TEX\0" + struct.pack("<I", int(pc)) for _, d in read_pak(path) for pc, _ in TEX.values())
    except (CannotConvert, OSError):
        return False


def modinfo(root, prefix):
    """The mod's own modinfo.ini (Fluffy Mod Manager) → {name, version, about, picture path}."""
    folder = os.path.join(root, prefix)
    try:
        with open(os.path.join(folder, "modinfo.ini"), encoding="utf-8-sig", errors="replace") as fh:
            raw = dict(line.strip().split("=", 1) for line in fh if "=" in line)
    except OSError:
        return {}
    raw = {k.strip().lower(): v.strip() for k, v in raw.items()}
    out = {"name": raw.get("name", ""), "version": raw.get("version", "").lstrip("vV"),
           "about": raw.get("description", "").replace("\\n", " ")}
    shot = os.path.basename(raw.get("screenshot", "").replace("\\", "/"))
    if shot and os.path.isfile(os.path.join(folder, shot)):
        out["picture"] = os.path.join(folder, shot)
    return out


def check(rels, versions, tex=None):
    """Raise when these files (paths below natives/stm/) can't work on the PS4."""
    pictures = [r for r in rels if re.search(r"\.tex\.\d+", r, re.I)]
    if pictures and not tex:
        n = len(pictures)
        raise CannotConvert(f"brings {n} new picture{'s' if n > 1 else ''} (.tex) in PC format, which I can't convert for this game yet. "
                            "Look for a version without textures")
    versions = {**versions, "tex": tex[0]} if tex else versions
    old = []
    for r in rels:
        parts = os.path.basename(r).lower().split(".")
        if len(parts) > 2 and parts[1] in versions and parts[2] != versions[parts[1]]:
            old.append(f".{parts[1]} is version {parts[2]}, your game needs {versions[parts[1]]}")
    if old:
        raise CannotConvert("was made for another version of the game: " + old[0])


def versions_in(root, prefixes):
    """→ {prefix: (label, modinfo)}. Every label is different: it becomes the mod's name in the library."""
    out = {}
    for prefix in sorted(prefixes):
        info, base = modinfo(root, prefix), prefix
        if prefix.endswith(UNPACKED):
            base = prefix[:-len(UNPACKED)]
            info = modinfo(root, base) or modinfo(root, os.path.dirname(prefix))
        folder = os.path.basename(base)
        out[prefix] = [info.get("name") or folder, folder, base.replace("/", " - "), info]
    for full in (False, True):
        seen = {}
        for v in out.values():
            seen.setdefault(v[0].lower(), []).append(v)
        for same in seen.values():
            if len(same) > 1:
                for v in same:
                    v[0] = v[2] if full else f"{v[0]} - {v[1]}"
    return {k: (v[0], v[3]) for k, v in out.items()}


def convert(root, files, tid, number=None, anyway=False, only=None):
    """Unpacked PC mod → [{label, pak name, pak bytes, files, info}], one per version in the archive.

    number = the game's first free patch number, for a game not in GAMES.
    anyway = convert the game files even when the archive also holds things the PS4 can't run
    (a Windows program, REFramework scripts). Only files under natives/ ever reach the pak.
    only = ids of the versions to convert, from Choose.versions. Without it two or more raise Choose.
    """
    groups, packs, lost, unnamed = {}, {}, [], {}
    if pc_names(tid):
        packs = {os.path.splitext(f)[0] + UNPACKED: f for f in files if f.lower().endswith(".pak")}
    files = [f for f in files if f not in packs.values()]
    for f in files:
        m = NATIVE.match(f)
        if m:
            groups.setdefault(m[1].strip("/"), []).append((m[3], f, m[2].lower() != "ps4"))
    if not groups and not packs:
        if diagnose(files) == PACKED and any(is_engine_pak(os.path.join(root, f)) for f in files if f.lower().endswith(".pak")):
            raise NeedList(PACKED)
        raise CannotConvert(diagnose(files) or "is not a kind of mod I know. Its files don't say which game folder they belong in")
    loose = [f for f in files if not NATIVE.match(f) and not f.lower().endswith(IGNORE)]
    why = diagnose(files if any(re.search(REASONS[0][0], f, re.I) for f in files) else loose)
    if why and not anyway:
        raise CannotConvert(why)
    labels = versions_in(root, [*groups, *packs])
    if only is None and len(labels) > 1:
        raise Choose(labels)
    if only is not None:
        labels = {k: v for k, v in labels.items() if k in only}
        if not labels:
            raise CannotConvert("does not hold that version any more; refresh the page")
    number, versions = GAMES.get(tid, (number, {}))
    if not number:
        raise AskPs4("for this game I must first ask the PS4 how many patches it has: start the game, "
                     "turn on the FTP Server and press Convert again")
    for here in sorted(packs.keys() & labels.keys()):
        try:
            unnamed[here] = open_pak(os.path.join(root, packs[here]), os.path.join(root, here), tid)
        except CannotConvert as e:
            lost.append(str(e))
            continue
        base = os.path.join(root, here, "natives", pc_root(tid))
        for folder, _, names in os.walk(base):
            for n in names:
                full = os.path.join(folder, n)
                groups.setdefault(here, []).append((os.path.relpath(full, base).replace(os.sep, "/"),
                                                    os.path.relpath(full, root), True))
    out, reasons, tex = [], lost, TEX.get(tid)
    for prefix, (label, info) in labels.items():
        members = groups.get(prefix)
        if not members:
            continue
        try:
            check([rel for rel, _, pc in members if pc], versions, tex)
            entries = []
            for rel, f, pc in members:
                with open(os.path.join(root, f), "rb") as fh:
                    data = fh.read()
                if pc and tex and re.search(r"\.tex\.\d+", rel, re.I):
                    data = convert_tex(data, *tex)
                    rel = re.sub(r"(\.tex\.)\d+", r"\g<1>" + tex[1], rel, flags=re.I)
                entries.append((ps4_name(rel), data))
        except CannotConvert as e:
            reasons.append(str(e))
            continue
        out.append({"id": prefix, "label": label, "files": len(entries), "info": info, "missing": unnamed.get(prefix, 0),
                    "left": bool(why), "name": f"re_chunk_000.pak.patch_{number:03d}.pak", "pak": build_pak(entries)})
    if not out:
        raise CannotConvert(reasons[0] if reasons else "is empty")
    return out, reasons
