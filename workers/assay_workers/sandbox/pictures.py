"""A picture (PNG or JPEG) as a one-page PDF, for the sandbox child to draw with PDFium.

Only the sandbox child uses this module (`jobs.barcode`). The child has PDFium and no image
library, and it needs none: a PDF can hold a PNG's own compressed rows (`FlateDecode` with
the PNG predictor) and a JPEG file whole (`DCTDecode`). So the picture's bytes are wrapped in
a small PDF that is written here by hand, and PDFium, which already reads every uploaded PDF
in this sandbox, decodes them. Nothing here decompresses or decodes anything: it reads a few
header fields, each checked against a limit, and copies bytes.

What is refused, by a code (`NotRead.code`): a file that is neither a PNG nor a JPEG
(`not_a_picture`); a picture whose form is not one of those below, or whose headers do not
add up (`picture_not_read`); a picture larger than the limits (`picture_too_large`).

- PNG: 8 bits a sample or fewer; grey, grey with alpha, RGB, RGB with alpha, or a palette;
  not interlaced.
- JPEG: 8 bits a sample; one, three or four components; baseline, extended or progressive.
  Its orientation tag is not read: whoever reads the drawn picture must not depend on which
  way up it is.
"""

from __future__ import annotations

from dataclasses import dataclass

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_START = b"\xff\xd8"

NOT_A_PICTURE = "not_a_picture"
PICTURE_NOT_READ = "picture_not_read"
PICTURE_TOO_LARGE = "picture_too_large"

# A picture's sides and its pixels in all: a phone's largest photograph fits, and what
# PDFium is asked to draw is bounded.
MAX_SIDE = 12_000
MAX_PIXELS = 50_000_000
# A PNG's chunks and a JPEG's segments looked at before giving up.
MAX_CHUNKS = 100_000
MAX_SEGMENTS = 10_000
MAX_PALETTE_ENTRIES = 256

# PNG colour types.
GREY, RGB, PALETTE, GREY_ALPHA, RGB_ALPHA = 0, 2, 3, 4, 6
# The samples a pixel has, by colour type.
SAMPLES = {GREY: 1, RGB: 3, PALETTE: 1, GREY_ALPHA: 2, RGB_ALPHA: 4}
# The bit depths each colour type may have here (16 bits a sample is not read).
DEPTHS = {
    GREY: (1, 2, 4, 8),
    RGB: (8,),
    PALETTE: (1, 2, 4, 8),
    GREY_ALPHA: (8,),
    RGB_ALPHA: (8,),
}
# JPEG frame headers that say the picture's size: baseline, extended and progressive.
FRAME_MARKERS = (0xC0, 0xC1, 0xC2)
# Markers with no length after them.
BARE_MARKERS = frozenset({0x01, *range(0xD0, 0xD8)})
START_OF_SCAN, END_OF_IMAGE = 0xDA, 0xD9


class NotRead(Exception):
    """The picture cannot be wrapped. `code` is one of the three codes above."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Wrapped:
    """A one-page PDF that draws the picture over its whole page, a point a pixel."""

    pdf: bytes
    width: int
    height: int


def _sized(width: int, height: int) -> None:
    if width < 1 or height < 1:
        raise NotRead(PICTURE_NOT_READ)
    if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
        raise NotRead(PICTURE_TOO_LARGE)


# The object number of the function a colour space with alpha uses (`_dropping_alpha`).
FUNCTION_OBJECT = 6


def _dropping_alpha(inks: str, base: str, outputs: int) -> tuple[bytes, bytes]:
    """A colour space whose last sample is alpha and is left out: a `DeviceN` space over
    `base`, and the function it names, which pops the last sample. A function is a stream,
    so it is an object of its own."""
    body = b"{ pop }"
    domain = " ".join(["0 1"] * (outputs + 1))
    span = " ".join(["0 1"] * outputs)
    function = (
        (
            f"<< /FunctionType 4 /Domain [{domain}] /Range [{span}] /Length {len(body)} >>"
            "\nstream\n"
        ).encode()
        + body
        + b"\nendstream"
    )
    return f"[/DeviceN [{inks}] /{base} {FUNCTION_OBJECT} 0 R]".encode(), function


def _png(data: bytes) -> tuple[int, int, bytes, bytes, bytes | None]:
    """A PNG as its width, its height, the entries of an image dictionary that say how its
    rows are stored, the rows themselves, still compressed, and the function its colour
    space names, if it names one."""
    at = len(PNG_SIGNATURE)
    header: tuple[int, int, int, int] | None = None
    palette = b""
    rows: list[bytes] = []
    for _ in range(MAX_CHUNKS):
        if at + 8 > len(data):
            break
        length = int.from_bytes(data[at : at + 4], "big")
        kind = data[at + 4 : at + 8]
        body = data[at + 8 : at + 8 + length]
        if len(body) != length:
            raise NotRead(PICTURE_NOT_READ)
        at += 12 + length
        if header is None:
            if kind != b"IHDR" or length != 13:
                raise NotRead(PICTURE_NOT_READ)
            width, height = int.from_bytes(body[:4], "big"), int.from_bytes(body[4:8], "big")
            depth, colour, compression, filtering, interlace = body[8:13]
            _sized(width, height)
            if depth not in DEPTHS.get(colour, ()) or compression or filtering or interlace:
                raise NotRead(PICTURE_NOT_READ)
            header = (width, height, depth, colour)
        elif kind == b"PLTE":
            palette = body
        elif kind == b"IDAT":
            rows.append(body)
        elif kind == b"IEND":
            break
    if header is None or not rows:
        raise NotRead(PICTURE_NOT_READ)
    width, height, depth, colour = header
    function: bytes | None = None
    if colour == PALETTE:
        entries = len(palette) // 3
        if not 1 <= entries <= MAX_PALETTE_ENTRIES or len(palette) % 3:
            raise NotRead(PICTURE_NOT_READ)
        space = f"[/Indexed /DeviceRGB {entries - 1} <{palette.hex()}>]".encode()
    elif colour == GREY:
        space = b"/DeviceGray"
    elif colour == RGB:
        space = b"/DeviceRGB"
    elif colour == GREY_ALPHA:
        space, function = _dropping_alpha("/G /A", "DeviceGray", 1)
    else:
        space, function = _dropping_alpha("/R /G /B /A", "DeviceRGB", 3)
    entries_of_image = (
        b"/ColorSpace "
        + space
        + (
            f" /BitsPerComponent {depth} /Filter /FlateDecode /DecodeParms << /Predictor 15 "
            f"/Colors {SAMPLES[colour]} /BitsPerComponent {depth} /Columns {width} >>"
        ).encode()
    )
    return width, height, entries_of_image, b"".join(rows), function


def _jpeg(data: bytes) -> tuple[int, int, bytes, bytes]:
    """A JPEG as its width, its height, the entries of an image dictionary for it, and the
    file itself."""
    at = len(JPEG_START)
    for _ in range(MAX_SEGMENTS):
        if at + 4 > len(data) or data[at] != 0xFF:
            break
        marker = data[at + 1]
        if marker == 0xFF:  # a fill byte before a marker
            at += 1
            continue
        if marker in BARE_MARKERS:
            at += 2
            continue
        if marker in (START_OF_SCAN, END_OF_IMAGE):
            break
        length = int.from_bytes(data[at + 2 : at + 4], "big")
        if length < 2 or at + 2 + length > len(data):
            break
        if marker in FRAME_MARKERS:
            if length < 8:
                break
            precision, components = data[at + 4], data[at + 9]
            height = int.from_bytes(data[at + 5 : at + 7], "big")
            width = int.from_bytes(data[at + 7 : at + 9], "big")
            _sized(width, height)
            if precision != 8 or components not in (1, 3, 4):
                break
            space = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[components]
            # A four-component JPEG is written inverted by the programs that make them.
            decode = " /Decode [1 0 1 0 1 0 1 0]" if components == 4 else ""
            entries = f"/ColorSpace {space} /BitsPerComponent 8{decode} /Filter /DCTDecode"
            return width, height, entries.encode(), data
        at += 2 + length
    raise NotRead(PICTURE_NOT_READ)


def _assembled(objects: list[bytes]) -> bytes:
    """A PDF of these objects, numbered from 1; the first is the catalog."""
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n"
    ).encode()
    return bytes(out)


def wrapped(data: bytes) -> Wrapped:
    """The picture as a PDF of one page. Raises `NotRead`."""
    function: bytes | None = None
    if data.startswith(PNG_SIGNATURE):
        width, height, entries, stream, function = _png(data)
    elif data.startswith(JPEG_START):
        width, height, entries, stream = _jpeg(data)
    else:
        raise NotRead(NOT_A_PICTURE)
    content = f"q {width} 0 0 {height} 0 0 cm /Im1 Do Q".encode()
    image = (
        f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} ".encode()
        + entries
        + f" /Length {len(stream)} >>\nstream\n".encode()
        + stream
        + b"\nendstream"
    )
    page = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
        "/Resources << /XObject << /Im1 5 0 R >> >> /Contents 4 0 R >>"
    ).encode()
    return Wrapped(
        _assembled(
            [
                b"<< /Type /Catalog /Pages 2 0 R >>",
                b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                page,
                f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream",
                image,
                *([function] if function is not None else []),
            ]
        ),
        width,
        height,
    )
