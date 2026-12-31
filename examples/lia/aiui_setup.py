"""Give the Lia bridge its place in an AI-UI: a user, one agent that only this user can use, and a key.

A person runs it in a terminal. It asks for the admin's sign-in, and keeps that nowhere.

    AI_UI_URL=https://ai.example.com LIA_EMAIL=lia@example.com LIA_BASE_MODEL=<a model id> LIA_PASSWORD=bw:... LIA_KEY_OUT=/path/key \\
    sage-secret run -- python examples/lia/aiui_setup.py

It only says what it would do. Add ``--apply`` to do it. Run it as often as you like: it changes only what is Lia's.

- AI-UI gives a plain user no model by itself, only an agent shared with them. So the agent carries the model, and nothing else.
- ``LIA_BASE_MODEL`` has no default: it decides which company reads the record.
- Lia's key goes to the file ``LIA_KEY_OUT`` (mode 600), for ``sage-secret put --from-file``. Then remove the file.

It prints ids and addresses, never a secret.
"""

from __future__ import annotations

import getpass
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

NEEDED = ("AI_UI_URL", "LIA_EMAIL", "LIA_BASE_MODEL", "LIA_PASSWORD", "LIA_KEY_OUT")
AGENT = "lia-desk"
USER_AGENT = "startr-team/1 (Lia setup)"  # Cloudflare turns Python's own name away with a 403


class Stop(Exception):
    """It cannot go on. The message is for the person who runs it."""


class AIUI:
    """The calls of one AI-UI, as whoever signed in."""

    def __init__(this, url: str, token: str = ""):
        this.url, this.token = url.rstrip("/"), token

    def call(this, method: str, path: str, body=None) -> tuple[int, object]:
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if this.token:
            headers["Authorization"] = f"Bearer {this.token}"
        request = urllib.request.Request(this.url + path, method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            return error.code, None  # its text can repeat the request, a password included
        except (OSError, ValueError) as error:
            raise Stop(f"no good answer from {this.url}: {type(error).__name__}")

    def must(this, method: str, path: str, body=None, kind: type = dict):
        """The answer, or a stop: what cannot be read is never taken for empty."""
        status, answer = this.call(method, path, body)
        if status != 200 or not isinstance(answer, kind):
            raise Stop(f"{method} {path} answered {status}")
        return answer

    def sign_in(this, email: str, password: str) -> dict | None:
        status, person = this.call("POST", "/api/v1/auths/signin", {"email": email, "password": password})
        return person if status == 200 and isinstance(person, dict) and person.get("token") else None


def look(env, admin_email: str, admin_password: str) -> dict:
    """Everything that can be found out without a change, so that nothing is half done when one of these fails."""
    email, base = env["LIA_EMAIL"], env["LIA_BASE_MODEL"]
    ui = AIUI(env["AI_UI_URL"].strip())
    admin = ui.sign_in(admin_email, admin_password)
    if not admin:
        raise Stop("the admin sign-in was refused")
    ui.token = admin["token"]
    there = next((row for row in ui.must("GET", "/api/v1/models/", kind=list) if row["id"] == AGENT), None)
    if base not in {row.get("id") for row in ui.must("GET", "/api/models").get("data") or ()}:
        raise Stop(f"AI-UI has no model {base!r}")
    lia = AIUI(ui.url).sign_in(email, env["LIA_PASSWORD"])
    if there and not (lia and ((there.get("access_control") or {}).get("read") or {}).get("user_ids") == [lia["id"]]):
        raise Stop(f"there is an agent {AGENT!r} already, and it is not Lia's alone")
    print(f"user   {email}: {'there' if lia else 'new, a plain user'}")
    print(f"agent  {AGENT} on {base}: {'there' if there else 'new'}, for Lia only")
    return {"ui": ui, "lia": lia, "email": email, "base": base, "there": there}


def do(env, *, ui, lia, email, base, there) -> None:
    if not lia:
        ui.must("POST", "/api/v1/auths/add", {"name": "Lia", "email": email, "role": "user", "password": env["LIA_PASSWORD"]})
        lia = AIUI(ui.url).sign_in(email, env["LIA_PASSWORD"])
        if not lia:
            raise Stop("Lia's user was made and cannot sign in")
    # An access_control of None would share the agent with everybody.
    only = {"read": {"group_ids": [], "user_ids": [lia["id"]]}, "write": {"group_ids": [], "user_ids": []}}
    ui.must("POST", f"/api/v1/models/model/update?id={AGENT}" if there else "/api/v1/models/create",
            {"id": AGENT, "name": "Lia", "base_model_id": base, "is_active": True, "access_control": only, "params": {},
             "meta": {"description": "The model behind Lia, who answers one person over Signal."}})
    own = AIUI(ui.url, lia["token"])
    if AGENT not in {row.get("id") for row in own.must("GET", "/api/models").get("data") or ()}:
        raise Stop("the agent was saved, and Lia cannot use it")
    status, key = own.call("GET", "/api/v1/auths/api_key")
    if status not in (200, 404):
        raise Stop(f"GET /api/v1/auths/api_key answered {status}")  # a new key would end the one in use
    if not (key or {}).get("api_key"):
        key = own.must("POST", "/api/v1/auths/api_key", {})
    Path(env["LIA_KEY_OUT"]).unlink(missing_ok=True)  # an old file keeps its old mode, and a link leads elsewhere
    with os.fdopen(os.open(env["LIA_KEY_OUT"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(key["api_key"])
    print(f"Done. LIA_MODEL={AGENT} and LIA_BASE_MODEL={base}. Lia's key is in the file LIA_KEY_OUT: put it in the vault, then remove the file.")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if set(argv) - {"--apply"}:
        print(__doc__)
        return 0 if set(argv) & {"-h", "--help"} else 2
    env = os.environ
    wrong = [name for name in NEEDED if not env.get(name, "").strip() or env[name].startswith("bw:")]
    if wrong:
        print(f"set {', '.join(wrong)} (a bw: reference needs sage-secret run)", file=sys.stderr)
        return 2
    try:
        found = look(env, env.get("AI_UI_ADMIN_EMAIL") or input("AI-UI admin e-mail: ").strip(),
                     env.get("AI_UI_ADMIN_PASSWORD") or getpass.getpass("AI-UI admin password: "))
    except Stop as why:
        print(f"Stopped: {why}. So nothing was changed.", file=sys.stderr)
        return 1
    if "--apply" not in argv:
        print("Nothing was changed. Run it again with --apply to do this.")
        return 0
    try:
        do(env, **found)
    except Stop as why:
        print(f"Stopped on the way: {why}. Put that right and run it again: it goes on with what is there.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
