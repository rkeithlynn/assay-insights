# Envelope types: the brief before their design (2026-12-22)

**For the owner's decision. No code, no migration and no billed call was made for it.**
Parts 1 to 4 are the record, gathered in one place and unchanged. Part 5 tests the owner's
three leanings of 2026-12-22 against that record. Part 6 is Claude's recommendation on
questions 2, 3 and 5 of the list of 2026-12-22. Part 7 says where a leaning changes a
recorded answer, and part 8 what is still needed from the owner.

**In short.**

- **Question 2: one model with two levels, yes, with one correction.** What the demo
  built as a "document type" behaves as an envelope type in three of its four tables (it
  is assigned to a whole document, and its ignored reasons are a policy for that
  document). Only its field list is a form's. So the demo's types become the forms, and
  their assignments and ignored reasons move up to the envelope type.
- **Question 3: a tenant's field definitions are shared across its types and carry the
  kind, yes.** The three measurements say why: over names that come from definitions the
  list path was exact, over free labels it was wrong in about a third of the answers, and
  every miss was two labels for one thing. A field of a type is then searchable by its
  definition from the day a document is extracted under it.
- **Question 5: fields by definition before recognition, yes**, working first on types an
  admin assigns. Recognition comes last, and learns from the documents admins assigned.
  One recorded answer waits for it: "no split call for a matched type" (answer 2).

## 1. The requirements, as recorded on 2026-12-05

| # | Requirement |
| --- | --- |
| R1 | An envelope is one uploaded PDF. Tenants process their own sets of envelopes, and not all are loan contracts |
| R2 | An envelope type is the tenant's own data: a title; a code of up to 10 capital letters and digits, unique in the tenant, never changed or reused once a document is stored under it; the forms expected; and for each form its fields: name, kind, required or optional (optional unless marked), and a short hint. Values stay stored as text |
| R3 | The system recognises an envelope's type in code, with no model call. Signals: a fingerprint of each form's own printed text without the pieces drawn out of place, the form titles in order, a form number printed on the page, pages a form and in total as ranges, and the signing platform. With scoring, a threshold, and evidence codes for why a type matched or none did |
| R4 | An envelope of no known type is listed as unknown for the tenant's admin to review |
| R5 | Teaching by example: from a document's panel the admin saves it as a new type, or adds it to an existing type. The system takes the signals from that document; the admin gives the title and code |
| R6 | Names and hints are the tenant's data. They reach a model only as data and can never change instructions. With limits, and tests with hostile hints |
| R7 | A review policy for each type: for each reason a document was set to `needs_review`, optionally narrowed to one form or one field, whether future envelopes of this type must be reviewed. A waived reason is still stored and shown. Each document records which policy and version waived it. Creating or changing a policy writes audit rows. A document changed after signing and a scan hold can never be waived |
| R8 | A required field that is missing sets `needs_review` under a new code |
| R9 | The portal: the document details panel becomes a pane that slides out from the right. On a `needs_review` document a button adds or maintains the envelope type, lists the reasons that set this document to review, and gives a choice beside each. The list gains a filter for unknown envelopes |

Built of these so far: R9's pane (deployed 2026-12-06), and the demo slice of part 4.

## 2. The owner's 14 answers, as recorded on 2026-12-06

| # | Answer |
| --- | --- |
| 1 | Its own build step straight after step 6; section 1 amended to bring tenant-defined envelope types and the review policy into scope |
| 2 | A matched type's forms take their pages from the type, with no split call; unclaimed pages go through today's split |
| 3 | The five built-in form types stay for unknown envelopes |
| 4 | A tenant may mark a field sensitive (add only; built-in masking cannot be removed); a field's kind may be percent |
| 5 | A policy for each type only; the platform's ceiling is the never-waivable list; no tenant-wide policy |
| 6 | A waived document is `ready`; a flagged value stays marked and is left out of search and AI answers |
| 7 | A master role sees counts and state codes only; a platform audit row holds IDs, versions and reason codes; the tenant's own audit row may hold the type's code |
| 8 | Signals in the tenant's bucket; the worker's new permission reads its own tenant's type objects only; listed for decision with the build |
| 9 | The companion file does not name a type |
| 10 | A type may say "a digital signature is expected" and "an audit trail is expected"; one missing sets `needs_review` under its own code |
| 11 | Stipulations deferred. (The spec of the same day replaced this: a type may list the supporting file types it expects, section 8a) |
| 12 | "Process again" applies the type's and policy's current version to the new attempt |
| 13 | A policy cannot waive a missing required field: the field is made optional instead |
| 14 | **Never waivable:** changed after signing, a scan hold, `envelope_ids_disagree`, `signers_disagree`, `no_text`, `pages_unread`, `validation_failed`, `extraction_incomplete`, `page_text_truncated` (the system did not finish its own work, or the parts do not belong together). **Waivable:** `signature_unchecked`, `signing_times_disagree`, `low_split_confidence`, a field not grounded |

Added to the lists since, each by the owner: never waivable,
`supporting_file_hash_mismatch`; waivable, `another_label`, `role_term_differs` and
`value_beside_a_blank` (all 2026-12-06).

Rules recorded elsewhere that a design must keep:

- **Evidence holds codes and never a tenant's wording**, also when form types become a
  tenant's data (working rules, 2026-12-04).
- **A tenant's definitions are data**: validated and length-limited, never able to change
  the instructions, the output rules or which tenant's content is read (2026-11-30).
- **Every field is optional** unless a type says it is required (2026-11-30, 2026-12-03).
- **A value kind's stored form does not change without a decision**; the typed columns are
  derived from the stored text (2026-11-30, 2026-12-21).
- Field names must come from definitions; a service's own boilerplate pages are a kind to
  recognise and not extract; a title with a word before it is what a tenant's hints answer;
  a tenant's own date order replaces the stack's default (all recorded against "the
  tenant-level phase", 2026-11-30 to 2026-12-01).

## 3. Section 1's scope and the build step's number, as shown on 2026-12-06

**It was not only shown: it is in BUILD_SPEC.md since that day** (commit `8311b1d`, "Spec:
envelope types (build step 7), supporting files linked from the companion file (version
2), and the owner's answers of 2026-12-06"). Item 6 of the list of 2026-12-22 said it was
still to be approved; that was wrong. As it stands on `main`:

- **Section 1, goal 10:** "A tenant admin can define envelope types (the forms expected;
  each form's fields with kind, required and sensitive marks, and hints; the supporting
  file types expected), teach them by example, and set a review policy for each type
  within a platform list of reasons that can never be waived. Envelopes of no known type
  are found by a filter in Ingestion history."
- **Section 1, out of scope:** "tenant custom field definitions" is gone from the list. "A
  separate review queue screen" is still out of scope.
- **Section 12, the build order:** "7. Envelope types: tenant-defined types, recognition,
  extraction by definition, the review policy (section 14, "Envelope types")." Then 8, AI
  questions with citations and the PDF viewer; 9, supporting files and the two fraud
  scores; 10, the acceptance checks.
- **Section 14, "Envelope types and supporting files (owner, 2026-12-06)":** the 14
  answers, as rules.

Three things in the records do not match that numbering, and none changes the spec:

1. CLAUDE.md's progress table still reads "7-9: Not started", in the numbering of before
   2026-12-06.
2. The branches `build-step-7` and `build-step-8` were the demo's heads (document types;
   the query and the Ask page), not the spec's steps 7 and 8. Both are merged.
3. Parts of two steps exist: the demo's document types (a slice of step 7) and the Ask
   page (part of step 8).

## 4. The demo's document types, as built (migration `0026`, 2026-12-07)

**Four tables**, each with `tenant_id` and forced row-level security. `app_tenant` reads
and inserts each, updates by column only, and deletes nothing.

| Table | Columns | What `app_tenant` may update |
| --- | --- | --- |
| `document_types` | `id`, `tenant_id`, `code` (1 to 10 capitals and digits, unique in the tenant), `title` (1 to 80 characters), `title_hints` (at most 5), `status` (`active`, `retired`), `created_by`, `created_at`, `updated_at` | `title`, `title_hints`, `status`, `updated_at`. **Never `code`** |
| `document_type_fields` | `id`, `tenant_id`, `type_id`, `name` (1 to 60), `kind` (`text`, `date`, `amount`, `number`, `code`, `percent`), `required` (false unless set), `hint` (at most 120), `position`, `created_at`, `retired_at` | `retired_at`: a field is retired and a new row inserted |
| `document_type_reasons` | `id`, `tenant_id`, `type_id`, `reason` (one of the seven a type may ignore, held by a check), `created_by`, `created_at`, `retired_at` | `retired_at` |
| `document_type_assignments` | `id`, `tenant_id`, `document_id` (one row a document), `type_id`, `assigned_by`, `assigned_at` | `type_id`, `assigned_by`, `assigned_at` |

- **The worker** reads none of the four. `pipeline.worker_document_type()` (owned by
  `pipeline_lookup`, EXECUTE for `app_worker`) answers a bound session with its document's
  active type: the type's ID, the names of its required fields, the reasons it ignores.
- **At the worker's last step** (`embed.by_type`): a required field that no stored
  field's name or label matches is `required_field_missing`; a reason the type ignores is
  recorded as ignored and does not send the document to review. Matching is by words, in
  code: a stored name or label must hold every word of the required field's name.
- **Routes** (`routes/doctypes.py`): `GET` and `POST /document-types`,
  `PUT /document-types/{id}`, `PUT /document-types/{id}/ignored-reasons`,
  `GET` and `PUT /documents/{id}/type`, `POST /documents/{id}/type/apply` (applies the
  type to a document that needs review, with no model call).
- **Limits** (`assay_schemas.doctypes`): 50 types a tenant, 40 fields a type, 5 hints;
  letters, digits, spaces and `- ' & . , / ( )` only.
- **The ceiling** is in code and in the database: seven reasons may be ignored; the never
  list and `required_field_missing` cannot be stored.
- **Portal:** Document types on Settings; a Document type section in the document's pane
  (assign, a suggestion by title made in code, the expected fields found or not, the
  reasons ignored, "Ignore review reasons for this type").
- **Audit** (category `document`): `document_type_created`, `_changed`,
  `_reasons_changed`, `_assigned`, `_applied`. Each names the type by its code.

**What it is, in the terms of R1 to R9:**

| Part of the demo | Which level it really is |
| --- | --- |
| The code, by R2's own rule | The envelope type's |
| The assignment: one type for the whole document | The envelope's |
| The ignored reasons | The envelope type's policy (answer 5), without R7's narrowing to a form or a field |
| The field list | A form's (R2), but flat: no form under the type |
| The title hints | A form's, or the envelope's first form's |

**What it does not have:** forms under a type; versions (R7 and answer 12 need them);
a sensitive mark (answer 4); extraction by definition (the fields are compared with what
was extracted anyway); recognition, signals and the unknown filter (R3, R4); teaching by
example (R5); the expected signature, audit trail and supporting files (answers 10, 11).

**Two mismatches to settle with the design:**

1. **A demo field's kind may be `number`; a stored field's kind is `integer`** (migration
   `0031`). The six stored kinds are the contract.
2. **A type's code is in audit rows that both master roles read** (the row's label and
   its detail). Answer 7 says a platform audit row holds IDs, versions and reason codes,
   and "the tenant's own audit row" may hold the code. There is one audit log, and master
   roles read every row of it. Which the owner meant is not clear from the record.

## 5. The three leanings, tested

### A. One model with two levels: the demo's document types stay as the forms; an envelope type is an ordered set of them

**For it.**

- R2 and R3 already speak in two levels: "the forms expected; and for each form its
  fields", and "a fingerprint of each form's own printed text ... the form titles in
  order ... pages a form and in total as ranges". An ordered set of forms, each with a
  page range, is that structure.
- **Forms do recur across envelope kinds.** The owner's own samples show it in kind: an
  e-signing service's audit trail and its standard disclosure pages follow whatever was
  signed. Defined once, such a form is recognised and handled the same way everywhere
  ("a page kind to recognise and not extract" becomes a form with no fields).
- **The built-in forms fit the same shape.** If an envelope type's set may name a
  built-in form, then "an audit trail is expected" (answer 10) is the built-in audit
  trail in the set, marked expected, and needs no setting of its own.
- **The evidence rule needs a code at the form level anyway.** The split's evidence
  records the type a page was given and kept, as codes. Once a tenant's forms exist,
  that code must be the form's own, never its title. So a form keeps the demo's code.

**Against it, or what it costs.**

- **The demo's rows are not forms as they stand** (the table in part 4). Three things
  move up to the envelope type: the assignment, the ignored reasons, and R2's code for
  the envelope. In dev every demo type is made-up data, so the move loses nothing real:
  each demo type becomes a form, and an envelope type of one form with the same title.
- **A shared form changes every envelope type that uses it.** A field made required in
  the form is required in each of them. The screen must say which envelope types a change
  reaches before it is saved, and versions must follow: a new version of a form is a new
  version of each envelope type that holds it.
- **Two codes for the tenant to give** (a form's and an envelope type's), under one rule
  and one namespace, so that a code in a log or an audit row is never ambiguous.
- **Not known without the first tenant's envelope kinds:** how often its own forms recur
  across kinds. If almost never, the second level still costs little (an envelope type of
  one form is the simple case), which is why the recommendation does not wait for them.

### B. A tenant's field definitions are shared across its types and carry a kind, so one "maturity date" is one field everywhere

**For it: the three measurements of 2026-12-22** (made-up documents; 480 calls).

| Field list the plan chose from | Right results, the model in use | A wrong field chosen |
| --- | --- | --- |
| 48 fields, six label families for the same things (free labels) | 54 of 80 | never |
| The same, in the yes-or-no form | 39 of 80 | never |
| 23 built-in fields and the signed date (names from definitions) | **100 of 100** | never, where the list could answer. On two questions that no listed field covers, the model in use never used another field (20 answers); Claude Sonnet 4.6 did once of two |

- Nearly every miss of the first two was a second label for the same thing left out (50
  of 52 field choices missed, and 55 of 58: "Final Payment Date" and "Due Date" for a
  maturity; "Annual Percentage Rate" for an interest rate). **Fields that belong to one
  type each would bring that back, one level up:** two
  types' "Maturity date" and "Final payment date" would again be two fields that a
  question must join by judgement.
- **A shared definition makes that judgement once, by a person:** the admin decides that
  the two are one field.
- **The kind belongs to the definition.** The typed columns are derived from a stored
  value's kind. One field with two kinds could not be compared or sorted.
- **Sensitive is simpler and safer on the definition** (answer 4): a field marked
  sensitive is masked in every form.

**What has to stay with a form's use of a field, not the definition:** whether it is
required (R2, answer 13), its position, and its hint (where the value stands differs from
form to form).

**What it costs, and the limits it needs.**

- **A definition's kind never changes once a value is stored under it**, as a code never
  changes. A wrong kind is a new definition and the old one retired.
- **A stored field must name its definition**, by ID. Today `extracted_fields.field` is
  a name and the label is the model's wording. That is one column, one more INSERT column
  for `app_worker`, and the definition's ID on the tenant's read path: each for decision
  with the build.
- **A tenant can join two things that are not the same** (one "Date" for every date).
  The list page then mixes them. What is already decided helps: the page shows which
  fields were treated as the asked thing.
- **One question for the owner:** whether a tenant's form may use the platform's own
  field definitions (a loan number, a loan amount) beside the tenant's. Claude's view:
  yes. The narrow list path being built covers exactly the built-in fields, so a tenant's
  note that stores its amount under the same definition is covered by the same question
  with no second mechanism.

### C. Fields by definition come before automatic recognition, working first on types an admin assigns

**For it.**

- **Assignment by an admin exists and works** (the demo), with a suggestion by title made
  in code.
- **List answers, the present priority, depend on defined fields and not on
  recognition.** A document extracted under a definition is covered the same whether a
  person or a rule chose its type.
- **Recognition has nothing to learn from yet.** Its thresholds are to be set from
  measurement on files shaped like the tenant's, and the volume before go-live is under
  500 documents. **Every assignment an admin makes is a labelled example.** Recorded from
  the first slice, they are what recognition is later taught and measured with: teaching
  by example (R5) and assignment become one act.
- **A wrong recognition is worse than none**: it would extract under the wrong
  definitions with no person in between.

**Against it, or what it costs.**

- **Answer 2 waits.** "A matched type's forms take their pages from the type, with no
  split call" needs something to say which pages are which form. With an assigned type
  and no fingerprint, the split runs as today and its parts are placed in the type's
  forms in code: in the set's order, by each form's title hints and page range. Pages no
  form claims stay what the split made them. So the saving of a split call arrives with
  recognition, not before.
- **Extraction by definition needs the type before the extract step.** An admin assigns
  after the first processing, so the definition applies at "Process again" (measured at
  about a quarter of a cent a document on the model in use). **An option to decide:**
  the admin chooses an envelope type for a whole batch at upload. Answer 9 keeps the type
  out of the companion file; a choice on the Upload screen is not the companion file.
- **The unknown filter (R4) waits too**, or starts as "no type assigned", which is the
  same list until recognition exists.
- **A billed measurement comes before extraction by definition** (the fixed tool with the
  tenant's names and hints as data), on made-up files, told beforehand.

## 6. Recommendation on questions 2, 3 and 5

### Question 2: document types and envelope types, one thing or two

**One model, two levels, with the demo's tables kept and regrouped.**

| Thing | What it is | From the demo |
| --- | --- | --- |
| **Field definition** | The tenant's: a name, a kind (one of the six stored kinds), a sensitive mark. Its ID is its identity; its kind never changes | New. The demo's field rows become uses of definitions, one definition for each distinct name and kind; `number` becomes `integer` |
| **Form** | The tenant's: a code, a title, title hints, and its uses of field definitions (required or optional, position, hint). The built-in forms are forms too, with reserved codes | `document_types` and `document_type_fields`, renamed in meaning only |
| **Envelope type** | The tenant's: a code, a title, an ordered set of forms (each expected or optional, with a page range), the pages in total, and the policy | New, with `document_type_reasons` as the start of its policy |
| **A document's envelope** | Which envelope type, at which version, and how it came to be: assigned by an admin, chosen at upload, or recognised | `document_type_assignments`, by attempt |

- **Versions from the first slice**, as whole numbers at each level: a document's attempt
  records the envelope type's version, which records its forms' versions. R7 and answer
  12 need them, and adding them later would leave documents with no version to point at.
- **Required stays with the form's use of a field.** An envelope type cannot make a
  shared form's field optional for itself in the first version; the way is a second form.
  A known limit, stated on the screen.
- **The policy stays at the envelope type** (answer 5), narrowed by form and by field as
  R7 says. A form carries no policy.

### Question 3: what a field of a type is for list answers

- **A field of a type is a use of one of the tenant's field definitions.** Two types that
  mean the same thing use the same definition.
- **A value is stored under its definition when it is extracted by definition.** From
  then on the list path names that field by the definition, as it names a built-in field
  today, and the page's "not covered" count shrinks by those documents.
- **Not searchable by definition: a document that was only matched after the fact.** The
  demo's matching by words is good enough to say a required field is present; it is the
  same judgement on labels that the measurements found unreliable, so list answers do not
  rest on it. Such a document is covered after "Process again" under its type.
- **The signed date stays a built-in field** of every document with an audit trail,
  whatever its type.

### Question 5: the slices' order

| # | Slice | What a tenant gets | Waits on |
| --- | --- | --- | --- |
| 1 | The model: field definitions, forms, envelope types, versions; the demo's rows moved; an admin assigns an envelope type; examples recorded. Behaviour otherwise as the demo's | Settings for fields, forms and envelope types; the same checks as today | The owner's answers to this brief |
| 2 | Extraction by definition for an assigned type; the split's parts placed in the type's forms in code; values stored under their definitions | A typed document's values under the tenant's own field names, every time | The first tenant's envelope kinds; a billed measurement on made-up files |
| 3 | List answers over the tenant's definitions | List, count and filter questions that cover typed documents | The narrow list path, which is built first |
| 4 | Required fields by definition; the review policy by reason, form and field, with versions and audit rows (R7, R8) | Review only where the tenant wants it | Slice 2 |
| 5 | Recognition from the recorded examples, its evidence codes, the unknown filter; no split call for a matched type (R3, R4, answer 2) | Types applied with nobody assigning them | Enough assigned examples; thresholds from measurement |
| 6 | What a type expects besides its forms: a signature, an audit trail, supporting file types (answers 10, 11) | A missing one sets review under its own code | Supporting files are build step 9 |

- **Each slice is deployed and checked by itself**, as the heads are.
- **R5 changes shape in slice 1, and gets better for it:** "save as a new type" proposes
  a definition from the document itself (its titled parts as forms, its stored labels as
  candidate fields for the admin to accept, rename or join to an existing definition).
  The signals are taken from the same examples in slice 5.

## 7. Where a leaning changes a recorded answer

| Recorded | Under the leanings | For the owner |
| --- | --- | --- |
| R2: an envelope type has a code | A form has a code too | Confirm, with one rule and one namespace for both |
| R2: fields belong to a form | A form uses the tenant's shared definitions | Confirm |
| R5: the admin saves a document as a new type, and the system takes the signals | Slice 1 records the example and proposes the definition; signals in slice 5 | Confirm |
| Answer 2: no split call for a matched type | True from slice 5, or for a type chosen at upload; before that the split runs and its parts are placed in code | Confirm, and say whether a type may be chosen for a batch at upload |
| Answer 4: a tenant may mark a field sensitive | The mark is on the shared definition, so it holds in every form | Confirm |
| Answer 7: what an audit row may hold | Unchanged, but unclear today (part 4, mismatch 2) | Say which was meant |
| Answer 13: a missing required field is not waivable; the field is made optional | "Required" is a form's; an envelope type cannot relax a shared form | Accept the limit, or ask for an override |
| The plan's tables of 2026-12-05 (`envelope_types`, `envelope_type_versions` with the definition as one document) | Rows at three levels, grown from `0026` | Nothing to decide now: the design shows it |

Nothing in R1, R4, R6 to R9, or answers 1, 3, 5, 6, 8 to 12 and 14 changes.

## 8. Still needed from the owner

1. **The first tenant's envelope kinds** (to come separately), in counts and kinds only:
   how many kinds; for each, its forms in order, pages a form, the signing platform, and
   whether scanned copies occur. Three things to look for in them: which forms recur
   across kinds; whether a form's page count is fixed; whether each form has a title of
   its own on its first page.
2. The confirmations of part 7.
3. Whether a tenant's form may use the platform's own field definitions (part 5, B).
4. Whether `number` becomes `integer` in the definitions (part 4, mismatch 1).

**Widenings the design will bring, each stated for decision when it is built:** new
tenant tables with their grants; a wider lookup for the worker (its document's forms,
fields and policy, as fixed keys and codes); one more column on a stored field and the
worker's INSERT on it; the definitions on the tenant's read paths; a tenant's names and
hints sent to the model as data (R6); and, with recognition, the worker's read of its own
tenant's signal objects (answer 8).
