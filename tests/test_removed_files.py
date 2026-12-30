"""models.yml goes from a home once its published skills no longer name it."""

from pathlib import Path
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]


class RemovedFilesTests(unittest.TestCase):
    def apply(self, dispatch):
        """Apply models.yml in a home with this published skill: whether the file is left, and what chezmoi said."""
        with tempfile.TemporaryDirectory(prefix="removed-files-test-") as temporary:
            root = Path(temporary)
            home = root / "home"
            published = home / ".agents/skills/epic-orchestration/references/dispatch.md"
            published.parent.mkdir(parents=True)
            if dispatch is not None:
                published.write_text(dispatch)
            (home / "models.yml").write_text("- model: example\n")
            config = root / "chezmoi.yaml"
            config.write_text("safe: false\n")
            result = subprocess.run(
                ["chezmoi", "--source", str(REPO), "--destination", str(home), "--config", str(config),
                 "--persistent-state", str(root / "state.boltdb"), "--cache", str(root / "cache"),
                 "apply", str(home / "models.yml")],
                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            )
            return (home / "models.yml").exists(), result.returncode, result.stderr

    def test_models_yml(self):
        for dispatch in ("Look it up in [models.yml](~/models.yml).\n", None):
            left, status, said = self.apply(dispatch)
            self.assertTrue(left)
            self.assertEqual(status, 1)
            self.assertIn("models.yml: not managed", said)
        left, status, said = self.apply("Look it up with `models list`.\n")
        self.assertEqual((left, status), (False, 0), said)


if __name__ == "__main__":
    unittest.main()
