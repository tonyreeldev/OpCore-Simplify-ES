"""USB drives on macOS, through diskutil. disks_windows.py has the same functions for Windows."""
import os
import plistlib
import re
import shlex
import subprocess
import sys
import time

MIN_DISK_SIZE = 4 * 1024 ** 3
EFI_PARTITION = 2048 * 1024 ** 2
EXTRA_SPACE = 256 * 1024 ** 2  # diskutil leaves 128 MiB free after an HFS+ partition
MAX_FAT = 16 * 1024 ** 3  # plenty for EFI + recovery, and the same size as on Windows
BLOCK = 4096
# macOS mounts the new volume as soon as its writer closes the disk, and mounting changes it: check it before closing.
# Raw devices are not cached, so the same handle still reads what is really on the USB.
REOPEN_TO_VERIFY = False
ADMIN_NOTICE = "macOS puede pedir tu contraseña de administrador para escribir el USB."
USB = "USB"  # BusProtocol of the only disks that may be erased


def _run(args):
    done = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return done.stdout, (done.stderr or done.stdout).decode("utf-8", "replace").strip(), done.returncode


def _plist(args):
    out, error, code = _run(args)
    if code != 0:
        raise RuntimeError(error or "Falló {}.".format(args[0]))
    return plistlib.loads(out)


def _info(target):
    return _plist(["/usr/sbin/diskutil", "info", "-plist", target])


def _whole(identifier):
    return re.match(r"(?:/dev/)?(disk\d+)", identifier).group(1)


def system_disks():
    """Physical disks behind the running macOS."""
    info = _info("/")
    stores = [store["APFSPhysicalStore"] for store in info.get("APFSPhysicalStores") or []]
    return {_whole(name) for name in stores + [info["ParentWholeDisk"]]}


def _registry_ids():
    """The kernel gives every disk a new ID when it is connected, so it tells apart two identical USB drives."""
    media = _plist(["/usr/sbin/ioreg", "-a", "-r", "-d", "1", "-c", "IOMedia"])
    return {entry.get("BSD Name"): entry.get("IORegistryEntryID") for entry in media}


def describe(info, registry_id, system, bus=USB):
    """The disk as the wizard uses it, or None if it must not be erased."""
    name = info.get("DeviceIdentifier") or ""
    size = info.get("TotalSize") or info.get("Size") or 0
    # Not info["Internal"]: on a hackintosh the ports of the computer can be reported as internal.
    if (not info.get("WholeDisk") or info.get("BusProtocol") != bus or name in system or info.get("SystemImage")
            or not info.get("WritableMedia") or size < MIN_DISK_SIZE or not registry_id):
        return None
    return {"Number": int(name[len("disk"):]), "FriendlyName": (info.get("MediaName") or "").strip() or "USB",
            "Size": size, "RegistryID": registry_id}


def _read(name, bus=USB):
    return describe(_info(name), _registry_ids().get(name), system_disks(), bus)


def list_disks():
    listed = _plist(["/usr/sbin/diskutil", "list", "-plist", "physical"])
    found = (_read(name) for name in listed.get("WholeDisks", []))
    return [disk for disk in found if disk]


def guard(disk, bus=USB):
    """Reads the disk again right before erasing: if it was swapped or renumbered, nothing is touched."""
    name = "disk{}".format(int(disk["Number"]))
    try:
        current = _read(name, bus)
    except (RuntimeError, plistlib.InvalidFileException):
        current = None
    if not current or any(current[key] != disk.get(key) for key in ("Size", "RegistryID")):
        raise RuntimeError("El disco elegido cambió o se desconectó. No se borró nada.")
    return name


def is_admin():
    return os.geteuid() == 0


def _screen_locked():
    root = _plist(["/usr/sbin/ioreg", "-a", "-n", "Root", "-d", "1"])
    return any(user.get("CGSSessionScreenIsLocked") for user in root.get("IOConsoleUsers") or [])


def _wait_unlocked():
    """With the screen locked, macOS ejects any disk that is about to be mounted."""
    if _screen_locked():
        print("Desbloquea la pantalla: con ella bloqueada, macOS expulsa el USB. Esperando...", flush=True)
        while _screen_locked():
            time.sleep(1)


def _partition(disk, layout, bus):
    """layout: (format, name, size) of each partition. -noEFI: same layout as on Windows, without a hidden partition."""
    _wait_unlocked()  # diskutil mounts what it formats
    name = guard(disk, bus)
    arguments = [part for partition in layout for part in partition]
    _, error, code = _run(["/usr/sbin/diskutil", "partitionDisk", "-noEFI", name, str(len(layout)), "GPT"] + arguments)
    if code != 0:
        raise RuntimeError("Falló el formateo: {}".format(error))
    return name


def _mount(name):
    _wait_unlocked()
    _, error, code = _run(["/usr/sbin/diskutil", "mount", name])
    folder = _info(name).get("MountPoint")
    if code != 0 or not folder:
        raise RuntimeError("No se pudo abrir el USB: {}".format(error))
    return folder


def format_usb(disk, work_dir, label, bus=USB):
    """One FAT32 partition. Returns (folder, error)."""
    layout = [("MS-DOS FAT32", label, "R")]
    if disk["Size"] > MAX_FAT + EXTRA_SPACE:
        layout = [("MS-DOS FAT32", label, "{}B".format(MAX_FAT)), ("Free Space", "-", "R")]
    try:
        return _mount(_partition(disk, layout, bus) + "s1"), None
    except RuntimeError as e:
        return None, str(e)


def start_elevated(script, job_path):
    """Runs a Python script as administrator; the returned process ends when it does."""
    # -B: as root it would leave __pycache__ folders the user could not delete.
    command = " ".join(shlex.quote(part) for part in (sys.executable, "-I", "-B", script, job_path))
    return subprocess.Popen(["/usr/bin/osascript", "-e", "on run argv", "-e",
                             "do shell script (item 1 of argv) with prompt (item 2 of argv) with administrator privileges",
                             "-e", "end run", command, "OpCore Simplify necesita permiso para borrar y escribir el USB elegido."],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def prepare_offline(disk, mac_size, label, bus=USB):
    """Erases the USB and makes both partitions. Runs elevated. device, offset and size say where HFS+ goes."""
    name = _partition(disk, [("MS-DOS FAT32", label, "{}B".format(EFI_PARTITION)), ("HFS+", "MACOS", "R")], bus)
    # Both unmounted: HFS+ is about to be overwritten, and the user has to mount the other one to be able to write in it.
    for part in ("s1", "s2"):
        _, error, code = _run(["/usr/sbin/diskutil", "unmount", "force", name + part])
        if code != 0 and _info(name + part).get("MountPoint"):
            raise RuntimeError("No se pudo preparar el USB: {}".format(error))
    mac = _info(name + "s2")
    # The volume must fill its partition: HFS+ keeps a copy of its header at the very end.
    size = mac["TotalSize"] // BLOCK * BLOCK
    if mac.get("Content") != "Apple_HFS" or size < mac_size:
        raise RuntimeError("macOS creó una partición más pequeña de lo pedido.")
    return {"device": "/dev/r{}s2".format(name), "offset": 0, "size": size, "efi": name + "s1"}


def efi_folder(efi):
    return _mount(efi)
