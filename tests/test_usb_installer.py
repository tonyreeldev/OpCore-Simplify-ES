import os
import plistlib
import tempfile
import unittest

from Scripts import disks_windows as windows
from Scripts import usb_installer as ui

GB = 1024 ** 3


class USBInstallerLogic(unittest.TestCase):
    def test_volume_label_per_version(self):
        labels = [ui.volume_label("{}.99.99".format(d)) for d in range(17, 27)]
        self.assertEqual(labels, ["OC HSIERRA", "OC MOJAVE", "OC CATALINA", "OC BIG SUR", "OC MONTEREY", "OC VENTURA",
                                  "OC SONOMA", "OC SEQUOIA", "OC TAHOE", "OPENCORE"])

    def test_recovery_board_per_version(self):
        self.assertEqual(ui.recovery_args("22.99.99"), ["-b", "Mac-B4831CEBD52A0C4C", "-m", "00000000000000000"])
        self.assertEqual(ui.recovery_args("25.0.0")[-2:], ["-os", "latest"])
        self.assertIsNone(ui.recovery_args("16.0.0"))

    def test_only_safe_usb_disks_are_offered(self):
        disks = [
            {"Number": 0, "BusType": "NVMe", "Size": 1000 * GB, "IsBoot": True, "IsSystem": True},
            {"Number": 1, "BusType": "USB", "Size": 32 * GB, "IsBoot": False, "IsSystem": False},
            {"Number": 2, "BusType": "USB", "Size": 64 * GB, "IsBoot": True, "IsSystem": False},  # Windows To Go
            {"Number": 3, "BusType": "USB", "Size": 2 * GB, "IsBoot": False, "IsSystem": False},  # too small
            {"Number": 4, "BusType": "SATA", "Size": 500 * GB, "IsBoot": False, "IsSystem": False},
        ]
        self.assertEqual([d["Number"] for d in windows.usable_disks(disks)], [1])

    def test_single_disk_json_object_and_empty(self):
        one = {"Number": 5, "BusType": "USB", "Size": 16 * GB, "IsBoot": False, "IsSystem": False}
        self.assertEqual(windows.usable_disks(one), [one])
        self.assertEqual(windows.usable_disks(None), [])

    def test_format_script_guards_the_exact_disk(self):
        script = windows.format_script({"Number": 3, "Size": 32 * GB, "SerialNumber": " AB'12 "}, "OC TAHOE")
        self.assertIn("-NewFileSystemLabel 'OC TAHOE'", script)
        guard = script.splitlines()[2]
        self.assertIn("-ne 'USB'", guard)
        self.assertIn("$d.IsSystem", guard)
        self.assertIn("-ne {}".format(32 * GB), guard)
        self.assertIn("'AB''12'", guard)  # quote escaped, whitespace trimmed
        # The guard must run before anything destructive.
        self.assertLess(script.index("throw 'The selected disk changed"), script.index("Clear-Disk"))
        self.assertNotIn("Number 0", script.replace("Number 3", ""))
        self.assertIn("FAT32", script)

    def _fake_efi(self, tmp, bundles):
        kexts = os.path.join(tmp, "EFI", "OC", "Kexts")
        for b in bundles:
            os.makedirs(os.path.join(kexts, b, "Contents"))
        config = {"Kernel": {"Add": [{"BundlePath": b, "Enabled": True} for b in bundles]}}
        with open(os.path.join(tmp, "EFI", "OC", "config.plist"), "wb") as f:
            plistlib.dump(config, f)
        map_kext = os.path.join(tmp, "UTBMap.kext")
        os.makedirs(os.path.join(map_kext, "Contents"))
        with open(os.path.join(map_kext, "Contents", "Info.plist"), "wb") as f:
            plistlib.dump({"IOKitPersonalities": {}}, f)
        return os.path.join(tmp, "EFI"), map_kext

    def _bundles(self, efi):
        with open(os.path.join(efi, "OC", "config.plist"), "rb") as f:
            return [e["BundlePath"] for e in plistlib.load(f)["Kernel"]["Add"]]

    def test_install_map_replaces_utbdefault_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            efi, map_kext = self._fake_efi(tmp, ["Lilu.kext", "USBToolBox.kext", "UTBDefault.kext", "NVMeFix.kext"])
            ui.install_usb_map(efi, map_kext)
            ui.install_usb_map(efi, map_kext)  # running twice must not duplicate the entry
            self.assertEqual(self._bundles(efi), ["Lilu.kext", "USBToolBox.kext", "UTBMap.kext", "NVMeFix.kext"])
            kexts = os.listdir(os.path.join(efi, "OC", "Kexts"))
            self.assertIn("UTBMap.kext", kexts)
            self.assertNotIn("UTBDefault.kext", kexts)

    def test_install_map_requires_usbtoolbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            efi, map_kext = self._fake_efi(tmp, ["Lilu.kext"])
            with self.assertRaises(RuntimeError):
                ui.install_usb_map(efi, map_kext)

    def test_missing_map_leaves_efi_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            efi, _ = self._fake_efi(tmp, ["USBToolBox.kext", "UTBDefault.kext"])
            with self.assertRaises(FileNotFoundError):
                ui.install_usb_map(efi, os.path.join(tmp, "missing", "UTBMap.kext"))
            self.assertEqual(self._bundles(efi), ["USBToolBox.kext", "UTBDefault.kext"])
            self.assertIn("UTBDefault.kext", os.listdir(os.path.join(efi, "OC", "Kexts")))

    def test_map_dir_does_not_collide_with_kext_downloads(self):
        from Scripts.datasets import kext_data
        folder = os.path.basename(ui.USBInstaller().usbtoolbox_dir)
        self.assertNotIn("OCK_Files", ui.USBInstaller().usbtoolbox_dir)
        self.assertNotIn(folder, [k.name for k in kext_data.kexts] + ["OpenCorePkg", "macrecovery"])

    def test_import_map_from_the_pc(self):
        ports = {"IOKitPersonalities": {"XHC0": {"IOProviderMergeProperties": {"ports": {"HS01": {}}}}}}
        with tempfile.TemporaryDirectory() as tmp:
            installer = ui.USBInstaller()
            installer.usb_map_path = os.path.join(tmp, "saved", "UTBMap.kext")
            contents = os.path.join(tmp, "pc", "USBMap", "UTBMap.kext", "Contents")
            os.makedirs(contents)

            def write(data):
                with open(os.path.join(contents, "Info.plist"), "wb") as f:
                    plistlib.dump(data, f)
            write(ports)
            for folder in ("pc", "pc/USBMap", "pc/USBMap/UTBMap.kext"):
                installer.import_map(os.path.join(tmp, folder))
                self.assertEqual(installer.map_counts(), {"XHC0": 1})
            installer.import_map(os.path.dirname(installer.usb_map_path))  # the saved one itself
            write({"IOKitPersonalities": {}})
            for folder in ("pc", "saved/.."):
                with self.assertRaises(RuntimeError):
                    installer.import_map(os.path.join(tmp, folder))
            self.assertEqual(installer.map_counts(), {"XHC0": 1})  # a bad map does not replace the good one

    def test_map_port_counts(self):
        plist = {"IOKitPersonalities": {
            "XHC0": {"IOProviderMergeProperties": {"ports": {"HS01": {}, "SS01": {}}}},
            "XHC1": {"IOProviderMergeProperties": {"ports": {}}},
        }}
        self.assertEqual(ui.map_port_counts(plist), {"XHC0": 2, "XHC1": 0})

    def test_parse_drive_letter(self):
        self.assertEqual(windows.parse_drive_letter("\r\ne\r\n"), "E")
        self.assertIsNone(windows.parse_drive_letter(""))
        self.assertIsNone(windows.parse_drive_letter("Error: something"))


if __name__ == "__main__":
    unittest.main()
