"""Full, offline macOS installer USB made from Windows, laid out as Apple's createinstallmedia does.

InstallAssistant.pkg (12-18 GB, from Apple's catalog) holds everything. The USB gets a FAT32 partition for the
OpenCore EFI and an HFS+ one that OpenCore boots straight into the installer: no recovery, network or Terminal.

Run as a script (elevated, by OfflineInstaller) it formats the USB and writes that HFS+ partition.
"""
import concurrent.futures
import gzip
import hashlib
import http.client
import io
import json
import os
import plistlib
import re
import struct
import sys
import threading
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from Scripts import apple_images as images
from Scripts import hfs_writer
from Scripts import resource_fetcher

CATALOG_URL = ("https://swscan.apple.com/content/catalogs/others/index-26-15-14-13-12-10.16-10.15-10.14-10.13-10.12-"
               "10.11-10.10-10.9-mountainlion-lion-snowleopard-leopard.merged-1.sucatalog.gz")
FIRST_DARWIN, LAST_DARWIN = 20, 25  # Big Sur to Tahoe: the versions with InstallAssistant.pkg and Intel support
MIB = 1024 ** 2
THREADS = 6
ATTEMPTS = 8
EFI_PARTITION = 2048 * MIB
SPARE = 512 * MIB  # room the installer may want for its own files
SLACK = 64 * MIB  # partition tables and alignment
ASSETS = "com_apple_MobileAsset_MacSoftwareUpdate/"
CORE = "System/Library/CoreServices/"
APPLE_HFS = "{48465300-0000-11AA-AA11-00306543ECAC}"


def supported(macos_version):
    return FIRST_DARWIN <= int(macos_version.split(".")[0]) <= LAST_DARWIN


def product_major(darwin):
    return darwin - 9 if darwin < 25 else darwin + 1


def _version_key(version):
    return tuple(int(part) for part in re.findall(r"\d+", version))


def _open_url(url, headers=None, timeout=60):
    request = urllib.request.Request(url, headers=dict({"User-Agent": "OpCore-Simplify"}, **(headers or {})))
    return urllib.request.urlopen(request, timeout=timeout, context=resource_fetcher.get_ssl_context())


def _https(url):
    if not re.match(r"https?://[\w.-]+\.apple\.com/", url):
        raise RuntimeError("El catálogo apunta a un servidor que no es de Apple: {}".format(url))
    return re.sub(r"^http:", "https:", url)


def find_installer(darwin, catalog, read_text):
    """Newest InstallAssistant.pkg of a macOS major version in Apple's software update catalog."""
    major = product_major(darwin)
    best = None
    for product in catalog.get("Products", {}).values():
        package = next((p for p in product.get("Packages", []) if p.get("URL", "").endswith("/InstallAssistant.pkg")), None)
        distribution = product.get("Distributions", {}).get("English") or product.get("Distributions", {}).get("en")
        if not package or not distribution or not package.get("IntegrityDataURL"):
            continue
        text = read_text(_https(distribution))
        info = {key: (re.search(r"<key>{}</key>\s*<string>([^<]+)</string>".format(key), text) or [None, ""])[1]
                for key in ("VERSION", "BUILD")}
        if not info["VERSION"] or _version_key(info["VERSION"])[0] != major:
            continue
        candidate = {"version": info["VERSION"], "build": info["BUILD"], "url": _https(package["URL"]),
                     "size": int(package["Size"]), "integrity": _https(package["IntegrityDataURL"])}
        if best is None or _version_key(candidate["version"]) > _version_key(best["version"]):
            best = candidate
    return best


def latest_installer(macos_version):
    with _open_url(CATALOG_URL) as response:
        data = response.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)

    def read_text(url):
        with _open_url(url) as response:
            return response.read().decode("utf-8", "replace")
    found = find_installer(int(macos_version.split(".")[0]), plistlib.loads(data), read_text)
    if not found:
        raise RuntimeError("Apple no ofrece ahora mismo el instalador completo de esa versión.")
    return found


def parse_chunklist(data):
    """[(size, sha256)] from Apple's integrityDataV1, which covers the whole file.

    The catalog's own Digest cannot be used for that: it is only the SHA-1 of the package's table of contents.
    """
    magic, header, version, chunk_method, signature_method, count, first, signature = struct.unpack_from("<4sIBBBxQQQ", data, 0)
    if magic != b"CNKL" or (version, chunk_method, signature_method) != (1, 1, 2) or signature != first + count * 36:
        raise RuntimeError("Apple cambió el formato de sus datos de comprobación.")
    if hashlib.sha256(data[:signature]).digest() != data[signature:signature + 32]:
        raise RuntimeError("Los datos de comprobación de Apple llegaron dañados. Vuelve a intentarlo.")
    return [(struct.unpack_from("<I", data, first + i * 36)[0], data[first + i * 36 + 4:first + i * 36 + 36]) for i in range(count)]


class Download:
    """Downloads a big file in verified pieces, remembering the finished ones so it can be stopped and resumed."""

    def __init__(self, url, pieces, path, progress=None, opener=_open_url):
        self.url, self.path, self.progress, self.opener = url, path, progress, opener
        self.pieces, position = [], 0
        for size, digest in pieces:
            self.pieces.append((position, size, digest))
            position += size
        self.size = position
        self.key = hashlib.sha256(b"".join(digest for _, digest in pieces)).hexdigest()
        self.part, self.state = path + ".part", path + ".part.json"
        self.lock, self.stopped = threading.Lock(), threading.Event()
        self.total = 0

    def _done_pieces(self):
        try:
            with open(self.state, encoding="utf-8") as f:
                state = json.load(f)
            if state["key"] == self.key and os.path.getsize(self.part) == self.size:
                return set(state["done"])
        except (OSError, ValueError, KeyError):
            pass
        return set()

    def ready(self):
        """True if the verified file is already here."""
        try:
            with open(self.path + ".ok", encoding="utf-8") as f:
                return f.read() == self.key and os.path.getsize(self.path) == self.size
        except OSError:
            return False

    def missing_bytes(self):
        """Disk space still to be taken; a started .part already has its full size."""
        return 0 if self.ready() or self._done_pieces() else self.size

    def run(self):
        if self.ready():
            return self.path
        done = self._done_pieces()
        if not done:
            with open(self.part, "wb") as f:
                f.truncate(self.size)
        self.total = sum(self.pieces[index][1] for index in done)
        with open(self.part, "r+b") as out, concurrent.futures.ThreadPoolExecutor(THREADS) as pool:
            jobs = [pool.submit(self._piece, index, out, done) for index in range(len(self.pieces)) if index not in done]
            try:
                for job in concurrent.futures.as_completed(jobs):
                    job.result()
            except BaseException:
                self.stopped.set()
                for job in jobs:
                    job.cancel()
                raise
        os.replace(self.part, self.path)
        os.remove(self.state)
        with open(self.path + ".ok", "w", encoding="utf-8") as f:
            f.write(self.key)
        return self.path

    def _piece(self, index, out, done):
        start, size, digest = self.pieces[index]
        for attempt in range(1, ATTEMPTS + 1):
            if self.stopped.is_set():
                return
            try:
                with self.opener(self.url, {"Range": "bytes={}-{}".format(start, start + size - 1)}) as response:
                    if response.status != 206:
                        raise OSError("el servidor respondió {}".format(response.status))
                    data = response.read()
                if len(data) != size:
                    raise OSError("la conexión se cortó")
                if hashlib.sha256(data).digest() != digest:
                    raise OSError("llegó un trozo dañado")
                break
            except (OSError, http.client.HTTPException) as e:
                if attempt == ATTEMPTS:
                    raise RuntimeError("Se cortó la descarga ({}). Vuelve a intentarlo: seguirá donde quedó.".format(e))
                self.stopped.wait(min(30, 2 ** attempt))
        with self.lock:
            out.seek(start)
            out.write(data)
            out.flush()
            done.add(index)
            self.total += size
            with open(self.state + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"key": self.key, "done": sorted(done)}, f)
            os.replace(self.state + ".tmp", self.state)
            if self.progress:
                self.progress(self.total, self.size)


def fetch_pieces(info):
    with _open_url(info["integrity"]) as response:
        pieces = parse_chunklist(response.read())
    if sum(size for size, _ in pieces) != info["size"]:
        raise RuntimeError("Los datos de comprobación de Apple no corresponden a este instalador.")
    return pieces


def _stream(open_source, size, step=4 * MIB):
    def chunks():
        with open_source() as source:
            left = size
            while left:
                data = source.read(min(step, left))
                if not data:
                    return
                left -= len(data)
                yield data
    return chunks


def _checked(chunks, sha1):
    def checked():
        digest = hashlib.sha1()
        for data in chunks():
            digest.update(data)
            yield data
        if digest.hexdigest() != sha1:
            raise images.ImageError("El sistema base de macOS está dañado.")
    return checked


def filter_manifest(data):
    """Keep only the Intel (T2 and legacy) identities, without cryptexes, as createinstallmedia does."""
    manifest = plistlib.loads(data)
    kept = []
    for identity in manifest.get("BuildIdentities", []):
        if identity.get("ApChipID") == "0x8012":
            identity["Manifest"] = {k: v for k, v in identity.get("Manifest", {}).items() if not k.startswith("Cryptex1,")}
            kept.append(identity)
    manifest["BuildIdentities"] = kept
    return plistlib.dumps(manifest)


def installer_volume(package):
    """hfs_writer.Volume with the same files createinstallmedia puts on a USB. package: Window of InstallAssistant.pkg"""
    members = images.xar_members(package)
    # The package is itself a .dmg, and Apple's postinstall links all of it as SharedSupport.dmg: the installer checks
    # its signature and calls itself damaged if it only finds the inner image.
    partitions = [window for name, window in images.udif_partitions(package) if "Apple_HFS" in name]
    support = images.HFSPlus(partitions[0])
    bundle = next((p for p in support.entries if p.startswith(ASSETS) and p.endswith(".zip")), None)
    if not bundle:
        raise images.ImageError("El instalador no trae el paquete de macOS esperado.")
    update = zipfile.ZipFile(io.BufferedReader(support.open(bundle), MIB))

    def boot(path):
        return update.read("AssetData/boot/" + path)
    system = plistlib.loads(boot("SystemVersion.plist"))

    apps = [(path[len("./Applications/"):], mode, data) for path, mode, data in images.cpio_entries(images.payload_data(members["Payload"][0]))
            if path.startswith("./Applications/")]
    app = apps[0][0].split("/")[0]
    title = app[:-len(".app")]
    volume = hfs_writer.Volume(title)
    for path, mode, data in apps:
        kind = mode & 0o170000
        if kind == hfs_writer.DIRECTORY:
            volume.add_dir(path, mode)
        elif kind == hfs_writer.SYMLINK:
            volume.add_symlink(path, data)
        elif kind == hfs_writer.REGULAR:
            volume.add_bytes(path, data, mode)
        if path == app + "/Contents/Resources/ProductPageIcon.icns":
            volume.add_bytes(".VolumeIcon.icns", data)
    volume.add_file(app + "/Contents/SharedSupport/SharedSupport.dmg", package.size,
                    _stream(lambda: images.sub_window(package, 0, package.size), package.size))

    names = set(update.namelist())
    if "AssetData/Restore/BaseSystem.dmg" in names:
        info = update.getinfo("AssetData/Restore/BaseSystem.dmg")
        volume.add_file("BaseSystem/BaseSystem.dmg", info.file_size, _stream(lambda: update.open(info), info.file_size))
    else:
        patch = "AssetData/payloadv2/basesystem_patches/x86_64BaseSystem.dmg"
        if patch not in names:
            raise images.ImageError("El instalador no trae el sistema base para Intel.")

        def base_system():
            with update.open(patch) as stream:
                yield from images.bxdiff_replacement(stream)[2]
        with update.open(patch) as stream:
            size, sha1, _ = images.bxdiff_replacement(stream)
        volume.add_file("BaseSystem/BaseSystem.dmg", size, _checked(base_system, sha1))
    volume.add_bytes("BaseSystem/BaseSystem.chunklist", update.read("AssetData/Restore/BaseSystem.chunklist"))

    volume.add_bytes(CORE + "boot.efi", boot("Firmware/System/Library/CoreServices/bootbase.efi"))
    for name in ("BridgeVersion.plist", "BridgeVersion.bin", "PlatformSupport.plist", "SystemVersion.plist"):
        volume.add_bytes(CORE + name, boot(name))
    kernel = "System/Library/KernelCollections/BootKernelExtensions.kc"
    volume.add_bytes(kernel, boot(kernel))
    manifests = "AssetData/boot/Firmware/Manifests/InstallerBoot/"
    for name in sorted(names):
        if name.startswith(manifests) and not name.endswith("/"):
            volume.add_bytes(name[len(manifests):], update.read(name))
    volume.add_bytes("usr/standalone/i386/SecureBoot.bundle/Contents/Resources/BuildManifest.plist",
                     filter_manifest(boot("BuildManifest.plist")))
    volume.add_dir("restore")
    volume.add_bytes("Library/Preferences/SystemConfiguration/com.apple.Boot.plist",
                     plistlib.dumps({"Kernel Flags": "root-dmg=file:///BaseSystem/BaseSystem.dmg"}))
    volume.add_bytes(".IAPhysicalMedia", plistlib.dumps({
        "AppName": app, "ProductBuildVersion": system["ProductBuildVersion"], "ProductVersion": system["ProductVersion"]}))
    volume.add_bytes(".metadata_never_index", b"")
    volume.add_bytes(CORE + ".disk_label.contentDetails", title.encode())  # the name OpenCore shows
    volume.set_boot_file(CORE + "boot.efi")
    return volume


def partition_size(volume):
    return (volume.data_size() + SPARE + MIB - 1) // MIB * MIB


def usb_size_needed(volume):
    return EFI_PARTITION + partition_size(volume) + SLACK


class HashingDisk:
    """Raw disk (or image) writer that remembers a hash of every write, to read it all back afterwards."""

    def __init__(self, f, offset, size):
        self.f, self.offset, self.size = f, offset, size
        self.position, self.hashes = 0, {}

    def tell(self):
        return self.position

    def seek(self, position):
        self.position = position

    def write(self, data):
        if self.position < 0 or self.position + len(data) > self.size:
            raise RuntimeError("Se intentó escribir fuera de la partición.")
        self.f.seek(self.offset + self.position)
        view = memoryview(data)
        while view:
            view = view[self.f.write(view):]
        self.hashes[self.position] = (len(data), hashlib.sha1(data).digest())
        self.position += len(data)

    def verify(self, progress=None):
        total, done = sum(length for length, _ in self.hashes.values()), 0
        for position, (length, digest) in sorted(self.hashes.items()):
            self.f.seek(self.offset + position)
            data = bytearray()
            while len(data) < length:
                piece = self.f.read(length - len(data))
                if not piece:
                    break
                data += piece
            if hashlib.sha1(data).digest() != digest:
                raise RuntimeError("El USB no devolvió los mismos datos que se escribieron: está dañado. Usa otro USB.")
            done += length
            if progress:
                progress(done, total)


def write_partition(package_path, target, offset, size, progress):
    """progress(stage, done, total), stage 'write' or 'verify'."""
    with open(package_path, "rb") as package:
        volume = installer_volume(images.file_window(package))
        with open(target, "r+b", buffering=0) as raw:
            disk = HashingDisk(raw, offset, size)
            volume.write(disk, size, lambda done, total: progress("write", done, total))
            os.fsync(raw.fileno())
        with open(target, "rb", buffering=0) as raw:  # a new handle, so the check does not use our own buffers
            disk.f = raw
            disk.verify(lambda done, total: progress("verify", done, total))


def partition_script(disk, mac_size):
    """PowerShell that erases exactly this USB and prints {letter, offset, size} as JSON."""
    from Scripts import usb_installer
    number = int(disk["Number"])
    return "\n".join(usb_installer.guard_lines(disk) + [
        "if ((Get-Disk -Number {0}).PartitionStyle -eq 'RAW') {{ Initialize-Disk -Number {0} -PartitionStyle GPT }}".format(number),
        # Clearing a pendrive often leaves it as an empty MBR disk; the installer needs GPT.
        "if ((Get-Disk -Number {0}).PartitionStyle -ne 'GPT') {{ Set-Disk -Number {0} -PartitionStyle GPT }}".format(number),
        "if ((Get-Disk -Number {}).PartitionStyle -ne 'GPT') {{ throw 'Windows no pudo preparar el USB en formato GPT.' }}".format(number),
        "Get-Partition -DiskNumber {0} -ErrorAction SilentlyContinue | Remove-Partition -Confirm:$false".format(number),
        "$p = New-Partition -DiskNumber {} -Size {} -AssignDriveLetter".format(number, EFI_PARTITION),
        "$null = Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel 'OPENCORE' -Confirm:$false",
        "$m = New-Partition -DiskNumber {} -Size {} -GptType '{}'".format(number, int(mac_size), APPLE_HFS),
        "$l = (Get-Partition -DiskNumber {} -PartitionNumber $p.PartitionNumber).DriveLetter".format(number),
        "@{ letter = \"$l\"; offset = $m.Offset; size = $m.Size } | ConvertTo-Json -Compress",
    ])


class StatusFile:
    """Progress of the elevated process, read by the one that started it."""

    def __init__(self, path):
        self.path, self.last = path, 0

    def write(self, force=True, **status):
        if not force and time.monotonic() - self.last < 0.5:
            return
        self.last = time.monotonic()
        for _ in range(20):
            try:
                with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(status, f)
                os.replace(self.path + ".tmp", self.path)
                return
            except PermissionError:
                time.sleep(0.05)  # the reader or an antivirus has it open


def read_status(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main(job_path):
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    status = StatusFile(job["status"])
    try:
        from Scripts import run
        status.write(stage="format")
        out, err, code = run.Run().run({"args": [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
            partition_script(job["disk"], job["mac_size"])]})
        if code != 0:
            raise RuntimeError("Falló el formateo: {}".format((err or out or "código {}".format(code)).strip()))
        made = json.loads(out.strip().splitlines()[-1])
        if int(made["size"]) < job["mac_size"]:
            raise RuntimeError("Windows creó una partición más pequeña de lo pedido.")
        write_partition(job["package"], r"\\.\PhysicalDrive{}".format(int(job["disk"]["Number"])), int(made["offset"]),
                        int(job["mac_size"]), lambda stage, done, total: status.write(
                            force=done == total, stage=stage, done=done, total=total))
        status.write(stage="done", letter=made["letter"])
        return 0
    except BaseException as e:
        status.write(stage="error", message=str(e) or type(e).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
