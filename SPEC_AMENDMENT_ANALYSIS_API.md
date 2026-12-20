# Draft amendment to BUILD_SPEC.md: the real-time analysis API (section 8b)

**Status: approved by the owner on 2026-12-19, with the changes of section 8.** Written
on 2026-12-13; revised on 2026-12-19 with the owner's answers to its thirteen questions and
seven additions; approved the same day with changes, which are made in this file and listed
in section 8. `BUILD_SPEC.md` is not changed by this file yet, and nothing in it is built.
No code was written for it.

- **Slice 1a starts when the owner says go, after the next wake.** Not before.
- **Each widening is still stated for the owner's decision when it is built.** The
  approval is of the design, not of any grant, permission or read path.

What is in this file:

1. The owner's decisions: the ten of 2026-12-13, and the answers and additions of
   2026-12-19.
2. The draft of a new section 8b.
3. The changes each other section would need, each naming the text it replaces or adds to.
4. A slice plan, smallest first: for each slice its migration, its widenings, its
   isolation checks and its cost to run awake.
5. What is needed from the owner, and what is still open.
6. What is not verified.
7. What changed in the revision of 2026-12-19.
8. The changes the owner approved it with (2026-12-19).

Facts marked "read 2026-12-13" or "read 2026-12-19" were read that day from AWS's own
pages, the AWS Price List, Service Quotas, or this stack's own logs, read-only. Times
marked "estimated" are not measured.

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

### The owner's answers to the thirteen questions (2026-12-19)

| # | Question | Answer |
| --- | --- | --- |
| 1 | The order | Slices 1a and 1b, then envelope types, then slices 2 to 4 |
| 2 | Rekognition with the task's own role | Yes: the two face calls under the task's own role |
| 3 | How long the summary is kept | Until the case is 24 hours old. Not removed on first fetch |
| 4 | A file that was not scanned | As drafted: it ends the case as `not_scanned`. Count them and alarm |
| 5 | A provisional summary | **Changed.** Work may start before the verdict, but nothing is released until the verdict is clean. No provisional response, and no "discard what you received" clause. An opt-in may come later if measurements show the wait matters |
| 6 | Findings retention | The tenant admin sets it from 1 to 13 months. The master admin sets the ceiling, default 13. Rows are removed by one database function that deletes only rows past retention; the job's role may run that function and holds no DELETE grant |
| 7 | The summary's model | **Replaced.** A third designation for each tenant, beside ingest and AI query, under the same rules: the master admin enables models for a tenant, the tenant admin selects, and a model in use by any tenant cannot be deactivated. Offered for summaries: Claude Haiku 5.5 (the default for new tenants), Claude Sonnet 5.5 and Claude Opus 5.5. The summary step holds nothing tied to one vendor. Slice 1b measures seconds and cost for a summary on each model |
| 8 | Who creates and revokes a client | The master admin creates clients and handles the partner agreements. The tenant admin sees its own clients by name and may revoke one |
| 9 | Screens | No screen shows a case, a finding or a summary. The tenant does see its case counts and cost |
| 10 | The webhook's signing secret | Decided with slice 4. The owner leans to an encrypted column under one dedicated key |
| 11 | A file's SHA-256 | Yes: kept, within the tenant, for the tenant's retention |
| 12 | `DELETE /v1/cases/{id}` | Yes, in slice 1a |
| 13 | The billed measurements | Yes, up to about $10 in all. The owner is told before each run |

### The owner's additions (2026-12-19)

| # | Addition | Where |
| --- | --- | --- |
| A | A tenant may be its own partner. One client for each partner and tenant, as drafted | 8b.2, 8b.4 |
| B | The client pool's token endpoint is at a name of our own under the zone. It is the third of the four custom domains the account allows | 8b.4 |
| C | Repeat applicants, **design only**: tenant-keyed digests of a few identity values, captured when a case is processed, off by default, kept for the tenant's retention, never visible to master roles. **Marked for the owner's legal review. Built with slice 2 only if the owner approves** | 8b.16 |
| D | The pre-funding package check is a planned later slice, after envelope types | section 4 |
| E | The service scales on queue age. Slice 1b measures seconds for a case and states cases for a task | 8b.7 |
| F | The summary's wording and its disclaimer are the owner's to have reviewed, as the consent statement is | 8b.11 |
| G | The web ACL's monthly fee is charged asleep too | 8b.14, section 4 |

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
| Partner | Whoever runs the system that sends cases for a tenant. **A tenant may be its own partner** (owner, 2026-12-19): its own system then holds the client |
| Client | One partner's system acting for one tenant. It has its own credentials. One client for each partner and tenant |
| Case | One request for analysis: one envelope and the files that go with it |
| Case file | One uploaded file of a case, of one kind: `envelope` (a PDF), `id_front`, `id_back`, `passport`, `live_photo`, `stipulation` |
| Check | One fixed test, in code, on a case's files. It has a code |
| Finding | The stored result of one check: `passed`, `failed` or `not_checked`, a level and a code |
| Summary | A short text about the envelope, made by one model call over its text |
| Verdict | GuardDuty's malware scan result for one case file |
| Cases bucket | A tenant's second bucket, for case files only |

### 8b.3 The calls

All routes are under `/v1` on the API host (8b.14). Every request carries a bearer token
from the client pool (8b.4). Bodies are JSON and small: no file ever goes through the API.

| Call | Does |
| --- | --- |
| `POST /v1/cases` | **Create.** Takes, for each file, its kind, size in bytes, SHA-256 and content type; the consent statement (8b.11); an `Idempotency-Key` header. Returns the case ID and, for each file, a file ID and a presigned PUT link |
| `PUT` to each link | **Upload**, straight to the cases bucket. Each link is for one key, lasts 15 minutes, and signs the length, the content type and the SHA-256 checksum, as an archive upload's link does (build step 6, the owner's decision 12) |
| `POST /v1/cases/{id}/submit` | **Submit.** Starts the analysis. With `wait` (seconds, at most 25) the call stays open until the summary can be released (8b.8) or the time is up. It answers with the case's state, and the summary if it is released |
| `GET /v1/cases/{id}` | **Poll.** The case's state, each file's verdict, and what has been released: the findings, and the summary while it is kept |
| `DELETE /v1/cases/{id}` | **Withdraw** (owner, 2026-12-19; slice 1a). The case is marked `withdrawn`, its work stops, nothing more of it is released, and its files and its summary are removed at once, with the deletion proof recorded. Its row and its usage rows stay for the tenant's retention. A second call answers the same |

- A case's states: `created`, `submitted`, `summary_ready`, `complete`, `failed`,
  `threat`, `not_scanned`, `withdrawn`. The last five are final.
- **`summary_ready` means released**: the summary is made and every file's verdict is
  clean (8b.8). A summary that is made while a verdict is still due is not a state a
  caller can see.
- Submit is refused (409) until every registered file has arrived with the size and
  SHA-256 it was registered with. A file that differs is refused by S3 itself (the signed
  checksum); the analysis checks the stored size and hash once more.
- No route returns a file, a link to read a file, or a page's text. A case file can be
  written once and never read back by anyone outside the platform.
- A case's ID is a random UUID. A case of another tenant answers 404, never 403.

### 8b.4 Client identity

OAuth 2.0 client credentials (owner's decision 5).

- **A third Cognito pool**, with no users: a resource server, and one confidential app
  client for each partner and tenant. The only grant is `client_credentials`. No user
  sign-in of any kind, and no sign-in page is ever shown.
- **The token endpoint is at a name of our own** (owner, 2026-12-19): `api-auth` under the
  stack's zone, a Cognito custom domain of the client pool. A client asks for its token at
  `https://api-auth.<zone>/oauth2/token`, and never at an `amazoncognito.com` address.
  - **It is the third of the four custom domains the account allows** (Service Quotas,
    read 2026-12-19: "Custom domains per account", 4, not adjustable). The two sign-in
    hosts are the first two. One is left.
  - **Why that name:** Cognito requires a custom domain's parent to have an address
    record, and the zone's own name has one (the tenant portal), as it does for the two
    sign-in hosts. A name under the API host would need the API host to exist first.
  - **Its own certificate**, for that one name. The sign-in certificate lists exactly the
    two sign-in hosts, and a test holds it to that.
  - **Its minimum TLS is held as the sign-in hosts' is** (way B, owner, 2026-12-18): the
    domain is at managed login version 2 so that AWS refuses less than `TLS_V1_2_2021`,
    and the deployment check and the isolation run fail unless it reads `TLS_V1_2_2021`
    or `TLS_V1_3_2025`.
  - A pool has no other address: no prefix domain.
- **A table maps the client to its tenant** (`api_clients`), and it is read on every
  request: the token's `client_id` must be a row that is `active`, and that row's tenant is
  the request's tenant. A client that is revoked there is refused at once, whatever its
  token says. The token itself carries no tenant.
- **The tenant ID comes from that row and from nowhere else**: never from the body, the
  path or a header. This is a third source for rule 4 of section 6 (section 3.5 below).
- **Rotation** is a second client for the same partner and tenant. Both work during the
  overlap; the old one is then revoked.
- **A client's token lasts 60 minutes** (owner, 2026-12-19). It is set on each app client
  when it is made, not left to Cognito's default, and a test holds the number. A token
  cannot be refreshed: the client asks for a new one with its credentials. A token's
  lifetime never keeps a revoked client alive: the client's row is read on every request.
- **Tokens are cached by the caller.** A token request is billed ($0.00225 each, read
  2026-12-13), so the contract says: ask for a token only when the one held is near its
  end. A client that asks more often than a set number of times an hour is alerted on.
- **Who creates a client** (owner, 2026-12-19): **the master admin**, for one tenant,
  through the Cognito admin Lambda outside the VPC (a new operation of it). The master
  admin also handles the partner agreements, which are outside the system. The secret is
  shown once on the screen and stored by us nowhere.
- **The Cognito admin Lambda may create, list and delete app clients in the client pool,
  and nothing else there** (owner, 2026-12-19). **It may not describe one**, because
  Cognito's description of a client returns its secret.
  - Create returns the new client's secret in its own answer: that one answer is the only
    time the secret passes through anything of ours. It goes to the master admin's screen
    and is written to no table, log, audit row or queue.
  - List returns each client's ID and name, and no secret.
  - Delete is the revocation: the client's row is marked revoked first, in the request's
    own transaction, so the client is refused at once whatever Cognito then does.
  - **Describe is not needed, and is not granted.** A client's state and last use are in
    our own table. A client's settings are read in the isolation run with the owner's own
    credentials, as the portal clients' are.
  - **Stated plainly: Cognito itself keeps the secret.** Whoever holds
    `cognito-idp:DescribeUserPoolClient` on the client pool can read it back: today the
    account's administrator role, and no role of this stack. "Shown once" is our screen's
    rule, not Cognito's.
  - The same Lambda's role may not update a client either: a client is made once, with its
    settings, and replaced by a second one for a rotation.
- **Who sees and revokes a client** (owner, 2026-12-19): **the tenant admin sees its own
  tenant's clients by name, with each one's state and last use, and may revoke one.** The
  master admin may revoke one too. A tenant admin cannot create a client, see a secret, or
  bring a revoked client back. A revocation is an audit row naming who did it.
- **A tenant that is its own partner** gets its client the same way: the master admin
  creates it, and the tenant's own system holds the secret.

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
  | `case_remove` | The API, for a case its client withdrew | Delete the objects under that one case's prefix, and list that prefix to see them gone. It reads nothing |
  | `case_scan` | The case scan function, for the case a scan verdict or a submit names | Read the size and checksum of that case's upload objects, never an object's content; delete the objects under that one case's prefix, the summary among them; list that prefix to see them gone |
  | `case_sweep` | The cases sweeper | List the bucket; delete objects |

  The five access kinds of today (read, upload, pipeline, worker, chat) get nothing in the
  cases bucket, and the six new ones get nothing in the archive bucket, the vector index
  or the face collection.
- **The TSS decides from the case's own row, not from what its caller says** (owner,
  2026-12-19):
  - `case_read` is issued **only for a case that is released** (8b.8): never while a
    verdict is due, and never for a case that ended `threat`, `not_scanned` or
    `withdrawn`;
  - `case_remove` is issued only for a case that is `withdrawn`;
  - `case_scan` is issued only for a case that has a registered file, and its tenant is
    the row's.
  The TSS reads the case's state through one lookup function, as it reads a worker's
  grant: a new read for the TSS's database role, stated when it is built.
- **Who removes a case's files**, by slice:

  | When | Slice 1a | From slice 1b |
  | --- | --- | --- |
  | Every verdict is clean and the case is submitted | The case scan function, under `case_scan`: slice 1a reads nothing, so there is nothing to wait for | The analysis service, under `case`, when the last check that reads the files has ended |
  | A threat | The case scan function, under `case_scan`, at once, submitted or not: every file of the case | The same, and the summary object with them |
  | A file GuardDuty did not scan (its own verdict) | The case scan function, under `case_scan` | The same, and the summary object with them |
  | No verdict within 5 minutes | The sweeper, under `case_sweep` | The same, and the summary object with them |
  | The client withdrew the case | The API, under `case_remove` | The same |
  | Anything older than 24 hours | The sweeper, under `case_sweep`; then the lifecycle rule | The same |

  - **The case scan function acts on two things**: a scan verdict for a registered case
    file, and a "submitted" message the API puts on the cases queue (a verdict can arrive
    before the submit, or after it). Whichever comes last finds the case both submitted
    and clean, and has the files removed.
  - So the API sends to the cases queue from slice 1a on. In slice 1b the same message
    is what starts the analysis.
- **Malware protection:** a second GuardDuty plan for each tenant, on the cases bucket's
  `cases/` prefix.
- **Deletion, five ways** (the table above says who and under which access kind):
  0. **A withdrawn case** (`DELETE /v1/cases/{id}`): its uploads and its summary are
     deleted at once.
  1. **A threat, or a file that was not scanned**: every file of the case **and its
     summary object** are deleted at once (owner, 2026-12-19). Nothing of such a case is
     left in the bucket to serve.
  2. **After clean verdicts**: in slice 1a the case scan function deletes a submitted
     case's uploads; from slice 1b the analysis service does, as soon as the last check
     that reads them has ended.
  3. **An hourly sweeper** deletes everything of any case that is older than 24 hours,
     the summary included.
  4. **A one-day lifecycle rule** on the bucket is the backstop. S3 applies such a rule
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
  **until the case is 24 hours old, and is not removed when it is first fetched** (owner,
  2026-12-19). A withdrawn case's summary goes at once. It is never in the database.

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
  - Each further task costs the same again for the hours it runs.
  - **No new VPC endpoint is needed**: every endpoint the service calls exists (read
    2026-12-13). Its queue costs fractions of a cent.
- **Scaling: on queue age** (owner, 2026-12-19). The service adds a task when the oldest
  waiting case has waited longer than a set number of seconds, and removes one when the
  queue has been empty for a set time. The least (1 in dev, while awake) and the most
  (**at most 2 in dev**, owner, 2026-12-19; set after the measurement) are stack config,
  so the cost has a ceiling: the most tasks times $42.53 a month, $85.06 in dev.
  - Queue age, not queue length: a case's promise is a time, and one slow case holds a
    task whatever the length of the queue.
  - A new task takes 18 to 28 seconds to start (measured, build step 6), so scaling
    protects the minutes after a burst begins, not its first seconds. The first seconds
    are what the always-on task is for.
  - **Slice 1b measures seconds for a case and states cases for a task**: how many cases
    one task finishes in a minute at each envelope size, and so how many tasks a stated
    rate of cases needs. The thresholds are set from those figures, not before them.

### 8b.8 Reading before the scan verdict: a written exception, for cases only

Owner's decision 3.

**The archive pipeline's rule does not change**: "a PDF starts only when its batch is
closed and its malware scan is clean" (section 8). Nothing of an archive upload is opened
before its verdict.

**The exception** (as changed by the owner on 2026-12-19: **work may start before the
verdict, but nothing is released until the verdict is clean**). A case file may be read
before its verdict, under these rules and no others:

1. Before the verdict, a file is opened **only in a sandbox child**, and its bytes go
   **only to AWS services** (Textract, Rekognition) from the task's main process, which
   forwards them unopened. Text read from it goes to Bedrock as data.
2. Before the verdict, nothing of the file is copied anywhere but the task's own disk and
   memory. It is never copied to the archive bucket, the vector index or the database.
3. **Nothing made from a case is released to anyone until every file of the case has a
   clean verdict**: no summary, no finding, no readability answer, in no response and no
   webhook notice. Until then a response holds the case's state and each file's verdict
   (`pending` or `clean`) and nothing else. There is no provisional response.
   - The summary and the findings may be ready first. They wait: the findings in the
     task's memory, the summary in the cases bucket.
   - A submit's `wait` holds for both: the summary made and every verdict clean.
   - **Release is a storage control as well as the API's rule** (owner, 2026-12-19):
     - **the summary:** the API can read a summary object only with a `case_read`
       session, and the TSS issues one only for a case that is released (8b.6). Before
       that the API holds no credentials that reach the object, whatever its code does;
     - **the findings:** they are written to the database only at release. Before it there
       is no row for a route to return. The cost: a task that dies between making the
       findings and the release makes them again;
     - **the isolation run proves it**: for a fixture case whose summary is made while a
       verdict is withheld, the TSS refuses `case_read`; for a case that ended `threat`,
       `not_scanned` or `withdrawn` it refuses it too; for a released case it issues it,
       for that case's summary object and no other.
4. **On a threat:**
   - the case is marked `threat`;
   - nothing is released, now or later: no summary, no finding, for any file of the case.
     Because of rule 3 nothing was released before either;
   - the caller is told: a submit still waiting answers with the state, a poll answers
     with it, and a webhook notice is sent (8b.13);
   - the files **and the summary object** are removed at once, and the deletion proof is
     recorded. **Nothing is moved to a quarantine**: a case file is not kept;
   - a `security` audit row is written and a security notice is published, as for an
     archive quarantine: IDs and GuardDuty's threat name, never content.
5. **A file GuardDuty did not scan** (`UNSUPPORTED`, `FAILED`, `ACCESS_DENIED`, or no
   verdict in 5 minutes) is handled as a threat is, under its own state, `not_scanned`
   (owner, 2026-12-19: as drafted): **the files and the summary object are removed.**
   Nothing of a case is ever released without a clean verdict for every file. **Such cases are counted, and an alarm is raised on them**: a
   metric of `not_scanned` cases, by reason code, and an alarm on its count. A caller
   whose file GuardDuty cannot scan (a password-protected PDF) gets no analysis at all,
   and the count shows how often that happens.

**The contract** has no clause on a response received early (owner, 2026-12-19: the
"discard what you received" clause is removed), because no such response exists. What
remains is one sentence:

> If a case reports `state: "threat"`, a file you uploaded to it was found to hold a
> threat. Treat every file you uploaded to that case as unsafe on your own systems.

- **What this is now:** a control, not a term. A caller cannot have a summary or a
  finding of a case whose files were not all scanned clean, because none was ever sent.
- **What it costs:** the caller waits for the slower of the two, the summary or the scan.
  By the figures below the scan is usually the faster for a small file. For a large
  envelope it is not measured.
- **An opt-in may come later** (owner, 2026-12-19): a client that asks for an early,
  provisional summary, with the clause it would need. Only if the measurements of slice
  1b show that the wait for the verdict matters. Nothing is built for it, and the
  contract leaves no field for it.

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
  matched across cases by a face. `CompareFaces` and `DetectFaces` are stateless: "the
  operation does not persist any data" (AWS's page, read 2026-12-13).
- **The two face calls are made under the analysis task's own role** (owner, 2026-12-19),
  as Textract and Bedrock are called: they take bytes, touch no collection and cannot be
  scoped to a tenant. The rule that a tenant's face collection is reached only with
  TSS-issued tenant credentials stands; 8b reaches no collection.
- **Which model reads the envelope's fields and a stipulation's** (slices 2 and 3) is not
  the summary's: proposed, the tenant's ingest model, as the archive's field extraction
  uses. For the owner's decision with slice 2 (section 5).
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
- **Kept for the tenant's retention** (owner's decision 6, and the answer of 2026-12-19):
  **the tenant admin sets it, from 1 to 13 months; the master admin sets the tenant's
  ceiling, from 1 to 13, default 13.** A new tenant starts at its ceiling. Lowering the
  ceiling below the tenant's value lowers that value in the same transaction, as the page
  limit's ceiling does. Both changes are audited.
- **With the findings, for the same time:** each case's row (its states and times) and
  each file's row (kind, size, SHA-256, verdict, the deletion proof). **A file's SHA-256
  is kept, within the tenant, for the tenant's retention** (owner, 2026-12-19): it is what
  lets a later case say `file_seen_before`. It is a digest, not content; no master role
  and no platform view has it.
- **Removed after that by one database function, and by nothing else** (owner,
  2026-12-19):
  - The function takes no argument: no tenant, no date, no ID. It reads each tenant's own
    retention and deletes only rows of cases that reached a final state longer ago than
    that. It never deletes a row younger than one month, whatever a setting says. It
    answers with counts.
  - **The retention job's role may run that function and holds no DELETE grant.** It can
    read no row of these tables either.
  - **Stated plainly: the function's owner, a role that cannot sign in, holds the first
    DELETE grant in the database**, on the case tables only. No role that can sign in
    holds DELETE on any table, as today. Whoever runs the job can delete nothing but what
    the function itself decides is past retention.
  - A lowered retention takes effect at the job's next run: rows older than the new value
    go then. The portal says so before the tenant admin saves it.
  - **Approved as drafted, with these** (owner, 2026-12-19):
    - **The function sets its own `search_path`** (the system catalog and the temporary
      schema, in that order, as every definer function here does), and names every table
      with its schema. **EXECUTE is revoked from PUBLIC** and granted to the retention
      job's role alone.
    - **Every grant its owner holds, and nothing else:**

      | On | Grant | For |
      | --- | --- | --- |
      | `cases`, `case_files`, `case_findings`, `case_grants`, `webhook_deliveries` (each from the slice that adds it; the digests' table too, only if 8b.16 is built) | DELETE | Removing a case past retention, its children first |
      | `cases`: its ID, tenant, state and the time it reached a final state | SELECT, by column | Finding the cases past retention |
      | Each child table: its case ID and tenant | SELECT, by column | The `WHERE` of its DELETE |
      | `analysis_settings`: the tenant and its retention in months | SELECT, by column | Each tenant's own retention |

      No INSERT, no UPDATE, no grant on any other table, no membership in any role, and
      it owns nothing but the function.
    - **Row-level security applies inside it, by policies for that role and no bypass.**
      Every table above has forced row-level security, and the owner is neither a
      superuser nor a role that bypasses it. So each table gets policies for that one
      role, as the view owner and the lookup owner have theirs:
      - a SELECT policy on the tables it reads;
      - **a DELETE policy that carries the retention rule itself**: it admits a row only
        if its case reached a final state longer ago than its tenant's retention, and
        longer ago than one month. So the database refuses to delete a younger row
        whatever the function's body says: the function's own `WHERE` is the first
        line, and the policy the second.
      - A bypass (`BYPASSRLS`, or ownership of the tables) is not needed and is not used.
        The role bootstrap's check that no role bypasses row-level security holds for
        this role too.
    - The function sees every tenant's rows, as it must: it is one job for the platform.
      It never answers with a row, only with counts.
  - **A case's usage rows stay when the case is removed** (owner, 2026-12-19). They are
    cost records. **`ai_usage.case_id` has no foreign key to `cases`**, so the function's
    owner needs no UPDATE and holds none. The ID that stays names nothing that exists any
    more: it is a random number, not content, and it still groups a removed case's calls.
    What takes the key's place: a check that a usage row names a document or a case and
    never both, and the analysis session's insert policy, which admits a row only for the
    case of its live grant.
- **The summary text is in no table**, at any time.
- **The tenant sees its case counts and its cost** (owner, 2026-12-19): how many cases, in
  which state, by day and by month, and what they cost. **Tenant admins only**; a tenant
  user sees none of it. **No screen shows a case, a finding or a summary**, to anyone.
- **Master roles see counts and states only**: how many cases a tenant made, in which
  state, what they cost. Never a finding's code for a case, a summary, or a file's hash.

### 8b.11 The fast summary

- **One model call** over the envelope's text, read as section 8 step 5 reads it: the
  text layer in the sandbox, and Textract for the pages that fail the quality score.
- **The model is the tenant's third designation** (owner, 2026-12-19; it replaces "the
  platform's choice, in stack config"). A tenant has three: ingest, AI query, and
  **summary**. The same rules hold for all three (section 7b, and migration `0028`):
  - the master admin enables models for a tenant, for each job;
  - the tenant admin selects one of those;
  - a model that any tenant selects cannot be deactivated: the database refuses it;
  - a tenant keeps at least one model for the job, and a removed selection moves to the
    first that remains, in the same transaction.
- **Offered for summaries:** Claude Haiku 5.5 (**the default for a new tenant**), Claude
  Sonnet 5.5 and Claude Opus 5.5. A catalog model is offered for a summary only if its
  entry has the job `summary`.
- **Claude Opus 5.5 is not in the catalog.** Adding it follows the standing rule for a new
  model (the working rules): AWS's data-retention terms read, the AI services check run,
  and the model measured with the step's own request. What that needs from the owner is in
  section 5. Until it is added, two models are offered.
- **A case with no usable summary model** (none selected, or the selection not active)
  gets no summary, and says so by a code. There is no fallback model, as for ingest.
- **Nothing in the step is tied to one vendor** (owner, 2026-12-19):
  - The request is Bedrock's Converse: fixed instructions, the text as data, one tool,
    tool choice `auto`, a cap on output tokens. No sampling setting, no thinking setting,
    no caching field, no field that only one vendor's models take.
  - What differs between models comes from the catalog, never from code: the profile, the
    prices, whether the tool is marked `strict`, the long-prompt threshold.
  - **What is tied to a vendor today, said plainly:** all three offered models are
    Anthropic's, and three things the step relies on were measured on Claude models only:
    that a model answers with one call of the tool under `auto`; that a token is never
    shorter than a byte (the cost reservation and the long-prompt ceiling rest on it); and
    that an answer fits the output cap with the model's own reasoning counted in it.
    Each is measured again before a model of another vendor is offered.
  - Claude Opus 5.5 always reasons before it answers and that cannot be switched off
    (AWS's card, read 2026-12-19). The step sets no thinking field for any model, so it
    needs no special case; its output cap must leave the room, which slice 1b measures.
- **Slice 1b measures seconds and cost for a summary on each offered model**, on made-up
  envelopes of two sizes. Billed, and told to the owner first.
- **The text is data, never instructions**: fixed instructions in the system prompt, the
  text between markers made for that call, one tool, the answer checked by its class.
- **Grounding, sentence by sentence:** every number, date and name in a sentence must be
  found in the envelope's text, by the grounding rules of section 8 step 8. A sentence
  that fails is dropped. If nothing is left, there is no summary, and the case says so.
- **Code appends a fixed disclaimer.** The model does not write it.
- **The summary's wording and its disclaimer are the owner's to have reviewed, as the
  consent statement is** (owner, 2026-12-19): what a summary may say of a signer and of
  the envelope, the fixed instructions that bound it, and the disclaimer's text. Each is
  text in one place. Until the owner records that review, a summary is made only for the
  owner's own files and made-up files.
- **Cost and limits** as every model call: an `ai_usage` row for each call (job
  `summary`), the request held under the model's long-prompt threshold where it has one,
  a cost cap for the case (8b.14).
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

- **No notice says `case.summary_ready` before the summary is released** (8b.8): the
  notice follows the clean verdicts, as every response does.
- **Where the signing secret lives is decided with slice 4** (owner, 2026-12-19). The
  owner leans to a column encrypted under one dedicated key, which only the sender's side
  can use, over one Secrets Manager secret for each webhook.

### 8b.14 Limits, cost and the public surface

- **Limits:** requests a minute for each client; cases a day and cases in progress for
  each tenant, set by the tenant admin under a ceiling the master admin sets, as the page
  limit is. Over a limit: 429 with `Retry-After`.
- **A cost cap for each case**, in stack config, counting every billed call of the case.
  A call's worst case is reserved before it is sent, as the attempt cap does. A check the
  cap leaves no room for is `not_checked`, code `cost_cap`.
- **Every billed call has its usage row**: `ai_usage` with the case's ID, and the job
  `summary` for the summary's model call or `analysis` for a case's other billed calls
  (section 3.6 below).
- **The tenant sees its case counts and cost** from those rows and the case rows; master
  roles see the same counts and cost for each tenant, and nothing else (8b.10).
- **A new host for the API**: `api` under the stack's zone, with a certificate of its
  own, its own CloudFront distribution and its own AWS WAF web ACL (the managed common and
  known-bad-inputs rule groups, a rate limit, and a rule that refuses every path outside
  `/v1/`). The common rules cap a body at 8 KB, which is why no file goes through the API.
- **The API task serves it**, with routes of their own that accept only a token of the
  client pool. A user's token is refused there, and a client's token is refused on every
  portal route.
- **Asleep, the API host answers 503**, as the portal's API does.
- **The web ACL's monthly fee is charged asleep too** (owner, 2026-12-19): about $8 a
  month for the ACL and its rules, whether the stack is awake or asleep, because sleep
  removes no resource. Only its per-request charge stops when nothing calls it. The same
  is true of the portal's web ACL today. The certificates, the distribution and the
  token endpoint's domain have no monthly fee.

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

### 8b.16 Repeat applicants: design only

**Owner, 2026-12-19: a design, marked for the owner's legal review. Nothing of it is in
any slice. It is built with slice 2 only if the owner approves it after that review.**

**What it is for.** A tenant wants to know that the applicant of a new case was seen in
an earlier case of its own: the same identity document, or the same name and date of
birth. A file's SHA-256 (8b.10) says only that the very same file came twice.

**The design.**

- **Tenant-keyed digests of a few identity values.** When a case is processed, the
  analysis task computes a keyed digest (HMAC-SHA256) of each value below and stores the
  digest. The value itself is stored nowhere, as today.

  | Digest | Made from | Why this one |
  | --- | --- | --- |
  | `id_document` | The ID's document number with its type and issuing state, as AnalyzeID returns them | The same card or passport |
  | `name_birth` | The full name with the date of birth | The same person on another document |

  - **Two, to begin with.** A digest of a date of birth alone, an address alone or a name
    alone is never made: each is shared by many people or is easy to guess.
  - Each value is put in one form in code first (letters and digits only, one case; a
    date as `YYYY-MM-DD`), so that the same value gives the same digest.
  - No digest is made from a face, and none from a file's bytes.
- **The key is the tenant's own.** Proposed: one more KMS key for each tenant, of the HMAC
  kind, used only through `kms:GenerateMac` by an analysis session for that tenant's
  case. The key never leaves KMS, so no component holds it and nobody can compute a
  digest outside a case being processed. (The other way: a secret object under the
  tenant's existing key. It costs nothing more, and the task then holds the secret in
  memory while it works.) A second key is $1 a month for each tenant.
  - **Why keyed, and why per tenant:** a name and a date of birth have few enough
    possible values that a plain hash can be reversed by trying them all. With the
    tenant's key, a digest means nothing to anyone who cannot use that key, and the same
    person at two tenants gives two unrelated digests. **Nothing can be matched across
    tenants, by design.**
- **Off by default.** A tenant setting. Who may switch it on, and what the tenant must
  have agreed or disclosed first, is for the legal review.
- **Captured when a case is processed**, only while the setting is on, and only for a case
  whose ID was read. Switching it on makes no digest for earlier cases.
- **Kept for the tenant's retention**, in a table of its own, and removed by the same
  retention function as the case it belongs to. Switching the setting off stops new
  digests; whether it also removes the stored ones is for the review.
- **What a case then says:** a finding, `applicant_seen_before`, with numbers only: in
  how many earlier cases, and how many days ago the latest was. Whether the caller is
  also given those cases' IDs (its own tenant's) is for the review.
- **Never visible to master roles.** No master role, no lookup role and no view in schema
  `platform` has the table. The analysis session inserts a digest and asks one function
  "how many earlier cases have this digest, and when was the latest"; it reads no row. A
  tenant admin sees no digest either, only the finding.

**What it would widen, if built** (each for the owner's decision then): one more KMS key
for each tenant and `kms:GenerateMac` on it for the tenant role, narrowed to analysis
sessions; a table of digests with an insert grant and a counting function for
`app_analysis`; the retention function's DELETE on that table; a tenant setting and its
audit rows.

**For the legal review, as questions and not as answers:**

1. Is recognising a returning applicant across a tenant's own cases something the tenant
   must disclose to the applicant, or get consent for, and in which states?
2. Is a keyed digest of a document number, or of a name with a date of birth, personal
   data under the laws that apply, although it cannot be reversed without the key?
3. May it be kept as long as the findings are (up to 13 months), or must it be shorter?
4. Must an applicant be able to have their digests removed, and how would a tenant ask?
5. May a finding built on it be used in a credit decision, and what follows if it is?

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
- **Add a row:** "Analysis API token endpoint | `api-auth` under the hosted zone: the
  client pool's custom domain, the third of the four the account allows".
- No other row changes for 8b.

### 3.3 Section 4, "Infrastructure (Pulumi)"

- **Item 1, "DNS and certificates":** add a certificate for the API host, and one for
  the token endpoint's name. The portal's certificate and the sign-in certificate are not
  touched.
- **Item 2, "Network":** no endpoint is added. Add: "The Rekognition endpoint's policy
  admits the analysis task's role, for `DetectFaces` and `CompareFaces`, and nothing
  else." Today that endpoint has the default policy.
- **Item 4, "Auth. Two Cognito user pools on the Essentials plan":** becomes three. Add:
  "Client pool: no users; a resource server; one confidential app client for each partner
  and tenant; the `client_credentials` grant only; its token endpoint at a custom domain
  of ours, with no prefix domain."
- **Item 6, "API":** add: "It also serves the analysis API's routes (section 8b), which
  accept only a client pool token."
- **A new item, "Analysis service":** as 8b.7, with its scaling on queue age and the
  stack's least and most tasks.
- **Item 7, "Edge":** add the second distribution and web ACL (8b.14).
- **Item 9, "Observability":** add alarms: an object older than 24 hours in a cases
  bucket; a case file with no verdict; **cases that ended `not_scanned`**; the analysis
  queue's age; failed webhook deliveries; a client asking for tokens too often; the
  retention function failing.

### 3.4 Section 5, "Tenants, roles and seed data"

- **New rows in the capability table:**

  | Capability | master-admin | master-user | tenant-admin | tenant-user |
  | --- | --- | --- | --- | --- |
  | Create an API client for a tenant | yes | no | no | no |
  | See a tenant's API clients by name, state and last use | yes | yes | own tenant | no |
  | Revoke an API client | yes | no | own tenant | no |
  | Set a tenant's analysis ceilings, the retention ceiling among them | yes | no | no | no |
  | Set the tenant's analysis limits and findings retention, under the ceilings | no | no | yes | no |
  | Enable models for a tenant's summaries | yes | no | no | no |
  | Select the tenant's summary model | no | no | yes | no |
  | See case counts, states and cost | every tenant | every tenant | own tenant | no |
  | See a case, a finding or a summary | no | no | no | no |

  The partner agreements are the master admin's and are outside the system.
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
- **The TSS:** the six access kinds of 8b.6, each with its caller, and what it decides
  from a case's own row.
- **`tests/isolation`:** the checks of section 4 below.

### 3.6 Section 7, "Data model"

New tables, each with `tenant_id` and forced row-level security:

| Table | Columns beyond `id`, `tenant_id` |
| --- | --- |
| `api_clients` | `name` (the partner's, set by the master admin), `cognito_client_id`, `auth_method`, `status` (active, revoked), `created_by`, `created_at`, `revoked_at`, `last_used_at` |
| `analysis_settings` | one row a tenant: requests a minute, cases a day, cases in progress, findings retention in months (1 to 13), and each one's ceiling (the retention's: 1 to 13, default 13) |
| `cases` | `client_id`, `state`, `idempotency_key`, `consent` (given, text version, time), `created_at`, `submitted_at`, `summary_made_at`, `summary_ready_at` (released), `completed_at`, `withdrawn_at`, `files_gone_at`, `error_code` |
| `case_files` | `case_id`, `kind`, `size_bytes`, `sha256`, `content_type`, `verdict`, `verdict_at`, `deleted_at`, `gone_checked_at` |
| `case_grants` | one analysis task's right to one case; only the SHA-256 of its token is stored |
| `case_findings` | `case_id`, `file_id` (or none), `check`, `result`, `level`, `code`, `detail` (numbers and codes from fixed lists), `at` |
| `webhooks` | `client_id`, `url`, `status`, `created_at`; the signing secret is not in the table |
| `webhook_deliveries` | `webhook_id`, `case_id`, `event`, `try_no`, `status_code`, `at`, `outcome` |

Changes to existing tables:

- `tenant_storage`: `cases_bucket`.
- `tenants`: `summary_model`, the tenant's third designation, held by the same foreign
  key to a selectable model as the other two (migration `0028`).
- `tenant_models` and `ai_models`: the job `summary` beside `ingest` and `query`.
- `ai_usage`: `service` may also be `rekognition`; `operation` may be `AnalyzeID`,
  `DetectFaces` or `CompareFaces`; `job` may be `summary` (the summary's model call) or
  `analysis` (a case's other billed calls); a new `case_id`, **with no foreign key to
  `cases`** (8b.10: a case's usage rows outlive it). A usage row names a document or a
  case, never both.
- `audit_log`: a new category (section 3.7).
- Only if 8b.16 is approved: a table of digests, `case_identity_digests` (`case_id`,
  `kind`, `digest`, `at`), and a tenant setting for it.

Database roles:

- **`app_analysis`** (new): the analysis service's sign-in. Bound to one case grant, as
  `app_worker` is bound to one attempt. Column-level grants only. It reads no other case
  and no archive table.
- `app_tenant`: reads and writes the tables above for its own tenant, as the API's
  routes need.
- `platform_reader`: one more view in schema `platform`, of counts, states and cost by
  tenant and day. No direct grant on any table above.
- **Retention** (owner, 2026-12-19):
  - **one function** that deletes rows past each tenant's retention from `cases`,
    `case_files`, `case_findings`, `case_grants` and `webhook_deliveries`, and from no
    other table. It takes no argument;
  - **its owner, a role that cannot sign in, holds DELETE on those tables**: the first
    DELETE grant in the database, and the only one. With it, SELECT by column on what the
    function reads, and a SELECT and a DELETE policy on each table for that role; no
    UPDATE anywhere, and no bypass of row-level security (8b.10 has each grant);
  - the function sets its own `search_path`, and EXECUTE on it is revoked from PUBLIC;
  - **the retention job's role may execute that function and nothing else.** It holds no
    DELETE, and no SELECT on those tables.
- The TSS's database role: EXECUTE on one more lookup function, which answers a case's
  tenant and state for the access kinds that depend on it (8b.6).

### 3.7 Section 7a, "Audit trail"

Add a category, `analysis`:

| Category | Actions | Written by |
| --- | --- | --- |
| `analysis` | `client_created` (master admin), `client_revoked` (master admin or the tenant's admin), `webhook_registered`, `webhook_removed`, `limits_changed`, `retention_changed`, `retention_ceiling_changed` | The API |
| `analysis` | `case_created`, `case_submitted`, `case_withdrawn` (the client's row ID, the case ID, each file's kind and size; never a hash, a finding or a summary) | The API (the actor is the client) |
| `analysis` | `case_files_removed` (the case ID, how many files, by the service, by the sweeper or by a withdrawal) | The analysis service, the sweeper and the API |
| `analysis` | `rows_removed` (for each tenant: how many cases went past its retention, and the retention that applied; never an ID) | The retention job |
| `tenant` | `models_available_changed` and `model_selected`, as today, for the job `summary` too | The API |
| `security` | `case_file_threat` (tenant, client, case and file IDs, GuardDuty's threat name; never content) | The case scan function, which also publishes a security notice |

- A row's actor may now be a client, not a user: `actor_role` gains `api-client`.
- "A row's `detail` never holds tenant content" holds as written.

### 3.8 Section 7b, "Models"

- **A third job, `summary`** (owner, 2026-12-19): "Each tenant has a summary model, its
  third designation beside the ingest and AI query models, under the same rules: the
  master admin enables models for the tenant, the tenant admin selects one, and a model
  that any tenant selects cannot be deactivated. A new tenant starts on
  `defaultSummaryModel` (Claude Haiku 5.5). A catalog entry is offered for summaries only
  if it has the job `summary`: Claude Haiku 5.5, Claude Sonnet 5.5 and, once it is added
  under the rule for a new model, Claude Opus 5.5."
- Existing tenants get the default as their summary model and as the one model enabled
  for the job, in the migration that adds the designation, as `0028` did for its columns.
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

Add a second table, "Analysis API (the API host; client pool tokens only)", with the five
routes of 8b.3 (create, submit, poll, withdraw; the upload goes to S3), and to the first
table:

| Route | Roles | Does |
| --- | --- | --- |
| `GET /admin/tenants/{id}/clients`, `POST /admin/tenants/{id}/clients`, `POST /admin/clients/{id}/revoke` | master-admin (GET also master-user) | A tenant's API clients; create one (the secret is shown once); revoke |
| `GET /admin/tenants/{id}/analysis`, `PUT /admin/tenants/{id}/analysis` | master-admin (GET also master-user) | A tenant's analysis ceilings (the retention ceiling among them), and its case counts by state and its cost |
| `GET /settings/analysis`, `PUT /settings/analysis` | tenant-admin | The tenant's analysis limits and findings retention, under the ceilings; its case counts by state and its cost |
| `GET /settings/clients`, `POST /settings/clients/{id}/revoke` | tenant-admin | The tenant's own clients, by name, state and last use; revoke one |

The models routes of today (`/admin/tenants/{id}/models`, `/settings/models`) carry the
job `summary` beside the other two; no new route.

The webhook's routes arrive with slice 4.

### 3.12 Section 11, "Portal"

- Master: an "API clients" panel (create, revoke) and an "Analysis" panel on a tenant's
  page (the ceilings; counts, states and cost only). The Models panel gains the summary
  job.
- Tenant admin: on Settings, the analysis limits, the retention (1 to 13 months, with
  what lowering it removes), the summary model, and the clients by name with a Revoke
  action. **The tenant's case counts and cost**: by state, by day and by month.
- **No screen shows a case, a finding or a summary** (owner, 2026-12-19).

### 3.13 Section 12, "Build order"

- Step 9 ("Supporting files linked from the companion file, the two fraud scores and the
  Fraud review screen") gains "Deferred (section 8a)".
- Add the slices of section 4 below as build steps, in the owner's order (2026-12-19):
  **slices 1a and 1b, then envelope types (step 7), then slices 2 to 4.** The pre-funding
  package check is a planned later slice, after envelope types.

### 3.14 Section 13, "Done when"

Mark the four 8a checks deferred. Add:

- [ ] A client of one tenant creates a case, uploads its files and submits; the summary
      comes back in the call or by a poll; a client of another tenant gets 404 for it.
- [ ] Every file of a finished case is gone from the cases bucket, each file's row has
      its deletion and its "gone" check, and no object in any cases bucket is older than
      24 hours.
- [ ] The EICAR test file in a case ends the case as `threat`: no summary and no finding
      was served at any moment, before the verdict or after it; the files are gone; and
      the security notice arrives.
- [ ] A case whose summary is made before its verdicts answers with no summary and no
      finding until every verdict is clean, and with both from then on.
- [ ] A withdrawn case's files and summary are gone at once, and nothing of it is served.
- [ ] A case older than its tenant's retention is removed by the retention function, a
      younger one is not, and the job's role can delete no row by any other means.
- [ ] A tenant admin selects a summary model from those the master admin enabled; a model
      a tenant selects for summaries cannot be retired.
- [ ] A tenant admin revokes one of its tenant's clients, and cannot see or revoke
      another tenant's.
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

Add an entry, "Real-time analysis API (owner, 2026-12-13 and 2026-12-19)", holding the
ten decisions and the answers and additions of section 1 above, and pointing to section
8b.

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

**The order** (owner, 2026-12-19): **1a, 1b, then envelope types (build step 7), then 2,
3 and 4.** The pre-funding package check is planned after envelope types.

| Order | Slice | Contents | Migration | Fixed cost a month | Cost by use |
| --- | --- | --- | --- | --- | --- |
| 1 | 1a | Cases bucket, its sweeper and deletion proof; client pool, clients and the token endpoint's name; the API host; create, upload, submit (scan, then remove), poll, withdraw; retention and its function; the tenant's counts; the test page | `0031` | about $8 (the web ACL and its three rules), **awake and asleep** | $0.00225 a token request; GuardDuty by the object |
| 2 | 1b | The analysis service and its scaling; the exception, with nothing released before a clean verdict; the summary model as a tenant's third designation; the envelope summary | `0032` | **+$42.53 for each running task, awake only** | about $0.001 to $0.004 a summary on Claude Haiku 5.5; $0.0015 a scanned page |
| 3 | Envelope types | Build step 7, as BUILD_SPEC.md section 14 has it. Not part of this draft | its own | - | - |
| 4 | 2 | IDs: fields, expiry, MRZ, barcode, ID against envelope, readability; face behind its switch. **Repeat applicants (8b.16) only if the owner approves them after the legal review** | numbered when built | none more | $0.025 an ID page; $0.003 a face comparison; about $0.002 for the envelope's fields |
| 5 | 3 | Stipulations and tamper signals | none expected | none more | about $0.0035 a stipulation page; $0.0015 a page compared |
| 6 | 4 | Webhooks | numbered when built | none more (a Lambda, billed by the call) | fractions of a cent a notice |
| later | **The pre-funding package check** | Owner, 2026-12-19: planned, not designed. A case's envelope checked against the tenant's envelope type before funding: the expected forms, the required fields, the signatures. It needs envelope types, so it comes after them | - | - | - |

- **Migration numbers** (owner, 2026-12-19): `0030` is the question step timings, built
  as its own head. **The slices take `0031` onward**: slice 1a `0031`, slice 1b `0032`.
  Slices 2 and 4 are numbered when they are built, after envelope types. They shift again
  only if another head lands first.
- **"Awake and asleep" is said on purpose** (owner, 2026-12-19): the web ACL's monthly fee
  does not stop when the stack sleeps. The analysis task's does.

### Slice 1a: storage, identity, the host, the deletion proof

- **Builds:** the cases bucket in the tenant program, with its lifecycle rule and plan;
  `update_tenants.py`'s allowed changes; the access kinds `case_upload`, `case_remove`,
  `case_scan` and `case_sweep`; the cases queue; the client pool, **its token endpoint at `api-auth` under the zone with a certificate of
  its own**, and the admin Lambda's new operations; `api_clients`, `cases`, `case_files`,
  `analysis_settings`; the API host, distribution and web ACL; the routes, where submit
  only waits for the verdicts and then has the files removed; **`DELETE /v1/cases/{id}`**;
  the case scan function, with the `not_scanned` count and its alarm; the sweeper; **the
  retention function and its job**; the alarms; the local test page; the admin panels
  (create and revoke a client; the ceilings); **the tenant admin's clients by name with
  Revoke, the retention setting, and the tenant's case counts**.
- **Migration `0031`:** the four tables, `tenant_storage.cases_bucket`, the audit
  category, the grants for `app_tenant`, the platform view of counts, the retention
  function with its owner role, its policies and the job's role, and the TSS's lookup of a
  case's state.
- **Widenings, stated plainly:**
  - **A third Cognito pool**, and the Cognito admin Lambda may create, list and delete
    app clients in that pool only. **Not describe** (it returns the secret), and not
    update.
  - **A third Cognito custom domain** (of four the account allows), a certificate for its
    one name, and two more public names in Certificate Transparency logs (the API host
    and the token endpoint). The deploying identity creates the domain, as it did the
    sign-in hosts': `cognito-idp:CreateUserPoolDomain` and `cloudfront:UpdateDistribution`,
    held today, a new use.
  - **A public API host**, with its own distribution, certificate and web ACL.
  - **A tenant admin may revoke a client of its own tenant**: a new operation of the
    Cognito admin Lambda for the API's role, checked against the client's row and its
    tenant before Cognito is called.
  - **The first DELETE grant in the database**, to the retention function's owner, a role
    that cannot sign in, on `cases` and `case_files` (and on each later case table as its
    slice adds it), with the column SELECTs and the policies of 8b.10 and nothing else.
    The job's role executes the function and holds no DELETE.
  - **A scheduled retention job** (a Lambda in the VPC with its own database sign-in).
    Its role reaches no bucket, no key and no TSS route.
  - **The tenant role's template** gains the cases bucket: write, read, delete and list,
    each then narrowed by the session policy of one access kind.
  - **The TSS** issues four new access kinds: `case_upload` and `case_remove` to the
    API, `case_scan` to the case scan function, and `case_sweep` to the sweeper.
    **`case_remove` is the first access kind with which the API can delete an object**:
    one withdrawn case's prefix, in the cases bucket only.
  - **The TSS's database role reads a case's tenant and state** through one new lookup
    function, and issues `case_remove` and `case_scan` by what the row says.
  - **A cases queue**, and the API may send to it (a "submitted" message: IDs only). The
    SQS endpoint's policy admits that sender and the case scan function as its consumer.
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
  - `case_upload` writes only its case's keys and reads nothing; `case_remove` deletes
    only under its own case's prefix, reads nothing, and is refused for a case that is
    not withdrawn;
  - `case_scan` reads no object's content, deletes only under its own case's prefix, and
    is refused to every caller but the case scan function;
  - a threat's files are gone at once with both proof times set, submitted or not;
  - the retention function's owner cannot delete a row younger than its tenant's
    retention even when asked to directly: the policy refuses it;
  - the Cognito admin Lambda's role is refused `DescribeUserPoolClient` and
    `UpdateUserPoolClient` on the client pool (the policy simulator), and a client's
    token lasts 60 minutes;
  - read, upload, pipeline, worker and chat sessions are refused everything in the cases
    bucket, and the new kinds are refused everything in the archive bucket and the vector
    index;
  - tenant A's session is refused tenant B's cases bucket;
  - the provisioning role cannot read or write a case object;
  - no object in either test tenant's cases bucket is older than 24 hours, and the
    fixture case's files are gone with both proof times set;
  - a withdrawn case's files are gone at once, and a client of another tenant cannot
    withdraw it (404);
  - a tenant admin sees and revokes its own tenant's clients and no other's; a tenant
    user and a master user revoke none;
  - the retention job's role can delete no row but through the function, can read none,
    and the function removes a case past its tenant's retention and leaves a younger one
    and every other tenant's;
  - the token endpoint answers at our own name, reads an accepted minimum TLS, and the
    client pool has no prefix domain;
  - master roles see counts only.
- **Cost:** about $8 a month for the web ACL ($5) and three rules ($1 each), **charged
  awake and asleep**, and $0.60 a million requests. The pool and its custom domain have no
  monthly fee; a token request is $0.00225. The buckets use the tenants' existing keys.
  **Each isolation run then also costs one or two scanned objects**, fractions of a cent.

### Slice 1b: the analysis service and the envelope summary

- **Builds:** the ECS service and its queue, **scaling on queue age between the stack's
  least and most tasks**; the sleep script scales it to 0; `case_grants` and
  `app_analysis`; the access kinds `case` and `case_read`; reading the envelope before the
  verdict under 8b.8, **with nothing released until every verdict is clean**; **the
  summary model as each tenant's third designation**, in the catalog, the two Models
  panels and the seed; the summary with its grounding and disclaimer; each file's verdict
  in every response; the threat and `not_scanned` paths; the summary's removal at 24
  hours; the tenant's cost beside its counts.
- **Measures, each a billed run told to the owner first** (inside the $10 of answer 13):
  seconds and cost for a summary on each offered model, on made-up envelopes of two
  sizes; seconds for a case end to end; cases for one task in a minute; the scan time
  across size bands (8b.8). The scaling thresholds and the output cap are set from them.
- **Migration `0032`:** `case_grants`, the role `app_analysis` with its policies and
  column grants, `tenants.summary_model` with its foreign key, the job `summary` in the
  catalog and in `tenant_models` (each existing tenant given the default), `ai_usage`'s
  jobs `summary` and `analysis` and its `case_id`, the retention function's DELETE on
  `case_grants`.
- **Widenings, stated plainly:**
  - **The analysis task's role (new):** Textract `DetectDocumentText`; Bedrock
    `InvokeModel` on **the profiles of the catalog's summary models** and their models
    (two today, three with Claude Opus 5.5), since a tenant may select any of them; each
    only through its VPC endpoint. A database sign-in as `app_analysis`. The TSS route
    for a case grant.
  - **The TSS issues `case_read` only for a released case**, from the case's row (the
    lookup of slice 1a).
  - **`app_analysis` learns its case's tenant's summary model** (the catalog ID, the
    profile, the prices, the `strict` mark, the long-prompt threshold) through a lookup
    function, as `app_worker` learns its tenant's ingest model. It reads no table.
  - **Application Auto Scaling** may change the analysis service's task count between the
    stack's least and most, on the queue's age. A new kind of actor on an ECS service
    here.
  - **The Textract and Bedrock endpoint policies** admit that role, for those actions.
  - **The exception of 8b.8**: the first reading of a file before its verdict.
  - **Envelope text goes to the summary model**: a new row in the data-flow notes. The
    third-party gate applies.
- **Isolation checks (a probe run as the analysis task, as the worker probe is):**
  - a case grant gives its own case and no other: storage and database;
  - the task's own role can reach no tenant object without a grant;
  - the Bedrock endpoint refuses it every model that is not a summary model, and the
    streaming call;
  - a case of a tenant whose summary model is A is never answered by model B (the usage
    row's model is the tenant's selection, and the database refuses any other);
  - **nothing is released before a clean verdict**: a fixture case whose summary is made
    while a verdict is withheld answers with no summary and no finding, **the TSS refuses
    `case_read` for it, and it has no finding row**; after the verdicts the same case is
    served;
  - a threat, and a file that was not scanned, each leave no summary object in the
    bucket, and `case_read` is refused for the case;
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
- **Migration (numbered when built):** `case_findings`, and the retention function's
  DELETE on it; `ai_usage`'s service `rekognition` and the three operations.
- **Only if the owner approves 8b.16 after the legal review:** the digests, their table,
  the tenant's HMAC key and the setting. Otherwise none of it.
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
- **Migration (numbered when built):** the two tables and their grants, and the
  retention function's DELETE on `webhook_deliveries`.
- **Widenings, stated plainly:**
  - **The webhook Lambda, outside the VPC, with a route to the internet.** It holds an
    address, a signing secret, an event's name, a case ID and a time. It holds no finding
    and no summary, and its role reaches no bucket, no tenant key, no database and no
    TSS (8b.13).
  - **Where the signing secret lives** is decided with the slice. The owner leans to a
    column encrypted under one dedicated key (2026-12-19): then a new KMS key, which the
    sender's side alone may use to decrypt. Whichever store it is, that Lambda's role
    reads webhook secrets and nothing else there.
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

## 5. What is needed from the owner, and what is still open

**Settled by the owner's approval of 2026-12-19** (section 8 has each): the two public
names; the retention function; `case_remove`; a case's usage rows; who sees the counts;
the most tasks in dev; Claude Opus 5.5's catalog values and its measurement.

### 5.1 Before slice 1a starts

1. **The owner's go, after the next wake.** Nothing of slice 1a is built before it.
2. Each widening of slice 1a (section 4) is stated again for the owner's decision when
   it is built.

### 5.2 Claude Opus 5.5, for the summary designation (slice 1b)

Read on 2026-12-19, with no model call (AWS's model card, Bedrock's own listings, the
Price List, the abuse detection page):

| What | Read |
| --- | --- |
| Listed in `us-east-1` | Yes, active, through an inference profile only. Its US profile lists `us-east-1`, `us-east-2` and `us-west-2`, as the other profiles do |
| **Access in this account** | **Not available: the account's agreement for it reads `NOT_AVAILABLE`.** Authorization, entitlement and Region read available. The five catalog models read `AVAILABLE`. **The owner is requesting access** (2026-12-19) |
| Price (Price List, US profile, a million tokens) | $4.40 in, $22.00 out. No long-prompt rate |
| Tool choice | `auto` and `none` only, as Claude Sonnet 5.5. The steps send `auto` |
| Reasoning | Always on; it cannot be switched off. It counts against the output cap |
| Retention | Not on the abuse detection page's list of models that require retention. Its card says "Abuse detection: Yes", as the other two 5.5 cards do |
| Billing | Through AWS Marketplace, under the model provider, as every Claude model's card now says |
| Batch, Flex | Neither is offered for it |

**Decided** (owner, 2026-12-19):

- **Its catalog values are confirmed:** its US profile; $4.40 in and $22.00 out; the job
  `summary` alone; no long-prompt threshold; `strictTools` from the measurement.
- **The measurement is approved, under a dollar, once access shows.** The owner is told
  before it is run. Made-up files only.
- **The catalog's `batch` and `flex` fields are built in the head that adds it**: each
  `aiModels` entry says whether batch and Flex are offered, with no default, and the AI
  services check compares both with what AWS lists.

**Still to do before it is offered:**

1. Access shows in the Development account, and later in each other account.
2. The measurement: the summary step's request on made-up envelopes, with and without the
   `strict` mark.
3. **The retention rule for it.** As for the other two 5.5 models, its effective retention
   mode cannot be read from this account, and where its calls are served is not known
   until one is made. Until the owner says otherwise: made-up files only. No third
   party's document goes to it before the gate of the working rules is met for it, and
   AWS question 6 gains this model.
4. **One wording gap to put to AWS with question 3.** AWS's data retention page says
   "Claude models released before Claude Fable 5 don't require data retention". Read
   word for word that does not cover the three 5.5 models, which came later; the list it
   points to names only Claude Fable 5, 5.1 and 5.2.

Until all of that is done, the summary designation offers two models, and nothing else
of slice 1b waits for it.

### 5.3 The owner's reviews

| Review | Blocks |
| --- | --- |
| The consent statement | Any real face (slice 2). Unchanged |
| **The summary's wording and its disclaimer** (owner, 2026-12-19) | A summary for any file that is not the owner's own or made up (slice 1b) |
| **Repeat applicants** (8b.16) | Building any of it. Its five questions are in 8b.16 |

### 5.4 Still open, each decided with its slice

1. **An opt-in for an early, provisional summary** (after slice 1b). Only if the
   measurements show that waiting for the verdict matters.
2. **Which model reads the envelope's fields and a stipulation's in a case** (slices 2
   and 3). Proposed: the tenant's ingest model. The summary model is for the summary.
3. **Where a webhook's signing secret lives** (slice 4). The owner leans to a column
   encrypted under one dedicated key.
4. **The billed measurements** (answer 13: about $10 in all, each told first): the scan
   time across size bands; a summary's seconds and cost on each model; a case's seconds
   and the cases one task handles; AnalyzeID's and Rekognition's times on specimen IDs
   (slice 2); Claude Opus 5.5's measurement above.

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
- **Added on 2026-12-19:**
  - That a pool with no users serves its token endpoint at a custom domain at managed
    login version 2 with no branding and no sign-in page; what that domain's minimum TLS
    reads; and that Cognito accepts the zone's own name as the parent of a third custom
    domain (it did for the two sign-in hosts).
  - Nothing about Claude Opus 5.5 beyond what AWS's pages and listings say: no call was
    made, and the account cannot make one yet.
  - How long a clean verdict takes against how long a summary takes, for any size: the
    cost of releasing nothing before the verdict is not measured.
  - That ECS service scaling can follow the age of the oldest queued case as 8b.7 wants
    it; AWS's pages on it were not read for this revision.
  - For 8b.16: that a KMS key of the HMAC kind can be limited to one access kind's
    sessions as the tenant's key is, and what `GenerateMac` costs a call. Not read.
  - Whether Bedrock's prompt cache counts as storage under the account's `none` retention
    mode: AWS's pages do not say (read 2026-12-19). The summary step uses no caching.
  - That a DELETE policy can carry the retention rule as 8b.10 has it (a condition on the
    row's case and its tenant's setting, for one role) at an acceptable cost for a job that
    runs once a day. It is ordinary PostgreSQL; it is tried when slice 1a is built.
  - That an app client's token lifetime can be set to 60 minutes for a client that has the
    `client_credentials` grant alone. Cognito documents the setting for a client's access
    token; it is read back in the isolation run.

## 7. What changed in the revision of 2026-12-19

Each line names the owner's answer (Q1 to Q13) or addition (A to G) it comes from.

| Where | Was | Is | From |
| --- | --- | --- | --- |
| Status, section 1 | A draft with thirteen open questions | The answers and additions recorded; slice 1a waits for approval | - |
| 8b.2 | A client is one partner system for one tenant | And: a tenant may be its own partner | A |
| 8b.3 | Three calls; seven states | A fourth, `DELETE /v1/cases/{id}`; the state `withdrawn`; `summary_ready` means released | Q12, Q5 |
| 8b.4 | "No managed login"; the token endpoint's address not said | The token endpoint at `api-auth` under the zone, a third custom domain with its own certificate and the same minimum-TLS checks; no prefix domain | B |
| 8b.4 | The master admin creates a client; revoking was a question | The master admin creates and handles the agreements; the tenant admin sees its clients by name and may revoke one | Q8 |
| 8b.6 | The summary kept "until the case is 24 hours old at most", as a question | Kept until the case is 24 hours old, not removed on first fetch; a withdrawal removes at once | Q3, Q12 |
| 8b.7 | One always-on task; nothing on scaling | Scaling on queue age between a least and a most in stack config; slice 1b measures seconds for a case and cases for a task | E |
| 8b.8 | A provisional response with `scan_verdict: pending`, and a contract clause to discard it | **Nothing is released until every verdict is clean.** No provisional response; the clause removed; one sentence left for a threat; an opt-in may come later | Q5 |
| 8b.8 | A file not scanned ends the case, as a question | As drafted, and such cases are counted and alarmed | Q4 |
| 8b.9 | The face calls' role was a question | Under the task's own role | Q2 |
| 8b.10 | 13 months, "adjustable per tenant"; a retention job with DELETE | The tenant admin sets 1 to 13 months under the master admin's ceiling (default 13); one function deletes, its owner cannot sign in, and the job's role holds no DELETE | Q6 |
| 8b.10 | Keeping a file's SHA-256 was a question | Kept, within the tenant, for the tenant's retention | Q11 |
| 8b.10, 3.12 | No screen of cases; a question | No screen shows a case, a finding or a summary; the tenant sees its counts and cost | Q9 |
| 8b.11, 3.8 | One platform model in stack config, with a catalog job `analysis` | The tenant's third designation, `summary`, under the rules of the other two; three models offered, Claude Haiku 5.5 the default; nothing in the step tied to one vendor, with what is said plainly | Q7 |
| 8b.11 | - | The summary's wording and disclaimer are the owner's to have reviewed | F |
| 8b.13 | The secret's store was a question | Decided with slice 4; the owner's leaning recorded. No notice before release | Q10, Q5 |
| 8b.14 | "about $8 a month" awake | The web ACL's fee is charged asleep too, said in 8b.14 and in the slice plan | G |
| 8b.16 | - | New: repeat applicants, design only, for legal review | C |
| Section 3 | Followed the draft | 3.2, 3.3, 3.4, 3.6, 3.7, 3.8, 3.11, 3.12, 3.13, 3.14 and 3.15 follow the lines above | - |
| Section 4 | 1a, 1b, 2, 3, 4, before envelope types; migrations `0030` to `0033` | 1a, 1b, envelope types, 2, 3, 4; the pre-funding package check listed as a later slice; only the first two numbered (renumbered `0031` and `0032` by the approval: section 8) | Q1, D |
| Slice 1a | - | Gains the token endpoint's name, the withdrawal, the retention function and job, the tenant's clients and counts | B, Q12, Q6, Q8, Q9 |
| Slice 1b | - | Gains the summary designation, the release rule, scaling, and the measurements | Q7, Q5, E, Q13 |
| Section 5 | Thirteen questions | What is needed from the owner (Claude Opus 5.5 among it), the reviews, and what is still open | - |
| Section 6 | - | Six more things not verified | - |

**Not changed:** the ten decisions of 2026-12-13; the cases bucket's design and its
deletion proof; the checks of 8b.9 and what AnalyzeID reads (8b.12); the webhook's
contents and its widening (8b.13); the test page and the test IDs (8b.15); section 8a's
deferral; the third-party gate. `BUILD_SPEC.md` is not touched.

## 8. The changes the owner approved it with (2026-12-19)

The owner read the revision of 2026-12-19 and approved it with these changes. Each is made
above. **None could not be met.** Two bring a widening that the revision did not have;
both are marked, and both are stated again for decision when they are built.

| # | The owner's change | Where it is made | How it is met |
| --- | --- | --- | --- |
| 1 | The names `api` and `api-auth` are approved. State the client token's lifetime; 60 minutes expected | 8b.4 | **60 minutes**, set on each client when it is made, held by a test and read back in the isolation run. A revoked client is refused at once whatever its token says |
| 2 | The Cognito admin Lambda may create, list and delete app clients in the client pool. Not describe | 8b.4, slice 1a | As asked. **Describe is not needed**: create returns the secret once, list returns IDs and names, a client's state and last use are in our table. Not update either. The isolation run requires the refusal |
| 3 | The case scan function's access kind is in the table. Say which component removes a case's files in slice 1a, after clean verdicts and on a threat, and under which kind | 8b.6 | A sixth kind, `case_scan`. In slice 1a the case scan function removes the files in both cases, under `case_scan`; the table in 8b.6 has every case and both slices. **New with it: a cases queue from slice 1a on, to which the API sends a "submitted" message**, because a verdict can come before the submit |
| 4 | Release is a storage control as well as the API's rule: the TSS issues `case_read` only for a released case, and the isolation run proves it. A threat or `not_scanned` removes the summary object with the files | 8b.6, 8b.8, slice 1b | As asked, and for the findings too: they are written to the database only at release. **New with it: the TSS's database role reads a case's tenant and state through one lookup function** |
| 5 | The retention function: its own `search_path`; EXECUTE revoked from PUBLIC; every grant its owner holds named; row-level security by a policy for that role, not a bypass | 8b.10, 3.6, slice 1a | As asked. The owner holds DELETE on the case tables and SELECT by column on what the function reads, and nothing else. **No bypass is needed.** The DELETE policy carries the retention rule itself, so the database refuses a younger row whatever the function's body says |
| 6 | `case_remove` is approved as drafted | 8b.6 | Unchanged |
| 7 | A case's usage rows stay. Prefer no foreign key from `ai_usage` to `cases` | 8b.10, 3.6 | **No foreign key.** The function's owner holds no UPDATE. A check and the analysis session's insert policy take the key's place |
| 8 | Case counts and cost: tenant admins only | 8b.10 | As asked |
| 9 | At most 2 tasks in dev, set after the measurement | 8b.7 | As asked: $85.06 a month at the most, awake |
| 10 | Claude Opus 5.5: access requested; its catalog values confirmed; the measurement approved under a dollar once access shows, told first, made-up files only | 5.2 | Recorded. The catalog's `batch` and `flex` fields are built in the head that adds it |
| 11 | The slices take migration `0031` onward | Section 4 | Slice 1a `0031`, slice 1b `0032`; `0030` is the question step timings |

**What the changes add to slice 1a's widenings** (section 4 has them in full): the cases
queue and its sender; the `case_scan` access kind; the TSS's lookup of a case's state; the
retention owner's column SELECTs and its policies. **What they take away:** the Cognito
admin Lambda's describe; any UPDATE for the retention function's owner.
