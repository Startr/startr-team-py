# Lia: a Signal bridge, deployed

Lia is the Lia Fáil agent on Signal: one operator texts them, and they answer from one Trellis, which they can only read. This folder holds a working deployment of `startr_team.bridges.signal_space` on a Mac. The bridge itself is explained in [docs/signal-bridge.md](../../docs/signal-bridge.md).

| File | What it is |
| --- | --- |
| `aiui_setup.py` | Makes the bridge's AI-UI user, an agent that only this user can use, and a key. Says what it would do; `--apply` does it. |
| `lia.env.example` | The bridge's settings. Secrets are `bw:` references for `sage-secret run --env`. |
| `launchd/is.sage.lia-signal-cli.plist` | The signal-cli daemon, on 127.0.0.1:7583. |
| `launchd/is.sage.lia-bridge.plist` | The bridge, under `sage-secret run`. |

In order:

1. Link signal-cli to the agent's own number as a device (`signal-cli link`).
2. Copy the daemon's plist into `~/Library/LaunchAgents/`, set the paths, and load it.
3. Give Lia a key on your Trellis that may only read. The guide shows the entry.
4. Run `aiui_setup.py` under `sage-secret run`, as its docstring shows. Put the API key it writes into the vault, then delete the file.
5. Copy `lia.env.example` to `~/.sage-is/lia/lia.env` (mode 600) and set the two addresses and `LIA_BASE_MODEL`.
6. Run `python -m startr_team.bridges.signal_space --check` under `sage-secret run --env`. All six lines must say `ok`.
7. Copy the bridge's plist, set the paths, and load it.
