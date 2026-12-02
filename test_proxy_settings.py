import json
from pathlib import Path
import tempfile
import unittest

from proxy_settings import ENDPOINT, PROVIDERS, configure


class ProxySettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.settings = self.directory / "settings.json"
        self.upstream = self.directory / "upstream.txt"

    def test_reinstall_then_uninstall_restores_preexisting_settings(self):
        original = {
            "own_proxy": "127.0.0.1:8118",
            "own_proxy_enabled": True,
            "disabled_providers": [PROVIDERS[0], "another provider"],
            "vpn_detect": True,
            "debug_route": "",
        }
        self.upstream.write_text(original["own_proxy"] + "\n")
        self.settings.write_text(json.dumps(original))
        configure(self.directory, "install")
        configure(self.directory, "install")
        current = json.loads(self.settings.read_text())
        self.assertEqual(current["debug_route"], "own")
        self.assertIs(current["vpn_detect"], False)
        self.assertEqual(self.upstream.read_text().strip(), ENDPOINT)
        self.assertEqual(set(current["disabled_providers"]), {*PROVIDERS, "another provider"})

        current["theme"] = "dark"
        current["disabled_providers"].append("later choice")
        self.settings.write_text(json.dumps(current))
        configure(self.directory, "uninstall")
        expected = {**original, "theme": "dark"}
        expected["disabled_providers"] = [*original["disabled_providers"], "later choice"]
        self.assertEqual(json.loads(self.settings.read_text()), expected)
        self.assertEqual(self.upstream.read_text(), original["own_proxy"] + "\n")

    def test_preserves_a_proxy_selected_after_install(self):
        configure(self.directory, "install")
        current = json.loads(self.settings.read_text())
        current.update(own_proxy="127.0.0.1:8119", own_proxy_enabled=True, own_proxy_at=200)
        self.settings.write_text(json.dumps(current))
        self.upstream.write_text(current["own_proxy"] + "\n")
        configure(self.directory, "uninstall")
        restored = json.loads(self.settings.read_text())
        self.assertEqual(restored["own_proxy"], "127.0.0.1:8119")
        self.assertIs(restored["own_proxy_enabled"], True)
        self.assertEqual(restored["own_proxy_at"], 200)
        self.assertEqual(self.upstream.read_text().strip(), restored["own_proxy"])

    def test_invalid_settings_are_left_intact(self):
        self.settings.write_text("{")
        with self.assertRaises(ValueError):
            configure(self.directory, "install")
        self.assertEqual(self.settings.read_text(), "{")
        self.assertFalse(self.upstream.exists())


if __name__ == "__main__":
    unittest.main()
