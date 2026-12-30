#!/usr/bin/env python3
"""Join the workspace to Broam, or take Broam out again. See docs/broam.md.

workspace-ansible installs the package and /etc/broam/hook.yml where the workspace has Broam's address. Without them this
does nothing. `broam-hook setup` needs the T3 Code server, which starts after the dotfiles are applied, and Broam. So a
process in the background runs it until it succeeds, and an apply neither waits for it nor fails with it.
"""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


PACKAGE = Path("/usr/local/share/broam-hook/current/dist")
MACHINE_SETTINGS = Path("/etc/broam/hook.yml")
KEY_COMMAND = ["/usr/local/bin/xolotl-api-key"]
DRIVERS = {"claudeAgent": "claude", "codex": "codex", "antigravity": "agy"}
FIRST_WAIT, LONGEST_WAIT = 5, 300


def state_folder():
    return Path.home() / ".local/state/broam"


def wanted():
    """Broam's address and the installed version of the hook, or None where there is nothing to join."""
    try:
        address = re.search(r'^broam-url: (".*")$', MACHINE_SETTINGS.read_text(), re.M)
        hook = (PACKAGE / "hook.mjs").read_bytes()
    except OSError:
        return None
    return {"address": json.loads(address[1]), "hook": hashlib.sha256(hook).hexdigest()} if address else None


def has_joined(want):
    # A rebuild keeps neither file, so the workspace joins again after one.
    try:
        joined = json.loads((state_folder() / "joined.json").read_text())
    except (OSError, ValueError):
        return False
    return joined == want and (Path.home() / ".config/broam/hook.yml").exists()


def instances():
    """T3 Code's instances of the coding agents that are installed here, with their agent. All use the workspace's Xolotl key."""
    try:
        settings = json.loads((Path.home() / ".t3/userdata/settings.json").read_text())
    except FileNotFoundError:
        settings = {}
    configured = settings.get("providerInstances") or {}
    found = {**{driver: {"driver": driver} for driver in DRIVERS}, **configured}
    return {name: instance["driver"] for name, instance in found.items()
            if instance.get("driver") in DRIVERS and instance.get("enabled", True)
            and shutil.which(DRIVERS[instance["driver"]])}


def link_antigravity_hooks(name):
    """Link the hooks of a profile that T3 Code has not made yet, as run_after_link-antigravity-t3-profile.sh does later.

    `setup` would write a file of its own there, which that script then leaves alone, so our other hooks would be missing.
    """
    profile = Path.home() / ".t3/userdata/providers/antigravity" / hashlib.sha256(name.encode()).hexdigest()
    hooks = profile / "config/hooks.json"
    shared = Path.home() / ".gemini/config/hooks.json"
    if shared.exists() and not hooks.is_symlink() and not (hooks.exists() and hooks.stat().st_size):
        before = os.umask(0o077)  # T3 Code keeps its profiles to the user
        hooks.parent.mkdir(parents=True, exist_ok=True)
        os.umask(before)
        hooks.unlink(missing_ok=True)
        hooks.symlink_to(shared)


def setup(address, log):
    """Run `broam-hook setup` once. It gets the key as a file that exists in memory alone."""
    agents = instances()
    for name in (name for name, driver in agents.items() if driver == "antigravity"):
        link_antigravity_hooks(name)
    key = subprocess.run(KEY_COMMAND, stdout=subprocess.PIPE, stderr=log, check=True, timeout=30).stdout.strip()
    with open(os.memfd_create("xolotl-key"), "wb", buffering=0) as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(key)
        given = [f"--key-file={name}=/proc/self/fd/{file.fileno()}" for name in agents]
        return subprocess.run(["node", str(PACKAGE / "cli.mjs"), "setup", address, "--no-color", *given],
                              stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                              pass_fds=[file.fileno()], timeout=300).returncode == 0


def join():
    folder = state_folder()
    with open(folder / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # The process of an earlier apply is still at it, and looks at each try for what is wanted now.
        wait = FIRST_WAIT
        while (want := wanted()) and not has_joined(want):
            # The log holds the last try alone.
            with open(folder / "setup.log", "w") as log:
                try:
                    done = setup(want["address"], log)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    print(f"{type(error).__name__}: could not run broam-hook setup.", file=log)
                    done = False
            if done:
                (folder / "joined.json").write_text(json.dumps(want))
                return
            time.sleep(wait)
            wait = min(wait * 2, LONGEST_WAIT)


def in_background(work):
    if os.fork():
        return
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for stream in (0, 1, 2):
        os.dup2(null, stream)
    try:
        work()
    finally:
        os._exit(0)


def main():
    if not (PACKAGE / "cli.mjs").exists():
        return
    if not MACHINE_SETTINGS.exists():
        # The address is gone, and the package is here for this alone.
        subprocess.run(["node", str(PACKAGE / "cli.mjs"), "remove", "--no-color"], stdin=subprocess.DEVNULL, timeout=120)
        (state_folder() / "joined.json").unlink(missing_ok=True)
        return
    want = wanted()
    if want and not has_joined(want):
        state_folder().mkdir(parents=True, exist_ok=True)
        print(f"Joining Broam at {want['address']} in the background: {state_folder() / 'setup.log'}")
        sys.stdout.flush()
        in_background(join)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"broam: {error}", file=sys.stderr)
