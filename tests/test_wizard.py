import unittest

from Scripts import disks_windows
from Scripts import usb_installer as ui
from Scripts import wizard


class WizardLogic(unittest.TestCase):
    def test_choices_for_my_hardware(self):
        # Values check_compatibility returns for the HP 15-ef2xxx report.
        choices = wizard.macos_choices(("19.0.0", "25.99.99"), ("25.99.99", "23.0.0"), "22.99.99")
        self.assertEqual([c["darwin"] for c in choices], list(range(19, 26)))
        recommended = [c for c in choices if c["recommended"]]
        self.assertEqual([c["name"] for c in recommended], ["macOS Ventura 13"])
        self.assertEqual([c["darwin"] for c in choices if c["oclp"]], [23, 24, 25])
        self.assertTrue(all(c["recovery"] for c in choices))
        self.assertEqual(recommended[0]["version"], "22.99.99")

    def test_no_oclp_range(self):
        choices = wizard.macos_choices(("17.0.0", "20.99.99"), None, "20.99.99")
        self.assertEqual([c["darwin"] for c in choices], [17, 18, 19, 20])
        self.assertFalse(any(c["oclp"] for c in choices))

    def test_elevated_wrapper_quotes_paths(self):
        script = disks_windows.elevated_wrapper("Get-Disk", "C:/Users/Tony Reel/o'ut.txt", "C:/e.txt")
        self.assertIn("'C:/Users/Tony Reel/o''ut.txt'", script)
        self.assertIn("exit 1", script)
        self.assertLess(script.index("Get-Disk"), script.index("Out-File"))


if __name__ == "__main__":
    unittest.main()
