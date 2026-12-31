"""Tests for examples/lia/aiui_setup.py against a fake AI-UI. Offline; no value here is a secret."""

import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "examples" / "lia" / "aiui_setup.py"
spec = importlib.util.spec_from_file_location("lia_setup", SCRIPT)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

UI = "https://ui.invalid"
ENV = {"AI_UI_URL": UI, "AI_UI_ADMIN_EMAIL": "admin@ui.invalid", "AI_UI_ADMIN_PASSWORD": "admin-pw",
       "LIA_EMAIL": "lia@ui.invalid", "LIA_PASSWORD": "lia-pw", "LIA_BASE_MODEL": "a-model"}


class FakeUI:
    """The routes the script calls. As in AI-UI, a plain user sees only an agent that names them."""

    def __init__(this, refuse=()):
        this.refuse = set(refuse)
        this.users, this.keys, this.agents = {"admin@ui.invalid": ("u-admin", "admin-pw")}, {}, {"other": {"id": "other"}}
        this.log, this.names = [], set()

    def __call__(this, request, timeout=None):
        path, body = request.full_url.removeprefix(UI), json.loads(request.data) if request.data else None
        method = request.get_method()
        this.log.append((method, path))
        this.names.add(request.get_header("User-agent"))
        who = (request.get_header("Authorization") or "").removeprefix("Bearer tok-")
        status, answer = (500, {"detail": "boom"}) if (method, path) in this.refuse else this.route(method, path, body, who)
        raw = io.BytesIO(json.dumps(answer).encode())
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "no", {}, raw)
        raw.status = status
        return raw

    def route(this, method, path, body, who):
        if path == "/api/v1/auths/signin":
            uid, password = this.users.get(body["email"], (None, None))
            return (200, {"id": uid, "token": "tok-" + uid}) if uid and password == body["password"] else (400, {"detail": "wrong"})
        if path == "/api/v1/auths/add":
            assert body["role"] == "user"
            this.users[body["email"]] = ("u-lia", body["password"])
            return 200, {"id": "u-lia"}
        if path == "/api/v1/auths/api_key":
            if method == "POST":
                this.keys[who] = "sk-lia"
            return (200, {"api_key": this.keys[who]}) if who in this.keys else (404, {"detail": "none"})
        if path == "/api/models":
            mine = [i for i, a in this.agents.items() if who == "u-admin" or who in (a.get("access_control") or {}).get("read", {}).get("user_ids", ())]
            return 200, {"data": [{"id": i} for i in (["a-model"] if who == "u-admin" else []) + mine]}
        if path == "/api/v1/models/":
            return 200, list(this.agents.values())
        if path in ("/api/v1/models/create", "/api/v1/models/model/update?id=lia-desk"):
            assert (path.endswith("create")) == (body["id"] not in this.agents)
            this.agents[body["id"]] = body
            return 200, body
        raise AssertionError(path)

    @property
    def changed(this):
        return [(m, p) for m, p in this.log if m == "POST" and p != "/api/v1/auths/signin"]


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    def go(ui, *argv, **over):
        for name, value in {**ENV, "LIA_KEY_OUT": str(tmp_path / "key"), **over}.items():
            monkeypatch.setenv(name, value) if value is not None else monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(setup.urllib.request, "urlopen", ui)
        return setup.main(list(argv)), capsys.readouterr()
    return go


def test_without_apply_it_changes_nothing_and_says_what_it_would_do(run, tmp_path):
    ui = FakeUI()
    code, said = run(ui)
    assert code == 0 and ui.changed == [] and not (tmp_path / "key").exists()
    assert "--apply" in said.out and "lia-desk on a-model: new" in said.out


def test_it_makes_a_plain_user_an_agent_for_them_alone_and_a_key(run, tmp_path):
    ui = FakeUI()
    code, said = run(ui, "--apply")
    assert code == 0, said.err
    agent = ui.agents["lia-desk"]
    assert agent["base_model_id"] == "a-model"
    assert agent["access_control"]["read"] == {"group_ids": [], "user_ids": ["u-lia"]}  # None would share it with everybody
    assert (tmp_path / "key").read_text() == "sk-lia" and oct((tmp_path / "key").stat().st_mode & 0o777) == "0o600"
    assert ui.agents["other"] == {"id": "other"} and "LIA_MODEL=lia-desk" in said.out


def test_a_second_run_keeps_the_user_and_the_key(run, tmp_path):
    ui = FakeUI()
    run(ui, "--apply")
    ui.log.clear()
    code, _ = run(ui, "--apply")
    assert code == 0 and ui.changed == [("POST", "/api/v1/models/model/update?id=lia-desk")]


def test_what_it_cannot_read_stops_it_before_any_change(run):
    for ui, over in ((FakeUI(refuse={("GET", "/api/v1/models/")}), {}), (FakeUI(refuse={("GET", "/api/models")}), {}),
                     (FakeUI(), {"LIA_BASE_MODEL": "not-there"}), (FakeUI(), {"AI_UI_ADMIN_PASSWORD": "wrong"})):
        code, said = run(ui, "--apply", **over)
        assert code == 1 and ui.changed == [] and "nothing was changed" in said.err


def test_an_agent_of_that_name_that_is_not_lia_s_stays_as_it_is(run):
    for access in (None, {"read": {"user_ids": ["u-anna"]}}):
        ui = FakeUI()
        theirs = ui.agents["lia-desk"] = {"id": "lia-desk", "base_model_id": "theirs", "access_control": access}
        code, said = run(ui, "--apply")
        assert code == 1 and ui.changed == [] and ui.agents["lia-desk"] is theirs and "lia-desk" in said.err


def test_a_key_it_cannot_read_is_never_replaced(run):
    ui = FakeUI(refuse={("GET", "/api/v1/auths/api_key")})
    code, _ = run(ui, "--apply")
    assert code == 1 and ui.keys == {}


def test_the_key_never_lands_in_an_open_file_or_through_a_link(run, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("mine")
    (tmp_path / "key").symlink_to(elsewhere)
    assert run(FakeUI(), "--apply")[0] == 0 and elsewhere.read_text() == "mine"
    (tmp_path / "key").chmod(0o644)
    assert run(FakeUI(), "--apply")[0] == 0 and (tmp_path / "key").stat().st_mode & 0o777 == 0o600


def test_a_stop_on_the_way_says_so_and_the_next_run_goes_on(run):
    ui = FakeUI(refuse={("POST", "/api/v1/models/create")})
    code, said = run(ui, "--apply")
    assert code == 1 and "on the way" in said.err and "nothing was changed" not in said.err
    ui.refuse.clear()
    assert run(ui, "--apply")[0] == 0 and "lia-desk" in ui.agents


def test_the_model_has_no_default_and_a_reference_must_be_resolved(run):
    # A default would decide by itself which company reads the record.
    for over in ({"LIA_BASE_MODEL": None}, {"LIA_PASSWORD": "bw:lia"}):
        ui = FakeUI()
        code, said = run(ui, "--apply", **over)
        assert code == 2 and ui.log == [] and next(iter(over)) in said.err


def test_no_secret_is_printed_and_it_says_who_calls(run):
    ui = FakeUI()
    _, said = run(ui, "--apply")
    assert not [s for s in ("admin-pw", "lia-pw", "sk-lia") if s in said.out + said.err]
    assert ui.names == {setup.USER_AGENT}  # Cloudflare turns Python's own name away
