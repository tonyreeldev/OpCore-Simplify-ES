"""Regression test: the EFI choices for the HP 15-ef2xxx (Ryzen 7 5700U) must not change silently.

Run from the project root:  python -m unittest discover tests -v
If a dataset/logic update changes a decision on purpose, update the expected values below.
"""
import contextlib
import io
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT = os.path.join(ROOT, "SysReport", "Report.json")
ACPI_DIR = os.path.join(ROOT, "SysReport", "ACPI")
MACOS = "22.99.99"  # Ventura 13

EXPECTED_NATIVE = ("19.0.0", "25.99.99")
EXPECTED_OCLP = ("25.99.99", "23.0.0")
EXPECTED_SUGGESTED = "22.99.99"
EXPECTED_DISABLED = {
    "Sound: AMD Audio Device (Microphone Array)",
    "Bluetooth: Realtek Wireless Bluetooth Adapter",
}
EXPECTED_SMBIOS = "MacBookPro16,2"
EXPECTED_PATCHES = {
    "ALS", "BATP", "CMOS", "FakeEC", "PLUG", "PNLF", "RTCAWAC", "USB Reset", "USBX", "XOSI",
}
EXPECTED_KEXTS = {
    "Lilu", "VirtualSMC", "SMCBatteryManager", "SMCLightSensor", "NootedRed", "AppleALC",
    "AirPort_RTW89", "GenericUSBXHCI", "USBToolBox", "UTBDefault", "VoodooPS2Controller",
    "VoodooI2C", "VoodooI2CHID", "NVMeFix", "ForgedInvariant", "AppleMCEReporterDisabler",
    "BrightnessKeys", "ECEnabler", "RestrictEvents",
}


@unittest.skipUnless(os.path.isfile(REPORT) and os.path.isdir(ACPI_DIR), "SysReport/ not present")
class MyHardwareRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from Scripts import utils
        # The pipeline is interactive; answer every prompt with Enter (default choice).
        cls._orig = (utils.Utils.request_input, utils.Utils.head)
        utils.Utils.request_input = lambda *a, **k: ""
        utils.Utils.head = lambda *a, **k: None
        try:
            from Scripts import acpi_guru, compatibility_checker, hardware_customizer, kext_maestro, smbios
            with open(REPORT, encoding="utf-8") as f:
                report = json.load(f)
            with contextlib.redirect_stdout(io.StringIO()):
                hr, cls.native, cls.oclp, cls.suggested = compatibility_checker.CompatibilityChecker().check_compatibility(report)
                cust, disabled, needs_oclp = hardware_customizer.HardwareCustomizer().hardware_customization(hr, MACOS)
                cls.disabled = set(disabled or {})
                cls.smbios = smbios.SMBIOS().select_smbios_model(cust, MACOS)
                ac = acpi_guru.ACPIGuru()
                ac.read_acpi_tables(ACPI_DIR)
                cls.dsdt_loaded = bool(ac.dsdt)
                ac.select_acpi_patches(cust, disabled)
                cls.patches = {p.name for p in ac.patches if p.checked}
                k = kext_maestro.KextMaestro()
                cls.needs_oclp = k.select_required_kexts(cust, MACOS, needs_oclp, ac.patches)
                cls.kexts = {x.name for x in k.kexts if x.checked}
        finally:
            utils.Utils.request_input, utils.Utils.head = cls._orig

    def test_macos_compatibility(self):
        self.assertEqual(self.native, EXPECTED_NATIVE)
        self.assertEqual(self.oclp, EXPECTED_OCLP)
        self.assertEqual(self.suggested, EXPECTED_SUGGESTED)

    def test_disabled_devices(self):
        self.assertEqual(self.disabled, EXPECTED_DISABLED)

    def test_smbios(self):
        self.assertEqual(self.smbios, EXPECTED_SMBIOS)

    def test_dsdt_disassembles(self):
        self.assertTrue(self.dsdt_loaded)

    def test_acpi_patches(self):
        self.assertEqual(self.patches, EXPECTED_PATCHES)

    def test_kexts(self):
        self.assertEqual(self.kexts, EXPECTED_KEXTS)

    def test_ventura_needs_no_oclp(self):
        self.assertFalse(self.needs_oclp)


if __name__ == "__main__":
    unittest.main()
