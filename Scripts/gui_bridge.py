"""Backend for the Avalonia GUI (gui/).

Protocol: one JSON command per line on stdin, {"id": n, "cmd": "...", "args": {...}}.
Events go out as JSON lines on the original stdout:
  {"event": "prompt", ...}    a console question; the GUI answers with {"answer": "..."} or {"cancel": true}
  {"event": "progress", ...}  Utils.progress_bar
  {"event": "result", "id", "data"} / {"event": "error", "id", "message", "detail", "cancelled"}
Everything printed (and child process output) goes to stderr, which the GUI shows as its log.
"""
import datetime
import importlib.util
import json
import os
import re
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from Scripts import offline_installer
from Scripts import picker_theme
from Scripts import usb_installer
from Scripts import utils
from Scripts import wizard

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class Cancelled(Exception):
    pass


class Screen:
    """Stands in for sys.stdout: keeps what was printed since the last head() so a prompt can show it."""

    def __init__(self, log):
        self.log = log
        self.lines = []

    def write(self, text):
        self.lines.append(text)
        self.log.write(text)
        return len(text)

    def flush(self):
        self.log.flush()

    def isatty(self):
        return False  # download progress bars check this

    def __getattr__(self, name):
        return getattr(self.log, name)  # encoding, fileno, ... of the real stream

    def text(self):
        return ANSI.sub("", "".join(self.lines)).strip("\n")


class Bridge:
    def __init__(self, inp, out, screen):
        self.inp, self.out, self.screen = inp, out, screen
        self.title = "OpCore Simplify"
        self.app = None
        self.state = {}

    def send(self, **event):
        self.out.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.out.flush()

    def read(self):
        line = self.inp.readline()
        if not line:
            raise SystemExit(0)
        return json.loads(line)

    # Utils replacements: the console UI becomes events.
    def head(self, text=None, *args, **kwargs):
        self.title = text or "OpCore Simplify"
        self.screen.lines = []

    def request_input(self, prompt="Pulsa Enter para continuar..."):
        self.send(event="prompt", title=self.title, text=self.screen.text(), prompt=ANSI.sub("", str(prompt)))
        reply = self.read()
        if reply.get("cancel"):
            raise Cancelled()
        print("{}{}".format(prompt, reply.get("answer", "")))
        return str(reply.get("answer", ""))

    def progress_bar(self, title, steps, current_step_index, done=False):
        self.head(title)
        self.send(event="progress", title=title, steps=list(steps), current=len(steps) if done else current_step_index)

    def exit_program(self):
        raise Cancelled()

    def patch_utils(self):
        utils.Utils.head = lambda u, *a, **k: self.head(*a, **k)
        utils.Utils.request_input = lambda u, *a, **k: self.request_input(*a, **k)
        utils.Utils.progress_bar = lambda u, *a, **k: self.progress_bar(*a, **k)
        utils.Utils.exit_program = lambda u: self.exit_program()
        utils.Utils.adjust_window_size = lambda u, *a, **k: None

    def get_app(self):
        if self.app is None:
            spec = importlib.util.spec_from_file_location("opcore_simplify", os.path.join(ROOT, "OpCore-Simplify.py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.app = module.OCPE()
        return self.app

    # Commands
    def report_summary(self, path=None):
        path = path or os.path.join(ROOT, "SysReport", "Report.json")
        if not os.path.isfile(path):
            return {"exists": False, "path": path}
        data = utils.Utils().read_file(path) or {}
        return {
            "exists": True,
            "path": path,
            "has_acpi": os.path.isdir(os.path.join(os.path.dirname(path), "ACPI")),
            "name": data.get("Motherboard", {}).get("Name", "desconocido"),
            "cpu": data.get("CPU", {}).get("Processor Name", ""),
            "gpus": list(data.get("GPU", {})),
            "date": datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M"),
        }

    def load_report(self, path=None):
        app = self.get_app()
        path = path or os.path.join(ROOT, "SysReport", "Report.json")
        is_valid, errors, warnings, report = app.v.validate_report(path)
        if not is_valid or errors:
            return {"valid": False, "errors": errors, "warnings": warnings}
        # Same reset select_hardware_report does before loading new tables.
        app.ac.dsdt = app.ac.acpi.acpi_tables = None
        app.ac.dsdt_patches = []
        acpi_dir = os.path.join(os.path.dirname(path), "ACPI")
        if os.path.isdir(acpi_dir):
            app.ac.read_acpi_tables(acpi_dir)
        hardware_report, native, oclp, suggested = app.c.check_compatibility(report)
        self.state = {"hardware_report": hardware_report, "choices": wizard.macos_choices(native, oclp, suggested)}
        return {"valid": True, "warnings": warnings, "summary": self.report_summary(path), "choices": self.state["choices"]}

    def export_report(self):
        app = self.get_app()
        sniffer = app.o.gather_hardware_sniffer()
        if not sniffer:
            raise RuntimeError("No se pudo descargar Hardware Sniffer.")
        report_dir = os.path.join(ROOT, "SysReport")
        print("Exportando el reporte a {}...".format(report_dir))
        code = app.r.run({"args": [sniffer, "-e", "-o", report_dir]})[-1]
        if code != 0:
            reasons = {3: "Error al leer el hardware.", 4: "Error al generar el reporte.", 5: "Error al volcar las tablas ACPI."}
            raise RuntimeError("No se pudo exportar el reporte. {}".format(reasons.get(code, "Error desconocido ({}).".format(code))))
        return self.load_report(os.path.join(report_dir, "Report.json"))

    def select_macos(self, darwin):
        app = self.get_app()
        choice = next(c for c in self.state["choices"] if c["darwin"] == int(darwin))
        macos_version = choice["version"]
        customized, disabled, needs_oclp = app.h.hardware_customization(self.state["hardware_report"], macos_version)
        smbios_model = app.s.select_smbios_model(customized, macos_version)
        if not app.ac.ensure_dsdt():
            app.ac.select_acpi_tables()
        app.ac.select_acpi_patches(customized, disabled)
        needs_oclp = app.k.select_required_kexts(customized, macos_version, needs_oclp, app.ac.patches)
        app.s.smbios_specific_options(customized, smbios_model, macos_version, app.ac.patches, app.k)
        self.state.update(choice=choice, macos_version=macos_version, customized=customized, disabled=disabled,
                          needs_oclp=needs_oclp, smbios_model=smbios_model)
        return self.summary()

    def customize(self, what):
        app, st = self.get_app(), self.state
        if what == "smbios":
            st["smbios_model"] = app.s.customize_smbios_model(st["customized"], st["smbios_model"], st["macos_version"])
            app.s.smbios_specific_options(st["customized"], st["smbios_model"], st["macos_version"], app.ac.patches, app.k)
        elif what == "acpi":
            app.ac.customize_patch_selection()
        elif what == "kexts":
            app.k.kext_configuration_menu(st["macos_version"])
        else:
            raise ValueError(what)
        return self.summary()

    def summary(self):
        app, st = self.get_app(), self.state
        return {
            "name": st["customized"].get("Motherboard", {}).get("Name"),
            "macos": st["choice"]["name"],
            "needs_oclp": bool(st["needs_oclp"]),
            "smbios": st["smbios_model"],
            "disabled": list(st["disabled"] or []),
            "kexts": [k.name for k in app.k.kexts if k.checked],
            "acpi": [p.name for p in app.ac.patches if p.checked],
        }

    def build_efi(self):
        app, st = self.get_app(), self.state
        app.o.gather_bootloader_kexts(app.k.kexts, st["macos_version"])
        app.build_opencore_efi(st["customized"], st["disabled"], st["smbios_model"], st["macos_version"], st["needs_oclp"])
        st["efi_dir"] = os.path.join(app.result_dir, "EFI")
        bios = app.check_bios_requirements(st["hardware_report"], st["customized"])
        return {"efi_dir": st["efi_dir"], "theme_applied": app.theme_applied, "bios": [wizard.BIOS_ES.get(r, r) for r in bios]}

    def theme_gallery(self):
        return {"themes": picker_theme.gallery(self.get_app().o.fetcher), "cache": os.path.join(self._themes_dir(), "Previews")}

    def _themes_dir(self):
        return os.path.join(self.get_app().k.ock_files_dir, "Themes")

    def current_theme(self):
        return dict(self.get_app().theme, cache=os.path.join(self._themes_dir(), "Previews"))

    def set_theme(self, theme):
        """Theme for the EFI of this session; if it is already built, it changes there too."""
        app = self.get_app()
        if self.state.get("efi_dir"):
            picker_theme.change(app.o.fetcher, theme, self._themes_dir(), self.state["efi_dir"])
        app.theme = theme
        return self.current_theme()

    def check_efi(self, folder):
        return {"oc_dir": picker_theme.find_oc(folder)}

    def change_theme(self, theme, folder):
        """Theme of any other EFI, such as the one of a USB made before."""
        return {"oc_dir": picker_theme.change(self.get_app().o.fetcher, theme, self._themes_dir(), folder)}

    def usb_map_status(self):
        usb = self.get_app().usb
        counts = usb.map_counts()
        built = None
        if counts:
            built = datetime.datetime.fromtimestamp(os.path.getmtime(usb.usb_map_path)).strftime("%Y-%m-%d %H:%M")
        return {"has_map": bool(counts), "built": built, "counts": counts, "max_ports": usb_installer.MAX_PORTS}

    def prepare_usbtoolbox(self):
        """The GUI runs USBToolBox itself, inside its own pseudo console; this only fetches and verifies it."""
        usb = self.get_app().usb
        if not usb.ensure_usbtoolbox():
            raise RuntimeError("No se pudo descargar una copia verificada de USBToolBox.")
        self.state["usbtoolbox_started"] = datetime.datetime.now().timestamp()
        return {"path": usb.usbtoolbox_path, "cwd": usb.usbtoolbox_dir}

    def finish_usbtoolbox(self):
        started = self.state.pop("usbtoolbox_started", datetime.datetime.now().timestamp())
        return dict(self.usb_map_status(), created=self.get_app().usb.map_written_since(started))

    def import_usb_map(self, folder):
        self.get_app().usb.import_map(folder)
        return self.usb_map_status()

    def apply_usb_map(self):
        usb = self.get_app().usb
        counts = usb.map_counts()
        if not counts or not all(0 < c <= usb_installer.MAX_PORTS for c in counts.values()):
            raise RuntimeError("El mapa está vacío o un controlador supera el límite de {} puertos.".format(usb_installer.MAX_PORTS))
        usb_installer.install_usb_map(self.state["efi_dir"], usb.usb_map_path)
        return self.usb_map_status()

    def list_disks(self):
        disks = self.get_app().usb.list_disks()
        self.state["disks"] = {int(d["Number"]): d for d in disks}
        return [{"number": int(d["Number"]), "name": d.get("FriendlyName") or "USB", "size_gb": round(d["Size"] / 1024 ** 3, 1)} for d in disks]

    def offline_info(self):
        """Offline installer for the chosen macOS, or None if that version has none."""
        if not offline_installer.supported(self.state["macos_version"]):
            return None
        info = self.get_app().usb.offline_info(self.state["macos_version"])
        return {"version": info["version"], "downloaded": info["downloaded"],
                "size_gb": round(info["size"] / 1e9, 1), "usb_gb": round(info["usb_size"] / 1024 ** 3, 1)}

    def create_usb(self, number, confirm, offline=False):
        if confirm != usb_installer.CONFIRM_WORD:
            raise RuntimeError("Falta la confirmación. No se borró nada.")
        disk = self.state["disks"][int(number)]
        usb = self.get_app().usb
        write = usb.write_offline_installer if offline else usb.write_installer
        target = write(disk, self.state["efi_dir"], self.state["macos_version"])
        return {"target": target}

    def handle(self, message):
        handler = getattr(self, message.get("cmd", ""), None)
        if message.get("cmd", "").startswith("_") or not callable(handler) or message["cmd"] not in COMMANDS:
            self.send(event="error", id=message.get("id"), message="Orden desconocida: {}".format(message.get("cmd")))
            return
        try:
            data = handler(**(message.get("args") or {}))
            self.send(event="result", id=message.get("id"), data=data)
        except Cancelled:
            self.send(event="error", id=message.get("id"), message="Cancelado.", cancelled=True)
        except Exception as e:
            traceback.print_exc()
            self.send(event="error", id=message.get("id"), message=str(e) or type(e).__name__, detail=traceback.format_exc())

    def serve(self):
        self.send(event="ready", root=ROOT)
        while True:
            self.handle(self.read())


COMMANDS = {"report_summary", "load_report", "export_report", "select_macos", "customize", "build_efi",
            "usb_map_status", "prepare_usbtoolbox", "finish_usbtoolbox", "import_usb_map", "apply_usb_map", "list_disks", "offline_info",
            "create_usb", "theme_gallery", "current_theme", "set_theme", "check_efi", "change_theme"}


def main():
    # The protocol keeps the real stdout; fd 1 is pointed at stderr so prints and child processes
    # (macrecovery, PowerShell) cannot corrupt the JSON stream.
    protocol = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    stdin = open(sys.stdin.fileno(), encoding="utf-8", closefd=False)
    screen = Screen(sys.stderr)
    sys.stdout = screen
    bridge = Bridge(stdin, protocol, screen)
    bridge.patch_utils()
    bridge.serve()


if __name__ == "__main__":
    main()
