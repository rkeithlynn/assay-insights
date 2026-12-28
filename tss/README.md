# tss

The Tenant Storage Service (BUILD_SPEC.md section 6): package `assay_tss`.

| Part | What it is | Runs in |
| --- | --- | --- |
| `models.py`, `keys.py`, `naming.py`, `client.py` | The client package: `StorageContext`, the only object-key builders, resource names, and the SigV4 client | The API and the workers (from build step 6) |
| `policies.py` | Every policy that keeps tenants apart: the tenant role's trust policy and template, session policies, and each tenant's bucket, vector bucket and key policy | Read by `infra/` and by the provisioning task |
| `service.py`, `handler.py` | `resolve`: reads `tenant_storage` as database role `tss` and assumes the tenant role for 15 minutes | The TSS Lambda (`tss/Dockerfile`), behind a private API with IAM authorization |
| `provision/` | `provision`: one Pulumi stack per tenant (`assay-tenant/<tenant_id>`), then the `tenant_storage` row, the first admin's invitation and status `active` | The provisioning Fargate task (`tss/provision.Dockerfile`), started by the provisioning state machine |

`offboard` is not built in the first deployment.

## Getting a storage context

```python
from assay_tss.client import TssClient
from assay_tss.models import StorageAccess, source_identity

tss = TssClient(endpoint_url, region=region)
ctx = tss.resolve(tenant_id, StorageAccess.READ, source_identity("api", f"request-{request_id}"))
s3 = ctx.session().client("s3")
s3.get_object(Bucket=ctx.bucket, Key=ctx.text_key(document_id))
```

- The tenant ID comes from the verified token or a pipeline job message, never from a
  request body or model output.
- Build keys only with the context's methods (`inbox_key`, `original_key`, ...). No other
  code formats an S3 key or names a KMS key.
- No key contains a file name. An upload goes to `inbox/{batch_id}/{file_id}`; its
  `file_name` is kept only in the database.
- The source identity is `<service>.<job>`. The TSS takes the service from the caller's
  IAM role and refuses a request that claims another one.
- Credentials last 15 minutes. Ask for a new context when `ctx.expired()` is true.
- A caller needs an entry in the `callers` argument of `TenantStorage` (a `TssCaller`: its
  role and the accesses it may ask for), which gives it `execute-api:Invoke`, its service name
  and its accesses (`TSS_CALLERS`), and a network path to the `execute-api` endpoint. The TSS
  refuses any other access (`access_not_allowed`).
- No access may list a bucket: callers work from database rows and scan events.

| Access | Allows |
| --- | --- |
| `UPLOAD` | Put new objects under `inbox/` only (for presigned upload links) |
| `READ` | Read objects under `originals/`, `derived/` and `chat/` (never `inbox/` or `quarantine/`), and query vectors |
| `PIPELINE` | Read and write every object, by key; read and write vectors, and delete none (owner, 2026-11-30: no session policy carries `DeleteVectors`); use the face collection |
| `CHAT` | Put new objects under `chat/` only (owner, 2026-12-07): the API's log of each question and its answer |
| `VECTOR_CLEANUP` | Remove vectors from the tenant's index, and nothing else (owner, 2026-12-21): no read, no write, no listing, no object. The sweeper's, for the vectors of an attempt that is no longer its document's content. **It can remove any vector of that tenant** (S3 Vectors has no permission narrower than an index): which vectors go is held by the sweeper's code, from the `chunks` rows |
| `CASE_UPLOAD` | **Bound to one package** (temporary packages, slice 2; owner, 2026-12-27): put an object under `uploads/{package}/` of the tenant's cases bucket, for signing that package's upload links. No read, no delete, no listing, nothing of the archive bucket, no vector, no face collection |
| `CASE_REMOVE` | **Bound to one package**: delete an object under `uploads/{package}/` of the cases bucket, and list the cases bucket for exactly that prefix, to see it empty. **The first sessions that delete an object for good, and the first that list** (a cases bucket has no versions). No read and no write of any object, nothing of the archive bucket |
| `CASE_TEXT_REMOVE` | **Bound to one package**: delete the one object that holds what was read from it (`text/{package}.json`), and list for exactly that key |
| `CASE_TEXT_READ` | **Bound to one package**: read that object, only while the package is `ready` |
| `CASE_COMMENTARY`, `CASE_SUMMARY` | **Bound to one package**: read and write its commentaries (`commentary/{package}/`), or its Envelope summaries (`summary/{package}/`). Neither reaches the other's |
| `CASE_COMMENTARY_REMOVE`, `CASE_SUMMARY_REMOVE` | **Bound to one package**: delete its commentaries, or its Envelope summaries, when the tenant's period is over, and list under that one prefix to see each gone. No read, no write, nothing of the other kind |
| `WORKER` | One document's own keys: read its PDF's upload in the inbox (one object, `inbox/{batch}/{document ID}`; never a companion file's upload, owner 2026-11-27), read and write its original, text and fields objects. Not its stored companion file (the pipeline's companion step writes that; owner decision F, 2026-11-27). Nothing else in the bucket, no face collection. **Vectors (stage 4a; owner, 2026-11-30): it writes them to its tenant's index and does nothing else** (no read, query, list or delete, not the index's settings). That one permission is tenant-wide, not its document's: S3 Vectors has no permission narrower than an index. What bounds it is the `chunks` row of each chunk, written by the same task's database session, which is bound to one document and one attempt: a search hit counts only against its row |

| Caller (service) | Route | Accesses |
| --- | --- | --- |
| `api` (the API's task role) | `/resolve` | `UPLOAD`, `READ`, `CHAT`, `CASE_UPLOAD`, `CASE_TEXT_READ`, `CASE_COMMENTARY`, `CASE_SUMMARY` |
| `scan`, `pipeline` (the pipeline's scan and step Lambdas) | `/resolve` | `PIPELINE` |
| `sweeper` (the pipeline's sweeper Lambda) | `/resolve` | `PIPELINE`, `VECTOR_CLEANUP`, `CASE_REMOVE`, `CASE_TEXT_REMOVE`, `CASE_COMMENTARY_REMOVE`, `CASE_SUMMARY_REMOVE` |
| `cases` (the Lambda that records scan verdicts for cases buckets) | `/resolve` | `CASE_REMOVE` and `CASE_TEXT_REMOVE`, and nothing else |
| `worker` (the pipeline's worker task) | `/resolve-worker` | `WORKER` |
| `isolation` (the isolation test runner, development stacks only) | `/resolve` | `UPLOAD`, `READ`, `PIPELINE`, `CHAT`, `VECTOR_CLEANUP`, `CASE_UPLOAD`, `CASE_REMOVE`, **each for the two isolation test tenants only** (stack config `isolationTenantIds`; owner, 2026-12-22) |

A caller's entry may limit an access to named tenants (`tenants` in `TSS_CALLERS`): the
TSS then refuses that access for any other tenant (`tenant_not_allowed`), before it looks
a tenant up. An access with no limit is issued for any tenant.

### The worker task's route

The worker task opens tenants' PDFs, so it is trusted least (build step 6, second half). It
never names a tenant and never asks for an access:

```python
ctx = tss.resolve_worker(document_id, attempt, token)
```

- `token` is the one-time token of the attempt's grant (`assay_db.grants`), which the
  pipeline's `claim` step created and Step Functions passed to that one task.
- The TSS takes the tenant from the grant's database row (`pipeline.worker_grant`, migration
  0010), and only while the grant is live: not ended, not expired, for the document's current
  attempt, with the document still `processing`. Anything else is `worker_grant_refused`,
  with no more detail than that.
- The credentials reach that one document's keys (`policies.worker_session_policy`): no
  wildcard, nothing under `quarantine/` or `chat/`, no other document. And, since stage 4a,
  `PutVectors` on the tenant's vector index: any key of it, which is why a vector's key
  carries its document and attempt (`keys.vector_key`) and a `chunks` row its digest.
- `/resolve` refuses the worker for every access, and `/resolve-worker` refuses every other
  caller: in the service, in each caller's own IAM policy, and in the API's resource policy,
  each of which names one route per caller.
- Credentials issued just before an attempt ends still last their 15 minutes (the shortest
  AWS STS allows).

## Who can do what to a tenant's storage

| Principal | Bucket | Vector bucket | Key |
| --- | --- | --- | --- |
| Tenant role, tagged for this tenant | Read and write objects | Read and write vectors | Decrypt and generate data keys, only through S3 and S3 Vectors |
| Tenant role, tagged for another tenant | Nothing | Nothing | Nothing |
| Provisioning role | Settings, tags and the policy. No object data. It can list key names, because the AWS provider's `HeadBucket` needs `s3:ListBucket`; keys hold IDs only | The bucket, its index, tags and policy. No vectors | Administer, tag and set the policy. `GenerateDataKey` and `Decrypt` only through S3 Vectors, which requires them to create the vector bucket and index; never directly or through S3. `tenant_id` is write-once |
| GuardDuty scan role | Read and tag objects under `inbox/`, the prefix a tenant's plan scans (stack config `malwareScanInboxOnly`; without it, every object); write its one test object | Nothing | Decrypt and generate data keys through S3 |
| Break-glass role | Read objects; repair the bucket policy | Nothing (vectors can be rebuilt) | Decrypt; repair the key policy |
| Anyone else, including account administrators | Nothing | Nothing | Metadata only (description, policy, rotation, tags) |

Only the provisioning role may tag or untag a tenant key or bucket: the tenant role's
policy matches a key by its `tenant_id` tag. The other resources are matched by name,
which cannot change.
