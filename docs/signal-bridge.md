# Signal bridge

## What it does

`startr_team.bridges.signal_space` carries direct Signal messages from one operator to an agent, and the agent's answer back. It ignores other senders and logs no message text.

Your settings choose who answers:

| | The desk | A Space |
| --- | --- | --- |
| Set | `LIA_MODEL` | `LIA_SPACE_ID` |
| What answers | One model you name, reached through AI-UI. The bridge asks Trellis itself | The Space's agent in AI-UI, with its own tools |
| Which model reads the question | That one only | AI-UI's task model picks the tools, then the agent's model answers |
| How often it can look | Up to five times for one question | Once |
| What is kept | No talk. The last four questions stay in memory for half an hour | The Space keeps the conversation |
| What it can change | Nothing: it can only read | Whatever the agent's tools allow |

Use the desk for a real Trellis. It needs AI-UI 3.6.0 or newer.

## How a message travels to the desk

1. The operator sends a direct text from their phone.
2. `signal-cli daemon --http` receives it and streams it to the bridge as an event.
3. The bridge admits the operator's message and hands it to the desk.
4. The model must look something up first. The desk asks Trellis for it, and refuses anything but reading.
5. The model answers, and the bridge sends the answer back over Signal. An answer without a look ends with "(Nothing was looked up in Trellis for this answer.)".

## What the desk refuses

Before each question, the desk looks at its agent in AI-UI. It answers with the reason, and asks no model, when:

- the agent stands on another model than `LIA_BASE_MODEL`. An admin can change that in AI-UI, and nothing there shows it.
- the agent is an "arena", which picks another model each time.
- the agent was given documents ("knowledge"). AI-UI would then have a second model read the question.
- the agent is switched off, or AI-UI or Trellis refuses the key.

Each call to the model insists on AI-UI's privacy filter (`require`), and has it store none of the values it hides (`memory`). If the filter cannot run, AI-UI passes nothing on, and the desk says so.

The desk takes every link out of an answer that does not lead to your Trellis, a meeting link or a contact's website too. A stranger's words can stand in a record, and they could ask the model for a link that carries your data away when you tap it. A bare name such as `acme.com` stays when the record holds it, and is taken apart (`acme. com`) when it does not. An e-mail address stays.

What it cannot see: whether an admin gave the connection behind `LIA_BASE_MODEL` another address, and a change made while it answers.

**To stop it at once,** set its user to "pending" in AI-UI, or switch its agent off. To shut it out of the records as well, remove its entry from `CRM_API_CLIENTS` in Trellis.

## Who may talk to it

The bridge matches `LIA_OPERATOR` by number once, then pins that sender's Signal account id (ACI) in `LIA_STATE_DIR/operator.json`. Later messages must come from that pinned id. If the operator's safety number changes, the bridge stops commands until you trust the new one here: check it with the operator, stop the daemon (it holds the account), run `signal-cli trust`, and start the daemon again. The bridge drops everyone else unread. It never logs message text; logs contain counts, lengths, and error types, not content.

## Settings

Set these environment variables for the bridge. Store secrets as `bw:` references in the env file and resolve them only when launching with `sage-secret run --env`.

| Name | What it is | Example |
| --- | --- | --- |
| `SIGNAL_RPC_URL` | `signal-cli daemon --http` JSON-RPC endpoint. | `http://127.0.0.1:7583` |
| `SIGNAL_ACCOUNT` | The agent's own Signal number, from the vault. | `bw:your-agent-number` |
| `LIA_OPERATOR` | The one operator number, in `+E.164` format, from the vault. | `bw:your-operator-number` |
| `AI_UI_URL` | AI-UI server URL. | `https://ai.example.com` |
| `AI_UI_API_KEY` | API key for the bridge's AI-UI user, from the vault. | `bw:your-ai-ui-key` |
| `LIA_MODEL` | Desk: the agent in AI-UI that carries the model. | `lia-desk` |
| `LIA_BASE_MODEL` | Desk: the one model that agent may stand on. | `openai.gpt-example` |
| `TRELLIS_URL` | Desk: the API of your Trellis. | `https://trellis.example.com/api/v1` |
| `TRELLIS_API_KEY` | Desk: Lia's own key there, from the vault. | `bw:your-trellis-key` |
| `LIA_SPACE_ID` | Space: its id. | |
| `LIA_AGENT` | Space: the agent's name in it. | `crm` |
| `LIA_STATE_DIR` | Directory for the operator pin. | `/Users/YOU/.sage-is/lia` |
| `LIA_REPLY_TIMEOUT` | Seconds to wait for the agent's reply. | `90` |

Unset `SIGNAL_RPC_URL`, `AI_UI_URL`, `LIA_AGENT`, `LIA_STATE_DIR`, and `LIA_REPLY_TIMEOUT` to use defaults `http://127.0.0.1:7583`, `http://127.0.0.1:8080`, `crm`, `~/.sage-is/lia`, and `90` respectively. `SIGNAL_ACCOUNT`, `LIA_OPERATOR` and `AI_UI_API_KEY` are always required. Add the four desk settings or `LIA_SPACE_ID`, never both.

## Set up

1. Link `signal-cli` as a device on the agent's Signal account. For example, run `signal-cli link -n Lia` and scan its link QR code from Signal's linked-devices screen. The account number in this guide is `+15550001111`.
2. Install and load the daemon LaunchAgent from `examples/lia/launchd/is.sage.lia-signal-cli.plist`. Set its paths for your machine, copy it into `~/Library/LaunchAgents/`, then load it with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/is.sage.lia-signal-cli.plist`. Keep the daemon running; it owns the account. The template runs it with `--scrub-log`, so its own log carries no phone numbers.
3. Give Lia a key on your Trellis that may only read. Add an entry to `CRM_API_CLIENTS` there, and name each question it may ask. `READS` in `startr_team/bridges/desk.py` is the full list. Leave `user` out, so that private contacts stay hidden from it:

   ```json
   "lia": {"key": "<from the vault>", "ops": ["about", "search_contacts", "get_contact"], "synthetic_only": false}
   ```

4. Run `examples/lia/aiui_setup.py`. It makes a plain user, an agent that only this user can use, and a key, which it writes to `LIA_KEY_OUT`. Put the key in the vault and remove the file. Then copy `examples/lia/lia.env.example` to `LIA_STATE_DIR/lia.env`, set the addresses and the paths, and keep it at mode 600. The secrets stay `bw:` references.
5. Check the settings and connections: `sage-secret run --env "$LIA_STATE_DIR/lia.env" -- python -m startr_team.bridges.signal_space --check`.
6. Install and load `examples/lia/launchd/is.sage.lia-bridge.plist` after setting its paths. It launches the bridge through `sage-secret run --env` and keeps it running. Its log is `~/Library/Logs/lia/bridge.log`.

## Check it

Run `python -m startr_team.bridges.signal_space --check` under the same `sage-secret run --env` environment as the bridge. It sends no message and exits nonzero if a check fails. It prints six lines, in this order:

```text
ok   signal    the daemon answers; the account has 2 device(s)
ok   identity  the operator's safety number is trusted
ok   operator  pinned to their Signal account id
ok   trellis   17 of 17 questions are there
ok   model     lia-desk on <the model it stands on>
ok   filter    AI-UI's privacy filter runs, and it keeps nothing
```

A failed check starts its line with `FAIL` instead of `ok`. The `model` line names the model that reads your record. For the `filter` line, that model gets the words "Say OK." For a Space, the last two of five lines are about the Space and its agent.

## Troubleshooting

`trellis` fails with `search_contacts` in the list of what is not there: that Trellis is older and uses other names. Update it first.

An answer ends with "(Nothing was looked up …)": do not rely on any fact in it. Ask again with the name of the contact, the project or the day.

An answer starts with "I'm stopped:": the rest of the line says who stopped it and why. Put that right in AI-UI or Trellis; the bridge itself needs no restart.

An answer starts with "(You asked this on …)": the question waited more than five minutes, mostly because this machine slept.

The agent in a Space never answers: AI-UI had not loaded its model list, after a restart or for an agent made since. Current AI-UI reloads the list before it gives up. On an older one, the bridge reloads it when no answer comes, and the next message gets one.

A `signal-cli` command hangs on `Config file is in use by another instance`: the daemon owns the account. Set `SIGNAL_RPC_URL` so `SignalChannel` sends through the daemon instead of opening the account directly.

Signal dropped the link: a linked device must keep receiving. Relink the device with `signal-cli link`.

There is no reply in time: increase `LIA_REPLY_TIMEOUT` from its default of `90` seconds if the agent needs longer.
