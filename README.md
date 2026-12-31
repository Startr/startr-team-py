# startr-team — the Startr.Team agent framework

A small, auditable **agent framework for Python**: a plan → act → answer loop,
YAML personas, a markdown vault for every run, natural-language tool selection
(NLT), **graph plans authored as Obsidian-compatible markdown vaults**, and a
gated multi-channel messaging layer (email / Signal / WhatsApp).

Extracted from two working agents — Downes (education) and Lia Fáil
(governance herald) — and specified at **<https://startr.team/spec/>**.

## Why this framework

- **Auditable by construction.** Every run writes a timestamped vault of
  markdown artifacts and full LLM transcripts. You can read what the agent did.
- **NLT-first tool selection.** Tools are chosen with plain-text YES/NO grids
  ([nlt-py](https://github.com/Startr/nlt-py)) instead of JSON function
  calling — validated at +14.9pp accuracy, 93% fewer errors, 25% fewer tokens,
  with the gap widest on small/open models.
- **Plans are markdown vaults, not code.** A plan is a folder of wikilinked
  notes: open it in Obsidian or SilverBullet, watch the agent traverse it, edit
  the remaining plan mid-run. Loops carry visit budgets; exit-less cycles fail
  validation before anything runs.
- **The LLM never sends.** Outbound messaging is deterministic and
  dry-run-first; a human holds the `--send` switch.
- **One YAML retargets the agent.** Swap `agent.yaml` and the same engine is a
  different agent.

## Install

`nlt-tools` is not on PyPI yet — install it first from its repo:

```bash
pip install -e path/to/nlt-py          # or: pip install "nlt-tools @ git+https://github.com/Startr/nlt-py"
pip install -e path/to/startr-team-py  # core
pip install -e "path/to/startr-team-py[messaging]"  # + channels/roll/dispatch
```

## Sixty seconds

```python
from startr_team import Agent, register_tools
from startr_team.tools import todays_date

register_tools(todays_date)

agent = Agent()
print(agent.run("What should a Tuesday standup note cover? Keep it short."))
# vault/<timestamp>_<slug>/ now holds the plan, artifacts, and transcripts
```

Graph plan (a folder of markdown notes — see `examples/review_loop` in the
[spec site repo](https://startr.team/spec/examples/)):

```python
agent = Agent()
agent.run_plan("plans/dispatch-review", query="Draft the launch note")
```

Gated dispatch (`[messaging]`):

```python
from startr_team.channels import get_channel
from startr_team.dispatch import Dispatch, deliver

dispatch = Dispatch(body="We ship Friday.", recipients=["izzy@example.com"], subject="Ship date")
deliver(dispatch, get_channel("email"))                # dry-run: validates, sends NOTHING
deliver(dispatch, get_channel("email"), dry_run=False) # a human decided to send
```

Signal bridge (`[messaging]`): one Signal account to one agent, for one
operator. Messages from anyone else are dropped unread, and no message text is
logged. The guide is [docs/signal-bridge.md](docs/signal-bridge.md); a working
deployment is in [examples/lia/](examples/lia/).

```bash
python -m startr_team.bridges.signal_space --check   # every link, nothing sent
python -m startr_team.bridges.signal_space --help    # the settings
```

## Layout

| Module | What it is |
| --- | --- |
| `startr_team.agent` | The loop: plan → act → answer, safety guards, `work_step` seam |
| `startr_team.profile` | `agent.yaml` persona → every system prompt |
| `startr_team.model` | `call_llm` — any OpenAI-compatible API, per-role `LLM_{ROLE}_*` overrides |
| `startr_team.tools` | Tool registry + NLT bridge (`register_tools`, `tool_specs`) |
| `startr_team.plans` | Graph plans: markdown vault I/O, validator, traversal executor, NLT transitions |
| `startr_team.vault` | Timestamped markdown artifacts + LLM transcripts per run |
| `startr_team.channels` | `Channel` ABC + email/Signal/WhatsApp adapters (never-raise sends); with `SIGNAL_RPC_URL` set, Signal sends go through the running daemon (`signal_rpc`) |
| `startr_team.bridges` | A chat platform to an agent, for one operator: `signal_space` carries Signal, `desk` answers from one Trellis with one model, reading only |
| `startr_team.roll` | Participants: multi-channel addresses, standing, CSV seam |
| `startr_team.dispatch` | `deliver()` — dry-run by default, delivery record to the vault |
| `startr_team.clean` | Deterministic cleanup pipeline for composed output |

## House style: `this`, not `self`

This codebase narrates. Methods take `this` (`this.vault` reads as English —
"this agent's vault") and helpers are named as actions (`save_the_artifact`,
`record_the_outcome`). Language models also hold a far stronger prior for
`this` (JavaScript, Java, C#, C++) than for Python's `self`, and this code is
quoted into LLM contexts constantly — transcripts, prompts, spec pages.
`ruff` is configured to accept it (`N805` ignored). Match the style in
contributions.

## Development

```bash
make help          # Startr.Cloud targets
python -m venv .venv && .venv/bin/pip install -e ".[dev,messaging]"
.venv/bin/pytest   # 115 offline tests
.venv/bin/ruff check startr_team/ tests/
```

Releases use git-flow via the Makefile (`make minor_release`, `make release_finish`) —
never raw git tags.

## License

Apache-2.0 (see `LICENSE`). Note: the `nlt-tools` dependency is currently
AGPL-3.0-or-later; both projects are maintained by the same team and the
licensing interaction is under review — if you need a strictly permissive
dependency tree, raise an issue.

---

Built by the Startr.Team — spec, examples, and story at <https://startr.team>.
