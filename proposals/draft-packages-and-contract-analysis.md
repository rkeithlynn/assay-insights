# Draft packages and Contract Analysis

The design, written as the work goes (owner, 2026-12-27). It is extended with each head.
`proposals/envelope-summary.md` is the Envelope summary's own design;
`proposals/contract-analysis.md` is Contract Analysis as first built;
`proposals/contract-analysis-upload-path.md` is the upload path's plan of 2026-12-26, which
part 5 below changes in four ways.

State on 2026-12-27: parts 2 and 3 are built (Heads 32 and 34), neither deployed. Parts 4 to
7 are a plan.

## 1. What the owner decided (2026-12-27)

- Contract Analysis and the Envelope summary are used **before signing**, on a draft or
  unsigned copy of a loan package: one group of files that belong together (commonly an
  application, a pay stub as a PDF or a photo, and a photo ID front and back). A package is
  often checked several times as it is corrected.
- **Nothing uploaded for either feature is ever kept as a document**: not in the archive
  bucket, not in Ingestion history, not in Ask.
- The same engine will later serve a real-time API: the portal and that API share it.
- **Contract Analysis is internal.** It says where a package disagrees, raises a concern or
  is incomplete. No signer ever sees it. **The Envelope summary is external.** The two never
  share text, and "summary" means the Envelope summary and nothing else.
- Retention is the tenant admin's, on Settings, inside limits the database holds for every
  role (part 6).
- The order of work: the page without "Add files", with an overview (part 2); the Envelope
  summary on stored documents; a group checked against an envelope type (part 3); temporary
  packages (part 5); the name across a package (part 7); then both pages take a package in
  place of stored documents.

## 2. The page until packages exist (Head 32, as built)

- **"Add files" is off the page**: it kept a file as a document. The table of ready
  documents stays until a temporary package replaces it.
- **An overview written by code stands above the findings**: what each document holds, and
  for each thing code compares across the documents (the applicant's name, the employer, the
  date of birth, the stated income against a pay stub's pay, the audit trail's signer against
  the applicant) which documents gave a value and one of three words: agree, differ, not
  compared. Fixed codes and document numbers, stored with the commentary. Never called a
  summary.
- Tenant admins see the model of each earlier analysis.

## 3. A group checked against an envelope type (Head 34, as built)

**What it is.** The person running an analysis may choose one of the tenant's active
envelope types. Code then says, of the chosen documents:

| Of | The two words | When |
| --- | --- | --- |
| Each form of the type | present, not found | A built-in form is present when a chosen document has a part of that fixed type. One of the tenant's own forms is present when a general form's stored title holds every word of the form's title or of one of its title hints |
| Each required field of the type's own forms | filled, not filled | A value was stored for a chosen document under a name or label that holds every word of the field's name: the rule the pipeline's last step uses for a missing required field |

- Only a form the type marks as expected counts as missing. Only required fields are
  listed: every field is optional unless the tenant marked it.
- The block names the type by its code, its title and the version it was checked against,
  and says how the check is made.
- **By code alone.** No model is asked, and the model's request is byte for byte what it is
  without a type (tested). A title, a hint and a name are matched as whole words, never as a
  pattern.

| Where | What |
| --- | --- |
| `schemas/assay_schemas/analysis.py` | `TypeCheck`, `CheckedForm`, `CheckedField`: the record, its two pairs of words |
| `api/assay_api/typecheck.py` | The check. Pure code |
| `api/assay_api/routes/analyses.py` | `envelope_type_id` on `POST /analyses`; the type read as the caller; the stored names read; `type_check` on an analysis's answer |
| `portal/src/pages/ContractAnalysis.tsx`, `analysisText.ts` | The optional choice; the block between the overview and the findings |

**Where it is kept.** With the commentary in the tenant's bucket, whole: the type's titles
and field names are the tenant's own wording. **No database row holds any of it.** The audit
row of the analysis gains the type's ID, its version and two counts (expected forms not
found, required fields not filled) when a type was chosen, and is what it was when none was.

**Refusals, before anything is read or asked:** a type that is not the caller's tenant's
(404 `envelope_type_not_found`), a retired one (409 `envelope_type_retired`).

**No migration, no grant, no permission, no billed call, and no word sent to a model
changed.** `CHECK_VERSION` stays 2: no finding's check changed. The type check has a version
of its own (`TYPE_CHECK_VERSION`, 1).

### Decisions I made (Head 34)

1. **The result is a block of its own, not findings.** A finding names a document, a page
   and quoted words; a form that is not there has none. So nothing was added to the finding
   codes, and the findings table is untouched.
2. **No database column.** The record is in the commentary; the audit row has an ID, a
   version and two counts. "Earlier analyses" therefore does not say which analyses were
   checked against a type until one is opened.
3. **One of the tenant's own forms is told by a stored form title and nothing else**: not
   by a file name (the pane's suggestion also reads the file name), and not by reading page
   text for a title, which is recognition (slice 5 of envelope types, which waits for live
   documents).
4. **A required field is looked for among every value stored for the group**, whichever
   form it was read from: nothing stored says which of the tenant's forms a value belongs
   to (envelope types slice 2 is not built). The pipeline's own rule does the same.
5. **Filled means a value was stored**, grounded or not, masked or not: the pipeline's rule.
   The block says it does not say that a value is right.
6. **A tenant user may choose a type**: they run analyses, and already read the tenant's
   envelope types.
7. **A retired type is refused**, as everywhere else.
8. **When the tenant has no active type, or the list cannot be read, the choice is not
   shown** and the analysis runs as before.
9. The no-finding sentence is unchanged. The block stands above the findings, so a form
   that was not found is read before "No conflict or concern was found".

### Known limits (Head 34)

- A tenant's form whose document prints no title the pipeline stored reads "not found".
- A required field can read "filled" from a value of another form whose label holds the
  same words ("Borrower" is filled by a stored "Co-Borrower").
- Built-in forms have no field list of the tenant's: only a tenant's own form has required
  fields.
- An analysis of documents that were given another envelope type is checked against the
  type chosen for the analysis all the same.
- With temporary packages (part 5) the check reads values extracted from the uploaded
  files, and each file's kind as its person chose it.

## 4. Two outputs, never mixed

Held by tests today: the summary engine imports nothing of Contract Analysis
(`tests/unit/test_summary_engine.py`); neither page shows the other's words
(`portal/src/pages/summaryText.test.ts`); the type check asks no model and reads nothing of
the summary (`tests/unit/test_analysis_typecheck.py`). The plain helpers both use (masking a
sensitive number, reading a document's text, the quote check) hold no sentence a person is
shown.

## 5. Temporary packages: the upload path's plan, changed in four ways

`proposals/contract-analysis-upload-path.md` stands but for these (owner, 2026-12-27):

| # | The plan of 2026-12-26 | Now |
| --- | --- | --- |
| 1 | An uploaded file is deleted once it is read | **Kept for the tenant's period** (part 6): photo IDs one day by default, up to 30; a package's other files follow that period |
| 2 | PDFs only | **JPEG and PNG beside PDF** |
| 3 | No kind for a file | **Each file's kind is chosen by its person from a short list**, and checked by code where it can be |
| 4 | Way A: the model alone reads uploaded files | **Values are extracted from uploaded files**, so that code's checks are code's |

**The package.** `packages` (one row a package: its tenant, who made it, when, its state),
`package_files` (one row a file: an opaque ID, its kind, its media type, its size and
SHA-256, its scan verdict, when it was removed). **No file name is stored or sent**: the
browser keeps the names for its own session, as planned.

**The kinds a person chooses from** (proposed): loan application, pay stub, photo ID
(front), photo ID (back), other. What code can check: a PDF is a PDF and an image an image
(the first bytes, in the sandbox); a photo ID's back holds a PDF417 barcode or it does not
(part 7); a photo ID is an image or a one-page PDF.

**The cases bucket's layout, changed for the periods:**

```
uploads/{package_id}/{file_id}     an uploaded file            the tenant's photo ID period
text/{package_id}.json             the text and values read    the same period
commentary/{analysis_id}.json      a commentary on a draft     the tenant's commentary period
summary/{summary_id}.json          an Envelope summary's words the tenant's summary period
```

- **The lifecycle rules are the backstop at each rule's longest limit, never the proof**:
  31 days for `uploads/` and `text/`, 400 days for `commentary/` and `summary/`. A tenant's
  own, shorter period is kept by the sweeper and the retention job, which delete on time
  and record each removal with counts and IDs.

**The slices, as they stand now.**

| Slice | Builds | In AWS |
| --- | --- | --- |
| 1 | The cases bucket for each tenant, with nothing using it: the tenant program, the names, the tenant role's fourth session tag, the provisioning role's and the scan role's statements, the isolation checks | **A tenant's stack changes** (`update_tenants.py` for all six). The owner wakes on it early |
| 2 | Packages: registering files with a kind, upload links for PDF, JPEG and PNG, the verdicts, removal on a threat, removal at the tenant's period with its proof. No portal change | Scanned objects only |
| 3 | Reading a released package in the worker: text (Textract for a photo and for a page that needs it), values extracted with the pipeline's own tools, each file's kind checked | Textract pages; model calls for extraction |
| 4 | Both pages take a package; commentaries and summaries' words go to the cases bucket; the retention settings for commentary and photo IDs; the table of stored documents goes | The analysis's and the summary's calls |
| 5 | The retention job and its proof | Nothing billed |

Each slice's widenings are listed with its head, as the plan has them.

**Slice 1 as built (Head 35, 2026-12-27).** The record is CLAUDE.md, "Head 35". Where it
differs from part 4 of the upload path's plan:

- Four prefixes and four lifecycle rules (31, 31, 400 and 400 days), where the plan had
  three with one day on `uploads/`: files are now kept for the tenant's period, and the
  Envelope summary's words get a prefix of their own.
- No fixture object: nothing can write to a cases bucket until slice 2 gives a session an
  access kind for it. So nothing was scanned.
- The bucket's settings as deployed are read by the provisioning role's probe, which is
  also the one check that shows a cases bucket exists.
- The fourth session tag is optional in the trust policy, so the storage service of before
  is admitted while an update is under way.
- The storage service logs how full STS says a session's packed policy is.
- `update_tenants.py` checks the cases bucket's plan after an update.
- The way back for the trust policy is written in the head's record, as the owner asked.

**What slice 2 starts from.** No access kind for the cases bucket, no scan routing for it
(the scan rule matches `<prefix>-t-` buckets), no database table, no key builder but
`cases_upload_key`. Its first decisions: the access kinds (an upload kind that may PUT
under `uploads/{package}/`, a case-reading kind, a removal kind), who routes a cases
bucket's scan results, and the `packages` and `package_files` tables.

## 6. Retention

| What | Default | Limits | Built |
| --- | --- | --- | --- |
| The Envelope summary | 13 months (396 days) | 1 day to 13 months | The setting and its limits: Head 33. Removal: with slice 5 |
| Commentary on drafts | 13 months | 1 day to 13 months | With slice 4 |
| Photo IDs | 1 day | Up to 30 days | With slice 2 |
| A package's other uploaded files | The photo ID period | The photo ID period | With slice 2 |

The database holds each rule and its limits for every role (a check on the table). Before a
shorter period is saved, the page says what it will remove; a change writes an audit row.
Commentaries already in the archive bucket stay as they are: nothing there can be deleted.

## 7. The name across a package (a plan)

The applicant's name on the application, on the pay stub, on the front of the ID, and in
the PDF417 barcode on the back of a driver's license. The barcode is decoded in the sandbox
child, from the picture, and its fields are data like every extracted value. **No face is
located, cropped, measured or compared; no image goes to a Claude model.** A barcode or
image library must be two weeks old; the first head that changes the lock puts in
`exclude-newer`. If no acceptable library exists, this part stops and the owner is told.

## 8. Questions for the owner

1. The kinds a person chooses from (part 5): is the list right, and is "other" allowed?
2. Should a form that was not found also be listed among the findings' counts, or is the
   block of its own (part 3, decision 1) what was meant?
3. "Earlier analyses" does not say which type an analysis was checked against (part 3,
   decision 2). A column would need a migration: wanted?
