"""A party bound to its role by a defined term (owner, 2026-12-06; BUILD_SPEC.md section 8).

A contract's opening sentence binds a party to its role by a defined term right after the
party's name: `NAME (the "Borrower")`, `NAME ("Lender")`, `NAME, as "Lender"`, `NAME,
hereinafter the "Borrower"`. For a general form, each stored party whose value is so bound on
a page of its form must be stored under a label that names that term. One stored under a
label that names another role of the same form reads `role_term_differs`: a reason for
review of its own, which a type's policy may waive.

- **A term judges only when a party label of the document names it.** "Agreement", "Note" or
  "Party" are defined terms that no party label names: they judge nothing.
- **A term after a blank binds no name** (underscores, or no word at all before it): it is
  counted (`terms_after_blank`) and judges nothing.
- A party whose value no term follows is not judged; neither is one stored under a label
  that names no role.
- Plain code on the page's source text, never a model. Every pattern has bounded repeats
  and runs over text whose spacing is made single first, so it takes time in proportion to
  the text's length.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence

from assay_workers.worker import positions

ROLE_TERM_DIFFERS = "role_term_differs"
PARTY = "party"
_QUOTES = "\"'" + "".join(map(chr, (0x201C, 0x201D, 0x2018, 0x2019)))
_WORD = "[A-Z][A-Za-z-]{2,30}"
# The defined term: one or two capitalised words, in brackets (quoted or not) or quoted
# after "as", "referred to as" or "hereinafter".
TERM = re.compile(
    rf"\((?:the |each |a |an )?[{_QUOTES}]?(?P<a>{_WORD}(?: {_WORD})?)[{_QUOTES}]?\)"
    rf"|,? (?:as|referred to as|hereinafter(?: referred to as)?) (?:the )?"
    rf"[{_QUOTES}](?P<b>{_WORD}(?: {_WORD})?)[{_QUOTES}]"
)
# How far before a term its party's name may begin.
MAX_BEFORE = 160
_BLANK = re.compile(r"_{3,}[ ,]{0,3}$")
_SPACING = re.compile(r"\s+")


def flat(text: str) -> str:
    """Spacing made single."""
    return _SPACING.sub(" ", text)


def key(term: str) -> str:
    """A term or a label word as the words that tell it from another, in a fixed order."""
    return " ".join(sorted(positions.significant(term)))


@dataclasses.dataclass(frozen=True)
class Terms:
    """A page's defined terms: each bound term with where its words before it end, every
    term found, and how many stand after a blank."""

    bound: tuple[tuple[int, str], ...]
    found: frozenset[str]
    after_blank: int


def terms_of(text: str) -> Terms:
    bound: list[tuple[int, str]] = []
    found: set[str] = set()
    blank = 0
    for match in TERM.finditer(text):
        term = match.group("a") or match.group("b")
        found.add(term)
        before = text[max(0, match.start() - MAX_BEFORE) : match.start()].rstrip(" ,")
        if _BLANK.search(before) or not before[-1:].isalnum():
            blank += 1
            continue
        bound.append((match.start(), term))
    return Terms(tuple(bound), frozenset(found), blank)


def bound_term(text: str, value: str, terms: Terms) -> str | None:
    """The term bound to the value: the first that follows it directly (a comma at most)."""
    wanted = flat(value).strip().casefold()
    if not wanted:
        return None
    low = text.casefold()
    for start, term in terms.bound:
        before = low[max(0, start - MAX_BEFORE) : start].rstrip(" ,")
        if before.endswith(wanted) and (
            len(before) == len(wanted) or not before[-len(wanted) - 1].isalnum()
        ):
            return term
    return None


def named(label: str | None, roles: frozenset[str]) -> set[str]:
    """The role keys a label names: its whole words, or itself."""
    if not label:
        return set()
    keys = {key(word) for word in re.split(r"[ /]", label)} | {key(label)}
    return {role for role in roles if role in keys}


def judged(
    parties: Sequence[tuple[str | None, str]],
    texts: Sequence[str],
    labels: Sequence[str | None] = (),
) -> tuple[list[bool], int]:
    """For each party of a form, given as (its label, its value): whether it is bound by a
    defined term to another role than its label names; and how many terms of the form's
    pages stand after a blank. `texts`: the source text of each page of the form. `labels`:
    every party label of the document (a term judges only when one of them names it); the
    form's own parties' labels are among them whatever is given."""
    pages = [flat(text) for text in texts]
    found = [terms_of(text) for text in pages]
    defined = frozenset(key(term) for terms in found for term in terms.found if key(term))
    every = [*labels, *(label for label, _ in parties)]
    roles = frozenset(role for label in every for role in named(label, defined))
    differs: list[bool] = []
    for label, value in parties:
        term = None
        for text, terms in zip(pages, found, strict=True):
            term = bound_term(text, value, terms)
            if term is not None:
                break
        own = named(label, roles)
        differs.append(
            term is not None and key(term) in roles and bool(own) and key(term) not in own
        )
    return differs, sum(terms.after_blank for terms in found)
