"""unreal_assets.py: made-up PC containers, through the page and alone."""
import hashlib
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_server as web  # noqa: E402

TID = web.TID
OTHER = bytes(8)


def package(kind, body, header=500):
    """The parts of an Unreal package the converter reads: one export, its data at the end."""
    row, start = 64, 160
    head = bytearray(start)
    struct.pack_into("<I", head, 20, header)
    struct.pack_into("<4i", head, 44, row, row + 72, row + 72, start - row - 72)
    struct.pack_into("<QQ", head, row, header, len(body))
    head[row + 32:row + 40] = kind
    return bytes(head) + body


def texture(a, w, h, beside, tail=b"NONE\0\0\0\0", header=500, form=b"PF_DXT1\0"):
    """→ (package, .ubulk, [rows of blocks per size]). The first `beside` sizes go into the .ubulk."""
    front, bulk, plain = b"PROPS" * 3, b"", []
    body = front + bytes(8) + struct.pack("<4I", w, h, 1, len(form))[:16] + form
    levels = max(w, h).bit_length()
    body += struct.pack("<ii", 0, levels)
    for m in range(levels):
        x, y = max(1, w >> m), max(1, h >> m)
        n = ((x + 3) // 4) * ((y + 3) // 4)
        data = b"".join(struct.pack("<II", m + 1, i) for i in range(n))
        plain.append(data)
        flags = a.BESIDE if m < beside else a.INLINE
        body += struct.pack("<4Iq", 1, flags, len(data), len(data), len(bulk) if m < beside else len(body) + 24 + header)
        if m < beside:
            bulk += data
        else:
            body += data
        body += struct.pack("<3I", x, y, 1)
    body = bytearray(body)
    struct.pack_into("<Q", body, len(front), len(body) + header)
    return package(a.TEXTURE, bytes(body) + tail, header), bulk, plain


def container(files, number=b"SAMENUMB", mount="../../../Cat/Content/", flags=8):
    """[(path, kind, bytes)] → (utoc, ucas), packed with Zlib in 64 KB pieces. Packages and their .ubulk share an id."""
    def text(t):
        return struct.pack("<i", len(t) + 1) + t.encode() + b"\0"
    ids, chunks = [], []
    for path, kind, data in files:
        ids.append(hashlib.md5(os.path.splitext(path)[0].encode()).digest()[:8] + bytes(3) + bytes([kind]))
        chunks.append(data)
    packs = [(i[:8], len(d)) for i, d in zip(ids, chunks) if i[11] == 2]
    chunks.append(number + struct.pack("<3I", len(packs), 0, 8) + b"HASHALGO" + struct.pack("<I", len(packs)) + b"".join(i for i, _ in packs)
                  + struct.pack("<I", 32 * len(packs)) + b"".join(struct.pack("<Q", n) + bytes(24) for _, n in packs))
    ids.append(number + bytes(3) + b"\x0a")
    end, where, blocks, metas, cas, at = 0xFFFFFFFF, [], [], [], b"", 0
    for d in chunks:
        where.append(at.to_bytes(5, "big") + len(d).to_bytes(5, "big"))
        for i in range(0, len(d), 65536):
            z = zlib.compress(d[i:i + 65536])
            blocks.append(len(cas).to_bytes(5, "little") + len(z).to_bytes(3, "little") + len(d[i:i + 65536]).to_bytes(3, "little") + b"\1")
            cas, at = cas + z, at + 65536
        metas.append(hashlib.sha1(d).digest() + bytes(12) + b"\1")
    folder = text(mount) + struct.pack("<I4I", 1, end, end, end, 0) + struct.pack("<I", len(files)) + b"".join(
        struct.pack("<3I", i, i + 1 if i + 1 < len(files) else end, i) for i in range(len(files)))
    folder += struct.pack("<I", len(files)) + b"".join(text(p) for p, _, _ in files)
    head = bytearray(144)
    head[:16], head[16] = b"-==--==--==--==-", 3
    struct.pack_into("<9I", head, 20, 144, len(ids), len(blocks), 12, 1, 32, 65536, len(folder), 1)
    head[56:64], head[80] = number, flags | 1
    return bytes(head) + b"".join(ids) + b"".join(where) + b"".join(blocks) + b"Zlib".ljust(32, b"\0") + folder + b"".join(metas), cas


def pak(files, mount="../../../Cat/Mods/Hat/", block=64):
    """A .pak as Unreal 4.26 writes it. files: {"Folder/name": (contents, packed or not)}"""
    def word(t):
        return struct.pack("<i", len(t) + 1) + t.encode() + b"\0"
    data, packed, at = b"", b"", {}
    for name, (raw, small) in files.items():
        at[name], start = len(packed), len(data)
        parts = [zlib.compress(raw[i:i + block]) for i in range(0, len(raw), block)] if small else [raw]
        body = b"".join(parts)
        head = struct.pack("<QQQI", 0, len(body), len(raw), int(small)) + hashlib.sha1(body).digest()
        if small:
            head += struct.pack("<I", len(parts))
            p = len(head) + 16 * len(parts) + 5
            for x in parts:
                head += struct.pack("<2Q", p, p + len(x))
                p += len(x)
        data += head + struct.pack("<BI", 0, block if small else 0) + body
        flags = 7 << 29 | (1 << 23 | len(parts) << 6 | 63 if small else 0)
        packed += struct.pack("<I", flags) + (struct.pack("<I", block) if small else b"") + struct.pack("<2I", start, len(raw))
        if small:
            packed += struct.pack("<I", len(body)) + (b"".join(struct.pack("<I", len(x)) for x in parts) if len(parts) > 1 else b"")
    tree = {}
    for name in files:
        tree.setdefault(name.rpartition("/")[0] + "/", []).append(name)
    folders = struct.pack("<i", len(tree)) + b"".join(word(d) + struct.pack("<i", len(x)) + b"".join(
        word(n.rpartition("/")[2]) + struct.pack("<i", at[n]) for n in x) for d, x in tree.items())
    hashes = struct.pack("<i", len(files)) + b"".join(struct.pack("<Qi", 1000 + i, at[n]) for i, n in enumerate(files)) + bytes(4)
    index = word(mount) + struct.pack("<iQ", len(files), 77)
    p = len(data) + len(index) + 2 * 40 + 4 + len(packed) + 4
    for x in (hashes, folders):
        index += struct.pack("<I2Q", 1, p, len(x)) + hashlib.sha1(x).digest()
        p += len(x)
    index += struct.pack("<i", len(packed)) + packed + bytes(4)
    foot = bytes(17) + struct.pack("<2I2Q", 0x5A6F12E1, 11, len(data), len(index)) + hashlib.sha1(index).digest() + b"Zlib".ljust(160, b"\0")
    return data + index + hashes + folders + foot


class PakTests(unittest.TestCase):
    """The .pak of a mod that brings its own things: nothing in it may stay packed."""
    LIST = bytes(range(256)) * 2
    FILES = {"AssetRegistry.bin": (LIST, True), "Config/Engine.ini": (b"[Some]\r\nThing=1\r\n", False), "Config/More.ini": (b"x" * 40, True)}

    def setUp(self):
        self.a = web.load().assets

    def files(self, b):
        p = self.a.Pak(b)
        return [[p.read(*p.files[v]) for _, v in x] for x in p.spots], {how for _, _, how in p.files.values()}

    def test_contents_and_lists_stay_and_nothing_is_packed(self):
        old = pak(self.FILES)
        new = self.a.Pak(old).plain()
        real = [x for x, _ in self.FILES.values()]
        self.assertEqual(self.files(old), ([real, real], {0, 1}))
        self.assertEqual(self.files(new), ([real, real], {0}))
        self.assertIn(self.LIST, new)
        self.assertEqual(self.a.Pak(new).top, self.a.Pak(old).top)
        self.assertIsNone(self.a.Pak(new).plain())

    def test_damage_is_seen(self):
        good = pak(self.FILES)
        for at in (200, len(good) - 230, len(good) - 170, len(good) - 200):  # a file, a list, the check of the index, where it starts
            bad = bytearray(good)
            bad[at] ^= 1
            with self.assertRaises(self.a.No, msg=at):
                self.a.Pak(bytes(bad)).plain()
        for bad in (b"", b"pak", good[:-1], good[:100] + good[-221:]):
            with self.assertRaises(self.a.No):
                self.a.Pak(bad)

    def test_as_a_program(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = os.path.join(tmp, "a.pak"), os.path.join(tmp, "b.pak")
            for data, said in ((pak(self.FILES), True), (pak({"a": (b"1", False)}), False)):
                with open(old, "wb") as fh:
                    fh.write(data)
                self.assertEqual(self.a.run(old, new, pak=True), {"plain": said})
            with open(old, "wb") as fh:
                fh.write(b"pak")
            with self.assertRaises(self.a.No):
                self.a.run(old, new, pak=True)


def loaded(parts, steps, needs=(), body=b"DATA"):
    """A package of Unreal 4.26 with its load steps and the packages it needs."""
    at = 64 + 72 * parts
    each = [2 * parts // steps] * steps
    bundles = b"".join(struct.pack("<2I", sum(each[:i]), n) for i, n in enumerate(each)) + b"".join(struct.pack("<2I", i // 2, i % 2) for i in range(2 * parts))
    graph = struct.pack("<I", len(needs)) + b"".join(n + struct.pack("<3I", 1, 0, 0) for n in needs)
    head = bytearray(at)
    struct.pack_into("<I", head, 20, 500)
    struct.pack_into("<4i", head, 44, 64, at, at + len(bundles), len(graph))
    return bytes(head) + bundles + graph + body


class ListTests(unittest.TestCase):
    """A mod whose own list is wrong gets one made from its packages."""
    def setUp(self):
        self.a, tmp = web.load().assets, tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.at = os.path.join(tmp.name, "m")

    def test_what_the_list_says_is_read_from_the_package(self):
        a, need = self.a, [b"AAAAAAAA", b"BBBBBBBB"]
        self.assertEqual(a.own_row(loaded(3, 2, need)), (3, 2, need))
        self.assertEqual(a.one_step(loaded(2, 4)), loaded(2, 1))
        for same in (loaded(2, 1), loaded(2, 4, need)):  # with needs the steps are counted elsewhere too
            self.assertEqual(a.one_step(same), same)
        broken = bytearray(loaded(2, 4))
        struct.pack_into("<I", broken, 64 + 144 + 8, 7)
        with self.assertRaises(a.No):
            a.own_row(bytes(broken))

    def test_the_tool_reads_the_new_list(self):
        spec = importlib.util.spec_from_file_location("ps5_mod", os.path.join(os.path.dirname(__file__), "../modshuttle/ps5.py"))
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        a, need = self.a, [b"AAAAAAAA", b"BBBBBBBB"]
        packages = {b"11111111": loaded(1, 1, need), b"22222222": loaded(2, 1), b"33333333": loaded(1, 2, need[:1])}
        made = tool.List(a.own_list(b"NEWLIST!", packages))
        self.assertEqual(made.ids, list(packages))
        self.assertEqual([(r[0], r[1], r[2], r[5]) for r in made.rows],
                         [(len(p), n, s, b"".join(x)) for p, (n, s, x) in zip(packages.values(), ((1, 1, need), (2, 1, []), (1, 2, need[:1])))])

    def convert(self, files, version=2, old=False, spoil=False):
        toc, cas = container(files)
        if spoil:  # its own list, the last piece
            cas = cas[:-20] + b"\xff" * 20
        toc = toc[:16] + bytes([version]) + toc[17:]
        for end, data in ((".utoc", toc), (".ucas", cas)):
            with open(self.at + end, "wb") as fh:
                fh.write(data)
        return self.a.run(self.at + ".utoc", self.at + "2", ps5=True, old=old)

    def test_a_mod_with_a_wrong_list(self):
        self.assertEqual(self.convert([("A.uasset", 2, loaded(2, 4)), ("B.uasset", 2, loaded(1, 1))]), {"pictures": 0, "left": 0, "listed": True})
        t = self.a.Toc(self.at + "2.utoc")
        with open(self.at + "2.ucas", "rb") as fh:
            got = [t.read(fh, i) for i in range(3)]
        self.assertEqual((t.version, t.packed(), got[:2]), (2, False, [loaded(2, 1), loaded(1, 1)]))
        self.assertEqual(got[2][:8], t.id)
        self.assertEqual(self.convert([("A.uasset", 2, loaded(2, 4))], 3), {"pictures": 0, "left": 0})  # Unreal 4.27: as it was

    def test_a_list_that_cannot_be_unpacked_is_refused(self):
        toc, cas = container([("A.uasset", 2, loaded(2, 1))])
        for end, data in ((".utoc", toc), (".ucas", cas[:-20] + b"\xff" * 20)):
            with open(self.at + end, "wb") as fh:
                fh.write(data)
        with self.assertRaises(self.a.No):
            self.a.run(self.at + ".utoc", self.at + "2", ps5=True)

    def test_a_newer_container_with_a_broken_list_for_an_older_game(self):
        """Seen 2026-12-25: version 3, the list can't be unpacked, every piece there three times."""
        a, (pkg, bulk, _) = self.a, texture(self.a, 256, 256, 2, bytes(4) + b"NONE\0\0\0\0")
        graph = 64 + 72 + 24  # the made-up picture with the load steps a real one has
        pkg = bytearray(pkg[:struct.unpack_from("<i", pkg, 48)[0]]) + struct.pack("<6I", 0, 2, 0, 0, 0, 1) + bytes(4) + pkg[sum(struct.unpack_from("<2i", pkg, 52)):]
        struct.pack_into("<2i", pkg, 52, graph, 4)
        for files, want in (([("A.uasset", 2, loaded(2, 1))] * 3, {"pictures": 0, "left": 0, "listed": True}),
                            ([("T.uasset", 2, bytes(pkg)), ("T.ubulk", 3, bulk)], {"pictures": 1, "left": 0})):
            self.assertEqual(self.convert(files, 3, old=True, spoil=True), want)
            t = a.Toc(self.at + "2.utoc")
            with open(self.at + "2.ucas", "rb") as fh:
                got = {t.kind(i): t.read(fh, i) for i in range(len(t.ids))}
            self.assertEqual((t.version, t.packed(), len(t.ids), len(set(t.ids))), (2, False, len(got), len(got)))
            self.assertEqual(got[a.HEADER][:8], t.id)
            self.assertIn(struct.pack("<Q2I", len(got[a.PACKAGE]), *a.own_row(got[a.PACKAGE])[:2]), got[a.HEADER])
        with self.assertRaisesRegex(a.No, "two different versions"):
            self.convert([("A.uasset", 2, loaded(2, 1)), ("A.uasset", 2, loaded(1, 1))], 3, old=True)

    def test_a_refusal_says_which_check(self):
        with self.assertRaisesRegex(self.a.No, r"\(code \w+ \d+\)"):
            self.convert([("A.uasset", 2, loaded(2, 4)[:150])])
        with self.assertRaisesRegex(self.a.No, r"can't rebuild that yet \(code listed \d+\)"):
            self.convert([("A.uasset", 2, loaded(2, 4)), ("A.ubulk", 3, b"x" * 50)])


class StepsTests(unittest.TestCase):
    """The setting that keeps a menu picture from being loaded on the PS5."""
    NAMES = ["Package", "None", "Size", "StructProperty", "IntPoint", "LODGroup", "ByteProperty", "TextureGroup", "TEXTUREGROUP_UI", "NeverStream", "BoolProperty",
             "TEXTUREGROUP_World"]

    def made(self, *tags, flags=0):
        names = b"".join(struct.pack(">H", len(n)) + n.encode() for n in self.NAMES)
        start = 64 + len(names) + 72
        head = bytearray(64) + names + bytes(72)
        struct.pack_into("<4I", head, 16, flags, 500, 64, len(names))
        struct.pack_into("<4i", head, 44, start - 72, start, start, 0)
        at = self.NAMES.index
        body = b""
        for name, kind, extra, data in tags:
            body += struct.pack("<4I2i", at(name), 0, at(kind), 0, len(data), 0) + extra + b"\0" + data
        return bytes(head) + body + struct.pack("<2I", at("None"), 0) + b"REST LODGroup"

    def tag(self, name, value):
        at = self.NAMES.index
        if name == "NeverStream":
            return name, "BoolProperty", bytes([value]), b""
        if name == "LODGroup":
            return name, "ByteProperty", struct.pack("<2I", at("TextureGroup"), 0), struct.pack("<2I", at(value), 0)
        return name, "StructProperty", struct.pack("<2I", at("IntPoint"), 0) + bytes(16), bytes(8)

    def test_only_that_setting_loses_its_name(self):
        a, size = web.load().assets, self.tag("Size", 0)
        for tags, out in (([size, self.tag("LODGroup", "TEXTUREGROUP_UI"), self.tag("NeverStream", 1)], [size, 1, 2]),
                          ([size, self.tag("LODGroup", "TEXTUREGROUP_World")], [size, None])):
            want = [("Package", *t[1:]) if o in (1, 2) else t for t, o in zip(tags, out)]
            self.assertEqual(a.in_steps(self.made(*tags)), self.made(*want))
        own = self.made(self.tag("NeverStream", 1), flags=0x2000)  # settings without names, as in the game's own
        self.assertIs(a.in_steps(own), own)


class AssetTests(web.Web):
    def setUp(self):
        super().setUp()
        self.a = self.w.assets
        mock.patch.object(self.a, "SEEN", {TID}).start()
        self.model = package(self.a.MODEL, bytes(range(256)) * 300)
        self.pkg, self.bulk, self.plain = texture(self.a, 128, 64, 2)

    pak, made, add = web.UnrealTests.pak, web.UnrealTests.made, web.UnrealTests.add
    ue = property(lambda self: self.w.ue)

    def trio(self, name, files=None, **more):
        toc, cas = container(files or [("SK_Cat.uasset", 2, self.model), ("T_Cat.uasset", 2, self.pkg), ("T_Cat.ubulk", 3, self.bulk)], **more)
        i = self.ue.text("../../../") + bytes(4)  # the .pak beside a container is empty
        empty = i + bytes(17) + struct.pack("<IIQQ", self.ue.MAGIC, 8, 0, len(i)) + bytes(180)
        return {f"{name}.pak": empty, f"{name}.utoc": toc, f"{name}.ucas": cas}

    def opened(self, got, stem):
        """→ (Toc, {path: bytes}, the container's own list) of a converted mod."""
        with tempfile.TemporaryDirectory() as tmp:
            for end in ("utoc", "ucas"):
                with open(os.path.join(tmp, "x." + end), "wb") as fh:
                    fh.write(got[f"{TID}/engine/content/paks/{stem}_50_p.{end}"])
            toc = self.a.Toc(os.path.join(tmp, "x.utoc"))
            with open(os.path.join(tmp, "x.ucas"), "rb") as fh:
                data = [toc.read(fh, i) for i in range(len(toc.ids))]
        return toc, {toc.names[i]: d for i, d in enumerate(data) if i in toc.names}, data[-1]

    def test_block_order(self):
        """Seen in the game's own pictures: x first inside a tile, tiles left to right, zeros after a small one."""
        rows = b"".join(struct.pack("<Q", i) for i in range(16 * 8))
        got = struct.unpack("<128Q", self.a.tiled(rows, 16, 8, 8))
        self.assertEqual(got[:8], (0, 1, 16, 17, 2, 3, 18, 19))
        self.assertEqual((got[63], got[64]), (7 * 16 + 7, 8))
        self.assertEqual(self.a.tiled(b"A" * 8 + b"B" * 8, 2, 1, 8), b"A" * 8 + b"B" * 8 + bytes(62 * 8))
        self.assertEqual(self.a.tiled(b"A" * 8 + b"B" * 8, 1, 2, 8), b"A" * 8 + bytes(8) + b"B" * 8 + bytes(61 * 8))

    def test_outfit_converts_without_the_game_and_goes_live(self):
        self.assertIn("Converted", self.add("Cat suit", self.trio("Suit_P")))
        got = self.made("Cat suit (PS4)")
        self.assertEqual(len(got), 3)
        toc, files, own = self.opened(got, "cat_suit")
        self.assertFalse(toc.packed())
        self.assertEqual((toc.block, toc.methods, toc.head[80]), (65536, ["None"], 8))
        self.assertEqual(files["../../../Cat/Content/SK_Cat.uasset"], self.model)
        pkg, bulk = files["../../../Cat/Content/T_Cat.uasset"], files["../../../Cat/Content/T_Cat.ubulk"]
        sizes = [(max(1, 128 >> m) + 3) // 4 for m in range(8)], [(max(1, 64 >> m) + 3) // 4 for m in range(8)]
        want = [self.a.tiled(d, x, y, 8) for d, x, y in zip(self.plain, *sizes)]
        self.assertEqual(bulk, want[0] + want[1])
        # every size and offset field, read back the way the game does
        header, row, _, body = self.a.spot(pkg)
        self.assertEqual(struct.unpack_from("<Q", pkg, row + 8)[0], len(pkg) - body)
        at = pkg.index(b"PF_")
        p = at + 8 + 8
        for m, data in enumerate(want):
            one, flags, n, same, start = struct.unpack_from("<4Iq", pkg, p)
            p += 24
            self.assertEqual((one, n, same), (1, len(data), len(data)))
            if m < 2:
                self.assertEqual((flags, bulk[start:start + n]), (self.a.BESIDE, data))
            else:
                self.assertEqual((flags, start, pkg[p:p + n]), (self.a.INLINE, p - body + header, data))
                p += n
            p += 12
        self.assertEqual(struct.unpack_from("<Q", pkg, at - 24)[0], p - body + header)
        self.assertEqual(pkg[p:], b"NONE\0\0\0\0")
        self.assertEqual(struct.unpack_from("<Q", own, 52 + 32)[0], len(pkg))
        self.wear("Cat suit (PS4)")
        self.assertEqual(sorted(self.live()), [f"engine/content/paks/cat_suit_50_p.{e}" for e in ("pak", "ucas", "utoc")])

    def test_two_mods_with_one_number_get_their_own(self):
        """Unreal keeps one container per number: the second mod would silently do nothing."""
        self.add("Two", {**self.trio("Red_P"), **self.trio("Blue_P", [("SK_Dog.uasset", 2, self.model)])})
        ids = [v["id"] for v in self.mods()["Two"]["choose"]]
        self.assertEqual(ids, ["Blue_P.utoc", "Red_P.utoc"])
        self.assertEqual(self.post("convert", name="Two", only=ids)[0], 200)
        a, b = (self.opened(self.made(f"Two ({n}_P)"), n.lower()) for n in ("Red", "Blue"))
        self.assertNotIn(b"SAMENUMB", (a[0].id, b[0].id))
        self.assertNotEqual(a[0].id, b[0].id)
        for toc, _, own in (a, b):
            self.assertEqual((toc.ids[-1][:8], own[:8]), (toc.id, toc.id))

    def test_same_model_in_two_mods_is_a_clash(self):
        """Mods write the game's folder in different ways."""
        self.add("One", self.trio("Red_P"))
        self.add("Other", self.trio("Blue_P", [("SK_Cat.uasset", 2, self.model)], mount="../../../Game/Content/"))
        self.wear("Other (PS4)", "One (PS4)")
        self.assertEqual(self.mods()["One (PS4)"]["clash"]["wins"], [["Other (PS4)", 1]])

    def test_what_is_no_model_or_picture(self):
        odd = [("SK_Cat.uasset", 2, self.model), ("M_Cat.uasset", 2, package(OTHER, b"shader"))]
        self.assertIn("M_Cat.uasset", self.add("Paint", self.trio("Paint_P", odd)))
        code, r = self.post("convert", name="Paint", anyway=True)
        self.assertEqual(code, 200, r)
        self.assertIn("may hang the game", r["message"])
        self.assertIn("SK_Cat", str(self.opened(self.made("Paint (PS4)"), "paint")[1].keys()))

    def test_reasons(self):
        whole = self.trio("S_P")
        no_pak = {k: v for k, v in whole.items() if not k.endswith("pak")}
        self.assertIn("misses the .pak", self.add("A", no_pak))
        self.assertIn("damaged", self.add("B", {**whole, "S_P.ucas": whole["S_P.ucas"][:-900]}))
        self.assertIn("damaged", self.add("C", {k: v for k, v in whole.items() if not k.endswith("ucas")}))
        self.assertIn("locked", self.add("D", self.trio("S_P", flags=10)))
        self.assertIn("UE4SS", self.add("E", {**whole, "ue4ss/dwmapi.dll": "x"}))
        self.assertIn("files inside", self.add("F", {**whole, "S_P.pak": self.pak({"Cat/x.ini": b"x"})}))
        pkg, bulk, _ = texture(self.a, 8, 8, 0, form=b"PF_B8G8R8A8\0")
        self.assertIn("PF_B8G8R8A8", self.add("G", self.trio("S_P", [("T.uasset", 2, pkg)])))
        self.a.SEEN.clear()
        self.assertIn("not compared", self.add("H", whole))

    def test_a_crash_in_the_unpacker_is_a_no(self):
        with mock.patch.object(self.a.subprocess, "run", return_value=subprocess.CompletedProcess([], -11, "", "")):
            self.assertIn("damaged", self.add("Crash", self.trio("S_P")))
        with mock.patch.object(self.a.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 300)):
            self.assertIn("too long", self.add("Slow", self.trio("S_P")))

    def test_a_container_made_for_the_ps4_is_left_alone(self):
        self.add("Suit", self.trio("Suit_P"))
        code, r = self.upload("Again.zip", web.packed(self.made("Suit (PS4)")))
        self.assertEqual(code, 200, r)
        self.assertIn("Switch it on", r["message"])
        self.assertIn("files", self.app.data[next(iter(self.app.data))]["mods"]["Again"]["inside"])

    def test_a_no_from_before_is_looked_at_again(self):
        self.zip("V.zip", self.trio("x_P"))
        self.mods()
        for g in self.app.data.values():
            g["mods"]["V"]["inside"] = {"problem": "This mod holds Unreal models, pictures or scripts, which Unreal builds separately for each machine.", "blocked": True}
        self.assertTrue(self.mods()["V"]["convert"])


if __name__ == "__main__":
    unittest.main()
