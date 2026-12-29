# tests/isolation

Cross-tenant isolation tests against the real AWS account (BUILD_SPEC.md section 6). Not
run in CI.

The TSS and the database are private, so the tests cannot run from a developer's machine.
They run with pytest in a Lambda inside the VPC (`assay-dev-isolation-tests`, deployed only
when stack config `isolationTests` is true). `scripts/run_isolation.py` starts it and
prints the result.

## Running them

The tests need two active business tenants. The development stack uses two permanent
fixture tenants, "Isolation Test A" and "Isolation Test B".

```powershell
uv run scripts/run_isolation.py --tenant-a <tenant id> --tenant-b <tenant id>
```

To save the IDs so the script needs no arguments:

```powershell
pulumi config set isolationTenantIds "<tenant id>,<tenant id>" --cwd infra --stack pilartech/assay-platform/dev
```

The script exits 1 unless every test passed. A skipped test counts as a failure.

**First, the script waits for the endpoint policies.** A VPC endpoint's policy takes some
minutes to take effect after it is set (the Bedrock endpoint's took between 3 minutes 38
seconds and 6 minutes 36 seconds on 2026-11-29, and `test_bedrock.py` failed in between). So
before anything else the script asks the isolation Lambda (`endpoint_policies.py`, the
runner's `endpoint_policies` action) whether the Textract, Bedrock and S3 Vectors endpoints
refuse its role yet, by the endpoint policy's own words. It asks again every 20 seconds, for
at most 15 minutes, says how long each took, and fails without starting anything else if a
refusal has not appeared by then. Usually all refuse at once. While a policy is not in
effect, each question to Textract or Bedrock is an answered, billed call (a Textract page, or
a few Bedrock tokens) with no `ai_usage` row. The tests are unchanged: each makes its call
once and requires the refusal.

The S3 Vectors endpoint (stage 4a) is asked for the settings of an index that does not exist,
in a vector bucket that is no tenant's. The runner's own IAM policy allows that one call, and
the endpoint's policy covers tenant resources only, so the endpoint must refuse it. Until its
policy is in effect S3 Vectors answers that there is no such bucket: nothing is read, and
nothing is billed.

That holds only while no vector bucket of that name exists (stack output
`vectors_endpoint_check_bucket`). So the first thing `run_isolation.py` does, before the
wait, is look for one with the caller's own credentials (a listing of vector buckets by that
name: names only), and it runs nothing if one is there. `scripts/check_deployment.py` looks
too. Nothing in the project can create it: the platform program creates no vector bucket, a
tenant's is named by its tenant ID, and the provisioning role may create tenant vector
buckets only (`test_infra_stage4a.py`).

An endpoint policy that *gains* an allow cannot be seen this way: only the role the allow is
for can show it. Stage 4a adds the embedding model to the Bedrock endpoint's policy for the
worker task's role, so the worker's probe waits there itself: while the endpoint refuses its
embedding call by the policy's own words, it asks again every 20 seconds, for at most 15
minutes, and the script prints how long that took.

Then the script runs these and waits for each (and then two more parts on your own machine:
the Cognito app client checks, and a search of the stack's logs for the model prompt's
marker, below):

1. The isolation test Lambda, which runs the tests in this directory.
2. The provisioning task with its `probe` command (`tss/assay_tss/provision/probe.py`).
   This part has to run as the provisioning role, and only that task can be it.
3. The worker task with its `probe` command (`workers/assay_workers/worker/probe.py`, build
   step 6, second half). Only that task's role may call the TSS's `/resolve-worker` route or
   sign in to the database as `app_worker`, and only a Fargate task shows whether the PDF
   sandbox's confinement holds on Fargate. It checks that:
   - `/resolve` refuses the worker, and `/resolve-worker` refuses an ended, an expired, a
     wrong-attempt and a wrong-token grant;
   - a live grant's credentials read that document's original and are refused another
     document of the same tenant, the other tenant's document, and the tenant's
     `quarantine/` and `derived/` fixtures;
   - an unbound `app_worker` session sees no rows; a bound one sees its one document and may
     not read `users`, the chat tables, `audit_log` or any file name; a session whose grant
     ends while it is connected sees nothing from then on;
   - the sandbox child has no network, no credentials, no AWS or database library, and
     cannot read the parent's environment or memory; it is stopped at the timeout, the
     memory limit and the output limit;
   - the task's main process has exactly CAP_SETUID, CAP_SETGID and CAP_KILL, on a read-only
     root filesystem;
   - for the text step (stage 2): the document's own text object is read, and another
     document's or the other tenant's is refused, to read and to write; writing the stored
     companion file is refused; reading the document's companion upload in the inbox is
     refused, with S3 naming `s3:GetObject` as what the session policy does not allow (the
     grant's row lists that upload, and the TSS gives the worker the PDF's upload only;
     owner, 2026-11-27); a bound session writes its own attempt's `pages` and
     `ai_usage` rows and no other's (row security), can read neither table, sets the content
     pointer for its bound attempt only, and can update no other column of `documents`;
   - the real `text` and `render` jobs run in the sandbox on a synthetic PDF, and a child
     that misbehaves on the page channel is stopped or refused by name;
   - Textract `DetectDocumentText` reads the synthetic page the sandbox drew, with the task's
     own role through the VPC's endpoint; `AnalyzeDocument` and
     `StartDocumentTextDetection` are refused; Textract pointed at a tenant's bucket is
     refused; the document's storage credentials are refused Textract;
   - for steps 6 to 8 (stage 3a; **no tenant content goes to a model: the prompt is fixed
     words**): a bound session learns its tenant's selected ingest model from
     `pipeline.worker_model()` and an unbound one learns nothing; it can read neither the
     catalog nor which models a tenant may use; it writes a part, a field, a signer, a
     signing event and a signature check for its own attempt and for nothing else (row
     security), reads none of the five tables, and cannot write a companion signer; a model
     call's usage row is refused for a model that is not its tenant's, for another attempt
     and without a step; the fields object's version is set with the content pointer for
     its bound attempt only;
   - Bedrock Converse answers a fixed prompt with the task's own role through the VPC's
     endpoint, on the tenant's inference profile, in the request shape the steps will use
     (one strict tool, tool choice `auto`), and the reply is one call of that tool; the
     streaming call, the `global.` form of the profile and the model's bare ID are refused;
     the document's storage credentials are refused Bedrock;
   - (stage 4a) a bound session learns the platform's embedding model and an unbound one
     learns nothing; `InvokeModel` embeds one fixed sentence with the task's own role
     through the VPC's endpoint, and the vector has the size of the tenant's index; the
     streaming call and the document's storage credentials are refused;
   - (stage 4a) with the document's storage credentials one vector is written to the
     tenant's index, under the document's own key; reading it back, querying, deleting a
     vector and reading the index's settings are refused, as is writing to the other
     tenant's index; the task's own role writes nowhere;
   - (stage 4b; owner, 2026-12-01) listing the vectors of its own tenant's index is refused
     too. This is the one listing call in the pipeline's code: it is made once, in one
     function of the probe, to show the refusal, and `tests/unit/test_no_listing.py` names
     that function as its one exemption. With it the probe makes 187 checks.
   - (stage 4a) a bound session writes a `chunks` row for its own attempt and for nothing
     else, and cannot read the table; an embedding call's usage row is refused for any model
     but the embedding model, for another attempt and under any step but `embed`; and `ready`
     or `needs_review` is refused to a session whose document's content pointer does not
     stand at its attempt.
   - (migration 0019; owner, 2026-12-01) a bound session writes a `signature_stamps` row for
     its own attempt and for nothing else (another document, another tenant, another
     attempt), and cannot read the table. The probe's row is an envelope stamp of fixed
     words: no name and no time. With these five the probe makes 192 checks.
   - **A draft package** (2026-12-28): the fixture makes two ready packages of tenant A, new
     on every run, each with one small file in the tenant's cases bucket. Under the first
     one's grant the worker reads that file, and writes and reads that package's one text
     object, and nothing else; a database session bound to it records a read of it and of no
     other. With these nineteen the probe makes 229 checks. Afterwards the script asks the
     isolation Lambda to read the text back with the session the API uses (`case_text_read`),
     which is one line more and none of the 229. `worker_cleanup` withdraws both packages,
     and the pipeline's sweeper removes their files.
   - **What must be refused is refused on objects that are there** (owner, 2026-12-28; the
     first run of the checks for a package's text had been answered "no such key"). The fixture
     makes one ready package of tenant B too, and under its own grant the worker writes that
     package's text: with this one the probe makes 230 checks. Its two refused reads in the
     cases buckets are of the fixture packages' files. Afterwards the isolation Lambda tries
     who may not read each tenant's text object (`worker_fixture.package_text_checks`): the
     session that removes it, a commentary's, a summary's, one for another package's text, and
     each of those three from the other tenant. Then the session that removes it does so and
     sees it gone. The script prints one line for each; they are not in the 230.

   The isolation Lambda also checks (`test_textract.py`) that the Textract endpoint refuses
   its own role, which holds the worker's Textract permission word for word: the endpoint's
   policy is the only thing left to refuse it. Since stage 3a it checks the same of the
   Bedrock endpoint (`test_bedrock.py`), with a fixed sentence and the stack's default
   ingest profile (from the function's environment: no model is named in a test).

   The isolation Lambda prepares its fixture first (`worker_fixture.py`): three documents
   with fixed IDs in the two test tenants, one small object at each one's `originals/` key
   and at its `derived/text/` key (written once, kept by Object Lock), and grants in every
   state. The probe's own document also has a companion upload: a clean `batch_files` row
   and one small object at its inbox key (written once). GuardDuty scans that object the
   first time; its row is committed before it is written and already has a result, so the
   scan function ignores the scan result at INFO and no alarm fires. The probe leaves a
   `pages` row, an `ai_usage` row for each AI call it made, one row in each of the five
   tables of steps 6 to 8 (the signature check is one an attempt: a later run adds none),
   one `signature_stamps` row, one `chunks` row, and the content pointer with the fields
   version, all on its own fixture
   document; and one vector in the first test tenant's index, under that document's key
   (the same key on every run). It
   ends one grant when the probe says it is watching, and clears the grants afterwards. The
   fixture documents are `discarded` between runs, so they show in no history view by
   default, and each has a `start` event, so the pipeline never queues or processes them.

   **Every isolation run costs one Textract page, one small model call and one embedding
   call** (a second model call if the first reply was not one tool call: the probe asks once
   more, as a step will). Each call's `ai_usage` row says what it cost: the stack's price of
   a page, and the tokens Bedrock counted at the catalog's prices for the tenant's model and
   for the embedding model. It also writes three vectors (the probe's, and this Lambda's
   fixture in each test tenant's index), which S3 Vectors bills as storage and writes.

   **The catalog must have the embedding model.** `scripts/seed.py` loads it from stack
   config (`embeddingModel`), after migration `0016`. Without it the probe's "gets the
   embedding model" check fails and nothing is embedded.

   **The fixture tenant must have a usable ingest model.** "Isolation Test A" needs a
   selected ingest model that is available to it and active in the catalog (new tenants get
   the stack's default; the master portal's Models panel shows it). Without one the probe's
   "gets its tenant's ingest model" check fails and no model is called.

4. Here, with your credentials: the portal app clients against Cognito
   (`cognito_clients.py`).
5. Here, with your credentials: **the model prompt's marker is in no log.** The script makes
   a marker for each run (32 hexadecimal characters) and hands it to the worker probe, which
   puts it in its fixed prompt and asks the model to send it back. After the run the script
   searches every log group of the stack for the marker, from the moment the run began. It
   must be in none: no prompt or reply content is logged anywhere. The isolation Lambda is
   never given the marker, and the probe never logs it.

## What they show

Every cross-tenant test runs in both directions (A against B, and B against A).

| File | Shows |
| --- | --- |
| `test_storage.py` | A tenant's TSS-issued credentials work on its own bucket, key, vector index and face collection, and are refused on the other tenant's. Each tenant's vector index is the size and kind the embedding model needs; a pipeline session writes one fixture vector and a read session reads it back, by key and by query; no session deletes a vector (stage 4a). `UPLOAD` cannot read and `READ` cannot write. Only `PIPELINE` reads `inbox/` and `quarantine/`, current or noncurrent, and no session lists a bucket (build step 6). Credentials last at most 15 minutes. A tenant session cannot start another session, cannot change key, bucket, vector bucket or collection tags, and cannot invoke the Cognito admin Lambda. |
| `test_storage.py` (runner probes) | The runner's own role, whose IAM policy *allows* it, still cannot assume the tenant role (trust policy), read, write or tag a tenant bucket (bucket policy), use or tag a tenant key (key policy), read tenant vectors, or invoke the Cognito admin Lambda. And the S3 Vectors endpoint's own policy refuses it a resource that is no tenant's (stage 4a). |
| `test_tss_api.py` | The TSS refuses an unsigned request, an unknown tenant, another service's name in the source identity, and any route but `resolve`. |
| `test_rows.py` | As `app_tenant` with one tenant set, the other tenant's rows cannot be read or inserted, `tenant_storage` cannot be read at all, and with no tenant set nothing is visible. `chunks` shows no other tenant's rows and cannot be written as a tenant (stage 4a); `signature_stamps` the same (migration 0019). |
| `test_textract.py` | The VPC's Textract endpoint refuses the runner's role, whose own IAM policy allows the worker task's Textract call word for word (stage 2). |
| `test_bedrock.py` | The VPC's Bedrock endpoint refuses the runner's role, whose own IAM policy holds the worker task's Bedrock statements (stage 3a), for the tenant's inference profile and, since stage 4a, for the embedding model. The endpoint admits two roles, the worker task and (since 2026-12-07) the API task; the runner's role is neither. What it would send is one fixed sentence. |
| `test_cases.py` | No kind of session the runner may ask for by name reaches a cases bucket: its own tenant's or the other's. The runner's own role is refused there by the bucket's policy. One object is there while they run, for the refused read. |
| `test_packages.py` | A package's two sessions (`case_upload`, `case_remove`), each bound to one package: the first writes under that package's prefix of the cases bucket and does nothing else; the second deletes there and lists exactly that prefix, and does nothing else. Neither reads an object, reaches the archive bucket, another package or the other tenant. The storage service issues neither without a package, and no other kind with one. |
| The provisioning role's probe | The provisioning role cannot read an object that exists, write an object, list object versions, read, query or write vectors, or use the tenant's key directly. It can list keys, which hold IDs only. It may use the key only through S3 Vectors, to create the vector bucket and index (an accepted exception; BUILD_SPEC.md section 6). Three settings calls it is allowed must succeed. |

The tests write only fixture objects, in a test tenant's own bucket, once, with that
tenant's pipeline credentials, all under the reserved document ID
(`assay_tss.keys.RESERVED_DOCUMENT_ID`, defined there and nowhere else):

| Key | Since | Shows |
| --- | --- | --- |
| `keys.isolation_fixture_text_key()`, `derived/text/{id}.json` | build step 4 | Cross-tenant refusals; a READ session reads it back |
| `keys.isolation_fixture_quarantine_key()`, `quarantine/{id}.pdf` | build step 6 | Only PIPELINE reads `quarantine/` |
| `keys.isolation_fixture_inbox_key()`, `inbox/{id}/{id}`, two versions | build step 6 (2026-11-24) | Only PIPELINE reads `inbox/`, current or noncurrent |

Object Lock keeps them, so later runs find them and write nothing. The current version of
the inbox fixture names the older version's ID in its body, because no tenant session may
list versions.

Since stage 4a they also write **one fixture vector** to each test tenant's vector index, with
that tenant's pipeline credentials, under the reserved document ID
(`keys.isolation_fixture_vector_key()`): the positive control for every vector refusal. A
vector index keeps no versions, so it is written again on every run under the same key, with
fixed words beside it and that run's own value, which the read back must show. It is no
chunk of any document: the reserved ID has no `documents` row and no `chunks` row, so no
search may ever count it. The API and the pipeline refuse the reserved ID: no document is ever created
or processed with it. Every other write the tests attempt must be refused, and every
database transaction is rolled back. Tagging probes use a tag no policy looks at.

The fixture objects are there because a refused read proves something only for an object
that exists. S3 refuses a missing key too, to any caller that may not list the bucket, and
since build step 6 no tenant session may. Such a refusal names `s3:ListBucket`, not the read
(seen 2026-11-24). So every read that must be refused is tried on a fixture object. The
inbox test also requires S3's reason, `s3:GetObject` or `s3:GetObjectVersion`, and checks
that a missing key gets the `s3:ListBucket` reason instead. **A caller that may list the key is not
refused at all**: S3 answers "no such key" (seen 2026-12-28, for the session that removes a
package's text), which says nothing about the read either.

The inbox fixture is the only one GuardDuty scans (each tenant's plan covers `inbox/` only).
Its two writes, on the first run in a tenant, each produce a scan result. The scan Lambda
ignores results for exactly that key at INFO, so they raise no alarm. Every other inbox key
that is not a registered upload still logs at ERROR and raises the alarm.

**One object is written and removed again on every run** (since temporary packages, slice
2): `keys.isolation_fixture_cases_key()`, `uploads/{id}/{id}` in each test tenant's cases
bucket, written with a `case_upload` session and removed with a `case_remove` session in the
same test. A cases bucket keeps no versions, so the removal is final, and it is the positive
control for the first sessions that delete an object. GuardDuty scans it (each tenant's
cases plan covers `uploads/`); the function that records verdicts for cases buckets ignores
results for exactly that key at INFO. If a run stops between the write and the removal, the
next run removes it, or the bucket's one-day rule does.

**Two objects are written over on every run and stay** (since 2026-12-28):
`keys.isolation_fixture_commentary_key()` and `keys.isolation_fixture_summary_key()`, fixed
words in each test tenant's cases bucket, written and read back with a `case_commentary` and a
`case_summary` session. No session of either kind can remove one, which the tests show.

## Rows the tests keep in the two test tenants

Besides the worker probe's fixture documents (`worker_fixture.py`), each test tenant holds
**one row in every one of the eleven envelope tables of migration 0032**, written once by
`envelope_seed.py` through the `envelope_rows` fixture (owner, 2026-12-23). Until then the
checks that a tenant sees no other tenant's envelope rows were true of empty tables.

- Written as `app_tenant`, for the tenant the session is set to, in one transaction, with
  the grants that role already holds. A tenant that has the seed's form code is left as it
  is, so every later run writes nothing.
- A field definition, a form (`ISOSEEDF`) and an envelope type (`ISOSEEDE`), **all
  `retired`**: no screen offers them and the worker's lookup never answers with them. They
  show as retired in the two test tenants' Settings.
- A document of its own, `discarded`, in a closed batch of its own, with that envelope
  type and its example. It has no upload and no object: nothing scans, queues or starts
  it, and it is in no history view by default.
- **Nothing removes the rows**: `app_tenant` has no DELETE on any tenant table.

`tests/unit/test_isolation_envelope_rows.py` runs the seed and the checks on it against a
real PostgreSQL, and shows each check failing when what it guards is broken.

## Adding a test

- Put it in this directory; the runner image copies the whole directory.
- Use `assert_denied` for a refusal. It passes only on an access-denied error, so a missing
  object or an unreachable endpoint cannot look like a refusal.
- Pair every "refused" test with one that shows the same call working for the rightful
  tenant, so an environment where everything fails cannot pass.
- Build step 8 adds the cross-tenant face search (BUILD_SPEC.md section 8a).
