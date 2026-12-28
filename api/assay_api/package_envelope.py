"""A draft package's envelope as the documents the Envelope summary reads (owner,
2026-12-27).

**The Envelope summary states what the envelope says**, so of a package it reads the files
the person marked as the envelope, and nothing else: not the application, not the pay
stub, not an ID, not a file of another kind. Each envelope file is one document of the
summary, with its page texts and nothing more: no value, no form, no barcode.

- A package with no envelope file has nothing to summarise (`NoEnvelope`).
- A file has no name: where a stored document's file name stands is "Envelope" (a second
  is "Envelope 2"). Never sent to a model.

This module is the Envelope summary's. It imports nothing of Contract Analysis, and a test
holds it: the two share the reading of a package's text object (`package_text`) and no
text.
"""

from __future__ import annotations

import uuid

from assay_api import summary
from assay_api.package_text import ENVELOPE, files_of


class NoEnvelope(ValueError):
    """The package has no file of kind `envelope`: there is nothing to summarise."""


def envelope_docs(raw: bytes, package_id: uuid.UUID) -> list[summary.Doc]:
    """The package's envelope files as a summary's documents, numbered from 1 among
    themselves. Raises `package_text.NotAPackageText`, or `NoEnvelope`."""
    envelopes = [file for file in files_of(raw, package_id) if file.kind == ENVELOPE]
    if not envelopes:
        raise NoEnvelope
    return [
        summary.Doc(seq=seq, document_id=file.file_id, file_name=file.name, pages=file.pages)
        for seq, file in enumerate(envelopes, start=1)
    ]
