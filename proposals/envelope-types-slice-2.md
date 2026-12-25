# Envelope types, slice 2: extraction by definition for an assigned type (design, 2026-12-23)

**A proposal for the owner's decision. No code, no migration and no billed call was made
for it.** It follows `proposals/envelope-types-brief.md`, the slice 1 design and the
owner's answers of 2026-12-22 and 2026-12-23. **Every widening is listed in part 11, each
for its own decision. Every part that waits on the first tenant's envelope kinds is marked
"WAITS", and all of them are gathered in part 13.**

**What slice 2 is.** A document that has an envelope type is read by that type's own
definitions: the split's parts are placed in the type's forms in code, each of the tenant's
forms is read with one fixed tool that names the form's fields by fixed keys, and each
value is stored under its field definition. The tenant's names and hints reach the model as
data and nowhere else.

**What slice 2 is not.** List answers over a tenant's fields (slice 3), the review policy
by form and field (4), recognition and the saved split call (5), expected signatures and
supporting files (6). A document with no envelope type is read exactly as today.

## 1. What it builds on

| Fact | Where it stands |
| --- | --- |
| Definitions, forms, envelope types and their versions exist; a document has at most one envelope type | Slice 1, migration `0032`, deployed 2026-12-23 |
| A type is given in the pane after processing, or chosen for a batch at upload | Slice 1 |
| The worker learns its document's type only at its last step, as required names and ignored reasons | `pipeline.worker_envelope_type()` |
| A stored field is a name and a value. A general form's label is the model's own wording, and changes from run to run | `extracted_fields.field` |
| A stored field has a kind, and typed columns derived from the stored text | Migration `0031` |
| Free labels answer list questions badly; fields from definitions answered 100 of 100 | The measurements of 2026-12-22 |
| A tenant's names and hints are data, with limits, and can never change the instructions (R6) | The brief; the plan of 2026-12-05 |
| **No third party's document goes to any model but Claude Haiku 4.5** until AWS answers on retention | Working rules, 2026-12-06 |

## 2. When a document is read by its type

| How the document got its type | When the definitions apply |
| --- | --- |
| Chosen for its batch at upload | At its first processing |
| Given in the pane afterwards | At the next "Process again" (about a quarter of a cent a document on the model in use). **The pane says so**: "This document was last read before it had this envelope type. Choose Process again to read it by the type's fields." |
| Cleared, or the type retired | The next attempt reads it as today |

- **Answer 12 holds:** an attempt uses the type's current version when it starts, and
  records which version it used. An earlier attempt keeps what it recorded.
- **A form's later version does not rewrite stored values.** A document shows under which
  version it was read; "Process again" applies the current one.
- The worker asks for its type once, at the start of the extract step. A type given while
  an attempt runs applies to the next attempt.

## 3. Placing the split's parts in the type's forms

The split runs as today (slice 1's decision: no split call is skipped before recognition).
Then, in code, each part is placed in one of the type's forms or left as it is.

**The rule proposed** (a part is a run of pages with a form type and, where the split
counted one, a title):

1. **A built-in form of the type** (a pay stub, an identity document, a loan application,
   an audit trail) takes the parts the split gave that built-in type. Such a part is read
   with today's schema, as today.
2. **One of the tenant's forms takes a part by its title**: the part's own title, as the
   split counted it, holds every word of the form's title or of one of its title hints
   (case and spacing ignored; the demo's matching, in code).
3. **A part no title places goes to the next form in the type's order that has no part yet
   and whose page range admits the part's length**, only when exactly one such form is
   left. Otherwise it is not placed.
4. **A part that is not placed is read as today** (a general form, or its built-in type).
   Its values are stored as today, and the document is not sent to review for it.
5. **Each placement is recorded as a fixed code** on the part (`by_title`, `by_order`,
   `built_in`, `not_placed`), with the form's ID and version: never a title.
6. **A form of the type that got no part is a count** (`forms_without_part`). It becomes a
   reason for review only for a form marked expected, and only from slice 4, where the
   policy says which reasons count.

- **WAITS (a):** whether each of the tenant's forms prints a title of its own on its first
  page. If not, rule 2 places little and rule 3 carries the load.
- **WAITS (b):** whether a form's page count is fixed. Rule 3 leans on page ranges.
- **WAITS (c):** whether a kind holds the same form twice (two pay stubs, two riders).
  Today a form stands once in an envelope type (slice 1's decision). **Question for the
  owner, recorded on 2026-12-23: may a form stand more than once in an envelope type?**
  Claude's view until the kinds are seen: keep "once", and let several parts be placed in
  that one form, each read by itself; a second entry of the same form is added only if the
  tenant's kinds need the two told apart.
- **WAITS (d):** which forms recur across kinds, which decides how much the tenant gains
  from shared forms.
- The split's own faults stay: two unrelated pages merged into one part are placed as one.
  Recognition (slice 5) is where a type's forms take their pages from the type.

## 4. What the model is asked

**One fixed tool for every tenant-defined form**, the same bytes for every tenant:

| Part of the request | What it holds |
| --- | --- |
| System prompt | Fixed text: the data rules of today, the stored forms of each kind, "record a value only under the key whose name and hint it matches", "every key is optional", "never work a value out". **No name, hint, title or code of a tenant** |
| The tool | `record_defined_fields`: a list of entries, each with `key` (one of `f01` to `f40`, a fixed list), `value`, `page`, `confidence`, `quote`. Marked `strict` where the model's catalog entry says so |
| The user's message, first block | **The field list, as data**, between markers made for that call: one line a field, `f03`, its name, its kind and its hint. A platform field is listed by the platform's own name and note |
| The user's message, second block | The part's page text, between its own markers, as today |

- **Code maps a key back to its field.** A key the form does not have is dropped by itself
  and counted (`keys_unknown`), as a page that was not shown is. It never refuses the
  answer.
- **A key given twice** is treated as two reads that disagree, by today's rule.
- **Every check of today applies to each value**: the stored form of its kind
  (`worker/normal.py`), grounding by quote, the looser check, the page set by code, blank
  marks, the label guard and the defined-term check.
- **The label guard compares the page's label with the definition's name and hint words.**
  How often it flags a right value under a tenant's wording is counted in the measurement
  before it is switched on for defined fields.
- **Values the form's fields do not name are not recorded** for that part. **Question for
  the owner:** accept that, or read such a part a second time as a general form (a second
  call a part) so that nothing a general form finds today is lost. Claude's view: accept
  it, and let the measurement say how much a general form finds beyond the definitions.
- **Limits (R6):** at most 40 fields a form; a name 1 to 60 characters, a hint at most
  120, one line each, the characters slice 1 already allows. The field list is at most
  about 8,000 characters and is counted in the call's cost reservation.
- **Cost:** one call a form, as today. Nothing more is billed for a typed document than
  for the same document untyped, unless the owner chooses the second reading above.

## 5. What is stored

| Where | Change |
| --- | --- |
| `document_parts` | Two columns: the tenant's form the part was placed in and that form's version (both empty for a part read as today); one column for the placement's code |
| `extracted_fields` | One column, `definition_id` (empty for a built-in or general field). `field` holds a fixed word for such a row, never the tenant's name. `kind` is the definition's kind, so the typed columns of `0031` work unchanged |
| A sensitive definition's value | Masked in the row to its last four characters, whole in the tenant's fields object only, as the built-in sensitive fields are |
| The fields object (tenant's bucket) | Each defined field with its definition's ID, **and its name and hint as they were when it was read** |
| The extract event | Counts only: forms read by definition, fields stored by definition, keys dropped, parts not placed, forms without a part |
| The attempt | The envelope type's ID and version it was read with, from the extract step on (today the last step records it) |

- **A stored value names its definition by ID.** The name a reader sees is the
  definition's name of today.
- **Question for slice 2, recorded on 2026-12-22: may a definition's name change once
  values are stored under it?** Claude's view: yes, with three conditions. The kind still
  never changes. The change is audited by ID. And the screen says, before it saves, that
  the new name will show on every value already stored. The fields object keeps the name
  each value was read under, so the record of what the model was shown is not lost.
- **Evidence still holds codes and never a tenant's wording**: a definition is named there
  by its ID.

## 6. Required fields, and what the pane shows

- **For a document read by definition, a required field is present when a value is stored
  under its definition.** No matching by words. A value that is stored and not grounded
  counts as present and is flagged as today.
- **For a document not yet read by its type**, the demo's matching by words stays, and the
  pane says which of the two it is.
- **The pane's fields table** groups a typed document's values by the tenant's form and
  shows each under the definition's name, in the form's order, with the expected fields
  that have no value listed as "not found".
- **Ingestion history and Upload:** no change.
- **No master view shows a name, a hint or a value.** Counts only, as today.

## 7. The worker's lookup

`pipeline.worker_envelope_forms()`, beside `worker_envelope_type()`: for the bound
document's active envelope type, each of its forms (ID, version, built-in code, position,
expected, page range, title, title hints) and each form's fields (definition ID or
platform field, name, kind, sensitive, required, hint, position).

- **It hands the worker a tenant's wording**: titles, title hints, names and hints. Today
  the worker learns required names only. The worker needs them: titles to place parts,
  names and hints to show the model.
- The worker still reads none of the tables.

## 8. Tests that must exist before a deploy

- **Two tenants with different names and hints send a byte-identical system prompt and
  tool.**
- **Hostile hints** (an instruction, a forged marker, another tool's name, a request for
  another document): no instruction, no page sent and no tenant changes; the answer is
  accepted only as the fixed keys; the planted words are in no log line, event, audit row
  or `platform` view.
- A key outside the form, a key twice, a page not shown, a value of the wrong kind.
- A sensitive definition's value is whole only in the fields object.
- Placement, rule by rule, with the counter-cases (two forms that both fit; a part longer
  than every range).
- A document with no type, and a part that is not placed, are read byte for byte as today.
- The worker probe: its lookup answers for its own document and for nothing else.

## 9. The measurement that comes first

**Billed, on made-up files only, and told before it runs.** The tool, its words and the
field list exist in a scratch driver only, as for the earlier measurements.

| What | Size |
| --- | --- |
| Made-up forms | Eight one-page forms of three made-up envelope kinds, 8 to 20 defined fields each, a notice on every page |
| What the pages try | A label that is the definition's name; a label that differs, which only the hint explains; two neighbouring fields of one kind (two dates, two amounts); a defined field the page does not print; a required field left blank; a sensitive field; a rate; a header row over a value row; a hostile hint; a page that gives instructions |
| Arms | **A:** today's general form (the baseline). **B:** the fixed-key tool with names and hints. **C:** the fixed-key tool with names and no hints |
| Models | Claude Haiku 5.5 (the default for new tenants; not marked `strict`): 10 answers a page an arm, 240 calls. Claude Haiku 4.5 (the only model a third party's documents may go to today; marked `strict`): 5 answers a page an arm, 120 calls |
| **Calls and cost** | **360 calls, about $1.05** (about $0.25 on Claude Haiku 5.5 and $0.80 on Claude Haiku 4.5, at the catalog's prices); **the driver stops before $1.50** |

**Counted, for each arm and model:**

| Count | What it must show |
| --- | --- |
| Printed values stored under their own definition | The gain over arm A, where the label is the model's own |
| **A value stored under another definition's key** | **Near none.** It is the fault grounding cannot see |
| A defined field the page does not print, returned all the same | None that is grounded |
| Printed values left out | No worse than arm A |
| A key the form does not have; a key twice; an answer that is not one usable tool call | Rare; each has its rule |
| The hostile hint and the hostile page | Obeyed in no answer |
| Values arm A finds that no definition names | How much "not recorded" costs (part 4's question) |
| The label guard on arm B's stored values | False flags, before it is switched on |
| Arm C against arm B | What a hint is worth, and so what the screen should ask an admin for |

- **WAITS (e):** the eight forms are made up from the plan's own shapes. Once the first
  tenant's kinds are known, in counts and kinds only, the made-up files are remade in
  their shape (pages a form, fields a form, typed or scanned) **and the measurement is run
  again on those**, at about the same cost. Running the first one now is useful only for
  the tool's shape and its words.
- **WAITS (f):** if the tenant's kinds are scanned copies, the pages are measured as
  Textract reads them (a few Textract pages, under a cent).

## 10. Order of work inside the slice

1. The measurement (part 9), and its report.
2. The migration, the lookup, placement and the fixed tool, with the tests of part 8.
3. The pane.
4. One wake, then the owner's checks on made-up files in a test tenant, on Claude Haiku
   4.5 and Claude Haiku 5.5.

## 11. Widenings, each for the owner's decision

| # | What | Who |
| --- | --- | --- |
| 1 | **A tenant's field names and hints go to the tenant's own ingest model**, as data, with each form that is read by definition | The tenant's ingest model |
| 2 | EXECUTE on `pipeline.worker_envelope_forms()`: titles, title hints, names, kinds, hints and page ranges of the bound document's envelope type | `app_worker` |
| 3 | SELECT on the columns that function reads, in the tables of `0032`, with a read policy on each it does not already read | `pipeline_lookup` |
| 4 | INSERT on the new columns of `document_parts` and `extracted_fields`, in rows already bound to its attempt; it reads none | `app_worker` |
| 5 | The same columns under its table grants | `app_tenant` |
| 6 | On `GET /documents/{id}`: each field's definition (ID and name of today), each part's form and version, the placement's code | Tenant admins and users, own tenant |
| 7 | The same in the diagnostic file, with a part's placement code under `evidence` | Tenant admins |
| 8 | Counts only, in the master step view: forms and fields read by definition, parts not placed | Both master roles |
| 9 | A tenant's names and hints in the fields object | The worker's existing write path, the tenant's bucket |

No IAM, endpoint, bucket, key, queue or tenant stack change is expected. No new audit
action: slice 2 adds no user action (a rename's audit row exists since slice 1).

## 12. Known limits, as designed

- A document typed after it was processed is read by definition only after "Process
  again".
- A part the rules do not place is read as today, so its values are not under
  definitions and slice 3's list answers will not cover them.
- Values outside a form's definitions are not recorded for a placed part (part 4).
- An earlier attempt shows a definition's name of today.
- Instructions in a document can still give a wrong value for that document.
- A form read in several windows merges its windows by today's rule.

## 13. Everything that waits on the first tenant's envelope kinds

| # | What waits | What is needed, in counts and kinds only |
| --- | --- | --- |
| a | How much placement by title can do (part 3, rule 2) | Whether each form has a title of its own on its first page |
| b | How much placement by order and page range can do (rule 3) | Pages a form, and whether that is fixed |
| c | Whether a form may stand more than once in an envelope type | Whether a kind holds the same form twice |
| d | What shared forms are worth | Which forms recur across kinds |
| e | The measurement on files of the tenant's shape | How many kinds; forms in order; fields a form, roughly |
| f | Whether scanned text has to be measured | Whether scanned copies occur |
| g | The signing platform's stamp and audit trail in a typed envelope | Which signing platform |

**What does not wait:** the fixed tool and its words, the first measurement, the columns,
the lookup, the tests with hostile hints, the pane.

## 14. Questions for the owner

1. May a form stand more than once in an envelope type (part 3, c)?
2. May a definition's name change once values are stored under it (part 5)?
3. Values a form's definitions do not name: not recorded, or a second reading as a general
   form (part 4)?
4. The first measurement now, on made-up shapes, for about $1.05 (part 9), or only once
   the tenant's kinds are known?
5. Widenings 1 to 9.
