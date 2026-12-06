"""Made-up pages whose pieces of text are drawn in an order of the test's choosing.

For the tests of putting the pieces of a page's text that were drawn out of place where they
are printed (owner, 2026-12-04). A page here
is a list of pieces in the order they are drawn: where each piece's baseline begins, in
points from the page's left and foot, its text and its size. PDFium gives a page's text in
that order, which is what the tests need to choose.

Every name, number, date and identifier here is made up.
"""

from __future__ import annotations

import math
from types import ModuleType
from typing import Any, NamedTuple

import pypdfium2
import pypdfium2.raw as pdfium

from assay_workers.sandbox import jobs
from assay_workers.worker import placed


class Piece(NamedTuple):
    x: float
    y: float
    text: str
    size: float = 10
    # Degrees the piece is turned, anticlockwise: 90 reads up the page.
    turn: float = 0


Page = list[Piece]
TOP, LEFT, LEADING = 730.0, 60.0, 16.0
NOTE = "SYNTHETIC TEST PAGE - made up for the checks of the build."


def content(pieces: Page, script: ModuleType) -> str:
    ops: list[str] = []
    for x, y, text, size, turn in pieces:
        angle = math.radians(turn)
        a, b = round(math.cos(angle), 6), round(math.sin(angle), 6)
        ops += [
            "BT",
            f"/F1 {size} Tf",
            f"{a} {b} {-b} {a} {x} {y} Tm",
            f"({script._text(text)}) Tj",
            "ET",
        ]
    return "\n".join(ops)


def document(script: ModuleType, pages: list[Page], seed: str = "placed", rotate: int = 0) -> bytes:
    """A PDF with one page for each list of pieces, in Helvetica. `rotate`: the degrees
    every page is turned clockwise when it is displayed (the page's own `/Rotate`)."""
    turned = f" /Rotate {rotate}" if rotate else ""
    builder = script.Pages(f"placed-pages:{seed}")
    for pieces in pages:
        stream = builder.add(script._stream("", content(pieces, script).encode("latin-1")))
        number = builder.add(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {stream} 0 R{turned} >>"
            ).encode()
        )
        builder.kids.append(number)
    body: bytes = builder.build()
    return body


class Seen(NamedTuple):
    # The page's text as PDFium gives it: the order its pieces were drawn in.
    drawn: str
    # What the text step's reader returns for the page: that text, its words, its moves.
    read: Any
    # The text with the moves applied, as the parent applies them: the page's text when it
    # is not kept as drawn. The drawn text itself for a page with no move.
    text: str
    # The listed words in that text's order.
    words: list[Any]

    @property
    def moved(self) -> int:
        """How many words the moves take out and put elsewhere."""
        return sum(move[1] for move in self.read.moves)

    @property
    def changed(self) -> bool:
        return bool(self.read.moves)


def seen(body: bytes) -> list[Seen]:
    """Each page as PDFium gives it, as the text step's own reader returns it, and with its
    moves applied by the parent's own function."""
    out: list[Seen] = []
    pdf = pypdfium2.PdfDocument(body)
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            device = jobs._Device(pdfium, page)
            textpage = page.get_textpage()
            try:
                read = jobs._read_layer(pdfium, textpage, device)
            finally:
                textpage.close()
            text: str = read.text
            words: list[Any] = list(read.words)
            if read.moves:
                moved = placed.applied(read.text, read.words, read.moves)
                assert moved is not None, "the child's own moves must fit its text"
                text, words = moved[0], list(moved[1])
            out.append(Seen(read.text, read, text, words))
    finally:
        pdf.close()
    return out


def lines_of(text: str) -> list[str]:
    """A text's lines, spacing made single, blank lines left out."""
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def typed(lines: list[str], *, x: float = LEFT, top: float = TOP, size: float = 10) -> Page:
    """Lines one under the other, drawn from the top down. An empty line leaves a gap."""
    return [Piece(x, top - LEADING * index, line, size) for index, line in enumerate(lines) if line]


# --- A page in columns ---------------------------------------------------------------------


def prose(script: ModuleType, section: int, room: int, lines: int) -> list[str]:
    """`lines` full lines of made-up terms, at most `room` characters each."""
    out: list[str] = []
    number = 1
    while len(out) < lines:
        out += script.wrapped(script.clause(section, number), room)
        number += 1
    return out[:lines]


def columns_page(
    script: ModuleType,
    *,
    columns: int,
    sections: int = 1,
    lines: int = 12,
    header_last: bool = False,
    size: float = 9,
) -> Page:
    """A page of terms set in `columns` columns, `sections` of them one under the other,
    each column `lines` lines long. Drawn as such a page is: a section's heading, then its
    first column from the top down, then its next column. `header_last` draws the page's
    running title after everything else."""
    width = (612 - 2 * 54 - 18 * (columns - 1)) / columns
    room = int(width / (size * 0.5))
    pieces: Page = [] if header_last else [Piece(54, TOP, NOTE, size)]
    top = TOP - 24
    for section in range(1, sections + 1):
        pieces.append(Piece(54, top, f"Section {section} - General terms, part {section}", size))
        body = prose(script, section, room, lines * columns)
        for column in range(columns):
            x = 54 + column * (width + 18)
            for row in range(lines):
                pieces.append(Piece(x, top - 14 - 11 * row, body[column * lines + row], size))
        top -= 14 + 11 * lines + 16
    if header_last:
        pieces.append(Piece(54, TOP, NOTE, size))
    return pieces


# --- A table ---------------------------------------------------------------------------------

TABLE_HEAD = ("Item", "Reference", "Due date", "Amount")
TABLE_ROWS = (
    ("Appraisal fee", "TEST-T-0101", "2026-10-05", "$550.00"),
    ("Title search", "TEST-T-0102", "2026-10-09", "$210.00"),
    ("Recording fee", "TEST-T-0103", "2026-10-12", "$75.00"),
    ("Courier", "TEST-T-0104", "2026-10-14", "$32.50"),
    ("Survey", "TEST-T-0105", "2026-10-20", "$400.00"),
    ("Flood check", "TEST-T-0106", "2026-10-21", "$18.00"),
)
TABLE_X = (60.0, 200.0, 330.0, 450.0)


def table_page(*, by: str) -> Page:
    """A page with a heading and a table of four columns. `by` is `rows` (each row from left
    to right, the rows from the top down) or `columns` (each column from the top down)."""
    head = typed([NOTE, "STATEMENT OF CLOSING COSTS", "Example Title Company - File TEST-T-01"])
    top = TOP - 4 * LEADING
    cells = [TABLE_HEAD, *TABLE_ROWS]
    grid = [
        [Piece(TABLE_X[c], top - LEADING * r, cells[r][c]) for c in range(len(TABLE_X))]
        for r in range(len(cells))
    ]
    if by == "rows":
        return head + [piece for row in grid for piece in row]
    if by == "columns":
        return head + [grid[r][c] for c in range(len(TABLE_X)) for r in range(len(cells))]
    raise ValueError(by)


TABLE_LINES = [" ".join(row) for row in (TABLE_HEAD, *TABLE_ROWS)]


# --- A filled form ---------------------------------------------------------------------------

# A row of a form: its label, and the value filled in beside it.
FORM_ROWS = (
    ("Borrower name:", "Ava Testperson"),
    ("Co-borrower name:", "Ben Testperson"),
    ("Loan number:", "TEST-P-0042"),
    ("Loan date:", "10/02/2026"),
    ("Payment amount:", "$412.75"),
    ("First payment date:", "11/05/2026"),
    ("Routing number:", "000000518"),
    ("Account number:", "0000447712"),
)
FORM_TITLE = "PAYMENT AGREEMENT"
VALUE_X = 230.0
# The order the values are drawn in: not the labels' order.
DRAW_ORDER = (3, 0, 6, 1, 7, 4, 2, 5)


def form_rows_top(extra_lines: int = 0) -> float:
    return TOP - LEADING * (3 + extra_lines)


def form_labels(extra: list[str] | None = None) -> Page:
    """The form's own text: its note, its title, then a label a row."""
    lines = [NOTE, FORM_TITLE, *(extra or []), ""]
    return typed(lines) + [
        Piece(LEFT, form_rows_top(len(extra or [])) - LEADING * index, label)
        for index, (label, _value) in enumerate(FORM_ROWS)
    ]


def form_values(extra_lines: int = 0, order: tuple[int, ...] = DRAW_ORDER) -> Page:
    """Each filled value, a piece of its own on its label's row, drawn in `order`."""
    return [
        Piece(VALUE_X, form_rows_top(extra_lines) - LEADING * index, FORM_ROWS[index][1], 11)
        for index in order
    ]


def form_page(order: tuple[int, ...] = DRAW_ORDER) -> Page:
    """A filled form: its labels, then its values, drawn after it in `order`."""
    return form_labels() + form_values(order=order)


TOP_DOWN = tuple(range(len(FORM_ROWS)))
BOTTOM_UP = TOP_DOWN[::-1]
# A form of three rows, filled from the top down: every value is near the form's last line.
SHORT_ROWS = (
    ("Name:", "Ava Testperson"),
    ("Title:", "Borrower"),
    ("Date:", "11/02/2026"),
)


def short_form_page() -> Page:
    top = TOP - 3 * LEADING
    labels = [Piece(LEFT, top - LEADING * i, label) for i, (label, _v) in enumerate(SHORT_ROWS)]
    values = [Piece(VALUE_X, top - LEADING * i, v, 11) for i, (_l, v) in enumerate(SHORT_ROWS)]
    return typed([NOTE, "SIGNATURE BLOCK"]) + labels + values


# Values of five words or more each, drawn from the top down after the form: they read as
# a column of text.
LONG_VALUES = (
    "Ava Testperson and Ben Testperson, jointly",
    "12 Sample Road, Apartment 4, Sampletown",
    "Example Lending Company of Sampletown, Incorporated",
    "Purchase of a primary residence, single family",
    "Paid monthly on the fifth day",
)


def long_values_page() -> Page:
    top = form_rows_top()
    return form_labels() + [
        Piece(VALUE_X, top - LEADING * index, value) for index, value in enumerate(LONG_VALUES)
    ]


FORM_LINES = [f"{label} {value}" for label, value in FORM_ROWS]


def foot_of_form(extra_lines: int = 0) -> float:
    """The baseline two rows under the form's last row."""
    return form_rows_top(extra_lines) - LEADING * (len(FORM_ROWS) + 1)


# --- A notice line or a footer drawn last ------------------------------------------------------

NOTICE = "Signed electronically through Example Sign. Keep this copy for your records."
FOOTER = "Example Lending Company - Form TEST-P-01 - Page 1 of 1"
LETTER = [
    "EMPLOYMENT VERIFICATION",
    "Example Employer, Inc. - 12 Sample Road, Sampletown, EX 00042",
    "",
    "To whom it may concern,",
    "This letter confirms that Ava Testperson has worked for Example Employer, Inc.",
    "since 2021-03-01 and is paid a yearly salary of $96,000.",
    "The position is full time and is not expected to end.",
    "",
    "Pat Example, Human Resources Manager",
    "Reference: TEST-P-0042",
]


HEADER = "Example Employer, Inc. - Human Resources - Confidential"
INITIALS = "AT"
# The letter's line the first initials stand beside, in the right margin.
INITIALED_LINE = 4


def letter_page(
    *,
    header_last: bool = False,
    notice_last: bool = False,
    footer_last: bool = False,
    initials_last: bool = False,
) -> Page:
    """A typed letter with a header and a notice line above it, initials beside one of its
    lines and under its last line, and a footer. Each is drawn where it is read, from the
    top of the page down, unless it is `..._last`: then it is drawn after everything else,
    as a service that adds it draws it (the footer, the header, the notice, the initials)."""
    header, notice = Piece(LEFT, TOP + 40, HEADER, 8), Piece(LEFT, TOP + 24, NOTICE, 8)
    footer = Piece(LEFT, 40, FOOTER, 8)
    body = typed([NOTE, *LETTER])
    beside = body[INITIALED_LINE]
    margin, under = Piece(540, beside.y, INITIALS, 9), Piece(540, 64, INITIALS, 9)
    pieces: Page = []
    if not header_last:
        pieces.append(header)
    if not notice_last:
        pieces.append(notice)
    for piece in body:
        pieces.append(piece)
        if piece is beside and not initials_last:
            pieces.append(margin)
    if not initials_last:
        pieces.append(under)
    if not footer_last:
        pieces.append(footer)
    late = [(footer_last, footer), (header_last, header), (notice_last, notice)]
    pieces += [piece for is_last, piece in late if is_last]
    return pieces + ([margin, under] if initials_last else [])


# --- A table drawn cell by cell, with wrapped cells ------------------------------------------

# Each cell is its lines. A row is drawn a cell at a time, each cell from its top line down:
# after a cell of several lines the next cell goes back up the page to the row's first line.
WRAPPED_HEAD = (["Item"], ["Description"], ["Due date"], ["Amount"])
WRAPPED_ROWS = (
    (
        ["Appraisal fee"],
        ["Full appraisal of the", "property at 12 Sample", "Road, Sampletown"],
        ["2026-10-05"],
        ["$550.00"],
    ),
    (
        ["Title search", "and insurance"],
        ["Search of the public", "records"],
        ["2026-10-09"],
        ["$210.00"],
    ),
    (["Recording fee"], ["County recording"], ["2026-10-12"], ["$75.00"]),
    (
        ["Courier"],
        ["Overnight delivery of", "the signed package", "to the title company", "in Sampletown"],
        ["2026-10-14", "or the next day"],
        ["$32.50"],
    ),
    (["Survey"], ["Boundary survey"], ["2026-10-20"], ["$400.00"]),
)
# A row with a cell of five lines: the next cell goes back up four rows.
DEEP_ROW = (
    ["Flood check"],
    ["Flood zone", "determination for", "the property and", "its outbuildings,", "life of loan"],
    ["2026-10-21"],
    ["$18.00"],
)
WRAPPED_X = (60.0, 170.0, 330.0, 450.0)


def wrapped_table_page(*, deep: bool = False, closing: bool = True) -> Page:
    """A page with a heading, a table of four columns drawn cell by cell, and (`closing`) a
    line under it. `deep` adds a row with a cell of five lines before the table's last row."""
    head = typed([NOTE, "STATEMENT OF CLOSING COSTS", "Example Title Company - File TEST-T-02"])
    rows = [WRAPPED_HEAD, *WRAPPED_ROWS[:-1], *([DEEP_ROW] if deep else []), WRAPPED_ROWS[-1]]
    pieces = list(head)
    top = TOP - 4 * LEADING
    for row in rows:
        for x, cell in zip(WRAPPED_X, row, strict=True):
            pieces += [Piece(x, top - LEADING * index, line) for index, line in enumerate(cell)]
        top -= LEADING * max(len(cell) for cell in row)
    if closing:
        pieces.append(Piece(LEFT, top - LEADING, "Total due at closing: $1,267.50"))
    return pieces


def cells_in_order(*, deep: bool = False, closing: bool = True) -> list[str]:
    """The table's lines in the order they are drawn: a cell at a time."""
    rows = [WRAPPED_HEAD, *WRAPPED_ROWS[:-1], *([DEEP_ROW] if deep else []), WRAPPED_ROWS[-1]]
    lines = [line for row in rows for cell in row for line in cell]
    return lines + (["Total due at closing: $1,267.50"] if closing else [])


# --- An audit trail whose rows are drawn date, time under it, the rest beside ----------------

HISTORY_TITLE = "AUDIT TRAIL"
HISTORY_X = (60.0, 150.0, 240.0, 340.0)
HISTORY_HEAD = ("Date and time", "Status", "IP address", "Action taken")
PAGE_TWO_ROWS = (
    ("Viewed", "10:12:02 AM EST", "203.0.113.9", "Viewed by Cal Testperson"),
    ("Signed", "10:14:30 AM EST", "203.0.113.9", "Signed by Cal Testperson"),
    ("Completed", "10:14:31 AM EST", "192.0.2.44", "The document has been completed."),
    ("Sent", "10:14:32 AM EST", "192.0.2.44", "Sent completed document to all parties"),
)


def history_rows(rows: tuple[tuple[str, str, str, str], ...], top: float) -> Page:
    """Each row as a signing service draws it: its date, the time under the date, then the
    status, the address and the action beside the date."""
    pieces: Page = []
    for index, (status, time, address, action) in enumerate(rows):
        y = top - 2 * LEADING * index
        pieces += [
            Piece(HISTORY_X[0], y, TRAIL_DAY),
            Piece(HISTORY_X[0], y - LEADING, time),
            Piece(HISTORY_X[1], y, status),
            Piece(HISTORY_X[2], y, address),
            Piece(HISTORY_X[3], y, action),
        ]
    return pieces


def history_trail_page(*, notice_last: bool = False) -> Page:
    """An audit trail's first page: its title, labelled lines and its history table, each
    row drawn date, time under it, the rest beside. `notice_last`: the service's notice
    line at the top of the page, drawn after everything else."""
    head = typed([NOTE, HISTORY_TITLE, f"Document ID: {TRAIL_ID}", "Status: Completed", ""])
    top = TOP - 5 * LEADING
    columns = [Piece(x, top, name) for x, name in zip(HISTORY_X, HISTORY_HEAD, strict=True)]
    last = [Piece(LEFT, TOP + 24, NOTICE, 8)] if notice_last else []
    return head + columns + history_rows(TRAIL_ROWS, top - LEADING) + last


def history_second_page(*, notice_last: bool = False) -> Page:
    """The trail's second page: no title, the table's rows go on. Drawn the same way."""
    last = [Piece(LEFT, TOP + 24, NOTICE, 8)] if notice_last else []
    return [Piece(LEFT, TOP, NOTE), *history_rows(PAGE_TWO_ROWS, TOP - LEADING), *last]


def history_lines(rows: tuple[tuple[str, str, str, str], ...]) -> list[str]:
    """A trail's rows as they are drawn: the date, the time, then the rest of the row."""
    out: list[str] = []
    for status, time, address, action in rows:
        out += [TRAIL_DAY, time, f"{status} {address} {action}"]
    return out


# --- Signature stamps, drawn after the form ----------------------------------------------------

STAMP_TIME = "Nov 2, 2026 09:05 EST"
STAMP_LATER = "Nov 2, 2026 09:07 EST"


def stamp(name: str, when: str = STAMP_TIME) -> str:
    return f"{name} ({when})"


def stamped_form_page(*, bare_label: bool = False) -> Page:
    """The filled form, signed: under its rows a signature after a label with a colon, and a
    signature on a ruled line with the form's "X" before it and its label under the line.
    The values are drawn after the form, and the stamps after the values, the lower one
    first. `bare_label`: a third signature, after a label that ends in no punctuation."""
    foot = foot_of_form()
    form = [
        *form_labels(),
        Piece(LEFT, foot, "Borrower signature:"),
        Piece(LEFT, foot - 2 * LEADING, "X"),
        Piece(LEFT + 14, foot - 2 * LEADING, "______________________________________"),
        Piece(LEFT, foot - 3 * LEADING, "Signature of co-borrower"),
    ]
    stamps = [
        Piece(LEFT + 20, foot - 2 * LEADING + 1, stamp("Ben Testperson", STAMP_LATER), 9),
        Piece(VALUE_X, foot, stamp("Ava Testperson"), 9),
    ]
    if bare_label:
        form.append(Piece(LEFT, foot - 5 * LEADING, "Witness"))
        stamps.insert(0, Piece(VALUE_X, foot - 5 * LEADING, stamp("Cal Testperson"), 9))
    return form + form_values() + stamps


# --- An audit trail whose table is drawn a column at a time ------------------------------------

TRAIL_DAY = "2026-11-02"
TRAIL_ID = "0f6d3c1e-52a7-4b1e-9d2e-3a1b5c7d9e10"
# Status, time, IP address, action taken. Each signing is in the minute its stamp names.
TRAIL_ROWS = (
    ("Sent", "09:02:11 AM EST", "192.0.2.44", "Sent for signature to Ava Testperson"),
    ("Viewed", "09:04:40 AM EST", "198.51.100.7", "Viewed by Ava Testperson"),
    ("Signed", "09:05:20 AM EST", "198.51.100.7", "Signed by Ava Testperson"),
    ("Sent", "09:05:21 AM EST", "192.0.2.44", "Sent for signature to Ben Testperson"),
    ("Signed", "09:07:10 AM EST", "203.0.113.9", "Signed by Ben Testperson"),
    ("Completed", "09:07:11 AM EST", "192.0.2.44", "The document has been completed."),
)
TRAIL_X = (60.0, 130.0, 300.0, 400.0)
TRAIL_HEAD = ("Status", "Date and time", "IP address", "Action taken")


def trail_page() -> Page:
    """An audit trail: a title, labelled lines, and a history table drawn a column at a
    time (every status, then every time, and so on), as some services draw one."""
    head = typed([NOTE, "AUDIT TRAIL", f"Document ID: {TRAIL_ID}", "Status: Completed", ""])
    top = TOP - 5 * LEADING
    cells = [TRAIL_HEAD] + [
        (status, f"{TRAIL_DAY} {time}", address, action)
        for status, time, address, action in TRAIL_ROWS
    ]
    return head + [
        Piece(TRAIL_X[c], top - LEADING * r, cells[r][c])
        for c in range(len(TRAIL_X))
        for r in range(len(cells))
    ]


TRAIL_LINES = [
    f"{status} {TRAIL_DAY} {time} {address} {action}"
    for status, time, address, action in TRAIL_ROWS
]


# --- An envelope stamp at the top of the page, drawn last --------------------------------------

ENVELOPE_ID = "4C1D7E52-9A3B-4F60-8E21-0B5D6A7C8E9F"
ENVELOPE_LINE = f"Envelope ID: {ENVELOPE_ID}"
# Lines of the form's own text, so that the page has well over 600 characters before its
# values: a stamp at the end of such a text is outside the page's heading.
FORM_TERMS = [
    "I authorize Example Lending Company to debit the account named below on each",
    "payment date until the loan is paid in full or I revoke this authorization in",
    "writing. I understand that a payment returned unpaid may bear a fee, and that",
    "this authorization stays in force until Example Lending Company has had a",
    "reasonable time to act on my notice. I have kept a copy of this agreement.",
    "Questions: Example Lending Company, 77 Sample Plaza, Sampletown, EX 00039.",
]


def enveloped_form_page() -> Page:
    """The filled form with some terms above its rows, and the service's envelope stamp at
    the top of the page, drawn last of all."""
    extra = len(FORM_TERMS)
    return [
        *form_labels(FORM_TERMS),
        *form_values(extra),
        Piece(LEFT, TOP + 24, ENVELOPE_LINE, 8),
    ]


# --- Text that is not written across the page --------------------------------------------------

MARGIN_NOTE = "Form TEST-P-01 Rev 2026 Example Lending Company"


def margin_note_page(base: Page) -> Page:
    """`base`, with a note written up the page in its left margin, drawn last."""
    return [*base, Piece(40, 200, MARGIN_NOTE, 8, 90)]


def sideways(base: Page) -> Page:
    """`base` as a scanner or a landscape form stores it: every piece written up the stored
    page, so that the page reads as `base` does once it is displayed turned a quarter
    clockwise (`document(..., rotate=90)`)."""
    return [Piece(792 - y, x, text, size, 90) for x, y, text, size, _turn in base]
