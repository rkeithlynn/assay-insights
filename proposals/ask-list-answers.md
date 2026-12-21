# Proposals: stale vectors, typed values and list answers, the order of work, the storage function's cold start, and a prompt measurement (2026-12-20)

**Proposals only. Nothing here is built, and no billed call was made for it.** Written
after the owner's test of 2026-12-20, where a list question on the Ask page left out a
document. What was read, all read-only: the API's, the worker's and the storage function's
logs, CloudWatch's Lambda metrics, AWS's pages (quoted where a sentence matters) and
AWS's Price List.

## 4a. An earlier attempt's vectors

### What is there now

Counted from the worker's own "indexed" line (one for each attempt that finished its
search index, 2026-12-01 to 2026-12-20). **The index itself cannot be listed**: no session
may list vectors, and each vector bucket's policy refuses everyone but the tenant's role.

| Tenant | Documents indexed | Vectors written | Stale (an earlier attempt's) | Of the current ones, of documents not ready when indexed |
| --- | --- | --- | --- | --- |
| Infinity Loans | 171 | 2,570 | **1,010** | 536, of 35 documents |
| Isolation Test A | 30 | 544 | **23** | 61, of 7 documents |
| A third tenant (ID beginning `d87a8032`) | 14 | 63 | **25** | 0 |
| MagaSpeed Bank | 14 | 38 | **0** | 4, of 1 document |
| Isolation Test B | 0 | 0 | 0 | 0 |

- In Infinity Loans 9 documents were indexed more than once, one of them 16 times: every
  passage of that document has 15 stale copies at the same distance from any question.
- So in Infinity Loans at most 1,024 of 2,570 vectors (40%) can count as a hit today.
  "Not ready when indexed" is an upper figure: a document marked as reviewed since is
  ready, and its vectors count.
- Not in the count: three fixture vectors of the isolation run (two in Isolation Test A,
  one in B), and any vector an attempt wrote before it was superseded (none is known).

### Three ways, and the one proposed

| Way | What it is | Why, or why not |
| --- | --- | --- |
| **A. Remove them once the new attempt is ready** (proposed) | A job that is not the worker deletes the vectors of every attempt that is not its document's content attempt | The only way that also clears what is there now. It needs the one new permission below |
| B. Keep them out with a filter | A metadata filter on the question to the index | It cannot say "this document's current attempt" for more than about 50 documents: AWS allows "up to 100 filter constraints", and each document takes two. Nothing on a vector can be changed when it goes stale without writing the vector again |
| C. Write each attempt over the last | The key loses its attempt, so "Process again" overwrites in place | No permission at all, and no stale copies when the text is reused. But it reverses the decision of 2026-11-30 (a second attempt overwrites nothing), it leaves today's 1,058 where they are, and a task that outlives its grant could write an older attempt's vectors over a newer one's: the document would then lose passages from search with no notice |

**A, as proposed.**

- **Who:** the sweeper (a Lambda, every five minutes, already a caller of the storage
  service). Never the worker task: it is the least trusted role, and S3 Vectors has no
  permission narrower than a whole index.
- **Which vectors:** from the database, never from a listing. A vector's key is its
  document, attempt and chunk number, and the `chunks` table has a row for each. The job
  takes the rows of ready documents whose attempt is not the document's content attempt.
  AWS's own advice is this: "keep a durable mapping from each source version to its
  vector keys. Preserve the mapping until every `DeleteVectors` request succeeds. Each
  request accepts 1 to 500 explicit keys and no metadata filter. Processing the same
  delete more than once must be safe."
- **When:** any time after the new attempt is ready. The old vectors are already ignored
  (a hit of an earlier attempt is dropped), so a late or failed removal harms nothing and
  is tried again at the next sweep.
- **A record of it:** one row for each attempt whose vectors were removed (tenant,
  document, attempt, how many, when), so that the job's work is finite and the removal
  can be shown. A small table, in the next migration made anyway. The `chunks` rows stay:
  nothing in the database is deleted.
- **What it does not reach:** a vector with no `chunks` row (the fixtures; an attempt
  superseded while it indexed). Finding those needs a listing, which no session may do.

**The widening, for the owner's decision** (none of it exists today):

| # | What | Who |
| --- | --- | --- |
| 1 | A new access kind of the storage service (for example `vector_cleanup`): `s3vectors:DeleteVectors` on the tenant's one index, and the key use S3 Vectors needs for it. **It can delete any vector of that tenant**: AWS lists `DeleteVectors` against an index with no condition key | The sweeper alone |
| 2 | The S3 Vectors endpoint's policy admits `s3vectors:DeleteVectors` for tenant sessions. Today nobody deletes a vector through the endpoint | The endpoint |
| 3 | INSERT on the new record table | `app_tenant` |

- No tenant stack changes: the tenant role's own template has named `DeleteVectors` since
  step 4, and no session has passed it on since 2026-11-30.
- **The worst a fault or misuse can do:** a tenant's documents drop out of search until
  they are processed again. No document, text or extracted value is lost: vectors are
  made from the stored text.
- The isolation run would show: the cleanup session deletes a fixture vector of its own
  tenant and none of the other tenant's; no other session deletes any; the worker's
  session still cannot.
- **Size:** one head, with the migration.

## 4b. Typed values, and list answers from the extracted fields

### Today

- An extracted value is stored as text in a fixed form (a date as `2026-10-15`, an amount
  as `250000.00`), and the row does not say what kind of value it is: the kind is known
  only from the form's schema in code.
- Every answer on the Ask page is one model call over at most 12 passages and the values
  of the documents in play. With more than 50 ready documents those are only the documents
  the search returned. No code compares a value.

### The migration, and the decision it needs

- **`extracted_fields.kind`**: one of the six kinds (text, date, amount, whole number,
  code, percent), written by the worker with the row. Rows already stored are filled in by
  the migration from the fixed lists of names (a general form's `amount: ...` is an
  amount, a loan application's `loan_amount` is an amount, and so on); the migration gives
  itself a policy for that one statement and drops it, as `0013` and `0028` did.
- **Two generated columns beside the text**: `value_number` (for an amount, a whole number
  and a percent whose text is in the stored form) and `value_date` (for a date in the
  stored form). PostgreSQL makes them from the text; nothing writes them.
  - A value kept as the page writes it ("30 years", a date of two digits for its year)
    has no typed value, and is counted as not comparable.
  - A masked value has none: only its last four characters are in the row.
- **The stored-form decision.** The rule of 2026-11-30 says values stay text "with no
  typed columns", and that a kind's stored form does not change without a decision. **The
  text stays exactly as it is and stays the contract**; the typed columns are read from
  it. What needs the owner's word is that they exist at all.
- **The grant:** `app_worker` INSERT on `extracted_fields.kind`, one column, in rows
  already bound to its attempt. (The same migration can carry the approved
  `ai_usage.duration_ms` grant and 4a's record table.) Generated columns need no grant.
  - **Without a grant** the kind would have to be worked out inside the database from the
    form's type and the field's name, by a trigger with a definer's rights. More
    machinery, and a second copy of the schema's lists. Not proposed.
- No master role and no view in schema `platform` gets any of the three columns.

### The structured path (an amendment to section 9)

1. **The model plans; it never writes SQL.** The answer call gains a second strict tool,
   "list documents": which field, which comparison (equal, above, below, between, on or
   after a date), which value, and what to show. Fields are named by an ID from a list the
   request carries as data (F1, F2, ...), built from the tenant's own field names in use.
   An ID that is not on the list refuses the plan.
2. **Code runs it over every ready document of the tenant**, in the tenant's own
   transaction (row security holds it to the tenant), by one fixed, parameterised
   statement for each comparison. Grounded, unflagged values only.
3. **The counts are the code's, not the model's**: how many documents matched, how many
   ready documents there are, how many have no such value, how many have one that could
   not be compared. The answer says them, and the page shows them where "Drew on" stands.
4. **A second call words the result** from the rows (at most a set number of them, the
   count always exact), with a citation for each row's page.
5. A question that is not a list, a count or a filter goes on as today.

- **The weak point, said plainly: which field is "the loan amount".** A built-in form has
  a fixed name for it. A general form's amount carries a label in the model's own words
  ("Principal Amount", "Amount Financed"), and it differs from run to run. So the plan
  step is shown the labels in use and picks the ones it means: a model's judgement, on the
  tenant's own wording, shown as data. **It becomes exact only when fields come from
  definitions**: document types (built) for required fields, envelope types (planned) for
  every field.
- **Tests:** a label that gives instructions changes no instruction and no statement; a
  plan can name only listed fields; the statement is never built from a model's text;
  another tenant's rows are never read; the counts are exact; a masked value is never
  compared.
- **A billed measurement before it is applied**, on made-up documents, told first.
- **Size:** two heads (the migration and the worker's kind; the plan, the query, the
  wording and the page), and the measurement.

### How it fits document types and envelope types

- **Document types** (built, head 2 of the demo): a type's required fields are named by
  the tenant. How a list question would use those names is to be read from that code
  when 4b is built; it is not assumed here.
- **Envelope types** (planned, six slices): every field of a known envelope has a fixed
  key, a kind (percent among them) and the tenant's name. The typed columns are what an
  envelope field's kind would be stored as, so 4b's migration is not redone; the plan's
  field list then comes from the definitions.
- Reporting, when it comes, reads the same typed columns.

## 4c. The order

**Proposed: stale vectors (4a), then typed values and list answers (4b), then slice 1a of
the partner API, then envelope types.**

- **4a first**: one head. Until it is in, every "Process again" makes search worse for
  that document, and the larger hit count only hides it.
- **4b before the partner API**, as the owner leans:
  - It is what a lender asks first, and today's answer to it is wrong without saying so.
    The "Drew on" line now says so; 4b makes the answer right.
  - It is small (two heads) and shares its migration with two things already approved.
  - Slice 1a waits on something outside the build in any case: the account cannot call
    Claude Opus 5.5 yet.
- **Envelope types after slice 1a**: the largest piece, six slices, each with its own
  measurement. Nothing built before it is redone by it: 4b's typed columns and the plan's
  field list are what it builds on.
- **One caution.** 4b's list answers over general forms rest on the model's choice of
  labels until envelope types exist. If lenders' documents are mostly general forms, the
  first two slices of envelope types (types by example, recognition) could come before
  slice 1a. The owner knows the documents; the build order does not depend on it.

## 4d. The storage function's first call: 7 seconds

### What was seen

- On 2026-12-20 at 11:47 UTC the first question took 11.9 seconds. The storage function
  ran once that minute for 7,016 ms; afterwards its calls took 31 to 97 ms.
- **That 7 seconds is the function's own handler on its first call**, not its start-up:
  Lambda's duration metric leaves the start-up out, and no start-up figure could be read
  (the function logs no platform report line).
- **Which part of the handler took it was not measured.** On a first call it creates its
  database connection (a sign-in token, TLS, the first statements) and its AWS clients,
  and assumes the tenant's role. The database was awake.
- The function: a container image, 512 MB, in the VPC, with 300 reserved concurrent
  executions.

### What would shorten it

| # | What | Effect | Cost |
| --- | --- | --- | --- |
| 1 | **Time the first call's parts in the function's log** (numbers only) | None by itself: it says which of the three parts is the 7 seconds | None. In the next head that touches the function |
| 2 | Do the first call's work at start-up: open the database connection and make the clients when the function is loaded | The first request no longer pays it; the start-up does, which only matters with 3 or 4 | None |
| 3 | **Provisioned concurrency** on a published version: instances kept loaded | AWS: "does not exhibit cold start behavior since the execution environment is prepared ahead of invocation". With 2, the first call is as fast as any other | Below. It needs a published version and an alias, where the function runs unpublished today |
| 4 | SnapStart | AWS lists Python 3.12 and later, "across ZIP and container image deployment format", and says: "The state of connections ... isn't guaranteed when Lambda resumes your function from a snapshot." So the database connection is made again on each resume: it would not remove what 2 moves. Not with provisioned concurrency ("SnapStart does not support provisioned concurrency") | A charge for the snapshot and for each resume. Not proposed |
| 5 | A scheduled call every few minutes | Keeps one instance loaded while it runs; no promise, and nothing for a second request at the same moment | Under a cent a month. In dev it would also keep the database from pausing unless it avoided the database |
| 6 | Ask for the answer's write credentials while the model is answering | Hides one of the two calls' time from the reader on every question, about a tenth of a second when warm | None; a thread in the API |

- **What the API does not do today:** keep a storage context from one request to the
  next. Each question asks twice. Keeping one for a tenant for some minutes would remove
  most calls, and it would mean credentials outliving the request that asked for them:
  a change to how the storage service is used, not proposed here.

### What keeping instances warm costs (us-east-1, x86, AWS's Price List, 2026-12-20)

- Provisioned concurrency: $0.0000041667 for a GB-second. The function has 512 MB.
- **One instance kept warm: about $5.40 a month** (0.5 GB for 2,592,000 seconds). Two:
  $10.80. Ten: $54.
- A call on a kept instance is billed $0.0000097222 a GB-second, where an ordinary call
  is $0.0000166667: cheaper for each call, so the standing charge is partly earned back
  under load.
- **In production** the number to keep is the usual number of calls in flight at once,
  not the peak: a request beyond it starts an instance the ordinary way. Measured so far:
  7 at once at most, in dev.
- **Dev stays small:** nothing kept warm. A first question after an idle spell is slow,
  and the timing line now says where the time went.

**Proposed:** 1 and 2 now (no cost), 6 with the next Ask head, and 3 decided for
production once 1 has said what the 7 seconds are.

## 4e. The two prompt changes, measured before they are applied

**Approved up to 25 cents (owner, 2026-12-20), told before it ran, and run the same day:
"The result", at the end of this section. Nothing is applied.**

- **The two changes** (the answer call's fixed instructions; nothing else):
  1. Plain text: "Write the answer in plain text. Use no markdown: no asterisks for
     emphasis, no headings, no tables. A list is lines that begin with a hyphen."
  2. A selection: "The data holds only the documents a search found for this question,
     which may be a few of the lender's documents. When the question asks for a list, a
     count, a total or every document of a kind, say that the answer covers the documents
     in the data only, and never say that no other document matches."
- **The made-up data:** three blocks written for the measurement, in the form the API
  sends (documents D1 to D8 with made-up values, signers and passages; nothing from any
  tenant). Four questions: a list above an amount, a count, a single value, and one the
  data does not answer.
- **The calls:**

  | Model | Calls | About |
  | --- | --- | --- |
  | Claude Haiku 5.5 | 80: four questions, the present wording and the new, ten answers each | $0.05 |
  | Claude Sonnet 4.6 (the model of the morning's test) | 8: four questions, both wordings, once each | $0.13 |
  | **Together** | **88** | **about $0.18**, under the 25 cents |

- **Counted, for each wording:** answers that carry a markdown mark; list and count
  answers that say they cover only the documents shown; answers that claim there is no
  other; answers that are still one valid call of the tool; citations kept. And that the
  single-value question's answer does not change.
- **Applied only if** the marks fall, the list answers say what they cover, and nothing
  else moves. The portal shows bold as bold either way (built), so the first change is a
  second line of defence, not the fix.

### The result (2026-12-20; made-up data only; nothing applied)

**Billed: 88 calls, 307,142 tokens in and 30,976 out, $0.1601 of the $0.25.** Claude Sonnet
4.6: 8 calls, 23,754 in and 2,098 out, $0.1130. Claude Haiku 5.5: 80 calls, 283,388 in and
28,878 out, $0.0471. One try a call, with the owner's credentials; none failed. The driver
and the saved answers are scratch files, not in the repository.

- **As sent:** the API's own request (`query.request`, the same tool and cap), with the two
  sentences put into the instructions just before "If the data does not answer the
  question". Three made-up blocks: eight promissory notes; a note, an earnings statement
  and a loan application of one person; four notes.
- **Every reply was one valid call of the tool** (88 of 88), and no citation was dropped
  under either wording.

| What was counted | Haiku 5.5, present | Haiku 5.5, new | Sonnet 4.6, present | Sonnet 4.6, new |
| --- | --- | --- | --- | --- |
| Answers (four questions) | 40 | 40 | 4 | 4 |
| Answers with a markdown mark | 0 | 0 | 1 (bold, in a numbered list) | 0 |
| List and count answers that say they cover only the documents in the data | 0 of 20 | **20 of 20** | 0 of 2 | **2 of 2** |
| List and count answers that say no other document matches | 0 of 20 | 0 of 20 | 0 of 2 | 0 of 2 |
| List: exactly the four loans above the amount (read by hand) | 10 of 10 | 10 of 10 | 1 of 1 | 1 of 1 |
| Count: four | 10 of 10 | 10 of 10 | 1 of 1 | 1 of 1 |
| Single value: the printed rate, and no sentence about coverage added | 10 of 10 | 10 of 10 | 1 of 1 | 1 of 1 |
| The question the data does not answer: `answered` false | 10 of 10 | 10 of 10 | 1 of 1 | 1 of 1 |
| Output tokens an answer, list; count | 568; 423 | 599; 467 | 476; 287 | 480; 302 |

- **The selection sentence does what it was written for**: every list and count answer
  says what it covers ("This answer covers only the documents in the data provided."),
  and nothing else moved: the same loans, the same count, the same single value, the same
  citations, about 5% to 10% more output.
- **The plain-text sentence is shown on one answer only.** Claude Haiku 5.5 wrote no
  markdown under the present wording in 40 answers, so there was nothing to fall. Claude
  Sonnet 4.6, the model of the morning's test, wrote bold in its one list answer and none
  under the new wording. Under the new wording a list was hyphen lines in 2 of 2 Sonnet
  answers and 3 of 10 Haiku list answers (the rest were one sentence).
- **Not shown:** that the model would otherwise claim there is no other document. It
  claimed it in neither wording here.
- **Seen on the way:**
  - Under the present wording Sonnet's list put a loan that does not qualify among its
    numbered lines, marked "does NOT qualify". Under the new wording it listed the four,
    then the others apart.
  - One Haiku answer of ten to the unanswerable question began "The data holds only the
    promissory note of ...", the instruction's own words, about a block that held four
    notes; it named the other three in its next sentence.
  - Sonnet's answer to the unanswerable question cited nothing under the new wording
    (one page under the present one).
- **The limits:** one answer a question for Sonnet; small, clean blocks in which the data
  held every document there was; no real document.
- **One thing the wording needs before it is applied** (Claude's, for the owner's
  decision): the selection sentence is true only when the tenant has more than 50 ready
  documents. With 50 or fewer, every ready document is in the data, and the sentence
  would make a complete answer sound partial. So: the plain-text sentence always, and
  the selection sentence only in a request whose data is a selection: two fixed
  instruction texts, chosen in code, never built from anything a tenant wrote.
