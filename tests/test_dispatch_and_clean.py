"""Gated dispatch + cleanup pipeline tests (offline)."""

from startr_team.channels.base import Channel, SendResult
from startr_team.clean import clean_body, split_subject
from startr_team.dispatch import Dispatch, deliver, first_line_subject


class RecordingChannel(Channel):
    name = "recording"

    def __init__(this):
        this.sent = []

    def validate_recipient(this, address):
        return "@" in (address or "")

    def send(this, to, subject, body, fmt="markdown", metadata=None):
        this.sent.append((to, subject, body))
        return SendResult(to=to, ok=True, detail="sent")


def test_dry_run_is_the_default_and_sends_nothing():
    ch = RecordingChannel()
    d = Dispatch(body="hello", recipients=["a@x.co", "bad address"], subject="s")
    result = deliver(d, ch)  # no dry_run arg → dry run
    assert result["dry_run"] is True
    assert ch.sent == []  # nothing left the building
    oks = {r.to: r.ok for r in result["results"]}
    assert oks["a@x.co"] is True and oks["bad address"] is False
    assert "DRY RUN" in result["record"]


def test_send_only_when_asked():
    ch = RecordingChannel()
    d = Dispatch(body="hello", recipients=["a@x.co"], subject="s")
    result = deliver(d, ch, dry_run=False)
    assert result["dry_run"] is False
    assert ch.sent == [("a@x.co", "s", "hello")]


def test_clean_body_flattens_markdown_and_house_style():
    raw = "```\n## Update — the “new” schedule\n- item one\n```"
    cleaned = clean_body(raw)
    assert "```" not in cleaned and "##" not in cleaned
    assert "—" not in cleaned and "“" not in cleaned
    assert "• item one" in cleaned


def test_strip_body_label_preamble():
    # Small models sometimes emit a literal "Body:" label after the subject.
    cleaned = clean_body("Body:\nHi all,\n\nStandup moved to ten.")
    assert cleaned.startswith("Hi all,")


def test_split_subject():
    subject, body = split_subject("Subject: Standup moved\n\nWe start at ten.")
    assert subject == "Standup moved"
    assert body.startswith("We start")
    none_subject, unchanged = split_subject("No subject line here.")
    assert none_subject is None and unchanged == "No subject line here."


def test_first_line_subject():
    assert first_line_subject("# Big News\nbody") == "Big News"
    assert first_line_subject("", fallback="Dispatch") == "Dispatch"


def test_tools_registry_scoping():
    from langchain_core.tools import tool

    from startr_team.tools import all_tools, set_tools, tool_specs

    @tool
    def alpha() -> str:
        """First demo tool."""
        return "a"

    @tool
    def beta() -> str:
        """Second demo tool."""
        return "b"

    set_tools([alpha, beta])
    assert {t.name for t in all_tools()} == {"alpha", "beta"}
    assert {s.name for s in tool_specs()} == {"alpha", "beta"}
    assert [s.name for s in tool_specs(["beta"])] == ["beta"]
    set_tools([])
