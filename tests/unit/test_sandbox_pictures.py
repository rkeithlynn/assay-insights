"""`assay_workers.sandbox.pictures`: a PNG or a JPEG as a one-page PDF for PDFium to draw
(owner, 2026-12-27: the barcode on the back of a license is read from a picture, in the
sandbox, with no image library).

The module decodes nothing: it reads header fields against limits and copies bytes. What is
held: each form of picture it accepts is drawn by PDFium as the picture it is; everything
else is refused by one of three codes; and the module imports nothing but the standard
library. Made-up pictures only.
"""

from __future__ import annotations

import ast
import struct
import zlib
from pathlib import Path
from types import ModuleType

import pypdfium2
import pytest

from assay_workers.sandbox import pictures
from tests.unit.test_make_test_files import script  # noqa: F401

WIDTH, HEIGHT = 40, 24


def picture_greys() -> bytes:
    """A small picture in greys with a dark square on a light ground and a ramp under it."""
    rows = bytearray()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if 4 <= x < 16 and 4 <= y < 12:
                rows.append(0)
            elif y >= 16:
                rows.append(x * 255 // (WIDTH - 1))
            else:
                rows.append(255)
    return bytes(rows)


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(
    samples: bytes, depth: int, colour: int, *, extra: bytes = b"", interlace: int = 0,
    width: int = WIDTH, height: int = HEIGHT, pieces: int = 1,
) -> bytes:  # fmt: skip
    """A PNG of rows that are already laid out for its colour type (no filter byte)."""
    stride = len(samples) // height if height else 0
    rows = b"".join(b"\x00" + samples[y * stride : (y + 1) * stride] for y in range(height))
    packed = zlib.compress(rows, 6)
    size = max(len(packed) // pieces, 1)
    data = b"".join(chunk(b"IDAT", packed[at : at + size]) for at in range(0, len(packed), size))
    head = struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlace)
    return pictures.PNG_SIGNATURE + chunk(b"IHDR", head) + extra + data + chunk(b"IEND", b"")


def drawn(pdf: bytes) -> tuple[int, int, bytes]:
    document = pypdfium2.PdfDocument(pdf)
    try:
        bitmap = document[0].render(scale=1, grayscale=True)
        try:
            width, height, stride = bitmap.width, bitmap.height, bitmap.stride
            raw = bytes(bitmap.buffer)
        finally:
            bitmap.close()
    finally:
        document.close()
    return width, height, b"".join(raw[y * stride : y * stride + width] for y in range(height))


def forms() -> dict[str, tuple[bytes, int]]:
    """Each accepted form of PNG of the same picture, and how far a drawn pixel may be from
    the picture's own (a palette and one bit a pixel have fewer greys)."""
    grey = picture_greys()
    two = bytes(1 if value > 127 else 0 for value in grey)
    bits = bytearray()
    for y in range(HEIGHT):
        row = two[y * WIDTH : (y + 1) * WIDTH]
        for at in range(0, WIDTH, 8):
            byte = 0
            for offset, value in enumerate(row[at : at + 8]):
                byte |= value << (7 - offset)
            bits.append(byte)
    palette = chunk(b"PLTE", bytes([0, 0, 0, 255, 255, 255]))
    return {
        "grey": (png(grey, 8, pictures.GREY), 1),
        "grey in three pieces": (png(grey, 8, pictures.GREY, pieces=3), 1),
        "rgb": (png(bytes(v for value in grey for v in (value,) * 3), 8, pictures.RGB), 1),
        "rgb with alpha": (
            png(bytes(v for value in grey for v in (value, value, value, 255)), 8, 6),
            1,
        ),
        "grey with alpha": (png(bytes(v for value in grey for v in (value, 255)), 8, 4), 1),
        "palette": (png(two, 8, pictures.PALETTE, extra=palette), 128),
        "one bit": (png(bytes(bits), 1, pictures.GREY), 128),
    }


@pytest.mark.parametrize("form", list(forms()))
def test_each_form_of_png_is_drawn_as_the_picture_it_is(form: str) -> None:
    data, slack = forms()[form]
    wrapped = pictures.wrapped(data)
    assert (wrapped.width, wrapped.height) == (WIDTH, HEIGHT)
    assert wrapped.pdf.startswith(b"%PDF-")
    width, height, pixels = drawn(wrapped.pdf)
    assert (width, height) == (WIDTH, HEIGHT)
    grey = picture_greys()
    assert max(abs(a - b) for a, b in zip(pixels, grey, strict=True)) <= slack
    # The dark square is dark and the ground light, whatever the form.
    assert pixels[8 * WIDTH + 10] < 40 and pixels[2 * WIDTH + 30] > 215


def test_a_jpeg_is_drawn_as_the_picture_it_is(script: ModuleType) -> None:  # noqa: F811
    grey = picture_greys()
    data = script.jpeg(grey, WIDTH, HEIGHT)
    assert data.startswith(pictures.JPEG_START) and data.endswith(b"\xff\xd9")
    wrapped = pictures.wrapped(data)
    assert (wrapped.width, wrapped.height) == (WIDTH, HEIGHT)
    assert b"/DCTDecode" in wrapped.pdf and data in wrapped.pdf
    width, height, pixels = drawn(wrapped.pdf)
    assert (width, height) == (WIDTH, HEIGHT)
    assert max(abs(a - b) for a, b in zip(pixels, grey, strict=True)) <= 24
    assert pixels[8 * WIDTH + 10] < 40 and pixels[2 * WIDTH + 30] > 215


def jpeg_header(marker: int, precision: int, height: int, width: int, components: int) -> bytes:
    frame = struct.pack(">BHHB", precision, height, width, components) + bytes(3 * components)
    return (
        pictures.JPEG_START
        + b"\xff\xe0"
        + struct.pack(">H", 4)
        + b"JF"
        + bytes([0xFF, marker])
        + struct.pack(">H", len(frame) + 2)
        + frame
    )


def test_a_jpegs_size_is_read_from_its_frame_header_whatever_its_kind() -> None:
    for marker in pictures.FRAME_MARKERS:
        for components, space in ((1, b"/DeviceGray"), (3, b"/DeviceRGB"), (4, b"/DeviceCMYK")):
            wrapped = pictures.wrapped(jpeg_header(marker, 8, 30, 50, components))
            assert (wrapped.width, wrapped.height) == (50, 30)
            assert space in wrapped.pdf
    # A fill byte before a marker is passed over.
    filled = jpeg_header(0xC0, 8, 30, 50, 1).replace(b"JF\xff\xc0", b"JF\xff\xff\xc0")
    assert pictures.wrapped(filled).width == 50


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", pictures.NOT_A_PICTURE),
        (b"%PDF-1.7", pictures.NOT_A_PICTURE),
        (b"GIF89a" + bytes(40), pictures.NOT_A_PICTURE),
        (b"II*\x00" + bytes(40), pictures.NOT_A_PICTURE),
        # A PNG with nothing after its signature, with a first chunk that is not its
        # header, with no rows, or cut inside a chunk.
        (pictures.PNG_SIGNATURE, pictures.PICTURE_NOT_READ),
        (pictures.PNG_SIGNATURE + chunk(b"IDAT", b"x"), pictures.PICTURE_NOT_READ),
        (
            pictures.PNG_SIGNATURE
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 0, 0, 0, 0))
            + chunk(b"IEND", b""),
            pictures.PICTURE_NOT_READ,
        ),
        (png(picture_greys(), 8, 0)[:60], pictures.PICTURE_NOT_READ),
        # Forms that are not read: interlaced, 16 bits a sample, an unknown colour type,
        # a palette picture with no palette or one that is not whole.
        (png(picture_greys(), 8, 0, interlace=1), pictures.PICTURE_NOT_READ),
        (png(picture_greys() * 2, 16, 0), pictures.PICTURE_NOT_READ),
        (png(picture_greys(), 8, 5), pictures.PICTURE_NOT_READ),
        (png(picture_greys(), 8, 3), pictures.PICTURE_NOT_READ),
        (png(picture_greys(), 8, 3, extra=chunk(b"PLTE", b"\x00\x00")), pictures.PICTURE_NOT_READ),
        # A size of nothing, and sizes over the limits.
        (png(b"", 8, 0, width=0, height=0), pictures.PICTURE_NOT_READ),
        (png(b"", 8, 0, width=pictures.MAX_SIDE + 1, height=1), pictures.PICTURE_TOO_LARGE),
        (png(b"", 8, 0, width=8000, height=8000), pictures.PICTURE_TOO_LARGE),
        # A JPEG with no frame header, with 12 bits a sample, with two components, cut
        # short, or too large.
        (pictures.JPEG_START, pictures.PICTURE_NOT_READ),
        (pictures.JPEG_START + b"\xff\xd9", pictures.PICTURE_NOT_READ),
        (jpeg_header(0xC0, 12, 30, 50, 1), pictures.PICTURE_NOT_READ),
        (jpeg_header(0xC0, 8, 30, 50, 2), pictures.PICTURE_NOT_READ),
        (jpeg_header(0xC0, 8, 30, 50, 1)[:-6], pictures.PICTURE_NOT_READ),
        (jpeg_header(0xC0, 8, 0, 50, 1), pictures.PICTURE_NOT_READ),
        (jpeg_header(0xC0, 8, 13000, 50, 1), pictures.PICTURE_TOO_LARGE),
        # A lossless or arithmetic-coded JPEG is not one of the three kinds.
        (jpeg_header(0xC3, 8, 30, 50, 1), pictures.PICTURE_NOT_READ),
    ],
)
def test_anything_else_is_refused_by_one_of_three_codes(data: bytes, code: str) -> None:
    with pytest.raises(pictures.NotRead) as refused:
        pictures.wrapped(data)
    assert refused.value.code == code
    assert code in (
        pictures.NOT_A_PICTURE,
        pictures.PICTURE_NOT_READ,
        pictures.PICTURE_TOO_LARGE,
    )


def test_a_file_of_many_empty_chunks_or_segments_is_given_up_on() -> None:
    """Bounded work on a hostile file: the number of chunks and segments looked at."""
    endless = pictures.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 0, 0, 0, 0))
    endless += chunk(b"tEXt", b"") * (pictures.MAX_CHUNKS + 5) + chunk(b"IDAT", b"x")
    with pytest.raises(pictures.NotRead) as refused:
        pictures.wrapped(endless)
    assert refused.value.code == pictures.PICTURE_NOT_READ
    segments = pictures.JPEG_START + (b"\xff\xe1\x00\x02" * (pictures.MAX_SEGMENTS + 5))
    segments += jpeg_header(0xC0, 8, 30, 50, 1)[2:]
    with pytest.raises(pictures.NotRead):
        pictures.wrapped(segments)


def test_the_module_imports_the_standard_library_only_and_decodes_nothing() -> None:
    source = Path(str(pictures.__file__)).read_text(encoding="utf-8")
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert imported == {"__future__", "dataclasses"}
    # No call that decompresses or decodes: PDFium does both, from the PDF this module writes.
    calls = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
    }
    assert not calls & {"decompress", "decompressobj", "decode", "open"}
