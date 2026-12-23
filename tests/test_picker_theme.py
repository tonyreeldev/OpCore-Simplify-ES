import io
import os
import plistlib
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

from Scripts import picker_theme

THEME = {"name": "Dark", "file": "Dark.zip", "image": "x"}
IMAGE = "Resources/Image/chris1111/Dark/"


def package(names):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name in names:
            z.writestr(name, b"x")
    return data.getvalue()


GOOD = package([IMAGE + "Cursor.icns", IMAGE + "Extra/Cursor.icns", "Resources/Font/Font_1x.png", "Resources/.DS_Store",
                "Resources/Image/run.efi", "EFI/OC/OpenCore.efi", "__MACOSX/Resources/._x.icns"])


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
        self.root, self.cache = tmp.name, os.path.join(tmp.name, "cache")
        self.oc = os.path.join(tmp.name, "EFI", "OC")
        os.makedirs(os.path.join(self.oc, "Drivers"))
        self.boot = {"PickerAttributes": 17, "PickerVariant": "Auto", "PickerMode": "External"}

    def efi(self, drivers=("OpenCanopy.efi",)):
        for name in ("OpenCore.efi", "Drivers/OpenCanopy.efi"):
            open(os.path.join(self.oc, name), "wb").close()
        self.config = {"Z": 1, "Misc": {"Boot": self.boot}, "UEFI": {"Drivers": [{"Path": d, "Enabled": True} for d in drivers]}}
        with open(os.path.join(self.oc, "config.plist"), "wb") as f:
            plistlib.dump(self.config, f, sort_keys=False)

    def read(self, name="config.plist"):
        with open(os.path.join(self.oc, name), "rb") as f:
            return plistlib.load(f)

    def files(self):
        return sorted(os.path.relpath(os.path.join(r, f), self.oc).replace(os.sep, "/") for r, _, fs in os.walk(self.oc) for f in fs)

    def test_gallery_accepts_only_its_own_kind_of_links(self):
        page = """{name:"A b",url:"A.zip",img:"A b.png",tag:"x"}, {name:"G",url:"G.zip",img:"https://user-images.githubusercontent.com/1.gif"},
        {name:"Bad",url:"../x.zip",img:"a.png"}, {name:"Bad",url:"https://e.org/x.zip",img:"a.png"}, {name:"Bad",url:"B.zip",img:"https://e.org/a.png"}"""
        themes = picker_theme.parse_gallery(page)
        self.assertEqual([t["name"] for t in themes], ["A b", "G"])
        self.assertTrue(themes[0]["image"].endswith("/A%20b.png"))
        self.assertEqual(picker_theme.parse_gallery(None), [])

    def test_installs_only_images_and_caches(self):
        fetcher = Fetcher(GOOD)
        for _ in range(2):
            picker_theme.install(fetcher, THEME, self.cache, self.oc, self.boot)
        self.assertEqual(fetcher.calls, 1)
        self.assertEqual(self.boot, {"PickerAttributes": 0x91, "PickerVariant": "chris1111\\Dark", "PickerMode": "External"})
        self.assertEqual(self.files(), ["Resources/Font/Font_1x.png", IMAGE + "Cursor.icns", IMAGE + "Extra/Cursor.icns"])

    def test_new_efi_keeps_the_standard_theme_if_it_fails(self):
        before = dict(self.boot)
        for data in (None, b"not a zip", package(["Resources/Image/a.icns"]), package(["Resources/Image/../../Cursor.icns"])):
            with redirect_stdout(io.StringIO()):
                self.assertFalse(picker_theme.install_or_keep(Fetcher(data), THEME, self.cache + str(id(data)), self.oc, self.boot))
        self.assertEqual((self.boot, self.files()), (before, []))

    def test_change_existing_efi(self):
        self.efi()
        for folder in (self.root, os.path.join(self.root, "EFI"), self.oc):
            picker_theme.change(Fetcher(GOOD), THEME, self.cache, folder)
        self.assertEqual(self.read(picker_theme.BACKUP), self.config)
        config = self.read()
        self.assertEqual(config["Misc"]["Boot"]["PickerVariant"], "chris1111\\Dark")
        config["Misc"]["Boot"] = self.boot
        self.assertEqual(config, self.config)
        self.assertEqual(list(config), ["Z", "Misc", "UEFI"])

    def test_previous_gallery_theme_is_removed(self):
        self.efi()
        picker_theme.change(Fetcher(GOOD), THEME, self.cache, self.root)
        other = package(["Resources/Image/chris1111/Light/Cursor.icns"])
        picker_theme.change(Fetcher(other), dict(THEME, file="Light.zip"), self.cache, self.root)
        self.assertEqual([f for f in self.files() if "Image" in f], ["Resources/Image/chris1111/Light/Cursor.icns"])

    def test_refuses_efis_it_would_break(self):
        with self.assertRaises(picker_theme.ThemeError):
            picker_theme.change(Fetcher(GOOD), THEME, self.cache, self.root)
        self.efi(drivers=())
        with self.assertRaisesRegex(picker_theme.ThemeError, "OpenCanopy"):
            picker_theme.change(Fetcher(GOOD), THEME, self.cache, self.root)
        self.efi()
        open(os.path.join(self.oc, "vault.plist"), "wb").close()
        with self.assertRaisesRegex(picker_theme.ThemeError, "Vault"):
            picker_theme.change(Fetcher(GOOD), THEME, self.cache, self.root)
        self.assertEqual(self.read(), self.config)


if __name__ == "__main__":
    unittest.main()
