import os
import plistlib
import re
import subprocess
import sys
import tempfile
import unittest

from Scripts import disks_mac as mac

GB = 1024 ** 3


def info(**changes):
    return dict({"DeviceIdentifier": "disk4", "WholeDisk": True, "BusProtocol": "USB", "WritableMedia": True, "SystemImage": False,
                 "TotalSize": 32 * GB, "MediaName": "DataTraveler"}, **changes)


class DescribeTest(unittest.TestCase):
    def test_only_safe_usb_disks_are_offered(self):
        self.assertEqual(mac.describe(info(), 7, {"disk0"}),
                         {"Number": 4, "FriendlyName": "DataTraveler", "Size": 32 * GB, "RegistryID": 7})
        for bad in (info(BusProtocol="PCI-Express"), info(BusProtocol="Disk Image"), info(WholeDisk=False),
                    info(WritableMedia=False), info(TotalSize=2 * GB)):
            self.assertIsNone(mac.describe(bad, 7, {"disk0"}))
        self.assertIsNone(mac.describe(info(), 7, {"disk4"}))  # macOS running from a USB
        self.assertIsNone(mac.describe(info(), None, {"disk0"}))


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.commands = []
        for name in ("_read", "_run", "_screen_locked"):
            self.addCleanup(setattr, mac, name, getattr(mac, name))
        mac._run = lambda args: self.commands.append(args) or (b"", "", 0)
        mac._screen_locked = lambda: False

    def test_changed_disk_is_never_touched(self):
        chosen = mac.describe(info(), 7, set())
        for now in (None, dict(chosen, RegistryID=8), dict(chosen, Size=64 * GB)):
            mac._read = lambda name, bus: now
            with self.assertRaisesRegex(RuntimeError, "No se borró nada"):
                mac.prepare_offline(chosen, GB, "OC TAHOE")
            self.assertIn("No se borró nada", mac.format_usb(chosen, None, "OC TAHOE")[1])
        self.assertEqual(self.commands, [])


class LockedScreenTest(unittest.TestCase):
    def test_waits_for_the_screen_before_touching_the_disk(self):
        for name in ("_screen_locked", "_info", "_run", "time"):
            self.addCleanup(setattr, mac, name, getattr(mac, name))
        events, locked = [], [True, True, True, False]
        mac._screen_locked = lambda: locked.pop(0)
        mac.time = type("Clock", (), {"sleep": staticmethod(lambda seconds: events.append("wait"))})
        mac._run = lambda args: events.append(args[1]) or (b"", "", 0)
        mac._info = lambda name: {"MountPoint": "/Volumes/X"}
        self.assertEqual(mac._mount("disk4s1"), "/Volumes/X")
        self.assertEqual(events, ["wait", "wait", "mount"])


@unittest.skipUnless(sys.platform == "darwin", "solo en macOS")
class ImageTest(unittest.TestCase):
    """Real diskutil and raw writes, only on a disk image made here."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        path = os.path.join(self.tmp, "usb")
        subprocess.run(["hdiutil", "create", "-size", "20g", "-type", "SPARSE", "-layout", "NONE", "-o", path],
                       check=True, stdout=subprocess.DEVNULL)
        out = subprocess.run(["hdiutil", "attach", "-nomount", path + ".sparseimage"], check=True, stdout=subprocess.PIPE).stdout
        self.device = re.match(r"/dev/disk\d+", out.decode()).group(0)
        self.addCleanup(subprocess.run, ["hdiutil", "detach", "-force", self.device], stdout=subprocess.DEVNULL)
        self.disk = mac._read(self.device[len("/dev/"):], bus="Disk Image")

    def test_images_and_system_disk_are_not_listed(self):
        numbers = {"disk{}".format(d["Number"]) for d in mac.list_disks()}
        self.assertFalse(numbers & (mac.system_disks() | {self.device[len("/dev/"):]}))
        with self.assertRaisesRegex(RuntimeError, "No se borró nada"):
            mac.guard(self.disk)

    def test_online_usb(self):
        folder, error = mac.format_usb(self.disk, None, "OC MONTEREY", bus="Disk Image")
        self.assertIsNone(error)
        with open(os.path.join(folder, "x"), "w") as f:
            f.write("ok")
        part = mac._info(folder)
        self.assertEqual(part["VolumeName"], "OC MONTEREY")
        self.assertEqual((part["FilesystemType"], part["PartitionMapPartitionOffset"] > 0), ("msdos", True))

    def test_offline_usb(self):
        from Scripts import offline_installer as offline
        from tests.test_offline_installer import fake_package
        package = os.path.join(self.tmp, "p.pkg")
        with open(package, "wb") as f:
            f.write(fake_package())
        made = mac.prepare_offline(self.disk, 10 * GB, "OC TAHOE", bus="Disk Image")
        self.assertTrue(made["device"].startswith("/dev/r" + self.device[len("/dev/"):] + "s"))
        self.assertEqual(mac._info(made["efi"])["VolumeName"], "OC TAHOE")
        stages = []
        offline.write_partition(package, made["device"], made["offset"], made["size"], lambda stage, *a: stages.append(stage))
        self.assertEqual(set(stages), {"write", "verify"})
        block = made["device"].replace("rdisk", "disk")
        subprocess.run(["diskutil", "unmount", "force", block], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        check = subprocess.run(["/sbin/fsck_hfs", "-fn", made["device"]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(check.returncode, 0, check.stdout.decode())
        folder = mac._mount(block)
        app = os.path.join(folder, "Install macOS Test.app/Contents")
        with open(os.path.join(app, "SharedSupport/SharedSupport.dmg"), "rb") as copy, open(package, "rb") as original:
            self.assertEqual(copy.read(), original.read())
        with open(os.path.join(folder, ".IAPhysicalMedia"), "rb") as f:
            self.assertEqual(plistlib.load(f)["ProductVersion"], "26")
        with open(os.path.join(mac.efi_folder(made["efi"]), "x"), "w") as f:
            f.write("ok")


if __name__ == "__main__":
    unittest.main()
