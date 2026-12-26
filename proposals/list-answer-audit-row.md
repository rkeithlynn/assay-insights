# The audit row of a list answer (proposal, 2026-12-23)

**Built on 2026-12-25 as Head 24, migration `0034`** (owner: "as proposed (the counts, a
refused plan's code, the listed documents' IDs, at most 50)"). Not deployed. Where this
file says `0033`, the migration is `0034`: Contract Analysis took `0033`. As built, with
the owner's three answers: `answered_by`, `list_plan`, `list_counts`, `plan_refused`, and a
fifth column, `listed_doc_ids`. The class is `assay_schemas.listaudit`. What follows is the
proposal as it was written.

**A proposal for the owner's decision. No code, no migration and no billed call was made
for it.** Asked for on 2026-12-22 (decision 2 on Head 17) and again on 2026-12-23: that the
audit row of a question records that its answer was a list, with the plan's field and
comparison codes and no value, and the migration that needs.

## 1. What is recorded today

| Where | What it holds of a list answer | Who can read it | Kept |
| --- | --- | --- | --- |
| `chat_audit` (the question's audit row) | Nothing that says the answer was a list. The row has the user, the conversation, the time, the model, three timings, the log object's key, and the documents of the search's passages | The tenant's own API session. No master role, no lookup role, no view | For good |
| The answer's log object (`chat/` in the tenant's bucket) | The plan whole: field names, comparisons, **the values as the plan wrote them**, the counts, each row | The user who asked, through their own conversation | For good; under the tenant's key |
| The API's log line "question answered" | The plan as codes and numbers: `plan_comparisons`, `plan_kinds`, `plan_fields`, `plan_sorted`, `plan_first`, the counts, `plan_refused` | Whoever reads the API's log | **30 days** |

- **So the only lasting record that an answer was made by code over every ready document,
  and by which fields, is in the tenant's bucket**, where it sits beside the values. The
  database, which is where every other audit record is, cannot say it.
- The log line's field codes (`F12`) are positions in the field list. They mean something
  else as soon as the list changes, which slice 3 of envelope types will do.

## 2. What the row would record

Migration `0033` (the next), additive: four columns on `chat_audit`, each empty for a
question asked before it.

| Column | Holds | Held by |
| --- | --- | --- |
| `answered_by` | `passages` (the model's answer from the search) or `list` (code's answer from a plan) | A check: one of the two, or empty |
| `list_plan` | For a list only: the plan as codes (below). **No value** | A check: empty unless `answered_by` is `list`; a JSON object |
| `list_counts` | For a list only: the answer's numbers (ready, matched, no such field, not compared, not covered, rows shown, sharing the first place, no audit trail) | A check: empty unless a list; a JSON object |
| `plan_refused` | One of the ten fixed refusal codes, when the model's plan was refused and the question was asked once more without the list tool. The answer is then `passages` | A check: one of the ten, or empty |

**The plan as codes** (a class of `assay_schemas`, as the evidence classes are: written and
sent only as the class accepts it):

```
{
  "conditions": [
    {"fields": ["loan_application.loan_amount"], "comparison": "above", "kind": "amount"}
  ],
  "sort": {"fields": ["loan_application.loan_term_months"], "direction": "descending"},
  "first": true
}
```

- **A field is named by a code that does not move**: the form's fixed type and the field's
  fixed name (`loan_application.loan_amount`), and `audit_trail.signed_date` for the signed
  date. Both are the platform's own words. Never the position in the list (`F12`).
- **When a tenant's own fields become searchable (slice 3), a field is named by its
  definition's ID**, never by its name: a name is the tenant's wording. To be decided with
  that slice; the class has room for both forms.
- **A comparison** is one of the plan tool's own fixed words (`equal`, `above`, `between`,
  `has_no_value`, ...). **A kind** is one of the six stored kinds.
- **No value and no second value**: not the amount compared with, not the dates of a range,
  not a text. They stay in the tenant's bucket only.
- At most three conditions and the sort, as the plan allows: a few hundred bytes a row.

## 3. Grants, permissions and read paths

| What | Change |
| --- | --- |
| `app_tenant` writes the four columns | **No grant**: it holds INSERT on the table, as for the timings of `0030` |
| Who reads them | **Nobody new, proposed.** No route returns them; no master role, lookup role or view in schema `platform` gets any of the four (a test, as for `0030`) |
| IAM, endpoints, buckets, keys, queues | None |

**Read paths that could follow, each for its own decision, none proposed now:**

1. Master roles: how many answers of a tenant in a month were lists, as one more number of
   the usage totals view. A count, no plan.
2. Tenant admins: nothing to add. The answer itself already says which fields were used
   and its numbers.

## 4. Decisions for the owner

| # | Question | Claude's view |
| --- | --- | --- |
| 1 | Record the counts (`list_counts`) as well as the plan's codes? | Yes. They are numbers, and they are what says how much of the tenant's documents the answer covered. The owner's words named the plan's codes only, so this is an addition |
| 2 | Record a refused plan's code (`plan_refused`)? | Yes. It is one fixed code, and without it a refused plan leaves no lasting trace |
| 3 | Should the row say which documents a list answer listed? Today `retrieved_doc_ids` holds the documents of the search's passages, which a list answer did not use | A new column of document IDs (at most 50), for a list only. IDs, no name. For decision: it is a list of a user's results in the database, where today it is only in the tenant's bucket |
| 4 | Rows written before `0033` | Left empty. The log line has their codes for 30 days; nothing is written back |

## 5. What a build would touch

- **The route** writes the four values with the row it already writes, in the same
  transaction.
- **Until `0033` is in, asking a question fails** (the row names the new columns), as it
  did until `0030`. Wake runs the migration straight after the update.
- **Existing assertions expected to change, from reading** (the list from a build comes
  before anything is applied): `pgtest.HEAD_REVISION`; nothing else is known. `0030`'s test
  that no role but the tenant's has its columns stays as it is, and `0033` gets its own.
- **New tests:** the class refuses a value, a text and an unknown key in any place; a list
  answer's row holds the plan's codes and no value, with distinctive values planted in the
  plan; an ordinary answer's row says `passages` and holds no plan; a refused plan's row
  holds its code; no master role, lookup role or view has any of the four columns; the
  migration goes up and down.
- **Preview, worked out from the triggers:** `db/assay_db` changes, so the eight images
  that hash it rebuild: 11 to replace and 12 to update from awake (15 from asleep), the
  portal build not among them. No policy or role.
- **Cost:** nothing billed.

## 6. Known limits

- The row says what ran, not what was meant: a wrong field chosen by the model is recorded
  as chosen.
- A question that failed before its audit row is written records nothing, as today.
- An answer's own text (the conditions in words, with their values) stays in the tenant's
  bucket and is not part of the row.
