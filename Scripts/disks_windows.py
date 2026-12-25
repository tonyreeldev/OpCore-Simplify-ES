"""USB drives on Windows, through PowerShell. disks_mac.py has the same functions for macOS."""
import json
import os
import re
import subprocess
import sys
import time

from Scripts import run

MIN_DISK_SIZE = 4 * 1024 ** 3
EFI_PARTITION = 2048 * 1024 ** 2
EXTRA_SPACE = 0
APPLE_HFS = "{48465300-0000-11AA-AA11-00306543ECAC}"
REOPEN_TO_VERIFY = True  # a new handle, so the check does not use our own buffers
ADMIN_NOTICE = "Windows pedirá permiso de administrador (UAC) para formatear."


def usable_disks(disks):
    # ConvertTo-Json gives a dict for one disk, a list for several, nothing for none.
    if isinstance(disks, dict):
        disks = [disks]
    return [
        d for d in disks or []
        if d.get("BusType") == "USB" and not d.get("IsBoot") and not d.get("IsSystem")
        and (d.get("Size") or 0) >= MIN_DISK_SIZE
    ]


def guard_lines(disk):
    """Checks the disk is still the chosen one and wipes it."""
    number = int(disk["Number"])
    size = int(disk["Size"])
    serial = str(disk.get("SerialNumber") or "").strip().replace("'", "''")
    # The guard re-reads the disk right before erasing: if it was swapped or renumbered, nothing is touched.
    return [
        "$ErrorActionPreference = 'Stop'",
        "$d = Get-Disk -Number {}".format(number),
        "if ($d.BusType -ne 'USB' -or $d.IsBoot -or $d.IsSystem -or $d.Size -ne {} -or \"$($d.SerialNumber)\".Trim() -ne '{}') {{ throw 'The selected disk changed. Nothing was erased.' }}".format(size, serial),
        "if ($d.IsReadOnly) { throw 'The disk is read-only.' }",
        "if ($d.IsOffline) {{ Set-Disk -Number {} -IsOffline $false }}".format(number),
        "if ($d.PartitionStyle -ne 'RAW') {{ Clear-Disk -Number {} -RemoveData -RemoveOEM -Confirm:$false }}".format(number),
    ]


def format_script(disk, label):
    number = int(disk["Number"])
    return "\n".join(guard_lines(disk) + [
        "Initialize-Disk -Number {} -PartitionStyle GPT".format(number),
        # FAT32 volumes over 32 GB cannot be created by Windows; 16 GB is plenty for EFI + recovery.
        "$size = [Math]::Min(16GB, (Get-Disk -Number {}).LargestFreeExtent)".format(number),
        "$p = New-Partition -DiskNumber {} -Size $size -AssignDriveLetter".format(number),
        "$null = Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel '{}' -Confirm:$false".format(label),
        "(Get-Partition -DiskNumber {} -PartitionNumber $p.PartitionNumber).DriveLetter".format(number),
    ])


def parse_drive_letter(output):
    match = re.search(r"^\s*([A-Za-z])\s*$", output or "", re.MULTILINE)
    return match.group(1).upper() if match else None


def elevated_wrapper(script, out_file, err_file):
    """Wrap a script so an elevated (UAC) PowerShell writes its result to files we can read back."""
    q = lambda path: path.replace("'", "''")
    return "\n".join([
        "try {",
        "  $r = & {",
        script,
        "  }",
        "  $r | Out-File -Encoding ascii '{}'".format(q(out_file)),
        "} catch {",
        "  $_ | Out-File -Encoding utf8 '{}'".format(q(err_file)),
        "  exit 1",
        "}",
    ])


def powershell(script):
    return run.Run().run({"args": ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]})


def is_admin():
    import ctypes
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def format_disk(disk, work_dir, label):
    """Returns (drive_letter, error). Asks for UAC only if this process is not already elevated."""
    script = format_script(disk, label)
    if is_admin():
        out, err, code = powershell(script)
        return (parse_drive_letter(out), None) if code == 0 else (None, err.strip() or out.strip())

    out_file = os.path.join(work_dir, "format_out.txt")
    err_file = os.path.join(work_dir, "format_err.txt")
    ps1 = os.path.join(work_dir, "format_usb.ps1")
    with open(ps1, "w", encoding="utf-8-sig") as f:
        f.write(elevated_wrapper(script, out_file, err_file))
    launcher = (
        "$p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
        "-ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File \"{}\"'); exit $p.ExitCode"
    ).format(ps1.replace("'", "''"))
    _, err, code = powershell(launcher)
    if not os.path.exists(out_file) and not os.path.exists(err_file):
        # Start-Process fails before running anything when the UAC prompt is declined.
        return None, "No se concedió el permiso de administrador. No se borró nada. ({})".format(err.strip())
    if code != 0 or os.path.exists(err_file):
        detail = read_when_unlocked(err_file)
        if not detail and not any(d["Number"] == disk["Number"] for d in list_disks()):
            detail = "el USB desapareció durante el formateo (¿se desconectó?). Reconéctalo en un puerto del equipo, no en un hub."
        return None, detail or "código {}".format(code)
    # Don't read out_file: antivirus scans of the freshly written file made it unreadable (Errno 13).
    # The guarded script succeeded, so the disk's lettered partition is the one just formatted.
    out, err, code = powershell(
        "(Get-Partition -DiskNumber {} | Where-Object DriveLetter | Select-Object -First 1).DriveLetter".format(int(disk["Number"]))
    )
    return parse_drive_letter(out), None if code == 0 else err.strip()


def read_when_unlocked(path, attempts=40):
    for _ in range(attempts):
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                return f.read().strip()
        except PermissionError:
            time.sleep(0.5)  # file still held by an antivirus scan
        except FileNotFoundError:
            return None
    return None


def list_disks():
    out, err, code = powershell(
        "Get-Disk | Select-Object Number, FriendlyName, SerialNumber, Size, BusType, IsBoot, IsSystem | ConvertTo-Json -Compress"
    )
    if code != 0:
        raise RuntimeError(err.strip() or "Get-Disk failed.")
    disks = json.loads(out) if out.strip() else []
    # BusType comes back as text in Windows PowerShell 5.1 Select-Object output; normalize just in case.
    for d in disks if isinstance(disks, list) else [disks]:
        d["BusType"] = str(d.get("BusType"))
    return usable_disks(disks)


def partition_script(disk, mac_size, label):
    """PowerShell that erases exactly this USB and prints {letter, offset, size} as JSON."""
    number = int(disk["Number"])
    return "\n".join(guard_lines(disk) + [
        "if ((Get-Disk -Number {0}).PartitionStyle -eq 'RAW') {{ Initialize-Disk -Number {0} -PartitionStyle GPT }}".format(number),
        # Clearing a pendrive often leaves it as an empty MBR disk; the installer needs GPT.
        "if ((Get-Disk -Number {0}).PartitionStyle -ne 'GPT') {{ Set-Disk -Number {0} -PartitionStyle GPT }}".format(number),
        "if ((Get-Disk -Number {}).PartitionStyle -ne 'GPT') {{ throw 'Windows no pudo preparar el USB en formato GPT.' }}".format(number),
        "Get-Partition -DiskNumber {0} -ErrorAction SilentlyContinue | Remove-Partition -Confirm:$false".format(number),
        "$p = New-Partition -DiskNumber {} -Size {} -AssignDriveLetter".format(number, EFI_PARTITION),
        "$null = Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel '{}' -Confirm:$false".format(label),
        "$m = New-Partition -DiskNumber {} -Size {} -GptType '{}'".format(number, int(mac_size), APPLE_HFS),
        "$l = (Get-Partition -DiskNumber {} -PartitionNumber $p.PartitionNumber).DriveLetter".format(number),
        "@{ letter = \"$l\"; offset = $m.Offset; size = $m.Size } | ConvertTo-Json -Compress",
    ])


def format_usb(disk, work_dir, label):
    """One FAT32 partition. Returns (folder, error)."""
    letter, error = format_disk(disk, work_dir, label)
    return ("{}:\\".format(letter), None) if letter else (None, error or "no se obtuvo la letra de unidad")


def start_elevated(script, job_path):
    """Runs a Python script as administrator; the returned process ends when it does."""
    quote = lambda text: text.replace("'", "''")
    launcher = (
        "$p = Start-Process -FilePath '{}' -Verb RunAs -PassThru -WindowStyle Hidden -ArgumentList '-I \"{}\" \"{}\"'; "
        "$p.WaitForExit(); exit $p.ExitCode"
    ).format(quote(sys.executable), quote(script), quote(job_path))
    return subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", launcher],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def prepare_offline(disk, mac_size, label):
    """Erases the USB and makes both partitions. Runs elevated. device, offset and size say where HFS+ goes."""
    out, err, code = powershell(partition_script(disk, mac_size, label))
    if code != 0:
        raise RuntimeError("Falló el formateo: {}".format((err or out or "código {}".format(code)).strip()))
    made = json.loads(out.strip().splitlines()[-1])
    if int(made["size"]) < mac_size:
        raise RuntimeError("Windows creó una partición más pequeña de lo pedido.")
    return {"device": r"\\.\PhysicalDrive{}".format(int(disk["Number"])), "offset": int(made["offset"]), "size": int(mac_size),
            "efi": made["letter"]}


def efi_folder(efi):
    return "{}:\\".format(efi)
