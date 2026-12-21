# Draft amendment to BUILD_SPEC.md section 9: list, count and filter questions answered from the extracted fields (2026-12-21)

**A draft for the owner's approval. Nothing of it is built, BUILD_SPEC.md is not changed,
and no billed call was made for it.** The owner's decision of 2026-12-21 (1d): typed
columns may exist as columns derived from the stored text, which stays the contract; the
amendment to section 9 is approved before the structured path is built.

## Section 9 as it stands

Four steps: search, one answer call over the passages, the answer to the browser, the
record. Since the demo slice (section 14, 2026-12-07) the answer call also gets the
grounded fields of the documents in play, which above 50 ready documents are only the
documents the search returned. So a list, a count or a filter is answered from at most a
dozen documents, and the "Drew on" line (2026-12-20) says so.

## The text proposed

To follow step 2 of section 9, as step 2a:

> **2a. A list, a count or a filter over the tenant's documents is answered from the
> extracted fields, by code.**
>
> 1. **The model plans, and never writes a query.** The answer call carries a second
>    strict tool, `list_documents`. A plan is: one to three conditions, each a field, a
>    comparison and a value; and up to six fields to show. A field is named by an ID from
>    a list the request carries as data (F1, F2, ...). A comparison is one of a fixed
>    set: equal, not equal, above, at least, below, at most, between, on or after, on or
>    before, has a value, has no value. A plan that names an ID that is not on the list,
>    a comparison that does not fit the field's kind, or a value that cannot be read as
>    that kind is refused, and the question is answered as step 2 answers it.
> 2. **The field list is the tenant's own names in use**: each built-in field name, and
>    each label of a general form's field, with its kind and how many ready documents
>    have it. At most 200 entries, the most frequent first; a label is cut at 60
>    characters and is shown between the call's markers, as data. A label can never
>    change an instruction, a tool or a statement.
> 3. **Code runs the plan over every `ready` document of the tenant**, at each
>    document's content attempt, in the tenant's own transaction. One fixed,
>    parameterised statement for each comparison; the plan supplies parameters and
>    never text of a statement. Only a value that is grounded, not flagged
>    (`another_label`, `role_term_differs`), not masked and readable as its kind
>    (`value_number`, `value_date`) is compared. Text and codes are compared for
>    equality only, ignoring case and spacing.
> 4. **The counts are the code's.** For each plan: the ready documents, the documents
>    that matched, the documents with no such field, and the documents whose value could
>    not be compared (kept as the page writes it, or masked). They are stored with the
>    answer and shown on the page where "Drew on" stands, for every user.
> 5. **A second call words the result** from the matched rows: at most 50 rows, in the
>    plan's order, the count always exact and stated when rows were left out. Each row
>    cites its field's document and page; a citation of anything else is dropped, as in
>    step 2.
> 6. **A question that is no list, count or filter is answered as step 2 answers it.**
>    The model decides which it is by calling one tool or the other; exactly one call of
>    one tool is an answer.
> 7. Both calls count against the question's cost cap, each has its `ai_usage` row, and
>    the audit row records the plan as codes and numbers: the field IDs' kinds, the
>    comparisons and the four counts. **The plan's values and the tenant's labels are in
>    the tenant's bucket with the answer, and in no database row and no log.**
> 8. No master role sees a plan, a label or a result.

## What it rests on (1d's migration, `0031`)

- `extracted_fields.kind`, written by the worker; `value_number` and `value_date`,
  generated from the stored text. A value that cannot be read gives NULL and never
  refuses a row.
- **No grant for the structured path itself:** `app_tenant` reads `extracted_fields`
  under its table grant, and a generated column is read with the table. To be confirmed
  when it is built; if a grant or an index turns out to be needed it is stated first.

## What is new for the owner's decision

| # | What | Who |
| --- | --- | --- |
| 1 | The tenant's field names and labels in use, with their counts, go to the tenant's query model with every question (as data; today only the documents in play send their own) | The tenant's own query model |
| 2 | Values of every ready document can reach an answer, where today only the documents in play do: at most 50 rows of up to six fields a question | The tenant's members, of their own tenant |
| 3 | A second model call for a list question | Cost: below |
| 4 | Four more numbers on an answer, and the plan's codes in the audit row | Every user of the tenant; both master roles see the audit row's codes and numbers only |

## What it costs (estimates; to be measured before it is applied)

- **A question that is not a list:** the field list adds tokens to the one call. For 200
  entries, about 2,000 tokens in: about $0.007 on Claude Sonnet 4.6 and $0.0002 on Claude
  Haiku 5.5.
- **A list question:** the plan call (as above, with a short tool answer) and the wording
  call (50 rows of six values, about 3,000 to 5,000 tokens in). About $0.03 on Claude
  Sonnet 4.6 and $0.001 on Claude Haiku 5.5, and one more answer's time (2 to 4 seconds).
- The database statement: one indexed read over the tenant's fields. Not measured.

## The weak point, said plainly

Which field is "the loan amount" is the model's choice among the tenant's labels, and a
general form's label is a model's own reading of the page, which differs from run to run
("Principal Amount", "Amount Financed"). So one question can need several IDs, and a
document whose label the plan did not pick is counted under "no such field", not silently
dropped. **It becomes exact only when fields come from definitions** (document types for
required fields, envelope types for every field).

## Tests it would have

- A label that gives instructions, forges a marker or names a tool changes no instruction,
  no tool and no statement; two tenants with different labels send a byte-identical system
  prompt and tools.
- A plan can name only listed IDs; a statement is never built from a model's text (a
  source test on the module).
- Another tenant's rows are never read (the isolation Lambda, as the tenant's role).
- The four counts are exact against a database of known rows; a masked value and a value
  kept as written are never compared, and are counted.
- A plan refused falls back to step 2, and is counted in the log.

## The measurement before it is applied (billed; told first)

Made-up documents only. The same list questions over 60 made-up ready documents, with
built-in and general forms whose labels vary: how often the plan picks every label that
means the asked field; how often a question that is not a list calls the wrong tool; the
counts against the known rows. An estimate is given when it is asked for; nothing is run
before the owner says so.

## Questions for the owner

1. Three conditions and six shown fields a plan, 50 rows worded: are those the limits?
2. Text compared for equality only (no "contains"): accepted for a first version?
3. Sorting and "the largest", "the longest" (one row by a maximum): in the first version,
   or after it? (Today's follow-up fault, "which of those loans has the longest term", is
   this kind of question.)
4. Signers and signing times: outside the structured path for now (they are not
   `extracted_fields`)?
