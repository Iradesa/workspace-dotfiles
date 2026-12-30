"""Apply the kynes upgrade and its client config in a scratch home, without Homebrew or the Kynes service."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = ("run_onchange_after_brew-minimum-versions.sh.tmpl", "run_after_kynes-client.sh.tmpl")
CONFIG = 'service-url: "https://kynes.internal"\nssh-identity: "cert:comment:kynes-client"\n'

# As the released CLIs do: before 0.3.0, a client.yml that holds ssh-identity is refused, even by verify
KYNES = r'''#!/bin/bash
version=$(cat "$STATE/version")
[ "$1" != --version ] || { echo "kynes $version"; exit; }
echo "$version $*" >>"$STATE/calls"
if [[ $version != 0.3.* ]] && grep -qs ssh-identity "${XDG_CONFIG_HOME:-$HOME/.config}/kynes/client.yml"; then
  echo "error: holds a setting that does not exist here" >&2
  exit 2
fi
'''
# Fails the apply that would leave an old kynes with the new file, at the moment of the upgrade
BREW = r'''#!/bin/bash
echo "brew $*" >>"$STATE/calls"
[ "$1" = upgrade ] || exit 0
kynes verify || touch "$STATE/broken"
cp "$STATE/available" "$STATE/version"
'''


class KynesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kynes-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home, self.bin, self.state, self.source = (self.root / name for name in ("home", "bin", "state", "source"))
        for folder in (self.home, self.bin, self.state, self.source):
            folder.mkdir()
        shutil.copytree(REPO / ".chezmoidata", self.source / ".chezmoidata")
        for script in SCRIPTS:
            shutil.copy(REPO / script, self.source)
        (self.root / "chezmoi.yaml").write_text("")
        self.config = self.home / ".config/kynes/client.yml"
        self.write("brew", BREW)

    def write(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def install(self, version, available="0.3.0"):
        self.write("kynes", KYNES)
        (self.state / "version").write_text(version)
        (self.state / "available").write_text(available)

    def apply(self):
        """chezmoi itself decides the order of the scripts."""
        return subprocess.run(
            [shutil.which("chezmoi"), "--source", str(self.source), "--destination", str(self.home),
             "--config", str(self.root / "chezmoi.yaml"), "--persistent-state", str(self.root / "state.boltdb"),
             "--cache", str(self.root / "cache"), "apply"],
            text=True, capture_output=True, timeout=60,
            env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "STATE": str(self.state)},
        )

    def written(self):
        return "".join(line for line in self.config.read_text().splitlines(True) if not line.startswith("#"))

    def test_upgrades_an_old_kynes_before_it_writes_the_config(self):
        for version in ("0.1.4", "0.2.0"):
            with self.subTest(version=version):
                self.setUp()
                self.install(version)
                result = self.apply()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.state / "broken").exists())
                self.assertEqual((self.state / "calls").read_text().splitlines(), [
                    "brew upgrade wyrd-company/tools/kynes", f"{version} verify", "0.3.0 config validate --mode client",
                ])
                self.assertEqual(self.written(), CONFIG)

    def test_leaves_an_old_kynes_without_the_config_when_the_upgrade_fails(self):
        self.install("0.1.4", available="0.1.4")
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kynes is still 0.1.4 after brew upgrade", result.stderr)
        self.assertFalse(self.config.exists())

        (self.state / "available").write_text("0.3.0")
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.written(), CONFIG)

    def test_never_writes_a_config_that_kynes_refuses(self):
        self.install("0.2.0")
        (self.source / SCRIPTS[0]).unlink()
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kynes 0.2.0 does not accept the client configuration", result.stderr)
        self.assertFalse(self.config.exists())

    def test_restores_a_changed_config_and_leaves_a_current_one_alone(self):
        self.install("0.3.0")
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)
        first = self.config.stat()
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual((self.config.stat().st_ino, self.config.stat().st_mtime_ns), (first.st_ino, first.st_mtime_ns))
        self.config.write_text("offline: true\n")
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.written(), CONFIG)

    def test_does_nothing_without_kynes(self):
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()
