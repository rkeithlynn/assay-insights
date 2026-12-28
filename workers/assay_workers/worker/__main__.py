"""The worker task's entry point: `python -m assay_workers.worker`.

Step Functions starts one task per document's attempt and passes `DOCUMENT_ID`, `ATTEMPT` and
`WORKER_TOKEN`. `WORKER_COMMAND=probe` runs the isolation probe instead
(`scripts/run_isolation.py`).

`WORKER_COMMAND=package` reads one draft package instead (temporary packages, slice 3): the
task is passed `PACKAGE_ID`, `WORKER_TOKEN` (the token of the package's grant) and
`PACKAGE_FILES` (the list of its files, by ID: `package_job`). It reads the files into the
package's text object, with the values of the files that are forms, and records the read.
A model is sent text only, never a file.

Exit status: 0 when the attempt's steps ran, whatever the document's outcome (the database
holds it); `EXIT_REFUSED` when no live grant matched; 1 for any other failure, which the
state machine turns into the document's `{step}_failed`.
"""

from __future__ import annotations

import ctypes
import dataclasses
import logging
import os
import sys
import uuid
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

from assay_workers.worker import logs
from assay_workers.worker.chunking import Sizes
from assay_workers.worker.context import (
    DATE_ORDERS,
    EmbedSettings,
    ExtractSettings,
    SignatureResult,
    TextSettings,
)
from assay_workers.worker.db import GrantRefused, Job

log = logging.getLogger("assay.worker")

EXIT_FAILED = 1
EXIT_REFUSED = 3
PR_SET_DUMPABLE = 4
DEFAULT_WORK_DIR = "/work"


def job_from_env(env: Mapping[str, str]) -> Job:
    return Job(
        document_id=uuid.UUID(env["DOCUMENT_ID"]),
        attempt=int(env["ATTEMPT"]),
        token=env["WORKER_TOKEN"],
    )


def text_settings(env: Mapping[str, str]) -> TextSettings:
    """Step 5's settings, from the task definition (stack config). There is no default: a
    task without them does not run."""
    return TextSettings(
        threshold=float(env["TEXT_QUALITY_THRESHOLD"]),
        max_pages=int(env["TEXT_MAX_PAGES"]),
        price_per_page=Decimal(env["TEXTRACT_PRICE_PER_PAGE"]),
    )


def extract_settings(env: Mapping[str, str]) -> ExtractSettings:
    """Steps 6 to 8's settings, from the task definition (stack config): the two confidence
    thresholds and the cost cap per attempt. There is no default: a task without them does
    not run."""
    return ExtractSettings(
        field_threshold=float(env["FIELD_CONFIDENCE_THRESHOLD"]),
        split_threshold=float(env["SPLIT_CONFIDENCE_THRESHOLD"]),
        cost_cap=Decimal(env["ATTEMPT_COST_CAP"]),
    )


def default_date_order(env: Mapping[str, str]) -> str | None:
    """How a date written in numbers alone is read when a value is stored (stack config
    `defaultDateOrder`; owner, 2026-11-30): `month_first` or `day_first`. This is the one
    setting a stack may leave out, by the owner's decision: with none, such a date is stored
    as the page writes it and flagged. No order is written in the worker's code."""
    order = env.get("DEFAULT_DATE_ORDER") or None
    if order is not None and order not in DATE_ORDERS:
        raise ValueError("DEFAULT_DATE_ORDER is not a date order")
    return order


def vector_dimensions(env: Mapping[str, str]) -> int:
    """The size of every tenant's vector index (stack config `vectorDimensions`), which an
    embedding is asked for in (stage 4a). There is no default: no size is written in the
    worker's code."""
    dimensions = int(env["VECTOR_DIMENSIONS"])
    if dimensions < 1:
        raise ValueError("VECTOR_DIMENSIONS is not a size")
    return dimensions


def embed_settings(env: Mapping[str, str]) -> EmbedSettings:
    """Step 10's settings, from the task definition (stack config; stage 4b): the three
    chunk sizes, the chunking's version, and the size of the vector indexes. There is no
    default: a task without them does not run, and no size is written in the worker's
    code."""
    return EmbedSettings(
        sizes=Sizes(
            target=int(env["CHUNK_TARGET_CHARS"]),
            most=int(env["CHUNK_MAX_CHARS"]),
            overlap=int(env["CHUNK_OVERLAP_CHARS"]),
            version=int(env["CHUNKING_VERSION"]),
        ),
        dimensions=vector_dimensions(env),
    )


def signature_check(path: Path) -> SignatureResult:
    """The signature check (owner, 2026-12-02): one sandbox child, which is the only process
    that ever loads `pyHanko`. This process gets two codes and a count back, and nothing else."""
    from assay_workers.sandbox import runner

    found = runner.signature(path)
    return SignatureResult(result=found.result, signatures=found.signatures, why=found.why)


def harden() -> None:
    """Not dumpable: no core dump, and no other user's process may read this one's memory
    or environment, whatever else changes. (The sandbox child is another user already.)"""
    if sys.platform.startswith("linux"):
        ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)


def run_job(env: Mapping[str, str]) -> int:
    from assay_tss.client import TssClient
    from assay_workers.runtime import S3Objects, S3Vectors, TenantStorage
    from assay_workers.sandbox import runner
    from assay_workers.worker import db
    from assay_workers.worker.embedding import Embedder
    from assay_workers.worker.model import BedrockModel
    from assay_workers.worker.ocr import TextractOcr
    from assay_workers.worker.run import Deps, Refused, error_name, run

    try:
        job = job_from_env(env)
    except KeyError, ValueError:
        log.error("the task was started without a document, attempt and token")
        return EXIT_FAILED
    fields = {"document_id": str(job.document_id), "attempt": job.attempt}
    try:
        settings = text_settings(env)
        extraction = dataclasses.replace(extract_settings(env), date_order=default_date_order(env))
        indexing = embed_settings(env)
    except KeyError, ValueError, ArithmeticError:
        log.error("the task was started without usable settings for its steps", extra=fields)
        return EXIT_FAILED
    tss = TssClient(env["TSS_ENDPOINT_URL"], region=env["AWS_REGION"])

    def storage() -> TenantStorage:
        ctx = tss.resolve_worker(job.document_id, job.attempt, job.token)
        # The vector index is written with the same credentials, and with nothing else.
        return TenantStorage(context=ctx, objects=S3Objects(ctx), vectors=S3Vectors(ctx))

    engine = db.aurora_engine(job)
    try:
        outcome = run(
            job,
            Deps(
                engine=engine,
                storage=storage,
                inspect=runner.inspect,
                work_dir=Path(env.get("WORK_DIR", DEFAULT_WORK_DIR)),
                # `runner.read_text` and `runner.render`: each call is one sandbox child.
                pages=runner,
                ocr=TextractOcr.for_region(env["AWS_REGION"]),
                text=settings,
                # Bedrock, with the task's own role, through the VPC's endpoint.
                models=BedrockModel.for_region(env["AWS_REGION"]),
                extract=extraction,
                # Step 10: the embedding model, with the task's own role, through the VPC's
                # endpoint; the vectors go through the document's storage, above.
                embedder=Embedder.for_region(env["AWS_REGION"]),
                embed=indexing,
                # The signature check, in a sandbox child (`pyHanko`, never in this process).
                signature=signature_check,
            ),
        )
    except GrantRefused, Refused:
        log.error("no live grant for this task; nothing done", extra=fields)
        return EXIT_REFUSED
    except Exception as exc:
        if isinstance(exc.__cause__, GrantRefused) or isinstance(exc.__context__, GrantRefused):
            log.error("no live grant for this task; nothing done", extra=fields)
            return EXIT_REFUSED
        # A name only (the type, or a service's error code): a message can quote what a
        # library was handed.
        log.error("worker failed", extra=fields | {"error_type": error_name(exc)})
        return EXIT_FAILED
    finally:
        engine.dispose()
    log.info("worker finished", extra=fields | {"outcome": outcome})
    return 0


def run_package(env: Mapping[str, str]) -> int:
    """Read one draft package (`WORKER_COMMAND=package`). Exit status: 0 when the read ran,
    whatever its outcome (the database holds it); `EXIT_REFUSED` when no live grant of a
    ready package matched; 1 for any other failure."""
    from assay_workers.worker import package_job

    try:
        job = package_job.job_from(env["PACKAGE_ID"], env["WORKER_TOKEN"], env["PACKAGE_FILES"])
    except KeyError, package_job.BadJob:
        log.error("the task was started without a package, a token and its list of files")
        return EXIT_FAILED
    fields = {"package_id": str(job.package_id)}
    try:
        settings = text_settings(env)
        extraction = extract_settings(env)
        date_order = default_date_order(env)
    except KeyError, ValueError, ArithmeticError:
        log.error("the task was started without usable settings for its read", extra=fields)
        return EXIT_FAILED
    try:
        endpoint, region = env["TSS_ENDPOINT_URL"], env["AWS_REGION"]
    except KeyError:
        log.error("the task was started without its storage endpoint", extra=fields)
        return EXIT_FAILED

    from assay_tss.client import TssClient
    from assay_workers.package_files import PackageFiles, S3PackageFiles
    from assay_workers.sandbox import runner
    from assay_workers.worker import db, package_extract, package_read
    from assay_workers.worker.model import BedrockModel
    from assay_workers.worker.ocr import TextractOcr
    from assay_workers.worker.run import error_name

    tss = TssClient(endpoint, region=region)

    def files() -> PackageFiles:
        # The reading session: issued for a ready package's live grant, and for nothing else.
        return S3PackageFiles(tss.resolve_package_worker(job.package_id, job.token))

    engine = db.aurora_package_engine(job)
    try:
        outcome = package_read.read(
            job,
            package_read.PackageDeps(
                engine=engine,
                files=files,
                # Each of these is one sandbox child; this process opens no file.
                inspect=runner.inspect,
                barcode=runner.barcode,
                pages=runner,
                ocr=TextractOcr.for_region(region),
                text=settings,
                cost_cap=extraction.cost_cap,
                work_dir=Path(env.get("WORK_DIR", DEFAULT_WORK_DIR)),
                # The values of the files that are forms: Bedrock, with the task's own
                # role, through the VPC's endpoint. It is handed page texts, never a file.
                values=package_extract.values_for(
                    engine,
                    BedrockModel.for_region(region),
                    date_order=date_order,
                    threshold=extraction.field_threshold,
                ),
                # The forms inside the envelope: the same client, page texts only.
                envelope=package_extract.envelope_for(
                    engine,
                    BedrockModel.for_region(region),
                    date_order=date_order,
                    threshold=extraction.field_threshold,
                    split_threshold=extraction.split_threshold,
                ),
            ),
        )
    except GrantRefused, package_read.NotBound:
        log.error("no live grant for this task; nothing done", extra=fields)
        return EXIT_REFUSED
    except Exception as exc:
        if isinstance(exc.__cause__, GrantRefused) or isinstance(exc.__context__, GrantRefused):
            log.error("no live grant for this task; nothing done", extra=fields)
            return EXIT_REFUSED
        package_read.record_failure(engine, job)
        # A name only: a message can quote what a library was handed.
        log.error("package read failed", extra=fields | {"error_type": error_name(exc)})
        return EXIT_FAILED
    finally:
        engine.dispose()
    log.info("package read finished", extra=fields | {"outcome": outcome})
    return 0


def run_probe(env: Mapping[str, str]) -> int:
    """The isolation probe (`WORKER_COMMAND=probe`). Its one Textract call is billed like any
    other, so it is recorded at the price the text step uses: the task definition's, from
    stack config. A probe without that price does not run; nor does one that is not told the
    size of the vector indexes its embedding is for."""
    from assay_workers.worker import probe

    try:
        settings = text_settings(env)
        dimensions = vector_dimensions(env)
    except KeyError, ValueError, ArithmeticError:
        log.error("the probe was started without usable settings for its checks")
        return EXIT_FAILED
    return probe.main(env, price_per_page=settings.price_per_page, dimensions=dimensions)


def main(env: Mapping[str, str] | None = None) -> int:
    logs.configure()
    harden()
    values = dict(os.environ if env is None else env)
    # The token stays in this process's memory only; nothing started later inherits it.
    os.environ.pop("WORKER_TOKEN", None)
    if values.get("WORKER_COMMAND") == "probe":
        return run_probe(values)
    if values.get("WORKER_COMMAND") == "package":
        return run_package(values)
    return run_job(values)


if __name__ == "__main__":
    sys.exit(main())
