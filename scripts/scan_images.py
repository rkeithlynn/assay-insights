"""Scan the pinned base images and the project's built images for known vulnerabilities.

    uv run scripts/scan_images.py [--only-base]

Run by the scheduled advisories workflow (.github/workflows/advisories.yml) once a day, and by
hand when wanted. It never runs on a push, and it blocks nothing (owner, 2026-12-06): a
scheduled run that fails is the report.

- The scanner is Grype, run from its image pinned by digest (`SCANNER`), with its public
  vulnerability database. No credentials and no registry sign-in: every image is public.
- The images: the three pinned base images (`ci_base_images.images()`, read from the
  Dockerfiles) and each image the project builds (`image_packages.IMAGES`), built here for
  linux/amd64 from the working tree, saved to a file, scanned from that file and removed.
- What fails the run: a vulnerability of severity high or critical **for which a fixed
  version exists**, in any image. Everything else is listed, and does not fail it.
- Nothing here reaches AWS.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil

# Runs the Docker CLI with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def sibling(name: str) -> Any:
    """Another script of this folder, loaded as a module (scripts/ is not a package)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ci_base_images = sibling("ci_base_images")
image_packages = sibling("image_packages")

# Grype v0.122.1 (released 2026-11-18), the multi-platform index on GitHub's registry.
SCANNER = (
    "ghcr.io/anchore/grype@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c"
)
FAIL_ON = frozenset({"High", "Critical"})
SEVERITIES = ("Critical", "High", "Medium", "Low", "Negligible", "Unknown")

Run = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def docker(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """The Docker CLI with fixed arguments and no shell."""
    exe = shutil.which("docker")
    if exe is None:
        sys.exit("docker CLI not found on PATH")
    return subprocess.run(  # noqa: S603  # nosec B603
        [exe, *arguments], capture_output=True, text=True, check=False, timeout=3600
    )


def summary(report: dict[str, Any]) -> tuple[Counter[str], list[str]]:
    """Grype's JSON report: the count by severity, and each failing finding as one line
    (its ID, package, installed version and fixed versions)."""
    counts: Counter[str] = Counter()
    failing: list[str] = []
    for match in report.get("matches", []):
        vulnerability = match.get("vulnerability", {})
        severity = str(vulnerability.get("severity") or "Unknown")
        counts[severity if severity in SEVERITIES else "Unknown"] += 1
        fix = vulnerability.get("fix", {})
        fixed = [str(v) for v in fix.get("versions", [])] if fix.get("state") == "fixed" else []
        if severity in FAIL_ON and fixed:
            artifact = match.get("artifact", {})
            failing.append(
                f"{vulnerability.get('id')} {severity}: {artifact.get('name')} "
                f"{artifact.get('version')} (fixed in {', '.join(fixed)})"
            )
    return counts, sorted(set(failing))


def scan(archive: Path, run: Run = docker) -> dict[str, Any]:
    result = run(
        [
            "run",
            "--rm",
            "--network",
            "bridge",
            "-v",
            f"{archive.parent}:/scan:ro",
            SCANNER,
            f"docker-archive:/scan/{archive.name}",
            "-o",
            "json",
            "--quiet",
        ]
    )
    if result.returncode != 0:
        raise RuntimeError(f"the scanner failed on {archive.name}: {result.stderr.strip()[-500:]}")
    report: dict[str, Any] = json.loads(result.stdout)
    return report


def save(image: str, directory: Path, run: Run = docker) -> Path:
    archive = directory / (image.replace("/", "_").replace(":", "_").replace("@", "_") + ".tar")
    result = run(["save", "-o", str(archive), image])
    if result.returncode != 0:
        raise RuntimeError(f"could not save {image}: {result.stderr.strip()[-500:]}")
    return archive


def built(dockerfile: str, run: Run = docker) -> str:
    tag = "assay-scan/" + dockerfile.replace("/", "-").replace(".", "-").lower() + ":local"
    result = run(
        ["build", "--platform", "linux/amd64", "-f", str(ROOT / dockerfile), "-t", tag, str(ROOT)]
    )
    if result.returncode != 0:
        raise RuntimeError(f"could not build {dockerfile}: {result.stderr.strip()[-500:]}")
    return tag


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--only-base", action="store_true", help="scan the base images only")
    args = parser.parse_args(arguments)
    targets: list[tuple[str, str]] = [(name, name) for name in ci_base_images.images()]
    if not args.only_base:
        targets += [(dockerfile, "") for dockerfile in image_packages.IMAGES]
    failed = 0
    with tempfile.TemporaryDirectory() as work:
        for label, image in targets:
            tag = image or built(label)
            try:
                archive = save(tag, Path(work))
                counts, failing = summary(scan(archive))
                archive.unlink()
            finally:
                if not image:
                    docker(["rmi", "-f", tag])
            line = ", ".join(f"{n} {s.lower()}" for s in SEVERITIES if (n := counts[s]))
            print(f"{'FAIL' if failing else 'ok  '}  {label}: {line or 'no known vulnerability'}")
            for finding in failing:
                print(f"        {finding}")
            failed += bool(failing)
    if failed:
        print(f"\n{failed} image(s) have a high or critical vulnerability with a fix available.")
        return 1
    print("\nNo image has a high or critical vulnerability with a fix available.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
