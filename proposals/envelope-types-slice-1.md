# Envelope types, slice 1: the model (design, 2026-12-22)

**Approved by the owner on 2026-12-22, with the changes of part 14, which holds where it
and the parts before it differ.** As first written: a proposal for the owner's decision. No
code, no migration and no billed call was made for it. It follows `proposals/envelope-types-brief.md` and the owner's answers of
2026-12-22 on it. **Confirming the brief approved no widening: every one is listed in
part 9, each for its own decision.**

**What slice 1 is.** The tables for field definitions, forms and envelope types, with
versions; the demo's rows moved into them; an admin assigns an envelope type to a
document, or a type is chosen for a batch at upload; every assignment recorded as an
example. **What a document's type does to it is as the demo's does today**: a required
field that is missing is a reason for review, and the reasons the type ignores do not send
the document to review. Nothing changes in what a model is asked, and no model is called.

**What slice 1 is not.** Extraction by definition (slice 2), list answers over a tenant's
fields (3), the policy by form and field (4), recognition (5), expected signatures and
supporting files (6).

## 1. The owner's answers this design is built on (2026-12-22)

| What | Answer |
| --- | --- |
| A form has a code | Yes. One rule and one namespace for forms and envelope types. Built-in forms keep reserved codes that a tenant cannot take |
| A form uses the tenant's shared field definitions | Yes |
| R5 as the brief reshapes it | Yes: slice 1 records the example and proposes the definition; signals come with recognition |
| Answer 2 | A type may be chosen for a batch on the Upload screen, and the document records that origin. **The split still runs** for it. No split call is skipped before recognition exists |
| Answer 4 | The sensitive mark is on the shared definition and is add-only |
| Answer 7 | The stricter reading: a type's code is the tenant's wording. An audit row holds the type's ID and version. The code is shown only when a tenant's own user reads the row, never to a master role |
| Answer 13 | The limit is accepted: no override of a shared form's required mark in the first version. The screen says so. An override is an open item |
| The platform's own field definitions | A tenant's form may use them, read-only |
| `number` | Becomes `integer` |
| The first tenant's envelope kinds | Slice 1 does not wait for them. Slice 2 does |

## 2. The tables

Eleven tables (ten as first proposed: the one table of versions became two, part 14). Each
has `id`, `tenant_id` and forced row-level security, as every tenant table has.
**Nothing is ever deleted and no code, kind or key is ever changed in place.**

| Table | What a row is | Main columns |
| --- | --- | --- |
| `type_codes` | A code a tenant has taken, for a form or for an envelope type. Insert-only: a code is never changed, freed or reused | `code` (1 to 10 capitals and digits), `kind` (`form`, `envelope`); unique on tenant and code |
| `field_definitions` | One field of the tenant, shared by every form that uses it | `name` (1 to 60), `kind` (one of the six stored kinds), `sensitive`, `status` (`active`, `retired`), who and when |
| `form_types` | A form (the demo's `document_types`) | `code`, `status`, `version` (its current one). **Its title and title hints are in its versions** (part 14) |
| `form_type_fields` | A form's use of a field, from one version until another | `form_type_id`, `definition_id` or `platform_field` (exactly one), `required`, `hint` (at most 120), `position`, `version_from`, `version_to` |
| `envelope_types` | An envelope type | `code`, `status`, `version` (its current one). **Its title and total pages are in its versions** (part 14) |
| `envelope_type_forms` | A form's place in an envelope type, from one version until another | `envelope_type_id`, `position`, `form_type_id` with `form_version`, or `built_in_form` (exactly one), `expected`, `pages_min`, `pages_max`, `version_from`, `version_to` |
| `envelope_type_reasons` | A reason for review the envelope type ignores (the demo's `document_type_reasons`) | `envelope_type_id`, `reason` (one of the seven a type may ignore, held by a check), `version_from`, `version_to` |
| `form_type_versions` | One row for each version of a form: what that version says of the form itself, who made it and when. Insert-only | `form_type_id`, `version`, `title` (1 to 80), `title_hints` (at most 5), `created_by`, `created_at` |
| `envelope_type_versions` | The same for an envelope type. Insert-only | `envelope_type_id`, `version`, `title`, `pages_min`, `pages_max`, `created_by`, `created_at` |
| `document_envelopes` | A document's envelope type as it stands (the demo's `document_type_assignments`) | `document_id` (one row a document), `envelope_type_id`, `origin` (`assigned`, `upload`; `recognised` from slice 5), `assigned_by`, `assigned_at` |
| `envelope_type_examples` | A document that was given this type by a person. Insert-only: what recognition is later taught with | `envelope_type_id`, `document_id`, `attempt`, `origin`, `added_by`, `added_at` |

And one column on an existing table: **`batches.envelope_type_id`**, empty unless a type
was chosen for the batch at upload.

**Points of the design.**

- **One namespace for codes.** A form and an envelope type each point at their row of
  `type_codes`, so a tenant can never give one code to both, and a retired type's code
  stays taken.
- **Reserved codes.** The built-in forms keep the codes they have (`loan_application`,
  `paystub`, `id_document`, `audit_trail`, `general_form`). A tenant's code is capitals and
  digits only, so it can never equal one. **Proposed besides:** `type_codes` also refuses
  the three codes that read the same without the underscore and in capitals (`PAYSTUB`,
  `IDDOCUMENT`, `AUDITTRAIL`), so that a code in a log never reads as a built-in form.
- **A built-in form may stand in an envelope type's set** (`built_in_form`): the audit
  trail, an identity document. It has no version of the tenant's.
- **The platform's field definitions are not rows.** A form names one by its fixed name
  (`platform_field`: `loan_amount`, `loan_number`, ...), held by a check to the list the
  built-in forms have today, each with its one kind. Read-only to the tenant by
  construction: there is nothing to change. **Why no table:** a table of platform fields
  would be the second table with no `tenant_id`, beside `ai_models`. A name the built-in
  forms mask stays masked wherever it is used.
- **A definition's kind never changes** once made (`kind` is in no UPDATE grant). A wrong
  kind is a new definition, and the old one retired.
- **`sensitive` is add-only**: a trigger refuses true going back to false, for every role.
- **A definition's name is unique among the tenant's active definitions**, compared
  without case or spacing, and is never the name of a platform field.
- **Required, position and hint belong to a form's use of a field**, not to the
  definition.
- **No override of a shared form's required mark** (answer 13). An envelope type that
  needs the field optional uses another form. The screen says so beside the mark. **Open
  item, recorded: an override for one envelope type.**

## 3. Versions

- A form and an envelope type each have a `version`, a whole number from 1.
- **Saving a form** makes its next version: the uses of fields that changed are closed
  (`version_to`) and new ones opened (`version_from`). A row is never changed otherwise.
- **A new version of a form is a new version of every envelope type that holds it**, in
  the same transaction: that envelope type's row for the form is closed and a new one
  opened with the new `form_version`. So an envelope type's version names exactly one
  version of each of its forms.
- **Before a form is saved the screen names the envelope types the change reaches.**
- Saving an envelope type (its title, its forms, its pages, its ignored reasons) makes its
  next version.
- **A document records what was applied to it.** The worker's last step already writes the
  type's ID into its event; it will write the envelope type's ID and version there. IDs
  and numbers. "Process again" applies the current version to the new attempt (answer 12),
  and the earlier attempt's event keeps the version it had.
- A table of what each attempt was judged by, reason by reason, comes with the policy
  (slice 4): it needs a grant for the worker, which slice 1 does not.

## 4. The migration (`0032`) and the demo's rows

1. Creates the ten tables, their checks, policies and grants, and `batches.envelope_type_id`.
2. **Moves the demo's rows.** `migrator` sees no tenant's rows, so for these statements it
   gives itself read policies on the four demo tables and write policies on the new ones,
   **and drops every one of them before it ends** (as `0013`, `0028`, `0029` and `0031`
   did; a test holds that none is left and that row-level security was never switched
   off).

   | The demo's | Becomes |
   | --- | --- |
   | A `document_types` row | A form with the same ID, code, title, hints and status, at version 1; **and an envelope type** of that one form, with the same title and a code of its own (below) |
   | Its `document_type_fields` rows that are not retired | One field definition for each different name and kind in the tenant (`number` becomes `integer`), and the form's uses of them, from version 1 |
   | Its `document_type_reasons` rows that are not retired | The envelope type's ignored reasons, from version 1 |
   | A `document_type_assignments` row | The document's `document_envelopes` row, origin `assigned`, with who and when as they were; and an example |
   | Retired field and reason rows | Not moved: they applied to nothing any more |

   - **The envelope type's code.** The demo's code stays with the form, because the
     evidence rule needs a code at the form level. One namespace means the envelope type
     cannot have the same code. **Proposed:** the migration gives it the form's code with
     `E` put before it where that is 10 characters or fewer and free, and otherwise `E`
     and a number; the admin sees it on the screen and may not change it. **Or the
     other way round, if the owner prefers:** the envelope type keeps the demo's code and
     the form gets the new one. Dev holds only made-up types.
3. Replaces `pipeline.worker_document_type()` with `pipeline.worker_envelope_type()`: for
   a bound worker session, its document's active envelope type, its version, the names of
   the required fields of its forms, and the reasons it ignores. The same owner, search
   path and grant as its predecessor.
4. Drops the four demo tables and the old function.
5. Writes one line a tenant into its own log, counts only: how many types, fields and
   assignments it moved.

- **Until `0032` is in**, the worker's last step fails (it calls the new function) and the
  Settings and document pane sections fail. Wake runs the migration straight after the
  update: upload nothing in between.
- **A downgrade** puts the four demo tables back and moves the rows back. **The database
  refuses it** while any envelope type has more than one form, or any form uses a
  platform field: the demo's tables cannot hold either.

## 5. Routes

Tenant admins, own tenant, unless said. Every refusal is a short code and repeats nothing
that was sent.

| Route | What |
| --- | --- |
| `GET /field-definitions` | The tenant's definitions, and the platform's by name and kind. Tenant members |
| `POST /field-definitions`, `PUT /field-definitions/{id}` | Make one; change its name, mark it sensitive, retire it. Never its kind |
| `GET /forms`, `GET /forms/{id}` | The forms, a form with its fields at its current version. Tenant members |
| `POST /forms`, `PUT /forms/{id}` | Make one; change its title, hints, status and fields: a new version |
| `GET /forms/{id}/used-by` | The envelope types a change to this form reaches |
| `GET /envelope-types`, `GET /envelope-types/{id}` | The envelope types; one with its forms and ignored reasons. Tenant members |
| `POST /envelope-types`, `PUT /envelope-types/{id}` | Make one; change its title, forms, pages and status: a new version |
| `PUT /envelope-types/{id}/ignored-reasons` | The reasons it ignores: a new version |
| `POST /envelope-types/proposal` | From a document: a proposed definition, built in code from what the document's content attempt stores (its parts as forms, a general form's extracted title as the form's title, its fields' labels as candidate fields with a kind). **Writes nothing and calls no model.** The admin edits it and saves through the routes above |
| `GET /documents/{id}/envelope` | The document's envelope type, how it came to have it, a suggestion by title (in code, as today), the expected fields found or not, the reasons ignored. Tenant members |
| `PUT /documents/{id}/envelope` | Assign or clear. Records an example |
| `POST /documents/{id}/envelope/apply` | Apply the type to a document that needs review, with no model call (as today's `type/apply`) |
| `PUT /batches/{id}/envelope-type` | Choose or clear a type for an open batch. **Tenant admins only** (owner, 2026-12-22) |
| `GET /documents` | One more filter: an envelope type, or "none assigned" (the start of R4's list of unknown envelopes) |

**The demo's seven `/document-types` and `/documents/{id}/type` routes go** in the same
deploy: the portal and the API move together.

**Limits** (as the demo's, with two new): 50 forms and 50 envelope types a tenant; 200
field definitions a tenant; 40 fields a form; 20 forms an envelope type; 5 title hints;
the same characters as today (letters, digits, spaces and `- ' & . , / ( )`).

## 6. Screens

- **Settings** (tenant admins): "Document types" becomes three panels.
  - **Fields**: the tenant's definitions (name, kind, sensitive, where used), and the
    platform's own, shown as such and not editable.
  - **Forms**: code, title, hints, and the fields each uses, with required and hint.
    Saving a form that an envelope type holds first says which envelope types the change
    reaches. Beside "required": "This applies in every envelope type that uses this
    form."
  - **Envelope types**: code, title, the forms in order (a tenant's or a built-in one,
    expected or optional, pages), the reasons ignored.
- **The document's pane**: "Document type" becomes "Envelope type": the type and how the
  document came to have it (assigned by whom, or chosen at upload), assign and clear, the
  suggestion, the expected fields found or not, the reasons ignored, and **"Save as a new
  envelope type"**, which opens the proposal for the admin to edit.
- **Upload**: an optional "Envelope type" for the batch, among the active types. The
  batch's documents show it from the start.
- **Ingestion history**: a filter "Envelope type", with "None assigned".
- No master screen shows any of it.

## 7. Audit events, and what changes in the demo's five

**New rows hold IDs, versions, counts and reason codes, and no word of the tenant's**: no
code, no title, no name of a field, and an empty target label.

| Action (category `document`) | Target | Detail |
| --- | --- | --- |
| `field_definition_created`, `field_definition_changed` | The definition's ID | Its kind; sensitive and status, before and after. **Never its name** |
| `form_created`, `form_changed` | The form's ID | Its version; how many fields and how many required; how many envelope types the change reached |
| `envelope_type_created`, `envelope_type_changed` | The envelope type's ID | Its version; how many forms |
| `envelope_type_reasons_changed` | The envelope type's ID | Its version; the reason codes added and removed |
| `envelope_assigned` | The document's ID | The envelope type's ID and version before and after; the origin |
| `envelope_applied` | The document's ID | The attempt; the envelope type's ID and version; the reason codes ignored |
| `batch_envelope_chosen` | The batch's ID | The envelope type's ID before and after |

**The demo's five events** (`document_type_created`, `_changed`, `_reasons_changed`,
`_assigned`, `_applied`):

- **They are no longer written**: their routes go.
- **What they stored.** The first three have the type's code as the row's target label
  and under `code` in the detail. The last two have `code` in the detail (the last, in
  `before` and `after`).
- **What a master role sees of them today.** Audit history already shows any detail key
  that ends in "code" as `[redacted]`. **The target label is shown**: the code of a
  made-up type in dev, in the Target column and the CSV export.
- **The stored rows are not changed.** The audit log is insert-only for every role, and it
  stays so. **Proposed instead: the master read path never serves a target label for a
  target of the tenant's own wording** (`document_type`, and the new `field_definition`,
  `form` and `envelope_type`): Audit history and its export show the target's ID. A
  narrowing, at read, that also covers the rows already stored.
- **"Shown only when a tenant's own user reads the row":** no tenant screen reads audit
  rows today, and slice 1 adds none. A type's own page shows its history (who made each
  version, and when) from `type_versions`, in the tenant's own session, with the code
  beside it.

## 8. Tests

- **The database, as each role** (PostgreSQL 17): every new table has `tenant_id` and
  forced row-level security; the privilege matrix, column by column; no DELETE for anyone;
  a code is never changed and never reused, and one code cannot be a form's and an
  envelope type's; a reserved code is refused; a definition's kind cannot change;
  `sensitive` cannot go back to false; a use names exactly one of a definition and a
  platform field; a platform field outside the list is refused; an ignored reason outside
  the seven is refused; the lookup function answers only a bound worker session, for its
  own document.
- **The migration**: made-up demo rows in two tenants are moved exactly (each type, field,
  reason and assignment, `number` as `integer`, one definition for one name and kind); no
  temporary policy is left; row-level security is never off; nothing of one tenant lands
  in the other; the downgrade restores them and is refused where it must be.
- **Versions**: a changed form makes a new version of each envelope type that holds it
  and of no other; an earlier version can be read back whole; two saves at once do not
  make one version twice.
- **The routes**: the role matrix (admins, tenant users, both master roles, another
  tenant's admin: refused calls write nothing); every limit; a name or a hint with a
  character outside the list; the proposal writes nothing.
- **The worker**: with a type, the required-field check and the ignored reasons give what
  the demo's give for the same definition; the event carries the envelope type's ID and
  version; a document with no type is as it was.
- **Audit**: each event's row holds no code, title or name (a test plants distinctive
  ones and searches every row); a master role is served no label for these targets, for
  new rows and for a demo row stored before.
- **Isolation, in AWS** (the isolation Lambda, as the tenant's role): each new table
  shows no other tenant's rows; a type cannot be made for another tenant; a code never
  changes and nothing is deleted. They replace the demo's seven tests there.
- **The portal**: unit tests of the three panels and the pane's section; the rendered
  check at both widths for Settings, the pane, Upload and the history's filter.

## 9. Widenings, each for the owner's decision

| # | What | Who gains it |
| --- | --- | --- |
| 1 | Ten new tenant tables. SELECT and INSERT on each; UPDATE by column only (a title, a status, a `version`, a `version_to`, `sensitive`, an assignment's type and origin); no DELETE | `app_tenant` |
| 2 | SELECT on the columns the worker's function reads, with a read policy on each of those tables (as `0026` gave on the demo's) | `pipeline_lookup` (cannot sign in) |
| 3 | EXECUTE on `pipeline.worker_envelope_type()`, in place of `worker_document_type()`. It answers the names of required fields, as its predecessor does, and one number more: the version | `app_worker` |
| 4 | The worker's last event gains the envelope type's ID and version. No new column of the master step view | - |
| 5 | The definitions, forms and envelope types on new read routes | Tenant admins and tenant users, own tenant |
| 6 | **Choosing an envelope type for a batch at upload. Proposed: whoever opened the batch, a tenant user included.** Today only an admin gives a document a type. A user who chooses a type applies a policy an admin wrote; the user writes none. **The narrower way: admins only**, and a user's batch has no type until an admin assigns one | Tenant users, if the owner says so |
| 7 | `batches.envelope_type_id`, set while the batch is open | `app_tenant` (it writes batches today) |
| 8 | Ten new audit actions, with IDs, versions, counts and reason codes | Both master roles read them, as they read every audit row |
| 9 | The migration reads and writes tenants' rows under policies of its own, dropped before it ends | `migrator`, inside its one transaction |
| 10 | One more filter on `GET /documents`, and the envelope type's code and title on a document's row | Tenant members, own tenant |

**Narrowings in the same slice:** a master role is no longer served the label of a
tenant-worded audit target (part 7); the demo's seven routes and its function go.

**Not touched:** IAM, any endpoint, bucket, key or queue, any tenant stack, the storage
service. No model is called and nothing new is sent to one.

## 10. Existing assertions it will change

From reading; **the exact list comes from the build, and each is shown first.**

- The head revision; the count of tenant tables (33, less four, and ten); the privilege
  matrix; the lookup functions and the lookup owner's columns; `app_worker`'s grants.
- **Every test of the demo's document types** (`test_api_doctypes*`, the role matrix's
  rows for its routes, the worker's `by_type` tests, the migration `0026` tests, the
  isolation Lambda's seven tests and its count of 123): the routes, the tables and the
  function they hold are replaced.
- The portal's tests of the Document types panel and section, and the rendered check's
  expectations for Settings and the pane.
- The audit read path's tests, where they expect a target's label.

## 11. Questions

1. **Who may choose a type for a batch**: whoever opened it, or admins only (widening 6)?
2. **Which side keeps the demo's code**: the form (proposed), or the envelope type?
3. **The three look-alike codes** (`PAYSTUB`, `IDDOCUMENT`, `AUDITTRAIL`): refuse them?
4. **Old audit rows**: left as stored, with the label withheld at read (proposed)?
5. **The table names** as in part 2, or others?
6. Anything in the limits of part 5 to change?

## 12. What it costs to build and deploy

- One migration, the API, the worker, the portal, the isolation tests: every image
  rebuilds (the database package changes), as for `0031`.
- No billed call to build it. The isolation run costs what it costs today.
- **Slice 2 needs the first tenant's envelope kinds, and a billed measurement on made-up
  files before extraction by definition is applied: told first.**

## 13. Owed with migration `0032`, apart from envelope types (owner, 2026-12-22)

On the Head 17 report the owner accepted that the question's audit row holds no plan, for
that head, and asked for this to be proposed with `0032`, for decision then:

- **The audit row of a question (`chat_audit`) records that the answer was a list**, with
  the plan as codes: the IDs of the fields it named, each condition's comparison, whether
  it sorted and whether it asked for the first of the order. **No value**: not a value the
  plan compared with, and no row of the answer.
- What it would take: columns on `chat_audit` (a migration), written by the API as
  `app_tenant` under the table grant it holds. Whether a master role reads them is a
  widening to state then; today no master role, no lookup role and no view in schema
  `platform` reads `chat_audit` at all.
- Nothing of it is designed further here, and nothing is built.

## 14. The owner's answers and changes (2026-12-22)

**The six questions.**

| # | Answer |
| --- | --- |
| 1 | Choosing a type for a batch: **tenant admins only**. **Open item: tenant users may be allowed once recognition can check the choice** |
| 2 | The form keeps the demo's code; the envelope type gets the new one |
| 3 | The three look-alike codes are refused |
| 4 | Old audit rows stay as stored. **The master read path withholds the label, on the server, in Audit history and in its export** |
| 5, 6 | The table names and the limits as proposed |

**The ten widenings:** 1 to 5 and 7 to 10 approved as written; 6 approved for tenant admins
only, so no tenant user gains anything by it.

**Versions: an earlier version is read back whole.**

- **What a version says is stored by version, and nothing of it is changed in place.**
  - A form's title and title hints: its row of `form_type_versions`.
  - A form's fields, with required, hint and position: `form_type_fields`, by
    `version_from` and `version_to`.
  - An envelope type's title and its total pages: its row of `envelope_type_versions`.
  - An envelope type's forms, each with its order, whether it is expected, its own page
    range and the form's version: `envelope_type_forms`, by `version_from` and
    `version_to`.
  - The reasons an envelope type ignores: `envelope_type_reasons`, the same way.
- **To read version N of a type:** its version row N, and every range row with
  `version_from <= N` and (`version_to` empty or `version_to > N`).
- **What stays outside a version, and why.**

  | Column | Why it is not in a version |
  | --- | --- |
  | A type's `code` | It never changes, for any version |
  | A type's `status` (`active`, `retired`) | It says whether the type can be given to a document now. It is no part of what the type says of a document; retiring makes no new version, and is audited |
  | A type's `version` | It is the pointer to the current version |
  | A field definition's `name`, `sensitive` and `status` | A definition is shared by every form that uses it and has no versions. A form's version names its fields by the definition's ID, so an earlier version read back shows the definition's name of today. Its kind never changes and `sensitive` only ever becomes true. **Whether a name may change once values are stored under it is a question for slice 2** (owner); slice 1 stores no value under a definition |

- **The database holds the rules, for every role** (triggers; the API's checks are a
  second line):
  - a type is made at version 1;
  - a type's `version` changes only by rising by exactly one;
  - when a transaction ends, the type's current version has its row of versions, so no
    version is skipped and none is without its record;
  - a version row is written only for the type's current version, once, and is never
    changed (insert-only);
  - a range row is written with `version_from` equal to its type's current version and an
    empty `version_to`;
  - **`version_to` is set once, to its type's current version, and never changed
    afterwards**; nothing else of a range row is ever updated.

**Examples: a document later cleared or given another type does not teach its earlier
type.**

- `envelope_type_examples` is insert-only: it records that a person gave a document a
  type, and is the history. `document_envelopes` has one row a document: the type it has
  now, or none once it was cleared.
- **The rule for slice 5 (recognition): an example teaches only while the document's row
  of `document_envelopes` still names that example's envelope type.** That is a join of
  the two tables on document and envelope type; an example whose document was cleared or
  given another type has no such row and is left out. Nothing has to be deleted for it,
  and nothing is.
- A document given the same type again has two examples and counts once: recognition
  reads documents, not rows.

**For slice 2:** whether a definition's name may change once values are stored under it.

**As built** (2026-12-22, `head-20`; CLAUDE.md has the record).

- **Eleven tables, not ten**: the version rows are two tables of their own
  (`form_type_versions`, `envelope_type_versions`).
- **Seven grants and read paths beyond the ten of part 9, approved by the owner on
  2026-12-22:** EXECUTE for `app_tenant` on the six functions that hold the version rules;
  who made a version and who gave a document its type, for tenant admins; the proposal
  route behind "Save as a new envelope type"; `?version=N`; a form's "used by"; the
  envelope type filter in the history export's audit row; which expected fields are the
  platform's.
- **Decided while building:** a form stands once in an envelope type; a demo field named as
  a platform field is moved as the tenant's own; going back from `0032` is refused once a
  form uses a platform field or an envelope type holds anything but one of the tenant's
  forms.
