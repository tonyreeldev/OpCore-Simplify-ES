import hashlib
import io
import os
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

from Scripts import picker_theme


class Fetcher:
    def __init__(self, data):
        self.data, self.calls = data, 0

    def download_and_save_file(self, url, path, sha256):
        self.calls += 1
        if self.data is None:
            return False
        with open(path, "wb") as f:
            f.write(self.data)
        return True


class PickerThemeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache, self.oc = os.path.join(tmp.name, "cache"), os.path.join(tmp.name, "OC")
        os.makedirs(self.cache)
        os.makedirs(self.oc)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for name in ("Resources/Image/chris1111/Flavours-MyDisk/Cursor.icns", "Resources/.DS_Store", "__MACOSX/Resources/._x"):
                z.writestr(name, b"x")
        self.data = data.getvalue()
        self.addCleanup(setattr, picker_theme, "SHA256", picker_theme.SHA256)
        picker_theme.SHA256 = hashlib.sha256(self.data).hexdigest()

    def test_installed_selected_and_cached(self):
        fetcher, boot = Fetcher(self.data), {"PickerAttributes": 17, "PickerVariant": "Auto"}
        for _ in range(2):
            self.assertTrue(picker_theme.install(fetcher, self.cache, self.oc, boot))
        self.assertEqual(fetcher.calls, 1)
        self.assertEqual(boot, {"PickerAttributes": 0x91, "PickerVariant": "chris1111\\Flavours-MyDisk"})
        found = [os.path.relpath(os.path.join(root, f), self.oc).replace(os.sep, "/") for root, _, fs in os.walk(self.oc) for f in fs]
        self.assertEqual(found, ["Resources/Image/chris1111/Flavours-MyDisk/Cursor.icns"])

    def test_without_it_the_efi_keeps_the_standard_theme(self):
        boot = {"PickerAttributes": 17, "PickerVariant": "Auto"}
        with redirect_stdout(io.StringIO()):
            self.assertFalse(picker_theme.install(Fetcher(None), self.cache, self.oc, boot))
        self.assertEqual(boot, {"PickerAttributes": 17, "PickerVariant": "Auto"})
        self.assertEqual(os.listdir(self.oc), [])


if __name__ == "__main__":
    unittest.main()
