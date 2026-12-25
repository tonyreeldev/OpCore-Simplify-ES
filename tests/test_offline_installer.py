import gzip
import hashlib
import io
import os
import plistlib
import struct
import tempfile
import unittest
import zipfile
import zlib

from Scripts import disks_windows as windows
from Scripts import offline_installer as offline
from Scripts import usb_installer as ui

GB = 1024 ** 3
DATA = os.urandom(300_000)


class Server:
    """Answers Range requests; cuts the connection after `limit` bytes in total."""

    def __init__(self, data, limit=None):
        self.data, self.limit, self.served, self.requests = data, limit, 0, 0

    def __call__(self, url, headers):
        self.requests += 1
        start, end = (int(n) for n in headers["Range"][6:].split("-"))
        body = self.data[start:end + 1]
        if self.limit is not None:
            body = body[:max(0, self.limit - self.served)]
        self.served += len(body)
        response = io.BytesIO(body)
        response.status = 206
        return response


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "x.pkg")
        self.attempts, offline.ATTEMPTS = offline.ATTEMPTS, 1
        self.addCleanup(setattr, offline, "ATTEMPTS", self.attempts)

    def download(self, server, data=DATA):
        pieces = [(len(data[i:i + 50_000]), hashlib.sha256(data[i:i + 50_000]).digest()) for i in range(0, len(data), 50_000)]
        return offline.Download("u", pieces, self.path, opener=server)

    def test_complete_and_reused(self):
        self.download(Server(DATA)).run()
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), DATA)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["x.pkg", "x.pkg.ok"])
        again = Server(DATA)
        self.download(again).run()
        self.assertEqual(again.requests, 0)

    def test_resumes_after_a_cut(self):
        with self.assertRaises(RuntimeError):
            self.download(Server(DATA, limit=220_000)).run()
        self.assertFalse(os.path.exists(self.path))
        server = Server(DATA)
        self.download(server).run()
        self.assertLess(server.served, len(DATA))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), DATA)

    def test_wrong_content_is_never_accepted(self):
        with self.assertRaises(RuntimeError):
            self.download(Server(bytes(len(DATA)))).run()
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(self.download(Server(DATA)).ready())

    def test_chunklist(self):
        body = struct.pack("<4sIBBBxQQQ", b"CNKL", 36, 1, 1, 2, 2, 36, 108) + struct.pack("<I", 5) + b"a" * 32 + struct.pack("<I", 3) + b"b" * 32
        data = body + hashlib.sha256(body).digest()
        self.assertEqual(offline.parse_chunklist(data), [(5, b"a" * 32), (3, b"b" * 32)])
        with self.assertRaises(RuntimeError):
            offline.parse_chunklist(data[:50] + b"x" + data[51:])


def fake_package():
    """A tiny InstallAssistant.pkg: a xar that, like Apple's, is also a .dmg thanks to a trailer after its last member."""
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w") as z:
        boot, core = "AssetData/boot/", "System/Library/CoreServices/"
        z.writestr("AssetData/Restore/BaseSystem.dmg", b"base")
        z.writestr("AssetData/Restore/BaseSystem.chunklist", b"chunks")
        z.writestr(boot + "Firmware/" + core + "bootbase.efi", b"efi")
        z.writestr(boot + "System/Library/KernelCollections/BootKernelExtensions.kc", b"kc")
        z.writestr(boot + "SystemVersion.plist", plistlib.dumps({"ProductBuildVersion": "B", "ProductVersion": "26"}))
        z.writestr(boot + "BuildManifest.plist", plistlib.dumps({}))
        for name in ("BridgeVersion.plist", "BridgeVersion.bin", "PlatformSupport.plist"):
            z.writestr(boot + name, b"x")
    support = offline.hfs_writer.Volume("Shared Support")
    support.add_bytes(offline.ASSETS + "a.zip", bundle.getvalue())
    size = (support.data_size() + 4095) // 4096 * 4096
    image = io.BytesIO(bytes(size))
    support.write(image, size)
    image = image.getvalue()

    def cpio(name, mode, data=b""):
        raw = name.encode() + b"\0"
        return b"070707" + b"0" * 12 + b"%06o" % mode + b"0" * 35 + b"%06o" % len(raw) + b"%011o" % len(data) + raw + data
    app = "./Applications/Install macOS Test.app"
    payload = gzip.compress(cpio(app, 0o40755) + cpio(app + "/Contents/PkgInfo", 0o100644, b"APPL") + cpio("TRAILER!!!", 0))
    entry = ('<file><data><length>{1}</length><offset>{2}</offset><encoding style="application/octet-stream"/></data>'
             "<name>{0}</name></file>")
    toc = zlib.compress(("<xar><toc>" + entry.format("Payload", len(payload), 0)
                         + entry.format("SharedSupport.dmg", len(image), len(payload)) + "</toc></xar>").encode())
    package = struct.pack(">4sHHQQI", b"xar!", 28, 1, len(toc), 0, 1) + toc + payload
    table = bytearray(204) + struct.pack(">IIQQQQ", 1, 0, 0, size // 512, 0, size)
    struct.pack_into(">QQ", table, 8, 0, size // 512)
    struct.pack_into(">I", table, 200, 1)
    xml = plistlib.dumps({"resource-fork": {"blkx": [{"Name": "disk image (Apple_HFS : 1)", "Data": bytes(table)}]}})
    koly = bytearray(512)
    koly[:4] = b"koly"
    struct.pack_into(">Q", koly, 24, len(package))
    struct.pack_into(">QQ", koly, 216, len(package) + size, len(xml))
    return package + image + xml + koly


class InstallerVolumeTest(unittest.TestCase):
    def test_shared_support_is_the_whole_signed_package(self):
        package = fake_package()
        volume = offline.installer_volume(offline.images.file_window(io.BytesIO(package)))
        node = volume.find("Install macOS Test.app/Contents/SharedSupport/SharedSupport.dmg")
        self.assertEqual(node.size, len(package))
        self.assertEqual(b"".join(node.chunks()), package)
        self.assertEqual(b"".join(volume.find("BaseSystem/BaseSystem.dmg").chunks()), b"base")


class OfflineInstallerTest(unittest.TestCase):
    def catalog(self):
        def product(name, host="https://swcdn.apple.com"):
            return {"Packages": [{"URL": host + "/" + name + "/InstallAssistant.pkg", "Size": 5, "IntegrityDataURL": host + "/i"}],
                    "Distributions": {"English": "https://swdist.apple.com/" + name}}
        return {"Products": {n: product(n) for n in ("15.8.5", "26.7.5", "26.7.10", "27.3")}}

    @staticmethod
    def read_text(url):
        return "<key>BUILD</key>\n<string>B</string><key>VERSION</key><string>{}</string>".format(url.rsplit("/", 1)[1])

    def test_newest_of_the_chosen_major(self):
        self.assertEqual(offline.find_installer(25, self.catalog(), self.read_text)["version"], "26.7.10")
        self.assertEqual(offline.find_installer(24, self.catalog(), self.read_text)["version"], "15.8.5")
        self.assertIsNone(offline.find_installer(22, self.catalog(), self.read_text))

    def test_only_apple_servers(self):
        catalog = self.catalog()
        catalog["Products"]["26.7.10"]["Packages"][0]["URL"] = "https://apple.com.example.org/InstallAssistant.pkg"
        with self.assertRaises(RuntimeError):
            offline.find_installer(25, catalog, self.read_text)

    def test_versions(self):
        self.assertEqual([offline.product_major(d) for d in (20, 24, 25)], [11, 15, 26])
        self.assertEqual([offline.supported("{}.99.99".format(d)) for d in (19, 20, 25, 26)], [False, True, True, False])

    def test_manifest_keeps_intel_only(self):
        manifest = {"BuildIdentities": [
            {"ApChipID": "0x8012", "Manifest": {"Cryptex1,SystemOS": {}, "x86,EfiBoot": {}}},
            {"ApChipID": "0x8103", "Manifest": {"OS": {}}}]}
        kept = plistlib.loads(offline.filter_manifest(plistlib.dumps(manifest)))["BuildIdentities"]
        self.assertEqual([list(i["Manifest"]) for i in kept], [["x86,EfiBoot"]])

    def test_partition_script_guards_before_erasing(self):
        script = windows.partition_script({"Number": 3, "Size": 64 * GB, "SerialNumber": "AB'12"}, 20 * GB, "OC TAHOE")
        self.assertIn("-NewFileSystemLabel 'OC TAHOE'", script)
        guard = script.index("throw 'The selected disk changed")
        for destructive in ("Clear-Disk", "Set-Disk -Number 3 -PartitionStyle", "Remove-Partition", "New-Partition", "Format-Volume"):
            self.assertLess(guard, script.index(destructive))
        self.assertIn("'AB''12'", script)
        self.assertIn(windows.APPLE_HFS, script)

    def test_disk_writer_stays_inside_and_detects_corruption(self):
        backing = io.BytesIO(bytes(40_000))
        disk = offline.HashingDisk(backing, 8192, 16384)
        disk.write(b"a" * 8192)
        disk.write(b"b" * 8192)
        with self.assertRaises(RuntimeError):
            disk.write(b"c")
        disk.verify()
        self.assertEqual(backing.getvalue()[:8192], bytes(8192))
        backing.seek(9000)
        backing.write(b"x")
        with self.assertRaises(RuntimeError):
            disk.verify()

    def test_small_usb_is_refused_before_formatting(self):
        installer = ui.USBInstaller()
        with tempfile.TemporaryDirectory() as tmp:
            installer.offline_dir = tmp
            package = os.path.join(tmp, "p.pkg")
            open(package, "wb").close()
            info = {"version": "26", "build": "B", "url": "u", "size": 0, "pieces": [], "path": package}
            installer.offline_info = lambda version: info
            installer.u.progress_bar = lambda *a, **k: None
            installer._run_offline_writer = lambda *a: self.fail("se formateó el USB")
            originals = offline.Download.run, offline.installer_volume
            offline.Download.run = lambda self: self.path
            volume = offline.hfs_writer.Volume("X")
            volume.add_file("big", 20 * GB, lambda: ())
            offline.installer_volume = lambda window: volume
            try:
                with self.assertRaisesRegex(RuntimeError, "No se borró nada"):
                    installer.write_offline_installer({"Number": 1, "Size": 16 * GB}, tmp, "25.0.0")
            finally:
                offline.Download.run, offline.installer_volume = originals


if __name__ == "__main__":
    unittest.main()
