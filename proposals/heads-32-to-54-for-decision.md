# Heads 32 to 54: what waits for the owner's decision

Compiled on 2026-12-28 from each head's own section of CLAUDE.md, which stays the record.
For each head: the decisions Claude made, the widenings, and the existing assertions changed
(was and is). **F** marks one to look at.

**Answered since (owner, 2026-12-28).** Head 36's part 4, the listing: yes, for one package's
prefix only. That part says one function lists; there are three, all within one package
(Heads 36, 41 and 49). Head 51's part 3, several stored documents no longer compared in the
portal: right as it is. Everything else here still waits.

## Head 32 (pull request #40, commit `9684572`)

head 31 verified and heads 27 to 31 merged; the owner's direction on draft packages and the Envelope summary; Head 32 ("Add files" off, the overview, the model in Earlier analyses) on `head-32`

**3. Decisions I made** (for the owner to correct).

1. **The tests that held "Add files" went with it.** The owner's instruction is to take it
   off. So the assertions that it is there were turned into assertions that it is not, and
   the deleted component's own tests were removed (4 below has each). No check on anything
   that still exists was loosened: that a tenant user has no file input is now held for both
   roles.
2. **Five things, and no more**: the five comparisons code makes across documents. A
   comparison only the model makes (an address, an account number, a loan amount) is not in
   the overview.
3. **"differ" needs code's finding; "agree" needs code's positive comparison.** The
   narrower reading of "whether they agree, differ or were not compared".
4. **The overview is stored with the commentary, in the tenant's bucket**, not in the
   database: no migration and no grant, and its place is the commentary's.
5. **The check's version is not raised**: no check changed, and an analysis's findings are
   what they were.
6. **Its heading is "Overview".**
7. **The line under the table is the same for both roles**: "This page analyses ready
   documents from Ingestion history."
8. **The model shown is its catalog name**, read when the route is asked, as the cost line
   has it. A tenant user gets no model on a row or on an analysis, as before.
9. **The rendered check's stand-in analysis** shows "differ" for the employer beside a
   finding "Found by the model". That is the stand-in's own made-up data (its code finding
   is a loan amount, which code does not compare); the engine never gives that pair, and
   the unit tests hold it.

**4. The existing assertions it changed.**

| # | Where | Was | Is |
| --- | --- | --- | --- |
| X1 | `portal/src/pages/analysisText.test.ts`, "says the fixed line under the picker and the words for no model" | `TEXT.onlyHistory` is "This page analyses ready documents from Ingestion history. A tenant admin can add files here." | "This page analyses ready documents from Ingestion history." |
| X2 | `portal/src/pages/ContractAnalysis.test.tsx`, "opens with the fixed sentence and the picker of ready documents, and, for an admin, the way to add files" | As an admin: the help text ("PDF files only. A file added here goes through the ordinary upload ..."), and one file input | Renamed "... and no way to add a file": the line above, no file input, no text "add files" |
| X3 | `portal/src/pages/AnalysisUpload.test.tsx` (18 tests of the removed component: its words, the ordinary upload's requests in order, each ending, a file that cannot be added, an open batch, a tenant user with no way to add a file) | - | Removed with the component. What still exists of it is held by X2 and R1 (no file input for either role) |
| R1 | `portal/e2e/contractAnalysis.e2e.ts`, both roles, both widths | A tenant user: the old sentence and no file input. A tenant admin: the help text and one file input | Both roles: the new sentence, no file input, no text "add files" |
| R2 | The same file: "a tenant admin adds a file on the page ...", "a tenant admin with a batch open on the Upload page is told to finish it there", "a tenant user has no file input on the page" | Three tests | Removed with the control; the third is held by R1 for both roles |

- With every existing assertion untouched the portal's unit tests gave 585 passed and 2
  failed: X1 and X2, and nothing else.
- Generated, not assertions: `portal/src/api/openapi.json`, `schema.d.ts`. Test setup: the
  rendered check's stand-in analysis gained its overview and its rows a model.
- **No existing Python assertion changed.**

**5. Widenings, each for the owner's decision** (no grant, no IAM, endpoint, bucket, key,
queue or tenant stack change; no migration).

| # | What | Who |
| --- | --- | --- |
| 1 | `overview` on an analysis's answer (`POST /analyses`, `GET /analyses/{id}`): fixed codes and document numbers | Tenant admins and users, own tenant |
| 2 | `model`, a catalog name, on each row of `GET /analyses` and on an analysis | Tenant admins (they already see it on the analysis's own cost line) |
| 3 | The overview in the commentary's record in the tenant's bucket | The API's CHAT and READ contexts, as for the commentary |

Narrowed: a tenant admin can no longer add a file on the page. Files reach an analysis
through the Upload page until temporary packages are built.

## Head 33 (pull request #41, commit `5ac8104`)

Head 33 (the Envelope summary on stored documents; migration `0036`) on `head-33`

**3. Decisions I made** (each the narrower way; `proposals/envelope-summary.md`, part 8,
has all fourteen).

1. One stored document a summary; packages later.
2. A summary's words are stored nowhere until they can be deleted on time. An earlier
   summary cannot be opened, only made again.
3. Third person, by role word ("the borrower"), not "you".
4. Topics are fixed codes and the headings are code's.
5. A statement with a forbidden word is dropped whole, also where a document uses the word.
6. A `summary` catalog model must also have the `query` job, so that the API's own role may
   call it with the permission it has. The program refuses any other entry.
7. `defaultSummaryModel` and `summaryCostCap` are optional stack config.
8. Existing tenants get the default through `scripts/seed.py`, not in the migration: no
   model ID is in code.
9. Retention is stored in days, 1 to 396, and only the summary's rule is built: the rules
   for commentary on drafts and for photo IDs arrive with temporary packages.
10. Tenant admins only, for every route of the feature.
11. The two engines' instructions share three sentences of the data rule, word for word as
    each was measured. Nobody is shown them; nothing a person is shown is shared.
12. `AnalysisSummary`, the code's name since Head 23 for a row of "Earlier analyses", is
    left as it is: it is shown to nobody.
13. No isolation check in the isolation Lambda for `envelope_summaries` yet: on an empty
    table it would be true of nothing. A seed and real checks are a small head, as Heads 22
    and 26 were.
14. A tenant that is first given summary models has the first of them selected in the same
    change, with an audit row that says why ("the tenant had no model for this job").

**4. Widenings, each for the owner's decision.**

| # | What | Who |
| --- | --- | --- |
| 1 | `envelope_summaries` under forced row-level security: SELECT and INSERT; no UPDATE, no DELETE | `app_tenant` |
| 2 | UPDATE of `tenants.summary_model` and `tenants.summary_retention_days`, its own row | `app_tenant` |
| 3 | By table-level grants held since `0001`: the two new columns of `tenants` are read by `platform_reader` and read and changed by `platform_writer`. The models routes show and move `summary_model` on purpose; no route reads or changes the period for a master role | `platform_reader`, `platform_writer` |
| 4 | The job `summary` in the catalog, in `tenant_models` and in `ai_usage`, with `ai_usage.summary_id` | `app_tenant`, `platform_writer`, by the grants they hold |
| 5 | **Every page's text of the chosen ready document goes to the tenant's selected summary model.** The third-party gate is unchanged | The tenant's summary model |
| 6 | The API reads a document's text object with a READ context: in its session policy since step 4, a new use | The API |
| 7 | The three summary routes: a summary of the tenant's own ready document, with quoted words of it, once; its record of counts afterwards | Tenant admins |
| 8 | The three retention routes | Tenant admins |
| 9 | `available.summary` and `selected.summary` on the models routes | Both master roles; tenant admins |
| 10 | Two audit actions (`envelope_summary_made`, `retention_changed`), and the job on Billing as calls, tokens and cost | Both master roles |
| 11 | Stack config `defaultSummaryModel`, `summaryCostCap`, and the job on two `aiModels` entries; `DEFAULT_SUMMARY_MODEL` for the seed function and the provisioning task; `SUMMARY_COST_CAP` for the API task | - |
| 12 | The measurement script's billed calls when it is run | The owner |

No IAM role or policy, endpoint policy, bucket or key policy, queue, topic or tenant stack
changes: the two models with the job were already query models the API may call. No master
role reads a summary or its record (tested). No new storage access.

**5. The existing assertions it changed** (lists that grow; none loosened).

| # | Where | Was | Is |
| --- | --- | --- | --- |
| G1 | `tests/unit/pgtest.py` | `HEAD_REVISION = "0035"` | `"0036"` |
| G2 | `test_db_security.py`, the forced-RLS test | `len(TENANT_TABLES) == 44` | `== 45` |
| G3 | `test_db_security.py`, the privilege matrix | - | `envelope_summaries` leaves the tables `app_tenant` reads and writes at table level, and is `{SELECT, INSERT}` |
| G4 | `test_db_security.py`, `test_tenant_admin_may_update_only_model_selection_columns` | `extraction_model`, `answer_model`, `max_pages` | and `summary_model`, `summary_retention_days` |
| G5 | `test_analysis_engine.py`, the lists test | `models.USAGE_JOBS == ("ingest", "query", "embed", "analysis")` | `("ingest", "query", "summary", "embed", "analysis")` |
| G6 | `test_infra_catalog_deploy.py`, `test_the_development_stack_has_five_models_and_each_says_its_mark` | every entry's `jobs == ["ingest", "query"]` | each entry's own: the three older models as before, Claude Haiku 5.5 and Claude Sonnet 5.5 `["ingest", "query", "summary"]` |
| G7 | `test_api_audit_models.py`, `test_master_user_reads_but_cannot_change_a_tenants_models` | `available == {"ingest": [...], "query": [...]}`; `selected == {"ingest": ..., "query": ...}` | each gains the third job: `"summary": []`, `"summary": None` |
| G8 | The same file, `test_opus_for_one_tenant_only` | `selected == {"ingest": ..., "query": ...}` | and `"summary": None` |
| G9 | `portal/src/navigation.test.ts`, the tenant admin's screens | `home, ask, analysis, upload, ingestion, users, settings` | `summary` after `analysis` |
| G11 | `test_api_chat.py`, `test_the_timings_are_numbers_and_nothing_of_the_question_is_beside_them` | The columns named like a timing: five | Six: and `("envelope_summaries", "duration_ms", "integer")`, a summary's own duration |
| G10 | `portal/e2e/contractAnalysis.e2e.ts` (Head 32's own, not yet approved) | Nothing inside `main` says "summar" | **Not a list. For the owner to judge:** for a tenant admin exactly one thing does, the navigation's link "Envelope summary" to `/summary`; for a tenant user nothing does; and the analysis's result says it nowhere, for both. The navigation is inside `main`, so the old line could not stay true once the page exists |

- **One existing test was left as it is, and my own words changed for it**:
  `test_nothing_else_in_the_api_writes_instructions_for_the_answer` holds that only the Ask
  answer's module writes "no markdown". The summary's instructions said it; they were
  reworded and measured again (1 above).
- With every existing assertion untouched: the Python tests of the files above had 10
  failures (G1 fails three tests), and the whole suite one more (G11); the portal's unit
  tests 1 (G9), and the rendered check 4:
  G10 at both widths, and an existing count on the admin's Models screen at both widths,
  which **was not changed**: the rendered check's made-up long-prompt model was given the
  summary job at first, and no longer is.
- Test setup, no assertion: the rendered check's stand-in API answers the new routes and
  the third job; generated `portal/src/api/openapi.json`, `schema.d.ts`.

## Head 34 (pull request #42, commit `e4a2780`)

Head 34 (Contract Analysis: a group checked against one of the tenant's envelope types) on `head-34`

**2. Decisions I made** (the proposal's part 3 has all nine).

1. The result is a block of its own, not findings: a form that is not there has no
   document, page or quoted words, which every finding must have. No finding code was added.
2. No database column: the record is in the commentary, and the audit row has the type's
   ID, its version and two counts. "Earlier analyses" does not say which analyses were
   checked against a type until one is opened.
3. One of the tenant's own forms is told by a stored form title and nothing else: not by a
   file name, and not by reading page text (that is recognition, which waits for live
   documents).
4. A required field is looked for among every value stored for the group, whichever form
   it was read from, as the pipeline's own rule does.
5. Filled means a value was stored, grounded or not, masked or not.
6. A tenant user may choose a type; a retired type is refused.
7. The no-finding sentence is unchanged; the block stands above it.

**3. New on existing read paths, each for the owner's decision** (no grant).

| # | What | Who |
| --- | --- | --- |
| 1 | `POST /analyses` reads the chosen envelope type, its forms, their title hints and required fields, as `app_tenant` under the grants it holds | The API, for tenant admins and users (both already read the tenant's envelope types) |
| 2 | `POST /analyses` reads the name, page and form type of every value stored for the chosen documents, and a general form's title: one more statement over `extracted_fields`. No other value is read | The API |
| 3 | `type_check` on an analysis's answer: the type's code and title, its forms' titles, its required fields' names, and document numbers and pages | Tenant admins and users, own tenant |
| 4 | The same, whole, in the commentary object under `chat/analysis/` | The API's CHAT and READ contexts |
| 5 | Four more keys in the `contract_analysis_run` audit row's detail when a type was chosen: the type's ID, its version, `forms_missing`, `fields_missing` | Both master roles, as every audit row |
| 6 | The API's log line "contract analysis run" gains `type_checked`, `forms_missing`, `fields_missing` | Whoever reads the API's log |

Nothing of a tenant's type goes to a model. No master role sees a title, a code or a name:
the audit row has an ID, a version and counts.

**4. Existing assertions changed: none.** The existing portal tests' stand-in APIs refuse a
request they do not know; the page treats a list of types that cannot be read as no types,
so every existing test passes as it is. Generated, not assertions:
`portal/src/api/openapi.json`, `schema.d.ts`. The rendered check's fixture analysis gained a
type check, and its existing test gained expectations for the block.

## Head 35 (pull request #43, commit `9f9db4f`)

Head 35 (temporary packages, slice 1: each tenant's cases bucket, with nothing using it) on `head-35`

**4. Decisions I made** (for the owner to correct).

1. **Four lifecycle rules, at 31, 31, 400 and 400 days.** The plan of 2026-12-26 had three,
   with one day on `uploads/`. The owner's changes of 2026-12-27 keep files for the tenant's
   period (up to 30 days) and add the Envelope summary's words, so `summary/` is a fourth
   prefix and each rule stands a little past its longest limit.
2. **The fourth tag is optional in the trust policy** (`StringLikeIfExists`), so that the
   order in which one update changes the policy and the service does not matter for the
   service of before.
3. **No fixture object in this slice.** The plan had one small object in each test tenant.
   Nothing can write to a cases bucket until an access kind exists (slice 2), so nothing is
   written, nothing is scanned and GuardDuty bills nothing.
4. **The bucket's settings are read by the provisioning role's probe**, the only role that
   can read them, as fixed words (`versioning:never_enabled`, `object_lock:none`, the four
   rules, ...). **Those checks are also what shows a cases bucket exists**: every other
   principal is refused there, and from inside the VPC a refusal cannot tell a bucket that
   is there from one that is not.
5. **`update_tenants.py` checks the second plan** (`ACTIVE`, `uploads/` only) for each
   tenant it updates. No standing check in `check_deployment.py` yet: proposed with slice 2.
6. **The storage service logs STS's `PackedPolicySize`**: a fourth tag counts toward a
   session's packed size, and a session over the limit is refused.
7. **One key builder now** (`cases_upload_key`), for the probes; the builders for `text/`,
   `commentary/` and `summary/` come with the slices that write there.
8. **Each rule also ends an upload begun in parts and never finished, after one day.**
9. **GuardDuty's test object** (at the bucket's root, written when a plan is created) is
   under no lifecycle rule. AWS's page does not say whether it stays.
10. **The worker's probe got two checks**, because the plan names the worker among the
    sessions that must be refused and only the worker task can be that session.

**5. Widenings, each for the owner's decision.** The first eleven are the plan's, as built.

| # | What | Who |
| --- | --- | --- |
| 1 | Create a cases bucket and set its settings and policy, on `<prefix>-c-*` only (`CasesBucketSettings`) | Provisioning role |
| 2 | **`s3:PutLifecycleConfiguration` on cases buckets only: the first lifecycle permission anywhere** | Provisioning role |
| 3 | A second malware protection plan a tenant (the role's existing plan permissions; a new use) | Provisioning role |
| 4 | Every object action denied on cases buckets (`NeverCasesObjects`): a narrowing that goes with 1 | Provisioning role |
| 5 | Read and tag under `uploads/` of cases buckets; the notification and ownership statements for those buckets; the validation object | The GuardDuty scan role |
| 6 | The template gains read, write, delete and list on the bucket its fourth session tag names. **A delete there removes an object for good** | The tenant role, narrowed by each session's policy to nothing today |
| 7 | The trust policy admits a fourth session tag, which must match `<prefix>-c-*` when given | The tenant role's trust |
| 8 | The cases bucket's own policy | Each tenant's cases bucket |
| 9 | The tenant's key used for a second bucket, through S3. The key's policy does not change | The tenant role, the scan role |
| 10 | CORS: a PUT from the tenant portal's origin with a signed link | Browsers |
| 11 | `update_tenants.py` may create the eight resources in a tenant's stack | The update guard |
| 12 | **New.** Four S3 actions on cases buckets (`ProbeCasesBuckets`), so that each bucket's own policy is what refuses it | The isolation runner's role |
| 13 | **New.** Every tenant session of every kind carries a fourth tag: a bucket name in each `AssumeRole` request, and so in CloudTrail | The storage service |
| 14 | **New.** One number more in the storage service's log line (`packed_policy_percent`) | Whoever reads that log |
| 15 | **New.** Each isolation run: read-only settings calls on the two test tenants' cases buckets, and one lifecycle request on each archive bucket that must be refused | The provisioning role, in its probe |

No change to a tenant's key policy, the tenant bucket's policy, the break-glass role, the S3
gateway endpoint's policy, the content security policy, any queue or topic, or the database.

**6. The existing assertions it changed** (each a list that grows for the new bucket or
tag; none loosened on what exists today; **S5 and S6 are checks on what two roles may
reach, changed so that the new statements must name a cases bucket exactly and every other
statement is held as before: flagged for the owner**).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| S1 | `test_tss_policies.py`, `test_trust_policy_requires_the_tags_and_a_source_identity` | `aws:TagKeys == ["tenant_id", "bucket", "vector_bucket"]` | and `"cases_bucket"`; and the new condition is exactly `{"aws:RequestTag/cases_bucket": "assay-dev-c-*"}`, with no fourth operator |
| S2 | The same file, `test_session_tags_are_the_three_the_trust_policy_expects` | Three tags | Four, the fourth the tenant's cases bucket; renamed `..._the_four_...` |
| S3 | `test_tss_service.py`, `test_resolve_assumes_the_tenant_role_for_15_minutes_with_tags_and_source_identity` | `call["Tags"]`: three | Four |
| S4 | `test_update_tenants_provider.py`, `test_the_allowed_list_is_exactly_these_three` | Three allowed changes | Those three and the eight creations; renamed |
| S5 | `test_infra_tenancy.py`, `test_provisioning_role_is_scoped_to_tenant_resources_and_the_state_bucket` | Every Allow statement's resources hold `assay-dev-t-*`, the state bucket or one of four named ARNs | The same for every statement but `CasesBucketSettings`, whose resources must be exactly `["arn:aws:s3:::assay-dev-c-*"]` |
| S6 | The same file, `test_scan_role_reads_and_tags_tenant_buckets_only` | Every statement's resources hold `assay-dev-t-*`, GuardDuty's rule or a key | The same for every statement but the five named `...Cases`, whose resources must begin `arn:aws:s3:::assay-dev-c-*` |
| S7 | `test_provision_probe.py`, `test_probe_passes_when_every_data_call_is_refused` | The probe's 14 checks, by name and expected outcome | 25: the 14, and the 11 new ones with their fixed words |
| S8 | The same file, `test_probe_runs_every_check_for_each_tenant` | `len(results) == 28` | `== 50` |
| S9 | The worker probe's count, six places (`CHECKS` in `test_worker_probe.py`, and the sums in `_older_method`, `_signature`, `_stage4a`, `_stage4b`, `_stamps`) | 202 | 204 |
| S10 | `test_tenancy_images.py`, the isolation image's test files | Five files | and `test_cases.py` |
| S11 | `test_tenant_program.py`, `test_program_creates_exactly_the_tenants_resources` | 16 resources | 24: the 16 and the eight of the cases bucket |
| S12 | `test_tenancy_images.py`, `test_task_previews_the_tenant_stack_offline_on_a_read_only_filesystem` | `result["changes"] == {"create": 17}` | `{"create": 25}`; and each of the eight is planned as a creation |
| S13 | The same file, `test_task_probe_command_never_passes_when_it_cannot_reach_aws` | 14 checks, all errors; the last line counts `(14, 14)` | 25, all errors; `(25, 25)` |

- Test setup extended, no assertion changed: the trust tests' evaluator handles
  `StringLikeIfExists` as IAM does; the provisioning probe's stand-in for S3 answers a
  cases bucket (`tests/unit/cases_s3.py`) and the archive bucket's lifecycle read, its
  `describe_key` returns an ARN, and its settings name an upload origin.
- No test is left failing.

## Head 36 (pull request #44, commit `cf2fb83`)

Head 36 (temporary packages, slice 2: packages, verdicts, removal and its proof; migration `0037`) on `head-36`

**2. Decisions I made** (each the narrower way; for the owner to correct).

1. **The word is "package"**, in the tables, the routes and the audit rows.
2. **A package is made whole, in one request.** Nothing is added to it afterwards.
3. **Six kinds**: the proposal's five and `envelope`, because the Envelope summary must
   know which file is the envelope. `other` is allowed.
4. **Code checks a kind against its media type and size only.** The first bytes of a file
   are not looked at: nothing reads a file in this slice. That check is slice 3's, in the
   sandbox.
5. **One retention rule is built: the file period**, for every file of a package (the
   owner's table: "A package's other uploaded files are kept for the photo ID period").
   **The commentary-on-drafts rule waits for the slice that writes a draft's commentary.**
6. **"Deleted once read" is a period of 0, and by the clock a day**, because nothing reads
   a file yet. Slice 3 removes at the read.
7. **A shorter period reaches packages already uploaded; a longer one never extends them.**
8. **The cases function is a function of its own with a role of its own** (the upload
   path's question 6). The archive's scan function gains nothing.
9. **The cases function does not check the stored object's size or hash**: its session
   reads nothing. The link's signature admits only the registered size, type and SHA-256.
10. **No quarantine copy.** A threat's files are removed; the audit row and the notice are
    what remain.
11. **A file that could not be scanned refuses the whole package.**
12. **A session's policy names the package's prefix, not each file's key**, so its size
    does not grow with the files.
13. **The storage service does not look a package up.** The caller names the package; a
    session for a tenant reaches that tenant's cases bucket and no other.
14. **Removed at once, proved after the links end.** A link signed before a package ended
    still works for up to 15 minutes; an object arriving through it is removed at the next
    sweep, and nothing is called proved until no link can work.
15. **No sweep of a whole cases bucket.** An object under a prefix no package has can come
    only from the isolation runner, and the bucket's 31-day rule removes it.
16. **Tenant admins only**, for every package route (the upload path's question 1).
17. **A withdraw route**, so that a person can take a package back.
18. **No route returns a file, a link to read one, or a key.**
19. **The cases function is not capped.** Only the scan function has reserved concurrency
    (owner, 2026-11-25).
20. **No page makes a package yet**: item 6 of the order of work. The script is how to try
    one after a wake.
21. **The lookup that names the tenants with package work reads nothing of `tenants`.** It
    answers for a live package a day old or older, and the tenant's own session decides
    whether its period is over. So a tenant that keeps files longer than a day is looked
    at on every sweep while it has such a package, and nothing is done for it. The other
    way was a fifth column of `tenants` for the lookup role.

**3. Widenings, each for the owner's decision.**

| # | What | Who |
| --- | --- | --- |
| 1 | `packages`, `package_files`: SELECT and INSERT; UPDATE by column (`packages`: status, reason, ended_at, emptied_at; `package_files`: status, scan_result, verdict_at, removed_at, seen_gone_at, notice_sent_at); no DELETE | `app_tenant` |
| 2 | UPDATE on `tenants.package_file_retention_days`, its own row | `app_tenant` |
| 3 | EXECUTE on `pipeline.tenant_for_package_upload(key)` and `pipeline.tenants_with_package_work(time)`: tenant IDs and nothing else | `app_tenant` |
| 4 | SELECT on `package_files (tenant_id, s3_key)` and `packages (tenant_id, status, created_at, emptied_at)`, with a read policy on each new table. **Nothing new of `tenants`** | `pipeline_lookup` |
| 5 | **`case_upload`**: `s3:PutObject` under `uploads/{package}/` of the tenant's cases bucket, and `kms:GenerateDataKey` on the tenant's key | The API, as a storage caller |
| 6 | **`case_remove`: the first sessions that delete an object for good** (`s3:DeleteObject` under one package's prefix), **and the first that list** (`s3:ListBucket` on the cases bucket, for exactly that prefix). Cases buckets only | The sweeper and the new cases function |
| 7 | Both kinds for the isolation runner, for the two test tenants only | The isolation runner |
| 8 | **A new Lambda function with a role of its own**: database sign-in as `app_tenant`, the storage service's `/resolve` for `case_remove` and nothing else, its log group, a network interface in the VPC | `assay-dev-pipeline-cases` |
| 9 | An EventBridge rule for scan results about `<prefix>-c-` buckets, its target, and a dead-letter queue the rule and the function's own role may send to | EventBridge; the cases role |
| 10 | `sns:Publish` on the security-notice topic, and its key through SNS only | The cases role |
| 11 | The topic's policy and the SNS endpoint's policy admit a second role | The cases role |
| 12 | Four package routes and three retention routes | Tenant admins, own tenant |
| 13 | Four audit actions; `retention_changed` with a second rule name. Both master roles read audit rows: IDs, counts, fixed codes, and for a threat the uploader's address and GuardDuty's threat name, as `file_quarantined` has them | Both master roles |
| 14 | Three alarms more (the function's ERROR lines, its failures, its dead-letter queue) | The alarm topic |
| 15 | **A person's upload goes to the cases bucket and is scanned by GuardDuty**; each isolation run writes, has scanned and removes one fixture object in each test tenant's cases bucket | Tenant admins; the isolation runner |
| 16 | The sweeper's log gains the package sweep's counts; the storage service's line gains `package_id` | Whoever reads those logs: IDs and numbers |

No change to the tenant role, any bucket, key or vector bucket policy, any other endpoint
policy, or any tenant stack: `update_tenants.py` has nothing to apply for this head.
No master route, master view or worker role has anything of a package.

**4. One test left failing on purpose** (the owner's Part 8: a change that would loosen a
check on something that exists today is not made).

- `tests/unit/test_no_listing.py::test_no_listing_call[workers/assay_workers/package_store.py]`.
  The rule since build step 6 is that the pipeline's code makes no listing call, with one
  named exemption (the probe's refusal check). **`case_remove` lists**: one call,
  `list_objects_v2` on one package's prefix, in one function
  (`S3PackageRemover._listed`), to learn what to remove and to see the prefix empty.
- **What approving it would change:** `REFUSAL_CHECKS` in that file gains a second entry
  (`workers/assay_workers/package_store.py`, `_listed`), which also changes
  `test_the_one_exemption_is_the_probes_refusal_check_and_no_other` and the two tests that
  unpack one exemption. Not made.
- **Said plainly:** `test_no_session_may_list_the_bucket` still passes, and only because it
  walks the access kinds a caller may ask for by name, which the two package kinds are
  not among. The session policy of `case_remove` does carry `s3:ListBucket`, on a cases
  bucket, under a prefix condition.
- **The other way**, if the owner refuses the listing: no proof by observation. Removal
  would then be recorded from the database's rows alone (delete each registered key), and
  "seen empty" could not be said; an object that arrived under another key would stay for
  the 31-day rule.

**5. The existing assertions it changed** (lists that grow for the new tables, kinds,
function and designation; P3, P10 and P11 are flagged).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| P1 | `pgtest.py` | `HEAD_REVISION = "0036"` | `"0037"` |
| P2 | `test_db_security.py`, the forced-RLS test | `len(TENANT_TABLES) == 45` | `== 47` |
| P3 | `test_db_security.py`, the privilege matrix | - | `packages` and `package_files` leave the tables `app_tenant` reads and writes at table level, and each is `{SELECT, INSERT}`: their UPDATE is by column |
| P4 | `test_db_security.py`, the columns of `tenants` a tenant admin may update | ending `"summary_retention_days"` | and `"package_file_retention_days"` |
| P5 | `test_db_step6.py`, `FUNCTIONS` | the lookup functions | and `tenant_for_package_upload`, `tenants_with_package_work`, both for `app_tenant` |
| P6 | `test_db_step6.py`, the lookup owner's columns | - | new entries: `packages` (`tenant_id`, `status`, `created_at`, `emptied_at`) and `package_files` (`tenant_id`, `s3_key`). **`tenants` is as it was** |
| P7 | `test_tss_policies.py`, `test_requestable_access_is_every_access_but_the_workers` | `set(StorageAccess) - {WORKER}` | `- {WORKER, CASE_UPLOAD, CASE_REMOVE}`: the two are asked for with a package, never by name alone |
| P8 | `test_tss_tenant_limit.py`, the program's `RUNNER_ACCESS` | the one line `RUNNER_ACCESS = ("pipeline", "read", "upload", "chat", "vector_cleanup")` | the list read from the program: those five, then `case_upload`, `case_remove` |
| **P9** | `test_cases_bucket.py`, `test_no_session_policy_of_today_names_a_cases_bucket` (Head 35's) | every `StorageAccess` | every access that is not bound to a package. **The two new kinds do name a cases bucket: that is what they are for** |
| **P10** | `test_infra_pipeline.py`, `test_no_function_has_any_storage_or_ai_permission_of_its_own` | the notice key's statement, through SNS only: the scan function's and no other's | the scan function's and the cases function's |
| **P11** | The same test | `sns:Publish` on the security-notice topic: the scan function only | the scan function and the cases function |
| P12 | `test_tenancy_images.py`, the isolation image's test files | six files | and `test_packages.py` |
| P13 | `test_pipeline_log_tenant.py`, the files whose log lines name a tenant through `tenant_fields` | six files | and `cases.py` |

- Test setup, no assertion changed: `test_stale_vectors.py` builds a package kind's policy
  with its own function before it asserts that no other kind removes a vector.
- Generated, not assertions: `portal/src/api/openapi.json`, `schema.d.ts`. The rendered
  check gained one screen and its stand-in API three routes; **no existing rendered
  expectation and no existing portal test changed.**
- **Two guards my own first build tripped, and what I changed** (my code, not the guards):
  `test_db_limits.py`'s "the lookup owner reads four columns of `tenants` and nothing
  else" failed while the lookup read the tenant's file period, so the lookup now reads
  nothing of `tenants` (decision 21); and a `ValueError` I had put into
  `function_role_policy` tripped two tests' setup and was taken out.

## Head 37 (pull request #45, commit `4d95342`)

Head 37 (a draft package's photographs as made-up files; the two approved measurements of reading them) on `head-37`

**3. Decisions I made** (Part 8: no dialog; for the owner to correct).

1. **Measure before building the worker's path.** Slice 3 is planned and not built; this
   head is what its plan needed first, and needs nothing new in AWS.
2. **The four files come only with `--draft-package`.** The plain command's test asserts
   that it writes PDF and JSON files only; admitting a picture there would loosen an
   existing check.
3. **Pictures are PNG, in greys.** A phone's picture is a colour JPEG; writing one needs an
   image library, which waits for the head that changes the lock.
4. **The specimen's mark is printed at the lighter grey (0.9)**, after the darker one (0.78)
   was measured. It still lies across every line, and Textract still reads SPECIMEN on
   every line of it.
5. **One model only**: the stack's default ingest model, which is the model in use. Part 7
   names no model, and a limit covers only what the owner named.
6. **The pay stub carries no SPECIMEN mark**: decision 9 is about identity documents. Its
   first line says it is a synthetic test document.
7. **Two runs, and one relabelling.** The first run read the pay stub, the ID front (then
   with the darker mark) and the other pay stub (11 pages, 120 calls, $0.0735). The second
   read the ID front with the lighter mark alone (5 pages, 50 calls, $0.0315). The script
   as committed calls the lighter one "ID front" and the other "ID front, darker mark".
8. **A value is "right" as its stored form**, case and spacing ignored; for the document's
   type and the issuing authority, which the page prints in capitals and with more words,
   an answer that holds the stored form's words.

## Head 38 (pull request #46, commit `40b600d`)

Head 38 (the barcode on the back of a license, read in the sandbox; uv's 14-day rule; one new library) on `head-38`

**4. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **No image library at all**, and Pillow not taken (1 above). If the owner wants one
   later, its advisory and the evidence come first.
2. **A picture is wrapped as a PDF and drawn by PDFium.** No new decoder runs: PDFium's own
   PNG and JPEG decoders, which every uploaded PDF with a picture already reaches, in the
   same sandbox.
3. **Forms not read: a PNG of 16 bits a sample, an interlaced PNG, HEIC, and any other
   picture format.** Each answers `picture_not_read` or `not_a_picture`. A phone's own
   camera format (HEIC) is the one that matters: the upload accepts JPEG and PNG only.
4. **A JPEG's orientation tag is not read.** The reader tries the picture turned.
5. **One barcode, one format.** The first valid PDF417 symbol; a card with two is read once.
6. **The payload is taken as bytes, one character a byte** (the standard's own character
   set), never as the reader's display text.
7. **The parser is in `assay_schemas`**, so the API and the worker can share it, and it is
   plain code: nothing in it runs in the sandbox or needs to.
8. **The job has no caller yet, and no probe check was added.** Slice 3 calls it for a file
   whose chosen kind is "photo ID, back". The image test runs the real child, in the
   worker's image, as the task runs it; the probe gains its check with slice 3.
9. **The name comparison is not yet a finding.** Contract Analysis reads stored documents
   until both pages take a package (the order's sixth item): the comparison across the
   application, the pay stub, the ID's front and the barcode becomes a finding there.
10. **The upper bound `<3.3`** on the library, as the worker's other two have.
11. **Files 57 to 59 only with `--draft-package`**, as 53 to 56.

**5. Widenings and new uses, each for the owner's decision.**

| # | What | Who |
| --- | --- | --- |
| 1 | **A new native library in the worker's image** (`zxing-cpp` 3.2.2, a compiled C++ barcode reader). Loaded in the sandbox child only, when it reads a barcode | The worker's image |
| 2 | PDFium is handed a PDF this code wrote around an uploaded picture's bytes: a new way in to its PNG and JPEG decoders, in the sandbox | The sandbox child |
| 3 | One more record kind on the page channel: a barcode's text, at most 4,096 characters, or a code | The task's main process, from the child |
| 4 | uv refuses a release younger than 14 days at every `uv lock` and `uv add` | Whoever changes the lock |

No grant, permission, read path, route, table, column, audit action or stack config key.
Nothing is stored, shown or sent anywhere by this head: the job has no caller.

**6. The existing assertions it changed** (each a list that grows for the new job or
library; none loosened). B7 to B9 were found by the whole suite's first run, which had four
failures: those three and the one left failing on purpose.

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| B1 | `test_sandbox.py`, `CHILD_MAY_IMPORT` | the standard library, PDFium, `hashlib`, `pyhanko`, `asn1crypto` | and `"zxingcpp"` |
| B2 | The same file, `CHILD_MODULES` | `("child.py", "jobs.py", "confine.py", "__init__.py")` | and `"pictures.py"`: the new module is held to the same import rule |
| B3 | `test_signature_dependencies.py`, `test_everything_it_brought_in_is_locked_and_reaches_only_the_worker_extra` | the worker extra is `["pypdfium2>=5.15.2,<5.16", "pyhanko>=0.38.2,<0.39"]` | and `"zxing-cpp>=3.2,<3.3"` |
| B4 | `test_text_parts.py`, `test_the_child_refuses_a_page_job_without_a_channel` | `set(jobs.PAGE_JOBS) == {"text", "render", "pageprobe"}` | and `"barcode"` |
| B5 | `image_packages.json`, the worker's image | 42 packages | 43: and `zxing-cpp==3.2.2`. **No other image's list changed, and nothing was lost** |
| B7 | `test_sandbox_signature.py`, `test_the_childs_libraries_are_nineteen_of_the_twenty_packages_the_image_gained` | `set(runner.CHILD_ONLY_MODULES)` is the signature check's 21 names; `== 21` | those 21 and `zxingcpp`; `== 22` |
| B8 | The same file, `test_pyhanko_is_imported_inside_one_function_of_the_childs_jobs_and_nowhere_else` | in `jobs.py` every child-only import is `pyhanko.` or `asn1crypto` | or `zxingcpp`. Every other file of the six trees still imports none of them, and none is imported at the top of `jobs.py` |
| B9 | `test_signature_older_method.py`, `test_the_libraries_are_imported_inside_the_childs_three_functions_only` | the functions of `jobs.py` that import a child-only library are `_judged`, `_older_judged`, `_sha1_signature`, `_refusal` | and `_barcode` |
| B6 | `test_make_test_files_draft.py`, `test_the_command_writes_the_four_files_only_when_asked` (Head 37's own) | the files written with `--draft-package` are the four of `DRAFT_NAMES` | those four and the three of `DRAFT_BACK_NAMES` |

- `test_dependency_tooling.py`: its opening lines said uv's rule was not set; they now say
  since when it is. No assertion of it changed; one test was added
  (`test_uv_resolves_no_release_younger_than_two_weeks`: 14 days in the root, the same span
  in the lock, no package let past by name, no member, workflow, Dockerfile or script with
  a setting of its own).
- **Still failing on purpose, from Head 36:**
  `test_no_listing.py::test_no_listing_call[workers/assay_workers/package_store.py]`.

## Head 39 (pull request #47, commit `a9abac8`)

Head 39 (temporary packages, slice 3, part 1: who may read a ready package; migration `0038`) on `head-39`

**3. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **Slice 3 in two heads**, the control first. This head can be deployed with nothing
   using it.
2. **No new route, and no caller's list changes.** A package's read is asked for on the
   worker's existing route and issued to the caller whose one access is `worker`. So the
   stack's `TSS_CALLERS`, the API's resource policy, every IAM policy and API Gateway are
   as they were. **The other way, for the owner:** name `case_read` in the worker's entry.
   The program refuses worker access combined with any other (`tss.check_callers`), and I
   did not loosen that check.
3. **The session is by the package's prefix, not by each file's key.** Twelve keys of two
   IDs each do not fit a session policy's 2,048 characters with room to spare, and how full
   STS's packed form would be is not known. A ready package's prefix holds clean files
   only. The worker's session for a document names exact keys; this one cannot.
4. **`s3:GetObject` alone, no version by ID**: a cases bucket keeps no versions, and an
   upload link signs the registered size and SHA-256, so whatever is at a file's key is the
   content that was registered. Part 2's worker checks the SHA-256 of what it reads.
5. **The lookup answers with a tenant and nothing else**: not the files.
6. **`app_tenant` updates `ended_at` only** (a document's grant table gives it UPDATE on
   every column).
7. **A document's claim does not count packages' grants yet.** Nothing claims one, and
   the document pipeline then does not depend on `0038` being in. It changes with part 2.
8. **The worker's database role gets nothing.** What a package's read writes, and under
   which binding, is part 2's.
9. **No positive control in AWS in this head.** The probe holds no package grant, so it
   shows three refusals. The fixture package and the read come with part 2.

**4. Widenings, each for the owner's decision.**

| # | What | Who |
| --- | --- | --- |
| 1 | **The access `case_read`: the first session that reads a cases bucket.** One package's files (read), its text object (read and write), the tenant's key. Issued only against a live grant of a ready package | The worker task's role, on `/resolve-worker` |
| 2 | `package_grants`: SELECT and INSERT, own tenant's rows; UPDATE of `ended_at`; no DELETE | `app_tenant` |
| 3 | SELECT on five columns of `package_grants` (with a read policy) and on `packages.id` | `pipeline_lookup` |
| 4 | EXECUTE on `pipeline.package_grant` | `tss` |
| 5 | The worker's route reads a second request: a package's ID and a token | The storage service |
| 6 | The storage service's log line names a package's ID and the access for such a request | Whoever reads that log; IDs only |
| 7 | New refused calls in the isolation run: `case_read` by name (twice), a package's read on the worker's route by the runner (once), and three by the probe | The runner's and the worker task's roles |

No master role, no view in schema `platform`, the worker's database role and the tenant
role's own policy are untouched. **Until something writes a grant, no such session can be
issued**: the lookup has no row to answer with.

**5. The existing assertions it changed** (each a list that grows for the new table,
function or access; none loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| R1 | `pgtest.py` | `HEAD_REVISION = "0037"` | `"0038"` |
| R2 | `test_db_security.py`, the forced-RLS test | `len(TENANT_TABLES) == 47` | `== 48` |
| R3 | `test_db_security.py`, the privilege matrix | - | `package_grants` leaves the tables `app_tenant` reads and writes at table level, and is `{SELECT, INSERT}`: its UPDATE is by column |
| R4 | `test_db_step6.py`, `FUNCTIONS` | the lookup functions | and `"package_grant": "tss"` |
| R5 | `test_db_step6.py`, the lookup owner's columns | `packages`: `tenant_id`, `status`, `created_at`, `emptied_at` | and `id`; `package_grants` is a new entry, five columns |
| R6 | `test_db_migration_0037.py`, `test_both_tables_are_under_forced_row_level_security_and_no_other_role_has_them` (Head 36's own) | the lookup owner is refused `created_by`, `reason`, `ended_at` and `id` of `packages` | refused the first three: `id` is readable since `0038`, by which the new lookup finds a grant's package |
| R7 | `test_tss_policies.py`, `test_requestable_access_is_every_access_but_the_workers` | every access but `worker`, `case_upload`, `case_remove` | and but `case_read` |
| R9 | `test_cases_bucket.py`, `test_no_session_policy_of_today_names_a_cases_bucket` | run for every access but `case_upload` and `case_remove` | and but `case_read`, whose policy is held by `test_package_grants.py` |
| R10 | `test_stale_vectors.py`, `test_no_other_kind_of_sessions_policy_removes_a_vector` | every access's policy but the cleanup's and the worker's has no `DeleteVectors`; a package's two are built by `package_session_policy` | the same assertion, with `case_read`'s policy built by `package_read_policy` |
| R8 | The worker probe's count, six places (`CHECKS` in `test_worker_probe.py`, and the sums in `_stage4a`, `_stage4b`, `_signature`, `_stamps`, `_older_method`) | 204 | 207 |

- Test setup extended, no assertion changed: the probe tests' stand-in for the storage
  service answers a package's read (`FakeTss.resolve_package_worker`, and the "down" one).
- **Still failing on purpose, from Head 36:**
  `test_no_listing.py::test_no_listing_call[workers/assay_workers/package_store.py]`.

## Head 40 (pull request #48, commit `97a44b2`)

Head 40 (temporary packages, slice 3, part 2a: the worker's database session bound to one package; migration `0039`) on `head-40`

**3. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **Part 2 in two heads again**, the database first. It can be deployed with nothing
   using it, and what the least-trusted writer may do is settled before any code reads a
   file.
2. **The document's functions are not touched** (`bind_worker`, `bound_tenant`,
   `bound_document`, `bound_attempt`): a package has three functions of its own. The two
   lookups gain a branch in place. So every existing policy reads exactly as it did.
3. **Where a session holds both settings, the document wins**: the package's branch
   answers only while `app.worker_grant` is empty. The other way round would have needed
   the document's functions changed.
4. **No new usage job**: a package's calls are the ingest job's, told apart by
   `package_id`. A job of its own would need the usage policy and the usage totals view
   changed. **For the owner:** Billing then counts a package's calls under Ingest.
5. **The read's record is counts in columns, not a JSON detail.** A JSON column could hold
   text; the worker is the role a parser exploit would hold.
6. **`app_tenant` may write a read's record too** (SELECT and INSERT; no UPDATE, no
   DELETE): a task that died, or whose package was withdrawn while it read, cannot write
   its own, and the pipeline's release step then does.
7. **The other lookups answer a package's session with nothing**
   (`worker_text_version`, `worker_embed_model`, `worker_envelope_type`): none is needed
   to read a package.
8. **The downgrade is refused by the database while a usage row names a package**:
   `migrator` sees no tenant's rows, so the downgrade first adds a check that no row names
   one, which PostgreSQL validates over every row, and drops it again.
9. **How the task learns its package's files is left to part 2b, and not by a lookup.**
   A lookup for it would let the lookups' owner read six more columns of
   `package_files`, which Head 36's own test refuses it ("and no other"). I built it, saw
   that test fail, and took it out again: the guard stands. Part 2b is to hand the task
   its files' IDs, kinds, sizes and digests with its package ID and token, from the
   pipeline's claim step, which reads them as the tenant's role already. **The other way,
   for the owner:** the lookup, with that assertion changed.
10. **Three probe checks, all refusals or "none"**: the probe holds no package grant. The
   positive control needs the fixture package, which comes with part 2b.

**4. Widenings, each for the owner's decision.**

| # | What | Who |
| --- | --- | --- |
| 1 | EXECUTE on `pipeline.bind_package_worker`, `bound_package_tenant` and `bound_package` | `app_worker` |
| 2 | `pipeline.worker_model()` and `pipeline.worker_limits()` also answer a session bound to a ready package: that tenant's selected ingest model (the eight values a document's session gets) and its page limit | `app_worker` |
| 3 | INSERT on `ai_usage.package_id`, and one more policy on `ai_usage`: a row for the bound package and its tenant, with no document | `app_worker` |
| 4 | INSERT on eleven columns of `package_reads`, for the bound package; no read | `app_worker` |
| 5 | `package_reads`: SELECT and INSERT, own tenant's rows. `ai_usage.package_id` under the table grants it holds | `app_tenant` |
| 6 | Once something reads a package: its calls, tokens and cost are in the usage totals under the ingest job, as numbers | Both master roles |
| 7 | Three more statements in the isolation run's probe: two reads of what the session is bound to, and one refused bind | The worker task's role |

`pipeline_lookup` gains no column: what the new functions read was granted by `0037` and
`0038`. No master role and no view in schema `platform` has `package_reads` or
`ai_usage.package_id`. **Until something writes a grant, no session can be bound to a
package.**

**5. The existing assertions it changed** (each a list that grows for the new table,
column or function; none loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| D1 | `pgtest.py` | `HEAD_REVISION = "0038"` | `"0039"` |
| D2 | `test_db_security.py`, the forced-RLS test | `len(TENANT_TABLES) == 48` | `== 49` |
| D3 | `test_db_security.py`, the privilege matrix | - | `package_reads` leaves the tables `app_tenant` reads and writes at table level, and is `{SELECT, INSERT}` |
| D4 | `test_db_step6.py`, `FUNCTIONS` | the lookup functions | and `bind_package_worker`, `bound_package_tenant`, `bound_package`, each for `app_worker` |
| D5 | `test_db_worker.py`, `test_app_worker_column_grants_are_exactly_these` | `("ai_usage", "INSERT")` ends `"duration_ms"` | and `"package_id"`; `("package_reads", "INSERT")` is a new entry, eleven columns |
| D6 | The worker probe's count, six places (`CHECKS` in `test_worker_probe.py`, and the sums in `_stage4a`, `_stage4b`, `_signature`, `_stamps`, `_older_method`) | 207 | 210 |

- **Still failing on purpose, from Head 36:**
  `test_no_listing.py::test_no_listing_call[workers/assay_workers/package_store.py]`.

## Head 41 (pull request #49, commit `e6ea002`)

Head 41 (what was read from a package is removed with it: the access `case_text_remove`) on `head-41`

**2. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **A session of its own, and `case_remove` untouched.** The other way was to let
   `case_remove` also delete the text key. Three existing assertions say that session
   deletes under its package's prefix and lists exactly that prefix; changing them would
   loosen a check on something that exists.
2. **One exact key, no pattern**, and a listing for exactly that key.
3. **The same two callers as `case_remove`**, since they do the removal together.
4. **`objects_removed` includes the text object**; no new key in the audit row, so the
   three existing assertions on that row's whole detail stand as they are.
5. **Asked for at every removal, read or not**: the removal does not know whether a
   package was read, and asking costs one more session and one listing a package.
6. **The isolation run writes nothing for it**: no session the tests can hold writes
   under `text/`. The positive control is S3's answer to the listing of its own key and to
   the removal of a key that is not there.

**3. Widenings, each for the owner's decision.**

| # | What | Who |
| --- | --- | --- |
| 1 | **The access `case_text_remove`: the second session that deletes an object for good.** One key of one package (`text/{package}.json`), and a listing for exactly that key | The sweeper's and the cases function's roles, as callers of the storage service |
| 2 | The same, for the two isolation test tenants only | The isolation runner |
| 3 | The storage function's `TSS_CALLERS` names the access for those three callers | The stack's program |
| 4 | New calls in the isolation run, in each test tenant: one listing and one removal that are answered (of a key that is not there), and thirteen that must be refused | The runner's role, with tenant sessions |

No IAM policy changes (each caller already may call `/resolve`), no tenant stack changes
(the tenant role's template already reaches its cases bucket, and a session policy only
narrows it), no database change.

**4. The existing assertions it changed** (each a list that grows for the new access; none
loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| X1 | `test_package_access.py`, `test_no_other_access_has_a_package_policy_and_these_two_have_no_other` | `set(PACKAGE_ACCESS) == {CASE_UPLOAD, CASE_REMOVE}` | and `CASE_TEXT_REMOVE` |
| X2 | `test_tss_policies.py`, `test_requestable_access_is_every_access_but_the_workers` | every access but `worker`, `case_upload`, `case_remove`, `case_read` | and but `case_text_remove` |
| X3 | `test_tss_tenant_limit.py`, `test_the_dev_stack_names_two_test_tenants_and_the_program_limits_the_runner_to_them` | the runner's seven accesses in the program | and `case_text_remove` |
| X4 | `test_infra_packages.py`, `test_each_caller_may_ask_for_exactly_these_sessions` | the sweeper: `pipeline`, `vector_cleanup`, `case_remove`; the cases function: `case_remove` | each and `case_text_remove`. The four other callers are as they were |

- Test setup extended, no assertion changed: the package tests' stand-in for the bucket
  answers `package_text_remover`.
- The tests that run once for each access bound to a package now also run for the new one
  (what it reads, what it reaches of the archive, what the tenant role's template allows).
- **Still failing on purpose, from Head 36:**
  `test_no_listing.py::test_no_listing_call[workers/assay_workers/package_store.py]`. This
  head adds a second listing to that same file, in one function (`_listed` of the text
  remover): for exactly one key.

## Head 42 (pull request #50, commit `322765c`)

Head 42 (the task that reads a ready package into its text object) on `head-42`

**2. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **The tenant's page limit holds the package as a whole**, a picture counting as one
   page, and so does the platform's (`textMaxPages`). The other reading was a limit for
   each file.
2. **The attempt's cost cap (`attemptCostCap`) holds one read of one package.**
3. **The card's number and the address are not kept from a barcode.** The name across a
   package needs the name; the dates cost nothing to keep and serve the check on an
   expired document. A number would be one more sensitive value in an object, for no check
   that exists.
4. **A barcode is looked for in a picture only.** The back of an ID uploaded as a PDF is
   read for its text like any PDF, and says `not_a_picture_file`. A known limit, below.
5. **A file that is not there is the task's failure, not `file_mismatch`.** A reading
   session may not list, so S3 answers a refusal for a key it has not got: the same answer
   as a session that is refused. The task fails loudly (its alarm), and its row says
   `read_failed` if the package is still ready.
6. **A sandbox child that does not end well ends the whole read** (`page_unreadable`), the
   barcode's child included, with its ERROR line: either is what a broken file looks like,
   and what an attack on a parser looks like. A child that cannot be started is the
   task's fault, and no verdict is written on the package.
7. **The kind check is a note and refuses nothing.** A heading that names another form
   than the person chose may be a slip, or a form whose title the rules do not know.
8. **A usage row's page number runs across the package**, in the order the files are read
   (the kinds' order, then by ID), since a package's row names no file.
9. **`text.py` was changed as little as would serve**: `read_one` and `send_to_textract`
   are the former private functions with who records a page as an argument, and the
   former names call them. No test of the text step changed.
10. **The task's exit status is as a document's**: 0 when the read ran, whatever its
    outcome; 3 when no live grant of a ready package matched; 1 otherwise.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | **The pictures and the drawn pages of a draft package go to Textract**, as a document's failing pages do: as bytes, through the VPC's endpoint, with the worker task's existing permission. New content for an AI service: photographs of pay stubs and of IDs. **No face is located, cropped, measured or compared, and no image goes to a Claude model** | The worker task's role. Only once something starts the task |
| 2 | The text of a package's files, and a license's name and dates, in one object under `text/` in the tenant's cases bucket, under the tenant's key. Removed with the package (Head 41) | The reading session (Head 39) |
| 3 | A new use of what Heads 39 and 40 gave: the worker asks for the reading session, binds its database session to a package, and writes `ai_usage` and `package_reads` rows for it | The worker task |
| 4 | Three more values the task may be started with (`WORKER_COMMAND=package`, `PACKAGE_ID`, `PACKAGE_FILES`). No task definition changes: they are a run's own overrides | Whatever will start the task (nothing yet) |

No grant, no IAM, endpoint, bucket or key policy, queue or topic changes. No read path:
nothing serves the text object or the record of a read yet.

**4. The existing assertion it changed** (a list that grows; none loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| W1 | `test_worker_billed.py`, `test_the_line_is_written_where_each_usage_row_is_written_and_nowhere_else` | `billed_call(` is written in `ask.py` (1), `billed.py` (1), `embed.py` (1), `probe.py` (3), `text.py` (1) | and `package_read.py` (1): the Textract page of a package's read, beside its usage row |

- No other list had to grow: no table, column, route, setting or access is new.
  `text.py`'s own tests pass unchanged.

## Head 43 (pull request #51, commit `671a387`)

Head 43 (values from a draft package's files that are forms) on `head-43`

**2. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **Three kinds are read for values**, the three whose forms code's checks read. The
   envelope itself and a file of kind `other` are text for whoever analyses the package;
   the back of an ID gives its barcode's values in code (Head 42). The other reading was a
   general form's values for every file, which code's checks do not use.
2. **The person's choice of kind decides the form, also where the kind check says
   `differs`.** Nothing reads a file as another form than the person chose. A known limit,
   below.
3. **The values are in the text object, not in the database.** No table, no grant, and
   they are removed with the package (Head 41) by what exists.
4. **A sensitive value is masked in the object, and no quote is kept.** Narrower than a
   document's fields object, which holds both whole under the tenant's key.
5. **A model that cannot be reached is the task's failure**: Bedrock busy for five
   minutes, or refusing the task. Nothing is written but the usage rows of the calls that
   did return, and the row says `read_failed` if the package is still ready. The other
   way was a text object without values, which would read as a package whose forms had
   none.
6. **No usable ingest model fails the read by name, only when a form file has text.**
7. **The asking is a module of its own, handed to the read.** Head 42's source test (the
   read imports nothing that asks a model) stands as it is.
8. **The usage step is `package_extract`**, apart from `package_text` (Textract) and from
   a document's `extract`.
9. **No sensitive value of a package is unmasked.** A document's attempt stores a
   reference number whole where the document already stores it whole; a package's
   read does not.
10. **The field threshold, the cost cap and the default date order are the stack's own**
    (`fieldConfidenceThreshold`, `attemptCostCap`, `defaultDateOrder`), as for a document.
11. **No new measurement.** The request is the extract step's own, and Head 37 measured
    it on what Textract read from the made-up photographs (the pay stub and the front of
    the ID). Nothing was billed for this head.
12. **`extract.py` and `ask.py` were changed by moving code, not by changing it.** No test
    of the extract step, the signers step, the split step or the probe changed.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | **The text of a draft package's application, pay stub and front of an ID goes to the tenant's selected ingest model**, through the VPC's Bedrock endpoint, with the worker task's existing permission. That includes text Textract read from photographs of pay stubs and IDs. **Text only: no image goes to a Claude model.** The third-party gate is unchanged | The worker task's role. Only once something starts the task |
| 2 | Extracted values in the package's text object, under the tenant's key in its cases bucket: names, dates, amounts, addresses whole; a sensitive value as its last four characters. Removed with the package | The reading session (Head 39) |
| 3 | A new use of what migration `0039` gave: `ai_usage` rows for a package's model calls, and `pipeline.worker_model()` asked by a session bound to a package | The worker task |
| 4 | Three counts more in a `package_reads` row (`fields`, `fields_flagged`, `model_calls`). The columns exist since `0039` | The worker task |

No grant, no IAM, endpoint, bucket or key policy, queue or topic changes. No read path:
nothing serves the text object, the values or the record of a read yet.

**4. The existing assertions it changed** (lists that grow; none loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| W1, again | `test_worker_billed.py`, `test_the_line_is_written_where_each_usage_row_is_written_and_nowhere_else` | `billed_call(` is written in `ask.py` (1), `billed.py` (1), `embed.py` (1), `package_read.py` (1), `probe.py` (3), `text.py` (1) | and `package_extract.py` (1): a package's model call, beside its usage row |
| V1 | `test_package_read.py` (Head 42's own), `test_every_reason_a_read_can_fail_for_is_a_code_the_database_takes` | `len(REASONS) == 10` | `== 11`, and `"no_ingest_model"` is among them |

## Head 44 (pull request #52, commit `c5dca3a`)

Head 44 (what starts a ready package's read: the sweeper, a second state machine, the claim; migration `0040`) on `head-44`

**2. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **The sweeper alone starts a read.** The function that records scan verdicts handles
   outside events and gains nothing. The cost: up to five minutes between a package
   becoming ready and its read starting. **Not built, for the owner's decision:** that
   function sending the job itself at the verdict that makes a package ready (its role's
   `sqs:SendMessage` on the ingest queue, the queue's policy and the SQS endpoint's
   policy).
2. **A state machine of its own**, not a branch of the documents'. No preview can be made
   now, so the deployed document pipeline is left exactly as it is.
3. **The lookup reads nothing of `package_reads` or `package_grants`.** Whether a ready
   package was read is decided in the tenant's own session. So the lookup's owner gains no
   column, and a tenant with a ready package is looked at on every sweep until the package
   ends, read or not.
4. **Three tries, then `read_failed`**, written by the sweeper as the tenant's own role
   (the grant of `0039`: "for a read whose task died before it could").
5. **A task that never started counts as a try.** A document's execution waits for
   Fargate capacity without limit; a package has no record of whether its task started, so
   three failed starts end as `read_failed`. A known limit, below.
6. **The try's number is in the execution's name**, so a job delivered twice, or queued
   again while the execution waits for a slot, starts nothing new.
7. **A suspended tenant's packages wait**: the sweep sends nothing and gives nothing up,
   and the starter holds a job that was already queued.
8. **The claim checks the list as the task will** (`package_job.files_from`), so a list
   the task would refuse fails the claim and not the task.
9. **A ready package with a file that is not clean is not read** (it cannot happen through
   the code): the claim stops and logs an ERROR.
10. **The ingest queue carries both kinds of job.** A second queue would be one more
    resource, policy and endpoint statement for the same sender and reader.
11. **The sweeper's existing queue type was not changed** (existing test stand-ins are
    typed by it): a package's job is sent by a method of its own, `send_reads`.
12. **No fixture package and no probe positive control in this head.** Next.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | `states:StartExecution` on the packages state machine (statement `StartPackageReads`) | The starter function's role |
| 2 | The Step Functions endpoint's policy admits the starter's role for that state machine (statement `StartPackageReads`). The endpoint's other two statements are as they were | The VPC's `states` endpoint |
| 3 | A second state machine with the document state machine's role: it may invoke the steps function and run the worker task, as that role always could. No change to the role's policy | The state machine role |
| 4 | EXECUTE on `pipeline.tenants_with_ready_packages()` (migration `0040`): tenant IDs only | `app_tenant` (the pipeline's Lambdas) |
| 5 | A new use of the ingest queue: the sweeper sends a package's job (two IDs) with the permission it holds | The sweeper |
| 6 | The steps function makes and ends a package's grant, and hands the task the token and the list of files by ID. The token is visible where a document's is (the execution's history, the task's description, CloudTrail) and is dead once the grant ends | The steps function; whoever can read those |
| 7 | The sweeper writes a `package_reads` row (`failed`, `read_failed`) for a read given up, under the grant of `0039` | The sweeper, as `app_tenant` |
| 8 | **From this head's deploy the widenings of Heads 42 and 43 take effect**: a ready package's pictures and drawn pages go to Textract, and the text of its application, pay stub and ID front to the tenant's ingest model | The worker task |
| 9 | One new stack output, `pipeline_packages_state_machine_arn`; one new variable of the starter, `PACKAGE_STATE_MACHINE_ARN` | - |

No change to the tenant role, any bucket, key or queue policy, the worker task's role, the
steps or sweeper function's role, or any tenant stack.

**4. The existing assertions it changed** (lists that grow; none loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| M1 | `pgtest.py` | `HEAD_REVISION = "0039"` | `"0040"` |
| M2 | `test_db_step6.py`, `FUNCTIONS` (the lookup functions and who may execute each) | ends `"bound_package": "app_worker"` | and `"tenants_with_ready_packages": APP_TENANT` |
| M3 | `test_pipeline_log_tenant.py`, `test_no_pipeline_function_names_a_tenant_in_a_log_line_by_hand`, the modules that use `tenant_fields(` | `cases.py`, `companion_data.py`, `scan.py`, `stale_vectors.py`, `starter.py`, `steps.py`, `sweeper.py` | and `package_reads.py` |

- The same test's count of places that write a tenant's ID by hand is unchanged
  (`runtime.py` 2, `starter.py` 1): the new execution's input is made from the job itself.
- No list of the lookup owner's columns grew: it gained none.

## Head 45 (pull request #53, commit `7039e17`)

Head 45 (the name across a package; a package's text object as an analysis's documents) on `head-45`

**2. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **No new finding code.** The barcode's name is one more place of the existing name
   check, so there is no migration, and a stored document's analysis is as it was.
2. **Only the name is compared from the barcode.** Its date of birth and its expiry date
   are in the text object and are not facts. Comparing the birth date with the front's
   and the application's, and reading the expiry for "the document has expired", are
   small and are not what was asked: for the owner to say.
3. **A name the card says was cut short is not compared**: it would differ from the whole
   name for no reason. Nothing says so on a page yet.
4. **The pages of an ID's front and back are both looked at for a machine-readable
   zone.** An ID card's zone is on its back.
5. **The check's version is not raised** (`CHECK_VERSION` stays 2): no analysis of a
   stored document changes, and no analysis of a package exists yet. To be raised with
   the route that makes one.
6. **A place's words for the barcode are what the barcode says**, since no page prints
   them. The statement says "the barcode on page N". The page that shows a package's
   commentary must not call them quoted words of the page: for item 6.
7. **`docs_of` refuses an object whole for its shape, and leaves out a field singly.**
8. **A file's place in the analysis is its place in the text object** (the kinds' order,
   then by ID), since a package's file has no name to sort by.

**3. Widenings: none now.** Nothing calls the module. **With the route that analyses a
package** (item 6), for the owner's decision then: the name a license's barcode gives can
stand in a commentary's finding, for tenant admins and users of that tenant.

**4. The existing assertions it changed: none.** The engine's own tests pass unchanged.

## Head 46 (pull request #54, commit `54ed6f3`)

Head 46 (the API's three sessions for a draft package; migration `0041`) on `head-46`

**2. Decisions I made** (no dialog was open: the narrower and safer way each time).

1. **A list of their own** (`PACKAGE_RECORD_ACCESS`), not beside `case_upload` and
   `case_remove`: an existing test holds that no session of that list reads an object, and
   it stays as it is.
2. **A commentary's session is bound to its package, not to one analysis.** Within one
   tenant and one package it can read another analysis of the same package. Binding it to
   one object would need another value in every request to the storage service.
3. **A commentary and a summary outlive the package's readiness**: their period is the
   tenant's own for each (up to 13 months), and the files' is days. So those two sessions do
   not ask whether the package is ready.
4. **Two sessions and not one** for the two outputs.
5. **The reserved ID** gets the isolation runner's own keys, for the two test tenants only.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | **The API may read what was read from a ready package**: its page texts and its values, a sensitive one as its last four characters in the values and whole in the page's text, as a document's text object holds it | The API's role, through the storage service |
| 2 | The API may read and write a package's commentaries | The same |
| 3 | The API may read and write a package's Envelope summaries | The same |
| 4 | EXECUTE on `pipeline.package_is_ready` (migration `0041`) | `tss` |
| 5 | The isolation runner may ask for the three, for the two test tenants only. It leaves two objects of fixed words in each test tenant's cases bucket | The isolation runner |

No IAM role or policy, endpoint, bucket or key policy, queue or tenant stack changes.

**4. The existing assertions it changed** (lists that grow; none loosened).

| # | Where (`tests/unit/`) | Was | Is |
| --- | --- | --- | --- |
| N1 | `pgtest.py` | `HEAD_REVISION = "0040"` | `"0041"` |
| N2 | `test_db_step6.py`, `FUNCTIONS` | the lookup functions | and `"package_is_ready": "tss"` |
| N3 | `test_infra_packages.py`, `test_each_caller_may_ask_for_exactly_these_sessions` | `"api": ("read", "upload", "chat", "case_upload")` | and `"case_text_read"`, `"case_commentary"`, `"case_summary"` |
| N4 | `test_package_text_removal.py`, `test_the_program_gives_the_text_removal_...` | the program has `access=("read", "upload", "chat", "case_upload")` for the API | the API's list is exactly those four and the three new ones |
| N5 | `test_tss_tenant_limit.py`, the runner's accesses | end with `case_text_remove` | and the three |
| N6 | `test_tss_policies.py`, `test_requestable_access_is_every_access_but_the_workers` | every access less five | less those five and the three |
| N7 | `test_cases_bucket.py`, `test_no_session_policy_of_today_names_a_cases_bucket`, the accesses it covers | every access but the package-bound ones | and but the three, which `test_package_records.py` holds |
| N8 | `test_stale_vectors.py`, `test_no_other_kind_of_sessions_policy_removes_a_vector` | builds each access's own policy | and the three's, with the same assertion |

## Head 47 (pull request #55, commit `b5ef0c3`)

Head 47 (Contract Analysis on a draft package, the API; migration `0042`) on `head-47`

**2. Decisions I made** (the narrower and safer way each time).

1. **An envelope type is refused with a package** (`envelope_type_not_for_package`). The
   forms inside a draft envelope are not told apart, so every form of the type would read
   "not found".
2. **The check's version stays 2.** Nothing changed for stored documents. An analysis of a
   package is told by its `package_id`.
3. **A tenant user gets 404, not 403**, for an analysis of a package: it is not said to exist.
4. **The commentary can be read after the package has ended**: its period is its own.
5. No new measurement: no word sent to a model changed.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | **Every page's text of a package's files goes to the tenant's Contract Analysis model**: the draft envelope, the application, the pay stub, and what OCR read of an ID, its number included. Text only, never an image, a file name, a kind or the barcode's values. The third-party gate is unchanged | The tenant's allowed model |
| 2 | `POST /analyses` with a package; the analysis of one in `GET /analyses` and `GET /analyses/{id}`, with `package_id` and `barcode` | Tenant admins, own tenant |
| 3 | `analyses.package_id`, by the table grant it holds | `app_tenant` |
| 4 | The audit row's detail gains the package's ID | Both master roles, as every audit row |

**4. The existing assertion it changed**: `tests/unit/pgtest.py`, `HEAD_REVISION`, `"0041"`
to `"0042"`. No other. Generated: `portal/src/api/openapi.json`, `schema.d.ts`.

## Head 48 (pull request #56, commit `c47a25f`)

Head 48 (the Envelope summary of a draft package, the API; migration `0043`) on `head-48`

**2. Decisions I made** (the narrower and safer way each time).

1. **A package's summary is kept and a document's is not**, because only the cases bucket can
   delete one.
2. **A summary that could not be stored is not shown** (`record_not_stored`), as for a
   commentary. The call is recorded and its cost shown.
3. No new measurement: no word sent to a model changed.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | The page texts of a draft envelope go to the tenant's summary model, as a stored document's do | The tenant's selected model |
| 2 | **A summary's words and its quotes are stored** under `summary/` in the tenant's cases bucket, under the tenant's key | The API's `case_summary` session |
| 3 | `POST /summaries` with a package; `GET /summaries/{id}` gives a package's summary back | Tenant admins, own tenant |
| 4 | `envelope_summaries.package_id`, `result_key`, by the table grant it holds | `app_tenant` |
| 5 | The audit row's detail has the package's ID in place of a document's | Both master roles, as every audit row |

**4. The existing assertions it changed** (lists that grow for the new columns; none
loosened): `tests/unit/pgtest.py`, `HEAD_REVISION`, `"0042"` to `"0043"`; and
`test_db_migration_0036.py`, `test_what_the_revision_freezes_is_what_the_models_say`: the
columns of `envelope_summaries` were fifteen and are those and `package_id` and
`result_key`; its text columns were `status` and `error_code` and are those and `result_key`,
with a new line that the database holds that key to the package's and the summary's IDs (so
still no column can hold a word of a summary). Portal: two lines of the page tolerate a record with no document;
generated: `openapi.json`, `schema.d.ts`.

## Head 49 (pull request #57, commit `5ecd0b3`)

Head 49 (a draft's commentary and Envelope summary are removed when their period is over, and seen gone; migration `0044`) on `head-49`

**2. Decisions I made** (the narrower and safer way each time).

1. **The rows stay**, with their counts and codes: no role is given DELETE. The plan's
   removal of the rows is not built.
2. **Two removal sessions, not one**, so that no session reaches both kinds.
3. **Which records are past their period is the sweeper's judgement**, from the tenant's
   rows. The storage service does not check it: a sweeper's session can remove any record of
   that kind of that package.
4. An object whose database row could not be written is not found by the sweep. The bucket's
   own 400-day rule removes it.
5. The older `/settings/retention/effect` is unchanged: it counts every summary's record, a
   stored document's too. The new route counts what is really kept.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | Two storage sessions, each `s3:DeleteObject` and `s3:ListBucket` under one package's one prefix of the cases bucket. **A delete there is final** | The sweeper; the isolation runner, for the two test tenants |
| 2 | UPDATE of `tenants.commentary_retention_days`; SELECT and INSERT on `record_removals` | `app_tenant`, own tenant |
| 3 | EXECUTE on `pipeline.tenants_with_records_past_period()`: tenant IDs only | `app_tenant` |
| 4 | SELECT on five columns of `analyses` and of `envelope_summaries` (IDs, a time, the key), three of `record_removals`, two periods of `tenants` | `pipeline_lookup`, which cannot sign in |
| 5 | The new period, a number of days, under the SELECT on the whole of `tenants` they hold since `0001`. No route or view shows it | `platform_reader`, `platform_writer` |
| 6 | The four routes above; `removed_at` on an analysis and a summary | Tenant admins; `removed_at` only where there is one |
| 7 | The audit action `package_records_removed`, and `retention_changed` with the rule `commentary` | Both master roles, as every audit row: counts and days |

No IAM policy, endpoint, bucket, key or queue changes: the tenant role and the endpoint
admit both actions on a cases bucket since the slice that made it.

**4. The existing assertions it changed** (each a list that grows; none loosened). **Two
to look at (F): `test_db_limits.py`, because you asked for that confirmation, and
`test_api_summaries.py`, because it holds that nothing delivers a summary.**

| Where (`tests/`) | Was | Is |
| --- | --- | --- |
| `unit/pgtest.py` | `HEAD_REVISION = "0043"` | `"0044"` |
| `unit/test_db_security.py` | 49 tenant tables; the matrix; the tenant's updatable columns of `tenants` | 50; and `record_removals: {SELECT, INSERT}`; and `commentary_retention_days` |
| `unit/test_db_step6.py` | the lookup functions; the lookup role's columns | and `tenants_with_records_past_period`; and the columns of widening 4 |
| `unit/test_infra_packages.py`, `test_tss_tenant_limit.py` | who may ask for what | and the two, for the sweeper and the runner |
| `unit/test_package_text_removal.py` | the sweeper's access list as one line, ending `"case_text_remove")` | the same four in the same order, then the two |
| `unit/test_tss_policies.py`, `test_cases_bucket.py`, `test_stale_vectors.py` | the accesses named with a package | and the two |
| `unit/test_pipeline_log_tenant.py` | the modules that name a tenant in a log line | and `record_retention.py` |
| **F** `unit/test_db_limits.py`, `test_the_lookup_owner_reads_four_columns_of_tenants_...` | `pipeline_lookup` reads `id`, `max_pages`, `max_pages_ceiling`, `extraction_model` of `tenants` | renamed `..._six_columns_...`: and `summary_retention_days`, `commentary_retention_days`, two whole numbers. Every other column is still tried and refused |
| **F** `unit/test_api_summaries.py`, `test_nothing_delivers_a_summary` | three routes have "summar" in their path | and `GET /settings/retention/kept-summaries/effect`: a count, for Settings. The line that no path speaks of delivering, sharing or a signer is as it was |
| `unit/test_api_package_analysis.py`, `test_only_the_tenants_role_has_the_new_column_...` | `app_tenant` alone holds `analyses.package_id` | and `pipeline_lookup`, SELECT (widening 4) |

`test_cases_bucket.py`'s check that a session policy of the archive bucket names no cases
bucket leaves the two out, as it does the other package sessions; their own policies are
held word for word in `tests/unit/test_record_retention.py`.

## Head 50 (pull request #58, commit `2e5a834`)

Head 50 (the portal: both pages take a draft package, and Settings has the commentary's period) on `head-50`

**2. Decisions I made** (the narrower and safer way each time).

1. **A package is offered only once its files have been read.** One whose read failed says so
   and cannot be chosen.
2. The page asks for a package's state every five seconds, for at most 30 minutes after the
   last thing done there. After that a reload asks again.
3. **`read` says only how the latest read ended**, not why: no reason's code, no page count.
4. The two pages share the block and no text of their own: the test that no sentence of one
   page is a sentence of the other still holds.

**3. Widenings, each for the owner's decision.** Nothing is merged or deployed until
answered.

| # | What | Who |
| --- | --- | --- |
| 1 | `read` on a package's state: one of two words, or nothing | Tenant admins, own tenant |

**4. The existing assertions it changed.** **F: one to look at.**

| Where (`portal/src/pages/`, and as named) | Was | Is |
| --- | --- | --- |
| **F** `ContractAnalysis.test.tsx`, the page as it opens; `portal/e2e/contractAnalysis.e2e.ts` | No file input for an admin or a user ("no way to add a file") | For an admin one, inside the draft package block; for a tenant user none. No way to add a **document**, which is what the owner removed on 2026-12-27 |
| `retentionPanel.test.tsx`, the period as shown | "Nothing is removed yet." | "This is for summaries of draft packages, which are kept and then removed for good. The words of a stored document's summary are never kept." |
| The same file, what a shorter period removes | asked of `/settings/retention/effect` | asked of `/settings/retention/kept-summaries/effect`, which counts what is really kept |
| `summaryText.test.ts` | "No summary is older than 30 days today, ..." | "No kept summary is older than 30 days today, ..." |
| `EnvelopeSummary.test.tsx`, the earlier summaries | "Counts only. The words of an earlier summary are not kept." | ends "Of a stored document's only the counts are kept." A stored document's still has nothing to open |
| `tests/unit/test_api_packages.py`, a package's keys | nine | and `read` |

Test setup, no assertion: four portal test files and the rendered check's stand-in API answer
`/api/packages`. Generated: `portal/src/api/openapi.json`, `schema.d.ts`.

## Head 51 (pull request #59, commit `4e614f0`)

Head 51 (the portal: the table of stored documents goes from both pages) on `head-51`

**2. Decisions I made** (the narrower and safer way each time).

1. **The button in a document's pane stays**, and opens the page with that one document. You
   said the table goes, and nothing of the button. It is the only way a tenant user can run
   an analysis.
2. **The API still takes 1 to 12 stored documents, and a stored document for a summary.** The
   portal no longer asks for either, except the one from the pane.
3. The range "Last 12 months" went with the table: nothing else used it.

**4. Widenings: none.**

**5. The existing assertions it changed or removed.** **F: all of this table is the table
going. Where a test was about the list itself it is removed with the list; every other one
now begins from the pane's document or from a package and asserts what it did.**

| Where (`portal/src/pages/`, and as named) | Was | Is |
| --- | --- | --- |
| `ContractAnalysis.test.tsx`, the page as it opens | The ready documents listed; the request for them; "No document is chosen yet." | No document asked for or listed; the draft package for an admin; the sentence for a user |
| The same file, running | Two documents ticked; `document_ids` of two; "Analysing the documents." | The pane's document; `document_ids` of one; "Analysing the document." Every refusal's words, the model choice, the cost for an admin only and the late answer are asserted as before |
| The same file, the address | The document taken from the list when it is there | **Removed**: it is always asked for by its ID, which the next test holds |
| The same file, "takes at most 12 documents, and a chosen one can be taken out again" | 12 of 13 ticked | **Removed**: there is nothing to tick. The API's own limit and its test are unchanged |
| `analysisPicker.test.tsx` | Three tests of the list's range (Head 31), one of the no-finding sentence | **The three are removed.** The fourth is `analysisNothingFound.test.ts`, word for word |
| `analysisTypeCheck.test.tsx` | A document ticked | The pane's document. Nothing else |
| `analysisText.test.ts` | `MAX_DOCUMENTS` is 12; "This page analyses ready documents from Ingestion history."; "Analysing the documents." | The first removed; "To analyse a stored document, open it in Ingestion history and choose Contract analysis."; "Analysing the document." |
| `EnvelopeSummary.test.tsx` | A document chosen; `document_id`; "The words of a summary are not kept." | A package chosen; `package_id`; "This summary is kept for your organization's period ...". What stands in the signer's box, and what stands outside it, is asserted as before |
| The same file, "opens the PDF at a source's page" | A source opens the stored PDF | A source names its page, with nothing to open: a package's files are no documents |
| `portal/e2e/contractAnalysis.e2e.ts`, `layout.e2e.ts` | The list, its range and its two ready documents; a tick; a radio button | No list; the pane's document; a package. The two screens "as it opens" are renamed `...-opened` |

## Head 52 (pull request #60, commit `4f37eb7`)

Head 52 (rows of a draft package seeded once in the two test tenants, so the isolation checks ask real rows) on `head-52`

**2. Decisions I made.**

1. **An ended, emptied package, not a ready one.** A ready one would be offered on both pages
   and handed to a worker.
2. So **`case_text_read` still has no positive control in AWS**: it is issued for a ready
   package only. That needs a ready fixture package and an object under `text/`. Not built.

**3. Widenings: none. Existing assertions changed: none.**

## Head 53 (pull request #61, commit `84bc6ea`)

Head 53 (the worker's read of a ready package, tried for real in the isolation run) on `head-53`

**3. Decisions I made.**

1. **Two packages a run, and their rows stay** (nothing is deleted): two rows in `packages`,
   two in `package_files`, two ended grants and one failed read, each run. The two test
   tenants' portals list them among recent packages as withdrawn.
2. **The probe does not try to list the bucket.** No code of the worker's may make a listing
   call (`test_no_listing.py`), and I did not add an exemption. The session policy's unit
   test holds it.
3. No Textract or model call is made for it: it reads no page.

**4. Widenings: none.** The runner has held `case_upload` and `case_text_read` for the two
test tenants since Heads 36 and 46.

**5. The existing assertions it changed.**

| Where (`tests/unit/`) | Was | Is |
| --- | --- | --- |
| `test_worker_probe.py`, `CHECKS` | 210 | 229 |
| `test_worker_probe_older_method.py`, `_signature.py`, `_stage4a.py`, `_stage4b.py`, `_stamps.py`: the same count | `... + 3 + 3 == 210` | `... + 3 + 3 + 19 == 229` |

Test setup: the stand-in storage service takes a package's ID, the runner's
stand-in holds the two accesses, and the stand-in S3 reads a prefix in a policy and can be
asked to delete. One stand-in asserted that every session it is given names a document; it now
leaves the ready package session as it is.

## Head 54 (pull request #62, commit `this branch`)

Head 54 (the forms inside a draft envelope told apart; a package checked against an envelope type) on `head-54`; the previews owed since Head 39

**3. Decisions I made.**

1. **Only what is inside the envelope counts.** A pay stub added beside the envelope is not
   the type's pay stub. The page says so.
2. **The read never fails for this.** With no usable ingest model, or no room under the cost
   cap, the envelope is stored with no `parts`, everything else works, and the type check is
   refused by name.
3. An audit trail inside an envelope is named and not read: a draft has not been signed.
4. The envelope is read apart from the other files, so a role word in one never judges a name
   in another.

**4. Widenings, each for the owner's decision.** Nothing is merged or deployed until answered.

| # | What | Who |
| --- | --- | --- |
| 1 | **Every page's text of a package's envelope also goes to the tenant's ingest model**: one split call (a call for each 40 pages) and one a form. Also for a package made only for a summary | The tenant's own ingest model |
| 2 | Those calls' usage rows, the split's under a step of its own (`package_split`): counts and cost on Billing | Both master roles |
| 3 | The envelope's form types and their fields in the package's text object, removed with it | The worker writes it; the API reads it |
| 4 | The analysis model is told which kinds of form the envelope holds, in the platform's words | The analysis model |
| 5 | A type check on the commentary of a package | Tenant admins |

**5. The existing assertion it changed.** **F: it reverses a refusal of mine from Head 47,
which has not been deployed.**

| Where (`tests/unit/test_api_package_analysis.py`) | Was | Is |
| --- | --- | --- |
| `test_an_envelope_type_is_not_checked_on_a_package` | 409 `envelope_type_not_for_package`, for an ID that is no type's | Renamed `test_an_envelope_type_that_is_not_the_tenants_stops_a_package_too`: 404 `envelope_type_not_found` for the same ID. A new test holds that the tenant's own type is checked |
