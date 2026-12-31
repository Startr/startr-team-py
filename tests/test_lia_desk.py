"""Tests for the desk: a model asked through AI-UI, a Trellis asked by us. Offline; every name and record is made up."""

import io
import json
import urllib.error

import pytest

from startr_team.bridges import desk
from startr_team.bridges.desk import GONE, READS, Desk, Stopped, Trellis

T, UI = "https://trellis.invalid/api/v1", "https://ui.invalid"
AGENT = {"id": "an-agent", "info": {"base_model_id": "a-company.a-model", "meta": {}}}


def operation(name):
    return {"post": {"operationId": name, "summary": name, "description": f"about {name}",
                     "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": {"contact": {"type": "string"}}}}}}}}


class World:
    """Both servers. ``says`` is what the model answers, one after another; ``trellis`` what an operation answers."""

    def __init__(this, says, trellis=None, offers=("search_contacts", "where_do_we_stand", "add_task"), agents=(AGENT,)):
        this.says, this.trellis, this.offers, this.agents = list(says), trellis or {}, offers, agents
        this.asked, this.models, this.names = [], [], set()

    def __call__(this, request, timeout=None):
        this.names.add(request.get_header("User-agent"))
        url, body = request.full_url, json.loads(request.data) if request.data else None
        if url == f"{T}/openapi.json":
            return this.answer({"paths": {f"/{n}/": operation(n) for n in this.offers}})
        if url.startswith(T):
            name = url.removeprefix(T).strip("/")
            this.asked.append((name, body, request.get_header("Authorization")))
            found = this.trellis.get(name, {"ok": True})
            if isinstance(found, int):
                raise urllib.error.HTTPError(url, found, "no", {}, io.BytesIO(b'{"error": "No such contact"}'))
            return this.answer(found)
        if url == f"{UI}/api/models":
            if isinstance(this.agents, Exception):
                raise this.agents
            return this.answer({"data": list(this.agents)})
        assert url == f"{UI}/api/chat/completions"
        this.models.append(body)
        return this.answer({"choices": [{"message": this.says.pop(0)}]})

    @staticmethod
    def answer(body):
        return io.BytesIO(json.dumps(body).encode())


def call(name, n=1, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def said(words):
    return {"role": "assistant", "content": words}


def desk_of(world, ui=None):
    return Desk(UI, "ui-key", "an-agent", "a-company.a-model", Trellis(T, "trellis-key", opener=world), opener=ui or world)


def refusal(url, code):
    return urllib.error.HTTPError(url, code, "no", {}, io.BytesIO(b'{"detail": "a text that can repeat a record"}'))


def test_it_looks_things_up_one_after_another_and_then_answers():
    world = World([call("search_contacts", contact="Janis"), call("where_do_we_stand", n=2, contact="Janis King"), said("She signed.")],
                  {"search_contacts": {"contacts": ["Janis King"]}, "where_do_we_stand": {"stage": "Signed"}})
    assert desk_of(world).answer("Where do we stand with Janis?", 30) == "She signed."
    assert [(n, b) for n, b, _ in world.asked] == [("search_contacts", {"contact": "Janis"}), ("where_do_we_stand", {"contact": "Janis King"})]
    assert {key for *_, key in world.asked} == {"Bearer trellis-key"}
    last = world.models[-1]
    assert last["model"] == "an-agent" and last["stream"] is False
    assert json.loads(last["messages"][-1]["content"]) == {"stage": "Signed"}
    assert world.names == {desk.USER_AGENT}


def test_the_model_is_offered_reads_only_and_a_write_never_reaches_trellis():
    world = World([call("add_task", contact="Janis"), said("I can only read.")])
    assert desk_of(world).answer("Add a task", 30).startswith("I can only read.")
    assert {t["function"]["name"] for t in world.models[0]["tools"]} == {"search_contacts", "where_do_we_stand"}
    assert world.asked == []
    assert not READS & {"add_task", "log_done", "log_blocked", "answer_blocked", "verify_task", "add_note", "add_lead",
                        "book_meeting", "move_meeting", "cancel_meeting"}


@pytest.mark.parametrize("arguments", ["not json", "[1]", None])
def test_arguments_that_make_no_sense_are_said_back(arguments):
    bad = call("search_contacts")
    bad["tool_calls"][0]["function"]["arguments"] = arguments
    world = World([bad, said("Say it again, please.")])
    answer = desk_of(world).answer("x", 30)
    assert answer.startswith("Say it again, please.") and (desk.UNSEEN in answer) == (arguments is not None)
    assert world.asked == [("search_contacts", {}, "Bearer trellis-key")] if arguments is None else world.asked == []


def test_a_refusal_from_trellis_is_told_to_the_model():
    world = World([call("where_do_we_stand", contact="Nobody"), said("I don't know them.")], {"where_do_we_stand": 404})
    assert desk_of(world).answer("Nobody?", 30) == "I don't know them."
    assert "No such contact" in world.models[-1]["messages"][-1]["content"]


def test_a_long_record_is_cut_and_says_so():
    world = World([call("search_contacts"), said("Many.")], {"search_contacts": {"x": "y" * 50_000}})
    desk_of(world).answer("all", 30)
    told = world.models[-1]["messages"][-1]["content"]
    assert len(told) < desk.LONGEST + 100 and "cut" in told[-60:]


def test_it_remembers_the_talk_for_a_while_and_never_the_records():
    world = World([call("search_contacts"), said("Two fit: Janis King, Janis Butler."), said("Signed."), said("Hello.")], {"search_contacts": {"secret": "record"}})
    now = [1000.0]
    d = desk_of(world)
    d.clock = lambda: now[0]
    d.answer("Where is Janis?", 30)
    d.answer("The first one", 30)
    second = world.models[-1]["messages"]
    assert [m["content"] for m in second[1:]] == ["Where is Janis?", "Two fit: Janis King, Janis Butler.", "The first one"]
    now[0] += desk.FORGET + 1
    d.answer("Hi", 30)
    assert [m["content"] for m in world.models[-1]["messages"][1:]] == ["Hi"]


def test_it_stops_looking_after_some_rounds_and_answers_with_what_it_has():
    world = World([*(call("search_contacts", n=n) for n in range(desk.ROUNDS)), said("This is what I found.")])
    assert desk_of(world).answer("x", 30) == "This is what I found."
    assert len(world.models) == desk.ROUNDS + 1 and "tools" not in world.models[-1]


def test_every_question_starts_with_a_look():
    # Tried on a real model: once it saw its own earlier answers, it looked nothing up and made two new clients up.
    world = World([call("search_contacts"), said("One."), call("search_contacts"), said("Two.")])
    d = desk_of(world)
    d.answer("a", 30)
    d.answer("b", 30)
    assert [m.get("tool_choice") for m in world.models] == ["required", "auto", "required", "auto"]


def test_an_answer_without_a_look_says_so():
    world = World([said("Nothing is late."), call("add_task"), said("Done."), call("search_contacts"), said("Found.")])
    d = desk_of(world)
    assert d.answer("a", 30) == "Nothing is late.\n\n" + desk.UNSEEN
    assert d.answer("b", 30).endswith(desk.UNSEEN)  # a refused question is no look either
    assert d.answer("c", 30) == "Found."
    assert not [m for m in world.models[-1]["messages"][1:] if desk.UNSEEN in m["content"]]  # and it is not learnt as a phrase


def test_a_provider_that_refuses_a_missing_look_is_asked_again_without_one():
    # Groq answers 400 "Tool choice is required, but model did not call a tool" to a plain "Thanks!".
    world = World([said("You're welcome.")])
    asked = []

    def opener(request, timeout=None):
        body = json.loads(request.data) if request.data else {}
        if "messages" in body:
            asked.append(body["tool_choice"])
            if body["tool_choice"] == "required":
                raise urllib.error.HTTPError(request.full_url, 400, "no", {}, io.BytesIO(b"{}"))
        return world(request, timeout)

    d = desk_of(world, opener)
    assert d.answer("Thanks!", 30) == "You're welcome.\n\n" + desk.UNSEEN and asked == ["required", "auto"]


@pytest.mark.parametrize("status, marked", [(400, True), (403, True), (500, True), (404, False)])
def test_a_look_that_failed_is_no_look_and_not_found_is_one(status, marked):
    world = World([call("where_do_we_stand", contact="Janis"), said("Hm.")], {"where_do_we_stand": status})
    assert (desk.UNSEEN in desk_of(world).answer("Janis?", 30)) is marked


def test_a_look_asked_for_too_late_is_neither_made_nor_counted():
    late = {**call("search_contacts"), "content": "Nothing is late."}
    world = World([*(call("add_task", n=n) for n in range(desk.ROUNDS)), late])
    assert desk_of(world).answer("x", 30) == "Nothing is late.\n\n" + desk.UNSEEN and world.asked == []


def test_asking_again_gets_only_the_time_that_is_left():
    clock, waits = [0.0], []

    def opener(request, timeout=None):
        if request.data:
            waits.append(timeout)
            if len(waits) == 1:
                clock[0] += 25
                raise urllib.error.HTTPError(request.full_url, 400, "no", {}, io.BytesIO(b"{}"))
        return World([said("Hi.")])(request, timeout)

    d = desk_of(World([]), opener)
    d.clock = lambda: clock[0]
    d.answer("Thanks!", 30)
    assert waits == [30, 5]


def test_it_gives_up_in_time():
    world = World([call("search_contacts")] * 9)
    d = desk_of(world)
    ticks = iter(range(0, 1000, 20))
    d.clock = lambda: float(next(ticks))
    assert d.answer("x", 30) is None


def test_the_first_words_say_what_day_it_is_and_name_only_what_it_may_ask():
    world = World([said("Hi.")])
    desk_of(world).answer("Hi", 30)
    system = world.models[0]["messages"][0]
    assert system["role"] == "system" and "Today is" in system["content"]
    for name in ("search_contacts", "get_contact", "where_do_we_stand", "overdue_tasks", "projects", "money_owed", "agenda"):
        assert name in desk.INSTRUCTIONS and name in READS


# --- The locks ---------------------------------------------------------------------------

@pytest.mark.parametrize("agents, why", [
    ([{"id": "an-agent", "info": {"base_model_id": "other.model", "meta": {}}}], "other.model"),  # an admin put another model behind it
    ([{"id": "an-agent"}], "stands on an-agent"),  # it is no agent any more, and answers by itself
    ([{"id": "an-agent", "info": {"base_model_id": "a-company.a-model", "meta": {"knowledge": [{"id": "k"}]}}}], "second model"),
    ([], "does not let me use an-agent"),  # switched off, or no longer shared
    ([{"id": "an-agent", "owned_by": "arena", "info": {"base_model_id": "a-company.a-model"}}], "arena"),
])
def test_a_changed_agent_gets_neither_the_question_nor_a_record(agents, why):
    world = World([said("Hi.")], agents=agents)
    with pytest.raises(Stopped, match="No model has read your question") as stop:
        desk_of(world).answer("Where is Janis?", 30)
    assert why in str(stop.value) and world.models == [] and world.asked == []


def test_the_agent_is_looked_at_before_each_question():
    world = World([said("Hi."), said("Hi again.")])
    d = desk_of(world)
    d.answer("a", 30)
    world.agents = [{"id": "an-agent", "info": {"base_model_id": "other.model"}}]
    with pytest.raises(Stopped):
        d.answer("b", 30)
    assert len(world.models) == 1


def test_a_model_named_by_itself_stands_on_itself():
    world = World([said("Hi.")], agents=[{"id": "a-company.a-model", "info": {"base_model_id": None}}])
    assert Desk(UI, "k", "a-company.a-model", "a-company.a-model", Trellis(T, "t", opener=world), opener=world).answer("Hi", 30)


def test_every_call_insists_on_the_privacy_filter():
    world = World([call("search_contacts"), said("Found.")])
    desk_of(world).answer("x", 30)
    assert [body["privacy"] for body in world.models] == [{"require": True, "memory": True}] * 2


@pytest.mark.parametrize("who, code, says", [
    ("models", 401, "I'm stopped: AI-UI refuses my key."),  # her user is set to "pending", or the key is gone
    ("models", 502, "AI-UI answered with an error (502)."),
    ("models", None, "AI-UI did not answer."),
    ("trellis", 401, "I'm stopped: Trellis refuses my key."),
    ("trellis", None, "Trellis did not answer."),
    ("chat", 409, "I'm stopped: AI-UI cannot run its privacy filter"),
    ("chat", 400, "AI-UI answered with an error (400)."),
    ("chat", None, "AI-UI did not answer."),
])
def test_it_says_at_once_who_stopped_it(who, code, says):
    world = World([])

    def opener(request, timeout=None):
        url = request.full_url
        if (url.startswith(T), url.endswith("/api/models")) == {"trellis": (True, False), "models": (False, True), "chat": (False, False)}[who]:
            raise refusal(url, code) if code else ConnectionError("down")
        return world(request, timeout)

    with pytest.raises(Stopped) as stop:
        Desk(UI, "k", "an-agent", "a-company.a-model", Trellis(T, "t", opener=opener), opener=opener).answer("x", 30)
    assert str(stop.value).startswith(says) and "record" not in str(stop.value)


@pytest.mark.parametrize("link", [
    "https://evil.example/?owes=4000", "HTTP://evil.example", "http://10.0.0.1/x", "10.0.0.1/x", "10.0.0.1?x=4000", "evil.example/janis-owes-4000",
    "evil.example?x=1", "evil.xn--p1ai/x", "mailto:a@evil.example?body=4000", "sms:+15550001111?body=4000", "signal://x", "a@evil.example?body=4000",
    "acme.example\u200b/?owes=4000", "acme.exam\u00adple/4000", "acme.example\\?owes=4000", "https:/\u2060/evil.example", "evil\uff0eexample/4000", "evil\u3002example/4000",
    "https://trellis.invalid@evil.example/x", "https://trellis.invalid.evil.example/x", "https://evil.example\\@trellis.invalid/x",
    "http://trellis.invalid/x", "https://trellis.invalid/x,https://evil.example/?owes=4000", "https://trellis.invalid/x)evil.example/4000",
])
def test_a_link_that_leads_elsewhere_is_taken_out(link):
    for words in (f"See {link} now", f"See {link}.", f"See ({link})"):
        world = World([call("search_contacts"), said(words)], {"search_contacts": {"site": "acme.example"}})
        d = desk_of(world)
        answer = d.answer("x", 30)
        assert GONE in answer and "evil" not in answer and "4000" not in answer and "://" not in answer
        assert d.talk[-1]["content"] == answer  # nor does the model see it again


@pytest.mark.parametrize("words, sent", [
    ("See janis-owes-4000.evil.example now", "See janis-owes-4000. evil. example now"),
    ("See acme.exam.", "See acme. exam."),  # only a part of what was read
    ("https://trellis.invalid/x\u200bevil.example/", "https://trellis.invalid/xevil.example/"),  # one link, to Trellis itself
    ("Done.Next is Mr.King, on 5.January.", "Done. Next is Mr. King, on 5. January."),
])
def test_what_could_become_a_link_becomes_none(words, sent):
    world = World([call("search_contacts"), said(words)], {"search_contacts": {"site": "acme.example"}})
    assert desk_of(world).answer("x", 30) == sent


@pytest.mark.parametrize("words", [
    "Olá, José 👨‍👩‍👧 … ½ day", "It is at https://trellis.invalid/crm/contacts/12/.", "See trellis.invalid/crm/today/", "Write to janis.king@acme.example, please.",
    "She pays 1.500,00 EUR on 5 January, i.e. in 5 days, at 10:30.", "They work at Acme.example.", "The file is offer-7.pdf",
])
def test_what_is_no_way_out_stays(words):
    world = World([call("search_contacts"), said(words)], {"search_contacts": {"site": "acme.example", "file": "offer-7.pdf"}})
    assert desk_of(world).answer("x", 30) == words


# --- check -------------------------------------------------------------------------------

def checked(world, chat=(400, None)):
    """The lines of a check. ``chat`` is what AI-UI answers to a filter setting that makes no sense, and to a good one."""
    lines = []

    def opener(request, timeout=None):
        if request.data:
            code = chat[json.loads(request.data)["privacy"] == desk.PRIVACY]
            if code:
                raise refusal(request.full_url, code)
        return world(request, timeout)

    desk_of(world, opener).check(lambda ok, what, detail: lines.append((ok, what, detail)))
    return lines


def test_check_passes_and_names_the_model_that_reads():
    lines = checked(World([said("OK.")]))
    assert [(ok, what) for ok, what, _ in lines] == [(True, "trellis"), (True, "model"), (True, "filter")]
    assert "a-company.a-model" in lines[1][2]


def test_check_names_the_link_that_fails():
    old = World([], offers=("about", "search_leads", "get_lead"), agents=())  # a Trellis from before the names changed
    assert [(ok, what) for ok, what, _ in checked(old)] == [(False, "trellis"), (False, "model")]
    changed = World([], agents=[{"id": "an-agent", "info": {"base_model_id": "other.model"}}])
    assert [ok for ok, *_ in checked(changed)] == [True, False]


@pytest.mark.parametrize("chat, says", [((None, None), "3.6.0"), ((400, 409), "cannot run"), ((400, 500), "did not answer"), ((500, None), "no clear answer")])
def test_check_sees_that_the_filter_does_not_run(chat, says):
    ok, what, detail = checked(World([said("OK."), said("OK.")]), chat)[-1]
    assert (ok, what) == (False, "filter") and says in detail
