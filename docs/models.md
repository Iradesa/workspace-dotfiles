# Trusted models

`models` asks [Xolotl](https://github.com/wyrd-company/xolotl) which models may do a piece of work, so that an agent can choose the model for a delegate or a dispatched task.

```console
$ models types
execute
review
ui-design
$ models list review high --apart-from claude/claude-opus-5-6
PROVIDER     MODEL          EFFORT  COST/TASK  REACHABLE  NOTE
codex        gpt-6.2-sol    xhigh   $0.73      yes
codex        gpt-6.3-astra  medium  $1.20      yes
antigravity  gemini-4-neon  medium  $3.58      unknown
```

An entry is one effort of one model, and every entry is trusted with the work. They are sorted by cost, which is not a ranking: what the user asked for comes first, then each provider's weekly usage, then cost, as the `epic-orchestration` skill's dispatch reference sets out. `models list --help` explains the levels, the columns and the exit statuses.

- **`--apart-from` leaves out a maker's models,** so that a review goes to another maker than the one whose model did the work. It leaves out every model of that maker, whichever provider serves it. When nothing is left, the command exits 3 and says so. It never widens the question by itself.
- **There is no list to fall back on.** When Xolotl or the key can't be read, the command says why and exits 1.
- **`--json`** prints `provider`, `name`, `effort`, `maker`, `cost_per_task`, `reachable`, `reachable_at` and `note` for each entry, as [Xolotl's guide](https://github.com/wyrd-company/xolotl/blob/main/docs/user/choose-models.md) defines them.

## Change what is trusted

An owner rates the models on Xolotl's **Models** page, or with `xolotl models trust`. A model's note is set there too, and agents see it in the `NOTE` column. The ratings live in Xolotl, not in this repository. Costs come from [Artificial Analysis](https://artificialanalysis.ai), which Xolotl refreshes itself.

## Where it reads from

- **The address** is `xolotl_url` in `/etc/workspace/config.yml`.
- **The key** is the workspace's own Xolotl client key, printed by `/usr/local/bin/xolotl-api-key`. workspace-ansible installs that helper, which reads the key from OpenBao through Wyrwood on each call. A key sees only the models its policy in Xolotl allows. Models that Xolotl doesn't route, such as Antigravity's, need its `egress` scope.

Tests: `python3 -m unittest tests.test_models`.
