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
| 2 | Packages: registering files with a kind, upload links for PDF, JPEG and PNG, the verdicts, removal on a threat, removal at the tenant's period with its proof. The portal: the file period on Settings, and no page yet. **Built: Head 36** | Scanned objects only |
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

**Slice 2 as built (Head 36, 2026-12-27; migration `0037`).** The record is CLAUDE.md,
"Head 36". In short:

- **A package is made in one request, with all its files** (`POST /packages`, tenant
  admins): 1 to 12 files, each a kind, a media type, a size and a SHA-256. No name. The
  answer has one upload link a file, into the cases bucket, good for 15 minutes; the browser
  matches its files to the links by their SHA-256, so the same content twice in one package
  is refused.
- **The kinds** (the person's choice): `envelope`, `application`, `paystub`, `id_front`,
  `id_back`, `other`. What code checks in this slice: an envelope is a PDF and a package
  has at most one; every other kind is a PDF, a JPEG or a PNG; a PDF is at most 100 MB and
  an image 10 MB. **The first bytes are not looked at yet**: nothing reads a file in this
  slice. That check belongs to slice 3, in the sandbox.
- **States.** A package: `uploading`, then `ready` (every file scanned clean), or `refused`
  (`threat_found`, `not_scanned`, `no_verdict`), `withdrawn` or `expired`
  (`period_over`). A file: `registered`, `clean`, `infected`, `unscanned`, `no_verdict`.
- **Verdicts** are recorded by a function of its own with a role of its own (`cases`), which
  EventBridge invokes for scan results about `<prefix>-c-` buckets only. It reads no
  object. A threat or a file that could not be scanned refuses the whole package and
  removes every file of it at once; a threat also writes a `security` audit row and sends
  a security notice. There is no quarantine copy.
- **Removal and its proof.** With a session bound to that one package (`case_remove`):
  every object under `uploads/{package}/` is deleted, then the prefix is listed. Each file's
  `removed_at` is set when S3 accepted the removal. **The proof (`emptied_at`, and each
  file's `seen_gone_at`) is recorded only when the listing was empty and the package's
  upload links have ended**, which the database also holds. Until then the sweeper comes
  back every five minutes.
- **The period.** One rule, `tenants.package_file_retention_days`: 1 day unless a tenant
  admin chooses otherwise, 0 to 30. 0 means removed once read; nothing reads a file yet, so
  by the clock it is a day. A package records the period it was made under, and its files
  are kept for the shorter of that and the tenant's period of today: a shorter period
  reaches packages already uploaded at the next sweep, and a longer one never extends
  them. Settings says what a shorter period removes before it is saved.
- **Two kinds of storage session, each bound to one package**: `case_upload` (put under
  the package's prefix: the API, for the links) and `case_remove` (delete there, and list
  exactly that prefix: the cases function and the sweeper). Neither reads an object.
- **No page makes a package yet** (item 6 of the order of work). `scripts/package_check.py`
  makes one through the portal's own API, as `ingest_check.py` does for a batch.

**What slice 3 starts from.** Nothing can read an uploaded file: no session has a read of
the cases bucket. Its first decisions: a reading session for a `ready` package only (the
storage service must then look the package up, which needs a lookup function for its
role), the worker reading each file in the sandbox (the first bytes against the media
type; Textract for a photo), where the text and values go (`text/{package}.json`), the
check of each file's kind, and "removed once read" for a period of 0.

**Slice 3, part 1, as built (Head 39, 2026-12-27; migration `0038`): who may read.** The
record is CLAUDE.md, "Head 39". In short:

- **A package grant** (`package_grants`, in the form of a document's attempt grant): a
  random token of which the hash is stored, an expiry, one of the tenant's worker slots.
  The tenant's role may end one and never extend one.
- **`case_read`**, the one session that reads a cases bucket: read under
  `uploads/{package}/`, read and write `text/{package}.json`, the tenant's key, nothing
  else. Issued on the worker's existing route, to the worker task alone, against a live
  grant **of a package that is `ready`**. So no reading session exists for a package
  whose files have not all scanned clean, and one made while it was ready stops answering
  when it is refused, withdrawn or expired.
- **No new route, no caller's list changed, no IAM change.**
- **By the package's prefix, not by each file's key**: twelve keys do not fit a session
  policy. A ready package's prefix holds clean files only.
- **Nothing makes a grant yet.** What is below as items 3 to 7 is part 2.

**The envelope's forms, and the check against an envelope type, as built (Head 54,
2026-12-28).** The worker splits a package's envelope and reads each form with the pipeline's
own requests; the package's text object holds the forms; Contract Analysis then checks the
envelope against one of the tenant's types as it does a stored document. A file beside the
envelope does not count as one of the type's forms. An envelope that was not told apart is
refused the check by name.

**The positive control of a package's read, as built (Head 53, 2026-12-28).** Two ready
fixture packages a run in one test tenant: the worker reads the first and is refused the
second, and the text it writes is read back with the API's kind of session.

**The isolation checks on a package's rows, as built (Head 52, 2026-12-28).** One ended
package a test tenant, seeded once. A ready fixture package, and with it the positive control
of the session that reads what was read, is still to build.

**The table goes, as built (Head 51, 2026-12-28).** Neither page lists stored documents. One
stored document can be analysed from its pane. Several together, and a package against an
envelope type, have no way in the portal. The record is CLAUDE.md, "Head 51".

**The portal, as built (Head 50, 2026-12-28; no migration).** One block for both pages adds a
package's files, says what each is, and chooses a package that has been read. Settings has
the commentary's period. The record is CLAUDE.md, "Head 50".

**Removal at the tenant's period, as built (Head 49, 2026-12-28; migration `0044`).** The
sweeper removes a draft's commentary and Envelope summary past the tenant's own period, sees
each gone and records it (`record_removals`). The rows stay. The record is CLAUDE.md, "Head
49".

**The Envelope summary of a package, as built (Head 48, 2026-12-28; migration `0043`).**
`POST /summaries` takes `package_id` in place of `document_id` and reads the package's
envelope files alone. Its words are kept at `summary/{package}/{summary}.json` in the cases
bucket. No page uses it yet. The record is CLAUDE.md, "Head 48"; the design is
`proposals/envelope-summary.md`, section 5a.

**Contract Analysis on a package, as built (Head 47, 2026-12-28; migration `0042`).** The
API takes `package_id` in place of `document_ids`; the commentary goes to
`commentary/{package}/{analysis}.json` in the cases bucket. No page uses it yet. The record
is CLAUDE.md, "Head 47".

**The API's three sessions, as built (Head 46, 2026-12-28; migration `0041`).** What was
read from a ready package, its commentaries and its Envelope summaries, each a storage
session of its own bound to that one package. No route uses one yet. The record is
CLAUDE.md, "Head 46".

**The name across a package, as built (Head 45, 2026-12-28).** `package_docs` turns a
package's text object into the documents Contract Analysis reads, and the name a license's
barcode gives is compared with the application's, the pay stub's and the front's, in code.
`package_envelope` gives the Envelope summary the envelope files alone. No route uses either
yet. The record is CLAUDE.md, "Head 45".

**Slice 3, part 2d, as built (Head 44, 2026-12-27): what starts a read.** The sweeper
finds a ready package with no record of a read (`workers/assay_workers/package_reads.py`;
migration `0040` for the lookup) and sends one job; the starter starts one execution of a
state machine of its own; its claim step makes the grant and hands the task the token and
the list of files by ID; the task of Heads 42 and 43 reads the package; the release step
ends the grant. Three starts with no record end as `read_failed`. Up to five minutes pass
before a read starts: the function that records verdicts sends nothing (an option for the
owner). A fixture package and the probe's positive control are the next part. The record is
CLAUDE.md, "Head 44".

**Slice 3, part 2c, as built (Head 43, 2026-12-27): values from the files that are forms.**
The files of kind `application`, `paystub` and `id_front` are read for their values by the
extract step's own request (`worker/package_extract.py`, handed to the read by the task's
entry point), from text only. The values go into the package's text object, a sensitive one
as its last four characters, with no quote; no database table holds them. Code's checks on
a draft package then read what they read on a stored document. **Nothing starts the task
yet.** The record is CLAUDE.md, "Head 43".

**Slice 3, part 2b, as built (Head 42, 2026-12-27): the read itself.** The worker task,
started with `WORKER_COMMAND=package`, reads one ready package's files into
`text/{package}.json` and records the read (`worker/package_read.py`, whose docstring is the
authority). It is handed its files by ID and looks none up; each file is checked against its
registration before anything opens it; a PDF is read as a document's is; a picture's own
bytes go to Textract; the back of an ID is looked at for a barcode in a sandbox child. It
asks no model. **Nothing starts it yet**: the claim step that hands it its files, and the
state machine, are the next parts. The record is CLAUDE.md, "Head 42".

**What was read is removed with its package, as built (Head 41, 2026-12-27).** The text
object of item 5 below is outside the prefix slice 2's removal session reaches. A session of
its own, `case_text_remove` (one key; a listing for exactly that key), removes it at the
same moments, asked for by the same two callers; a package is emptied only when both are
seen gone. The record is CLAUDE.md, "Head 41".

**Slice 3, part 2a, as built (Head 40, 2026-12-27; migration `0039`): what the reading
task may do in the database.** The record is CLAUDE.md, "Head 40". In short:

- **The worker's session bound to one ready package** (`pipeline.bind_package_worker`,
  `bound_package_tenant`, `bound_package`), checked again on every use with the package's
  state. Bound to a document or to a package, never to both.
- **The tenant's model and page limit for a package's session**: the two lookups gain a
  branch; the worker's usage policy is not touched.
- **`ai_usage.package_id`**: a package's calls are the ingest job's and name no document.
- **`package_reads`**: the record of a read, as a fixed word, a code and seven counts.
- **Nothing binds a package yet.** Items 3 to 7 below are part 2b.

**Slice 3, as planned (items 1 and 2 are built, above, and the database half of the rest;
each widening is listed again with its head).**

1. **Who reads: the worker task, and nothing else.** A PDF or a picture is opened only in
   its sandbox child. A package's read is a task run of its own, given a package ID and a
   token, as a document's is given a document ID and a token.
2. **A package grant** (`package_grants`, in the form of `worker_grants`): one live grant a
   package, a random token of which the hash is stored, an expiry. It counts toward the
   tenant's worker slots. The storage service issues a **`case_read`** session only against
   a live grant of a package that is `ready`: read under `uploads/{package}/`, read and
   write `text/{package}.json`, nothing else. This is where "nothing reads an uploaded file
   before its scan verdict is clean" becomes a storage control: no reading session exists
   for a package that is not `ready`.
3. **When: as soon as a package is ready.** The cases function queues the package; a
   starter starts one execution a package. The text and the values are then there when a
   person, or later the real-time API, asks for an analysis or a summary. The cost is a
   read for a package nobody then uses.
4. **The steps**, each file in turn:
   - its first bytes against its registered media type, in the sandbox; a file that is not
     what it was registered as stops the read for that package by a code;
   - a PDF: the page limit, the text layer, Textract for a page that fails the quality
     score, as the pipeline does; an image: its bytes to Textract as they are (10 MB is
     also Textract's limit), never opened by the task's main process;
   - the forms: a file of kind `application`, `paystub` or `id_front` is read with that
     form's own tool; an `envelope` is split by the pipeline's rules and then its model; an
     `other` is a general form;
   - **the kind checked where code can**: the split's own title rules on the file's first
     page, against the kind the person chose. A difference is a note on the file, never a
     refusal.
5. **Where it goes.** The text, the words' positions and every extracted value, with its
   quote and its grounding, in `text/{package}.json` under the tenant's key. The database
   gets a record of numbers and codes (pages, pages read by OCR, fields, flags, calls).
   **No extracted value of a draft is in the database.** Code's checks in Contract Analysis
   read that object for a package as they read the stored rows for a document.
6. **Usage and cost.** Each call's `ai_usage` row names the package; the cost cap per
   attempt applies to a package's read; the tenant's page limit applies to each PDF.
7. **A period of 0.** The uploaded files are removed when the read has written its object,
   and the object is kept a day. To be confirmed by the owner: the other reading is that
   nothing of such a package outlives its first analysis.

**Widenings it would bring** (as far as they can be named now): a table of grants and a
record of reads; a third package access kind, the first that reads a cases bucket; a lookup
for the storage service's role; `app_worker`'s sign-in bound to a package and its inserts
there; `ai_usage.package_id`; a queue, a starter's rule and a state machine or a second
entry of the existing one; the cases function's permission to send to that queue; **a
draft's page pictures to Textract and its text to the tenant's ingest model**, under the
third-party gate as every document is.

**Billed, when it is built** (each approved by the owner on 2026-12-27, made-up documents
and specimens only): reading photos of pay stubs and IDs, stopping before $2.00;
extraction on uploaded files, stopping before $2.00.

**Measured before the build (Head 37, 2026-12-27; made-up pictures and a specimen ID only;
$0.1050 in all).** `scripts/check_package_reading.py`, on the draft package the test-file
command writes with `--draft-package`.

| What | Result |
| --- | --- |
| A photographed pay stub, five ways (turned up to 8 degrees, down to 75 dots an inch) | Textract read 7 of 7 printed values every time; the extract step returned 70 of 70 right every time |
| The specimen ID front (SPECIMEN across every line, in a light grey) | 8 of 8 read every time; 70 to 80 of 80 right (a ZIP code's last digit lost under a letter of the mark at 150 dots an inch) |
| The same front with the mark printed darker | 7, 6, 7, 5 and 2 of 8 read; 60, 50, 60, 50 and 10 of 80 right |
| The name across the application, the pay stub and the ID front, in code | Agreed in 10 sets of answers of 10; a pay stub in another person's name differed in 10 of 10 |
| The kind by the split's own title rule | Right on every reading that kept its title line; none on the two that lost it |

What it changes in the plan above:

- **Step 4, an image's bytes to Textract as they are: confirmed** for a PNG in greys.
- **A misreading gives a wrong value that is grounded** (a speck read as a comma; a digit
  under the mark). The record of a package's read should carry Textract's word confidence
  for each value read from a picture, so that a low one can be said beside the value. That
  is the "OCR word confidence" design of 2026-11-29, which was never built; it is wanted
  here more than for scans.
- **The kind check is a note only**, as planned: a reading that loses the title line names
  no kind.
- **Not measured:** a colour JPEG from a phone, blur, glare, a real ID's background.

## 6. Retention

| What | Default | Limits | Built |
| --- | --- | --- | --- |
| The Envelope summary | 13 months (396 days) | 1 day to 13 months | The setting and its limits: Head 33. Removal: with slice 5 |
| Commentary on drafts | 13 months | 1 day to 13 months | With slice 4 |
| Photo IDs | 1 day | Deleted once read, up to 30 days | **Head 36**: one rule for all of a package's files, 0 to 30 days, kept by the sweeper with its proof. "Once read" is by the clock a day until slice 3 reads a file |
| A package's other uploaded files | The photo ID period | The photo ID period | Head 36: the same rule |

The database holds each rule and its limits for every role (a check on the table). Before a
shorter period is saved, the page says what it will remove; a change writes an audit row.
Commentaries already in the archive bucket stay as they are: nothing there can be deleted.

## 7. The name across a package

The applicant's name on the application, on the pay stub, on the front of the ID, and in
the PDF417 barcode on the back of a driver's license. **No face is located, cropped,
measured or compared; no image goes to a Claude model.**

### The barcode, as built (Head 38)

- **Read in the sandbox child, from the picture** (`sandbox/jobs.py`, the page job
  `barcode`). A PNG's own compressed rows, or a JPEG whole, are wrapped in a one-page PDF
  written by hand (`sandbox/pictures.py`); PDFium, which already reads every uploaded PDF
  there, draws it in greys; `zxing-cpp` is asked for PDF417 and nothing else. One record
  leaves the child: a text, or a fixed code.
- **One library was added, and no image library.** `zxing-cpp` 3.2.2 was 17 days old, with
  no advisory. Pillow was not taken: its one current release has an open advisory, and an
  exception needs the owner first.
- **What the barcode says is read by plain code** (`assay_schemas/aamva.py`): family name,
  given names, date of birth, issue and expiry dates, the number, the address. Its values
  are data like every extracted value.
- **The comparison is the one Contract Analysis already uses** (`analysis.names_agree`). On
  the specimen (files 55 and 57) the back agrees with the application's applicant; a back
  in another person's name (file 59) does not.
- **Nothing says a card is genuine**: a barcode is as easy to print as a front.

### Still to build

- **The job's caller**: the worker's reading of a ready package (part 5, slice 3) calls it
  for a file whose chosen kind is the back of a photo ID, and stores what it says with the
  package's other values. The probe gains its check then.
- **The finding**: when both pages take a package, code compares the name the application
  gives with the pay stub's, the ID front's and the barcode's, and a difference is a
  finding of code's, placed on each file. A back with no readable barcode is said as that,
  never as a difference.

### Known limits

- A real card has not been read: the specimen's barcode is clean and drawn by the same
  library that reads it.
- HEIC, a PNG of 16 bits a sample and an interlaced PNG are not read. The upload accepts
  JPEG and PNG only; a phone that saves HEIC must be set to JPEG, or the file is refused.
- A JPEG's orientation tag is not read: the reader tries the picture turned.

### Who makes a package, and the barcode's dates (Heads 56 and 58, 2026-12-28, as built)

- Tenant users make packages too, and reach only their own; tenant admins reach all of the
  tenant's. This replaces "tenant admins only" wherever this file says it of a package or
  of Contract Analysis. The Envelope summary stays with admins.
- The barcode's date of birth is compared with the front of the ID and the application, and
  its expiry date is read by the expiry check.

## 8. Questions for the owner

1. The kinds a person chooses from (part 5): is the list right, and is "other" allowed?
2. Should a form that was not found also be listed among the findings' counts, or is the
   block of its own (part 3, decision 1) what was meant?
3. "Earlier analyses" does not say which type an analysis was checked against (part 3,
   decision 2). A column would need a migration: wanted?
