"""Which links the operator gets from the desk, and how.

The model writes no web address. It reads a mark such as ``[link r6]`` where the office saved a link, and writes the mark back. This
file then puts the address under the answer, with a name that comes from the record. Four things follow:

- A stranger's words in a record can't send the operator anywhere, and can't carry a record away in an address.
- A mark has a key that nobody can guess. A stranger who types ``[link 1]`` into an invitation gets nothing.
- The model's provider never reads an address of the office's, nor the code for a meeting that stands in it.
- What the model makes up, or copies from a stranger, leaves as words that a phone does not open.

There are too many kinds of address to know them all. So the last rule is turned round (``sift``): an address needs a dot with something
on both sides, and each such dot gets a space behind it, unless it is known to do no harm.

The office saved a link when its row in a ``links`` list says ``"by": "team"``. Trellis says that, and nothing else counts.
"""

from __future__ import annotations

import logging
import re
import secrets
import unicodedata
from datetime import datetime
from typing import Optional
from urllib.parse import quote

log = logging.getLogger("lia.bridge")

OFFICE = "team"
MARK = re.compile(r"\[\s*link\s+(\w{1,8})\s*\]", re.IGNORECASE)
HELD = "(link left out)"  # what the model reads, and may write, where somebody else's link stood
OPEN, SHUT = "([{<\"'*“‘«", ".,;:!?)]}>'\"*”’»"
END = rf"(?=[\s{re.escape(SHUT)}]|$)"
MAIL = re.compile(r"[a-z0-9][\w+-]*(?:\.[\w+-]+)*@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", re.IGNORECASE | re.ASCII)
WHOLE = re.compile(r"""                                             # an address that leads to more than a site's first page
    :[/\\]
  | [.。][^\s\d.。/?\#&=:@\\][^\s.。/?\#&=:@\\]*[/?\#&=:@\\]
  | \d(?:\.\d+){3}[:/?\#\\]
  | (?<=[^\W_]):[^\s?]*\?[\w-]+=                                          # sms:+1555?body=
""", re.VERBOSE)
GLUED = re.compile(rf"[.。]+(?=[^\s{re.escape(SHUT)}])(?!(?<=\d\.)\d)(?!(?<=(?<!\w)[a-z]\.)[a-z]{END})", re.IGNORECASE)  # 1.500,00 and i.e. do no harm
SITE_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+){3}(?![\d.])")
SCHEME = re.compile(r"\b(mailto|sms|smsto|tel|telprompt|geo|maps|callto|skype|facetime(?:-audio)?|whatsapp|itms[a-z-]*):(?=\S{3})|(?<=[a-z]):(?=[?+])", re.IGNORECASE)
ADDRESS = re.compile(r"https?://([a-z0-9._-]+)(?::\d+)?(?:[/?#][!-~]*)?", re.IGNORECASE | re.ASCII)
REF = re.compile(r"[a-z]+:\d+")
MONEY = r"(?!\s?(?:EUR|USD|CAD|GBP|[€$£]))"
NUMBER = re.compile(rf"""
    (?<![\w.,/-]) (?: \+\d[\d ()/.-]{{5,}}\d | \(\d+\)[\d ()/-]{{5,}}\d | \d{{3}}[ -]\d{{4}} | 0\d{{1,4}}/\d{{5,}} | \d{{3}}\.\d{{3}}\.\d{{4}}
      | \d(?:[ -]?\d){{8,}} ) (?![\w]|[.,:/-]\d) {MONEY}                                                # a telephone
  | \b[A-Z]{{2}}\d{{2}}(?=(?:[A-Z ]*\d){{8}})(?:[ ]?[A-Z0-9]{{2,4}}){{3,}}                                 # a bank account
  | \[card\]                                                                                       # AI-UI's filter hid a long number here
""", re.VERBOSE)
DAY = re.compile(r"\b\d{4}-\d\d-\d\d\b")

NO_LINK = "I don't see that link in Trellis. Give me a name or a time, and I'll look again."
UNKNOWN = "There is a link, but I can't tell who wrote it."
CHECK = "That number or address doesn't come from the contact's own details in Trellis. Check it before you call, write or pay."


def words_only(core: str) -> bool:
    """"Node.js/React" and "St.Gallen/Zürich" are no addresses."""
    return not re.search(r"[\d?#=&\\:@]", core) and all(part[:1].isupper() for part in core.split("/"))


def sift(text: str, told: bool) -> str:
    """``text`` without an address. What leads further than a name becomes ``HELD``. In what the operator is ``told``, a name such as
    "acme.com" is taken apart too ("acme. com"); in a record it stays, since a company can be called so."""
    def word(found: re.Match) -> str:
        bare = unicodedata.normalize("NFKC", found[0])  # one kind of dot and slash; sent so when something had to change
        head = bare[:len(bare) - len(bare.lstrip(OPEN))]
        core = bare[len(head):].rstrip(SHUT)
        tail = bare[len(head) + len(core):]
        if MAIL.fullmatch(core):
            return bare
        if WHOLE.search(core) and not words_only(core):
            return head + HELD + tail
        if not told:
            return found[0]
        safe = SCHEME.sub(lambda colon: colon[0] + " ", GLUED.sub(lambda dot: dot[0] + " ", SITE_NUMBER.sub(lambda ip: ip[0].replace(".", ". "), core)))
        return head + safe + tail if safe != core else found[0]

    if told:
        text = re.sub(r"[^\S\n]|[\x00-\x09\x0b-\x1f]", " ", text)  # one kind of space
    return re.sub(r"\S+", word, text)


def unmarked(text: str) -> str:
    """Somebody's words as the model reads them: no address, and no mark that was typed."""
    text = re.sub("[\uff3b\u3010]", "[", re.sub("[\uff3d\u3011]", "]", text))  # a bracket of another width
    return sift(MARK.sub("()", text), told=False)


def numbers(text: str) -> set:
    """Telephone numbers, bank accounts and e-mail addresses in ``text``, in plain form."""
    text = DAY.sub("", re.sub("[\u2010-\u2015]", "-", re.sub("[\u00a0\u2009\u202f]", " ", text)))
    mails = (MAIL.search(word) for word in text.split() if "@" in word and len(word) < 300)
    return {found[0] for found in (*NUMBER.finditer(text), *mails) if found}


def moment(text) -> str:
    try:
        at = datetime.fromisoformat(text).astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    return f"{at:%H:%M}" if at.date() == datetime.now().astimezone().date() else f"{at.day} {at:%B}, {at:%H:%M}"


class Links:
    """The links of one talk. A mark keeps its meaning as long as the talk is remembered."""

    def __init__(this, site: str):
        this.site, this.host = site, site.split("://", 1)[-1].split(":")[0].lower()
        this.known: dict[str, tuple[str, str, str]] = {}  # key: its name, its address, the record it stands in

    def _keep(this, name: str, address: str, ref) -> str:
        what = (name, address, ref if isinstance(ref, str) and REF.fullmatch(ref) else "a record")
        for key, known in this.known.items():
            if known == what:
                return f"[link {key}]"
        key = "k7"  # the example in the instructions, so never a real one
        while key == "k7" or key in this.known:
            key = secrets.choice("bcdfghkmnprstvwxz") + "".join(secrets.choice("23456789") for _ in range(1 if len(this.known) < 40 else 5))
        this.known[key] = what
        return f"[link {key}]"

    def _good(this, address) -> str:
        """The address of a link that the office saved, in plain letters, or nothing. Of Trellis's own, only a page behind the sign-in:
        a client's page opens for whoever has its address."""
        if not isinstance(address, str) or re.search(r"\s", address) or any(unicodedata.category(c) in ("Cf", "Cc") for c in address):
            return ""
        address = quote(address, safe="%/:=&?~#+!$,;'@()*[]")
        found = ADDRESS.fullmatch(address)
        own = found and found[1].lower().rstrip(".") == this.host
        return "" if not found or own and (not address.startswith(f"{this.site}/crm/") or "/.." in address) else address

    def hide(this, row, inside: Optional[dict] = None):
        """What the model reads of a record: a mark for each link of the office's, ``HELD`` for any other, and no address at all."""
        inside = inside or {}
        if isinstance(row, str):
            if not inside:
                return unmarked(row)
            saved = "|".join(map(re.escape, sorted(inside, key=len, reverse=True)))
            parts = re.split(rf"(?<![^\s{re.escape(OPEN)}])({saved})(?=[{re.escape(SHUT)}]*(?:\s|$))", row)
            return "".join(inside[part] if n % 2 else unmarked(part) for n, part in enumerate(parts))
        if isinstance(row, list):
            return [this.hide(one, inside) for one in row]
        if not isinstance(row, dict):
            return row
        office = dict(inside)
        for link in row["links"] if isinstance(row.get("links"), list) else ():
            address = this._good(link.get("url")) if isinstance(link, dict) and link.get("by") == OFFICE else ""
            if address:
                who = row["who"].get("name") if isinstance(row.get("who"), dict) else ""
                name = ", ".join(str(part)[:60] for part in (who, link.get("label"), moment(row.get("starts_at"))) if part)
                office[link["url"]] = this._keep(" ".join(sift(MARK.sub("()", name), told=True).split()) or "the link", address, row.get("ref"))
        out = {}
        for key, value in row.items():
            if key == "url" and isinstance(value, str) and value.startswith("/"):
                continue  # a page of Trellis's own: the program gives its address
            out[unmarked(str(key))] = this.hide(value, office if key == "links" or isinstance(value, str) else None)
        return out

    def page(this, name: str, record) -> str:
        """The address of the one contact that a question was about, made from its number."""
        found = record.get("contacts") if isinstance(record, dict) else None
        if name == "search_contacts" and isinstance(found, list) and len(found) == 1:
            record = found[0]
        elif name not in ("get_contact", "where_do_we_stand", "meetings_for"):
            return ""
        if not isinstance(record, dict):
            return ""
        who = record["contact"] if isinstance(record.get("contact"), dict) else record
        return f"{this.site}/crm/contacts/{who['id']}/" if type(who.get("id")) is int else ""

    def clean(this, text: str) -> str:
        """What the model said, without any address. Marks that mean something stay, so the talk can be remembered in this form."""
        parts = MARK.split(text)
        parts[::2] = [sift(part, told=True) for part in parts[::2]]
        parts[1::2] = [f"[link {key.lower()}]" for key in parts[1::2]]
        text = MARK.sub(lambda mark: mark[0] if mark[1] in this.known else HELD, "".join(parts))
        return re.sub(re.escape(HELD), HELD, text, flags=re.IGNORECASE)

    def told(this, text: str, asked: str, pages: set, outside: bool) -> tuple[str, str]:
        """What the operator reads: the words, and the lines under them, which only this program writes. Addresses come last.

        ``text`` is clean. ``asked`` is the question, ``pages`` the contacts that were looked up, and ``outside`` says that a record
        which was read held somebody else's link."""
        keys = list(dict.fromkeys(MARK.findall(text)))
        below = {key: "below" if len(keys) == 1 else f"link {n}" for n, key in enumerate(keys, 1)}
        text = sift(MARK.sub(lambda mark: below[mark[1]], text), told=True)  # once more: "pay-[link r6].com" has just become a name
        lines, page = [], next(iter(pages)) if len(pages) == 1 else ""
        if numbers("\n".join([text, *(this.known[key][0] for key in keys)])) - numbers(asked):
            lines.append(CHECK)
        if HELD in text:
            log.info("held a link back")
            if outside:
                lines.append(f"{UNKNOWN} See it here:\n{page}" if page else f"{UNKNOWN} See it in Trellis.")
            else:
                lines.append(NO_LINK)
        if page and page not in "\n".join(lines):
            lines.append(f"Their page:\n{page}")
        for n, key in enumerate(keys, 1):
            name, address, ref = this.known[key]
            log.info("passed on a link of %s", ref)
            lines.append(f"{'Link for' if len(keys) == 1 else f'Link {n},'} {name}:\n{address}")
        return text.replace(HELD, "(a link)"), "\n\n".join(lines)
