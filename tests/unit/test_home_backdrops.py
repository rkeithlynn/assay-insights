"""The two home-page backdrops (owner, 2026-12-01): original SVG, served by the portal itself.

The owner's requirements, each held here on the files or on the portal's source:

- original artwork drawn as SVG, in the portal's own colours; no text and no image inside;
- nothing loaded from elsewhere, no script, no link, no style sheet, no animation;
- small;
- the two portals' drawings are different;
- home pages only: the tenant portal's Home, and Tenants, where the admin portal's roles land;
- decorative: hidden from assistive technology;
- no change to the content security policy, which already allows the portal's own images.

How they look, and that they are never behind the page's content, is a rendered check
(`portal/e2e/home.e2e.ts`).
"""

from __future__ import annotations

import gzip
import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
PORTAL = ROOT / "portal" / "src"
FILES = ("home-backdrop-tenant.svg", "home-backdrop-admin.svg")
SVG = "{http://www.w3.org/2000/svg}"
# What a drawing is made of, and nothing else.
ELEMENTS = {"svg", "defs", "linearGradient", "stop", "mask", "rect", "g", "path", "circle"}
# The portal's colours (portal/src/theme.ts), and the black and greys of the fading masks.
COLOURS = {"#14213D", "#F2B632", "#B07D12"}
MASK_GREYS = {"#000", "#555", "#777", "#fff"}
MAX_BYTES = 4096
MAX_GZIP_BYTES = 1200


def script() -> ModuleType:
    name = "make_home_backdrops_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, ROOT / "scripts" / "make_home_backdrops.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def text_of(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", FILES)
def test_a_backdrop_is_plain_original_svg_with_no_text_image_link_script_or_animation(
    name: str,
) -> None:
    text = text_of(name)
    root = ET.fromstring(text)  # noqa: S314  (the repository's own file)
    assert root.tag == f"{SVG}svg" and root.get("viewBox") == "0 0 1200 460"
    found = {element.tag.removeprefix(SVG) for element in root.iter()}
    assert found <= ELEMENTS, found - ELEMENTS
    # No text, and nothing that could carry any.
    assert all(not (element.text or "").strip() for element in root.iter())
    assert all(not (element.tail or "").strip() for element in root.iter())
    lowered = text.lower()
    for forbidden in (
        "<text", "<tspan", "<title", "<desc", "<image", "<use", "<a ", "<script", "<style",
        "<foreignobject", "<animate", "<set ", "href", "http://", "https://", "data:",
        "javascript:", "@import", "font", "onload", "onclick",
    ):  # fmt: skip
        # The one address a standalone SVG must carry is its own namespace.
        assert forbidden not in lowered.replace('xmlns="http://www.w3.org/2000/svg"', ""), forbidden
    # Every reference is to something inside the file itself.
    assert set(re.findall(r"url\(([^)]*)\)", text)) <= {"#a", "#d", "#m", "#n"}


@pytest.mark.parametrize("name", FILES)
def test_a_backdrop_uses_the_portals_own_colours(name: str) -> None:
    used = set(re.findall(r"#[0-9A-Fa-f]{3,6}\b", text_of(name))) - {"#a", "#d", "#m", "#n"}
    assert used <= COLOURS | MASK_GREYS, used - COLOURS - MASK_GREYS
    theme = (PORTAL / "theme.ts").read_text(encoding="utf-8")
    for colour in COLOURS:
        assert f'"{colour}"' in theme


def test_the_two_portals_are_told_apart_by_colour_and_by_shape() -> None:
    tenant, admin = (text_of(name) for name in FILES)
    assert tenant != admin
    # The tenant portal's is navy, with gold accents; the admin portal's bronze and gold,
    # with navy accents.
    assert tenant.count("#14213D") > tenant.count("#B07D12") == 0
    assert admin.count("#B07D12") >= 2 and "#F2B632" in tenant and "#F2B632" in admin
    # Lines rising across the page, and arcs sweeping out from a corner.
    assert "C" in tenant and "A" not in re.sub(r"[a-z=\"#]+", "", tenant)
    assert re.search(r"A\d+ \d+ 0 0 1 ", admin) is not None


@pytest.mark.parametrize("name", FILES)
def test_a_backdrop_adds_little_to_the_page(name: str) -> None:
    raw = (ASSETS / name).read_bytes().replace(b"\r\n", b"\n")
    assert len(raw) <= MAX_BYTES, len(raw)
    assert len(gzip.compress(raw)) <= MAX_GZIP_BYTES


@pytest.mark.parametrize("name", FILES)
def test_a_backdrop_fades_out_at_its_top_and_its_edges(name: str) -> None:
    """Two masks, one across and one down: the top of a drawing, which is nearest the page's
    content, is never at full strength, and neither is any edge."""
    root = ET.fromstring(text_of(name))  # noqa: S314
    gradients = {g.get("id"): g for g in root.iter(f"{SVG}linearGradient")}
    assert set(gradients) == {"a", "d"}
    for gradient in gradients.values():
        stops = [(float(s.get("offset", "0")), s.get("stop-color")) for s in gradient]
        assert stops == sorted(stops, key=lambda stop: stop[0])
        # Black in a mask is "not drawn": both ends of both fades.
        assert stops[0][1] == "#000" and stops[-1][1] == "#000"
    down = [(float(s.get("offset", "0")), s.get("stop-color")) for s in gradients["d"]]
    full = min(offset for offset, colour in down if colour == "#fff")
    # Full strength begins well below the top: lower still for the admin portal's drawing,
    # whose arcs and points reach the top of its box (owner, 2026-12-02).
    assert full >= (0.5 if "admin" in name else 0.3)
    # Everything drawn is inside both masks.
    [outer] = [child for child in root if child.tag == f"{SVG}g"]
    assert outer.get("mask") == "url(#m)"
    [inner] = list(outer)
    assert inner.tag == f"{SVG}g" and inner.get("mask") == "url(#n)"


def test_the_files_are_what_the_script_draws() -> None:
    """Whoever changes a drawing changes the script and runs it: the files are never edited
    by hand."""
    drawings = script().DRAWINGS
    assert set(drawings) == set(FILES)
    for name, draw in drawings.items():
        assert draw() == text_of(name), name
        # Deterministic: drawn twice, the same.
        assert draw() == draw()


def test_only_the_two_home_pages_have_a_backdrop_and_it_is_hidden_from_assistive_technology() -> (
    None
):
    app = (PORTAL / "App.tsx").read_text(encoding="utf-8")
    assert app.count("<Backdrop ") == 2
    assert re.search(r'path="/"\s+element=\{\s*<Backdrop kind="tenant">\s*<Home />', app)
    assert re.search(r'path="/tenants"\s+element=\{\s*<Backdrop kind="admin">\s*<Tenants />', app)
    # Used nowhere else in the portal.
    users = [
        path.relative_to(PORTAL).as_posix()
        for path in PORTAL.rglob("*.tsx")
        if "Backdrop" in path.read_text(encoding="utf-8") and ".test." not in path.name
    ]
    assert sorted(users) == ["App.tsx", "components/Backdrop.tsx"]
    component = (PORTAL / "components" / "Backdrop.tsx").read_text(encoding="utf-8")
    assert 'aria-hidden="true"' in component
    assert "<img" not in component and "<svg" not in component


def test_the_drawings_are_the_portals_own_files_and_nothing_animates() -> None:
    css = (PORTAL / "components" / "backdrop.css").read_text(encoding="utf-8")
    assert re.findall(r'url\("([^"]+)"\)', css) == [
        "../../../assets/home-backdrop-tenant.svg",
        "../../../assets/home-backdrop-admin.svg",
    ]
    for forbidden in ("http", "//", "animation", "transition", "@keyframes", "@import"):
        assert forbidden not in css.replace("/*", "").replace("*/", ""), forbidden


def test_the_content_security_policy_is_as_it_was_and_already_allows_them() -> None:
    """A bundled drawing is served from the portal's own origin or inlined as a data: URL.
    Both were in `img-src` before the backdrops existed; nothing was added for them."""
    from assay_infra import edge

    source = Path(edge.__file__).read_text(encoding="utf-8")
    assert '"img-src": ["\'self\'", "data:"],' in source
    assert "backdrop" not in source
