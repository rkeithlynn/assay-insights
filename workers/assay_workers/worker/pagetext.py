"""The attempt's page text, in the task's hands between its steps (stage 3b).

The text step leaves the document's text in a file of the parent's own, one line a page, and
the steps after it (`split`, `signers`, `extract`) read a page at a time from it. It is built
from the text object itself, the one that was uploaded or, on a retry, the stored one that
is reused, so what a model is shown is exactly what the bucket holds at the attempt's text
version. Nothing reads "the latest" version of the key.

**Only a page's source text (`text`) is the page's text.** `text_layer` is what an OCR page's
own text layer said, kept beside it: it is never sent to a model, and is used only for the
text-layer flag.

All of it is content chosen by whoever made the PDF: it is never logged, and never becomes a
path, a key or SQL.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

NATIVE, OCR = "native", "ocr"


class NotInHand(Exception):
    """A step needs the attempt's page text and this task does not have it: the text step ran
    in an earlier task of the same attempt. The step fails by this name; "Process again"
    starts an attempt that reuses the stored text."""

    error_type = "TextNotInHand"


@dataclass(frozen=True)
class PageText:
    page: int
    # `native` or `ocr`: where `text` came from.
    source: str
    text: str
    # For an `ocr` page that kept it: the page's own text layer. Never the page's text.
    text_layer: str | None
    # Textract would not read the page: it has no text.
    unread: bool
    # The page's words, in the order the text object lists them (their boxes stay in the
    # object). For step 10's word positions; empty if the object's words are not usable.
    words: tuple[str, ...] = ()
    # Pieces of the page's text that were drawn out of place were put where they are
    # printed (the text object's `placed`). For the evidence of a field that is not
    # grounded: which reading of the page its quote was compared with.
    placed: bool = False
    # Each word's box, beside `words` and in its order: left, top, width and height, in
    # ten-thousandths of the page (owner, 2026-12-06). For the checks by position
    # (`positions`). Empty when the object's words carry no usable boxes.
    boxes: tuple[tuple[float, float, float, float], ...] = ()


def _page(value: Any, number: int) -> dict[str, Any]:
    """One page of a text object, as a line of the store. Raises ValueError if it is not a
    page of the shape the text step writes."""
    if not isinstance(value, dict) or value.get("page") != number:
        raise ValueError("not this page")
    source, text = value.get("source"), value.get("text")
    if source not in (NATIVE, OCR) or not isinstance(text, str):
        raise ValueError("not a page's text")
    layer = value.get("text_layer")
    layer_text: str | None = None
    if layer is not None:
        if not isinstance(layer, dict) or not isinstance(layer.get("text"), str):
            raise ValueError("not a text layer")
        layer_text = layer["text"]
    return {
        "source": source,
        "text": text,
        "text_layer": layer_text,
        "unread": value.get("problem") is not None,
        "words": _words(value.get("words")),
        "boxes": _boxes(value.get("words")),
        "placed": value.get("placed") is True,
    }


def _words(value: Any) -> list[str]:
    """The words of a page as the text object lists them: `[x, y, width, height, word, ...]`
    each. Anything of another shape gives no words at all, never some of them."""
    if not isinstance(value, list):
        return []
    words: list[str] = []
    for item in value:
        if not isinstance(item, list) or len(item) < 5 or not isinstance(item[4], str):
            return []
        words.append(item[4])
    return words


def _boxes(value: Any) -> list[list[float]]:
    """Each word's box, as the text object lists it: its first four numbers. Anything of
    another shape gives no boxes at all, never some of them."""
    if not isinstance(value, list):
        return []
    boxes: list[list[float]] = []
    for item in value:
        if not isinstance(item, list) or len(item) < 5:
            return []
        box = item[:4]
        if not all(
            isinstance(n, (int, float)) and not isinstance(n, bool) and n == n and n >= 0
            for n in box
        ):
            return []
        boxes.append([float(n) for n in box])
    return boxes


class PageTexts:
    """One line a page in a file of the parent's own, read back by position."""

    def __init__(self, path: Path, offsets: list[int]) -> None:
        self._offsets = offsets
        self._reader: BinaryIO = path.open("rb")

    @classmethod
    def from_pages(cls, pages: Iterable[Any], store: Path) -> PageTexts:
        """From a text object's `pages` (already parsed), taken one at a time. Raises
        ValueError if they are not pages 1 to n of the shape the text step writes."""
        offsets: list[int] = []
        at = 0
        with store.open("wb") as out:
            for number, value in enumerate(pages, start=1):
                line = json.dumps(_page(value, number), separators=(",", ":")).encode() + b"\n"
                offsets.append(at)
                out.write(line)
                at += len(line)
        return cls(store, offsets)

    @classmethod
    def from_text_object(cls, text_object: Path, store: Path) -> PageTexts:
        value = json.loads(text_object.read_bytes())
        if not isinstance(value, dict) or not isinstance(value.get("pages"), list):
            raise ValueError("not a text object")
        return cls.from_pages(value["pages"], store)

    def __len__(self) -> int:
        return len(self._offsets)

    def page(self, number: int) -> PageText:
        if not 1 <= number <= len(self._offsets):
            raise IndexError("no such page")
        self._reader.seek(self._offsets[number - 1])
        value = json.loads(self._reader.readline())
        value["words"] = tuple(value.get("words") or ())
        value["boxes"] = tuple(tuple(box) for box in value.get("boxes") or ())
        return PageText(page=number, **value)

    def close(self) -> None:
        self._reader.close()
