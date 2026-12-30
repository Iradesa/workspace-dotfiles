"""Broam: Antigravity's hook group in ~/.gemini/config/hooks.json, and the script that joins the workspace (docs/broam.md)."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "dot_gemini/config/modify_hooks.json"
SETTINGS_TEMPLATE = REPO / "dot_t3/private_userdata/modify_private_settings.json"
SPEC = importlib.util.spec_from_file_location("setup_broam", REPO / "run_after_setup-broam.py")
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)

ADDRESS = "https://broam.example.com"
# Stands in for the package's CLI: notes how it was called and what the key files held, and ends as the test wants.
CLI = """
const fs = require("node:fs");
const [command, ...given] = process.argv.slice(2);
const keys = given.filter((one) => one.startsWith("--key-file=")).map((one) => one.split("="));
fs.appendFileSync(process.env.CALLS, JSON.stringify({ command, given: given.filter((one) => !one.startsWith("--key-file=")),
  keys: Object.fromEntries(keys.map(([, name, file]) => [name, fs.readFileSync(file, "utf8")])),
  private: keys.every(([, , file]) => (fs.statSync(file).mode & 0o077) === 0 && fs.statSync(file).isFile()) }) + "\\n");
if (command === "setup" && fs.existsSync(process.env.CALLS + ".fails")) process.exit(1);
if (command === "setup") { fs.mkdirSync(process.env.HOME + "/.config/broam", { recursive: true }); fs.writeFileSync(process.env.HOME + "/.config/broam/hook.yml", "token: x"); }
"""


class Installed(unittest.TestCase):
    """What workspace-ansible installs, in a temporary folder."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="broam-test-")))
        self.home = self.root / "home"
        self.package = self.root / "usr/local/share/broam-hook/current/dist"
        self.settings = self.root / "etc/broam/hook.yml"
        self.hooks = self.root / "usr/local/lib/broam"
        self.home.mkdir()

    def install(self, content="hook"):
        for folder in (self.package, self.settings.parent, self.hooks):
            folder.mkdir(parents=True, exist_ok=True)
        (self.package / "cli.mjs").write_text('import { createRequire } from "node:module"; const require = createRequire(import.meta.url);' + CLI)
        (self.package / "hook.mjs").write_text(content)
        self.settings.write_text(f'broam-url: "{ADDRESS}"\n')
        hook = self.hooks / f"broam-hook-{hashlib.sha256(content.encode()).hexdigest()[:16]}.mjs"
        hook.write_text(content)
        return hook


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
class AntigravityGroupTests(Installed):
    def render(self, text):
        template = self.root / "template"
        source = TEMPLATE.read_text()
        for path in ("/usr/local/", "/etc/broam/"):
            self.assertIn(path, source)
            source = source.replace(path, f"{self.root}{path}")
        template.write_text(source)
        return subprocess.run(["chezmoi", "execute-template", "--with-stdin", "--file", str(template)],
                              input=text, capture_output=True, text=True, check=True).stdout

    def group(self, hook):
        entry = lambda moment: [{"type": "command", "command": f"node {hook} {moment} antigravity", "timeout": 10}]
        return {"enabled": True, "PreInvocation": entry("begin"), "PostInvocation": entry("end")}

    def test_without_broam_only_the_operator_hook_is_there(self):
        first = self.render("")
        self.assertEqual(list(json.loads(first)), ["wyrd"])
        self.assertEqual(self.render(first), first)

    def test_adds_the_entries_of_setup_once_and_keeps_every_other_group(self):
        hook = self.install()
        first = self.render('{"mine": {"enabled": true}}')
        self.assertEqual(json.loads(first)["broam-hook"], self.group(hook))
        self.assertEqual(set(json.loads(first)), {"mine", "wyrd", "broam-hook"})
        self.assertEqual(self.render(first), first)

    def test_an_upgrade_names_the_new_file_and_stays_switched_off(self):
        before = json.loads(self.render(json.dumps({"broam-hook": self.group(self.install("one"))})))
        before["broam-hook"]["enabled"] = False
        after = json.loads(self.render(json.dumps(before)))["broam-hook"]
        self.assertEqual(after, {**self.group(self.install("one")), "enabled": False})
        self.assertEqual(json.loads(self.render(json.dumps(before)))["broam-hook"]["enabled"], False)
        hook = self.install("two")
        self.assertEqual(json.loads(self.render(json.dumps(before)))["broam-hook"], {**self.group(hook), "enabled": False})

    def test_takes_the_group_out_when_the_hook_is_gone(self):
        hook = self.install()
        first = self.render("")
        for gone in (hook, self.settings):
            with self.subTest(gone=gone.name):
                kept = gone.read_text()
                gone.unlink()
                self.assertEqual(list(json.loads(self.render(first))), ["wyrd"])
                gone.write_text(kept)

    def test_leaves_a_group_that_somebody_else_wrote(self):
        by_hand = {"enabled": True, "PreInvocation": [{"type": "command", "timeout": 10,
                   "command": "/usr/bin/node /home/me/.local/share/broam/broam-hook-0123456789abcdef.mjs begin antigravity"}]}
        for installed in (False, True):
            with self.subTest(installed=installed):
                hook = self.install() if installed else "/x"
                for theirs in (by_hand, {**self.group(hook), "Stop": []}, "text"):
                    self.assertEqual(json.loads(self.render(json.dumps({"broam-hook": theirs})))["broam-hook"], theirs)

    def test_t3_settings_keep_broams_tools_as_a_person_left_them(self):
        tools = {"enabled": False, "transport": {"type": "stdio", "command": "node", "args": ["/x", "mcp"], "env": []}}
        rendered = subprocess.run(["chezmoi", "execute-template", "--with-stdin", "--file", str(SETTINGS_TEMPLATE)],
                                  input=json.dumps({"mcpServers": {"broam": tools}}), capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(rendered)["mcpServers"]["broam"], tools)
        self.assertNotIn("broam", SETTINGS_TEMPLATE.read_text().lower())


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SetupTests(Installed):
    def setUp(self):
        super().setUp()
        self.calls = self.root / "calls"
        programs = self.root / "bin"
        programs.mkdir()
        for name in ("claude", "codex", "agy", "key"):
            (programs / name).write_text("#!/bin/sh\nprintf dummy-key\n")
            (programs / name).chmod(0o755)
        self.enterContext(patch.multiple(script, PACKAGE=self.package, MACHINE_SETTINGS=self.settings,
                                         KEY_COMMAND=[str(programs / "key")], FIRST_WAIT=0.05, LONGEST_WAIT=0.05))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "CALLS": str(self.calls),
                                                  "PATH": f"{programs}:{os.environ['PATH']}"}))

    def made(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def apply(self):
        with contextlib.redirect_stdout(io.StringIO()), patch.object(script, "in_background", lambda work: work()):
            script.main()

    def t3_settings(self, settings):
        path = self.home / ".t3/userdata/settings.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(settings))

    def test_does_nothing_without_the_package(self):
        self.apply()
        self.assertEqual(self.made(), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_joins_once_with_a_key_that_only_exists_in_memory(self):
        self.install()
        self.apply()
        self.apply()
        self.assertEqual(self.made(), [{"command": "setup", "given": [ADDRESS, "--no-color"], "private": True,
                                        "keys": dict.fromkeys(("claudeAgent", "codex", "antigravity"), "dummy-key")}])
        for path in self.root.rglob("*"):
            if path.is_file() and path.parent.name != "bin" and path != self.calls:
                self.assertNotIn(b"dummy-key", path.read_bytes(), path)

    def test_joins_again_after_an_upgrade_another_address_or_a_rebuild(self):
        self.install()
        self.apply()
        self.install("a later hook")
        self.apply()
        self.assertEqual(len(self.made()), 2)
        self.settings.write_text('broam-url: "https://other.example.com"\n')
        self.apply()
        self.assertEqual(self.made()[-1]["given"][0], "https://other.example.com")
        (self.home / ".config/broam/hook.yml").unlink()
        self.apply()
        self.assertEqual(len(self.made()), 4)

    def test_names_the_agents_that_t3_code_has(self):
        self.install()
        self.t3_settings({"providerInstances": {"codex": {"driver": "codex", "enabled": False}, "work": {"driver": "codex"},
                                                "cursor": {"driver": "cursor", "enabled": True}}})
        self.apply()
        self.assertEqual(set(self.made()[0]["keys"]), {"claudeAgent", "antigravity", "work"})

    def test_a_new_antigravity_profile_gets_our_hooks_before_setup_writes_its_own(self):
        self.install()
        shared = self.home / ".gemini/config/hooks.json"
        shared.parent.mkdir(parents=True)
        shared.write_text('{"wyrd": {}}')
        profiles = self.home / ".t3/userdata/providers/antigravity"
        self.t3_settings({"providerInstances": {name: {"driver": "antigravity"} for name in ("empty", "theirs")}})
        file = lambda name: profiles / hashlib.sha256(name.encode()).hexdigest() / "config/hooks.json"
        for name, content in (("empty", ""), ("theirs", "{}")):
            file(name).parent.mkdir(parents=True)
            file(name).write_text(content)
        self.apply()
        self.assertEqual(file("antigravity").readlink(), shared)
        self.assertEqual(file("empty").readlink(), shared)
        self.assertEqual(file("theirs").read_text(), "{}")
        self.assertFalse(file("theirs").is_symlink())
        self.assertEqual(shared.read_text(), '{"wyrd": {}}')

    def test_tries_until_broam_answers_and_stops_when_the_address_goes(self):
        self.install()
        fails = Path(f"{self.calls}.fails")
        fails.touch()
        tries = []
        with patch.object(script.time, "sleep", lambda _: tries.append(1) or (len(tries) == 3 and fails.unlink())):
            self.apply()
        self.assertEqual(len(self.made()), 4)
        fails.touch()
        self.install("a later hook")
        with patch.object(script.time, "sleep", lambda _: self.settings.unlink()):
            self.apply()
        self.assertEqual(len(self.made()), 5)

    def test_an_apply_does_not_wait_and_a_second_one_starts_no_other(self):
        self.install()
        fails = Path(f"{self.calls}.fails")
        fails.touch()
        with contextlib.redirect_stdout(io.StringIO()):
            started = time.monotonic()
            script.main()
            script.main()
        self.assertLess(time.monotonic() - started, 5)
        fails.unlink()
        joined = self.home / ".local/state/broam/joined.json"
        while not joined.exists() and time.monotonic() - started < 20:
            time.sleep(0.05)
        self.assertTrue(joined.exists())
        self.assertEqual((self.home / ".local/state/broam/setup.log").read_text(), "")

    def test_takes_broam_out_when_the_address_is_gone(self):
        self.install()
        self.apply()
        self.settings.unlink()
        self.apply()
        self.assertEqual(self.made()[-1]["command"], "remove")
        self.assertFalse((self.home / ".local/state/broam/joined.json").exists())


if __name__ == "__main__":
    unittest.main()
