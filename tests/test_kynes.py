"""Apply the kynes upgrade and its client config in a scratch home, without Homebrew or the Kynes service."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = ("run_onchange_after_brew-minimum-versions.sh.tmpl", "run_after_kynes-client.sh.tmpl")
CONFIG = "service-url: https://kynes.internal\nssh-identity: cert:comment:kynes-client\n"

# As the released CLIs do: before 0.3.0, a client.yml that holds ssh-identity is refused, even by verify
KYNES = r'''#!/bin/bash
version=$(cat "$STATE/version")
[ "$1" != --version ] || { echo "kynes $version"; exit; }
echo "$version $1 ${2:-}" >>"$STATE/calls"
config=${KYNES_CONFIG:-$HOME/.config/kynes/client.yml}
[ "${5:-}" != --config ] || config=$6
if [[ $version != 0.3.* ]] && grep -qs ssh-identity "$config"; then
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
        (self.bin / "yq").symlink_to(shutil.which("yq"))

    def write(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def install(self, version, available="0.3.0"):
        self.write("kynes", KYNES)
        (self.state / "version").write_text(version)
        (self.state / "available").write_text(available)

    def apply(self, **settings):
        """chezmoi itself decides the order of the scripts."""
        return subprocess.run(
            [shutil.which("chezmoi"), "--source", str(self.source), "--destination", str(self.home),
             "--config", str(self.root / "chezmoi.yaml"), "--persistent-state", str(self.root / "state.boltdb"),
             "--cache", str(self.root / "cache"), "apply"],
            text=True, capture_output=True, timeout=60,
            env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "STATE": str(self.state), **settings},
        )

    def test_upgrades_an_old_kynes_before_it_writes_the_config(self):
        for version in ("0.1.4", "0.2.0"):
            with self.subTest(version=version):
                self.setUp()
                self.install(version)
                result = self.apply()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.state / "broken").exists())
                self.assertEqual((self.state / "calls").read_text().splitlines(), [
                    "brew upgrade wyrd-company/tools/kynes", f"{version} verify ", "0.3.0 config validate",
                ])
                self.assertEqual(self.config.read_text(), CONFIG)

    def test_leaves_an_old_kynes_without_the_config_when_the_upgrade_fails(self):
        self.install("0.1.4", available="0.1.4")
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kynes is still 0.1.4 after brew upgrade", result.stderr)
        self.assertFalse(self.config.exists())

        (self.state / "available").write_text("0.3.0")
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.config.read_text(), CONFIG)

    def test_never_writes_a_config_that_kynes_refuses(self):
        self.install("0.2.0")
        (self.source / SCRIPTS[0]).unlink()
        valid = self.root / "valid.yml"
        valid.write_text("offline: false\n")
        # KYNES_CONFIG names the file kynes reads by itself, which is not the one to check
        for settings in ({}, {"KYNES_CONFIG": str(valid)}):
            with self.subTest(settings=settings):
                result = self.apply(**settings)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("kynes 0.2.0 does not accept the client configuration", result.stderr)
                self.assertFalse(self.config.exists())

    def test_keeps_the_other_settings_through_the_upgrade(self):
        """kynes verify takes an operator's key from pinned-keys before it asks the service."""
        self.install("0.2.0")
        self.config.parent.mkdir(parents=True)
        self.config.write_text("# Bob's key\npinned-keys:\n  boblangley: abc123\nservice-url: https://old.example\n")
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.config.read_text(), "# Bob's key\npinned-keys:\n  boblangley: abc123\n" + CONFIG)

    def test_a_write_that_fails_leaves_the_config_whole(self):
        self.install("0.3.0")
        self.config.parent.mkdir(parents=True)
        self.config.write_text("pinned-keys:\n  boblangley: abc123\n")
        for tool in ("cp", "install", "mv"):  # each as on a full disk: whatever it writes to is left empty
            self.write(tool, '#!/bin/bash\n[ "${0##*/}" = mv ] || : >"${@: -1}"\nexit 1\n')
        self.assertNotEqual(self.apply().returncode, 0)
        self.assertEqual(self.config.read_text(), "pinned-keys:\n  boblangley: abc123\n")
        self.assertEqual(list(self.config.parent.iterdir()), [self.config])

    def test_leaves_a_current_config_alone(self):
        self.install("0.3.0")
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)
        first = self.config.stat()
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual((self.config.stat().st_ino, self.config.stat().st_mtime_ns), (first.st_ino, first.st_mtime_ns))

    def test_does_nothing_without_kynes(self):
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()
