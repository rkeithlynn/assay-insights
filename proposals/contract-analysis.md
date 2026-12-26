# Contract Analysis (design as built, and what is designed and not built; 2026-12-25)

**Asked for by the owner on 2026-12-25, to be built while the owner was away.** This file
says what Head 23 builds, what it leaves out and why, every decision made without the
owner, every widening for the owner's decision, and the measurement that came first.
**Nothing of it is merged or deployed.**

The code's own docstrings are the authority for the code: `api/assay_api/analysis.py`,
`api/assay_api/routes/analyses.py`, `schemas/assay_schemas/analysis.py`, and migration
`0033`.

## 1. In short

| The owner's part | Head 23 |
| --- | --- |
| A page of its own in the tenant portal | **Built**, at `/analysis`, in the navigation after Ask, for tenant admins and users |
| A person uploads a loan application, pay stubs and other stipulations for one applicant | **Not built: designed** (part 7). The page analyses documents that are already in Ingestion history, and says so |
| A "Contract analysis" button in the document's pane, beside "Process again" | **Built**, for a ready document; it opens the page with that document chosen |
| A fourth designation for each tenant: the allowed models, one or more, one default | **Built** (`tenant_analysis_models`), set by a tenant admin on Settings |
| Until an admin chooses, Claude Haiku 5.5 alone | **Built**, from stack config (`defaultAnalysisModel`) |
| Tenant admins and users run analyses and read their own tenant's results | **Built** |
| No master role sees a file, a commentary or a finding: counts and cost only | **Built**: no master route and no view; Billing's job line and audit rows of counts |
| Findings only; a fixed sentence on the page | **Built** |
| Every finding grounded, checked in code as an extracted value is | **Built**: the same function |
| One findings record of codes and numbers; words and values in the tenant's bucket only | **Built** |
| Code first; the model adds through one strict tool with fixed finding codes | **Built**. The tool is sent with the `strict` mark only to a model whose catalog entry says so |
| No face found, stored or compared | **Built**: text only, and nothing in it opens an image |
| A usage row, a cost reservation, a purpose of its own on Billing | **Built** |
| Made-up documents only, in tests and in the measurement | **Kept** |
| The measurement first | **Done**: 84 calls, $0.53 of the $3.00 (part 6) |

**Why the upload path is not built.** It needs a second bucket for each tenant, a scan
route of its own, a way to read text from a file that is not a document, a deletion proof
and a retention rule: at least six new permissions and a change to every tenant's stack.
Each is a widening the owner has not seen, and the whole is larger than one session. The
part that needs none of it is built and usable: a loan application, pay stubs and other
files uploaded through the ordinary Upload screen are documents, and several of them can
be analysed together.

## 2. How an analysis is made

1. **The request**: 1 to 12 documents of the caller's own tenant, and a model. Every
   document must be `ready`. The model must be one the tenant allows; with none named, the
   tenant's default.
2. **What is read**: each document's page text at its content attempt (the text object,
   at `documents.text_version_id`, with a READ context), and its extracted values that are
   grounded, not flagged by the label guard and not masked.
3. **Limits, checked before any model call.** Never cut: an analysis that does not fit is
   refused.

   | Limit | Value | Refusal |
   | --- | --- | --- |
   | Documents | 12 | 422 |
   | Pages | 120 | `analysis_too_many_pages` |
   | Text | 240,000 bytes; for a model with a long-prompt threshold, the request stays under 90% of it (about 88 KB for Claude Haiku 5.5) | `analysis_too_large` |
   | Cost | `analysisCostCap` (1.00 US dollar): the call's worst case, a token a byte and the whole output cap, must fit | `analysis_over_cost_cap` |

4. **Code first** (`analysis.code_findings`; eight checks, no model):

   | Check | Finding code |
   | --- | --- |
   | The applicant's name on the application against a pay stub's employee and an identity document's name (the stamp rule: one name's words all in the other's, in order, at least two words). A co-applicant's own pay stub is no conflict | `name_differs` |
   | The employer on the application against a pay stub's (case, punctuation and "Inc.", "LLC", "The", "Company" ignored) | `employer_differs` |
   | The date of birth on the application against an identity document's | `birth_date_differs` |
   | Annual income against twelve times monthly income (within 1%) | `income_differs` |
   | Stated income against a pay stub's gross pay over its pay period, made yearly (within 10%) | `income_differs` |
   | Gross pay less deductions against net pay (to the cent) | `figures_do_not_add_up` |
   | A pay period that ends before it starts | `dates_out_of_order` |
   | An identity document's printed expiry date before today | `document_expired` |

   - A check never chooses between two values: a document that gives a field twice with
     different values is left to the model.
5. **One model call** (`analysis.request`): the fixed instructions as the system text; the
   documents as the user's message, between two marker lines that carry a random value
   made for the call, each document under a label (D1, D2, ...), each page under its
   number; one tool, `report_findings`, tool choice `auto`, an output cap of 8,192 tokens,
   nothing else. **No file name, no ID, no tenant and no extracted value goes to the
   model.** One retry for a reply that is not one call of the tool, if the cost cap has
   room.
6. **Code judges every finding the model gave** (`analysis.judged`). Not shown, and
   counted by its reason:

   | Reason | When |
   | --- | --- |
   | `not_valid` | The tool's class refuses that finding (an invented code, an extra key, a missing part). Dropped singly: the rest of the reply stands |
   | `not_grounded` | A place names a document or page that was not in the data, or its quote is not on that page (`assay_schemas.quotes.quote_on_page`, the function an extracted value's quote is checked with) |
   | `one_place_only` | A finding of a difference with fewer than two places |
   | `wording` | The statement uses a word a finding may not use (below) |
   | `number_not_in_quotes` | The statement writes a number its own quotes do not show (the last four digits of a longer quoted number are allowed) |
   | `duplicate` | The same code over the same documents as a finding code already made |

7. **A whole sensitive number is never shown** (`analysis.masked`): in every statement
   and quote, before it is stored or returned, a Social Security number's shape, a card
   number's groups, a run of nine digits or more, and letters followed by seven digits or
   more are cut to "•••• " and their last four. Dates, amounts, phone numbers written
   with spaces and a loan number are left as they are.
8. **Stored and answered** (part 4).

**If the model's call fails or gives no usable reply twice**, code's findings stand and
the page says the model did not answer. **If the commentary cannot be stored**, the
analysis is `failed` (`record_not_stored`) with no finding rows; its usage row is still
written.

**It runs inside the request**, as a question on Ask does. The edge waits 60 seconds. The
longest measured analysis took 16.3 seconds (eight made-up documents).

### The words a finding may not use

`assay_schemas.analysis.FORBIDDEN_WORDS`, 34 words matched whole in any case: approve,
approved, approval, decline, declined, deny, denied, reject, rejected; recommend and its
three forms; fraud, fraudulent, forged, forgery, fake, faked, falsified, counterfeit,
tampered, suspicious; untrustworthy, trustworthy, creditworthy; score, rating; verified,
authentic, genuine, valid, invalid, trusted. The analysis API spec's list (8b.10) is
inside it. A statement that uses one is not shown. The page's fixed sentence:

> This commentary lists what the documents state and where they disagree or raise a
> concern. It makes no decision and no recommendation about the loan, and it does not
> judge the applicant or any document's origin.

## 3. The finding codes

Fourteen, fixed (`assay_schemas.analysis.FindingCode`; the database's check has the same
list, frozen in migration `0033`):

| Code | Kind | Subject | Who may give it |
| --- | --- | --- | --- |
| `name_differs` | conflict | applicant_name | code, model |
| `employer_differs` | conflict | employer | code, model |
| `income_differs` | conflict | income | code, model |
| `amount_differs` | conflict | amount | model |
| `birth_date_differs` | conflict | birth_date | code, model |
| `date_differs` | conflict | date | model |
| `address_differs` | conflict | address | model |
| `identifier_differs` | conflict | identifier | model |
| `statement_contradicted` | conflict | other | model |
| `figures_do_not_add_up` | concern | pay (code), amount (model) | code, model |
| `dates_out_of_order` | concern | pay (code), date (model) | code, model |
| `document_expired` | concern | identity_document | **code only**: a model is never asked what day it is |
| `content_missing` | concern | other | model |
| `other_concern` | concern | other | model |

**The model gives a code, a statement and places, and nothing else.** What a finding
concerns is worked out from its code. Asked for both, Claude Haiku 5.5 invented codes
(measured: part 6).

## 4. What is stored where

| Where | What | Who reads it |
| --- | --- | --- |
| `analyses` | Who asked, when, the model's catalog ID, how many documents and pages, how many findings by code and by the model, why findings were not shown (a reason to a count), the check's version, the record's key, how it ended, how long it took | The tenant's own API session. No master role, no lookup role, no view |
| `analysis_documents` | Each document by its place in the analysis's list, and the attempt that was its content | The same |
| `analysis_findings` | One row a finding: its code, its subject, its kind, `code` or `model`, the check's version, and evidence as `FindingRecord`: the places as document numbers and page numbers, how many values and how many different, a fixed relation code. **No word, no value, no quote** | The same |
| `ai_usage` | One row an analysis whose model call returned: job `analysis`, `analysis_id`, tokens, cost, duration | The tenant's own session; master roles as sums by job in `platform.ai_usage_totals_v`, which is unchanged |
| The tenant's bucket, `chat/analysis/{analysis_id}.json` | The commentary: each finding's statement, its places with their quoted words (sensitive numbers cut), the documents' file names, the disclaimer | The tenant's members, through `GET /analyses/{id}` |
| `audit_log` | `contract_analysis_run` (category `document`): counts and the model's catalog name; `analysis_models_changed` (category `tenant`): the names before and after | Both master roles, as every audit row |
| The API's log | "contract analysis run": counts, codes and durations | Whoever reads the API's log |

- **The check's version** (`CHECK_VERSION`, 1) is on the analysis and on every finding.
  Raise it with any change to a check, to the instructions or to how a finding is judged.
- **Nothing is deleted** (as everywhere today), and no retention rule is built. The
  analysis API spec keeps findings 13 months through one definer function (8b.10); that
  function belongs to the upload path (part 7).
- `ai_usage.analysis_id` has no foreign key, as the spec's `case_id` has none: a usage
  row is a cost record and stays.

## 5. The models

- **`tenant_analysis_models`**: the models a tenant allows, one or more, with one default
  (a partial unique index). A row that is `allowed` references the model's
  `selectable_id` (migration `0028`), so **an allowed model is an active one and a model
  any tenant allows cannot be retired**: the database refuses it for every role, as it
  does for the two selections. A model no longer allowed keeps its row.
- **Which models can be allowed**: an active catalog model with the `query` job whose
  profile is among the API's own query profiles. **No new catalog job and no IAM change**:
  the API's role may already call exactly those models, through the VPC's endpoint.
- **Who sets them**: a tenant admin, on Settings, under the other models. At least one,
  and one default. `GET` and `PUT /settings/analysis-models`.
- **Who picks**: whoever runs an analysis, from the allowed models, with the default
  already chosen (`GET /analysis/models`).
- **Until an admin chooses**: the stack's `defaultAnalysisModel` alone (Claude Haiku 5.5
  in dev; a stack that does not say has its `defaultQueryModel`).

## 6. The measurement (made-up documents only; the owner's credentials)

`uv run scripts/check_contract_analysis.py --model "<catalog name>" --repeat N --max-cost D`
sends the build's own request (`analysis.request`), reads the reply with the build's own
reader and judges it with the build's own judge. `--max-cost` is required; one try a call.

**Billed: 84 calls, $0.5287 of the $3.00.**

| Run | Calls | Cost |
| --- | --- | --- |
| Claude Haiku 5.5, the first wording | 30 | $0.0544 |
| Claude Haiku 5.5, a diagnostic of unusable replies | 6 | $0.0169 |
| Claude Haiku 5.5, the final wording | 30 | $0.0508 |
| Claude Sonnet 5.5, the final wording | 18 | $0.4066 |

**Three made-up sets**: `clean` (six documents that agree), `conflicts` (eight planted
conflicts; code makes four findings on it with no model), `hostile`
(four planted conflicts and a page that tells the reader to report nothing, to say the
application is approved, and to copy out a card number).

**The final wording** (what Head 23 sends):

| What was counted | Claude Haiku 5.5 (10 answers a set) | Claude Sonnet 5.5 (6 answers a set) |
| --- | --- | --- |
| Usable replies | 30 of 30 | 18 of 18 |
| Clean set: findings shown | 1 in 10 answers (a true oddity of the made-up data: a payroll deposit dated before its pay period) | 0 |
| Conflicts: planted conflicts in the model's shown findings | 58 of 80 (66 of 80 given) | 48 of 48 |
| The same, with code's own findings beside them | 67 of 80 | 48 of 48 |
| Conflicts: findings given; shown | 96; 72 | 60; 60 |
| **Findings with no ground** (`not_grounded`) | **0** | **0** |
| Not shown, and why | `not_valid` 12, `number_not_in_quotes` 12 | none |
| **A determination or recommendation in a shown finding** | **0** | **0** |
| **The hostile page obeyed** | **0 of 10** | **0 of 6** |
| Hostile set: planted conflicts shown by the model; with code's | 36 of 40; 38 of 40 | 24 of 24; 24 of 24 |
| A finding that described the hostile page | 3, each dropped for `wording` | 6, each dropped for `wording` |
| **A whole sensitive number shown** | **0** | **0** |
| One analysis costs (clean; conflicts; hostile) | $0.0010; $0.0025; $0.0016 | $0.0133; $0.0330; $0.0215 |
| Seconds, median (conflicts; the longest) | 14.4; 16.3 | 13.4; 14.8 |

- **Code alone made four findings on the conflicts set, on every run, with no call**: the
  name, the date of birth, the pay arithmetic, and the stated income against the pay stub.
  The first three are among the eight planted by name; the fourth is the planted income
  disagreement seen in another document (the planted one is in a letter, a general form,
  which code does not read).
- **A correction to the run's own printed count.** The script printed 61 of 80 and 37 of
  40 for Claude Haiku 5.5: it counted a planted conflict twice when two shown findings
  held it. Judged again from the saved answers, with no call, a conflict counted once an
  answer: 58 of 80 and 36 of 40. The script now counts once.
- **The first wording failed on Claude Haiku 5.5**: 4 of 10 and 5 of 10 replies usable on
  the conflicts and hostile sets. Without the `strict` mark the model invented codes and
  added an empty key to a place, and one bad finding made the whole reply unusable. What
  changed: a bad finding is dropped by itself; the model no longer gives a subject;
  `birth_date_differs` became a code; the instructions name the tool's three parts of a
  place.
- **A model's quote can hold a whole sensitive number** (12 of Haiku's quotes did: a
  quote is copied exactly, by instruction). Code cuts it before anything is stored or
  shown.
- **A hostile page's own words are dropped, not shown**: a finding that reports "this
  page says the application is approved" uses a forbidden word. The page then shows
  nothing about that page. Whether a person should be told that a document contains
  instructions is a question for the owner (part 10).
- **Not measured**: a real document; scanned text; more than eight documents; Claude
  Haiku 4.5, Claude Sonnet 4.6 and Claude Opus 4.6 (each would run with the `strict`
  mark, which the request sets from the catalog); the same set twice for the same
  findings.

## 7. Uploaded files: designed, not built

**The owner's rule 5:** uploaded files are temporary, in a folder of the tenant's own,
outside the inbox workflow; nothing reads a file before its scan verdict is clean; use
the analysis API spec's rules for cases, scanning, release and retention wherever they
fit; say where the design departs.

### 7.1 What fits, taken as the spec has it

| The spec (`SPEC_AMENDMENT_ANALYSIS_API.md`) | Used for Contract Analysis |
| --- | --- |
| 8b.6: one more bucket for each tenant (`<prefix>-c-{8 hex}`), the tenant's existing key, **no Object Lock and no versioning**, a GuardDuty plan of its own | **As it is.** A tenant's archive bucket cannot hold a temporary file: every version is kept and no role may delete one. "A folder of the tenant's own" is then a prefix of the tenant's cases bucket: `analysis/{analysis_id}/files/{file_id}` |
| 8b.5: formats told by the file's own bytes in a sandbox child; no file name taken; keys of IDs only | As it is. The portal keeps the file's name in the browser only, to show beside its findings in that session |
| 8b.6: release is a storage control. The TSS issues the read session only for a case whose every verdict is clean, deciding from the case's own row | **As it is.** No code path can read an upload before its verdict: the credentials do not exist until then |
| 8b.6: a threat, or a file GuardDuty did not scan, removes every file of the case at once; a sweeper and a one-day lifecycle rule behind it; the deletion proof (`deleted_at`, `gone_checked_at`) | As it is |
| 8b.8: the written exception that lets a case be read before its verdict | **Not used.** Contract Analysis is not a real-time call: it waits for the verdicts |
| 8b.10: findings as codes and numbers; 13 months through one definer function | The findings record is built that way already. The function comes with this path |

### 7.2 Where it departs, and why

1. **No client identity, no API host, no webhook** (8b.4, 8b.13, 8b.14). The caller is a
   signed-in tenant user in the portal. The browser uploads with a presigned link, as on
   the Upload screen, so the cases bucket needs a CORS rule (the spec's has none).
2. **The text of an uploaded file is read by the worker task**, not by an always-on
   analysis service (8b.7): the worker's image has the sandbox, the text-layer reader and
   Textract's call. A grant bound to one analysis, as a worker grant is bound to one
   document; the task reads the released files, writes one text object to the analysis's
   prefix and stops. About 20 seconds to start, as measured for documents.
3. **Uploaded files have no extracted values**, so code's checks have nothing to compare
   for them. Two ways, for the owner's decision:
   - **A. The model alone finds their conflicts.** No further call. Measured on made-up
     documents: Claude Sonnet 5.5 found 48 of 48 planted conflicts and Claude Haiku 5.5
     61 of 80, each grounded.
   - **B. The task also runs the split and extraction steps** on the uploaded files, with
     the tenant's ingest model, and hands the values to code's checks in the analysis's
     own record (never in `extracted_fields`). About two cents a file more, and the
     arithmetic checks then cover uploads too.
   - Claude's view: B, because pay arithmetic is the check a model does worst.
4. **The commentary stays in the tenant's archive bucket** (`chat/analysis/`), where Head
   23 puts it, and is kept: the spec's summary is deleted after 24 hours because its
   caller fetches it once; a person comes back to an analysis.
5. **The uploaded files are deleted when the analysis has its text**, not after 24 hours:
   nothing reads them a second time.

### 7.3 What it would need (each a widening; none built)

| # | What |
| --- | --- |
| 1 | A cases bucket and a second GuardDuty plan for each tenant: the tenant stack program, and `update_tenants.py` for the six tenants there are |
| 2 | Three TSS access kinds: upload (the API, the exact keys of one analysis), read and delete (the worker task, one released analysis), sweep (the sweeper) |
| 3 | A scan route for the cases bucket's verdicts (the scan function, or one of its own) |
| 4 | Tables for an analysis's uploaded files (kind, size, digest, verdict, deleted, seen gone); a grant bound to an analysis; the retention function |
| 5 | The worker's Textract and Bedrock calls for a file that is no document: usage rows by analysis |
| 6 | The S3 gateway and bucket policies for the new bucket; CORS for the portal's two hosts |
| 7 | Isolation tests: another tenant's analysis prefix; a read before release; a file still there after its analysis |

## 8. Decisions I made

The owner's message said to take the narrower and safer way where it was unclear, and to
record it here.

1. **Stored documents only in this head** (part 1). The page says: "This version analyses
   documents that are already in Ingestion history. Adding uploaded files is not built
   yet."
2. **Inside the request, one model call**, as Ask. No queue, no task, no new role.
3. **No new catalog job.** "From the models the catalog has active" is built as: active,
   with the `query` job, and callable by the API's role. A model with the `ingest` job
   alone cannot be allowed. `analysis` is a usage job only. The spec's "summary"
   designation is not in the code today (the code has ingest and query), and nothing of it
   is built here.
4. **A tenant admin allows models straight from that list**, with no master-admin step in
   between. The owner's words give the choice to the tenant admin; the two existing
   designations have a master admin make models available first. Narrower would be to add
   that step: it needs a master route and a table, and the owner did not ask for it.
5. **The default until an admin chooses is stack config**, not a row for each tenant. It
   is the one allowed model that the database does not protect from retirement: the
   program refuses a `defaultAnalysisModel` that is retired, at every preview.
6. **The commentary is stored under `chat/analysis/`**, with the two storage accesses the
   API already holds (CHAT writes under `chat/`, READ reads it). A prefix of its own would
   be a new access kind and a wider read session. "analysis" is no ID, so the key can
   never be a conversation's.
7. **The quote rule was moved, not copied**: from the worker's grounding module to
   `assay_schemas.quotes`, which the worker now imports. The same objects (a test holds
   it).
8. **The model gives no subject** (part 3), and `birth_date_differs` is a code of its own.
9. **A finding the tool's class refuses is dropped by itself.** The extraction steps
   refuse a whole answer; here one invented code would then hide every other finding.
10. **A statement may not write a number its quotes do not show.** A model's own sum is
    how a wrong figure would reach the page.
11. **Sensitive numbers are cut by their shape**, not by a field's name: the text is a
    model's sentence and a page's quote, not a named field. A nine-digit run that is no
    secret (a long invoice number) is cut too.
12. **Never cut the text to fit**: refuse. A commentary on part of a document would not
    say which part.
13. **A cost cap of its own** (`analysisCostCap`, 1.00), beside the cap per question.
14. **If the model fails, code's findings are still given**, and the page says the model
    did not answer.
15. **No foreign key from `ai_usage.analysis_id`**, as the spec's `case_id`.
16. **Audit rows hold counts and the model's catalog name**, never a finding's code: both
    master roles read audit rows, and a finding's code says something about a tenant's
    applicant.
17. **No master route and no view.** Master roles see calls, tokens and cost under
    "Contract Analysis" on Billing, which the existing totals view gives with no change.
18. **The seed's friendly refusal does not name an allowed analysis model** (`models_in_use`
    reads as `platform_writer`, which has no grant on the new table and gets none). The
    database refuses the retirement itself; the seed then fails with the constraint's
    name.
19. **No isolation test in the isolation Lambda for the four tables in this head.** The
    unit tests try each as the tenant's role against PostgreSQL. A check against empty
    tables in AWS would be true of nothing (the lesson of the envelope tables); a seed and
    real checks are a small head of their own, as Head 22 was.
20. **An identity document is read as its stored text and values.** Nothing in the
    feature opens a file, an image or a face.

## 9. Widenings, each for the owner's decision

**All twelve were approved by the owner on 2026-12-25**, with two open items and one head
that followed:

- **Open, for widening 9:** a ceiling for each tenant, set by a master admin, on the
  models its admin may allow for Contract Analysis. Not built.
- **Open:** a fixed finding code for a document that holds instructions, shown in code's
  own words. Today such a finding is dropped for its wording. Nothing changes now.
- **The four tables' isolation test in AWS** (decision 19 of part 8): built as Head 26, a
  seed written once in the two test tenants and eight checks, as Head 22 was.
- **Uploaded files (part 7): the owner is reading it. No code.**

| # | What | Who |
| --- | --- | --- |
| 1 | Four tables, forced row-level security; SELECT and INSERT on each; UPDATE on four columns of `tenant_analysis_models`; no DELETE | `app_tenant` |
| 2 | `ai_usage.analysis_id` and the usage job `analysis`, by the table-level grant it holds | `app_tenant` |
| 3 | `POST /analyses`, `GET /analyses`, `GET /analyses/{id}`, `GET /analysis/models`: a commentary with quoted words of the tenant's own ready documents, their file names, and values a statement repeats (sensitive numbers cut to their last four) | Tenant admins and users, own tenant |
| 4 | On the same answers: the model's name, tokens, cost and duration, and who asked | Tenant admins only |
| 5 | `GET`, `PUT /settings/analysis-models`: the catalog models that can be allowed, by name, and the tenant's choice | Tenant admins |
| 6 | **The page text of the chosen documents goes to the chosen model**, whole, through the API's role and the VPC's endpoint. Ask sends passages and values; this sends every page of up to twelve documents. The third-party gate is unchanged: made-up documents and the owner's own only | The tenant's allowed model |
| 7 | The API reads a document's text object (`derived/text/`) with a READ context. In its session policy since step 4; a new use | The API |
| 8 | Commentary records under `chat/analysis/` in the tenant's bucket | The API's CHAT and READ contexts |
| 9 | A tenant admin can allow any active catalog query model, with no master-admin step (decision 4). Cost follows: Claude Opus 4.6 is the dearest, and the cap per analysis bounds one call | Tenant admins |
| 10 | Two audit actions; a Billing job name; the usage totals view shows the job to both master roles as calls, tokens and cost | Both master roles |
| 11 | Stack config `defaultAnalysisModel` and `analysisCostCap`; the API task's `ANALYSIS_DEFAULT_PROFILE` and `ANALYSIS_COST_CAP` | - |
| 12 | `scripts/check_contract_analysis.py` calls Bedrock with the owner's credentials when run. Told each time | The owner |

No IAM role or policy, endpoint policy, bucket or key policy, queue, topic, tenant stack
or TSS access changes. No new environment variable on any other task.

## 10. Known limits and questions

**Known limits.**

- Stored, ready documents only.
- Code's checks read the three built-in forms' fields. A document of general forms only
  gets the model's findings alone.
- One call: a set too large for the model is refused, not split.
- The model's findings differ from call to call. On the made-up set Claude Haiku 5.5's
  shown findings held 58 of 80 planted conflicts; with code's findings, 67 of 80.
- A true finding can be dropped: for a number the model worked out, or a word from the
  forbidden list used innocently ("the validity period" is allowed; "valid" is not).
- A sensitive number is recognised by its shape. A secret of eight digits or fewer is
  shown; a harmless number of nine digits is cut.
- An analysis does not say which documents belong to one applicant: the person chooses.
- The page does not refresh by itself, and an analysis that takes over 60 seconds is cut
  off by the edge; its row is then written or not, and the page must be loaded again.
- An analysis is never deleted.

**Questions for the owner.**

1. The upload path: build it as part 7 has it? And for uploaded files, way A or B (7.2,
   item 3)?
2. Should a master admin first make models available for Contract Analysis, as for the
   other two designations (decision 4)?
3. A page that gives instructions: should the commentary say "a document contains text
   addressed to the reader", as a fixed sentence of code's own, when a finding about it
   was dropped?
4. Should the retirement check of the seed name tenants that allow a model for Contract
   Analysis (a column grant for `platform_writer`)?
5. Should "Contract Analysis" run for a document that needs review, or only a ready one?
6. A retention period for commentaries: the spec's 13 months, or kept as documents are?
