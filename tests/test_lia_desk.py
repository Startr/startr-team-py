"""Tests for the desk: a model asked through AI-UI, a Trellis asked by us. Offline; every name and record is made up."""

import io
import json
import urllib.error

import pytest

from startr_team.bridges import desk
from startr_team.bridges.desk import READS, Desk, Trellis

T, UI = "https://trellis.invalid/api/v1", "https://ui.invalid"


def operation(name):
    return {"post": {"operationId": name, "summary": name, "description": f"about {name}",
                     "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": {"contact": {"type": "string"}}}}}}}}


class World:
    """Both servers. ``says`` is what the model answers, one after another; ``trellis`` what an operation answers."""

    def __init__(this, says, trellis=None, offers=("search_contacts", "where_do_we_stand", "add_task")):
        this.says, this.trellis, this.offers = list(says), trellis or {}, offers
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


def desk_of(world):
    return Desk(UI, "ui-key", "a-model", Trellis(T, "trellis-key", opener=world), opener=world)


def test_it_looks_things_up_one_after_another_and_then_answers():
    world = World([call("search_contacts", contact="Janis"), call("where_do_we_stand", n=2, contact="Janis King"), said("She signed.")],
                  {"search_contacts": {"contacts": ["Janis King"]}, "where_do_we_stand": {"stage": "Signed"}})
    assert desk_of(world).answer("Where do we stand with Janis?", 30) == "She signed."
    assert [(n, b) for n, b, _ in world.asked] == [("search_contacts", {"contact": "Janis"}), ("where_do_we_stand", {"contact": "Janis King"})]
    assert {key for *_, key in world.asked} == {"Bearer trellis-key"}
    last = world.models[-1]
    assert last["model"] == "a-model" and last["stream"] is False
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

    d = Desk(UI, "ui-key", "a-model", Trellis(T, "trellis-key", opener=world), opener=opener)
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

    d = Desk(UI, "ui-key", "a-model", Trellis(T, "trellis-key", opener=World([])), opener=opener)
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


def test_check_names_the_link_that_fails():
    lines = []
    line = lambda ok, what, detail: lines.append((ok, what, detail))  # noqa: E731
    d = desk_of(World([]))
    d.models = lambda: {"a-model": "a-company.a-model"}
    d.check(line)
    assert [(ok, what) for ok, what, _ in lines] == [(True, "trellis"), (True, "model")]
    assert "a-company.a-model" in lines[1][2]  # who reads the record is said, not guessed
    lines.clear()
    old = desk_of(World([], offers=("about", "search_leads", "get_lead")))  # a Trellis from before the names changed
    old.models = dict
    old.check(line)
    assert [(ok, what) for ok, what, _ in lines] == [(False, "trellis"), (False, "model")]
