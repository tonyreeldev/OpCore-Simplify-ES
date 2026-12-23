from Scripts import integrity_checker
from Scripts import offline_installer
from Scripts import resource_fetcher
from Scripts import run
from Scripts import utils
import datetime
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time

# Pinned to an OpenCorePkg release; the hash is checked before every run.
MACRECOVERY_URL = "https://raw.githubusercontent.com/acidanthera/OpenCorePkg/1.0.8/Utilities/macrecovery/macrecovery.py"
MACRECOVERY_SHA256 = "3023a9b4ca79a5255d93c00f25ab5df37e6f938b729b797d9ecea56184b17aff"

# Darwin major -> (board-id, MLB, extra args), from OpenCorePkg 1.0.8 Utilities/macrecovery/recovery_urls.txt
RECOVERY_BOARDS = {
    17: ("Mac-7BA5B2D9E42DDD94", "00000000000J80300", []),   # High Sierra
    18: ("Mac-7BA5B2DFE22DDD8C", "00000000000KXPG00", []),   # Mojave
    19: ("Mac-00BE6ED71E35EB86", "00000000000000000", []),   # Catalina
    20: ("Mac-2BD1B31983FE1663", "00000000000000000", []),   # Big Sur
    21: ("Mac-E43C1C25D4880AD6", "00000000000000000", []),   # Monterey
    22: ("Mac-B4831CEBD52A0C4C", "00000000000000000", []),   # Ventura
    23: ("Mac-827FAC58A8FDFA22", "00000000000000000", []),   # Sonoma
    24: ("Mac-7BA5B2D9E42DDD94", "00000000000000000", []),   # Sequoia
    25: ("Mac-CFF7D910A743CAAF", "00000000000000000", ["-os", "latest"]),  # Tahoe
}

# USBToolBox publishes no checksums; this hash was pinned from the 0.2 release asset.
USBTOOLBOX_URL = "https://github.com/USBToolBox/tool/releases/download/0.2/Windows.exe"
USBTOOLBOX_SHA256 = "715532b242b65be1a93759c67efe9b7987c99e505cd790d4aa9bbca551493177"
MAX_PORTS = 15

MIN_DISK_SIZE = 4 * 1024 ** 3
CONFIRM_WORD = "BORRAR"
INSTALL_STEPS = [
    "Descargar la recuperación de Apple",
    "Formatear el USB en FAT32",
    "Copiar la recuperación",
    "Copiar la EFI",
]
OFFLINE_STEPS = [
    "Descargar el instalador completo de Apple",
    "Preparar el USB",
    "Copiar el instalador de macOS",
    "Comprobar lo copiado",
    "Copiar la EFI",
]


def recovery_args(macos_version):
    board = RECOVERY_BOARDS.get(int(macos_version.split(".")[0]))
    if not board:
        return None
    board_id, mlb, extra = board
    return ["-b", board_id, "-m", mlb] + extra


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


def format_script(disk):
    number = int(disk["Number"])
    return "\n".join(guard_lines(disk) + [
        "Initialize-Disk -Number {} -PartitionStyle GPT".format(number),
        # FAT32 volumes over 32 GB cannot be created by Windows; 16 GB is plenty for EFI + recovery.
        "$size = [Math]::Min(16GB, (Get-Disk -Number {}).LargestFreeExtent)".format(number),
        "$p = New-Partition -DiskNumber {} -Size $size -AssignDriveLetter".format(number),
        "$null = Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel 'OPENCORE' -Confirm:$false",
        "(Get-Partition -DiskNumber {} -PartitionNumber $p.PartitionNumber).DriveLetter".format(number),
    ])


def parse_drive_letter(output):
    match = re.search(r"^\s*([A-Za-z])\s*$", output or "", re.MULTILINE)
    return match.group(1).upper() if match else None


def map_port_counts(info_plist):
    counts = {}
    for name, personality in (info_plist.get("IOKitPersonalities") or {}).items():
        ports = (personality.get("IOProviderMergeProperties") or {}).get("ports") or {}
        counts[name] = len(ports)
    return counts


def install_usb_map(efi_dir, map_kext):
    """Put UTBMap.kext in the EFI in place of UTBDefault.kext (it needs USBToolBox.kext, which stays)."""
    if not os.path.isfile(os.path.join(map_kext, "Contents", "Info.plist")):
        raise FileNotFoundError("No UTBMap.kext at {}".format(map_kext))
    kexts_dir = os.path.join(efi_dir, "OC", "Kexts")
    config_path = os.path.join(efi_dir, "OC", "config.plist")
    with open(config_path, "rb") as f:
        config = plistlib.load(f)
    entries = config["Kernel"]["Add"]
    names = [e.get("BundlePath") for e in entries]
    if "USBToolBox.kext" not in names:
        raise RuntimeError("USBToolBox.kext is not in this EFI; UTBMap.kext cannot work without it.")

    entry = {
        "Arch": "Any", "BundlePath": "UTBMap.kext", "Comment": "USB port map (USBToolBox)", "Enabled": True,
        "ExecutablePath": "", "MaxKernel": "", "MinKernel": "", "PlistPath": "Contents/Info.plist",
    }
    entries[:] = [e for e in entries if e.get("BundlePath") != "UTBMap.kext"]
    names = [e.get("BundlePath") for e in entries]
    if "UTBDefault.kext" in names:
        entries[names.index("UTBDefault.kext")] = entry
    else:
        # The map must load after USBToolBox.kext.
        entries.insert(names.index("USBToolBox.kext") + 1, entry)

    # Copy first, delete after: a failure must not leave config.plist pointing at a removed kext.
    staged = os.path.join(kexts_dir, "UTBMap.kext.new")
    shutil.rmtree(staged, ignore_errors=True)
    shutil.copytree(map_kext, staged)
    for stale in ("UTBDefault.kext", "UTBMap.kext"):
        shutil.rmtree(os.path.join(kexts_dir, stale), ignore_errors=True)
    os.replace(staged, os.path.join(kexts_dir, "UTBMap.kext"))
    with open(config_path, "wb") as f:
        plistlib.dump(config, f)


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


class USBInstaller:
    def __init__(self):
        self.u = utils.Utils()
        self.r = run.Run()
        self.fetcher = resource_fetcher.ResourceFetcher()
        self.integrity = integrity_checker.IntegrityChecker()
        root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        self.macrecovery_path = os.path.join(root, "OCK_Files", "macrecovery", "macrecovery.py")
        # USBToolBox writes UTBMap.kext and usb.json next to its exe. Not under OCK_Files: kext downloads
        # replace OCK_Files/<product> folders (OCK_Files/USBToolBox is the USBToolBox kext), which wiped the map.
        self.usbtoolbox_dir = os.path.join(root, "USBMap")
        self.usbtoolbox_path = os.path.join(self.usbtoolbox_dir, "Windows.exe")
        self.offline_dir = os.path.join(root, "Instaladores")  # not under OCK_Files, for the same reason
        self.usb_map_path = os.path.join(self.usbtoolbox_dir, "UTBMap.kext")

    def ensure_usbtoolbox(self):
        if self.integrity.get_sha256(self.usbtoolbox_path) == USBTOOLBOX_SHA256:
            return True
        os.makedirs(self.usbtoolbox_dir, exist_ok=True)
        return self.fetcher.download_and_save_file(USBTOOLBOX_URL, self.usbtoolbox_path, USBTOOLBOX_SHA256)

    def run_usbtoolbox(self):
        self.u.head("Mapear puertos USB")
        print("")
        print("USBToolBox se abrirá en otra ventana. En ella:")
        print("  1. D (Discover Ports). Conecta un USB 2.0 Y un USB 3.0 en CADA puerto,")
        print("     incluidas las dos caras de cada USB-C. Espera a que aparezca cada uno.")
        print("  2. B para volver, luego S (Select Ports and Build Kext).")
        print("  3. Máximo {} puertos por controlador. Los dispositivos internos (webcam,".format(MAX_PORTS))
        print("     Bluetooth) deben ser tipo 255: escribe  T:<puerto>:255  si no salen como internos.")
        print("  4. K para crear UTBMap.kext y Q para salir de USBToolBox.")
        print("")
        print("NO actives \"Use Native Classes\" en los ajustes: hace falta UTBMap.kext.")
        print("")
        self.u.request_input("Pulsa Enter para abrir USBToolBox...")

        try:
            created = self.launch_usbtoolbox()
        except RuntimeError as e:
            print(e)
            return False
        if not created:
            print("")
            print("No se creó un UTBMap.kext nuevo.")
        return created

    def launch_usbtoolbox(self):
        """Opens USBToolBox in its own console and waits for it; True if it wrote a new UTBMap.kext."""
        if not self.ensure_usbtoolbox():
            raise RuntimeError("No se pudo descargar una copia verificada de USBToolBox.")
        started = datetime.datetime.now().timestamp()
        subprocess.call([self.usbtoolbox_path], cwd=self.usbtoolbox_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
        return self.map_written_since(started)

    def map_written_since(self, started):
        plist_path = os.path.join(self.usb_map_path, "Contents", "Info.plist")
        return os.path.isfile(plist_path) and os.path.getmtime(plist_path) >= started

    def map_counts(self):
        """Ports per controller in the saved UTBMap.kext; empty if there is no map."""
        plist_path = os.path.join(self.usb_map_path, "Contents", "Info.plist")
        if not os.path.isfile(plist_path):
            return {}
        with open(plist_path, "rb") as f:
            return map_port_counts(plistlib.load(f))

    def check_usb_map(self):
        counts = self.map_counts()
        print("")
        for controller, count in counts.items():
            warning = "  \033[91m<- supera el límite de {}, vuelve a mapear\033[0m".format(MAX_PORTS) if count > MAX_PORTS else ""
            print("  {}: {} puertos{}".format(controller, count, warning))
        print("")
        return bool(counts) and all(0 < c <= MAX_PORTS for c in counts.values())

    def map_usb_ports(self, efi_dir):
        """Returns False only if the user backs out; skipping the map keeps UTBDefault.kext."""
        while True:
            has_map = os.path.isfile(os.path.join(self.usb_map_path, "Contents", "Info.plist"))
            self.u.head("Mapa de puertos USB")
            print("")
            print("El mapa USB hace que funcionen todos los puertos y respeta el límite de {} de macOS.".format(MAX_PORTS))
            print("")
            print("1. Mapear los puertos ahora con USBToolBox (Recomendado)")
            if has_map:
                built = datetime.datetime.fromtimestamp(os.path.getmtime(self.usb_map_path)).strftime("%Y-%m-%d %H:%M")
                print("2. Usar el UTBMap.kext existente (creado el {})".format(built))
            print("S. Omitir (dejar el UTBDefault.kext genérico)")
            print("B. Volver")
            print("")
            choice = self.u.request_input("Elige una opción: ").lower()
            if choice == "b":
                return False
            if choice == "s":
                return True
            if choice == "1":
                if not self.run_usbtoolbox():
                    self.u.request_input("Pulsa Enter para continuar...")
                    continue
            elif not (choice == "2" and has_map):
                continue

            self.u.head("Mapa de puertos USB")
            if not self.check_usb_map():
                print("El mapa está vacío o un controlador supera el límite.")
                self.u.request_input("Pulsa Enter para volver...")
                continue
            try:
                install_usb_map(efi_dir, self.usb_map_path)
            except Exception as e:
                print("\033[91mNo se pudo añadir UTBMap.kext a la EFI: {}\033[0m".format(e))
                self.u.request_input("Pulsa Enter para volver...")
                continue
            print("UTBMap.kext añadido a la EFI (UTBDefault.kext eliminado).")
            self.u.request_input("Pulsa Enter para continuar...")
            return True

    def _powershell(self, script):
        return self.r.run({"args": ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]})

    def _is_admin(self):
        import ctypes
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _fail(self, message):
        print("")
        print("\033[91m{}\033[0m".format(message))
        print("")
        self.u.request_input("Pulsa Enter para volver...")
        return False

    def _format(self, disk, work_dir):
        """Returns (drive_letter, error). Asks for UAC only if this process is not already elevated."""
        script = format_script(disk)
        if self._is_admin():
            out, err, code = self._powershell(script)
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
        _, err, code = self._powershell(launcher)
        if not os.path.exists(out_file) and not os.path.exists(err_file):
            # Start-Process fails before running anything when the UAC prompt is declined.
            return None, "No se concedió el permiso de administrador. No se borró nada. ({})".format(err.strip())
        if code != 0 or os.path.exists(err_file):
            detail = self._read_when_unlocked(err_file)
            if not detail and not any(d["Number"] == disk["Number"] for d in self.list_disks()):
                detail = "el USB desapareció durante el formateo (¿se desconectó?). Reconéctalo en un puerto del equipo, no en un hub."
            return None, detail or "código {}".format(code)
        # Don't read out_file: antivirus scans of the freshly written file made it unreadable (Errno 13).
        # The guarded script succeeded, so the disk's lettered partition is the one just formatted.
        out, err, code = self._powershell(
            "(Get-Partition -DiskNumber {} | Where-Object DriveLetter | Select-Object -First 1).DriveLetter".format(int(disk["Number"]))
        )
        return parse_drive_letter(out), None if code == 0 else err.strip()

    def _read_when_unlocked(self, path, attempts=40):
        for _ in range(attempts):
            try:
                with open(path, encoding="utf-8-sig", errors="replace") as f:
                    return f.read().strip()
            except PermissionError:
                time.sleep(0.5)  # file still held by an antivirus scan
            except FileNotFoundError:
                return None
        return None

    def list_disks(self):
        out, err, code = self._powershell(
            "Get-Disk | Select-Object Number, FriendlyName, SerialNumber, Size, BusType, IsBoot, IsSystem | ConvertTo-Json -Compress"
        )
        if code != 0:
            raise RuntimeError(err.strip() or "Get-Disk failed.")
        disks = json.loads(out) if out.strip() else []
        # BusType comes back as text in Windows PowerShell 5.1 Select-Object output; normalize just in case.
        for d in disks if isinstance(disks, list) else [disks]:
            d["BusType"] = str(d.get("BusType"))
        return usable_disks(disks)

    def select_disk(self):
        while True:
            self.u.head("Elegir USB")
            print("")
            disks = self.list_disks()
            if not disks:
                print("No se encontró ningún USB de al menos 4 GB. Conéctalo y pulsa Enter.")
                print("")
                if self.u.request_input("Pulsa Enter para buscar de nuevo o Q para volver: ").lower() == "q":
                    return None
                continue
            for index, d in enumerate(disks, 1):
                print("{}. Disco {} - {} ({:.1f} GB)".format(index, d["Number"], d.get("FriendlyName") or "USB", d["Size"] / 1024 ** 3))
            print("")
            print("Q. Volver")
            print("")
            choice = self.u.request_input("Elige el USB que se va a BORRAR: ")
            if choice.lower() == "q":
                return None
            if choice.isdigit() and 1 <= int(choice) <= len(disks):
                return disks[int(choice) - 1]

    def ensure_macrecovery(self):
        if self.integrity.get_sha256(self.macrecovery_path) == MACRECOVERY_SHA256:
            return True
        os.makedirs(os.path.dirname(self.macrecovery_path), exist_ok=True)
        return self.fetcher.download_and_save_file(MACRECOVERY_URL, self.macrecovery_path, MACRECOVERY_SHA256)

    def download_recovery(self, macos_version, output_dir):
        args = recovery_args(macos_version)
        if not args:
            raise RuntimeError("No hay imagen de recuperación conocida para Darwin {}.".format(macos_version))
        print("Descargando la recuperación de macOS desde Apple (alrededor de 1 GB)...")
        # -I: run the downloaded script isolated from this project's modules and environment.
        code = subprocess.call([sys.executable, "-I", self.macrecovery_path] + args + ["-o", output_dir, "download"])
        if code != 0:
            raise RuntimeError("macrecovery falló (código {}).".format(code))

    def write_installer(self, disk, efi_dir, macos_version):
        """Downloads the recovery, erases the disk and copies recovery + EFI. Returns the drive root; raises on failure."""
        title = "Preparando el USB de instalación"
        # Download first: if Apple or GitHub is unreachable, the drive is left untouched.
        work_dir = self.u.get_temporary_dir()
        try:
            self.u.progress_bar(title, INSTALL_STEPS, 0)
            if not self.ensure_macrecovery():
                raise RuntimeError("No se pudo descargar una copia verificada de macrecovery.py. No se borró nada.")
            recovery_dir = os.path.join(work_dir, "com.apple.recovery.boot")
            self.download_recovery(macos_version, recovery_dir)

            self.u.progress_bar(title, INSTALL_STEPS, 1)
            print("Formateando el disco {} en FAT32 (GPT)...".format(disk["Number"]))
            letter, error = self._format(disk, work_dir)
            if not letter:
                raise RuntimeError("Falló el formateo: {}".format(error or "no se obtuvo la letra de unidad"))
            target = "{}:\\".format(letter)

            self.u.progress_bar(title, INSTALL_STEPS, 2)
            shutil.copytree(recovery_dir, os.path.join(target, "com.apple.recovery.boot"))
            self.u.progress_bar(title, INSTALL_STEPS, 3)
            shutil.copytree(efi_dir, os.path.join(target, "EFI"))
            self.u.progress_bar(title, INSTALL_STEPS, len(INSTALL_STEPS), done=True)
            return target
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def offline_info(self, macos_version):
        """What the offline mode would download: version, build, size and whether it is already here."""
        found = offline_installer.latest_installer(macos_version)
        found["pieces"] = offline_installer.fetch_pieces(found)
        found["path"] = os.path.join(self.offline_dir, "InstallAssistant-{}-{}.pkg".format(found["version"], found["build"]))
        found["downloaded"] = offline_installer.Download(found["url"], found["pieces"], found["path"]).ready()
        # The installer grows by about 1.5 GB once Apple's base system is unpacked; the exact size is checked later.
        found["usb_size"] = found["size"] + offline_installer.EFI_PARTITION + 2 * 1024 ** 3
        return found

    def _offline_progress(self, index):
        title, shown = "Preparando el USB de instalación sin conexión", [None]

        def report(done=None, total=None):
            percent = None if not total else int(done * 100 / total)
            if percent == shown[0] and percent is not None:
                return
            shown[0] = percent
            steps = list(OFFLINE_STEPS)
            if percent is not None:
                steps[index] += " ({} %)".format(percent)
            self.u.progress_bar(title, steps, index)
        return report

    def write_offline_installer(self, disk, efi_dir, macos_version):
        """Downloads the full installer, then formats the USB and writes it. Returns the drive root; raises on failure."""
        self._offline_progress(0)()
        info = self.offline_info(macos_version)
        os.makedirs(self.offline_dir, exist_ok=True)
        download = offline_installer.Download(info["url"], info["pieces"], info["path"], self._offline_progress(0))
        if shutil.disk_usage(self.offline_dir).free < download.missing_bytes() + 2 * 1024 ** 3:
            raise RuntimeError("No hay espacio en este equipo: el instalador de macOS ocupa {:.1f} GB. No se borró nada.".format(info["size"] / 1e9))
        print("Descargando macOS {} ({}) desde Apple...".format(info["version"], info["build"]))
        download.run()

        # Read it completely before touching the USB: a damaged or unknown layout must not cost the user their data.
        self._offline_progress(1)()
        with open(info["path"], "rb") as package:
            volume = offline_installer.installer_volume(offline_installer.images.file_window(package))
            mac_size, needed = offline_installer.partition_size(volume), offline_installer.usb_size_needed(volume)
        if disk["Size"] < needed:
            raise RuntimeError("El USB es pequeño: hacen falta {:.1f} GB. Usa uno de 32 GB o más. No se borró nada.".format(needed / 1e9))

        work_dir = self.u.get_temporary_dir()
        try:
            letter = self._run_offline_writer(disk, info["path"], mac_size, work_dir)
            target = "{}:\\".format(letter)
            self._offline_progress(4)()
            shutil.copytree(efi_dir, os.path.join(target, "EFI"))
            self.u.progress_bar("Preparando el USB de instalación sin conexión", OFFLINE_STEPS, len(OFFLINE_STEPS), done=True)
            return target
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def _run_offline_writer(self, disk, package, mac_size, work_dir):
        """Formats and writes in one elevated process, so Windows asks for permission only once."""
        job_path = os.path.join(work_dir, "job.json")
        # Not in work_dir: mkdtemp only lets a file's owner read it, and the owner of what the elevated process
        # writes is Administrators, so its progress and result were unreadable from here.
        status_path = os.path.join(self.offline_dir, "status.json")
        if os.path.exists(status_path):
            os.remove(status_path)
        with open(job_path, "w", encoding="utf-8") as f:
            json.dump({"disk": disk, "package": package, "mac_size": mac_size, "status": status_path}, f)
        quote = lambda text: text.replace("'", "''")
        launcher = (
            "$p = Start-Process -FilePath '{}' -Verb RunAs -PassThru -WindowStyle Hidden -ArgumentList '-I \"{}\" \"{}\"'; "
            "$p.WaitForExit(); exit $p.ExitCode"
        ).format(quote(sys.executable), quote(os.path.abspath(offline_installer.__file__)), quote(job_path))
        process = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", launcher],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reports = {"write": self._offline_progress(2), "verify": self._offline_progress(3)}
        while process.poll() is None:
            status = offline_installer.read_status(status_path) or {}
            if status.get("stage") in reports:
                reports[status["stage"]](status["done"], status["total"])
            time.sleep(0.5)
        output = process.stdout.read().decode("utf-8", "replace").strip()
        status = {}
        for _ in range(20):
            status = offline_installer.read_status(status_path) or {}
            if status.get("stage") in ("done", "error"):
                break
            time.sleep(0.25)
        if status.get("stage") == "done":
            return status["letter"]
        if status.get("stage") == "error":
            raise RuntimeError(status["message"])
        if not status:
            raise RuntimeError("No se concedió el permiso de administrador. No se borró nada. ({})".format(output))
        raise RuntimeError("La escritura del USB se interrumpió. Vuelve a crear el USB.")

    def choose_mode(self, macos_version, disk):
        """'online', 'offline' or None to go back."""
        if not offline_installer.supported(macos_version):
            return "online"
        while True:
            self.u.head("Tipo de instalador")
            print("")
            print("1. En línea: descarga 1 GB ahora y el resto de macOS durante la instalación (necesita internet).")
            print("2. Sin conexión: copia macOS completo al USB (12-19 GB, USB de 32 GB o más).")
            print("B. Volver")
            print("")
            choice = self.u.request_input("Elige una opción: ").strip().lower()
            if choice == "b":
                return None
            if choice == "1":
                return "online"
            if choice == "2":
                return "offline"

    def create(self, efi_dir, macos_version, macos_name=None):
        macos_name = macos_name or macos_version
        if os.name != "nt":
            return self._fail("Preparar el USB solo está disponible en Windows.")
        if not os.path.isdir(efi_dir):
            return self._fail("No hay EFI en {}. Genera primero la EFI.".format(efi_dir))
        if not recovery_args(macos_version):
            return self._fail("No hay imagen de recuperación conocida para {}.".format(macos_name))

        if not self.map_usb_ports(efi_dir):
            return False

        disk = self.select_disk()
        if not disk:
            return False
        mode = self.choose_mode(macos_version, disk)
        if not mode:
            return False

        self.u.head("Confirmar")
        print("")
        source = "instalador completo oficial de Apple" if mode == "offline" else "recuperación oficial de Apple"
        print("Se descargará:  \033[1;96m{}\033[0m ({})".format(macos_name, source))
        print("Se copiará:     la EFI de {}".format(efi_dir))
        print("")
        print("\033[91mSe borrará TODO el contenido de este USB:\033[0m")
        print("  Disco {} - {} ({:.1f} GB)".format(disk["Number"], disk.get("FriendlyName") or "USB", disk["Size"] / 1024 ** 3))
        print("")
        if not self._is_admin():
            print("Windows pedirá permiso de administrador (UAC) para formatear.")
            print("")
        if self.u.request_input("Escribe {} para continuar: ".format(CONFIRM_WORD)).strip() != CONFIRM_WORD:
            return self._fail("Cancelado. No se borró nada.")

        try:
            write = self.write_offline_installer if mode == "offline" else self.write_installer
            target = write(disk, efi_dir, macos_version)
        except Exception as e:
            return self._fail("Error: {}".format(e))

        print("")
        print("\033[92mUSB de instalación listo en {}\033[0m".format(target))
        entry = "\"Install macOS\"" if mode == "offline" else "de recuperación"
        print("Arranca desde él (UEFI), elige la entrada {} en OpenCore e instala macOS.".format(entry))
        print("")
        self.u.request_input("Pulsa Enter para volver...")
        return True
