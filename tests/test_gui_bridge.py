import io
import json
import unittest

from Scripts import gui_bridge
from Scripts import utils


class BridgeProtocol(unittest.TestCase):
    def setUp(self):
        self.saved = {name: getattr(utils.Utils, name) for name in
                      ("head", "request_input", "progress_bar", "exit_program", "adjust_window_size")}

    def tearDown(self):
        for name, fn in self.saved.items():
            setattr(utils.Utils, name, fn)

    def make(self, replies=()):
        out = io.StringIO()
        screen = gui_bridge.Screen(io.StringIO())
        inp = io.StringIO("".join(json.dumps(r) + "\n" for r in replies))
        bridge = gui_bridge.Bridge(inp, out, screen)
        bridge.patch_utils()
        return bridge, out, screen

    def events(self, out):
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_console_question_becomes_prompt_event(self):
        bridge, out, screen = self.make([{"answer": "3"}])
        u = utils.Utils()
        u.head("Codec layout")
        screen.write("\033[1;93m1. Layout 3\033[0m\n")
        self.assertEqual(u.request_input("Elige: "), "3")
        prompt = self.events(out)[0]
        self.assertEqual(prompt, {"event": "prompt", "title": "Codec layout", "text": "1. Layout 3", "prompt": "Elige: "})

    def test_cancel_ends_command_without_crash(self):
        bridge, out, _ = self.make([{"cancel": True}])
        bridge.report_summary = lambda: utils.Utils().request_input("?")
        bridge.handle({"id": 7, "cmd": "report_summary"})
        error = self.events(out)[-1]
        self.assertEqual((error["event"], error["id"], error["cancelled"]), ("error", 7, True))

    def test_unknown_and_private_commands_rejected(self):
        bridge, out, _ = self.make()
        bridge.handle({"id": 1, "cmd": "_send"})
        bridge.handle({"id": 2, "cmd": "serve"})
        self.assertEqual([e["event"] for e in self.events(out)], ["error", "error"])

    def test_create_usb_needs_confirm_word(self):
        bridge, out, _ = self.make()
        bridge.state = {"disks": {2: {"Number": 2}}, "efi_dir": "x", "macos_version": "23.99.99"}
        bridge.handle({"id": 3, "cmd": "create_usb", "args": {"number": 2, "confirm": "ERASE"}})
        self.assertIn("No se borró nada", self.events(out)[-1]["message"])

    def test_screen_acts_like_a_stream(self):
        screen = gui_bridge.Screen(io.StringIO())
        self.assertFalse(screen.isatty())
        screen.write("x")
        self.assertEqual(screen.getvalue(), "x")  # delegated to the log stream

    def test_progress_event(self):
        bridge, out, _ = self.make()
        utils.Utils().progress_bar("EFI", ["a", "b"], 1)
        utils.Utils().progress_bar("EFI", ["a", "b"], 0, done=True)
        self.assertEqual([e["current"] for e in self.events(out)], [1, 2])


if __name__ == "__main__":
    unittest.main()
