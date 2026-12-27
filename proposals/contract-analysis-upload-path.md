# Contract Analysis: temporary files, in four slices

**A plan. Nothing of it is built** (owner, 2026-12-26: "Build nothing of the upload path
yet"). **Accepted by the owner as a design the same night: it stays on file, and none of it is
built until the owner says so.** Until then "Add files" through the ordinary upload is how
files reach an analysis. It follows part 7 of `proposals/contract-analysis.md` and the owner's answers of
2026-12-26. For each slice it says what the slice builds, every widening it brings, its
migration, any change to a tenant's stack, any billed call, and what to check after its
wake. Each widening is shown again when its slice is built.

Where a name below is new (a table, an access kind, a route), it is a working name: the
build may choose a better one and will say so.

## 1. What the owner decided

| What | Decision (2026-12-26) |
| --- | --- |
| The upload path | Built as part 7 has it, in slices, each widening shown as it is built |
| How uploaded files are read for findings | **Way A first**: the model alone reads them. Way B (the split and extraction steps on uploaded files) waits for the owner's decision on A's results |
| Which documents | Ready documents only, for stored documents |
| Retention | Thirteen months, as the spec's findings |
| Where a commentary lives | **A prefix of its own in the tenant's cases bucket**, deleted at thirteen months by the retention job, with a lifecycle rule behind it. Uploaded files keep the one-day rule on their own prefix |
| Commentaries already in the archive bucket | **They stay as they are** |
| This plan | Written first. **Accepted as a design (2026-12-26, night); built only when the owner says so** |
| For slice 1, when it is built | A check that the provisioning role is refused the lifecycle permission on an archive bucket; a written way back for the change to the tenant role's trust policy, before its wake |

## 2. The path, end to end (way A)

1. A tenant admin adds PDFs on the Contract Analysis page as **temporary files**. The page
   says they are not kept.
2. The API registers an **upload set** and signs one upload link a file. A link is signed
   for that file's exact size and SHA-256, so the bucket accepts only that content. **No
   file name is sent to the API**: the browser keeps the names, to show beside the
   findings in that session.
3. The browser sends each file straight to the tenant's **cases bucket**.
4. GuardDuty scans each file. **Nothing reads a file before its verdict is clean**: the
   credentials that can read a set's files are issued only once every verdict of the set
   is clean, decided from the set's own rows.
5. A threat, or a file GuardDuty did not scan, removes every file of the set at once.
6. When the last verdict is clean, the files are read: a worker task opens them in its
   sandbox, reads the text layer, sends pages that need it to Textract, writes one text
   object for the set, and deletes the uploaded files.
7. The person runs the analysis, as today. The uploaded files' page text goes to the
   chosen model beside the stored documents' text, and code judges every finding the
   model gives. Code's own checks have no extracted values for an uploaded file (way A).
8. The commentary is written to the cases bucket's commentary prefix and kept thirteen
   months. The text object goes within a day.

## 3. The cases bucket

One more bucket for each business tenant, `<prefix>-c-{8 hex}` (the 8 hex digits of the
tenant's archive bucket), as section 8b.6 of the analysis API amendment has it: Block
Public Access, the tenant's existing key with Bucket Keys, **no Object Lock and no
versioning**, so a delete removes the object.

```
uploads/{set_id}/{file_id}       an uploaded file, until it is read      one-day rule
text/{set_id}.json               the text read from a set's files        one-day rule
commentary/{analysis_id}.json    a commentary                            thirteen months
```

- Every part of a key is an ID or fixed text.
- **Three lifecycle rules, one a prefix**: `uploads/` and `text/` expire after one day;
  `commentary/` after 400 days. The rules are the backstop, never the proof: S3 applies
  one about once a day. The sweeper (uploads, text) and the retention job (commentaries)
  delete on time.
- **A departure from 8b.6**, which has one one-day rule for the whole bucket: its summary
  lives a day, a commentary thirteen months.

## 4. Slice 1: the cases bucket, with nothing using it

**Builds.**

- The tenant program gains the cases bucket: ownership controls, Block Public Access, the
  encryption rule, its bucket policy, a CORS rule (a PUT from the tenant portal's host
  only), the three lifecycle rules, and a second malware protection plan on `uploads/`.
- `assay_tss.naming` derives the bucket's name from the tenant's ID, as it derives the
  others. **No database column for it.**
- The tenant role's template gains the cases bucket, and the TSS passes its name as a
  fourth session tag. **No access kind for it yet**: every session policy of today names
  the archive bucket only, so every session of today is refused everything there.
- `update_tenants.py` learns the new resources.

**Widenings.**

| # | What | Who |
| --- | --- | --- |
| 1 | Create a cases bucket and set its settings and policy, on `<prefix>-c-*` only | Provisioning role |
| 2 | **`s3:PutLifecycleConfiguration` on cases buckets only: the first lifecycle permission anywhere.** The owner refused it for archive buckets on 2026-11-24, and that stands: the statement names `<prefix>-c-*` and nothing else | Provisioning role |
| 3 | A malware protection plan for the cases bucket | Provisioning role |
| 4 | The denial of every object action on tenant buckets is extended to cases buckets | Provisioning role (a narrowing that goes with 1) |
| 5 | Read and tag objects under `uploads/` of cases buckets; the notification and ownership statements for those buckets; GuardDuty's validation object | The GuardDuty scan role |
| 6 | The template gains read, write, delete and list on the bucket its fourth session tag names. **Delete there removes an object for good** (no versioning) | The tenant role, narrowed by each session's policy |
| 7 | The trust policy admits a fourth session tag, `cases_bucket`, which must match `<prefix>-c-*` when it is given | The tenant role's trust |
| 8 | The cases bucket's own policy: every principal refused but the tenant role tagged for that tenant, the scan role (read and tag under `uploads/`) and the provisioning role (settings, never objects). The break-glass role is not admitted | Each tenant's cases bucket |
| 9 | Decrypt and generate data keys with the tenant's key for objects of a second bucket. The key's policy does not change: it already admits the tenant role and the scan role through S3 | The tenant's key, a new use |
| 10 | A CORS rule: a browser on the tenant portal's host may PUT to the bucket with a signed link | Browsers |
| 11 | `update_tenants.py` may create the cases bucket's resources in a tenant's stack, and nothing else | The update guard |

No change to the S3 gateway endpoint's policy (it admits this account's buckets), to the
portal's content security policy (it admits the Region's S3 buckets already), to any
queue, or to the database.

**Migration: none.**

**A tenant's stack: changed.** After the wake, `uv run scripts/update_tenants.py
--preview` and then the real run, for all six tenants. Each tenant's preview must show
only creations: the bucket, its ownership controls, its public access block, its
encryption rule, its policy, its CORS rule, its lifecycle rules and its malware
protection plan. The script then reads each plan and requires `ACTIVE`. A new tenant gets
the bucket when it is provisioned.

**Billed.** No model call and no Textract page. A provisioning task for the tenant update
(under a cent). GuardDuty has no fixed fee for a plan; it bills by the object and by
size, and nothing is uploaded in this slice but one small fixture object in each test
tenant, once. **I will read AWS's price for a scanned object from the Price List and
state it when the slice is built.**

**Isolation checks** (the counts are given with the build, read from the code).

- Each session of today (read, upload, pipeline, worker, chat, vector cleanup) is refused
  get, put, delete and list in its own tenant's cases bucket.
- Tenant A's session is refused tenant B's cases bucket.
- The provisioning role reads the bucket's settings and is refused reading, writing and
  deleting an object (its probe).
- **The provisioning role is refused `s3:PutLifecycleConfiguration` on an archive bucket**
  (owner, 2026-12-26): its probe tries it on a test tenant's archive bucket and requires
  the refusal, and reads that the archive bucket still has no lifecycle rule. A unit test
  holds that the statement names cases buckets and nothing else.
- The bucket as deployed: no versioning, no Object Lock, the tenant's key, public access
  blocked, the three lifecycle rules as written, the CORS rule's one origin.
- Each tenant has two malware protection plans, both `ACTIVE`, on `inbox/` and `uploads/`.

**The preview, in kinds** (worked out; the real one comes with the build): the images that
hold `assay_tss` (`api`, `tss`, `provision`, `pipeline`, `pipeline-worker`,
`isolation-tests`) with their task definitions and functions; three role policies and the
tenant role's trust policy, each updated in place. Nothing created or deleted in the
platform stack.

**A written way back, before the wake** (owner, 2026-12-26). The slice changes the tenant
role's trust policy, which every storage session depends on. Before its wake the slice's
report gives, in commands the owner can run: the trust policy as deployed, saved word for
word; how a failure would show (every storage call refused with `tenant_role_refused`);
and the way back (the head reverted and a wake, with the preview that wake must show: the
trust policy and the three role policies updated in place to their saved form, and
nothing created or deleted). The cases buckets a tenant update had already created stay,
unused, and the report says so.

**After the wake, to check.**

1. `update_tenants.py --preview`: only the creations above, for each of the six tenants.
2. The real run; every plan `ACTIVE`.
3. The isolation run passes with its new checks.
4. An ordinary upload and an ordinary analysis work as before (the tenant role's policy
   and trust changed).

## 5. Slice 2: uploading, the verdicts, removal and its proof

**Builds.**

- Two tables: an **upload set** (tenant, who made it, its state) and **its files** (size,
  SHA-256, the scan verdict and when, when the object was deleted, and when a listing of
  the set's prefix was seen empty). No file name, in any column.
- Routes, for tenant admins: make a set and get its upload links; read a set's state;
  withdraw a set. No route returns a file.
- Three TSS access kinds:

  | Kind | For | May |
  | --- | --- | --- |
  | `case_upload` | The API | Write the exact keys of one set, to sign its links. Reads nothing |
  | `case_scan` | The case scan function, for the set a verdict names | Delete the objects under that set's prefix and list that prefix to see them gone. Reads nothing |
  | `case_sweep` | The sweeper | List `uploads/` and `text/` of a tenant's cases bucket and delete objects there. Never `commentary/`. Reads nothing |

- **The case scan function**, a function of its own with a role of its own: it takes
  GuardDuty's verdicts for cases buckets, records each on its file's row, and on a threat
  or a file that was not scanned removes every file of the set at once.
- **The deletion proof**: a file's row records when its object was deleted and when the
  set's prefix was seen empty. The sweeper removes withdrawn sets, sets with no verdict
  after 30 minutes, and anything older than a day, and raises an alarm on any object older
  than a day, with the bucket and a count and never a key.
- A threat writes a `security` audit row and sends the security notice, as an infected
  upload does today. No file name exists to leave out.
- **No portal change in this slice.** A script (`scripts/analysis_upload_check.py`, in the
  form of `ingest_check.py`: the portal's own routes, the owner's token at a hidden
  prompt) uploads a made-up file, reads its verdict and withdraws it; its EICAR case is
  run in CloudShell.

**Widenings.**

| # | What | Who |
| --- | --- | --- |
| 1 | The two tables under forced row-level security: SELECT and INSERT; UPDATE by column (a set's state; a file's verdict and its two proof times); no DELETE | `app_tenant` |
| 2 | A lookup that answers which tenant and set an upload key belongs to, and one that answers a set's state | `pipeline_lookup` (SELECT by column, a read policy on each table); EXECUTE for `app_tenant` and for `tss` |
| 3 | Three access kinds, each for one caller (above). **`case_scan` and `case_sweep` are the first sessions that delete an object for good**, in cases buckets only | The TSS; the API; the case scan function; the sweeper |
| 4 | **The first listing by a tenant session**: `case_scan` lists one set's prefix and `case_sweep` lists two prefixes. A listing shows IDs and sizes. The source test that forbids listing gains named exemptions, shown first. No session lists an archive bucket, as today | The case scan function; the sweeper |
| 5 | A new function with its role: a database sign-in as `app_tenant`, one TSS route, its log group, a dead-letter queue | The case scan function |
| 6 | An EventBridge rule for scan results of `<prefix>-c-*` buckets, with that function as its target | EventBridge |
| 7 | `sns:Publish` on the security-notice topic, with the key use that goes with it; the topic's policy and the `sns` endpoint's policy admit a second role | The case scan function |
| 8 | The three routes | Tenant admins, own tenant |
| 9 | Audit actions: a set made, a set withdrawn, a set's files removed (with a reason code), a threat | Both master roles read audit rows: IDs, counts and codes |
| 10 | Alarms for the new function and for an object older than a day | The alarm topic |
| 11 | Each isolation run uploads one small made-up object to a test tenant's cases bucket and sees it removed | The isolation runner (it may ask for `case_upload` for the two test tenants only) |

**Migration: `0036`** (the two tables, the two lookups, the grants).

**A tenant's stack: no change.**

**Billed.** No model call and no Textract page. GuardDuty scans each uploaded object:
the script's files and one fixture object an isolation run.

**Isolation checks.**

- `case_upload` writes only its set's keys, reads nothing, and is refused the other
  tenant's bucket.
- `case_scan` deletes only under its own set's prefix, reads no object, and is refused to
  every caller but the case scan function.
- `case_sweep` is refused `commentary/` and every read.
- No session of any kind can read an object under `uploads/`: no such kind exists yet.
- A threat's files are gone at once with both proof times set.
- A tenant A admin cannot read or withdraw tenant B's set (404). A tenant user and both
  master roles are refused all three routes.
- Master roles see no row of either table.

**After the wake, to check.**

1. The script's clean case: the verdict reads clean within a minute or two; after a
   withdrawal the file is gone within five minutes, with both proof times.
2. The script's EICAR case in CloudShell: the set ends as a threat, its files are gone at
   once, and the security notice arrives.
3. Audit history has the rows, with IDs and codes only.
4. No alarm is in `ALARM`.

## 6. Slice 3: reading the files and analysing them (way A)

**Builds.**

- A grant bound to one upload set, as a worker grant is bound to one document's attempt.
- A small state machine: claim, the worker task, release. **The case scan function starts
  it when a set's last verdict is clean**, so nothing asks for the reading by hand.
- The worker task, with a command of its own: for each file of the set it checks the
  file's SHA-256 against the registered one, opens it in the sandbox (a PDF that opens,
  no password, pages within the limit), reads the text layer, sends pages that fail the
  quality score to Textract under the cost cap, writes `text/{set_id}.json`, deletes the
  uploaded files, and records the proof. A set that cannot be read ends with a fixed
  code, and its files are removed all the same.
- Four more access kinds:

  | Kind | For | May |
  | --- | --- | --- |
  | `case_files` | The worker task, for the set of its live grant, **only if every verdict of the set is clean** | Read and delete objects under that set's prefix, list that prefix, write that set's text object |
  | `case_text` | The API | Read one set's text object, **only for a set that was read** and is the caller's tenant's |
  | `case_commentary` | The API | Write one analysis's commentary object |
  | `case_record` | The API | Read one analysis's commentary object |

- `POST /analyses` takes an upload set beside, or in place of, stored documents. The
  uploaded files are labelled like documents (D1, D2, ...). Refusals before any call, as
  today: pages, text size, cost.
- **New commentaries are written to the cases bucket.** An analysis's row says where its
  commentary is; one written before this slice is still read from the archive bucket.
- The page: "Add temporary files" beside "Add files", with each file's state (uploading,
  being scanned, being read, ready with its pages) and the sentence that these files are
  not kept: deleted once read, within a day at the latest, while the words quoted from
  them stay in the commentary for thirteen months.
- An uploaded file is listed in a result as "Uploaded file 1", with its name only in the
  browser session that uploaded it. It cannot be opened from a finding: it is gone.

**Widenings.**

| # | What | Who |
| --- | --- | --- |
| 1 | **Every page's text of the uploaded files goes to the chosen model.** The third-party gate is unchanged: made-up documents and the owner's own only | The tenant's allowed model |
| 2 | **Page pictures of uploaded files go to Textract** where a page needs OCR, as a document's do | Textract, through the worker task's role, as today |
| 3 | The four access kinds above. `case_files` is the first session that reads an uploaded file, and exists only after clean verdicts | The TSS; the worker task; the API |
| 4 | A new table for a set's grant; a row a file in an analysis; one column on `analyses` (where the commentary is); one on `ai_usage` (the set a reading call was for), with no foreign key | - |
| 5 | Bind to a set's grant; UPDATE by column on the set and its files (state, pages, the proof times); INSERT of usage rows for its set | `app_worker`, bound to one set |
| 6 | The worker's lookup of its set's grant and files | `pipeline_lookup`; EXECUTE for `app_worker` and `tss` |
| 7 | `states:StartExecution` on the new state machine, through the Step Functions endpoint, whose policy gains it | The case scan function |
| 8 | The new state machine's role: run the worker task, pass its two roles, the managed rule | The state machine |
| 9 | The steps function creates and ends a set's grant | `app_tenant`, the steps function |
| 10 | A commentary can quote an uploaded file's words, and they are kept thirteen months after the file is gone | Tenant admins and users, own tenant |
| 11 | Usage rows for reading uploaded files, under Contract Analysis on Billing | Both master roles: calls, pages and cost |
| 12 | The page's new control and the routes' new field | Tenant admins (question 1 below) |

**Migration: `0037`.**

**A tenant's stack: no change.**

**Billed.**

- Textract, at the configured price a page ($0.0015 in dev), for each page of an uploaded
  file that needs OCR. A set is refused over the analysis's page limit (120), so one
  set's worst case is 18 cents.
- The analysis's model call, as today, with more text in it.
- The worker task itself (about a tenth of a cent a set).
- No measurement is planned before the build: way A was measured for part 6 of the
  design (Claude Sonnet 5.5 kept 48 of 48 planted conflicts with no help from code,
  Claude Haiku 5.5 61 of 80). **The owner's own results after this slice's wake are what
  decide on way B.**

**Isolation checks.**

- `case_files` is refused while a verdict of its set is still due, for a set that ended
  as a threat, for another set, and for the other tenant.
- `case_text` is refused for a set that was not read, and for the other tenant's.
- The worker's database session sees one set and is refused every other.
- After a read, the set's upload objects are gone, with both proof times.
- A tenant A analysis cannot name tenant B's set (404).
- Master roles see counts and cost only.

**After the wake, to check** (made-up files only).

1. Add a made-up PDF as a temporary file: uploading, being scanned, being read, ready,
   within about two minutes. It is in no Ingestion history.
2. Run an analysis on it together with a stored document: findings name "Uploaded file
   1" with its page and quoted words.
3. A scanned made-up file is read by OCR, and Billing shows its pages.
4. An hour later the set's files are gone (the script reads the proof); the next day the
   text object is gone, and the commentary still opens under Earlier analyses.
5. An analysis from before this slice still opens.

## 7. Slice 4: thirteen months

**Builds.**

- A retention job, once a day. For each analysis older than thirteen months it has the
  commentary object deleted, sees it gone, and then has the analysis's rows removed.
  Upload sets and their rows go the same way.
- **The database holds the rule itself.** The rows are removed by one function, owned by
  a role that cannot sign in. That role's DELETE policies admit a row only if its
  analysis is older than thirteen months, so the database refuses a younger row whatever
  the function's body says. Row-level security is not bypassed.
- One access kind, `case_retention`, for the job: delete one analysis's commentary
  object and list for it, issued only for an analysis the database says is past
  retention. It reads nothing.
- The page says how long a commentary is kept.

**Widenings.**

| # | What | Who |
| --- | --- | --- |
| 1 | **The first DELETE grant in the database**: on the analysis tables and the upload tables, with column SELECTs and the policies that carry the rule | The function's owner, a role that cannot sign in |
| 2 | A new sign-in role that may execute the two retention functions and nothing else: it reads no table | The retention job |
| 3 | A new function in the VPC with its role, its schedule, its log group and its alarms | The retention job |
| 4 | `case_retention`: the job is the first caller that deletes a commentary | The TSS; the retention job |
| 5 | The TSS's lookup of whether an analysis is past retention | `pipeline_lookup`; EXECUTE for `tss` |
| 6 | Audit rows for a removal: counts by tenant, never an analysis's content | Both master roles |

- **An analysis's usage rows stay**: they are cost records. They name an analysis ID that
  no longer exists.
- **Commentaries in the archive bucket stay** (owner, 2026-12-26). When such an analysis
  passes thirteen months its rows are removed, and nothing then points at its object.
  The object itself is in a bucket where no role can delete a version. All of them come
  from made-up documents or the owner's own.

**Migration: `0038`.**

**A tenant's stack: no change** (the 400-day rule is in slice 1).

**Billed: nothing.**

**Isolation checks.**

- The function's owner cannot delete a row younger than thirteen months, asked directly.
- The job's role reads no table and deletes nothing but through the functions.
- The functions remove an analysis past retention and leave a younger one, in every
  tenant.
- `case_retention` is refused for an analysis that is not past retention, refused every
  read, and refused to every other caller.

**After the wake, to check.**

1. The job's first run logs counts of zero: nothing is thirteen months old.
2. The isolation run passes; its fixture analysis, dated back, is removed with its
   commentary object, and its neighbour is left.
3. The page's sentence on retention.

## 8. Where the plan departs from section 8b, and why

1. **No client identity, API host or webhook**: the caller is a signed-in portal user.
2. **A CORS rule on the cases bucket**: the browser uploads with a signed link.
3. **Three lifecycle rules by prefix**, not one one-day rule: a commentary is kept
   thirteen months (the owner's decision).
4. **The worker task reads the files**, not an always-on analysis service.
5. **Reading starts by itself at the last clean verdict.** There is no submit step and no
   cases queue: the API sends nothing to a queue.
6. **The API deletes nothing.** A withdrawn set is removed by the sweeper within five
   minutes, where 8b gives the API a delete-capable access kind.
7. **`case_scan` reads nothing.** 8b lets it read an object's size and checksum; IAM has
   one action for a HEAD and a read, so that would be a session that can read content.
   The upload link is signed for the file's exact size and SHA-256, the bucket has no
   versions, and the worker checks the digest again when it reads.
8. **Uploaded files are deleted when they have been read**, not after 24 hours.
9. **The written exception of 8b.8 is not used**: nothing is read before its verdict.

## 9. Questions for the owner

1. **Who may add temporary files?** The plan says tenant admins only, as on Upload and as
   Head 28's "Add files". Giving it to tenant users would be their first write path to
   storage.
2. **PDFs only?** The plan reads PDFs. 8b.5 also takes images.
3. **The size of one temporary file.** The plan says 25 MB. An ordinary upload may be
   100 MB.
4. **How long a set stays usable.** The plan keeps a set's text for a day, so several
   analyses can use it that day. After that the files are added again.
5. **The check digits on uploaded files.** They need no extracted values, so slice 3
   could run them on every page of an uploaded file. The plan includes that. Nothing
   else of code's checks reads an uploaded file under way A.
6. **The case scan function as a function of its own**, or the existing scan function
   with a second rule? The plan says its own, so the existing function's role does not
   gain a delete-capable session.
7. **The 400 days of the commentary rule**: thirteen months is 395 or 396 days; the rule
   is a few days longer so that the job, not the rule, is what deletes on time.

## 10. Not known until built

- Whether GuardDuty accepts a second plan for a tenant with the same role, and how it
  treats a bucket with no versioning (its event then names no version).
- GuardDuty's price for a scanned object, to be read from the Price List.
- Whether one template statement can name a bucket by a session tag that is optional.
  If not, the fourth tag becomes required, and the trust policy and the TSS change in
  one deploy with nothing running in between.
- How long S3 takes to apply a lifecycle rule to a new bucket.
- The words of S3's refusals for a bucket with no versioning.
