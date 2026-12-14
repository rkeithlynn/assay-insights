# Draft amendment to BUILD_SPEC.md: the real-time analysis API (section 8b)

**Status: a draft for the owner's review, written on 2026-12-13.** `BUILD_SPEC.md` is not
changed by this file, and nothing in it is built. No code was written for it. Where this
draft and `BUILD_SPEC.md` differ, `BUILD_SPEC.md` holds until the owner approves a change.

What is in this file:

1. The owner's ten decisions, as recorded.
2. The draft of a new section 8b.
3. The changes each other section would need, each naming the text it replaces or adds to.
4. A slice plan, smallest first: for each slice its migration, its widenings, its
   isolation checks and its cost to run awake.
5. Open questions for the owner, and what is not verified.

Facts marked "read 2026-12-13" were read that day from AWS's own pages, the AWS Price
List, or this stack's own logs, read-only. Times marked "estimated" are not measured.

## 1. The owner's decisions (2026-12-13), as recorded

| # | Decision |
| --- | --- |
| 1 | A second bucket per tenant for cases: yes |
| 2 | An always-on analysis service, stopped by sleep: yes. Tell me its monthly cost while awake |
| 3 | Reading before the scan verdict: yes, as a written exception for cases only. The archive pipeline's rule does not change. Work done before the verdict happens only in the sandbox and in AWS services. On a threat: the case is marked, nothing more is released, the caller is told, and the files are removed. Say in the contract what a caller must do with a summary it already received. Measure the real scan time for small files, and say whether an ID's readability can be answered in seconds the same way |
| 4 | Section 8a stays in the spec, marked deferred. Build none of it. The face collections are left as they are |
| 5 | Client credentials. Leave room for partner-held keys later |
| 6 | Findings are kept 13 months, adjustable per tenant |
| 7 | The webhook carries a notice and the case ID only. The caller fetches findings and the summary with its credentials. The webhook Lambda holds neither; restate that widening |
| 8 | The test page is local, as proposed |
| 9 | Test IDs: a real layout is used only from an officially published specimen. Anything we generate has a fictional issuer and a SPECIMEN mark across the face that cropping cannot remove, and never a real person's photo |
| 10 | Confirm from AWS's documentation which IDs AnalyzeID reads |

Also the owner's: "The legal review of the consent statement is mine. No real face goes
through before it."

## 2. Draft of section 8b: Real-time analysis API

### 8b.1 What it is

A partner's system sends the files of one loan application while the applicant is still in
the partner's own flow, and gets back two things:

- **a fast summary** of the signed envelope, in seconds;
- **findings**: one line for each check made on the envelope, the identity document, the
  photo and the stipulations.

It is a second way in, beside the archive pipeline of section 8. It shares the sandbox, the
Tenant Storage Service, the cost rules and the isolation rules. It shares no bucket, no
queue and no state machine with the archive, and it never writes to a tenant's archive
bucket or vector index. A case is not a document: it is not in Ingestion history and no
question can be asked of it.

### 8b.2 Terms

| Term | Meaning |
| --- | --- |
| Client | One partner system acting for one tenant. It has its own credentials |
| Case | One request for analysis: one envelope and the files that go with it |
| Case file | One uploaded file of a case, of one kind: `envelope` (a PDF), `id_front`, `id_back`, `passport`, `live_photo`, `stipulation` |
| Check | One fixed test, in code, on a case's files. It has a code |
| Finding | The stored result of one check: `passed`, `failed` or `not_checked`, a level and a code |
| Summary | A short text about the envelope, made by one model call over its text |
| Verdict | GuardDuty's malware scan result for one case file |
| Cases bucket | A tenant's second bucket, for case files only |

### 8b.3 The three calls

All routes are under `/v1` on the API host (8b.14). Every request carries a bearer token
from the client pool (8b.4). Bodies are JSON and small: no file ever goes through the API.

| Call | Does |
| --- | --- |
| `POST /v1/cases` | **Create.** Takes, for each file, its kind, size in bytes, SHA-256 and content type; the consent statement (8b.11); an `Idempotency-Key` header. Returns the case ID and, for each file, a file ID and a presigned PUT link |
| `PUT` to each link | **Upload**, straight to the cases bucket. Each link is for one key, lasts 15 minutes, and signs the length, the content type and the SHA-256 checksum, as an archive upload's link does (build step 6, the owner's decision 12) |
| `POST /v1/cases/{id}/submit` | **Submit.** Starts the analysis. With `wait` (seconds, at most 25) the call stays open until the summary is ready or the time is up. It answers with the case's state, and the summary if it is ready |
| `GET /v1/cases/{id}` | **Poll.** The case's state, each file's verdict, the findings made so far, and the summary while it is kept |

- A case's states: `created`, `submitted`, `summary_ready`, `complete`, `failed`,
  `threat`, `not_scanned`. The last four are final.
- Submit is refused (409) until every registered file has arrived with the size and
  SHA-256 it was registered with. A file that differs is refused by S3 itself (the signed
  checksum); the analysis checks the stored size and hash once more.
- No route returns a file, a link to read a file, or a page's text. A case file can be
  written once and never read back by anyone outside the platform.
- A case's ID is a random UUID. A case of another tenant answers 404, never 403.

### 8b.4 Client identity

OAuth 2.0 client credentials (owner's decision 5).

- **A third Cognito pool**, with no users: a resource server, and one confidential app
  client for each partner and tenant. The only grant is `client_credentials`. No managed
  login, no user sign-in of any kind.
- **A table maps the client to its tenant** (`api_clients`), and it is read on every
  request: the token's `client_id` must be a row that is `active`, and that row's tenant is
  the request's tenant. A client that is revoked there is refused at once, whatever its
  token says. The token itself carries no tenant.
- **The tenant ID comes from that row and from nowhere else**: never from the body, the
  path or a header. This is a third source for rule 4 of section 6 (section 3.5 below).
- **Rotation** is a second client for the same partner and tenant. Both work during the
  overlap; the old one is then revoked.
- **Tokens are cached by the caller.** A token request is billed ($0.00225 each, read
  2026-12-13), so the contract says: ask for a token only when the one held is near its
  end. A client that asks more often than a set number of times an hour is alerted on.
- **Who creates a client:** the master admin, for one tenant, through the Cognito admin
  Lambda outside the VPC (a new operation of it). The secret is shown once on the screen
  and stored by us nowhere. **Stated plainly: Cognito itself keeps the secret, and the
  Lambda's role can read it back from Cognito.** "Shown once" is our screen's rule, not
  Cognito's.

**Room for partner-held keys later.** What is kept neutral so that a private-key method
can be added without changing the case contract:

- The API's sign-in layer hands every route one thing, a client identity: the client's row
  ID, its tenant and the method that proved it. No route, table or log reads the token.
- `api_clients.auth_method` is a fixed code. Today it has one value, `client_secret`. A
  later method (a signed assertion, or signed requests, checked against public keys the
  partner registers) is a second value and a child table of public keys.
- Limits, idempotency keys, audit rows and webhooks are keyed on the client's row ID,
  never on Cognito's client ID.
- A webhook's signing secret is its own secret. It is not the client's credential.
- Not verified: whether Cognito can check a client's signed assertion itself. If it
  cannot, the later method is checked by the API and needs no pool.

### 8b.5 Intake

- **Formats:** PDF, JPEG and PNG, told by the file's own bytes in a sandbox child, never by
  its name or its stated content type. A file of another format fails its check with a
  code; it does not fail the case.
- **Limits (proposed):**

  | Kind | Format | Largest | How many a case |
  | --- | --- | --- | --- |
  | `envelope` | PDF | 100 MB, and the tenant's page limit | 1 |
  | `id_front`, `id_back`, `passport` | JPEG, PNG | 10 MB | 1 each |
  | `live_photo` | JPEG, PNG | 5 MB | 1 |
  | `stipulation` | PDF, JPEG, PNG | 25 MB | 10 |

  The ID limit is 10 MB because AnalyzeID takes at most 10 MB in one synchronous call
  (read 2026-12-13). The proposal of 2026-12-13 said 20 MB; this corrects it. The photo
  limit is not confirmed: the Rekognition pages read state no size for image bytes.
- **Idempotency.** `POST /v1/cases` requires an `Idempotency-Key`. The same key with the
  same body returns the same case. The same key with another body is refused (409). A key
  is remembered for 24 hours.
- **A repeated file** is known by its SHA-256, within the tenant only. It is a finding
  (`file_seen_before`), never a refusal.
- **No file name is taken.** The contract has no field for one. An object's key is made of
  IDs only, as everywhere (section 6).

### 8b.6 The cases bucket

Owner's decision 1. A tenant's archive bucket cannot hold case files: every object there
is locked for a day, every version is kept, no role may delete a version and no lifecycle
rule may be set.

- **One more bucket for each business tenant**, `assay-dev-c-{8 hex}` (the same 8 hex as
  the tenant's archive bucket). Block Public Access. SSE-KMS with the tenant's existing
  key and Bucket Keys on: **no new key**. **No Object Lock. No versioning.** No CORS rule:
  no browser writes to it (8b.15).
- **Layout:**

  ```
  cases/{case_id}/files/{file_id}     uploads
  cases/{case_id}/summary.json        the summary, while it is kept
  ```

- **Its bucket policy** denies every principal but the tenant role, the GuardDuty scan
  role (read and tag, for the scan) and the provisioning role (settings, never objects),
  as a tenant's archive bucket does. The break-glass role is not admitted: nothing in the
  bucket outlives a day.
- **Its own TSS access kinds**, each for one caller and nothing else:

  | Access | Caller | May |
  | --- | --- | --- |
  | `case_upload` | The API | Write the exact upload keys of one case (to sign the links) |
  | `case` | The analysis service, for one case it holds a grant for | Read and delete objects under that case's prefix, write its summary, list that one prefix |
  | `case_read` | The API | Read one case's summary object |
  | `case_sweep` | The cases sweeper | List the bucket; delete objects |

  The five access kinds of today (read, upload, pipeline, worker, chat) get nothing in the
  cases bucket, and the four new ones get nothing in the archive bucket, the vector index
  or the face collection.
- **Malware protection:** a second GuardDuty plan for each tenant, on the cases bucket's
  `cases/` prefix.
- **Deletion, three ways:**
  1. **The analysis service** deletes a case's uploads as soon as the last check that
     reads them has ended, whatever the case's final state.
  2. **An hourly sweeper** deletes everything of any case that is older than 24 hours,
     the summary included.
  3. **A one-day lifecycle rule** on the bucket is the backstop. S3 applies such a rule
     once a day, so an object can live up to about two days under it alone. It is not the
     proof.
- **The deletion proof.** Each `case_files` row records when its object was deleted
  (`deleted_at`) and when a listing of the case's prefix was seen to be empty
  (`gone_checked_at`). A case is not `complete` in our own books until both are set for
  every file. The sweeper lists each cases bucket every hour and raises an alarm on any
  object older than 24 hours, naming the bucket and the count, never a key.
- **Listing, stated plainly.** No tenant session may list a tenant's archive bucket, and
  that does not change. The cases bucket is the first place a tenant session lists: a
  missing key answers 403 to a session that may not list, so "gone" cannot be told from
  "refused" without it. A listing shows IDs and sizes only.
- **What is kept after the files go:** rows of codes, numbers and digests (8b.10). **The
  summary is the one piece of content that outlives the uploads**: the caller fetches it
  after the notice (decision 7), so it is kept in the cases bucket, under the tenant's key,
  until the case is 24 hours old at most. It is never in the database. (Open question 3.)

### 8b.7 The analysis service

Owner's decision 2. A Fargate task takes 18 to 28 seconds to start (measured, build step
6), and no Lambda may open a PDF. So the fast path needs workers that are already running.

- **An ECS service of one task in dev**, always on while the stack is awake, scaled to 0 by
  sleep, like the API service. It takes cases from its own SQS queue.
- **The task is the worker's design** (section 8, "The worker"): a main process that holds
  the credentials and never opens a file, and sandbox children that open files and hold
  nothing. Same user switch, same limits, same seccomp filter, same result rule (numbers
  and codes; page text and pictures by the page channel).
- **Bound to one case at a time for storage and the database**: a case grant, as a worker
  grant binds a worker to one attempt of one document. Its database role sees one case.
- **It calls AWS services with its own role, through the VPC's endpoints**, and sends
  bytes, never a bucket reference: Textract, Rekognition (8b.9) and Bedrock. No tenant ID,
  file name or key is in any request.
- **Its cost awake** (AWS Price List, Fargate Linux/X86, `us-east-1`, effective
  2026-11-01; read 2026-12-13: $0.04048 a vCPU-hour, $0.004445 a GB-hour; 730 hours):

  | Size of one task | A month, awake |
  | --- | --- |
  | 0.5 vCPU, 1 GB (the API task today) | $18.02 |
  | 0.5 vCPU, 2 GB | $21.26 |
  | 1 vCPU, 2 GB | $36.04 |
  | **1 vCPU, 4 GB (proposed)** | **$42.53** |

  - **Proposed: 1 vCPU and 4 GB, the worker task's size: $42.53 a month for each
    always-on task while awake, and $0 asleep.** It is the one size the sandbox's limits
    have been measured under. The 1,000-page run peaked at 102 MB of 4,096 MB, so 2 GB
    ($36.04) would very likely do; half a vCPU would slow page rendering, which is the
    fast path's own work. Right-size after the first measured cases.
  - Each further always-on task costs the same again.
  - **No new VPC endpoint is needed**: every endpoint the service calls exists (read
    2026-12-13). Its queue costs fractions of a cent.

### 8b.8 Reading before the scan verdict: a written exception, for cases only

Owner's decision 3.

**The archive pipeline's rule does not change**: "a PDF starts only when its batch is
closed and its malware scan is clean" (section 8). Nothing of an archive upload is opened
before its verdict.

**The exception.** A case file may be read before its verdict, under these rules and no
others:

1. Before the verdict, a file is opened **only in a sandbox child**, and its bytes go
   **only to AWS services** (Textract, Rekognition) from the task's main process, which
   forwards them unopened. Text read from it goes to Bedrock as data.
2. Before the verdict, nothing of the file is copied anywhere but the task's own disk and
   memory. It is never copied to the archive bucket, the vector index or the database.
3. Each response says where the scan stands: `scan_verdict` is `pending` or `clean`.
4. **On a threat:**
   - the case is marked `threat`;
   - nothing more is released: no summary, no finding, for any file of the case;
   - the caller is told: a submit still waiting answers with the state, a poll answers
     with it, and a webhook notice is sent (8b.13);
   - the files are removed at once, and the deletion proof is recorded. **Nothing is
     moved to a quarantine**: a case file is not kept;
   - a `security` audit row is written and a security notice is published, as for an
     archive quarantine: IDs and GuardDuty's threat name, never content.
5. **A file GuardDuty did not scan** (`UNSUPPORTED`, `FAILED`, `ACCESS_DENIED`, or no
   verdict in 5 minutes) is handled as a threat is, under its own state, `not_scanned`.
   Nothing of a file is ever released as final without a clean verdict. (Open question 4.)

**The contract: what a caller must do with a summary it already received.** Proposed
wording for the API's terms:

> A response with `scan_verdict: "pending"` is provisional. You may show it to your own
> operator as provisional. You must not store it as a result, pass it on, or act on it,
> until a later response for the same case says `scan_verdict: "clean"`.
>
> If a case later reports `state: "threat"` or `state: "not_scanned"`: discard every
> summary and finding you received for that case; do not show them or act on them; and
> treat every file you uploaded to that case as unsafe on your own systems.

- **What we can enforce:** we stop serving the case's summary and findings the moment it
  is marked; we remove the files; we record that the caller was told.
- **What we cannot enforce:** what the caller did with a response it already had. That is
  a term of the partner agreement, not a control.
- **Proposed, to make the provisional case rare:** when the verdict arrives inside the
  submit's wait, the response is held for it and says `clean`. A `pending` summary is
  released only when the summary is ready and the verdict is not. By the figures below
  that should be the smaller share. (Open question 5: a switch for a client that wants no
  provisional response at all.)

**The measured scan time for small files** (this stack's own logs, read 2026-12-13,
read-only). It is an upper bound: from the API's answer to a file's registration to "scan
result recorded", so it includes the browser's upload. Times are to the whole second.

| Sample | n | Fastest | Median | 90th percentile | Slowest |
| --- | --- | --- | --- | --- | --- |
| Registrations of one file | 37 | 1.6 s | 2.6 s | 7.6 s | 10.3 s |
| The first file of each registration | 64 | - | 3.5 s | 7.3 s | 10.3 s |
| Every file whose result came within 120 s | 397 | - | 8.4 s | 15.8 s | 65.6 s |

- The third row's later files include the uploads before them in the same batch.
- GuardDuty's own metrics for 30 days: 397 completed scans, 41.1 MB in all, about 104 KB
  a file, the largest 3.15 MB. It publishes no latency metric.
- **No exact figure exists.** S3 does not log the PUT here, and the scan function does not
  log the event's own time.
- **What can be said:** usually under about 10 seconds end to end for a file under about
  3 MB. **What cannot:** a 99th percentile, a promise, or anything for a larger file. A
  100 MB envelope is not measured at all.
- **A proper measurement** is a scripted upload test: about 200 uploads across size
  bands, logging each PUT's end and each event's own time. It is billed (GuardDuty, by
  the object and the gigabyte) and is told to the owner first. Not run.

**Can an ID's readability be answered in seconds the same way?** Plausibly yes. Not
measured.

- "Readable" would mean, in code: AnalyzeID returned the fields its document type has
  (document number, names, date of birth, expiration date), each at or above a confidence
  threshold; and, where a face is to be compared, `DetectFaces` found exactly one face
  whose `Quality` (brightness, sharpness) and `Pose` (pitch, roll, yaw) are inside set
  limits. The answer is a set of codes (`id_fields_unread`, `id_low_confidence`,
  `id_type_not_supported`, `face_not_found`, `face_low_quality`), so the partner can ask
  for a new photo while the applicant is still there.
- Both calls are synchronous and take bytes. **AWS documents no latency for either.** Our
  figure, one to two seconds a call and under about 5 seconds for one ID with both sides,
  is an estimate.
- It would run before the verdict, under the exception above: the image goes from the
  cases bucket through the task's main process to the service, unopened.
- AnalyzeID's quota is 5 transactions a second for the account in `us-east-1` (read
  2026-12-13): enough for dev, and a request to AWS before any volume.
- **Measuring it** needs billed calls on specimen IDs (about $0.025 to $0.05 an ID; under
  a few dollars for a useful sample). Told to the owner first. Not run.

### 8b.9 Checks

Each check is fixed code with a code of its own. A model is asked only where the table
says so, and never decides a finding: it returns fields, and code compares them.

| Check | How | Service | Time (estimated) | Cost (read 2026-12-13) |
| --- | --- | --- | --- | --- |
| Malware scan, every file | GuardDuty, on upload | GuardDuty | see 8b.8 | $0.215 a thousand objects and $0.09 a GB |
| ID fields and expiry | AnalyzeID on the front, and the back if given; the expiration date compared in code with the case's date | Textract | 1 to 2 s | $0.025 a page |
| Passport MRZ | The check digits computed in code from the MRZ line AnalyzeID returns (`MRZ_CODE`) | none more | milliseconds | none |
| License barcode against the front | The PDF417 barcode on the back decoded in a sandbox child; its fields compared in code with the front's | none; a new library | under 1 s | none |
| ID against the envelope | Name, date of birth and address compared in code with the envelope's extracted fields | Bedrock, for the envelope's fields | 2 to 4 s | about $0.002 |
| Face, only with consent | `DetectFaces` on the ID image and on the photo, then one `CompareFaces`. **Bytes only. Nothing is kept. No face collection is used or changed** | Rekognition | under 1 s a call | $0.001 an image: $0.003 |
| Stipulations | The kind by rule, then by the model; fields by the model; arithmetic and comparisons in code | Textract text, Bedrock | 2 to 4 s a file | $0.0015 a page read by OCR, about $0.002 a page for the model |
| Tamper signals | Metadata and editor traces; the text layer against OCR; fonts inside one value | Textract text, for the comparison | 1 to 3 s | $0.0015 a page compared |

- **A case, about:** $0.08 with a text-layer envelope and three stipulations; $0.15 with
  a 40-page scanned envelope. AnalyzeID is most of it. Estimated from the unit prices.
- **Face rules** (section 8a's, kept): never send a face image to a Claude model; never
  ask a model to identify or compare faces. **New for 8b:** `IndexFaces` and `SearchFaces`
  are not called at all, so no face template is stored anywhere and a person cannot be
  matched across cases. `CompareFaces` and `DetectFaces` are stateless: "the operation
  does not persist any data" (AWS's page, read 2026-12-13).
- **Face without consent** is `not_checked`, code `no_consent`. So is a face check while
  face checks are switched off for the stack (8b.11).
- **A check that cannot run** (a format it does not take, the cost cap, a service
  refusing the file) is `not_checked` with its reason's code. It is never `passed`.
- **Limits to know:**
  - AnalyzeID reads US driver's licenses and US passports only (8b.12).
  - The font comparison works on a PDF with a text layer, not on an image.
  - The barcode library is a new dependency that opens images from outside. It runs in
    the sandbox only, and an advisory against it is fixed at once (the dependency rule).
  - No library that decodes an image is locked today. JPEG and PNG are told apart, and
    their metadata read, by code that walks the file's own segments and chunks.

### 8b.10 Findings

- **One row for each check of a case:** `result` (`passed`, `failed`, `not_checked`),
  `level` (`info`, `caution`, `alert`), `code` (from a fixed list), and a small record of
  numbers and codes from fixed lists (a confidence, a count, a similarity, a difference in
  days), made and read through one set of classes, as the evidence classes are
  (`assay_schemas.evidence`).
- **No text from a file.** A finding never holds a name, an address, a date of birth, a
  document number or a sentence. Where a number of the document helps the caller match
  the finding, it is the last four characters only.
- **Words.** A finding's wording says what was compared and what came of it. A test fails
  on "verified", "authentic", "genuine", "valid", "trusted", "fraud", "fraudulent", "fake"
  and "forged", in any finding, code, level or API field. The API returns codes; the
  wording is the caller's to show, and ours in the contract's table.
- **Kept 13 months, adjustable per tenant** (owner's decision 6). With them: each case's
  row (its states and times), each file's row (kind, size, SHA-256, verdict, the deletion
  proof) and the usage rows. (Open question 6: who adjusts it, and between which bounds.)
- **Removed after that** by a retention job. **Stated plainly: this is the first job that
  deletes rows.** No application role has DELETE on any table today.
- **The summary text is in no table**, at any time.
- **Master roles see counts and states only**: how many cases a tenant made, in which
  state, what they cost. Never a finding's code for a case, a summary, or a file's hash.

### 8b.11 The fast summary

- **One model call** over the envelope's text, read as section 8 step 5 reads it: the
  text layer in the sandbox, and Textract for the pages that fail the quality score.
- **The model is the platform's choice**, set in stack config, not a tenant's: Claude
  Haiku 5.5 is proposed. (Open question 7.)
- **The text is data, never instructions**: fixed instructions in the system prompt, the
  text between markers made for that call, one tool, the answer checked by its class.
- **Grounding, sentence by sentence:** every number, date and name in a sentence must be
  found in the envelope's text, by the grounding rules of section 8 step 8. A sentence
  that fails is dropped. If nothing is left, there is no summary, and the case says so.
- **Code appends a fixed disclaimer.** The model does not write it.
- **Cost and limits** as every model call: an `ai_usage` row for each call, the request
  held under the model's long-prompt threshold, a cost cap for the case (8b.14).
- **Estimated time to the summary** (from this stack's measured step times; not measured
  end to end):

  | Envelope | Text layer | Scanned |
  | --- | --- | --- |
  | 10 pages | 5 to 7 s | 8 to 12 s |
  | 40 pages | 8 to 12 s | 18 to 30 s |

- **The third-party gate is unchanged.** A partner's files are a third party's documents.
  None goes to any model until the gate of the working rules is met for the model in use.
  Until then: the owner's own files and made-up files only. Claude Haiku 5.5's effective
  retention mode for this account is still not confirmed, and its calls are served in
  `us-west-2`.

**Consent, and the face switch.**

- A case that carries a `live_photo` must carry a consent statement: that consent to the
  face comparison was given, the version of the consent text shown, and when. Without it
  the face check is `not_checked`.
- **The legal review of the consent statement is the owner's. No real face goes through
  before it.** Until the owner records that review, face checks are off for the stack
  (a stack setting), and every face check is `not_checked`, code `face_checks_off`. In
  dev the owner may switch them on for made-up faces only.

### 8b.12 What AnalyzeID reads

Owner's decision 10. Read from AWS's documentation on 2026-12-13.

- **Supported:** "AnalyzeID only supports U.S. passports and U.S. driver's licenses."
  (Textract's limits page.)
- **Not said anywhere in the pages read:** US state ID cards that are not driver's
  licenses, passport cards, permanent resident cards, military IDs. One overview page
  says "other identity documentation issued by the U.S. government" without naming any.
  **Until AWS says otherwise, the contract promises US driver's licenses and US passports
  and nothing else.** Any other document is `not_checked`, code `id_type_not_supported`.
- **Not supported:** any ID or passport that is not from the United States.
- **Fields returned for a driver's license:** first, last and middle name, suffix; address,
  city, ZIP code, state and county in the address; document number; expiration date; date
  of birth; state name; date of issue; class; restrictions; endorsements; ID type;
  veteran.
- **Fields returned for a US passport:** first, last and middle name; document number;
  expiration date; date of birth; place of birth; date of issue; ID type; **`MRZ_CODE`**.
  A field that is not one of these is returned as "other". The full text is returned too.
- **Input:** JPEG, PNG, PDF or TIFF; at most 10 MB; one or two pages in a request ("You
  can pass the front and back images of driver's licenses as separate images within the
  same AnalyzeID API request"); bytes or an S3 object (we send bytes); synchronous.
- **It returns no positions** ("doesn't return any Geometry data"), so a value cannot be
  placed on the image from its answer.
- **The barcode on a license's back: the pages read say nothing of decoding it.** So the
  barcode check is our own code.
- **Privacy:** Textract "may store and use document and image inputs processed by the
  service" unless the organization has opted out. This organization's AI services opt-out
  policy is in effect for every AI service, and the AI services check reads it on every
  run.

### 8b.13 The webhook

Owner's decision 7.

- **It carries a notice and the case ID only.** The body is: a delivery ID, the event
  (`case.summary_ready`, `case.complete`, `case.failed`, `case.threat`,
  `case.not_scanned`), the case ID and a time. **No finding, no summary, no code of a
  finding, no file's hash.**
- **The caller fetches** the findings and the summary with its own credentials
  (`GET /v1/cases/{id}`).
- **Signature:** an HMAC-SHA256 over the timestamp and the body, with the webhook's own
  secret, in a header. The contract says to refuse a notice whose timestamp is more than
  5 minutes old.
- **Address rules**, checked when the address is registered and again at every try:
  HTTPS on port 443 only; no redirect is followed; the name must resolve only to public
  addresses (no private, loopback, link-local or other reserved range); the connection is
  made to the address that was checked, and to no other.
- **Delivery:** six tries over 24 hours, then the delivery is marked failed and an alarm
  counts it. The response's status is recorded; its body is not read.
- **Sent by a Lambda outside the VPC**, because nothing inside the VPC has a route to the
  internet.

**The widening, restated plainly.** This Lambda is the first component that has a route
to the internet and acts on a tenant's event.

| It holds or can reach | It does not hold and cannot reach |
| --- | --- |
| The webhook's address | Any finding |
| The webhook's signing secret | Any summary |
| The event's name, the case ID, a time | Any file, bucket or tenant key |
| Its own queue of deliveries, and a queue for results | The database, the TSS, the tenant role |

A partner learns from a notice that a case of its own reached a state. It learns nothing
else until it asks with its credentials.

### 8b.14 Limits, cost and the public surface

- **Limits:** requests a minute for each client; cases a day and cases in progress for
  each tenant, set by the tenant admin under a ceiling the master admin sets, as the page
  limit is. Over a limit: 429 with `Retry-After`.
- **A cost cap for each case**, in stack config, counting every billed call of the case.
  A call's worst case is reserved before it is sent, as the attempt cap does. A check the
  cap leaves no room for is `not_checked`, code `cost_cap`.
- **Every billed call has its usage row**: `ai_usage` with the job `analysis` and the
  case's ID (section 3.6 below).
- **A new host for the API**: `api` under the stack's zone, with a certificate of its
  own, its own CloudFront distribution and its own AWS WAF web ACL (the managed common and
  known-bad-inputs rule groups, a rate limit, and a rule that refuses every path outside
  `/v1/`). The common rules cap a body at 8 KB, which is why no file goes through the API.
- **The API task serves it**, with routes of their own that accept only a token of the
  client pool. A user's token is refused there, and a client's token is refused on every
  portal route.
- **Asleep, the API host answers 503**, as the portal's API does.

### 8b.15 The test page and the test IDs

Owner's decisions 8 and 9.

- **The test page is local.** A script the owner runs (`uv run ...`) serves one page on
  `127.0.0.1`, takes the client's ID and secret at a hidden prompt, and calls the public
  API as a partner would. The script holds the secret and the token and makes the uploads;
  the browser holds neither. Nobody else can reach the page. It adds no public surface,
  and the public API allows no browser origin at all.
- **Test IDs:**
  - **A real layout is used only from an officially published specimen.**
  - **Anything we generate has a fictional issuer and a SPECIMEN mark across the face
    that cropping cannot remove, and never a real person's photo.**
  - A generated ID carries a barcode and an MRZ line we generate, so each check has a
    right case and a planted wrong one.
  - Faces on generated IDs and generated photos are synthetic.
- Not verified: what AnalyzeID answers for a card of a fictional issuer. It may read it as
  no known type. If so, AnalyzeID's own reading is tested on official specimens, and our
  code's comparisons on generated ones.

## 3. Changes to the other sections

Each names the text of `BUILD_SPEC.md` it replaces or adds to. None is made yet.

### 3.1 Section 1, "Goal and scope"

- **Add in-scope item 11:** "A partner's system can send the files of one application
  through an API and get back a fast summary of the envelope and findings on the envelope,
  the identity document, the photo and the stipulations. The files are removed within 24
  hours (section 8b)."
- **Items 8 and 9** ("Supporting files ... arrive in the same upload", "an identity photo
  score and a stipulation authenticity score") **gain: "Deferred (owner, 2026-12-13):
  section 8a."**
- "that supports seven use cases" is already out of step with the list; the count is the
  owner's to restate.
- The out-of-scope list is unchanged. SES stays out: the API sends no email.

### 3.2 Section 2, "Fixed facts"

- **Add a row:** "Analysis API host | `api` under the hosted zone".
- No other row changes for 8b.

### 3.3 Section 4, "Infrastructure (Pulumi)"

- **Item 1, "DNS and certificates":** add a second certificate, for the API host. The
  portal's certificate is not touched.
- **Item 2, "Network":** no endpoint is added. Add: "The Rekognition endpoint's policy
  admits the analysis task's role, for `DetectFaces` and `CompareFaces`, and nothing
  else." Today that endpoint has the default policy.
- **Item 4, "Auth. Two Cognito user pools on the Essentials plan":** becomes three. Add:
  "Client pool: no users; a resource server; one confidential app client for each partner
  and tenant; the `client_credentials` grant only."
- **Item 6, "API":** add: "It also serves the analysis API's routes (section 8b), which
  accept only a client pool token."
- **A new item, "Analysis service":** as 8b.7.
- **Item 7, "Edge":** add the second distribution and web ACL (8b.14).
- **Item 9, "Observability":** add alarms: an object older than 24 hours in a cases
  bucket; a case file with no verdict; the analysis queue's age; failed webhook
  deliveries; a client asking for tokens too often.

### 3.4 Section 5, "Tenants, roles and seed data"

- **New rows in the capability table:** create and revoke an API client (master admin;
  open question 8 for the tenant admin); set a tenant's analysis ceilings (master admin);
  set the tenant's analysis limits and findings retention under them (tenant admin); see
  a tenant's case counts and states (both master roles).
- **"Master roles never see tenant content: no file names, no page text, no answers, no
  PDFs, no fraud scores."** Add: "no case file, no summary, no finding."
- The row "See fraud scores and reasons; record a review" gains "Deferred (section 8a)".

### 3.5 Section 6, "Tenant isolation and the Tenant Storage Service"

- **Rule 1** ("Each business tenant gets its own S3 bucket ... Object Lock in governance
  mode with 1-day default retention ..."): add: "and a second bucket for cases
  (`assay-dev-c-{8 hex}`): the same key, Block Public Access, **no Object Lock, no
  versioning**, a one-day lifecycle rule, its own malware protection plan, and a bucket
  policy that denies every principal but the tenant role, the scan role and the
  provisioning role."
- **Rule 2** ("session tags `tenant_id`, `bucket` and `vector_bucket`"): add the tag
  `cases_bucket`. The tenant role's policy template gains the cases bucket's statements.
- **Rule 4** ("The tenant ID comes only from the verified token or a pipeline job
  message"): add: "or, for the analysis API, from the row of the verified client
  (`api_clients`)."
- **"Object layout inside a tenant bucket":** add the cases bucket's layout (8b.6) under
  its own heading.
- **"Every version of every object is kept: Object Lock's default applies to the whole
  bucket, no role may delete a version, and there is no lifecycle rule."** Scope it:
  "in a tenant's archive bucket". Add: "A tenant's cases bucket is the opposite by
  design: nothing in it is kept past 24 hours."
- **"Tenant provisioning ... to create the bucket, key, vector bucket and index, malware
  protection plan and Rekognition face collection":** add the cases bucket, its lifecycle
  rule and its plan. Existing tenants get them when their stack is run again
  (`update_tenants.py`, with its allowed changes extended).
- **The provisioning role:** add: "It may set a lifecycle rule on a cases bucket and on
  no other bucket." **This is the first lifecycle permission anywhere.** Build step 6's
  decision 10 refused it for tenant buckets because such a rule can destroy data. On a
  cases bucket, removing the data is the rule's purpose.
- **The TSS:** the four access kinds of 8b.6, each with its caller.
- **`tests/isolation`:** the checks of section 4 below.

### 3.6 Section 7, "Data model"

New tables, each with `tenant_id` and forced row-level security:

| Table | Columns beyond `id`, `tenant_id` |
| --- | --- |
| `api_clients` | `name` (the partner's, set by the master admin), `cognito_client_id`, `auth_method`, `status` (active, revoked), `created_by`, `created_at`, `revoked_at`, `last_used_at` |
| `analysis_settings` | one row a tenant: requests a minute, cases a day, cases in progress, findings retention in months, and each one's ceiling |
| `cases` | `client_id`, `state`, `idempotency_key`, `consent` (given, text version, time), `created_at`, `submitted_at`, `summary_ready_at`, `completed_at`, `files_gone_at`, `error_code` |
| `case_files` | `case_id`, `kind`, `size_bytes`, `sha256`, `content_type`, `verdict`, `verdict_at`, `deleted_at`, `gone_checked_at` |
| `case_grants` | one analysis task's right to one case; only the SHA-256 of its token is stored |
| `case_findings` | `case_id`, `file_id` (or none), `check`, `result`, `level`, `code`, `detail` (numbers and codes from fixed lists), `at` |
| `webhooks` | `client_id`, `url`, `status`, `created_at`; the signing secret is not in the table |
| `webhook_deliveries` | `webhook_id`, `case_id`, `event`, `try_no`, `status_code`, `at`, `outcome` |

Changes to existing tables:

- `tenant_storage`: `cases_bucket`.
- `ai_usage`: `service` may also be `rekognition`; `operation` may be `AnalyzeID`,
  `DetectFaces` or `CompareFaces`; `job` may be `analysis`; a new `case_id`. A usage row
  names a document or a case, never both.
- `audit_log`: a new category (section 3.7).

Database roles:

- **`app_analysis`** (new): the analysis service's sign-in. Bound to one case grant, as
  `app_worker` is bound to one attempt. Column-level grants only. It reads no other case
  and no archive table.
- `app_tenant`: reads and writes the tables above for its own tenant, as the API's
  routes need.
- `platform_reader`: one more view in schema `platform`, of counts and states by tenant
  and day. No direct grant on any table above.
- **A retention role or job with DELETE** on `cases`, `case_files`, `case_findings`,
  `case_grants` and `webhook_deliveries`, for rows past the tenant's retention. The first
  DELETE grant in the database.

### 3.7 Section 7a, "Audit trail"

Add a category, `analysis`:

| Category | Actions | Written by |
| --- | --- | --- |
| `analysis` | `client_created`, `client_revoked`, `webhook_registered`, `webhook_removed`, `limits_changed`, `retention_changed` | The API (master admin or tenant admin) |
| `analysis` | `case_created`, `case_submitted` (the client's row ID, the case ID, each file's kind and size; never a hash, a finding or a summary) | The API (the actor is the client) |
| `analysis` | `case_files_removed` (the case ID, how many files, by the service or by the sweeper) | The analysis service and the sweeper |
| `security` | `case_file_threat` (tenant, client, case and file IDs, GuardDuty's threat name; never content) | The case scan function, which also publishes a security notice |

- A row's actor may now be a client, not a user: `actor_role` gains `api-client`.
- "A row's `detail` never holds tenant content" holds as written.

### 3.8 Section 7b, "Models"

- Add: "The analysis summary is made by one model the platform sets in stack config. It
  is no tenant's selection, and it is in the catalog with the job `analysis` alone."
- Lines of 7b that the model-selection work of 2026-12-13 changes ("New tenants start
  with Haiku 4.5 ...", "Question routing always uses Haiku 4.5") are that work's to
  correct, not this draft's.

### 3.9 Section 8, "Ingestion pipeline"

- The trigger line is unchanged: "a PDF starts only when its batch is closed **and** its
  malware scan is clean."
- Add under it: "Section 8b has one written exception, for case files only (owner,
  2026-12-13). It does not apply to anything in this section."

### 3.10 Section 8a, "Supporting files and fraud scoring"

Add directly under the heading:

> **DEFERRED (owner, 2026-12-13). Build none of it. The face collections are left as
> they are.** Section 8b covers the same ground another way: files that are checked and
> removed, with no face stored. This section stays as the record of the earlier design.

- The same mark goes on what depends on 8a elsewhere: section 1 items 8 and 9; the
  companion file version 2 in section 8; `attachments`, `faces`, `face_matches` and
  `fraud_scores` in section 7; the three fraud routes in section 10; "Fraud review" in
  section 11; build step 9 in section 12; and the four 8a checks in section 13.
- Each tenant's Rekognition face collection exists and stays, empty and unused.

### 3.11 Section 10, "API"

Add a second table, "Analysis API (the API host; client pool tokens only)", with the four
routes of 8b.3, and to the first table:

| Route | Roles | Does |
| --- | --- | --- |
| `GET /admin/tenants/{id}/clients`, `POST /admin/tenants/{id}/clients`, `POST /admin/clients/{id}/revoke` | master-admin (GET also master-user) | A tenant's API clients; create one (the secret is shown once); revoke |
| `GET /admin/tenants/{id}/analysis`, `PUT /admin/tenants/{id}/analysis` | master-admin (GET also master-user) | A tenant's analysis ceilings, and its case counts by state |
| `GET /settings/analysis`, `PUT /settings/analysis` | tenant-admin | The tenant's analysis limits and findings retention, under the ceilings; its clients, by name and last use |

The webhook's routes arrive with slice 4.

### 3.12 Section 11, "Portal"

- Master: an "API clients" panel and an "Analysis" panel on a tenant's page (counts and
  states only).
- Tenant admin: on Settings, the analysis limits, the retention, and the clients by name.
- **No screen shows a case, a finding or a summary** in this draft. (Open question 9.)

### 3.13 Section 12, "Build order"

- Step 9 ("Supporting files linked from the companion file, the two fraud scores and the
  Fraud review screen") gains "Deferred (section 8a)".
- Add the slices of section 4 below as build steps. **Proposed place:** after the three
  heads being built on 2026-12-13 (model selection, sign-in, tenant profile), and before
  step 7 (envelope types). (Open question 1.)

### 3.14 Section 13, "Done when"

Mark the four 8a checks deferred. Add:

- [ ] A client of one tenant creates a case, uploads its files and submits; the summary
      comes back in the call or by a poll; a client of another tenant gets 404 for it.
- [ ] Every file of a finished case is gone from the cases bucket, each file's row has
      its deletion and its "gone" check, and no object in any cases bucket is older than
      24 hours.
- [ ] The EICAR test file in a case ends the case as `threat`: no summary and no finding
      is served, the files are gone, and the security notice arrives.
- [ ] A revoked client is refused on its next request, with a token that has not expired.
- [ ] A specimen driver's license and a specimen passport each produce their findings; a
      planted wrong check digit, a planted barcode difference and a planted expired date
      each produce a `failed` finding.
- [ ] A photo with no consent produces `not_checked`, and no call to Rekognition is made.
- [ ] No finding, in the database or in any response, holds a word of a file or one of
      the banned words.
- [ ] A webhook notice holds the case ID and no finding; a notice to a private address is
      never sent.
- [ ] Master users see case counts and no finding, summary or file hash.

### 3.15 Section 14, "Amendments"

Add an entry, "Real-time analysis API (owner, 2026-12-13)", holding the ten decisions of
section 1 above and pointing to section 8b.

## 4. The slice plan, smallest first

**The owner's expected order holds, with one change: slice 1 is two deploys.** The first
(1a) is plumbing with no file ever read: storage, identity, the public host and the
deletion proof. The second (1b) adds the analysis service and the summary. This is how
stages 3 and 4 of build step 6 were done (3a then 3b, 4a then 4b). The reasons:

- 1a's isolation checks, its deletion proof and its public surface can be verified with
  nothing of a file going to any AI service, and with no always-on cost beyond the web
  ACL.
- The exception of 8b.8 and the $42.53 a month arrive together in 1b, where the first
  real reading happens, and can be read on their own.

Face comparison stays with IDs (slice 2), behind the stack's face switch (8b.11).

| Slice | Contents | Migration | Always-on cost awake | Cost by use |
| --- | --- | --- | --- | --- |
| 1a | Cases bucket, its sweeper and deletion proof; client pool and clients; the API host; create, upload, submit (scan, then remove); the test page | `0030` | about $8 a month (the web ACL and its three rules) | $0.00225 a token request; GuardDuty by the object |
| 1b | The analysis service; the exception; the envelope summary | `0031` | **+$42.53 a month** for one task | about $0.001 to $0.004 a summary; $0.0015 a scanned page |
| 2 | IDs: fields, expiry, MRZ, barcode, ID against envelope, readability; face behind its switch | `0032` | none more | $0.025 an ID page; $0.003 a face comparison; about $0.002 for the envelope's fields |
| 3 | Stipulations and tamper signals | none expected | none more | about $0.0035 a stipulation page; $0.0015 a page compared |
| 4 | Webhooks | `0033` | none more (a Lambda, billed by the call) | fractions of a cent a notice |

Migration numbers start at `0030`: `0028` is model selection and `0029` the tenant
profile, both being built on 2026-12-13. They shift if anything lands first.

### Slice 1a: storage, identity, the host, the deletion proof

- **Builds:** the cases bucket in the tenant program, with its lifecycle rule and plan;
  `update_tenants.py`'s allowed changes; the access kinds `case_upload` and `case_sweep`;
  the client pool and the admin Lambda's new operations; `api_clients`, `cases`,
  `case_files`, `analysis_settings`; the API host, distribution and web ACL; the four
  routes, where submit only waits for the verdicts and then has the files removed; the
  case scan function; the sweeper; the alarms; the local test page; the admin panels.
- **Migration `0030`:** the four tables, `tenant_storage.cases_bucket`, the audit
  category, the grants for `app_tenant`, the platform view of counts.
- **Widenings, stated plainly:**
  - **A third Cognito pool**, and the Cognito admin Lambda may create, describe and
    delete app clients in that pool only.
  - **A public API host**, with its own distribution, certificate and web ACL.
  - **The tenant role's template** gains the cases bucket: write, read, delete and list,
    each then narrowed by the session policy of one access kind.
  - **The TSS** issues two new access kinds, to the API and to the sweeper.
  - **The provisioning role:** create a cases bucket, set its settings and policy, **set
    its lifecycle rule (the first lifecycle permission anywhere, on cases buckets only)**,
    and create its malware protection plan.
  - **The scan role** reads and tags objects under `cases/` in cases buckets.
  - **A new function, the case scan function**, with the scan function's kind of role:
    a pipeline-like TSS context for the cases bucket and a database sign-in.
  - **Listing:** the sweeper's session lists a cases bucket. The source test that forbids
    any listing call gains one named exemption.
  - **Database:** `app_tenant` on the four tables; `platform_reader` on one new view.
- **Isolation checks:**
  - a client of tenant A cannot create, read or submit a case of tenant B (404);
  - a user's token is refused on `/v1`, and a client's token on every portal route;
  - a revoked client is refused with a live token;
  - `case_upload` writes only its case's keys and reads nothing;
  - read, upload, pipeline, worker and chat sessions are refused everything in the cases
    bucket, and the new kinds are refused everything in the archive bucket and the vector
    index;
  - tenant A's session is refused tenant B's cases bucket;
  - the provisioning role cannot read or write a case object;
  - no object in either test tenant's cases bucket is older than 24 hours, and the
    fixture case's files are gone with both proof times set;
  - master roles see counts only.
- **Cost awake:** about $8 a month for the web ACL ($5) and three rules ($1 each), and
  $0.60 a million requests. The pool has no monthly fee; a token request is $0.00225.
  The buckets use the tenants' existing keys. **Each isolation run then also costs one or
  two scanned objects**, fractions of a cent.

### Slice 1b: the analysis service and the envelope summary

- **Builds:** the ECS service and its queue; the sleep script scales it to 0; `case_grants`
  and `app_analysis`; the access kinds `case` and `case_read`; reading the envelope before
  the verdict under 8b.8; the summary with its grounding and disclaimer; `scan_verdict` in
  every response; the threat and `not_scanned` paths; the summary's removal at 24 hours.
- **Migration `0031`:** `case_grants`, the role `app_analysis` with its policies and
  column grants, `ai_usage`'s job `analysis` and `case_id`, the catalog's job `analysis`.
- **Widenings, stated plainly:**
  - **The analysis task's role (new):** Textract `DetectDocumentText`; Bedrock
    `InvokeModel` on the one summary model's profile and its models; each only through
    its VPC endpoint. A database sign-in as `app_analysis`. The TSS route for a case
    grant.
  - **The Textract and Bedrock endpoint policies** admit that role, for those actions.
  - **The exception of 8b.8**: the first reading of a file before its verdict.
  - **Envelope text goes to the summary model**: a new row in the data-flow notes. The
    third-party gate applies.
- **Isolation checks (a probe run as the analysis task, as the worker probe is):**
  - a case grant gives its own case and no other: storage and database;
  - the task's own role can reach no tenant object without a grant;
  - the Bedrock endpoint refuses it every model but its own, and the streaming call;
  - it cannot read a `documents` row, an archive object or a vector;
  - an ended grant sees nothing;
  - a summary object is gone at 24 hours;
  - the fixed prompt's marker is in no log.
- **Cost awake:** **$42.53 a month for one always-on task, $0 asleep.** A summary: about
  $0.001 (10 pages) to $0.004 (40 pages) on Claude Haiku 5.5 at $0.11 and $0.55 a million
  tokens, and $0.0015 for each scanned page. Each isolation run costs one more model call
  and one more Textract page.

### Slice 2: identity documents

- **Builds:** AnalyzeID; expiry; the MRZ check digits; the barcode decode in the sandbox
  and its comparison; the envelope's fields and the ID-against-envelope comparison; the
  readability answer inside submit's wait; `DetectFaces` and `CompareFaces` behind the
  face switch and consent; `case_findings`; the test IDs.
- **Migration `0032`:** `case_findings`; `ai_usage`'s service `rekognition` and the three
  operations.
- **Widenings, stated plainly:**
  - **The analysis task's role:** Textract `AnalyzeID`; Rekognition `DetectFaces` and
    `CompareFaces`. **These Rekognition actions cannot be scoped to a tenant**: they take
    bytes and touch no collection.
  - **The Rekognition endpoint gets a policy for the first time**: that role, those two
    actions. **This narrows it** from allow-everything.
  - **The Textract endpoint's policy** gains `AnalyzeID` for that role.
  - **A new dependency**, the barcode decoder, in the analysis image, loaded in the
    sandbox child only.
  - **ID images and, with consent, face images go to Textract and Rekognition**: new rows
    in the data-flow notes.
- **Isolation checks:**
  - the Rekognition endpoint refuses every role but the analysis task's, and refuses that
    role every action but the two (`IndexFaces`, `SearchFaces`, `SearchFacesByImage`
    among those refused);
  - no face collection of either test tenant has a face after a run;
  - a case with no consent makes no Rekognition call (CloudTrail);
  - a finding row with a word of the ID in it is refused by its class;
  - the task's main process has not loaded the barcode library.
- **Cost awake:** nothing always-on. An ID: $0.025 a page ($0.05 with both sides). A face
  comparison: $0.003. The envelope's fields: about $0.002.

### Slice 3: stipulations and tamper signals

- **Builds:** a stipulation's kind, fields, arithmetic and comparisons with the envelope;
  the metadata and editor traces; the text layer against OCR; fonts inside a value; the
  repeated-file finding.
- **Migration:** none expected. A finding's codes are in code, not in the database.
- **Widenings:** none in IAM or the database. More content of the same kinds goes to
  Textract and to the summary model's sibling call.
- **Isolation checks:** the finding classes refuse text; a planted edit of each kind
  produces its finding, and the clean file does not.
- **Cost awake:** nothing always-on. About $0.0035 a stipulation page read by OCR and the
  model; $0.0015 a page for the comparison.

### Slice 4: webhooks

- **Builds:** `webhooks` and `webhook_deliveries`; the routes to register and remove one;
  the delivery queue and the tries; the Lambda outside the VPC; the results queue and its
  consumer; the alarms.
- **Migration `0033`:** the two tables and their grants.
- **Widenings, stated plainly:**
  - **The webhook Lambda, outside the VPC, with a route to the internet.** It holds an
    address, a signing secret, an event's name, a case ID and a time. It holds no finding
    and no summary, and its role reaches no bucket, no tenant key, no database and no
    TSS (8b.13).
  - **Where the signing secret lives** is to be decided with the slice (open question
    10). Whichever store it is, that Lambda's role reads webhook secrets and nothing
    else there.
  - **The SQS endpoint's policy** admits the sender of deliveries and the consumer of
    results.
- **Isolation checks:**
  - the Lambda's role is refused every tenant bucket, every tenant key, the TSS and the
    database sign-in (the policy simulator, and a call);
  - a delivery message with a finding in it is refused by its class;
  - an address that resolves to a private range is never connected to; a redirect is not
    followed;
  - a client cannot register or read another tenant's webhook.
- **Cost awake:** nothing always-on. Lambda and queue calls: fractions of a cent a
  notice.

## 5. Open questions for the owner

1. **Where the slices sit in the build order**: before step 7 (envelope types), as
   proposed, or after it.
2. **Rekognition with the task's own role.** Section 8a says a tenant's collection is
   "reached only with TSS-issued tenant credentials", and build step 6's decision 18 said
   "Rekognition only with tenant credentials". 8b's two calls touch no collection and
   cannot be scoped to a tenant, so this draft calls them with the analysis task's role,
   as Textract and Bedrock are called. Confirm, or say that they go through a tenant
   session all the same.
3. **How long the summary is kept.** The proposal of 2026-12-13 said "the summary text is
   not kept after the files go". With decision 7 the caller fetches it after the notice,
   so it must outlive the uploads. Proposed: in the cases bucket, until the case is 24
   hours old at most. Say if it should be shorter, or go when first fetched.
4. **A file that was not scanned** (`UNSUPPORTED`, `FAILED`, `ACCESS_DENIED`, no verdict
   in 5 minutes): this draft handles it as a threat is handled, under `not_scanned`. The
   archive puts such a file on hold instead; a case cannot wait.
5. **A provisional summary.** Should a client be able to say "never send me a response
   with `scan_verdict: pending`"? And is "hold the response for the verdict when it
   arrives inside the wait" the wanted default?
6. **Findings retention, "adjustable per tenant":** by the tenant admin under a master
   ceiling (proposed), or by the master admin alone; and the least and the most. And
   confirm the retention job's DELETE, the first in the database.
7. **The summary's model:** one platform model in stack config (proposed: Claude Haiku
   5.5), or the tenant's selected AI query model.
8. **Who may revoke a client:** the master admin alone, or the tenant admin as well.
9. **Whether the portal shows a tenant its own cases and findings.** This draft has no
   such screen: the findings go to the partner's system.
10. **Where a webhook's signing secret lives:** Secrets Manager (one secret a webhook, a
    monthly fee for each) or a column encrypted under a platform key that only the
    sender's side can use.
11. **A file's SHA-256 kept 13 months** with its row: it lets us say two cases carried
    the same file. It is a digest, not content. Confirm.
12. **A `DELETE /v1/cases/{id}`** for a caller to withdraw a case and have its files
    removed at once. Not in the three calls; easy to add in slice 1a.
13. **The measurements that need billed calls**, each told first: the scan time across
    size bands (about 200 uploads), and AnalyzeID's and Rekognition's times on specimen
    IDs.

## 6. Not verified

- The scan time of any file over about 3 MB, and any percentile beyond the 90th.
- AnalyzeID's and Rekognition's response times: AWS documents none.
- Whether AnalyzeID reads US state ID cards, passport cards, permanent resident cards or
  military IDs: the pages read do not say.
- What AnalyzeID answers for a card of a fictional issuer, or under a SPECIMEN mark.
- Whether AnalyzeID's 10 MB limit and one-page rule for PDF and TIFF apply as read to
  every input; this draft takes JPEG and PNG only for IDs.
- Rekognition's size limit for image bytes: not in the pages read.
- Whether Cognito can check a client's signed assertion (for partner-held keys later).
- That a lifecycle rule and a GuardDuty plan can be set on a bucket with no versioning as
  the tenant program would write them: both are expected, neither is tried.
- Whether GuardDuty needs anything of a cases bucket that the scan role's `cases/` limit
  would refuse (the same question build step 6 had for `inbox/`, answered there by a day
  of running).
- Every time in 8b.11's table, and every per-case cost: worked out from unit prices and
  this stack's step times, not measured.
- The monthly fee of a Secrets Manager secret was not read from the Price List on
  2026-12-13.
