import os
import struct
import tempfile
import unittest

from Scripts import kext_maestro, rtw89_awdl

CODE = 0x200


def front(name=b"__ZN17AirPortRTW89Front21owlyRequestAWDLCreateEjPv", code=rtw89_awdl.PROLOGUE, relocation=0x300):
    """A minimal Mach-O: one segment loaded at 0x1000, one symbol, one relocation."""
    data = bytearray(0x400)
    symbols, strings, relocations = 0x300, 0x320, 0x380
    struct.pack_into("<4sIIIIII", data, 0, b"\xcf\xfa\xed\xfe", 0x1000007, 3, 11, 3, 72 + 24 + 80, 0)
    struct.pack_into("<II16s4Q", data, 32, 0x19, 72, b"__TEXT", 0x1000, 0x400, 0, 0x400)
    struct.pack_into("<6I", data, 104, 0x2, 24, symbols, 1, strings, 0x60)
    struct.pack_into("<2I", data, 128, 0xB, 80)
    struct.pack_into("<4I", data, 128 + 64, relocations, 1, 0, 0)
    struct.pack_into("<IBBHQ", data, symbols, 1, 0xF, 1, 0, 0x1000 + CODE)
    data[strings + 1:strings + 1 + len(name)] = name
    struct.pack_into("<iI", data, relocations, 0x1000 + relocation, 0)
    data[CODE:CODE + len(code)] = code
    return bytes(data)


def report(device_id):
    return {"Network": {"Wi-Fi": {"Bus Type": "PCI", "Device ID": device_id}}}


class Patch(unittest.TestCase):
    def test_only_the_start_of_the_function_changes(self):
        original = front()
        patched = rtw89_awdl.patch(original)
        self.assertEqual(patched[CODE:CODE + 6], rtw89_awdl.REFUSE)
        self.assertEqual(patched[:CODE] + patched[CODE + 6:], original[:CODE] + original[CODE + 6:])
        self.assertEqual(rtw89_awdl.patch(patched), patched)

    def test_a_version_without_airdrop_is_left_alone(self):
        self.assertIsNone(rtw89_awdl.patch(front(name=b"_other")))

    def test_unexpected_code_is_not_touched(self):
        for data in (front(code=b"\x90" * 6), front(relocation=CODE + 2), b"", b"\xcf\xfa\xed\xfe", b"zip"):
            with self.subTest(data[:4]), self.assertRaises(ValueError):
                rtw89_awdl.patch(data)

    def test_a_kext_that_cannot_be_changed_stops_the_efi(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(RuntimeError):
            rtw89_awdl.patch_kext(folder)

    def test_the_file_is_changed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, rtw89_awdl.FRONT)
            os.makedirs(os.path.dirname(path))
            with open(path, "wb") as file:
                file.write(front())
            rtw89_awdl.patch_kext(folder)
            with open(path, "rb") as file:
                self.assertEqual(file.read(), rtw89_awdl.patch(front()))


class Cards(unittest.TestCase):
    def test_only_cards_without_channel_contexts(self):
        for device_id in ("10EC-A85A", "10EC-8852", "10EC-B851"):
            self.assertTrue(rtw89_awdl.is_needed(report(device_id)), device_id)
        for device_id in ("10EC-B852", "10EC-C852", "10EC-8922", "8086-2725"):
            self.assertFalse(rtw89_awdl.is_needed(report(device_id)), device_id)
        self.assertFalse(rtw89_awdl.is_needed({}))

    def test_the_kext_list_is_patched_and_the_bridge_left_out(self):
        for device_id, bridge in (("10EC-A85A", False), ("10EC-B852", True)):
            with self.subTest(device_id), tempfile.TemporaryDirectory() as folder:
                kext = os.path.join(folder, "AirPort_RTW89.kext")
                for path, name in ((kext, "AirPort_RTW89"),
                                   (os.path.join(kext, "Contents", "PlugIns", "AirPortRTW89Front.kext"), "AirPortRTW89Front"),
                                   (os.path.join(kext, "Contents", "PlugIns", "OwlyAirLinkBridge.kext"), "OwlyAirLinkBridge")):
                    os.makedirs(os.path.join(path, "Contents", "MacOS"))
                    with open(os.path.join(path, "Contents", "MacOS", name), "wb") as file:
                        file.write(front())
                    with open(os.path.join(path, "Contents", "Info.plist"), "w", encoding="utf-8") as file:
                        file.write('<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>x.{0}'
                                   '</string><key>CFBundleExecutable</key><string>{0}</string></dict></plist>'.format(name))
                maestro = kext_maestro.KextMaestro()
                next(k for k in maestro.kexts if k.name == "AirPort_RTW89").checked = True
                added = [k["BundlePath"].split("/")[-1] for k in maestro.load_kexts(report(device_id), "25.0.0", folder)]
                self.assertIn("AirPortRTW89Front.kext", added)
                self.assertEqual("OwlyAirLinkBridge.kext" in added, bridge)
                with open(os.path.join(kext, rtw89_awdl.FRONT), "rb") as file:
                    self.assertEqual(file.read() == front(), bridge)


if __name__ == "__main__":
    unittest.main()
