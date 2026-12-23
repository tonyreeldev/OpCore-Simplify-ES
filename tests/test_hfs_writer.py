import io
import os
import random
import tempfile
import unittest

from Scripts import apple_images as images
from Scripts import hfs_writer as hfs


class HFSWriter(unittest.TestCase):
    def volume(self, files=700):
        rng = random.Random(1)
        volume, expected = hfs.Volume("Install macOS Test"), {}
        for index in range(files):
            path = "Carpeta {}/Sub{}/Archivo-{}.bin".format(index % 7, index % 31, index)
            data = rng.randbytes(rng.choice([0, 1, 4095, 4096, 4097, 30000]))
            volume.add_bytes(path, data)
            expected[path] = data
        volume.add_symlink("Carpeta 1/enlace", "Sub1/x")
        volume.add_file("App/ejecutable", 9000, lambda: (b"a" * 5000, b"b" * 4000), 0o755)
        volume.add_dir("restore")
        volume.add_bytes("System/Library/CoreServices/boot.efi", b"MZ")
        volume.set_boot_file("System/Library/CoreServices/boot.efi")
        return volume, expected

    def written(self, volume, size=None):
        size = size or (volume.data_size() + 5 * 1024 ** 2) // 4096 * 4096
        out = io.BytesIO(bytes(size))
        volume.write(out, size)
        return images.Window(lambda o, n: out.getvalue()[o:o + n], size)

    def test_round_trip(self):
        volume, expected = self.volume()
        read = images.HFSPlus(self.written(volume))
        self.assertEqual(read.name, "Install macOS Test")
        for path, data in expected.items():
            self.assertEqual(read.open(path).read(), data, path)
        self.assertEqual(read.open("Carpeta 1/enlace").read(), b"Sub1/x")
        self.assertEqual(read.entries["Carpeta 1/enlace"][1], 0o120755)
        self.assertEqual(read.entries["App/ejecutable"][1], 0o100755)
        self.assertEqual(read.open("App/ejecutable").read(), b"a" * 5000 + b"b" * 4000)
        self.assertTrue(read.entries["restore"][0])

    def test_catalog_keys_are_in_hfs_order(self):
        volume, _ = self.volume()
        window = self.written(volume)
        header = window.read_at(1024, 512)
        keys = []
        for key, _ in images.HFSPlus._leaves(images.HFSPlus(window)._fork(header[272:352], 4)):
            parent = int.from_bytes(key[:4], "big")
            keys.append((parent, key[6:].decode("utf-16-be").lower()))
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), len(set(keys)))

    def test_boot_file_is_blessed_and_headers_match(self):
        volume, _ = self.volume(5)
        window = self.written(volume)
        header = window.read_at(1024, 512)
        boot = volume.find("System/Library/CoreServices/boot.efi")
        self.assertEqual(int.from_bytes(header[80:84], "big"), boot.parent_id)
        self.assertEqual(int.from_bytes(header[84:88], "big"), boot.id)
        self.assertEqual(window.read_at(window.size - 1024, 512), header)

    def test_too_small_is_refused_before_writing(self):
        volume, _ = self.volume()
        out = io.BytesIO()
        with self.assertRaises(ValueError):
            volume.write(out, 1024 ** 2)
        self.assertEqual(out.getvalue(), b"")

    def test_short_source_and_bad_names_are_refused(self):
        volume = hfs.Volume("X")
        volume.add_file("a", 10, lambda: (b"123",))
        with self.assertRaises(ValueError):
            volume.write(io.BytesIO(), 40 * 1024 ** 2)
        for name in ("ñ", "a:b", "../x"):
            with self.assertRaises(ValueError):
                volume.add_bytes(name, b"")
        with self.assertRaises(ValueError):
            volume.add_bytes("A", b"")  # same name, HFS+ ignores case


if __name__ == "__main__":
    unittest.main()
