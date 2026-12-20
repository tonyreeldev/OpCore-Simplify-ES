from Scripts.datasets import os_data
from Scripts import usb_installer
import os

BIOS_ES = {
    "Enable UEFI mode (disable Legacy/CSM (Compatibility Support Module))": "Activar el modo UEFI (desactivar Legacy/CSM)",
    "Disable Secure Boot": "Desactivar Secure Boot",
    "Enable Above 4G Decoding": "Activar Above 4G Decoding",
    "Disable Resizable BAR/Smart Access Memory": "Desactivar Resizable BAR / Smart Access Memory",
}


def macos_choices(native, oclp, suggested):
    """Versions the hardware can run, as in OCPE.select_macos_version: native range plus the OCLP range."""
    def major(v):
        return int(v.split(".")[0])

    choices = []
    native_range = range(major(native[0]), major(native[-1]) + 1) if native else range(0)
    oclp_range = range(major(oclp[-1]), major(oclp[0]) + 1) if oclp else range(0)
    for darwin in sorted(set(native_range) | set(oclp_range)):
        name = os_data.get_macos_name_by_darwin(str(darwin))
        if not name:
            continue
        choices.append({
            "darwin": darwin,
            "version": "{}.99.99".format(darwin),
            "name": name,
            # Same precedence as the original menu: inside the OCLP range means OCLP is needed.
            "oclp": darwin in oclp_range,
            "recommended": darwin == major(suggested),
            "recovery": usb_installer.recovery_args("{}.0.0".format(darwin)) is not None,
        })
    return choices


class Wizard:
    """Guided, Spanish, all-in-one flow: report -> macOS -> EFI -> USB map -> USB installer."""

    def __init__(self, app):
        self.app = app
        self.u = app.u
        self.root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

    def _pause(self, text="Pulsa Enter para continuar..."):
        self.u.request_input(text)

    def choose_report(self):
        app = self.app
        report_dir = os.path.join(self.root, "SysReport")
        report_path = os.path.join(report_dir, "Report.json")
        while True:
            self.u.head("Paso 1 de 6 - Reporte de hardware")
            print("")
            has_report = os.path.isfile(report_path)
            if has_report:
                data = self.u.read_file(report_path) or {}
                print("1. Usar el reporte existente: {}".format(data.get("Motherboard", {}).get("Name", "desconocido")))
            print("2. Exportar un reporte nuevo o elegir otro archivo")
            print("Q. Salir del asistente")
            print("")
            choice = self.u.request_input("Elige una opción{}: ".format(" (Enter = 1)" if has_report else "")).strip().lower()
            if choice == "q":
                return None
            if choice in ("1", "") and has_report:
                is_valid, errors, warnings, report = app.v.validate_report(report_path)
                if not is_valid or errors:
                    app.v.show_validation_report(report_path, is_valid, errors, warnings)
                    print("")
                    print("El reporte no es válido. Exporta uno nuevo (opción 2).")
                    self._pause()
                    continue
                # Same reset select_hardware_report does before loading new tables.
                app.ac.dsdt = app.ac.acpi.acpi_tables = None
                app.ac.dsdt_patches = []
                app.ac.read_acpi_tables(os.path.join(report_dir, "ACPI"))
                return report
            if choice == "2":
                _, report = app.select_hardware_report()
                return report

    def choose_macos(self, choices):
        default = next((c for c in choices if c["recommended"]), choices[-1])
        while True:
            self.u.head("Paso 2 de 6 - Versión de macOS")
            print("")
            print("Versiones compatibles con tu hardware:")
            print("")
            for c in choices:
                notes = []
                if c["recommended"]:
                    notes.append("\033[1;92mrecomendada\033[0m")
                if c["oclp"]:
                    notes.append("\033[1;93mrequiere OpenCore Legacy Patcher\033[0m")
                if not c["recovery"]:
                    notes.append("sin descarga automática para el USB")
                print("   {:>2}. {}{}".format(c["darwin"], c["name"], "  ({})".format(", ".join(notes)) if notes else ""))
            print("")
            print("Escribe el número (por ejemplo {}). Enter = {}".format(default["darwin"], default["name"]))
            print("Q. Salir del asistente")
            print("")
            choice = self.u.request_input("¿Qué versión quieres instalar?: ").strip().lower()
            if choice == "q":
                return None
            if choice == "":
                return default
            match = next((c for c in choices if str(c["darwin"]) == choice), None)
            if match:
                return match

    def confirm_oclp(self, choice):
        self.u.head("Aviso: OpenCore Legacy Patcher")
        print("")
        print("{} necesita OpenCore Legacy Patcher (OCLP) en tu equipo.".format(choice["name"]))
        print("")
        print("\033[1;93mRiesgos:\033[0m")
        print("- Desactiva protecciones de macOS (SIP y AMFI).")
        print("- Hay que volver a aplicar OCLP después de cada actualización de macOS.")
        print("- OCLP no da soporte oficial a Hackintosh; puede haber inestabilidad.")
        print("")
        return self.u.request_input("¿Continuar con {}? (si/No): ".format(choice["name"])).strip().lower() in ("si", "sí", "s")

    def run(self):
        app = self.app
        report = self.choose_report()
        if not report:
            return

        hardware_report, native, oclp, suggested = app.c.check_compatibility(report)
        choices = macos_choices(native, oclp, suggested)
        if not choices:
            print("Tu hardware no es compatible con ninguna versión de macOS.")
            self._pause()
            return

        while True:
            choice = self.choose_macos(choices)
            if not choice:
                return
            macos_version = choice["version"]
            customized, disabled, needs_oclp = app.h.hardware_customization(hardware_report, macos_version)
            smbios_model = app.s.select_smbios_model(customized, macos_version)
            if not app.ac.ensure_dsdt():
                app.ac.select_acpi_tables()
            app.ac.select_acpi_patches(customized, disabled)
            needs_oclp = app.k.select_required_kexts(customized, macos_version, needs_oclp, app.ac.patches)
            app.s.smbios_specific_options(customized, smbios_model, macos_version, app.ac.patches, app.k)
            if not needs_oclp or self.confirm_oclp(choice):
                break

        self.u.head("Paso 3 de 6 - Resumen")
        print("")
        print("  Equipo:   {}".format(customized.get("Motherboard", {}).get("Name")))
        print("  macOS:    {}{}".format(choice["name"], " (con OCLP)" if needs_oclp else ""))
        print("  SMBIOS:   {}".format(smbios_model))
        if disabled:
            print("  Sin soporte (se desactivan):")
            for device in disabled:
                print("    - {}".format(device))
        print("")
        if self.u.request_input("¿Generar la EFI? (S/n): ").strip().lower() in ("n", "no"):
            return

        try:
            app.o.gather_bootloader_kexts(app.k.kexts, macos_version)
        except Exception as e:
            print("\033[91mError al descargar OpenCore y los kexts: {}\033[0m".format(e))
            self._pause()
            return
        app.build_opencore_efi(customized, disabled, smbios_model, macos_version, needs_oclp)
        efi_dir = os.path.join(app.result_dir, "EFI")

        self.u.head("Paso 4 de 6 - EFI generada")
        print("")
        print("EFI creada en {}".format(efi_dir))
        requirements = app.check_bios_requirements(hardware_report, customized)
        if requirements:
            print("")
            print("\033[93mAjustes necesarios en la BIOS/UEFI:\033[0m")
            for requirement in requirements:
                print("  - {}".format(BIOS_ES.get(requirement, requirement)))
        print("")
        self._pause()

        # Steps 5 (USB map) and 6 (USB installer) live in USBInstaller.create; Q at the disk screen keeps the EFI + map.
        app.usb.create(efi_dir, macos_version, choice["name"])
