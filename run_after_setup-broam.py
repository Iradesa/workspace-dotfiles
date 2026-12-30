#!/usr/bin/env python3
"""Join the workspace to Broam, or take Broam out again. See docs/broam.md.

workspace-ansible installs the package and /etc/broam/hook.yml where the workspace has Broam's address. Without them this
does nothing. `broam-hook setup` needs the T3 Code server, which starts after the dotfiles are applied, and Broam. So a
process in the background runs it until it succeeds, and an apply neither waits for it nor fails with it.
"""

from contextlib import contextmanager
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
FIRST_WAIT, LONGEST_WAIT = 5, 300
UNCONFIRMED_TRIES = 5


def t3_state():
    return Path.home() / ".t3/userdata"


def t3_settings():
    """T3 Code's settings. Raises ValueError when the file cannot be read as such, for example while it is being written."""
    try:
        return mapping(json.loads((t3_state() / "settings.json").read_text()))
    except FileNotFoundError:
        return {}


def mapping(value):
    return value if isinstance(value, dict) else {}


def state_folder():
    return Path.home() / ".local/state/broam"


def leaving_command():
    """The copy of the package's command that run_before_keep-broam-command.sh keeps where the dotfiles joined the workspace."""
    return t3_state() / "broam-hook/cli.mjs"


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


def settled():
    """Whether this workspace is as its address says."""
    if not MACHINE_SETTINGS.exists():
        return not leaving_command().exists()
    want = wanted()
    return not want or has_joined(want)


def confirmed(right):
    """Whether Broam's tools in T3 Code's settings are as they should be. `setup` and `remove` end well also when they are not."""
    for _ in range(10):
        try:
            if right(mapping(t3_settings().get("mcpServers")).get("broam")):
                return True
        except ValueError:
            pass
        time.sleep(0.2)
    return False


def hook_of(tools):
    """The hook file that an entry of `setup` runs, by its name, or None for no entry and for one that somebody else wrote."""
    transport = mapping(mapping(tools).get("transport"))
    given = None if transport.get("env") else transport.get("args")
    hook = Path(given[0]) if isinstance(given, list) and len(given) == 2 and given[1] == "mcp" else Path()
    folders = Path("/usr/local/lib/broam"), Path.home() / ".local/share/broam"  # the second when there is none for the whole machine
    return hook.name if hook.parent in folders and hook.name.startswith("broam-hook-") else None


def link_antigravity_hooks():
    """Link the hooks of the profiles that T3 Code has not filled yet, as run_after_link-antigravity-t3-profile.sh does later.

    An agent in such a profile would run without our hooks until an apply after its first start. `setup` would write a file of
    its own there, which that script then leaves alone.
    """
    shared = Path.home() / ".gemini/config/hooks.json"
    settings = t3_settings()
    for name, one in {**mapping(settings.get("providers")), **mapping(settings.get("providerInstances"))}.items():
        one = mapping(one)
        if one.get("driver", name) != "antigravity" or not one.get("enabled", mapping(one.get("config")).get("enabled")):
            continue
        hooks = t3_state() / "providers/antigravity" / hashlib.sha256(name.encode()).hexdigest() / "config/hooks.json"
        if shared.exists() and not hooks.is_symlink() and not (hooks.exists() and hooks.stat().st_size):
            before = os.umask(0o077)  # T3 Code keeps its profiles to the user
            hooks.parent.mkdir(parents=True, exist_ok=True)
            os.umask(before)
            hooks.unlink(missing_ok=True)
            hooks.symlink_to(shared)


def broam_setup(address, *given, **options):
    return subprocess.run(["node", str(PACKAGE / "cli.mjs"), "setup", address, "--no-color", *given],
                          stdin=subprocess.DEVNULL, timeout=300, **options)


def agents(address):
    """The coding agents in T3 Code that Broam counts. All use the workspace's Xolotl key.

    `setup` refuses a key for any other, and joins none then. It names those it counts when it refuses one, and has changed
    nothing by then. https://github.com/wyrd-company/broam/issues/118 would do without the question.
    """
    nobody = os.urandom(8).hex()
    answer = broam_setup(address, f"--key-file={nobody}=/dev/null", capture_output=True, text=True).stderr
    counted = re.search(rf'Unknown provider instance "{nobody}" for --key-file\. Installed: (.+)\. Nothing was changed\.', answer)
    if not counted:
        raise ValueError(answer.strip())
    return counted[1].split(", ")


def setup(address, log):
    """Run `broam-hook setup` once. It gets the key as a file that exists in memory alone."""
    link_antigravity_hooks()
    names = agents(address)
    key = subprocess.run(KEY_COMMAND, stdout=subprocess.PIPE, stderr=log, check=True, timeout=30).stdout.strip()
    with open(os.memfd_create("xolotl-key"), "wb", buffering=0) as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(key)
        given = [f"--key-file={name}=/proc/self/fd/{file.fileno()}" for name in names]
        broam_setup(address, *given, stdout=log, stderr=log, check=True, pass_fds=[file.fileno()])


def attempt(log):
    """Do once what the address asks for. Return whether it is done, and raise when a command failed."""
    if not MACHINE_SETTINGS.exists():
        subprocess.run(["node", str(leaving_command()), "remove", "--no-color"],
                       stdin=subprocess.DEVNULL, stdout=log, stderr=log, check=True, timeout=120)
        if not confirmed(lambda tools: not hook_of(tools)):
            return False
        (state_folder() / "joined.json").unlink(missing_ok=True)
        if not MACHINE_SETTINGS.exists():  # still, or joining again needs it
            shutil.rmtree(leaving_command().parent)
        return True
    want = wanted()
    if want:
        if not leaving_command().exists():
            raise ValueError(f"{leaving_command()} is missing, and without it Broam could not be taken out again. Apply the dotfiles again.")
        setup(want["address"], log)
        # An entry of somebody else is theirs, and `setup` leaves it alone.
        if not confirmed(lambda tools: tools and hook_of(tools) in (None, f"broam-hook-{want['hook'][:16]}.mjs")):
            return False
        (state_folder() / "joined.json").write_text(json.dumps(want))
    return True


def logged_attempt():
    """Return whether it is done, or None when the command ended well and T3 Code's settings do not show it."""
    # The log holds the last try alone.
    with open(state_folder() / "broam.log", "w") as log:
        try:
            if attempt(log):
                return True
            print("T3 Code's settings do not have this change of Broam's tools yet.", file=log)
            return None
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(error if isinstance(error, ValueError) else f"{type(error).__name__}: could not run broam-hook.", file=log)
            return False


@contextmanager
def only_one():
    """Yield whether no other process of this script is at work."""
    state_folder().mkdir(parents=True, exist_ok=True)
    with open(state_folder() / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def settle():
    """Try until the workspace is as its address says, also when that changes meanwhile."""
    wait, unconfirmed = FIRST_WAIT, 0
    # Asked again after the lock is free: an apply that found it taken leaves its change to this process.
    while not settled():
        with only_one() as mine:
            if not mine:
                return
            while not settled():
                done = logged_attempt()
                if done:
                    wait, unconfirmed = FIRST_WAIT, 0
                    continue
                unconfirmed += done is None and MACHINE_SETTINGS.exists()
                if unconfirmed == UNCONFIRMED_TRIES:
                    return  # Each `setup` leaves a session in T3 Code. The next apply tries again.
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
    if wanted():
        try:
            link_antigravity_hooks()  # at each apply, for a profile that came after the workspace joined
        except ValueError:
            pass
    if settled():
        return
    if not MACHINE_SETTINGS.exists():
        # At once, because after a rebuild T3 Code does not run yet, and `remove` then changes its settings file itself.
        with only_one() as mine:
            if mine:
                logged_attempt()
    if not settled():
        print(f"{'Joining' if MACHINE_SETTINGS.exists() else 'Leaving'} Broam in the background: {state_folder() / 'broam.log'}")
        sys.stdout.flush()
        in_background(settle)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"broam: {error}", file=sys.stderr)
