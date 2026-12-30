# Broam

[Broam](https://github.com/wyrd-company/broam) divides the weekly limits of our coding-agent subscriptions into budgets. A workspace takes part when it has Broam's address, which its template asks for. [workspace-ansible's guide](https://github.com/wyrd-company/workspace-ansible/blob/main/docs/broam.md) says what each repository does, how the hook is upgraded, and how a workspace is taken out.

The dotfiles act only on what workspace-ansible installed: the package in `/usr/local/share/broam-hook/current` and the address in `/etc/broam/hook.yml`. In a workspace that never had an address they do nothing, and leave Broam alone that somebody set up there by hand.

## What the dotfiles do

**Antigravity's hook.** `dot_gemini/config/modify_hooks.json` keeps a `broam-hook` group in `~/.gemini/config/hooks.json`. T3 Code's Antigravity profile links to that file ([Antigravity](antigravity.md)). The group is what `broam-hook setup` would write, except that it runs the hook file that workspace-ansible installed, which every rebuild puts back. A group that a person switched off stays off, also through a rebuild that cannot fetch the package, and one that somebody else wrote is left alone. While the group is switched off, `setup` has it run a copy in `~/.local/share/broam`, which a rebuild deletes, so each apply points it back to the installed hook. T3 Code makes a profile at the first start of an agent, so the script below links the hooks of each Antigravity instance that is on before that, at each apply. Otherwise its first turns would run without our hooks, and `setup` would write a file of its own there.

**Joining.** `run_after_setup-broam.py` runs `broam-hook setup`, which joins the workspace, stores its token in `~/.config/broam/hook.yml`, and has T3 Code add Broam's tools for agents. This needs T3 Code, which starts after the dotfiles are applied, and Broam. So the script leaves a process in the background that tries until it succeeds, first after 5 seconds and then up to 5 minutes apart. An apply never waits for it or fails with it. One process does this at a time. It looks again before it ends, so an apply that changes the address or the version meanwhile needs no process of its own.

`setup` also ends well when T3 Code did not take the tools. So the script counts it as done only when T3 Code's settings show them, and stops after five tries that do not, because each one makes a session in T3 Code. The next apply tries again.

It joins again when the address or the version of the hook changes, and after a rebuild, which keeps no token. That is safe: it stays the same workspace, with its budgets. Each time leaves an older `Broam` session in `t3 auth session list`, which ends by itself. While the workspace has an address and the package cannot be fetched, everything stays as it was.

**Leaving.** Before an apply writes anything of Broam, `run_before_keep-broam-command.sh` copies the package's command to `~/.t3/userdata/broam-hook/cli.mjs`, beside the T3 Code settings that `setup` changes. That folder outlives a rebuild. When the address is gone and the copy is there, `run_after_setup-broam.py` runs its `remove` command, tries again until T3 Code's settings no longer name the hook, and deletes the copy. So leaving needs no download, and it happens only where the dotfiles did the joining. Without the copy, for example because the folder cannot be written, the dotfiles install no hook and do not join.

## The key

`setup` identifies the workspace by the SHA-256 of its Xolotl key. Of our agents it finds Claude Code's key by itself. It does not find Codex's, which is configured in `/etc/codex/requirements.toml`, or Antigravity's, which goes through the proxy in T3 Code's managed policy. So the script passes `--key-file` for every coding agent that Broam counts. `setup` refuses a key for any other and then names those that it counts, so the script asks it that first, with a name that no agent has. The file exists in memory alone, is readable only by the process and what it starts, and is gone when they end. No key is on a command line, on a disk or in a log.

## The tools are not in our settings

`setup` adds the `broam` server through T3 Code itself. A person can have it switched off there, and it then stays off. Do not add it to `dot_t3/private_userdata/modify_private_settings.json`, which would switch it on again. That template keeps every server that it does not name.

## Checking

```bash
cat ~/.local/state/broam/broam.log   # the last try of `broam-hook setup` or `remove`
cat ~/.local/state/broam/joined.json # the address and hook that the workspace joined with
```

To try at once instead of waiting, run `chezmoi apply` after the background process has ended, or `ansible-sync`. Broam's **Budget** page shows for each coding agent whether its hook asks.

Tests: `python3 -m unittest tests.test_broam`.
