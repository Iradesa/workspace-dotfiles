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
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "dot_gemini/config/modify_hooks.json"
KEEP = REPO / "run_before_keep-broam-command.sh"
SETTINGS_TEMPLATE = REPO / "dot_t3/private_userdata/modify_private_settings.json"
SPEC = importlib.util.spec_from_file_location("setup_broam", REPO / "run_after_setup-broam.py")
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)

ADDRESS = "https://broam.example.com"
# Stands in for the package's CLI: notes how it was called and what the key files held, changes T3 Code's settings as the real
# one does, and ends as the test wants. With `.silent` it leaves T3 Code's settings alone and ends well all the same.
CLI = """
const fs = require("node:fs"), crypto = require("node:crypto");
const [command, ...given] = process.argv.slice(2);
const counted = ["claudeAgent", "work"], unknown = given.map((one) => one.match(/^--key-file=([^=]+)=/)?.[1]).find((name) => name && !counted.includes(name));
if (unknown) {
  console.error(process.env.REFUSAL ?? `\u2717 Unknown provider instance "${unknown}" for --key-file. Installed: ${counted.join(", ")}. Nothing was changed.`);
  process.exit(2);
}
const keys = given.filter((one) => one.startsWith("--key-file=")).map((one) => one.split("="));
fs.appendFileSync(process.env.CALLS, JSON.stringify({ command, given: given.filter((one) => !one.startsWith("--key-file=")),
  keys: Object.fromEntries(keys.map(([, name, file]) => [name, fs.readFileSync(file, "utf8")])),
  private: keys.every(([, , file]) => (fs.statSync(file).mode & 0o077) === 0 && fs.statSync(file).isFile()) }) + "\\n");
if (fs.existsSync(process.env.CALLS + ".fails")) process.exit(1);
if (command === "setup") { fs.mkdirSync(process.env.HOME + "/.config/broam", { recursive: true }); fs.writeFileSync(process.env.HOME + "/.config/broam/hook.yml", "token: x"); }
const file = process.env.HOME + "/.t3/userdata/settings.json";
const settings = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {}, servers = settings.mcpServers ??= {};
if (fs.existsSync(process.env.CALLS + ".during")) { fs.renameSync(process.env.CALLS + ".during", process.env.CALLS + ".ran"); require("node:child_process").execFileSync("sh", [process.env.CALLS + ".ran"]); }
if (!fs.existsSync(process.env.CALLS + ".silent")) {
  if (command === "remove") delete servers.broam;
  else if (!servers.broam || servers.broam.transport) {
    const hook = crypto.createHash("sha256").update(HOOK).digest("hex").slice(0, 16);
    servers.broam = { enabled: servers.broam?.enabled ?? true, transport: { type: "stdio", command: "node", args: [`/usr/local/lib/broam/broam-hook-${hook}.mjs`, "mcp"], env: [] } };
  }
  fs.mkdirSync(require("node:path").dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(settings));
}
"""


def no_waiting(sleep):
    """Call this where the script waits. Not time.sleep itself, which subprocess also uses in some versions of Python."""
    return patch.object(script, "time", SimpleNamespace(sleep=sleep))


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
        (self.package / "cli.mjs").write_text('import { createRequire } from "node:module"; const require = createRequire(import.meta.url);' + f"const HOOK = {json.dumps(content)};" + CLI)
        (self.package / "hook.mjs").write_text(content)
        self.settings.write_text(f'broam-url: "{ADDRESS}"\n')
        hook = self.hooks / f"broam-hook-{hashlib.sha256(content.encode()).hexdigest()[:16]}.mjs"
        hook.write_text(content)
        return hook

    def keep(self):
        """What chezmoi runs before it writes any file."""
        script = KEEP.read_text()
        for path in ("/usr/local/", "/etc/broam/"):
            self.assertIn(path, script)
            script = script.replace(path, f"{self.root}{path}")
        result = subprocess.run(["sh", "-c", script], env={**os.environ, "HOME": str(self.home)}, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout + result.stderr, "")


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
class AntigravityGroupTests(Installed):
    def render(self, text):
        template = self.root / "template"
        source = TEMPLATE.read_text().replace("joinPath .chezmoi.homeDir", f'joinPath "{self.home}"')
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

    def install(self, content="hook"):
        hook = super().install(content)
        self.keep()
        return hook

    def joined_before(self):
        command = self.home / ".t3/userdata/broam-hook/cli.mjs"
        command.parent.mkdir(parents=True, exist_ok=True)
        command.touch()

    def test_no_group_without_the_command_that_takes_it_out(self):
        self.install()
        shutil.rmtree(self.home / ".t3")
        self.assertEqual(list(json.loads(self.render(""))), ["wyrd"])

    def test_a_first_apply_that_stops_after_the_group_can_still_be_taken_back(self):
        self.install()
        first = self.render("")
        self.assertIn("broam-hook", json.loads(first))
        for folder in ("usr", "etc"):
            shutil.rmtree(self.root / folder)
        self.assertEqual(list(json.loads(self.render(first))), ["wyrd"])

    def test_takes_the_group_out_when_the_hook_is_gone(self):
        self.joined_before()
        hook = self.install()
        first = self.render("")
        for gone in (hook, self.settings):
            with self.subTest(gone=gone.name):
                kept = gone.read_text()
                gone.unlink()
                self.assertEqual(list(json.loads(self.render(first))), ["wyrd"])
                gone.write_text(kept)

    def test_a_group_that_is_switched_off_stays_while_only_the_package_is_missing(self):
        self.joined_before()
        off = {"broam-hook": {**self.group(self.install()), "enabled": False}}
        shutil.rmtree(self.package)
        self.assertEqual(json.loads(self.render(json.dumps(off)))["broam-hook"], off["broam-hook"])
        self.settings.unlink()
        self.assertEqual(list(json.loads(self.render(json.dumps(off)))), ["wyrd"])

    def test_points_a_group_that_setup_moved_to_its_own_copy_back_to_the_machines_hook(self):
        self.joined_before()
        hook = self.install()
        for enabled in (False, True):
            moved = {**self.group(f"{self.home}/.local/share/broam/broam-hook-0123456789abcdef.mjs"), "enabled": enabled}
            moved = json.loads(json.dumps(moved).replace("node ", "/opt/node/bin/node "))
            with self.subTest(enabled=enabled):
                self.assertEqual(json.loads(self.render(json.dumps({"broam-hook": moved})))["broam-hook"], {**self.group(hook), "enabled": enabled})

    def test_leaves_the_group_of_a_setup_by_hand_where_there_was_never_an_address(self):
        for folder in ("/usr/local/lib/broam", f"{self.home}/.local/share/broam"):
            by_hand = {"broam-hook": self.group(f"{folder}/broam-hook-0123456789abcdef.mjs")}
            self.assertEqual(json.loads(self.render(json.dumps(by_hand)))["broam-hook"], by_hand["broam-hook"])

    def test_leaves_a_group_that_somebody_else_wrote(self):
        by_hand = {"enabled": True, "PreInvocation": [{"type": "command", "timeout": 10,
                   "command": "/usr/bin/node /home/me/.local/share/broam/broam-hook-0123456789abcdef.mjs begin antigravity"}]}
        for installed in (False, True):
            with self.subTest(installed=installed):
                hook = self.install() if installed else self.joined_before() or "/x"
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
        self.keep()
        with contextlib.redirect_stdout(io.StringIO()), patch.object(script, "in_background", lambda work: work()):
            script.main()

    def t3_settings(self, settings):
        path = self.home / ".t3/userdata/settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings))

    def tools(self):
        return json.loads((self.home / ".t3/userdata/settings.json").read_text())["mcpServers"].get("broam")

    def during(self, command):
        """Something that happens while `broam-hook` runs."""
        Path(f"{self.calls}.during").write_text(command)

    def gone(self):
        """The address is taken away and the workspace is rebuilt: only what is mounted from outside is left."""
        for folder in (self.root / "usr", self.root / "etc", self.home / ".config", self.home / ".local"):
            shutil.rmtree(folder, ignore_errors=True)

    def test_does_nothing_without_the_package(self):
        self.apply()
        self.assertEqual(self.made(), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_joins_once_with_a_key_that_only_exists_in_memory(self):
        self.install()
        self.apply()
        self.apply()
        self.assertEqual(self.made(), [{"command": "setup", "given": [ADDRESS, "--no-color"], "private": True,
                                        "keys": {"claudeAgent": "dummy-key", "work": "dummy-key"}}])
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

    def test_says_why_when_broam_does_not_tell_which_agents_it_counts(self):
        self.install()
        with patch.dict(os.environ, {"REFUSAL": "https://broam.example.com does not answer. Nothing was changed."}), \
                no_waiting(Mock(side_effect=InterruptedError)), self.assertRaises(InterruptedError):
            self.apply()
        self.assertEqual(self.made(), [])
        self.assertIn("does not answer", (script.state_folder() / "broam.log").read_text())

    def test_a_new_antigravity_profile_gets_our_hooks_before_setup_writes_its_own(self):
        self.install()
        shared = self.home / ".gemini/config/hooks.json"
        shared.parent.mkdir(parents=True)
        shared.write_text('{"wyrd": {}}')
        profiles = self.home / ".t3/userdata/providers/antigravity"
        file = lambda name: profiles / hashlib.sha256(name.encode()).hexdigest() / "config/hooks.json"
        on = {"driver": "antigravity", "enabled": True}
        self.t3_settings({"providers": {"antigravity": {"enabled": True}, "codex": {"enabled": True}}, "providerInstances": {
            "empty": on, "theirs": on, "nested": {"driver": "antigravity", "config": {"enabled": True}},
            "off": {**on, "enabled": False}, "unset": {"driver": "antigravity"}, "other": {"driver": "codex", "enabled": True}}})
        for name, content in (("empty", ""), ("theirs", "{}")):
            file(name).parent.mkdir(parents=True)
            file(name).write_text(content)
        self.apply()
        for name in ("antigravity", "empty", "nested"):
            self.assertEqual(file(name).readlink(), shared, name)
        self.assertEqual(file("theirs").read_text(), "{}")
        self.assertFalse(file("theirs").is_symlink())
        self.assertEqual(len(list(profiles.iterdir())), 4)
        self.assertEqual(shared.read_text(), '{"wyrd": {}}')
        # one that comes after the workspace has joined
        self.t3_settings({"mcpServers": {"broam": self.tools()}, "providerInstances": {"later": on}})
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(file("later").readlink(), shared)

    def test_does_not_join_without_the_command_that_takes_broam_out(self):
        self.install()
        with patch.object(self, "keep"), no_waiting(Mock(side_effect=InterruptedError)), self.assertRaises(InterruptedError):
            self.apply()
        self.assertEqual(self.made(), [])
        self.assertIn("is missing", (script.state_folder() / "broam.log").read_text())

    def test_tries_until_broam_answers_and_stops_when_the_address_goes(self):
        self.install()
        fails = Path(f"{self.calls}.fails")
        fails.touch()
        tries = []
        with no_waiting(lambda _: tries.append(1) or (len(tries) == 3 and fails.unlink())):
            self.apply()
        self.assertEqual(len(self.made()), 4)
        fails.touch()
        self.install("a later hook")
        with no_waiting(lambda _: (self.settings.unlink(), fails.unlink())):
            self.apply()
        self.assertEqual([call["command"] for call in self.made()[4:]], ["setup", "remove"])
        self.assertTrue(script.settled())

    def test_an_apply_does_not_wait_and_a_second_one_starts_no_other(self):
        self.install()
        self.keep()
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
        self.assertEqual((self.home / ".local/state/broam/broam.log").read_text(), "")

    def test_tries_again_when_t3_code_did_not_get_the_tools(self):
        self.install()
        silent = Path(f"{self.calls}.silent")
        silent.touch()
        with no_waiting(lambda _: None):
            self.apply()
        self.assertEqual(len(self.made()), script.UNCONFIRMED_TRIES)  # and not for ever
        silent.unlink()
        self.apply()
        self.assertTrue(script.settled())
        self.assertTrue(self.tools()["enabled"])

    def test_a_server_of_somebody_else_under_broams_name_is_no_reason_to_try_again(self):
        self.install()
        theirs = {"url": "https://example.com/mcp"}
        self.t3_settings({"mcpServers": {"broam": theirs}})
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(self.tools(), theirs)

    def test_knows_the_entries_of_setup(self):
        name = "broam-hook-0123456789abcdef.mjs"
        for args, expected in (([f"/usr/local/lib/broam/{name}", "mcp"], name), ([f"{self.home}/.local/share/broam/{name}", "mcp"], name),
                               ([f"/opt/theirs/{name}", "mcp"], None), ([f"/usr/local/lib/broam/{name}", "mcp", "more"], None), ("text", None)):
            with self.subTest(args=args):
                self.assertEqual(script.hook_of({"transport": {"command": "node", "args": args}}), expected)
        self.assertIsNone(script.hook_of({"transport": {"command": "node", "args": [f"/usr/local/lib/broam/{name}", "mcp"], "env": [{"name": "A", "value": "b"}]}}))
        self.assertIsNone(script.hook_of(None))
        self.assertIsNone(script.hook_of({"url": "https://example.com/mcp"}))

    def test_an_upgrade_while_setup_runs_is_joined_too(self):
        self.install("a later hook")
        later = [(path, path.read_bytes()) for path in self.package.iterdir()]
        self.install()
        for path, content in later:
            Path(f"{path}.later").write_bytes(content)
        self.during("".join(f"mv '{path}.later' '{path}'\n" for path, _ in later))
        self.apply()
        self.assertEqual(len(self.made()), 2)
        self.assertEqual(json.loads((script.state_folder() / "joined.json").read_text()), script.wanted())
        self.assertEqual(script.wanted()["hook"], hashlib.sha256(b"a later hook").hexdigest())

    def test_an_address_that_goes_while_setup_runs_is_left_by_the_same_process(self):
        self.install()
        self.during(f"rm '{self.settings}'")
        with script.only_one() as mine:  # an apply meanwhile finds the lock taken and does nothing itself
            self.assertTrue(mine)
            script.settle()
            self.assertEqual(self.made(), [])
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup", "remove"])
        self.assertIsNone(self.tools())
        self.assertTrue(script.settled())

    def test_an_address_that_comes_back_while_broam_is_taken_out_is_joined_by_the_same_process(self):
        self.install()
        self.apply()
        self.settings.rename(f"{self.settings}.away")
        self.during(f"mv '{self.settings}.away' '{self.settings}'")
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup", "remove", "setup"])
        self.assertTrue(script.settled())
        self.assertTrue(script.leaving_command().exists())
        self.assertIsNotNone(self.tools())

    def test_takes_broam_out_after_a_rebuild_without_the_package(self):
        self.install()
        self.t3_settings({"mcpServers": {"mine": {"enabled": True}}})
        self.apply()
        self.assertIsNotNone(self.tools())
        self.gone()
        self.apply()
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup", "remove"])
        self.assertIsNone(self.tools())
        self.assertFalse((self.home / ".t3/userdata/broam-hook").exists())
        self.assertFalse((self.home / ".local/state/broam/joined.json").exists())

    def test_tries_again_to_take_broam_out(self):
        self.install()
        self.apply()
        self.gone()
        silent = Path(f"{self.calls}.silent")
        silent.touch()
        waits = []
        def sleep(seconds):
            waits.append(seconds)
            if len(self.made()) == 12:  # T3 Code takes changes again, after more tries than joining would get
                silent.unlink(missing_ok=True)
        with no_waiting(sleep):
            self.apply()
        self.assertGreater(len(self.made()), 12)
        self.assertIsNone(self.tools())
        self.assertTrue(script.settled())

    def test_settings_that_cannot_be_read_do_not_show_that_broam_is_out(self):
        self.install()
        self.apply()
        self.gone()
        Path(f"{self.calls}.silent").touch()
        settings = self.home / ".t3/userdata/settings.json"
        whole = settings.read_text()
        with patch.object(script, "in_background", lambda work: None), no_waiting(lambda _: settings.write_text(whole[:-5])), \
                contextlib.redirect_stdout(io.StringIO()):
            script.main()
        self.assertFalse(script.settled())
        self.assertTrue(script.leaving_command().exists())

    def test_leaves_a_setup_by_hand_alone_where_there_was_never_an_address(self):
        by_hand = {"mcpServers": {"broam": {"enabled": True, "transport": {"type": "stdio", "command": "node", "env": [],
                   "args": ["/usr/local/lib/broam/broam-hook-0123456789abcdef.mjs", "mcp"]}}}}
        self.t3_settings(by_hand)
        self.apply()
        self.assertEqual(self.made(), [])
        self.assertEqual(self.tools(), by_hand["mcpServers"]["broam"])

    def test_keeps_everything_while_only_the_package_is_missing(self):
        self.install()
        self.apply()
        before = self.tools()
        self.gone()
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(f'broam-url: "{ADDRESS}"\n')
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(self.tools(), before)

if __name__ == "__main__":
    unittest.main()
