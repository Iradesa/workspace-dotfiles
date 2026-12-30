#!/bin/sh
# Before the dotfiles write anything of Broam: keep the package's command beside T3 Code's settings, which `setup` changes.
# Like them the copy outlives a rebuild. run_after_setup-broam.py takes Broam out with it when the address is gone, and only
# where it is, because it says that Broam in these files came from here and not from somebody's own hands. See docs/broam.md.
command=/usr/local/share/broam-hook/current/dist/cli.mjs
kept=$HOME/.t3/userdata/broam-hook/cli.mjs
[ -e /etc/broam/hook.yml ] && [ -e "$command" ] || exit 0
cmp -s "$command" "$kept" && exit 0
{ mkdir -p "${kept%/*}" && cp "$command" "$kept.part" && mv "$kept.part" "$kept"; } || echo "broam: could not keep $kept" >&2
exit 0
