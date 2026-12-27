"""Tests for the outfit half of ps4-mods-assets.py --ps5 (Unreal 4.26 games): made-up models, the PS5's form around the same geometry."""
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tests import test_unreal_assets as pc

FRONT = b"PROPERTIES"


def mesh(points=5, each=8, paint=(), cloth=0, levels=1, extra=None, tight=None, coloured=True, left=b"", precise=()):
    """A SkeletalMesh as a PC mod has it → (its bytes, {part: bytes}). extra: the pull of 8 bones on point 0;
    tight: 4-byte directions; precise: (16-byte directions, 8-byte coordinates); left: bytes behind the end."""
    part = {"places": bytes(range(12)) * points, "normals": bytes(range(8)) * points, "coords": bytes(range(8)) * points,
            "corners": struct.pack("<6H", 0, 1, 2, 2, 3, 4)}
    rows = [bytes(range(each)) + bytes([200, 55]) + bytes(each - 2) for _ in range(points)]
    if extra:
        rows[0] = bytes(range(8)) + bytes(extra)
    part["weights"] = b"".join(rows)
    block = lambda size, data: struct.pack("<2I", size, len(data) // size) + data  # noqa: E731
    out = FRONT + b"\1\0" + struct.pack("<7f", 1, 2, 3, 10, 10, 10, 20) + struct.pack("<i", 1) + bytes(40)
    out += struct.pack("<i", 1) + bytes(8) + struct.pack("<i", -1) + struct.pack("<I", 1) + bytes(40) + struct.pack("<I", 1) + bytes(12)
    out += struct.pack("<2I", levels, levels) + struct.pack("<HII", 0, 0, 1) + struct.pack("<IH", 1, 0) + struct.pack("<I", 1)
    out += bytes(29) + struct.pack("<I", cloth) + struct.pack("<IH", 1, 0) + bytes(4) + struct.pack("<I", 7) + bytes(22)
    out += struct.pack("<2I", 1, 9) + struct.pack("<I", 1) + bytes(8) + bytes(4)
    out += struct.pack("<IH", 1, 0) + bytes(4)
    out += struct.pack("<HB", 0, 2) + block(2, part["corners"])
    out += struct.pack("<2I", 12, points) + block(12, part["places"])
    out += struct.pack("<H4I", 0, 2, points, *[int(bool(precise))] * 2) + (block(4, tight) if tight else block(16, precise[0]) if precise else block(8, part["normals"]))
    out += block(8, precise[1]) if precise else block(4, part["coords"])
    out += struct.pack("<H5I", 0, 0, each, 0, points, 0) + block(1, part["weights"])
    white = [b"\xff" * 4] * points
    for i in paint:
        white[i] = b"\0\0\0\xff"
    out += struct.pack("<H3I", 1, 0, 4, 0) + (struct.pack("<H2I", 1, 4, points) + block(4, b"".join(white)) if coloured else b"")
    out += bytes(4) + b"\1\1" + bytes(4) + left
    return out, part


class ModelTests(unittest.TestCase):
    def setUp(self):
        web = pc.AssetTests("test_block_order")
        web.setUp()
        self.addCleanup(web.doCleanups)
        self.a = web.a

    def test_geometry_goes_beside(self):
        data, part = mesh(each=4)
        new, beside = self.a.model(data)
        self.assertEqual(beside, part["places"] + part["normals"] + part["coords"] + part["weights"] + part["corners"])
        at = len(new) - 6 - 161
        self.assertEqual(struct.unpack_from("<I3Iq", new, at - 24), (len(beside) + 109, 0x10501, len(beside), len(beside), 0))
        self.assertEqual(struct.unpack_from("<B4I", new, at), (2, 6, 2, 5, 0))
        self.assertEqual(new[-6:], b"\1\1\0\0\0\0")
        self.assertTrue(new.startswith(FRONT))
        self.assertLess(len(new), len(data))

    def test_five_bones_become_the_four_that_pull_hardest(self):
        data, _ = mesh(extra=[100, 60, 40, 5, 50, 0, 0, 0])
        at = 5 * (12 + 8 + 8)
        row = self.a.model(data)[1][at:at + 8]
        self.assertEqual(row[:4], bytes([0, 1, 4, 2]))
        self.assertEqual(sum(row[4:]), 255)
        self.assertEqual(sorted(row[4:], reverse=True), list(row[4:]))

    def test_refused(self):
        for more, word in (({"cloth": 3}, "cloth"), ({"levels": 2}, "level of detail")):
            with self.subTest(word), self.assertRaisesRegex(self.a.No, word):
                self.a.model(mesh(**more)[0])
        with self.assertRaises(self.a.ERRORS):
            self.a.model(mesh()[0][:-40])

    def test_one_size_menu_picture_gets_all_sizes(self):
        red, half = b"\0\0\xff\xff", 5
        data = (red * half + b"\xff\0\0\xff" * half) * 9  # 10 x 9, left half red, right half blue
        w, h, all_ = self.a.smaller_sizes(data, 10, 9)
        self.assertEqual((w, h, [len(x) for x in all_]), (8, 8, [256, 64, 16, 4]))
        self.assertEqual((all_[0][:4], all_[0][28:32], all_[2]), (red, b"\xff\0\0\xff", (red + b"\xff\0\0\xff") * 2))
        self.assertEqual(self.a.smaller_sizes(bytes(4 * 3000 * 40), 3000, 40)[:2], (1024, 32))
        self.assertEqual(self.a.smaller_sizes(data[:4 * 64], 8, 8)[2][0], data[:4 * 64])  # the right size already: untouched

    def one_size(self, form, data, w, h):
        name, front = form.encode() + b"\0", b"PROPS" * 3
        body = front + bytes(8) + struct.pack("<4I", w, h, 1, len(name)) + name + struct.pack("<ii", 0, 1)
        body += struct.pack("<4Iq", 1, self.a.INLINE, len(data), len(data), len(body) + 24 + 500) + data + struct.pack("<3I", w, h, 1)
        body = bytearray(body)
        struct.pack_into("<Q", body, len(front), len(body) + 500)
        return pc.package(self.a.TEXTURE, bytes(body) + bytes(4) + b"NONE\0\0\0\0", 500)

    def test_one_size_pictures_of_every_form(self):
        """Whatever they were: 4 bytes per point, all sizes, in one piece beside the package, and the rest of the file still behind it."""
        red = {"PF_B8G8R8A8": (b"\0\0\xff\xff", 1), "PF_DXT1": (struct.pack("<2HI", 31 << 11, 0, 0), 16), "PF_FloatRGBA": (struct.pack("<4e", 1, 0, 0, 1), 1),
               "PF_DXT5": (b"\xff" * 2 + bytes(6) + struct.pack("<2HI", 31 << 11, 0, 0), 16)}
        for form, (one, points) in red.items():
            with self.subTest(form):
                new, beside = self.a.picture(self.one_size(form, one * (64 * 64 // points), 64, 64), None, True, True)
                at = new.index(b"PF_")
                self.assertEqual(struct.unpack_from("<i", new, at - 4)[0], 12)
                self.assertEqual(new[at:at + 12], b"PF_B8G8R8A8\0")
                self.assertEqual(struct.unpack_from("<4i", new, at + 12), (5, 5, 0, 7))
                self.assertEqual(len(beside), 7 * 4096)  # the shared tile, 32 x 32, 64 x 64, the shared tile once more
                self.assertEqual(beside[2 * 4096:6 * 4096], b"\0\0\xff\xff" * 4096)
                self.assertTrue(new.endswith(b"NONE\0\0\0\0"))
        with self.assertRaisesRegex(self.a.No, "pixel format"):  # other engine version: not looked at
            self.a.picture(self.one_size("PF_FloatRGBA", bytes(8 * 4096), 64, 64), None, True, False)

    def test_dxt5_block(self):
        solid = bytes([200, 100]) + sum(i << 3 * k for k, i in enumerate([0, 1, 2, 7] * 4)).to_bytes(6, "little")
        block = solid + struct.pack("<2HI", 31 << 11, 31, 0b11100100)
        out = self.a.unpacked(block * 2, 6, 4)
        self.assertEqual([tuple(out[i:i + 4]) for i in range(0, 16, 4)], [(0, 0, 255, 200), (255, 0, 0, 100), (85, 0, 170, 185), (170, 0, 85, 114)])
        self.assertEqual((len(out), out[16:24]), (96, out[:8]))
        out = self.a.unpacked(struct.pack("<2HI", 31 << 11, 31, 0b11100100), 4, 1, "PF_DXT1")
        self.assertEqual([tuple(out[i:i + 4]) for i in range(0, 16, 4)], [(0, 0, 255, 255), (255, 0, 0, 255), (85, 0, 170, 255), (170, 0, 85, 255)])
        out = self.a.unpacked(struct.pack("<2HI", 31, 31 << 11, 0b11100100), 4, 1, "PF_DXT1")  # the other order: a middle, and nothing
        self.assertEqual([tuple(out[i:i + 4]) for i in range(8, 16, 4)], [(127, 0, 127, 255), (0, 0, 0, 0)])
        out = self.a.unpacked((bytes([128, 0]) + bytes(6)) + (bytes([255, 0]) + bytes(6)), 1, 1, "PF_BC5")
        self.assertEqual((out[1], out[2], out[3], 126 <= out[0] <= 130), (255, 128, 255, True))

    def test_painted_points_go_along_a_few_stray_ones_do_not(self):
        data, part = mesh(paint=[1], each=4)
        new, beside = self.a.model(data)
        self.assertIn(part["coords"] + b"\xff" * 4 + b"\0\0\0\xff" + b"\xff" * 12 + part["weights"], beside)
        self.assertEqual(struct.unpack_from("<2I", new, len(new) - 167 + 1 + 4 * 7), (4, 5))
        self.assertEqual(struct.unpack_from("<2I", new, len(new) - 167 + 65 + 8 * 3), (5 * (12 + 8 + 8), 20))
        plain = self.a.model(mesh(points=2000)[0])
        self.assertEqual(self.a.model(mesh(points=2000, paint=[7])[0]), plain)
        self.assertEqual(self.a.model(mesh(points=2000, coloured=False)[0]), plain)

    def test_four_byte_directions_become_eight(self):
        """Six directions packed by hand: (x + y, y - x, how far round + signs, z up, mirrored)."""
        turn = lambda share, right, back: share | right << 8 | back << 9  # noqa: E731
        rows = [(511.5, 511.5, turn(255, 1, 0), 1, 1), (511.5, 511.5, turn(255, 1, 0), 0, 0), (1023, 0, turn(255, 1, 0), 1, 1),
                (1023, 1023, turn(0, 1, 0), 1, 1), (511.5, 511.5, turn(0, 0, 1), 1, 1)]
        tight = b"".join(struct.pack("<I", int(u + .5) | int(v) << 10 | t << 20 | z << 30 | m << 31) for u, v, t, z, m in rows)
        got = [struct.unpack_from("8b", self.a.wider(tight), 8 * i) for i in range(5)]
        near = [(127, 0, 0, 127, 0, 0, 127, 127), (127, 0, 0, 127, 0, 0, -127, -127), (0, 0, -127, 127, 127, 0, 0, 127),
                (0, 0, -127, 127, 0, 127, 0, 127), (0, -127, 0, 127, 0, 0, 127, 127)]
        for g, n in zip(got, near):
            self.assertLessEqual(max(abs(x - y) for x, y in zip(g, n)), 1, (g, n))
        data, part = mesh(tight=tight)
        self.assertEqual(self.a.model(data)[1][60:100], self.a.wider(tight))

    def test_a_model_with_extra_precision(self):
        way = struct.pack("<8h", 32767, 0, -32767, 32767, 16384, -16384, 130, -32767)
        spots = struct.pack("<4f", 0.5, -2, 50.25, 0)
        got = self.a.model(mesh(precise=(way * 5, spots * 5))[0])[1]
        self.assertEqual(struct.unpack_from("8b", got, 60), (127, 0, -127, 127, 64, -64, 1, -127))
        self.assertEqual(got[60:100], self.a.coarser(way * 5))
        self.assertEqual(got[100:140], struct.pack("<4e", 0.5, -2, 50.25, 0) * 5)
        with self.assertRaises(self.a.No):
            self.a.model(mesh(precise=(way * 5, struct.pack("<4f", 1e9, 0, 0, 0) * 5))[0])

    def test_old_last_bytes_behind_the_end(self):
        """Seen in a mod whose tool had shortened the model by 4 bytes per point."""
        data, _ = mesh(coloured=False)
        self.assertEqual(self.a.model(data + data[-20:]), self.a.model(data))
        for left in (b"x" * 20, data[-16:]):
            with self.assertRaises(self.a.No):
                self.a.model(data + left)

    def test_package_with_parts_around_the_model(self):
        data, _ = mesh()
        pkg = bytearray(64 + 3 * 72 + 8)
        parts, at = [b"A" * 49, data, b"Z" * 98], 700
        struct.pack_into("<I", pkg, 20, at)
        struct.pack_into("<4i", pkg, 44, 64, 280, 280, 8)
        for i, p in enumerate(parts):
            struct.pack_into("<2Q", pkg, 64 + 72 * i, at, len(p))
            at += len(p)
            pkg[96 + 72 * i:104 + 72 * i] = self.a.MODEL if i == 1 else b"SOMEKIND"
        new, beside = self.a.with_model(bytes(pkg) + b"".join(parts))
        rows = [struct.unpack_from("<2Q", new, 64 + 72 * i) for i in range(3)]
        got = [new[s - 700 + 288:s - 700 + 288 + n] for s, n in rows]
        self.assertEqual((got[0], got[2]), (parts[0], parts[2]))
        self.assertEqual((got[1], beside), self.a.model(data))
        self.assertEqual(sum(rows[2]) - 700 + 288, len(new))
        with self.assertRaises(self.a.No):
            self.a.with_model(bytes(pkg) + b"".join(parts) + b"more")

    def test_container(self):
        """The new .ubulk comes last, the names stay with their files, the list has the new size."""
        data, _ = mesh()
        toc, cas = pc.container([("SK_Cat.uasset", 2, pc.package(self.a.MODEL, data)), ("M_Cat.uasset", 2, pc.package(b"MATERIAL", b"x" * 90))])
        toc, own = bytearray(toc), {}
        toc[16] = 2
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.utoc")
            for end, b in ((".utoc", toc), (".ucas", cas)):
                with open(path[:-5] + end, "wb") as fh:
                    fh.write(b)
            # Unreal 4.26's list has one number more in front of the ids
            old = self.a.Toc(path)
            with open(path[:-5] + ".ucas", "rb") as fh:
                all_ = [old.read(fh, i) for i in range(len(old.ids))]
            size, = struct.unpack_from("<I", all_[-1], 12)
            all_[-1] = all_[-1][:16 + size] + bytes(4) + all_[-1][16 + size:]
            self.a.write(path[:-5], old, old.ids, old.id, all_, 2)
            self.assertEqual(self.a.convert(path, os.path.join(tmp, "new"), ps5=True), {"pictures": 1, "left": 0})
            new = self.a.Toc(os.path.join(tmp, "new.utoc"))
            with open(os.path.join(tmp, "new.ucas"), "rb") as fh:
                got = [new.read(fh, i) for i in range(len(new.ids))]
            own = new.names
        self.assertEqual(new.version, 2)
        self.assertEqual(own, old.names)
        self.assertEqual(new.ids[-1], old.ids[0][:11] + b"\3")
        self.assertEqual((got[0], got[-1]), self.a.with_model(all_[0]))
        self.assertEqual(got[1], all_[1])
        self.assertIn(struct.pack("<Q", len(got[0])), got[2])

    def test_a_list_without_the_sizes_is_refused(self):
        """That one crashed the game; the same mod with the right sizes is left as it is."""
        toc, cas = pc.container([("Table.uasset", 2, pc.package(b"SOMEDATA", b"x" * 90))])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.utoc")
            for end, b in ((".utoc", toc), (".ucas", cas)):
                with open(path[:-5] + end, "wb") as fh:
                    fh.write(b)
            old = self.a.Toc(path)
            with open(path[:-5] + ".ucas", "rb") as fh:
                data = [old.read(fh, i) for i in range(len(old.ids))]
            right = data[-1][:16] + bytes(4) + data[-1][16:]
            self.assertEqual(struct.unpack_from("<Q", right, len(right) - 32)[0], len(data[0]))
            for size in (len(data[0]), len(data[0]) | 64 << 56, 0):
                self.a.write(path[:-5], old, old.ids, old.id, [data[0], right[:-32] + struct.pack("<Q", size) + right[-24:]], 2)
                if size:
                    self.assertEqual(self.a.convert(path, os.path.join(tmp, "new"), ps5=True), {"pictures": 0, "left": 0})
                else:
                    with self.assertRaisesRegex(self.a.No, "crashes this game"):
                        self.a.convert(path, os.path.join(tmp, "new"), ps5=True)


if __name__ == "__main__":
    unittest.main()
