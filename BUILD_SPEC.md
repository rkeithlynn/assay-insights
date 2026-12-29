# Assay Insights: first deployment build spec

Build spec for the first deployment of Assay Insights, a multi-tenant AWS SaaS that lets
lenders query archives of signed PDF loan documents through AI chat. This file is the
contract for the build. The full architecture document holds the reasoning and the later
phases; where the two differ, this file wins for the first deployment.

Status of decisions: all confirmed by the owner (Keith Lynn) on 2026-11-21.

Amended during the build, each time by an owner decision. Section 14 lists every amendment
with its date; where it differs from an earlier section, section 14 wins. Sections 2, 3, 7,
7a, 8, 10, 11 and 12 have been brought into line with it (last on 2026-11-27, after stage 2
of the second half of build step 6 was deployed and verified in dev). `CLAUDE.md` holds the reasoning, the evidence
and the working notes.

## 1. Goal and scope

Deploy a working development environment at `dev.assayinsights.ai` that supports seven
use cases for three tenants, with tenant isolation enforced by AWS credentials and
database row-level security, not by application code alone.

In scope:

1. Any user can sign in, and reset or change their own password.
2. A tenant admin can invite and maintain users.
3. A master admin can add tenants.
4. A tenant admin can upload PDFs, each with an optional companion JSON file, inside a
   batch that is opened and closed.
5. Tenant admins and tenant users can ask AI questions and get answers with page citations.
6. Tenant admins and tenant users can view their tenant's ingestion history in a sortable,
   filterable table, including a date filter.
7. Master admins and master users can view ingestion history across tenants, filtered by
   date and tenant, and an audit history of sign-ins, sign-outs, user changes and
   tenant changes.
8. Supporting files (identity verification photos, stipulations and other typed files)
   arrive in the same upload as their PDF and companion file, are linked from the
   companion file by file name, SHA-256 and a type code, and are stored with the PDF
   they belong to.
9. Underwriters (tenant admins and tenant users) can see an identity photo score and a
   stipulation authenticity score for each document, with reasons, and record a review.
   This is a first version, labelled experimental. Tuning and measuring accuracy is not
   part of this deployment.
10. A tenant admin can define envelope types (the forms expected; each form's fields with
    kind, required and sensitive marks, and hints; the supporting file types expected),
    teach them by example, and set a review policy for each type within a platform list
    of reasons that can never be waived. Envelopes of no known type are found by a filter
    in Ingestion history.

Out of scope (do not build, but do not block): bulk import (SFTP, DataSync), pooled
storage for consumer tenants, standard reports, a separate review queue screen,
text-to-SQL, linking PDFs to applications, vendor-specific audit-trail
parsers, tenant deletion, billing, cross-Region recovery,
SES, IAM Identity Center federation for the portal, CI deploy pipeline.

Data: test documents only. The environment is outside SOC 2 scope for now, but build
every control as if it were in scope.

## 2. Fixed facts

| Item | Value |
| --- | --- |
| AWS account | Development, `429100266783`, in the Workloads OU of the Pilar organization |
| Region | `us-east-1` for everything. A root SCP denies all Regions except `us-east-1` and `us-east-2` |
| Bedrock rule | Call models only through `us.` inference profiles from `us-east-1`. Direct model IDs in other Regions and `global.` profiles are denied by SCP |
| Extraction and routing model | `us.anthropic.claude-haiku-4-5-20251001-v1:0` |
| Answer model | `us.anthropic.claude-sonnet-4-6` |
| Embedding model | Amazon Titan Text Embeddings V2, called by model ID in `us-east-1`. It has no `us.` inference profile, so it is a named exception to the Bedrock rule (owner, 2026-11-24) |
| Tenant portal host | `dev.assayinsights.ai` |
| Admin portal host | `admin.dev.assayinsights.ai` |
| DNS | Route 53 hosted zone `dev.assayinsights.ai` in the Development account. The registrar is Squarespace; the owner adds the NS records there by hand once the zone exists |
| IaC | Pulumi in Python, state in Pulumi Cloud (organization `pilartech`, on the Free plan since 2026-11-27; nothing in the code depends on the plan), project `assay-platform`, stack `dev`, run with `pulumi up` from VS Code |
| Already in place | Control Tower landing zone, organization CloudTrail, AWS Config, GuardDuty and Security Hub (managed by a separate `pilar-foundation` stack). Do not manage any of these here. Account Factory creates no VPC |
| Language | Python 3.12+ (pinned to 3.14 in `.python-version`), `uv` for locked dependencies. Portal in React and TypeScript |

### Development environment

Development happens on Intel (x86-64) Windows 11 Professional, in VS Code with
PowerShell, Docker Desktop on WSL 2, and `pulumi up` run by hand.

- Build every container image for `linux/amd64` and set Fargate tasks to `X86_64` and
  Lambda functions to `x86_64`. Do not use ARM (Graviton) anywhere.
- Never package Lambda code or native dependencies (`pypdfium2`, `psycopg`, `pyHanko`)
  from the Windows host. Build them inside a Linux container, or ship those functions
  as container images.
- Pin Python to the newest version that AWS Lambda supports and that every native
  dependency publishes Linux x86-64 builds for; prefer one release behind the latest.
  Use the same version in the container images, and manage it with `uv`. Do not rely
  on the Python installed on the machine.
- Give commands for the developer in PowerShell, one line each, not bash. Scripts the
  developer runs are Python (`uv run ...`), not shell scripts.
- Add a `.gitattributes` that forces LF line endings for Dockerfiles, shell scripts
  used inside containers, and Python files. A file it marks as LF must also be LF on disk:
  images are built from the bytes on disk. `uv run scripts/check_line_endings.py` checks it
  (as a unit test and in CI too), and `pulumi preview` refuses an image source with CRLF
  (owner, 2026-11-27).
- Use `pathlib` and forward slashes; never hard-code Windows or POSIX paths.

Never put model IDs, account IDs, hostnames or email addresses in code. Read them from
Pulumi config or the `ai_models` table.

## 3. Repository layout

```
infra/      Pulumi program (Python): network, data, auth, compute, edge, pipeline
db/         Database: SQLAlchemy models, Alembic migrations, database roles and RLS
            (uv workspace package `assay_db`, shared by api/ and workers/)
api/        FastAPI app (ECS Fargate)
workers/    Pipeline code: Lambda handlers and the Fargate worker
tss/        Tenant Storage Service (Lambda) and its client package
schemas/    Pydantic v2 models shared by api/ and workers/
portal/     React + TypeScript + Vite + Cloudscape single-page app
scripts/    seed.py and operational scripts
tests/      Unit tests, plus tests/isolation (runs against real AWS)
assets/     assay-insights-logo.svg, assay-insights-mark.svg
```

GitHub Actions runs the line-ending check, lint, type checks, unit tests (image tests
included), `pip-audit` and Bandit, and for the portal its type check, lint, unit tests,
build, dependency audit and rendered layout checks, on pull requests. It does not deploy.

## 4. Infrastructure (Pulumi)

Build in this order. Tag every resource `app=assay-insights`, `env=dev`.

1. **DNS and certificates.** Hosted zone `dev.assayinsights.ai`; ACM certificate in
   `us-east-1` covering both hosts, DNS-validated. Export the zone's name servers.
2. **Network.** One VPC, no public subnets, private app and data subnets in two
   Availability Zones (the load balancer and Aurora need two; run workloads in one).
   An internet gateway must be attached for CloudFront VPC origins, with no routes to it.
   S3 gateway endpoint plus interface endpoints, in one zone, for every AWS API the code
   calls from inside the VPC: Bedrock runtime, Textract, KMS, STS, S3 Vectors, Rekognition, ECR (api
   and dkr), CloudWatch Logs, Secrets Manager, SQS. Add others only when a call needs
   them. Workloads have no route to the internet.
3. **Database.** Aurora PostgreSQL Serverless v2, one writer, minimum 0 ACU with
   auto-pause, encrypted with a customer-managed KMS key, credentials in Secrets Manager.
   Database roles are listed in section 7.
4. **Auth.** Two Cognito user pools on the Essentials plan.
   - Tenant pool: groups `tenant-admin`, `tenant-user`; custom attribute
     `custom:tenant_id`, writable only by the API's role, never by the app client.
   - Platform pool: groups `master-admin`, `master-user`; TOTP MFA required.
   - Tenant pool MFA: TOTP, optional at pool level; the API refuses `tenant-admin`
     requests from sessions without MFA.
   - Managed login on both pools, branded with the logo; authorization code flow with
     PKCE; public app clients with no secret. Access token 60 minutes, refresh 8 hours.
   - Self-service password reset on both pools: account recovery by verified email
     only. "Forgot password?" on managed login emails a code; a new password plus the
     code completes it, and MFA is still required at the next sign-in. Users in
     `FORCE_CHANGE_PASSWORD` (invited, never signed in) cannot reset; their admin
     resends the invitation.
   - MFA reset is never self-service. A tenant admin resets MFA for tenant users in
     their tenant; the master admin resets it for tenant admins and the master user. A
     reset clears the user's TOTP device, signs them out everywhere and writes an
     `audit_log` row; the next sign-in sets up MFA again where required. The
     master admin's own MFA is reset in the Cognito console by an AWS administrator.
   - Self sign-up off. Temporary passwords expire in 7 days.
   - Email: both pools use Cognito's built-in sender (`COGNITO_DEFAULT`), which sends
     invitations and password-reset codes without SES. It is limited to 50 messages a
     day and sends from a generic AWS address. The application sends no email of its
     own in this deployment. Keep the email configuration in one Pulumi component so a
     later switch to SES is a config change.
   - The invitation is the one custom message (2026-12-14): a link to the pool's own
     portal, the username and the temporary password each ending a line of its own, and
     what the first sign-in asks for. Section 14 has its rules.
5. **Tenant Storage Service (TSS).** Section 6.
6. **API.** FastAPI on ECS Fargate (one task, 0.5 vCPU, 1 GB) behind an internal
   Application Load Balancer.
7. **Edge.** One S3 bucket for portal files; one CloudFront distribution serving both
   hosts: default behaviour to the portal bucket (origin access control), `/api/*` to
   the load balancer through a VPC origin with caching disabled. AWS WAF web ACL on
   CloudFront with the AWS managed common and known-bad-inputs rule groups and a rate
   limit. No IP allow-list yet.
8. **Pipeline.** Section 8.
9. **Observability.** Structured JSON logs to CloudWatch with 30-day retention; alarms
   on dead-letter queue depth, Step Functions failures and API 5xx rate, and a spend guard:
   an alarm when Textract has read more than `textractDailyPagesAlarm` pages in 24 hours
   across the account.

The API has no internet route, so it cannot fetch Cognito's signing keys at runtime
unless a Cognito endpoint is reachable. First check whether a VPC endpoint for Cognito
user pools is available in `us-east-1`. If not, bake the JWKS into the task at deploy
time and run Cognito admin calls (invite, disable, reset) in a Lambda outside the VPC
that the API invokes.

## 5. Tenants, roles and seed data

| Tenant | Kind | User | Role |
| --- | --- | --- | --- |
| Assay Insights, LLC | `platform` | keith.lynn@pilartech.com | `master-admin` |
| Assay Insights, LLC | `platform` | robert@pilartech.com | `master-user` |
| Global Finance, Inc | `business` | robert@ugafamily.com | `tenant-admin` |
| Global Finance, Inc | `business` | robertreg@ugafamily.com | `tenant-user` |
| Infinity Loans | `business` | me@keithlynn.com | `tenant-admin` |
| Infinity Loans | `business` | keith@keithlynn.com | `tenant-user` |

`scripts/seed.py` is idempotent. It creates the platform tenant and its two users
directly, then creates the two business tenants by calling the same add-tenant path the
portal uses. Emails come from stack config. Display names default to the email address.

| Capability | master-admin | master-user | tenant-admin | tenant-user |
| --- | --- | --- | --- | --- |
| List tenants | Yes | Yes | No | No |
| Add, suspend, reactivate tenants; retry provisioning | Yes | No | No | No |
| Ingestion history across tenants (metadata only) | Yes | Yes | No | No |
| Audit history across tenants | Yes | Yes | No | No |
| Set which models are available to a tenant | Yes | View | No | No |
| Select the tenant's current ingest and AI query models | No | No | Own tenant | No |
| Set a tenant's page ceiling (the most pages its admin may allow) | Yes | View | No | No |
| Set the tenant's page limit, up to its ceiling | No | No | Own tenant | No |
| Invite and maintain users | No | No | Own tenant | No |
| Reset MFA for tenant users | No | No | Own tenant | No |
| List a tenant's admins | Yes | Yes | No | No |
| Reset MFA for tenant admins and the master user | Yes | No | No | No |
| Open, fill, close and discard batches | No | No | Own tenant | No |
| Ingestion history, document detail, view PDF | No | No | Own tenant | Own tenant |
| Ask AI questions | No | No | Own tenant | Own tenant |
| See fraud scores and reasons; record a review | No | No | Own tenant | Own tenant |

Master roles never see tenant content: no file names, no page text, no answers, no PDFs,
no fraud scores.

## 6. Tenant isolation and the Tenant Storage Service

These rules are not negotiable. A change that weakens one must be rejected.

1. Each business tenant gets its own S3 bucket (`assay-dev-t-{8 hex}`; never the
   customer's name), its own customer-managed KMS key, and its own S3 Vectors bucket and
   index. Bucket settings: Block Public Access, SSE-KMS with the tenant key and Bucket
   Keys on, versioning, Object Lock in governance mode with 1-day default retention,
   GuardDuty Malware Protection for S3 enabled, bucket policy denying every principal
   except the tenant role and a break-glass role.
2. Only the TSS may assume the tenant role. It passes session tags `tenant_id`, `bucket`
   and `vector_bucket`, a source identity naming the calling service and job, and an
   inline session policy listing the exact bucket, key, index and Rekognition collection. Credentials last 15
   minutes. The role's policy is one template built from `${aws:PrincipalTag/...}`.
3. No other code builds an S3 key or picks a KMS key. Callers ask the TSS for a storage
   context and build object keys only through it.
4. The tenant ID comes only from the verified token or a pipeline job message, never
   from a request body, query string or model output.
5. Every tenant table has a `tenant_id` column and a forced row-level security policy.
   The app sets `SET LOCAL app.tenant_id` at the start of every transaction.
6. Model invocation logging stays off. Apply the AI services opt-out policy if it isn't
   already applied by the organization.

TSS: a Python Lambda behind a private API Gateway endpoint with IAM authorization.

```python
class TenantStorageService(Protocol):
    def resolve(self, tenant_id: UUID, access: StorageAccess, source_identity: str) -> StorageContext: ...
    def provision(self, tenant_id: UUID, mode: IsolationMode) -> TenantStorageProfile: ...
    def offboard(self, tenant_id: UUID) -> None: ...   # not called in the first deployment
```

Object layout inside a tenant bucket:

```
inbox/{batch_id}/{file_id}              uploads, before scanning
originals/{doc_id}.pdf                  clean PDFs, under Object Lock
originals/{doc_id}.companion.json       the companion file, if any
originals/{doc_id}/attachments/{attachment_id}.{ext}   stipulations, under Object Lock
derived/faces/{face_id}.png             face crops from ID documents and live photos
quarantine/{doc_id}.pdf                 infected PDFs
quarantine/{file_id}.companion.json     infected companion files
derived/text/{doc_id}.json              per-page text, source, quality score, word positions
derived/fields/{doc_id}.json            extracted fields
chat/{conversation_id}/{message_id}.json  question, retrieved passages, answer
```

No object key contains a file name. An upload is stored under an opaque `file_id`, and its
`file_name` is kept only in the database.

A vector's key in a tenant's index is `{doc_id}/{attempt}/{chunk}` (owner, 2026-11-30): a
document, an attempt and a chunk number, and nothing else. A second attempt writes a second
set of vectors under its own keys and overwrites nothing.

Every version of every object is kept: Object Lock's default applies to the whole bucket, no
role may delete a version, and there is no lifecycle rule. "Process again" writes a new
version of `derived/text/{doc_id}.json`; the document's row names the version to read
(`documents.text_version_id`) and each attempt's `text` event names its own (section 14).

Tenant provisioning: `POST /admin/tenants` inserts the tenant with status `provisioning`
and starts a Step Functions execution that runs a Fargate task. The task uses Pulumi's
Automation API with one stack per tenant (`assay-tenant/{tenant_id}`) to create the
bucket, key, vector bucket and index, malware protection plan and Rekognition face
collection (`assay-dev-t-{8 hex}`), then writes the
`tenant_storage` row, sets status `active` and invites the first admin. On failure it
records the failed step, sets status `failed` and allows retry.

The provisioning task's role manages the settings, tags and policies of tenant resources
and never tenant data. It has one accepted, deliberate exception (owner, 2026-11-23): on a
tenant's KMS key it may use `kms:Decrypt` and `kms:GenerateDataKey`, but only for calls
that S3 Vectors makes on its behalf. S3 Vectors requires both of whoever creates a vector
bucket and index encrypted with that key. The role cannot reach tenant data with them, for
three reasons:

1. The permission applies only through S3 Vectors. The role cannot call KMS itself, and
   cannot use the key through S3, where the documents are.
2. The role's policy allows no action that reads or writes vectors, and each tenant's
   vector bucket policy denies it every one.
3. The role's policy and each tenant's bucket policy deny it every action on an object.

`tests/isolation` assumes tenant A's role and tries to read tenant B's bucket, key,
vector index and rows. Every attempt must fail. It also tries, as the provisioning role,
to read and write a tenant's objects and vectors and to use its key directly; those must
fail too. It runs against the real account.

## 7. Data model

PostgreSQL, SQLAlchemy 2.0, psycopg 3, Alembic. UUID primary keys, `timestamptz`
everywhere. Every table below except `ai_models` has `tenant_id` and forced RLS.

| Table | Columns beyond `id`, `tenant_id` |
| --- | --- |
| `tenants` | `name`, `kind` (platform, business), `status` (provisioning, active, suspended, failed), `extraction_model`, `answer_model`, `identity_scoring_enabled`, `created_at` (here `id` is the tenant ID) |
| `ai_models` | `name`, `profile_id`, `jobs` (ingest, query), `price_in`, `price_out`, `status`; platform-wide |
| `tenant_models` | `model_id`, `job` (ingest, query), `enabled_by`, `enabled_at`; the models available to a tenant |
| `tenant_profile` | One row a business tenant, keyed by `tenant_id` (no `id`): `display_name`, `ein`, `ein_last4` (generated), `address_line1`, `address_line2`, `city`, `state`, `zip`, `country` (`US`), `phone`, `primary_email`, `billing_email`, `alerts_email`, `updated_at`, `updated_by`. `ein` is readable by the tenant's own role only (section 14, "Tenant profile") |
| `tenant_storage` | `mode`, `bucket`, `prefix`, `kms_key_arn`, `role_arn`, `vector_bucket`, `vector_index`, `region`, `version`, `status`; readable only by the TSS role |
| `users` | `cognito_sub`, `email`, `name`, `role`, `status` (invited, active, disabled), `invited_by`, `last_sign_in_at` |
| `batches` | `name`, `status` (open, closed, discarded), `opened_by`, `opened_at`, `closed_at` |
| `documents` | `batch_id`, `uploaded_by`, `file_name`, `sha256`, `s3_key`, `size_bytes`, `page_count`, `has_companion`, `application_ref`, `loan_number`, `cosigner_name`, `package_created_on`, `package_completed_on`, `status`, `error_code`, `duplicate_of`, `received_at`, `completed_at`, `pipeline_version` |
| `document_events` | `document_id`, `step`, `status`, `at`, `detail` |
| `document_parts` | `document_id`, `start_page`, `end_page`, `form_type`, `method` (rule, model), `confidence` |
| `document_labels` | `document_id`, `key`, `value`, `source` (companion) |
| `pages` | `document_id`, `page_no`, `text_source` (native, ocr), `quality_score`, `ocr_confidence`, `char_count`, `search_tsv` |
| `signature_check` | `document_id`, `intact`, `envelope_id`, `checked_at` |
| `signers` | `document_id`, `name`, `email`, `phone`, `location`, `signed_at`, `source` (audit_trail, companion) |
| `companion_loan_terms` | `document_id`, `term_months`, `maturity_date`, `rate` |
| `signing_events` | `document_id`, `signer_id`, `event`, `occurred_at`, `ip_address`, `auth_method` |
| `extracted_fields` | `part_id`, `field`, `value`, `page_no`, `confidence`, `schema_version`, `model_version` |
| `chat_conversations` | `user_id`, `title`, `created_at` |
| `chat_audit` | `conversation_id`, `user_id`, `asked_at`, `retrieved_doc_ids`, `log_s3_key`, `model_id` |
| `ai_usage` | `job`, `model_id`, `document_id`, `chat_audit_id`, `input_tokens`, `output_tokens`, `cost`, `request_id`; cost frozen at call time |
| `audit_log` | `at`, `actor_user_id`, `actor_email`, `actor_role`, `action`, `target_type`, `target_id`, `target_label`, `detail` (JSON with before and after), `outcome`, `ip_address`, `user_agent`; monthly partitions |
| `attachments` | `document_id`, `kind` (paystub, bank_statement, tax_form, id_document, live_photo, other), `file_name`, `s3_key`, `sha256`, `size_bytes`, `content_type`, `page_count`, `status` |
| `faces` | `document_id`, `attachment_id`, `page_no`, `kind` (id_document, live_photo), `rekognition_face_id`, `s3_key`, `image_sha256` |
| `face_matches` | `face_id`, `matched_face_id`, `similarity`, `scope` (same_document, other_document) |
| `fraud_scores` | `document_id`, `attachment_id`, `kind` (identity_photo, stipulation), `score`, `reasons` (JSON list of code, text, points, page or attachment), `rules_version`, `model_version`, `scored_at`, `review_state` (open, confirmed, dismissed), `reviewed_by`, `review_note` |

Document statuses: `uploaded` (batch still open), `scanning`, `processing`, `ready`,
`needs_review`, `quarantined`, `on_hold`, `failed`, `duplicate`, `discarded` (a discarded
batch's documents and a removed file's; left out of both history views unless the status
filter asks for it).

Added during the build (the migrations' docstrings are the authority for columns, policies
and grants; section 14 says why):

- Tables: `batch_files` (every registered upload: PDF or companion file, its opaque `file_id`
  and inbox key, size, SHA-256, scan result and the pinned `version_id`, `purpose`: a batch
  upload or a companion file attached later) and `worker_grants` (one worker task's right to
  one attempt of one document: only the SHA-256 of its token is stored).
- Stage 3a (migration `0014`): `attempt` on `document_parts`, `signature_check`,
  `signing_events` and `extracted_fields`, read through `documents.content_attempt` like the
  page rows; `extracted_fields.document_id`, `grounded`, `text_layer_match` and `masked`;
  `signature_check.result` (`none`, `not_modified`, `modified`, `unchecked`) and
  `signatures`; `documents.fields_version_id`; `ai_usage.step`. The worker learns its
  tenant's selected ingest model from `pipeline.worker_model()` and reads no catalog table.
  "Forms found" counts the parts of a document's current content only.
- Stage 3b (migration `0015`; built 2026-11-29): no new table.
  `document_events.text_version_id` is the S3 version of the text object a text step wrote
  or reused; a check allows it on a text step's result and on no other event.
  `pipeline.worker_text_version()` answers, for the worker's bound document, with that
  version for the latest earlier attempt, and nothing else; for it the lookup role reads two
  more columns of `document_events`, `status` and `text_version_id`, and never `detail`. The
  guard on the content pointer requires the fields version as it requires the text version.
  The master step view (`platform.ingestion_events_v`) gains eight integer columns for the
  events of steps 6 to 8: counts only.
- Attempts: `documents.attempt` and `document_events.attempt`; `attempt` on `signers`,
  `companion_loan_terms` and `document_labels`, with `documents.companion_attempt` pointing
  at the current version of the companion data and `documents.companion_file_id` at the
  upload it came from; `documents.content_attempt` is the same pointer for text and
  extraction (unused until a stage writes them). Nothing is deleted on reprocessing.
- Text (stage 2): `pages.attempt`, one row per page per attempt, read through
  `documents.content_attempt`; `documents.text_version_id`, the S3 version of the text object
  that pointer stands for. No page text is stored in the database: `pages` holds numbers and
  each page's source.
- `ai_usage` also records a service billed by the page: `service` (`bedrock` or `textract`),
  `operation`, `model_version`, `attempt`, `page_no`, `units`, `unit` and `unit_price`. A
  Textract row has no `model_id` and no tokens.
- The tenant page limit (migration `0013`): `tenants.max_pages` (default 100; the tenant
  admin's) and `tenants.max_pages_ceiling` (default 250; the master admin's, per tenant), with
  a check that holds the first at or under the second. The worker learns the limit from
  `pipeline.worker_limits()` and reads no `tenants` row.
- `ai_usage.at`, when the call was made, set by the database (the worker cannot set it), and
  `ai_usage.at_estimated`: true for the rows that existed before migration `0013`, which are
  dated from their document's events. No read path.
- Stage 4a (migration `0016`; built 2026-11-30): **`chunks`**, one row for each chunk of a
  page's text that an attempt embedded: `document_id`, `attempt`, `chunk_no`, `page_no`, where
  it lies in its page's source text (`char_start`, `char_end`, `word_start`, `word_end`),
  `text_sha256` (the SHA-256 of the chunk's text) and `chunking` (which chunking made it).
  **Numbers and a digest: no text.** Only the worker task writes a row, bound to its one
  document and attempt; `app_tenant` reads its own tenant's and writes none. The catalog gains
  the job `embed` (`ai_models.jobs`, `ai_usage.job`): one embedding model for the platform,
  in no tenant's list, learned by the worker from `pipeline.worker_embed_model()`. A second
  guard on `documents` lets the worker set `ready` or `needs_review` only with the content
  pointer at its bound attempt. The master step view gains `chunks`, a count.
  **`pages.search_tsv` stays empty** (section 14).
- Migration `0019` (built 2026-12-02): **`signature_stamps`**, one row for each stamp an
  e-signing service printed on a page of a form, by attempt: `document_id`, `attempt`,
  `page_no`, `kind` (`signature`: a name with a date and a time; `envelope_id`: the
  envelope ID in a page's heading), `platform`, `name`, `time_written`, `stamp_time` (typed
  only when the zone is known), `envelope_id`, where it lies in its page's source text
  (`char_start`, `char_end`, `word_start`, `word_end`), `text_layer_match`, `signer_id` (the
  audit trail's signer it was matched to) and `comparison`. Only the worker task writes a
  row, bound to its one document and attempt, and cannot read it; `app_tenant` reads its
  own tenant's and writes none. **`signers` is unchanged: a stamp is never a signer row.**
  The master step view gains `stamps`, a count.
- Migration `0030` (built 2026-12-19): **how long a question's steps took**, in whole
  milliseconds. `chat_audit.db_wait_ms` (from the request's first database statement to
  its answer: the database resuming), `chat_audit.search_ms` (the embedding call and the
  vector query) and `chat_audit.total_ms` (from the request's arrival to its last write);
  `ai_usage.duration_ms` for a model call (a question's `query` row covers both tries of
  an answer asked twice). Each is empty or zero and above. **Numbers only.** The API
  writes them as `app_tenant`, under its table grants; no grant changed, so the worker
  task records no duration, and no master role, lookup role or view has any of them.
- Migration `0031` (built 2026-12-22; owner, 2026-12-20 and 2026-12-21): **typed values
  beside the stored text, which stays the contract.** `extracted_fields.kind` (one of
  `text`, `date`, `amount`, `integer`, `code`, `percent`; written by the worker with the
  row, and filled in for the rows there were from their form type and field name), and
  two generated columns PostgreSQL makes from the text: `value_number` (an amount, a
  whole number or a percent in its stored form) and `value_date` (a date in its stored
  form that is a day of the calendar). **A value that cannot be read gives NULL and never
  refuses a row**: a value kept as the page writes it, a masked value, a row with no
  kind. `app_worker` may INSERT `kind`, and `ai_usage.duration_ms` for its own calls;
  it reads neither. **`vector_removals`**: one row for each attempt of a document whose
  vectors were removed from the tenant's index (tenant, document, attempt, how many,
  when); `app_tenant` reads and adds its own tenant's rows and changes or deletes none.
  `pipeline.stale_vector_tenants()` answers the sweeper with the tenants that have such
  vectors, as IDs only. No master role, and no view in schema `platform`, has any of it.
- Also: `documents.queued_at`, `users.sessions_revoked_at`, and views in schema `platform`
  for the admin routes (among them `platform_users_v`, `ai_models_v`, `tenant_models_v`
  and `ingestion_events_v`).

Database roles:

- `app_tenant`: used by tenant routes and workers. No `BYPASSRLS`.
- `platform_reader`: used by admin routes. Can read `tenants` and the view
  `platform_ingestion_v` (document ID, tenant ID and name, batch ID, status, error code,
  page count, size, has_companion, part count, received and completed times). No access
  to any other table. The view must not expose `file_name`.
- `platform_writer`: used only by tenant provisioning and admin tenant changes.
- `migrator`: Alembic only.
- `audit_writer`: used by the Cognito trigger Lambdas. `INSERT` on `audit_log` only
  (section 7a).
- `tss`: used by the Tenant Storage Service. The only role that can read `tenant_storage`.
- `app_worker`: used by the pipeline's worker task, never `app_tenant`. Its session is bound
  to one attempt grant (`pipeline.bind_worker`), and its policies show it that one document
  and nothing else. Column-level grants only; each stage's migration adds the grants and
  policies for the tables its steps use.
- `pipeline_lookup` and `auth_event_recorder`: cannot sign in. They own the `pipeline` and
  `auth_events` functions (tenant for an upload, tenants with work, the worker's grant; the
  Cognito triggers' audit rows).
- `platform_view_owner`: cannot sign in. Owns the views that `platform_reader` reads
  (`platform_ingestion_v` and any later admin views, in schema `platform`) and can read
  only the columns those views need, so `platform_reader` needs no access to tenant tables.
  Admin routes that need more than `tenants`, `audit_log` and `platform_ingestion_v` get
  a narrow view of this kind (counts, admin names); never a direct table grant.

No database role has `BYPASSRLS`. Login roles sign in with IAM database authentication;
only the RDS master user has a password, which RDS manages in Secrets Manager.

## 7a. Audit trail

Record every event below in `audit_log`. A request that changes something and its audit
row commit in the same transaction.

| Category | Actions | Written by |
| --- | --- | --- |
| `auth` | `sign_in` | Cognito post-authentication Lambda trigger on both pools |
| `auth` | `sign_out` | `POST /auth/signed-out` |
| `auth` | `password_reset`, `password_changed` (by the user) | Cognito post-confirmation trigger and the change-password path |
| `user` | `invited`, `invite_resent`, `role_changed`, `disabled`, `enabled`, `password_reset_sent`, `mfa_reset` | The API |
| `tenant` | `created`, `provisioning_succeeded`, `provisioning_failed`, `provisioning_retried`, `suspended`, `reactivated`, `models_available_changed`, `model_selected`, `settings_changed` (identity scoring), `limits_changed` (the page limit or its ceiling: the setting's name and its value before and after), `profile_changed` (a tenant admin's change to its profile: the names of what changed and their values before and after, the EIN only as its last four digits), `renamed` (the legal name, by a master admin: before and after) | The API and the provisioning task |
| `auth` | `session_started` (the sign-in's IP address and browser), `mfa_enabled` (tenant pool), `temporary_password_accepted` | `POST /auth/session-started`, `POST /auth/mfa-enabled`, the post-authentication trigger |
| `auth` | `first_sign_in_completed` (tenant pool: an invited user's first session; the status before and after) | `POST /auth/session-started` |
| `audit` | `exported` (an Audit history or ingestion history CSV: who, the filters, the row count) | The API |
| `security` | `file_quarantined` (tenant, uploader, batch and document IDs, GuardDuty's threat name, the quarantine key and source version; never a file name or content) | The scan Lambda, which also publishes a security notice |
| `security` | `package_threat_found` (temporary packages, 2026-12-27: tenant, uploader, package and file IDs, the file's kind, GuardDuty's threat name; there is no file name, and no key) | The cases Lambda, which also publishes a security notice |
| `document` | `package_created` (how many files, how many of each kind, the file period in days), `package_withdrawn`, `package_files_removed` (a fixed reason, how many files were marked and objects removed, whether the prefix was seen empty and whether that was recorded as the proof, and which function did it); target type `package`, never a label | The API (tenant admins), the cases Lambda and the sweeper (the actor is the system) |
| `document` | `reprocess_requested`, `marked_reviewed`, `companion_replace_requested` | The API (tenant admins) |
| `document` | `companion_replaced`, `companion_attached`, `companion_replace_rejected` (checked and refused: invalid, infected, or not what was registered), `companion_replace_expired` (never arrived, or never scanned) | The scan Lambda and the sweeper; every request ends in exactly one of these |
| `document` | `file_removed` (one a file: a companion or a PDF), `batch_closed`, `batch_discarded` (each with the batch and document IDs, the file's kind, how it was done: `close_dialog`, `row_menu`, `portal`, `upload_script`, `not_stated` or `system`, a fixed reason code, the counts for a batch, and the session: the sign-in's `session_started` row ID; never a file name or document text) | The API (tenant admins; `via` is the caller's claim) and the sweeper (a batch open 24 hours; the actor is the system) |
| `document` | `field_definition_created`, `field_definition_changed`, `form_created`, `form_changed`, `envelope_type_created`, `envelope_type_changed`, `envelope_type_reasons_changed`, `envelope_assigned`, `envelope_applied`, `batch_envelope_chosen` (envelope types, slice 1, 2026-12-22: IDs, versions, counts and reason codes; never a code, a title or a field's name, which are the tenant's wording) | The API (tenant admins) |
| `document` | `contract_analysis_run` (Contract Analysis, 2026-12-25: the analysis's ID, how many documents, pages and findings, the model's catalog name, whether the model answered, how it ended and the check's version; never a finding's code or words, a file name or a value) | The API (tenant admins and users) |
| `tenant` | `analysis_models_changed` (the catalog names of the models a tenant allows for Contract Analysis and its default, before and after) | The API (tenant admins) |

- `detail` holds the values before and after. Never store passwords, tokens or codes.
- **A row whose target is a tenant's own definition (`document_type`, `field_definition`,
  `form`, `envelope_type`) is served to master roles without its target label** (owner,
  2026-12-22): Audit history and its CSV export show the target's ID in its place. Rows
  already stored are not changed.
- Append-only: `app_tenant` and the trigger Lambdas' role (`audit_writer`) get `INSERT`
  only; no role used by the application has `UPDATE` or `DELETE` on `audit_log`.
  `platform_reader` gets `SELECT` on it for the audit page.
- Trigger Lambdas run in the VPC and must never block a sign-in: on failure they log an
  error, raise an alarm and let the sign-in proceed. The trigger only queues the event on
  SQS; a consumer Lambda writes the row as `audit_writer` (Aurora at 0 ACU takes longer to
  resume than Cognito waits for a trigger).
- A row's `detail` never holds tenant content: master roles read audit rows. Codes, IDs and
  counts only; a companion file's custom keys are never named.
- Keep 13 months online in monthly partitions.
- Failed sign-in attempts are not recorded in this deployment.

## 7b. Models

- `ai_models` is the catalog. Seed it with Claude Haiku 4.5
  (`us.anthropic.claude-haiku-4-5-20251001-v1:0`), Claude Sonnet 4.6
  (`us.anthropic.claude-sonnet-4-6`) and Claude Opus 4.6 (`us.anthropic.claude-opus-4-6-v1`),
  each approved for both jobs. The API and worker IAM roles may invoke only these
  inference profiles. Verify each profile with a test call before seeding.
- The master admin sets, per tenant and per job, which catalog models are available
  (`tenant_models`). New tenants start with Haiku 4.5 for ingest and Sonnet 4.6 for query.
- The tenant admin selects `tenants.extraction_model` and `tenants.answer_model` from the
  tenant's available models. The API rejects a model that isn't available to that tenant
  for that job.
- Each job always has at least one available model and exactly one selected. If the
  master admin removes a tenant's selected model, set the selection to the tenant's
  first remaining available model in the same transaction and audit both changes.
- A new ingest model applies to documents ingested after the change. Question routing
  always uses Haiku 4.5. If the selected query model is throttled or unavailable, retry
  once, then answer with Sonnet 4.6 and record the swap in `chat_audit`.
- Audit `models_available_changed` (master admin) and `model_selected` (tenant admin)
  with before and after values.
- **Since 2026-12-13** (section 14, "Model selection"): new tenants start with Claude Haiku
  5.5 for both jobs; a model a tenant has selected cannot be retired; every catalog model
  with the `query` job may be chosen for AI questions; a question has a cost cap.

## 8. Ingestion pipeline

Trigger: a PDF starts only when its batch is closed **and** its malware scan is clean.

1. **Intake.** The browser uploads to `inbox/{batch_id}/` with 15-minute presigned PUT
   links. A companion file is paired with its PDF by base name.
2. **Malware scan.** GuardDuty publishes a `GuardDuty Malware Protection Object Scan
   Result` event to EventBridge. A Lambda records the result. `NO_THREATS_FOUND` makes
   the file eligible; `THREATS_FOUND` moves it to `quarantine/` and sets `quarantined`;
   `UNSUPPORTED`, `FAILED` and `ACCESS_DENIED` set `on_hold`. The same Lambda checks the
   stored size and SHA-256 against the registration, pins the version that scanned clean
   (only that version is ever used), and validates a companion file. A quarantine writes a
   `security` audit row and publishes a security notice to its own SNS topic. A file with
   no scan result after 30 minutes is put on hold by the sweeper, with an alarm.
3. **Start.** When a batch closes, or a scan result arrives for a closed batch, eligible
   PDFs are queued on SQS, one Step Functions execution per PDF. A dead-letter queue
   catches repeated failures.
4. **Fingerprint.** SHA-256. If the tenant already has a document with that hash, set
   `duplicate`, point `duplicate_of` at it and stop (a `failed` document is not an
   original). A file that does not begin with `%PDF-` fails (`not_a_pdf`). The Lambda never
   opens the PDF: no Lambda runs a PDF parser. Then the worker task's first step, **inspect**,
   opens it in the sandbox: a password-protected PDF is put `on_hold` (`pdf_encrypted`), one
   that cannot be opened fails (`pdf_unreadable`), and otherwise the page count is stored and
   the PDF is copied to `originals/`. Never modify the PDF. **A document with more pages than
   its tenant's page limit fails here (`over_page_limit`)**, before the text step and before
   any copy, so nothing of it goes to Textract or Bedrock; its page count and the limit it
   was held to are kept, and "Process again" works once the limit is raised (owner,
   2026-11-28).
5. **Text.** Read the embedded text layer with `pypdfium2`, in the sandbox. Score each page;
   pages that fail go to Textract `DetectDocumentText`. Write `derived/text/{doc}.json` and
   the `pages` rows. Do not use PyMuPDF (AGPL), and do not use `pdfplumber` (owner,
   2026-11-24). As built (owner, 2026-11-27; section 14 has each decision):
   - A page's score is 1.0 if it is blank, 0.0 if annotations draw on it (form fields,
     stamps; not a form field with no area or hidden, which draws nothing: owner,
     2026-12-01) or it has content and no text, and otherwise its text's legibility times the
     share of the page that no image covers. A page below `textQualityThreshold` (0.90) goes
     to Textract, so a page with an image over about a tenth of it does, whatever its text
     layer says.
   - Such a page is drawn in the sandbox as a greyscale PNG and sent to Textract as bytes,
     one page a call, by the worker task with its own role, through the VPC's Textract
     endpoint. Textract never reads a bucket.
   - A page is `native` or `ocr`. An `ocr` page whose text layer reads well keeps that text
     beside Textract's, marked as not its source. Only a page's source text feeds extraction,
     search and embedding.
   - A document with more than `textMaxPages` (1,000) pages fails (`too_many_pages`). A page
     Textract will not take is recorded as unread and the document goes on.
6. **Split into forms.** Assign every page to a part. Rules first (form titles, form
   numbers, "Page 1 of 3" markers), then the extraction model for the rest. The e-sign
   audit trail, typically the last pages, is its own part.
7. **Signer details.** The extraction model reads the audit-trail part into `signers`
   and `signing_events`. `pyHanko` checks any PDF signature or seal for changes after
   signing and fills `signature_check`.
8. **Extract fields.** For each part, call the extraction model with the part's schema
   as its only tool (Bedrock Converse; tool choice `auto` with the instruction to call it,
   not forced: section 14) and validate the result with the same Pydantic class. Ship four schemas: `LoanApplication`, `Paystub`, `IdDocument` and the fallback
   `GeneralForm` (title, parties, dates, amounts, reference numbers). Every field
   carries `value`, `page` and `confidence`. Validation failure: retry once, then
   `needs_review`. Any field with confidence below 0.7 also sets `needs_review`.
   As built in stage 3b (2026-11-29; section 14 and `CLAUDE.md` have each decision):
   - **Split.** Rules in code first: a form's title or an audit trail's markers in a page's
     heading; a page with no title that says "Page 2 of 3", or with no text, goes on from the
     page before it. The pages no rule placed go to the model, the first 1,500 characters of
     each, 40 pages a call, one of five form types a page (`loan_application`, `paystub`,
     `id_document`, `audit_trail`, `general_form`). A titled page starts a new part.
     **A specific type from the model needs evidence** (owner, 2026-12-03; section 14):
     the page's own title line, which code must find on the page as a title; otherwise
     the page is a general form.
   - **Signer details.** One call for the audit-trail part. Every value is checked and typed
     in code before it goes to the database: a time must carry its zone, an address must be
     an IP address; a value that is not is left out and counted. **The signature check**
     (built 2026-12-03; section 14) runs in a sandbox child: one `signature_check` row an
     attempt, `none`, `not_modified`, `modified` (a reason for review) or `unchecked` (a
     reason for review, never a failure). A document processed before it has no row, and
     its panel reads "Digital signatures were not checked when this document was
     processed."
   - **Stamps on the pages** (built 2026-12-02; section 14). In the same step, by rule and
     never by a model, on the pages of forms only: a signature stamp (a name, then brackets
     that hold a date and a time with its zone) and the envelope ID stamped in a page's
     heading. Each is a `signature_stamps` row. When an audit trail was read and names a
     signer, the two are compared.
   - **Extract fields.** One call a part (windows of whole pages with a page of overlap for
     a part longer than 120,000 characters). A form's answer is a list of fields, each with
     its name (one of the form's own), value, page, confidence and a quote from the page. A
     general form's fields also carry the form's own label. Each value is grounded against
     its page. Sensitive values are masked in the database. The step writes the fields
     object and moves the content pointer.
   - **What is sent to the model** is the source text of the pages and nothing else of the
     document, as data in its own block: the instructions are fixed text in the system
     prompt.
   - **Reasons for review** are recorded on the three steps' events (`validation_failed`,
     `low_confidence`, `ungrounded_value`, `low_split_confidence`, `empty_form`,
     `page_text_truncated`, `extraction_incomplete`, `no_signer_read`,
     `no_signing_event_read`, `value_dropped`, `date_order_unclear`, `value_as_written`, and
     the two signature reasons once the check exists) and applied in stage 4. An audit-trail form from which no signer, or no signing
     event, was read is flagged whatever the reason, and so is any value left out in code
     (owner, 2026-11-29).
9. **Companion file.** Validate with plain code, never the model. Store reserved keys as
   set out below and every custom pair in `document_labels`. It runs as a Lambda step, not
   inside the worker task (it is plain JSON and needs no sandbox), and copies the companion
   file beside the PDF in `originals/`. Since stage 4b it runs before the task, because the
   task's last write is the document's final status. The values are stored by version;
   nothing is deleted.
10. **Embed and index.** Chunk by section with page numbers and word positions, embed,
    write to the tenant's vector index with document ID and page as metadata, write
    `search_tsv`, set `ready`. As decided for stage 4 (owner, 2026-11-30; section 14): a
    chunk lies inside one page; its text is stored whole beside its vector, under the
    tenant's key; a `chunks` row holds its place and its digest; **`search_tsv` is not
    written**, so page text stays out of the database; and the status set is `ready` or
    `needs_review`, by the reasons for review the attempt recorded.

Each step writes a `document_events` row and each model call an `ai_usage` row.
Compute: Lambda (with Powertools) for steps 2 to 4, step 9 and status updates; a Fargate
worker task for the inspection and steps 5 to 8 and 10. Idempotency is keyed on tenant and
hash.

The worker (owner decisions, 2026-11-24; `CLAUDE.md` has the detail):

- **One task per document attempt**, started by Step Functions (`ecs:runTask.sync`), at most
  `workerMaxPerTenant` (5) at once per tenant. A document never fails for lack of a slot or
  of capacity: it waits and tries again.
- **Bound to one document.** The state machine's `claim` step creates an attempt grant; the
  task gets the document ID, the attempt and the grant's token, and nothing else. It asks
  the TSS at `/resolve-worker`, naming no tenant, and gets credentials for that document's
  exact keys only. It signs in to the database as `app_worker`, bound to the same grant.
- **PDFs are opened only in a sandbox child**: another user, no network, no environment, CPU,
  memory, time and output limits, a seccomp filter. The parent holds the credentials, never
  opens a PDF, and trusts nothing the child returns beyond a small validated result.
- **Attempts.** "Process again" (tenant admins) starts a new attempt of a document from the
  upload at the version that scanned clean. Every event and derived row carries its attempt;
  a superseded attempt writes nothing; old results are kept and read through pointers.
- **A failed step names itself**: the document's code is `{step}_failed`. Tenants see plain
  words; master admins also see the error's type, never its message.
- Every AI call writes an `ai_usage` row. No prompt or response content is logged anywhere.
  Bedrock and Textract throttling is retried with backoff. Textract and Bedrock are called
  with the worker's own role and bytes; Rekognition only with tenant credentials.
- **Page text and pictures leave the sandbox by the page channel**: a pipe the parent opened
  and reads one record at a time. A child's standard output is still one small object of
  numbers and codes, and the child still writes no file. The parent never opens a picture.
- **Extracted text is content chosen by whoever made the PDF**: it is data, never
  instructions, when it is shown to a model.
- Before content first goes to Textract or Bedrock, re-check the AI services opt-out policy
  and that model invocation logging is off, and show the owner the output.
- Only `ready` documents are retrieved. "Mark as reviewed" (tenant admins) moves
  `needs_review` to `ready`; `needs_review` documents are still indexed.

Stages of steps 5 to 10 (each a deploy and the owner's checks):

| Stage | Builds | Content to AI services | Status |
| --- | --- | --- | --- |
| 1 | The worker task, the attempt grant, the sandbox, `app_worker`; attempts and "Process again"; step 9; companion attach and replace; the quarantine notice; "Mark as reviewed" (migrations `0010`, `0011`) | None | Complete, verified 2026-11-27 |
| 2 | Step 5: text layer, Textract for pages that fail the quality score (migration `0012`) | Textract | Complete, verified in dev 2026-11-27 |
| 3 | Steps 6, 7, 8: split, signer details, `pyHanko`, field extraction (migrations `0014`, `0015`) | Bedrock (Claude) | 3a (the Bedrock plumbing) and 3b (the three steps, the panel, the cost cap, text reuse), with the change after 3b's first run, deployed and **verified in dev on Isolation Test A** (2026-11-29 and 2026-11-30). Still open: a short repeat on Infinity Loans, and the signature check's sandbox job, on or after 2026-12-03. **The envelope-stamp capture and the signature stamps on the pages are deployed and verified in dev (2026-12-02, migration `0019`)** |
| 4 | Step 10: chunk, embed, index; final statuses; the Titan catalog row (migration `0016`) | Bedrock (Titan) | The plan is approved (2026-11-30; section 14). Two deploys. **4a, the plumbing, is deployed and verified in dev (2026-12-01)**: no tenant content goes to the embedding model in it. **4b, the step itself, is deployed and verified in dev (2026-12-01)** |

Until stage 4b is deployed, a document that passes its steps stays `processing`. From 4b the
final status is set inside the worker task, at its last write, and the companion step runs
before the claim: Fargate takes about 30 seconds to stop a task, and nothing should wait for
that (owner, 2026-11-27). A document left at `processing` by an attempt before 4b reaches a
final status by "Process again".

Treat document text as untrusted input. The model gets no tools beyond the extraction
schema, and nothing it returns chooses a tenant, a bucket or a SQL statement.

### Companion file, version 1

A flat JSON object, one per PDF, named with the PDF's base name (`smith-package.pdf`,
`smith-package.json`). It holds reserved keys and any custom keys. Every key is optional.

```json
{
  "TenantID": "7f3a91c2-...",
  "ApplicationId": "APP-2026-00123",
  "LoanNumber": "",
  "CreateDate": "2026-10-28",
  "CompleteDate": "2026-11-02",
  "Signer1Name": "Jane Smith",
  "Signer1Email": "jane@example.com",
  "Signer1Phone": "+14045550100",
  "Signer1Location": "Atlanta, GA",
  "CosignerName": "John Smith",
  "LoanTerm": 360,
  "LoanMaturityDate": "2056-12-01",
  "LoanInterestRate": 6.125,
  "Branch": "Atlanta"
}
```

Reserved keys, matched case-insensitively:

| Key | Type | Handling |
| --- | --- | --- |
| `TenantID` | UUID | Check only: must equal the token's tenant, or reject the file. Never used to choose a tenant |
| `ApplicationId` | text | `documents.application_ref` |
| `LoanNumber` | text | `documents.loan_number` |
| `CreateDate`, `CompleteDate` | date, YYYY-MM-DD | `documents.package_created_on`, `documents.package_completed_on` |
| `Signer{1..3}Name`, `Signer{1..3}Email`, `Signer{1..3}Phone`, `Signer{1..3}Location` | text | One `signers` row per signer with `source = companion` and `location` |
| `CosignerName` | text | `documents.cosigner_name` |
| `LoanTerm` | integer, months | `companion_loan_terms.term_months` |
| `LoanMaturityDate` | date | `companion_loan_terms.maturity_date` |
| `LoanInterestRate` | number, annual percent | `companion_loan_terms.rate` |

Any other key is a custom field stored in `document_labels`. Custom keys match
`^[A-Za-z][A-Za-z0-9_]{0,63}$`. Values are strings (up to 500 characters), numbers or
booleans. No nesting, at most 50 custom keys, at most 64 KB.

Companion values never overwrite what the pipeline reads from the PDF. Both are stored
with their source.

### Companion file, version 2 (owner, 2026-12-06; designed, built with step 9)

Version 1 as it is, and one more reserved key, `SupportingFiles`, the one key that may
hold a list. A file that has it must also say `"CompanionVersion": 2`; a file without
`CompanionVersion` is version 1 and is read exactly as today. Written as a contract a
signing platform can export.

```json
{
  "CompanionVersion": 2,
  "ApplicationId": "APP-2026-00123",
  "SupportingFiles": [
    {"FileName": "smith-id-photo.jpg", "Sha256": "9f2c...", "TypeCode": "id_verification_photo"},
    {"FileName": "smith-paystub.pdf", "Sha256": "41ab...", "TypeCode": "proof_of_income"}
  ]
}
```

| Key | Rule |
| --- | --- |
| `CompanionVersion` | Integer, 1 or 2. Required with `SupportingFiles` |
| `SupportingFiles` | A list of at most 20 entries, each an object with exactly the three keys below; no other nesting |
| `FileName` | 1 to 255 characters, no path, ending `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff` or `.pdf`; unique in the list; never the PDF's or the companion file's own name |
| `Sha256` | 64 lowercase hexadecimal characters: the SHA-256 of the file's exact bytes |
| `TypeCode` | One of the platform's codes (section 8a) |

Keys are matched case-insensitively, as in version 1. The 64 KB limit and every version 1
rule stay. An unknown key inside an entry, or an entry that breaks a rule, rejects the
companion file with every problem listed, as today.

## 8a. Supporting files and fraud scoring

> **DEFERRED (owner, 2026-12-13; written here on 2026-12-26). Build none of it. The face
> collections are left as they are.** The four tables this section uses (`attachments`,
> `faces`, `face_matches` and `fraud_scores`) and each tenant's face collection stay,
> empty and unused (owner, 2026-12-26). Text-only checks go into Contract Analysis first
> (section 14). This section stays as the record of the earlier design.

First version. Build it end to end; do not spend time tuning weights or thresholds.
Show both scores in the portal with an "Experimental" label.

### Supporting files

Supporting files are separate files that belong to one primary PDF: identity verification
photos, stipulations and other typed files. They are never pages of the signed PDF. A
signing platform or the tenant exports them with the PDF and its companion file, and the
companion file links each one (owner, 2026-12-06; this replaces upload by a tenant admin and
pairing by file name).

- **The link** is the companion file's `SupportingFiles` list (companion file version 2,
  section 8): for each file its `FileName`, its `Sha256` (of the exact bytes exported) and
  its `TypeCode`, from the platform's list: `id_verification_photo`, `id_document_front`,
  `id_document_back`, `stipulation`, `proof_of_income`, `proof_of_address`. A tenant cannot
  add a code.
- **Arrival:** in the same batch upload as its PDF and companion file. A file is matched to
  the PDF whose companion file names it, by its exact file name in that batch, and to
  nothing else.
- **Each with its own code:**
  - a linked file that is not in the batch when it closes: `supporting_file_missing`; the
    document needs review;
  - a file no companion file links: it is held under `supporting_file_unlinked` and shown in
    the batch, and **the batch still closes**: one stray file never blocks the documents
    beside it (owner, 2026-12-06);
  - a file whose stored bytes do not have the SHA-256 the companion file states: the file is
    held, **and the document it belongs to is set to `needs_review` under
    `supporting_file_hash_mismatch`**, which no envelope type's policy can ever waive.
- **Scan and form:** scanned by GuardDuty like every upload (a threat quarantines the file,
  with a security notice). Accepted: JPEG, PNG and TIFF up to 20 MB, PDF up to 100 MB,
  told by the file's own bytes in a sandbox child, not by its name. The hash is checked
  first, on the bytes as exported.
- **Metadata** (location, device, times, a name) is removed in a sandbox child **without
  re-encoding the pixels wherever the format allows**, because an identity photo's quality
  matters to step 9's authenticity scoring (owner, 2026-12-06):

  | Format | How | Pixels re-encoded |
  | --- | --- | --- |
  | JPEG | Drop the Exif and XMP (APP1), IPTC (APP13) and comment segments, and the Exif thumbnail with them (a thumbnail can show the photo before it was cropped). Keep the colour profile (APP2). Write back only the orientation, as a minimal Exif, so the photo still shows upright | No |
  | PNG | Drop the `tEXt`, `zTXt`, `iTXt`, `eXIf` and `tIME` chunks | No |
  | TIFF | Rewrite each image directory without the Exif, GPS, XMP and IPTC tags and the text tags (artist, software, date and time, description, make, model); the image data is copied as it is | No |
  | PDF | Remove the document information dictionary and the XMP metadata stream, and write the file again; the pages' content is copied as it is | No |

  **None of the accepted formats needs re-encoding.** Re-encoding is the fallback only for a
  format added later whose metadata cannot be taken apart from its image (whether HEIC is
  accepted is open, below). A file whose metadata cannot be parsed apart is held under its
  own code, never re-encoded silently.
- **Storage:** only in the tenant's bucket under the tenant's key,
  `originals/{doc_id}/supporting/{file_id}.{ext}`; never in the database, which holds the
  file's ID, name, type code, sizes and both hashes. An identity photo is always
  sensitive: opening one is audited like opening a PDF, and no master view shows any
  supporting file. **No supporting file goes to any AI service in this design**; scoring
  is decided with the step that builds it.
- **Envelope types** may list the supporting file types they expect (a code and how
  many); one missing sets `needs_review` under `supporting_file_expected`.
- **Sending a supporting file to Textract or Rekognition** (the fraud scores below) is
  subject to the AI services checks (section 6, rule 6, and `check_deployment.py
  --ai-services`) and to the owner's rule for third parties' documents (CLAUDE.md, working
  rules), as every document is.
- **Open questions for step 9, not decided:**
  - whether HEIC is accepted: it depends on what the partner platform exports;
  - a retention rule for `inbox/`, covering supporting files and PDFs alike, and whether an
    original photo is kept anywhere once its stripped copy is stored. **Today every inbox
    upload is kept and nothing deletes it** (known limit 10 of build step 6): a photo's
    upload, its metadata included, stays in `inbox/` under Object Lock.

### Scores

Both scores are integers from 0 to 100; low means look closer. Each starts at 100 and
loses points per signal. Signals, points and thresholds live in one versioned rules
module (`rules_version`); every deduction is stored as a reason with its code, text,
points and the page or attachment it refers to. A document with nothing to score gets
no row, not a score of 100.

Stipulation authenticity score, one per attachment:

| Signal | Source |
| --- | --- |
| Editing software named in PDF or image metadata; PDF modified after creation | Code |
| Image identical (SHA-256) to an attachment on another document in the tenant | Code |
| Paystub arithmetic: gross less deductions equals net; year-to-date fits the pay period | Extraction model, returned as pass or fail per check |
| Employer, borrower name or income disagrees with the primary document's fields | Code over extracted fields |
| Same employer and figures under a different borrower in the tenant | SQL under RLS |

Identity photo score, one per primary document, only when
`tenants.identity_scoring_enabled` is true (true for the two seeded business tenants,
false by default for new tenants):

1. Find ID document and live photo images: pages of the primary PDF that the split step
   classifies as such (render at 200 dpi), plus attachments of those kinds.
2. Amazon Rekognition `DetectFaces`; keep the largest face; store the crop and a `faces`
   row. Send image bytes, not S3 references.
3. `CompareFaces` between the ID face and the live photo in the same document.
4. `IndexFaces` into the tenant's collection, then `SearchFaces` for the same face on
   other documents.
5. Deduct for: ID photo and live photo not matching; the same face on another document
   whose ID name, birth date or ID number differs; an identical image file reused.

Rules for faces:

- Never send a face image to Claude and never ask a model to identify or compare faces.
  Claude only reads the printed text on an ID through the `IdDocument` schema.
- One Rekognition collection per tenant, reached only with TSS-issued tenant
  credentials. Add a cross-tenant face search to `tests/isolation`.
- Rekognition does not document customer-managed keys for face vectors. Do not describe
  face data as encrypted with the tenant's key.
- Confirm the organization's AI services opt-out policy covers Rekognition before use.
- Use only synthetic or consented test photos in this environment.

### Portal and chat

- Fraud review screen: scored documents, lowest score first; filters for score kind,
  "below" threshold, date range and review state. A row opens the reasons, each with its
  points and a link to the page or image, and Confirm or Dismiss with a note.
- Ingestion history (tenant view) gains two columns: identity score and lowest
  stipulation score. The master view shows neither.
- Write a short text summary of each document's scores and reasons into the tenant's
  vector index, so a question about one application can cite them. Listing or counting
  across applications is done with the Fraud review filters, not chat.
- Scores never block, reject or change a document.

## 9. AI questions

1. Embed the question and search the tenant's vector index; also run a Postgres
   full-text search under RLS. Merge to the top passages with document and page.
   (Owner, 2026-11-30, section 14: `pages.search_tsv` is empty, and step 7's plan decides
   what lexical search needs and where it may live. And a search hit counts only against
   its `chunks` row: step 7 may not be built without that check.)
2. Call the answer model with only those passages. It must cite each claim by document
   and page and reply that the documents don't answer the question when they don't.
   **2a. A list, a count or a filter over the tenant's documents is answered from the
   extracted fields, by code** (owner, 2026-12-21 and 2026-12-22: the narrow version;
   section 14, "AI questions: a list answered by code").
   1. **The model plans, and never writes a query.** The answer call carries a second
      tool, `list_documents`. A plan is: up to three conditions, each of one or more
      fields, a comparison and a value; at most one thing to sort by, with a direction;
      whether only the first row of that order is wanted. **A plan holds no sentence:
      nothing in a list answer is a model's wording** (owner, 2026-12-22; the plan's one
      sentence of the first version said, once, what the plan did not do). A plan may have
      no condition when it has a sort. A field is
      named by an ID from a list the request carries as data (F1, F2, ...). A comparison
      is one of: equal, not equal, above, at least, below, at most, between, has a value,
      has no value. **The request states today's date, as a date in UTC and said to be
      UTC, as the first thing in its data** (owner, 2026-12-22), and the instructions, which
      are fixed text and hold no date, say what to work out from it: a day or a month with
      no year is the most recent one that is not in the future; "last month", "this year",
      "the past 30 days" and the like are counted from today.
   2. **The fields are the built-in forms' own, and the signed date.** Every field of a
      loan application, a pay stub and an identity document that is not masked; and one
      signed date a document: the latest signing time among its audit trail's signers, as
      a date in UTC. **A general form's fields are not covered.** The list gives each
      field's kind, its name and how many ready documents have it. Every word of it is
      the platform's own.
   3. **Code runs the plan over every `ready` document of the tenant**, at each
      document's content attempt, in the tenant's own transaction. The statements are
      fixed: a plan supplies parameters and never a word of a statement. Only a value
      that is grounded, not flagged (`another_label`, `role_term_differs`), not masked and
      readable as its kind (`value_number`, `value_date`) is compared. Text and codes are
      compared for equality only, ignoring case and spacing. Several fields in one
      condition are the same thing in different forms: a value of any of them may meet it.
   4. **"Has no value" is asked only of the documents that have the field's form.** A
      document without that form is counted under "no such field" and is never a match.
      The tool's own words say so.
   5. **Code writes the answer**: the count, always exact, and said when rows were left
      out; and the rows, at most 50, each under its document's name with the values of
      the fields the plan named. For the first of an order, every document that shares
      the first value is shown, up to the same 50 rows; **the count says how many share it,
      never how many rows are shown** (owner, 2026-12-23: a tie of more than 50 was
      counted as 50), and says so when rows were left out. The sentence above them says
      "with the documents that share it, 50 at most" (owner, 2026-12-25: "every document"
      was untrue of a larger tie). **Above the rows, before the count, stand the conditions
      and the order in the code's own words**, made from the plan that ran: the field, the
      comparison and the value of each condition, and the field the list is sorted by,
      named in full.
   5a. **The question's audit row says how it was answered** (owner, 2026-12-25;
      migration `0034`; `assay_schemas.listaudit`): `passages` or `list`; for a list the
      plan as codes (each field by its form's fixed type and its own fixed name, the
      comparison, the kind, the sort; **no value**), the answer's counts, and the IDs of
      the documents it listed, 50 at most; and a refused plan's fixed code. Written with
      the row, by the tenant's own session. No route returns them, and no master role,
      lookup role or view has them.
   6. **Every list answer says what it searched and what it did not**, for every user,
      where any other answer says what it drew on: the fields that were treated as the
      asked thing; of the tenant's ready documents, how many matched, how many had no
      such field and how many had a value that could not be compared; and how many have
      none of the built-in forms, and so are not covered at all. **When the plan names the
      signed date, the documents that lack it because they have no audit trail are counted
      and said in those words, never as "no such field"** (owner, 2026-12-22). An audit
      trail that names no signing time does not match, and is not such a document.
      The conditions and the order stand above the rows (point 5); the line repeats them
      only for an answer whose text does not have them, as one stored before 2026-12-23.
      The words are made from the plan kept with the answer. **Its numbers add up to the
      ready documents**: matched, did not
      match, had no such field (or no audit trail), had a value that could not be
      compared. By the signed date alone, the line's last sentence says that the signed
      date is read from any document's audit trail, a general form's included.
   7. **A question no field covers is not a list.** The instructions say to answer it as
      step 2 does and never to use a field that means something else. A plan that code
      will not run (a field that is not on the list, a comparison that does not fit the
      field's kind, a value that does not read as that kind, more than three conditions,
      a first row with no order) is refused by a fixed code, and the question is asked
      once more without the list tool and answered as step 2 answers it.
   8. **One call.** The plan is the answer call's own reply: a list question has the
      usage row of any question and counts against the same cap. The plan's values and
      the rows are kept with the answer under `chat/` in the tenant's bucket, and in no
      database row and no log line; the log has the plan as codes and numbers. No master
      role sees a plan, a row or a count.
   9. A row cites its document and the page of the first value it shows. The documents a
      list answer names are carried into the next question as any cited document is, and
      the next question's model is shown that answer by labels, with no file name and no
      value.
3. Stream the answer to the browser as server-sent events, followed by the citations.
4. Write the question, passages and answer to `chat/` in the tenant's bucket, a
   `chat_audit` row and an `ai_usage` row.

Conversations are multi-turn and visible only to the user who started them. Retrieval
covers only documents with status `ready`. All storage and vector access goes through a
TSS context for the token's tenant.

## 10. API

All routes are under `/api`. Tenant routes accept tenant-pool tokens; admin routes
accept platform-pool tokens only. Enforce every permission in the API; the portal only
hides what a role can't do. Generate the portal's API client from the OpenAPI schema.

| Route | Roles | Does |
| --- | --- | --- |
| `GET /me` | All | User, role, tenant name |
| `GET /users`, `POST /users` | tenant-admin | List; invite (name, email, role) |
| `PATCH /users/{id}` | tenant-admin | Change role, disable, enable |
| `POST /users/{id}/resend-invite`, `POST /users/{id}/reset-password` | tenant-admin | As named |
| `POST /users/{id}/reset-mfa` | tenant-admin | Reset MFA; the target must be a tenant-user in the same tenant |
| `POST /batches`, `GET /batches/{id}` | tenant-admin | Open a batch; read it with its files |
| `GET /batches` | tenant-admin, tenant-user | List batches (`status`, `mine`), for the history's batch filter |
| `POST /batches/{id}/files` | tenant-admin | Register files; return a presigned link for each |
| `DELETE /batches/{id}/files/{file_id}` | tenant-admin | Remove a file from an open batch |
| `POST /batches/{id}/close`, `DELETE /batches/{id}` | tenant-admin | Close and start processing; discard |
| `GET /documents` | tenant-admin, tenant-user | Ingestion history: `from`, `to`, `status`, `batch_id`, `sort`, `page`, `format=csv` |
| `GET /documents/{id}`, `GET /documents/{id}/pdf-url` | tenant-admin, tenant-user | Detail with events and parts; short-lived view link |
| `POST /documents/{id}/reprocess` | tenant-admin | "Process again": a new attempt. Refused while an attempt is under way, and for a quarantined, on-hold, duplicate or discarded document |
| `POST /documents/{id}/reviewed` | tenant-admin | "Mark as reviewed": `needs_review` becomes `ready` |
| `POST /documents/{id}/companion` | tenant-admin | Attach or replace the companion file; returns a presigned link. It is scanned and validated like any upload and takes effect only if clean and valid |
| `GET /chat/conversations`, `POST /chat/conversations` | tenant-admin, tenant-user | List own; start one |
| `POST /chat/conversations/{id}/messages` | tenant-admin, tenant-user | Ask; stream answer and citations |
| `GET /fraud-scores` | tenant-admin, tenant-user | Scored documents: `kind`, `below`, `from`, `to`, `review_state`, `sort`, `page` |
| `GET /documents/{id}/fraud` | tenant-admin, tenant-user | Scores and reasons for one document and its attachments |
| `POST /fraud-scores/{id}/review` | tenant-admin, tenant-user | Mark confirmed or dismissed, with a note |
| `GET /admin/tenants` | master-admin, master-user | List tenants |
| `POST /admin/tenants` | master-admin | Add a tenant (legal name, first admin's name and email) |
| `PATCH /admin/tenants/{id}`, `POST /admin/tenants/{id}/retry` | master-admin | Suspend, reactivate; retry provisioning |
| `GET /admin/tenants/{id}/admins` | master-admin, master-user | A tenant's admins: name, email, status |
| `POST /admin/users/{id}/reset-mfa` | master-admin | Reset MFA; the target must be a tenant-admin or the master-user |
| `GET /admin/tenants/{id}/models`, `PUT /admin/tenants/{id}/models` | master-admin (GET also master-user) | Read; set the models available to a tenant per job |
| `GET /settings/models`, `PUT /settings/models` | tenant-admin | Read available models and current selection; select the ingest and AI query models |
| `GET /settings/limits`, `PUT /settings/limits` | tenant-admin | Read the tenant's page limit and its ceiling; set the limit, up to the ceiling |
| `GET /settings/profile`, `PUT /settings/profile` | tenant-admin | Read and save the tenant's profile: display name, EIN (in full here and nowhere else), address, phone, three contact email addresses. The legal name is read-only |
| `GET /admin/tenants/{id}/profile` | master-admin, master-user | A tenant's profile with the EIN's last four digits and no EIN |
| `PUT /admin/tenants/{id}/name` | master-admin | Change a business tenant's legal name |
| `GET /admin/tenants/{id}/limits`, `PUT /admin/tenants/{id}/limits` | master-admin (GET also master-user) | Read a tenant's page limit, its ceiling and the platform's; set the ceiling, up to the platform's (`textMaxPages`). Lowering it below the tenant's limit lowers that limit in the same change |
| `GET /admin/audit` | master-admin, master-user | Audit history: `from`, `to`, `tenant_id`, `category` (auth, user, tenant), `actor_email`, `sort`, `page`, `format=csv` |
| `POST /auth/signed-out` | All | Records a sign-out; the portal calls it before Cognito logout |
| `POST /auth/session-started`, `POST /auth/password-changed` | All | Record the start of a session (once per sign-in) and a password change |
| `POST /auth/mfa-enabled` | tenant-admin, tenant-user | Records MFA enrolment, after checking with Cognito that TOTP is on |
| `GET /admin/ingestion` | master-admin, master-user | Cross-tenant history: same filters plus `tenant_id` |
| `GET /admin/ingestion/{id}` | master-admin, master-user | One document's pipeline steps, times and error codes; no file name |

Rules: an admin can't change their own role or disable themselves; a tenant always keeps
one active admin; one open batch per user; a batch can't close while it holds an invalid
or unmatched companion file (including one whose `TenantID` doesn't match); an open batch closes automatically after 24 hours; a
suspended tenant's users can't sign in or upload. Limits: 100 MB per PDF, the tenant's page
limit per PDF (default 100, under the tenant's ceiling, default 250, under the platform's
1,000, `textMaxPages`; each checked by the pipeline, not at upload), 25 MB per
attachment, 200 primary PDFs per batch, 20 attachments per PDF, 64 KB per companion file,
50 files per registration request, file names up to 255 characters, `.pdf` and `.json`
only. Every user and tenant change writes an `audit_log` row, and so does every CSV export
and every document action (section 7a).

Duration, in both history views and both CSV exports (owner, 2026-11-25): from the
document's latest `queued` event (its batch closing, or its latest "Process again") to its
completion; from when it was received if it was never queued.

## 11. Portal

One React app served on both hosts; the host decides which user pool to sign in against,
and `GET /me` decides the navigation.

| Role | Screens | Lands on |
| --- | --- | --- |
| tenant-admin | Ask, Upload, Ingestion history, Fraud review, Users, Settings | Ask |
| tenant-user | Ask, Ingestion history, Fraud review | Ask |
| master-admin | Tenants, Ingestion history (all tenants), Audit history | Tenants |
| master-user | Tenants (read-only), Ingestion history (all tenants), Audit history | Tenants |

- **Shell.** Cloudscape app layout. Top bar: logo, tenant name, user name, Sign out, and
  a "Development" tag. Navy `#14213D` top bar and headings, gold `#F2B632` accents,
  `#B07D12` for gold text on white. Use `assets/assay-insights-mark.svg` as the favicon.
- **User menu.** Under the user's name: Change password (for every role) and Sign out.
- **Users.** Table: name, email, role, status, last sign-in. Invite dialog; row actions
  for role, disable or enable, resend invite, reset password, and reset MFA (tenant
  users only).
- **Tenants.** Table: name, kind, status, users, documents ingested, created. Add tenant
  dialog; live status while provisioning; Retry on failure; Suspend and Reactivate. A tenant's detail lists
  its admins with Reset MFA (hidden for the master user).
- **Audit history.** Newest first, 50 per page, server-side sort and filter, CSV export.
  Columns: time, tenant, actor, role, action, target, outcome. Filters: date range,
  tenant, category, actor's email. A row opens the before and after values, IP address
  and browser.
- **Models.** Master: a Models panel on a tenant's page with two checklists (Ingest, AI
  query) of catalog models; read-only for the master user. Tenant admin: a Settings
  screen with two dropdowns listing only the tenant's available models, each with its
  price per million tokens.
- **Limits.** Tenant admin: on the Settings screen, below the models, the largest document
  in pages, up to the ceiling shown. Master: a Limits panel on a tenant's page, below Models,
  with the tenant's page ceiling (the master admin changes it; read-only for the master user)
  and the tenant's own limit beside it. A document turned away for its page count says, in
  the tenant's panel, how many pages it has, what the limit is and what to do ("Raise the
  limit in Settings, then choose Process again"); the master view shows the two numbers.
- **Upload.** New batch (optional name), drop zone, file list with size, progress and
  "companion file matched" or "no companion file", inline validation errors, Close batch
  and Discard batch. Closing switches to that batch's ingestion history. No file goes
  missing without a word: every addition shows how many files were chosen and how many were
  added, until the next addition or until it is dismissed; files left out stay listed under
  "Not added" until dismissed; files cannot be chosen while an addition runs; and the reason
  an addition or a close was refused stays on the screen.
- **Ask.** Own conversations on the left, the conversation in the middle, a PDF.js
  viewer on the right. Answers stream; each citation chip shows file name and page and
  opens the PDF at that page with the passage highlighted. Empty state when no document
  is `ready`, with a link to Upload for admins.
- **Ingestion history.** One row per PDF, newest first, 50 per page, server-side sort
  and filter, CSV export, refresh every 10 seconds while any row is in progress.
  Filters: date range (today, 7 days, 30 days, custom), status, batch; the master view
  adds tenant. Tenant columns: received, batch, file name, pages, size, companion file,
  status, forms found, duration, uploaded by. Master columns: received, tenant, batch
  ID, document ID, pages, size, companion file, status, forms found, duration. A row
  opens a panel with each pipeline step, its time and any error; tenants also see the
  forms found and can open the PDF. The Text step's line says how many pages were read from
  the text layer, how many by OCR and how many could not be read, in both views.
- **Document actions** (tenant admins, in the tenant's ingestion history; owner,
  2026-11-24): "Process again" for one document or several selected, with a confirmation
  that says how many are Ready (running the AI steps again costs money); "Mark as reviewed";
  attach or replace the companion file. The document's panel shows the companion file's
  values and every companion upload with its problems in plain words; from stage 3 it also
  shows each form's extracted fields with page and confidence. Master views never show
  extracted or companion values.
- **Sessions.** The portal signs a user out after `portalIdleTimeoutMinutes` without
  activity in any of its tabs, with a warning 2 minutes before. Signing out in one tab signs
  out the portal's other tabs in that browser. A session that cannot be renewed ends on the
  sign-in screen with "Your session has ended. Sign in again to continue."
- **Every screen** has loading, empty and error states; destructive actions ask for
  confirmation; WCAG AA contrast and keyboard access.

## 12. Build order

1. Repo scaffold, CI checks, Pulumi project, DNS zone and certificate. Stop and give the
   owner the four name servers to enter at Squarespace.
2. Network, database, migrations, database roles and RLS.
3. Cognito pools, managed login branding, API skeleton with token verification, `GET /me`.
4. Tenant Storage Service, tenant provisioning, `tests/isolation`.
5. Portal shell, sign-in, Tenants and Users screens, `scripts/seed.py`.
6. Batches and upload, malware scan routing, pipeline steps 4 to 10, ingestion history
   for tenants and for the master tenant. Built in two halves: the first (batches, uploads,
   scan routing, fingerprint, both histories) and the second (steps 5 to 10, in the four
   stages of section 8) are complete, deployed and verified in dev (closed 2026-12-07).
7. Envelope types: tenant-defined types, recognition, extraction by definition, the review
   policy (section 14, "Envelope types").
8. AI questions with citations and the PDF viewer.
9. Supporting files linked from the companion file, the two fraud scores and the Fraud
   review screen (section 8a).
10. Acceptance checks below.

## 13. Done when

- [ ] All six seeded users can sign in; both master users and both tenant admins are
      forced through MFA setup.
- [ ] A user in each role can reset a forgotten password by email without an admin, and
      can change it while signed in.
- [ ] A tenant admin can reset a tenant user's MFA and the master admin a tenant
      admin's; the user is signed out and sets up a new authenticator at next sign-in.
      No other role or path can reset MFA.
- [ ] A sign-in, a sign-out, a role change and a tenant suspension each appear in Audit
      history within a minute, with actor and before and after values; the page filters
      by date, tenant and category; no application role can update or delete a row.
- [ ] The master admin makes Opus 4.6 available to one tenant; that tenant's admin can
      select it for AI query and the other tenant's admin cannot; the next answer uses
      it; both changes appear in Audit history.
- [ ] A tenant admin invites a user, who gets the email, signs in and sees only Ask and
      Ingestion history.
- [ ] A tenant admin cannot remove the tenant's last admin.
- [ ] The master admin adds a fourth tenant, sees it go from `provisioning` to `active`,
      and its first admin can sign in. The master user cannot add or suspend a tenant.
- [ ] A tenant admin opens a batch, uploads PDFs with and without companion files,
      closes it and sees each PDF reach `ready`.
- [ ] An invalid companion file blocks the batch from closing with a clear message.
- [ ] The EICAR test file ends as `quarantined`; a password-protected PDF as `on_hold`;
      a repeated upload as `duplicate`.
- [ ] A question about an uploaded PDF returns a cited answer, and the citation opens
      the right page. A question the documents can't answer says so.
- [ ] Ingestion history sorts by every column and filters by date. The master view
      filters by tenant and shows no file names.
- [ ] Global Finance users cannot see Infinity Loans documents in history, in chat
      answers or by guessing a document ID, and `tests/isolation` passes.
- [ ] A batch with a primary PDF, its companion file (version 2) and two supporting files
      it links closes, and both files are stored with the PDF; a supporting file no
      companion file links is held and shown in the batch, and the batch still closes; a
      linked file whose SHA-256 differs is held and its document needs review.
- [ ] Both scores appear with reasons in Fraud review and in ingestion history, and a
      review can be recorded. Master users see no scores.
- [ ] An edited test paystub scores lower than its original, and the same test face
      under two names is flagged.
- [ ] One tenant's face collection cannot be searched with another tenant's credentials.
- [ ] `pulumi preview` on an unchanged stack shows no changes.

## 14. Amendments (owner decisions during the build)

Every item is an owner decision, with its date. Where one differs from a section above, this
section wins. `CLAUDE.md` records the reasoning, the evidence from AWS and the limits the
owner accepted.

**Tenant isolation (section 6)**

- A tenant bucket's policy names two more principals besides the tenant role and the
  break-glass role, each for one job: the GuardDuty scan role (read and tag objects) and the
  provisioning role (bucket settings, never object data) (2026-11-23).
- The GuardDuty scan role reads and tags objects under `inbox/` only, the prefix each
  tenant's protection plan scans, when stack config `malwareScanInboxOnly` is `"true"` (on
  in Development). `"false"` is the role as AWS's page writes it, for the whole bucket, and
  is the way back. Listing the bucket and writing GuardDuty's validation object are the
  same either way (2026-11-27).
- Tags are part of the lock: only the provisioning role may tag a tenant KMS key, and
  `tenant_id` on a key is write-once (2026-11-23).
- The break-glass role is assumable only by the owner's administrator role, and every
  assumption raises an alarm. Production needs a separate, approval-gated role (2026-11-23).
- Each TSS caller gets only its accesses: the API reads and signs uploads; the scan, step and
  sweeper functions get the pipeline access; the worker task gets one document's keys through
  `/resolve-worker`. No session may list a bucket (2026-11-24).
- A GuardDuty scan result counts as a pipeline job message for rule 4: the tenant comes from
  the registered upload's row, and the event's bucket must be that tenant's (2026-11-24).
- Each tenant's malware protection plan covers `inbox/` only. Inbox objects are never
  expired; they are never read again (2026-11-24).
- One document ID is reserved for the isolation tests' fixture objects. It never has a
  `documents` row, and the API and the pipeline refuse it (2026-11-23).
- Quarantined files: `quarantine/{doc_id}.pdf` for a PDF, and
  `quarantine/{file_id}.companion.json` for a companion file (2026-11-25).

**Sign-in and sessions (sections 4 and 11)**

- No Cognito VPC endpoint: the JWKS is read at `pulumi up` and Cognito admin calls run in a
  Lambda outside the VPC (2026-11-23).
- Refresh-token rotation on both app clients: `ALLOW_CUSTOM_AUTH` as the only explicit flow,
  rotation on, a 10-second grace period. A client never has an empty flow list (it would
  allow an SRP sign-in), and no pool may ever have a custom-auth trigger. Known effect: two
  tabs that share one refresh token cannot both refresh; the second is sent to sign-in
  (2026-11-25, both clients on by 2026-11-27).
- An MFA reset or a disable ends the user's sessions at once (`sessions_revoked_at`), not
  only their refresh tokens (2026-11-23).
- Idle timeout from stack config; cross-tab sign-out (2026-11-24).
- **Sign-in always goes through Cognito's logout endpoint first** (owner, 2026-12-13), on
  both portals, so a fresh sign-in always asks for the password and MFA: managed login's own
  session cookie could otherwise let a user back in with neither. The portal leaves a mark in
  sessionStorage (good for two minutes), goes to the logout endpoint, and starts the sign-in
  when the browser is back at its root.
- **The API refuses a tenant token whose sign-in (`auth_time`) is older than the refresh
  lifetime** (owner, 2026-12-13): 401 `session_expired`, and the portal ends the session on
  its sign-in screen. One setting drives both (`REFRESH_TOKEN_HOURS` in the program: the app
  clients' refresh token lifetime, and the API task's `SESSION_MAX_AGE_SECONDS`). It stays
  at 8 hours. The access token's 60 minutes and the idle timeout are unchanged.
- **MFA is required of every tenant user** (owner, 2026-12-13; of tenant admins since step
  3). The API refuses a tenant token without it on every route but `GET /me` and the
  sign-in reports (`mfa_required`), and the portal then shows its setup screen. The tenant
  pool itself requires MFA once the stack says so (`tenantMfaRequired`), after the isolation
  run has shown the move from optional to required on the replica pool. **Set for dev on
  2026-12-14** (owner), after all seven checks of that move passed. A user then sets up
  an authenticator app in managed login, and that enrolment writes no `mfa_enabled` row.
- **The token's `mfa` claim says that the session passed MFA** (2026-12-14). The
  pre-token trigger asks the pool first: a pool that requires MFA issues no token
  without it, so the claim is true. Only for a pool that leaves MFA optional does the
  user's own TOTP setting decide, as before. (A user who sets up an authenticator app on
  Cognito's own page is never listed as having TOTP on; the user's setting alone gave
  such a user `mfa: false`, and the portal asked for a second set-up.) The trigger's role
  reads the pool's MFA setting (`cognito-idp:GetUserPoolMfaConfig`, the tenant pool only).
- **A lookup that fails decides nothing** (2026-12-15). The trigger remembers the pool's
  answer in the running function for five minutes. When the pool cannot be read, a
  remembered answer is used; with none, no token is issued and the user tries again. The
  same for the user's own setting. So neither `true` nor `false` ever comes from a failed
  lookup: `false` would send a user to the portal's set-up screen, and a set-up there
  replaces the authenticator app the user has. It replaces "if `AdminGetUser` fails, `mfa`
  is false and the sign-in still goes ahead" (step 3).
- **The invitation is the one custom Cognito message** (owner, 2026-12-14; it replaces "no
  custom Cognito message templates while email uses `COGNITO_DEFAULT`"). Nothing follows
  the username or the temporary password on its line, as written and as read; the sign-in
  address is the pool's own portal and the days are the pool's own setting. AWS's API
  reference says a custom invitation message needs SES; the isolation run rehearses on its
  replica, with the built-in sender, that Cognito accepts it in place and stores it as
  written (`run_isolation.py --replica-only`, before a deploy). Verification and reset
  codes keep Cognito's text. The wording of managed login's own pages cannot be changed.
  - **Step 2 says what an authenticator app will name its entry** (owner, 2026-12-19): the
    pool's own sign-in host, followed by a long ID, and that most apps let it be renamed to
    Assay Insights. Cognito's set-up page writes that name, and nothing documented changes
    it. The host comes from stack config; the isolation run requires each deployed pool's
    stored invitation to name the sign-in host that pool itself reports.
- **Development dependencies are audited too** (owner, 2026-12-19): a critical finding
  fails; a high finding is listed. The portal's every dependency is audited with
  `npm audit --audit-level=critical`, in CI and in the daily run; what ships in the portal
  still fails on any finding. The Python audit has always covered the `dev` group, and
  fails on any advisory no dated exception covers.
- **npm holds the two-week age rule itself** (owner, 2026-12-19): `portal/.npmrc` sets
  `min-release-age=14`. uv's `exclude-newer` is not set yet: on 2026-12-19 it would have
  moved one locked package back a release.
- **A tenant user's first sign-in is complete when the portal reports its session**
  (2026-12-14): `POST /auth/session-started` makes an invited user who holds a valid token
  `active`, with an audit row `first_sign_in_completed`. In a pool that requires MFA the
  post-authentication trigger sends no `sign_in` for a first sign-in. A user who abandons
  the new-password form stays Invited (2026-11-24). No migration and no grant.
- **A pool setting that was just made is waited for by name in the isolation run**
  (2026-12-14): never by asking a check's own call twice.
- **Each pool's sign-in pages are served at a name of ours, and nowhere else** (owner,
  2026-12-18, after an authenticator app named its entry after the pool's
  `amazoncognito.com` address): a Cognito custom domain a pool (stack config
  `tenantSignInHost`, `platformSignInHost`). **The two Cognito prefix domains went on
  2026-12-19**, once the owner had verified sign-in at our own addresses: a pool has one
  domain, a stack that still sets `tenantAuthDomainPrefix` or `platformAuthDomainPrefix` is
  refused, and `check_deployment.py` fails while a pool still has a prefix domain.
  - A second certificate lists exactly the two sign-in names; a domain is made only once
    ACM has issued it. Each name has A and AAAA alias records to the distribution Cognito
    manages for it.
  - The portal's `loginUrl` and the content security policy's `connect-src` name the
    sign-in addresses, and follow the domains themselves, so neither changes before
    Cognito has made a pool's address.
  - **The minimum TLS is held by checks, not by the program**: the locked `pulumi-aws` has
    no argument for it. AWS refuses less than `TLS_V1_2_2021` for a managed login (version
    2) domain; `check_deployment.py` and the isolation run each fail unless every domain
    reads `TLS_V1_2_2021` or `TLS_V1_3_2025`. A test fails the day the provider gains the
    argument, and says to set it.
  - Known limits: sign-in can fail for up to an hour after the domains are made (AWS: "it
    can take up to one hour to distribute your SSL certificate"); a stack that is new can
    fail its first `pulumi up` at a sign-in domain, because Cognito needs the domain's
    parent to have an address record and the portal's records are made later (the second
    `pulumi up` finds it); what an authenticator app then names its entry is not documented
    by AWS and no check can read it (seen on 2026-12-19: the sign-in host, then the user's
    pool username, a UUID).
  - Known: a deleted prefix can be taken by any AWS customer afterwards. Nothing of ours
    names either any more.
- **The isolation run reports each of its parts as a section: passed, failed, did not finish
  or not run** (owner, 2026-12-19), and its last lines list them all.
  - A section that raises does not stop the sections after it and is never a traceback: it
    says the kind of error, by name, and never the error's own message (a service's message
    can repeat a request, and a request can hold a grant's token).
  - A probe's results are whole only when the probe's own last line is read from its log
    and counts as many results as were read. The log is read again until then, for at most
    two minutes after the task stopped; results that are not whole are a failed section,
    never "0 passed, 0 failed". A log stream is read until its token repeats: an empty page
    is not its end.
  - IAM's policy simulator is asked again only when it throttles, with growing pauses and at
    most six tries a decision. A decision is taken the first time it is given, and an answer
    with no decision in it fails whatever was expected.

**Pipeline (section 8)**

- The API never reads `inbox/`. The scan Lambda validates companion files and reports every
  problem at once; a batch may be closed without a rejected companion file (2026-11-24).
- A batch open 24 hours is closed by the sweeper (2026-11-24).
- A password-protected PDF is put on hold whatever GuardDuty said (2026-11-24).
- A suspended tenant's documents get no new execution; they are queued again once the tenant
  is active (2026-11-24).
- The worker, attempts, the sandbox, step 9 as a Lambda step, the quarantine notice and
  "Mark as reviewed": section 8 (2026-11-24, 2026-11-25).
- A companion file attached or replaced after ingestion takes effect in the scan step, with
  the result that made it usable; no task runs and no model is called (2026-11-25).
- Lambda reserved concurrency: 50 for the scan function (a cap; results over it wait in
  Lambda's queue for up to an hour, then go to the scan dead-letter queue) and 300 for the
  TSS (a guarantee). Stack config, both or neither. An account must allow at least 750
  concurrent executions before they can be set; a new account allows 10 (2026-11-25).

**Stage 2 of the second half of step 6: text and Textract (section 8, step 5; all 2026-11-27)**

1. Page text and page pictures leave the sandbox by the page channel: one more inherited
   descriptor for the two page jobs, a pipe the parent reads one record at a time. Caps: 1 MB
   a page record, 8 MB a picture record, 5,000,000 bytes a picture, 128 MB for a document's
   text object.
2. A Textract call's `ai_usage` row: `service` `textract`, `operation` `DetectDocumentText`,
   no catalog model, no tokens, one unit of `page` at the configured price. One row per
   successful call.
3. The quality threshold is 0.90 (`textQualityThreshold`), and the score keeps its vowel
   factor (English only).
4. New permissions: `textract:DetectDocumentText` for the worker task's role, only through
   the VPC's Textract endpoint (`aws:SourceVpce`); the same statement for the isolation test
   role; the endpoint's policy narrowed from allow-everything to that action for the worker
   task's role alone; `app_worker` may insert its bound attempt's `pages` and `ai_usage` rows
   and set its bound attempt's content pointer, and can read neither table.
5. A document may have at most 1,000 pages (`textMaxPages`).
6. A page with images over about a tenth of it, or with form fields or stamps, goes to
   Textract even when its text layer is good. The text layer's text is then kept beside
   Textract's, marked as not the page's source. Only a page's source text feeds extraction,
   search and embedding.
7. A document with pages Textract could not read goes on; stage 4 makes it `needs_review`.
   The unread count shows in the step panel's Text line in the tenant view and the master
   view (the master step view gains the text step's four page counts, and nothing else).
8. What a Textract page costs is stack config (`textractPricePerPage`), never code.
9. The worker's session policy no longer names the stored companion file.
10. **Every version of the text object is kept.** No lifecycle rule and no delete permission.
    Each attempt's S3 version ID is in its `text` event, so an old version can be found
    without listing. Deleting a tenant's data (offboarding, a retention period, a deletion
    request) has no design yet and needs one before production, covering originals, derived
    objects and noncurrent versions together.
11. A spend guard: an alarm on Textract pages in 24 hours across the account
    (`textractDailyPagesAlarm`, 2,000), sent to the alarms topic.
12. The AI services check (the opt-out policy in effect, and Bedrock invocation logging off)
    is part of `scripts/check_deployment.py` in every mode, and must pass before any content
    goes to an AI service. Since 2026-12-01 it also requires zero data retention (section
    14, "Zero data retention").

**After stage 2 (all 2026-11-27)**

1. Stage 2 is deployed and verified in dev: migration `0012`; the isolation suite passes (73,
   28, 101 and 28 checks); the step panel's Text line is right for the five synthetic files;
   1,000 scanned pages were read in 7 minutes 48 seconds, with a peak of 102 MB of the task's
   4,096 MB and no throttling.
2. The Upload screen states, after every addition, how many files were chosen and how many
   were added, until the next addition or until dismissed. "Not added" entries stay until
   dismissed. Nothing can be chosen while an addition runs, and a drop made then is listed by
   name. Each file goes to the upload link registered under its own name. A refused
   addition's or close's reason stays on the screen (section 11).
3. Stage 4 sets the final status inside the worker task and runs the companion step before
   the task or beside it (section 8). A task-token callback is rejected: it would give the
   worker task's role a Step Functions permission. Nothing changes before stage 4.
4. The worker task is right-sized only after real scanned documents have been measured: the
   102 MB peak is from synthetic one-bit scans.
5. `ai_usage` gets no read path for now. When the usage and cost view is built, it must show
   exactly 1,000 Textract rows for `11-scanned-1000-pages.pdf` (Infinity Loans, 2026-11-27).
6. Every isolation run makes one real Textract call, on a page the probe draws, and records
   it in `ai_usage`. The row carries the configured price of a page, like any other Textract
   call, so `ai_usage` is a true cost record: each isolation run costs one Textract page
   (deployed 2026-11-27; rows written before that deploy are at no price).
7. The scan role's limit to `inbox/` (section 6 above) is deployed and verified in dev: the
   deployed policy ends in `/inbox/*`; on Isolation Test A a clean file was scanned and
   processed and EICAR was quarantined with its security notice; all four plans stayed
   `ACTIVE`; the isolation suite passes with the same counts. The plans' status was read once
   more on 2026-11-28, because it is not known when GuardDuty next checks a plan's role: all
   four were `ACTIVE` with no status reason.
8. The worker task's credentials reach one inbox object, its document's PDF upload
   (`inbox/{batch_id}/{document_id}`), and no companion file's upload: the task never reads
   a companion file. The grant's row still lists every clean inbox file; the TSS takes the
   PDF's key from it. The worker probe shows the companion upload refused, with S3 naming
   the read (deployed and verified in dev 2026-11-27: the isolation suite passes with 73,
   28, 102 and 28 checks, and a document whose companion file was replaced can be
   processed again).
9. "Process again" is refused while an attempt is under way: a live worker grant, or any
   event of the current attempt in the last five minutes. An event written for a companion
   file attached or replaced after ingestion is marked as written outside an attempt's run
   and does not count, so "Process again" is accepted straight after a replacement; the
   pipeline's own companion step still counts. The refusal reads "This document is being
   processed, or was a few minutes ago. Try again shortly." The five minutes stay until
   stage 4, which sets the final status inside the task and replaces the rule (built
   2026-11-27; deploys with stage 3's first deploy).
10. An image's tag is a hash of its sources, and may hash more than its Dockerfile copies
    (the API's hashes the whole `tss/assay_tss` tree and copies five files of it). That
    stays. A preview can therefore show an image's task definition or function as changing
    when the build then gives the same image, and the deploy changes fewer resources than
    the preview said.
7. The GuardDuty scan role's object access stops at `inbox/`, behind a stack switch (the
   tenant isolation list above). Tested first on Isolation Test A, with a clean file and
   EICAR.

**Cost (every section)**

All 2026-11-28. `CLAUDE.md` ("Operating levels, cost and the order of work") has each design.

- **The system must not be able to run up cost without a limit, and each tenant has
  configurable safeguards.** The rule stands; only its timing changed: cost control is not
  aggressive at first, the system's real costs are watched, and the designed safeguards are
  built before pilot. Before go-live the volume is very low: probably under 500 documents in
  total, mostly PDFs with a text layer.
- **Four operating levels** are the framework: sleep, development, pilot (one or two beta
  customers, near SOC 2) and general availability (SOC 2). For now there are two modes,
  sleep and awake. Nothing is built or costed for pilot or general availability; every
  "before production" item is filed under one of the two.
- **Sleep and wake, light variant** (built 2026-11-28; deployed 2026-11-29, and the first
  sleep that day showed the database paused): the API service to
  0 tasks, both schedules disabled and the `api-5xx` alarm's actions off, so that the
  database pauses. Stack config (`sleep`, and `allowSleep` on the development stack only)
  and `scripts/dev_sleep.py`, run by the owner; dev only, with two guards; sleep refuses
  while work is in progress; wake ends with the migration, the isolation suite and
  `check_deployment.py`. The isolation tenants are in stack config. The full
  variant, which also removes interface endpoints, is designed and not built, to be decided
  after a few weeks of real cost figures.
- **A tenant page limit** (built 2026-11-28, migration `0013`; deployed 2026-11-29 and
  verified in the tenant portal that day):
  `max_pages` per tenant, default 100, set by a tenant admin on Settings; a ceiling per
  tenant set by the master admin, default 250, at most `textMaxPages`. A document over the
  limit is rejected at Inspection as `failed` with `over_page_limit`, before anything goes to
  Textract or Bedrock, and "Process again" works once the limit is raised. Lowering the
  ceiling lowers the tenant's value in the same transaction. Each change is audited. The
  master portal has a Limits panel. Sections 5, 7, 7a, 8, 10 and 11 say the same. The
  platform's own ceiling is still applied where it was, at the text step (`too_many_pages`).
- **A cost cap per attempt, in dollars** (approved; built with stage 3b): one platform value
  in stack config, proposed at 3.
- **Alerts only:** the Textract pages alarm as it is, and `bedrockDailySpendAlarm` at 20
  dollars in 24 hours, built in stage 3a.
- **Designed, not built, to be revisited when real costs are known and built before
  pilot:** a monthly AI budget per tenant with a hard stop, and the tenant's own lower limit;
  a limit on attempts per document; the tenant's view of budget used and the master view of
  spend; any platform-wide AI cap. `ai_usage` keeps no read path.
- **`ai_usage` gets a time column** in the page limit's migration (`0013`): rows are written
  today, and a row without a time can never be placed in a month. No read path.
- **The usage and cost view is a pilot item:** beta customers cannot be run without seeing
  what each one costs.
- **Order of work:** light sleep, the tenant page limit, stage 3a (the Bedrock plumbing,
  `pyHanko`, the stage 3 tables, no tenant content), stage 3b.

**Stage 3 of the second half of step 6 (section 8, steps 6 to 8; all 2026-11-28)**

The plan is approved (2026-11-28 and 2026-11-29). `CLAUDE.md` ("For stage 3", "The approved
plan") has it in full: what is sent, the limits, the grounding rules, the review reasons, the
failures, the permissions and what is not yet verified.

- **Two deploys.** 3a: the Bedrock permissions and endpoint policy, the probe's checks with a
  fixed prompt, migration `0014`, the spend alarm, the database's log setting; no tenant
  content goes to Bedrock. 3b: the three steps, `pyHanko`, the panel, the cost cap, text
  reuse on a retry.
- **3a is deployed and verified in dev (2026-11-29).** The worker task's role may call
  `bedrock:InvokeModel` on the catalog's ingest inference profiles, and on each profile's
  models in the Regions Bedrock lists for it only for a call made through that profile, and
  in every case only through the VPC's endpoint; the endpoint's policy admits that role, that
  action and those resources alone. The profiles' ARNs and Regions are read from Bedrock at
  `pulumi up`: no model ID is in code. The isolation run asks the tenant's model one fixed
  question (no tenant content) and then searches the stack's logs for the question's marker,
  which may be in none. `CLAUDE.md` has what was built and what the run in AWS showed.
- **A VPC endpoint's policy is not in effect the moment it is set** (seen 2026-11-29: the
  Bedrock endpoint's took between 3 minutes 38 seconds and 6 minutes 36 seconds). A check of
  an endpoint policy therefore waits first until the endpoint is seen to refuse, with a
  stated limit (15 minutes), and fails if it has not by then; the isolation run does this
  before it starts anything else (deployed 2026-11-29). For the full sleep variant, which is
  not built: an endpoint created on wake must have its policy in the request that creates it, and no check may run
  until that policy is seen to be in effect.
- **`pyHanko` arrives with 3b**, on or after 2026-12-03, at 0.38.2 or later if no advisory is
  open against it then; the release before it has one. That date applies to `pyHanko` only:
  the rest of 3b is built before it, everything except the signature check's sandbox job
  (owner, 2026-11-29). The signature line reads "not
  modified since signing" or "modified after signing", never "valid" or "trusted".
- **Sensitive fields.** Government ID numbers, account and routing numbers and a general
  form's reference numbers are whole only in the tenant-encrypted fields object; the database
  holds their last four characters. Dates of birth and the rest are whole in the database. The
  panel shows the masked value; the PDF, whose opening is audited, shows the whole one. For
  build step 8: the fraud rules that compare ID numbers across documents should use a keyed
  hash, so the full number is never needed in the database (a decision for then).
- **The database's own log.** Every value is checked and typed in code before it is sent to
  the database; `log_error_verbosity` is `terse`; `scripts/check_deployment.py` asserts the
  logging parameters.
- **A form no schema fits** is a `GeneralForm`, and the document goes on; one from which
  nothing at all was extracted is flagged (`empty_form`).
- **A retry reuses the stored text** when the PDF, the quality threshold and the text version
  are unchanged, and pays no Textract again (3b).
- **Extracted values are never compared with companion values**: both are stored with their
  source (section 8).

- **The model is asked for its output with tool choice `auto`, not forced** (this replaces
  "forced tool choice" in section 8, step 8): the part's schema as the only tool, marked
  strict, and the instruction to call it. Exactly one call of that tool is required, then
  validation with the same Pydantic class; anything else is one retry, then review.
  Anthropic's documentation says forced tool choice returns an error on Claude Sonnet 5.5,
  Claude Opus 5.5 and Claude Fable 5.1 and 5.2; one request shape works on every model.
  `scripts/seed.py`'s test call has the same shape. Output tokens are capped.
- The worker task's limit is 60 minutes and its grant 70, both stack config.
- A grounding check: every value carries a quote that must be found on its page; a value
  that is not grounded is flagged for review.
- A text-layer cross-check is stored as a flag and has no effect on review.
- One content pointer, moved by the last content step (section 7).
- Review reasons are recorded in stage 3 and applied in stage 4; the two 0.7 thresholds are
  stack config.
- A signature check that cannot finish flags the document and does not fail it.
- Master views show counts only.
- The Bedrock permissions: the worker task's role may invoke the catalog's ingest profiles
  and their models in the profiles' three Regions, only through the VPC's endpoint; the
  isolation test role holds the same statement; the endpoint's policy admits the worker
  task's role alone.
- **Data flow:** tenant text is processed in `us-east-2` in practice, and may be processed in
  `us-west-2`, through the `us.` profiles. It is not stored there.
- **Extracted values are content chosen by whoever made the PDF.** Any export of them
  neutralises spreadsheet formulas, and they are handled as data when chat is built.
- **Adding a model to the catalog** requires reading AWS's data-retention terms for it and
  running the AI services check first (section 7b).

**Stage 3b as built (2026-11-29; not yet deployed)**

`CLAUDE.md` ("Stage 3b: what was built") has what was built, the tests, and what is still
to be seen in AWS.

- **Text reuse on a retry: a lookup function** (owner, 2026-11-29).
  `pipeline.worker_text_version()` answers for the worker's bound document with the S3
  version of the text object the latest earlier attempt wrote, if that attempt's text step
  passed, and nothing else. **The lookup role does not read an event's `detail`** (the owner
  refused that grant: `detail` also holds who opened a PDF). The version has a column of its
  own, `document_events.text_version_id`, which a check holds to a text step's result, and
  the role gains that column and `status`. On that table it then reads `tenant_id`,
  `document_id`, `step`, `attempt`, `status` and `text_version_id`; a test tries every column
  as the role and requires `id`, `at` and `detail` refused. The worker still reads neither
  the content pointer, nor that column, nor an event's detail.
  The stored object is reused only if it names this document, this PDF's SHA-256, today's
  threshold and schema, and has a page for every page; an object written before stage 3b
  does not name its PDF and is read afresh once.
- **The signature check is left out until `pyHanko` arrives** (owner, 2026-11-29). The task
  has no checker: the `signers` step writes no `signature_check` row, records
  `signature_check: not_available` in its event, and flags nothing. The API answers
  `not_checked`, and the panel reads "Digital signatures are not checked yet." No line
  claims a check was made. The four lines of a check that was made ("No digital signature in
  this PDF.", "Digital signature: not modified since signing.", "Digital signature: modified
  after signing.", "Digital signature: could not be checked.") are in place for when the
  sandbox job is handed to the step. **The job was built on 2026-12-03** (the entry "The
  signature check", below), and the line for a document with no check now reads "Digital
  signatures were not checked when this document was processed."
- **The content pointer's guard requires the fields version** (owner, 2026-11-29), as it
  has required the text version since stage 2: `extract` moves the attempt, the text version
  and the fields version together, and the worker may set none of them alone. A worker image
  from before stage 3b cannot run against migration `0015`.
- **The isolation run's worker probe makes 158 checks** (147 before): among the new ones, a
  session bound to a document at its second attempt gets that document's earlier text
  version, and not another document's, another tenant's, its attempt in progress's or a
  later attempt's.
- **The cost cap per attempt** is `attemptCostCap` in stack config, 3 US dollars, Textract
  and Bedrock together. Each call's worst case is reserved before it is sent (a model call:
  every byte of its input a token, and its whole output cap; a Textract page: its price),
  and replaced by what the call was billed. A call the cap has no room for is not sent:
  during Textract or while splitting, the document fails (`attempt_cost_cap`); during
  signer details or extraction, the rest is skipped and the document is flagged
  (`extraction_incomplete`).
- **Stack config** (all required): `fieldConfidenceThreshold` and `splitConfidenceThreshold`
  (0.7 each), `attemptCostCap` (3), `workerTimeoutMinutes` (60) and `workerGrantMinutes`
  (70).
- **Master views show counts only**: the step view's eight new columns are numbers (forms,
  signers, signing events, fields, fields flagged, model calls, retries, reasons for review).
  No form type, field name, value or reason's code.
- **A sensitive value** shows in the panel as its last four characters, to tenant admins and
  tenant users alike.
- **Known limit: the steps after `text` work from the task's memory.** The worker can read
  neither the text pointer nor an event's detail, so a task repeated for the same attempt
  after its text step fails by name (`TextNotInHand`); "Process again" starts an attempt
  that reuses the stored text. The state machine starts an attempt's task once, so this
  needs a task that died and was started again by hand.
- **A billed call is recorded, in its usage row or in the log** (owner, 2026-11-29). A usage
  row is written by the session of a live grant. "Process again" cannot end a grant while its
  task runs; the task's time limit can, with a call in flight. A call whose row is then
  refused, or cannot be sent, is logged at ERROR in the row's place (the step, the attempt,
  the tokens or units, the cost, the service's request ID; no content), and every other call
  that had returned is still recorded or logged before the step fails.
  **Known limit:** a task that is killed before its call returns can write neither. CloudTrail
  has every call by its request ID, and CloudWatch the totals. Filed under pilot, for the
  owner's decision then, with the usage and cost view: a record written before each call.
- **For pilot, not now** (owner, 2026-11-29): whether opening a document's details, which
  now shows extracted personal values, should write an audit row as opening the PDF does.
- **After the first run in dev** (owner, 2026-11-29): an audit trail that gives no signer or
  no signing event, and a value left out in code, are reasons for review; an event's
  description may be empty and that event is left out; a signer's signed time is one
  "Signed" event; what people did to a document (opened its PDF, marked it reviewed) is
  shown as Activity, not among the pipeline's steps.
- **Known limit: grounding checks that a value is on the page, not that the page is whole.**
  A page cut at its edge gives cut values that are grounded.
- **Every field is optional** (owner, 2026-11-30). Documents vary greatly, and not every
  document has a loan number. A missing field is never flagged, never a reason for review,
  and never fails a document. No list of expected or required fields is built, and the
  instructions tell the model to leave out what is not on the page and never to guess.
- **Known limit: answers to the same text can differ from call to call** (the request sets
  no sampling parameters). `scripts/check_extraction_tools.py --repeat N` measures it.
- **Extracted values stay stored as text, with no typed columns, for now** (owner,
  2026-11-30). A value kind's stored form (a date as `2026-10-15`, an amount as `250000.00`)
  does not change without a decision: later reporting will depend on it. **Enforced in
  `extract` since 2026-11-30**: a date as `YYYY-MM-DD`, an amount as digits with a point and
  a leading minus and the decimals the page shows, a whole number as digits; a percentage is
  its number; text and codes as the page writes them. A date written in numbers alone
  ("03/04/2026") is read in the stack's default order (`defaultDateOrder`, month first in
  dev); only a stack with no default stores it as written and flags it. A year of two
  digits, and a value that cannot be read as its kind (a unit, another notation), are never
  converted: stored as written and flagged. The tenant's own date order replaces the default
  in the tenant-level phase.
- **"Envelope ID" in a page's heading is not an audit trail's title** (owner, 2026-11-30): an
  e-signing service stamps it on every page it signs. The audit trail's own titles place its
  page. **The split's rules** (owner, 2026-11-30): a title counts only where it begins a line
  of the page's heading; the last line of a page of five lines or more is a footer and no
  title; a page that carries the very title line of the page before it, with neither page
  numbered, continues that part. **Known limits, accepted by the owner (2026-11-30):** two
  forms of the same kind back to back under the same title line and unnumbered are one part;
  a sentence that begins with a title's words places its page; a footer on a page of under
  five lines still counts. A title with a word before it is not placed by rule and goes to
  the model: a tenant's hints, in the tenant-level phase, are the answer to that.
- **An empty value in a returned field** is a field that is not there: the answer is
  accepted, the entry is left out, and nothing is flagged (owner, 2026-11-30).
- **Notes and reasons for review are two kinds** (owner, 2026-11-30). A note describes the
  document and is never a reason for review: `value_as_written`, `date_order_unclear`,
  `empty_form`, `low_confidence`. Every other code of steps 5 to 8 is a reason for review,
  which stage 4 applies. Notes are recorded in a list of their own on the `extract` event
  and shown apart from the reasons; the step's "to check" number counts the fields not found
  on the page. Events written before this keep their one list until the document is
  processed again.
  `no_signing_event_read` is to be revisited if it fires often on real documents.
- **The envelope ID read from the stamp** an e-signing service puts on every page: read in
  code, on the pages of forms, as `signature_stamps` rows of kind `envelope_id`, and compared
  with the certificate's. A stamp that differs, or two different stamps in one document, is
  a reason for review (`envelope_ids_disagree`). Designed on 2026-11-30; **built on
  2026-12-02 with the signature stamps (migration `0019`), ahead of the signature check.**
- **How a tenant will define form types** (owner, 2026-11-30; the intended shape, nothing
  built). A definition is a form name and a few hints, such as phrases usually found in the
  title; required fields can be added later. Hints act first, as rules: a page that matches
  is assigned that form with no model call. For pages no hint matches, the tenant's form
  names are the choices the model picks from. A page that matches nothing stays a general
  form. **A tenant's definitions are data**: validated and length-limited, and they can
  never change the instructions, the output rules or which tenant's content is read.
- **Designed, not built: a flag from Textract's word confidence** for a field whose quote
  includes a word read with low confidence, the threshold in stack config. **Still not
  built** (owner, 2026-11-30): a realistic rendered scan and an image version of a test file
  both read correctly in dev. Revisit only if a real scanned document misreads.

**Stage 4 of the second half of step 6 (section 8, step 10; all 2026-11-30)**

The plan is approved, with the decisions below. `CLAUDE.md` ("Start here") has the plan, what
4a built, and what is not yet verified.

- **Two deploys.** 4a: the embedding model's permission and the endpoint policies, migration
  `0016`, the catalog row, the spend alarm, the isolation checks; no tenant content goes to
  the embedding model. 4b: the step, the final statuses, the reordered state machine, the
  portal.
- **What is embedded** is each page's source text, at the attempt's own text version, and
  nothing else: not the text layer kept beside an OCR page, not companion values, not
  extracted fields, no file or tenant name.
- **Chunking** is inside a page, never across pages: a target of 1,200 characters, at most
  1,600, with 200 of overlap. The three sizes are stack config, and each `chunks` row records
  which chunking made it, so a later change can be told from an earlier one.
- **A chunk's text is stored whole beside its vector**, in the tenant's vector index, under
  the tenant's key. Step 7 decides what a passage shows.
- **`pages.search_tsv` stays empty in stage 4, and nothing is granted on it.** Whole page text
  remains only in tenant-encrypted storage: the text object and the vector index. It is in no
  database column. **Step 7's plan decides what search needs**, including whether lexical
  search can stay under the tenant's key. This replaces "write `search_tsv`" in section 8,
  step 10, and the Postgres full-text search of section 9 until that plan is decided.
- **The worker task writes vectors, and does nothing else with them.** Its TSS-issued session
  may put a vector into its tenant's index: it cannot read, query, list or delete one, nor
  read the index's settings. This is the one part of a worker's credentials that is not
  scoped to its document: S3 Vectors has no permission narrower than an index.
- **A requirement for step 7, which may not be built without it.** A search hit counts only
  if (1) a `chunks` row exists for it, (2) its document is `ready`, (3) its attempt is the
  document's content attempt, and (4) its text matches the row's digest. A hit whose text
  does not match its row is dropped **and raises a security notice**. This is what bounds the
  worker's tenant-wide write: a vector written for another document is never returned.
- **The `chunks` table**, as section 7 has it.
- **`embed` is the last content step**: it moves the content pointer and sets the final
  status in one transaction, the task's last write. `extract` no longer moves the pointer
  (4b).
- **Superseded vectors are kept.** Nothing deletes a vector, and no session policy carries
  `DeleteVectors`, the pipeline's included. Cleanup is filed under pilot, with the design for
  deleting a tenant's data. **Replaced on 2026-12-21 for an earlier attempt's vectors**:
  "Stale vectors", below. The pipeline's, the worker's and every other session still
  delete none.
- **A document whose indexing fails is `failed`** (`embed_failed`). It is never final with
  part of its text unindexed.
- **The companion step runs before the claim** (4b), so nothing waits for Fargate's teardown.
- **"Process again"**: `failed`, `ready` and `needs_review` are accepted at once. A
  `processing` document is refused while it has a live grant or an event in the last five
  minutes; that remnant is the way out for a stuck document. The dialog for a `ready`
  document must say, before it is confirmed, that the document will be out of search until
  processing finishes (4b).
- **The task does not end its own grant at its last write**: not now.
- **Documents resting at `processing` from before stage 4** reach a final status by "Process
  again", by hand.
- **New permissions** (P1 to P9, P11, P12): `bedrock:InvokeModel` on the embedding model in
  this Region for the worker task's role, only through the VPC's endpoint, and the same
  statement for the isolation test role; the Bedrock endpoint's policy admits that one more
  resource for the worker task's role; `s3vectors:PutVectors` on the tenant's index in the
  worker's session policy; `app_worker` inserts `chunks` rows and embedding usage rows for its
  bound attempt and may ask for the embedding model; `platform_reader` sees one more count; a
  preview reads Bedrock's listing of the embedding model; `seed.py` and each isolation run
  make one small billed call to it.
- **Narrowings** (N1 to N3): the S3 Vectors endpoint's policy, which had allowed everything,
  names the tenant role, the provisioning role and the isolation test role, on tenant
  resources only; the endpoint-policy wait covers it. No session deletes a vector. The
  worker's final status is guarded.
- **The embedding model's price** is the owner's, in stack config (`embeddingModel`,
  `priceIn`, US dollars per million input tokens). No price is in code.
- **Changing the embedding model means embedding every document again**, and a tenant's index
  has 1,024 dimensions for good: an index cannot be changed after it is created. A model of
  another size needs new indexes as well. Loading another embedding model into the catalog
  retires the one before it and embeds nothing again by itself.
- **The endpoint-check resource.** The isolation test role may read the settings of one index
  (`check`) in a vector bucket named `<prefix>-endpoint-policy-check`, which is no tenant's
  and is never created: asking for it is how the isolation run sees the S3 Vectors endpoint's
  policy in effect. **No vector bucket of that name may exist**: `check_deployment.py` and the
  isolation run each look for one, by name, and fail if it is there.
- **Open: the spend alarm must not be what limits the catalog.** A CloudWatch alarm on an
  expression takes ten metrics, so with the embedding model's one the alarm prices at most
  four chat models (two metrics each), and the program refuses a fifth. The owner intends to
  add newer models. A fix is proposed when a fifth model is wanted; nothing is built now.
- **Owed: a worker session is shown to be refused when it lists its own tenant's vectors**,
  in the isolation run. The source test that forbids any listing call in the pipeline's code
  covers the probe, so the one refusal check needs an exemption there, which the owner sees
  before that test is changed.
- **Before 4b**: AWS's own statement of the embedding model's data retention is read and
  quoted to the owner. If it cannot be read, 4b waits for the owner's decision.
- **In 4b**: a test file that must end `needs_review`; a 100-page file, run once, to measure
  time and cost (the owner is told the cost before it runs); and a report of how many test
  documents end `needs_review`, and for which reason, so the rule can be tuned.

**Stage 4b as built (2026-12-01; `CLAUDE.md` has the detail and what waits for the owner)**

- **AWS's statement of the embedding model's data retention was read and quoted to the owner
  on 2026-12-01.** It is a statement by exclusion: stored inputs and outputs are for "certain
  models identified on the Bedrock abuse detection page" (Service Terms 50.12.2), that page is
  "a full list of models requiring data retention", and no Amazon model is on it. No AWS page
  names the embedding model, and its `allowed_modes` cannot be read (Bedrock's models endpoint
  lists no Amazon model). An account setting, `none` ("Zero data retention"), makes a
  model that needs retention fail instead: **set by the owner on 2026-12-01, and the
  embedding model answered under it** ("Zero data retention", below).
- **Chunking rules.** A page no longer than the most is one chunk. Otherwise a chunk ends at
  the first good place at or after the target (the end of a paragraph, then of a line, then of
  a sentence, then a space), and at the most at the latest; the next begins the overlap before
  that end, at the start of a word. A chunk is a slice of its page's text and has no spacing
  at its ends. The stack's sizes are `chunkTargetChars`, `chunkMaxChars`, `chunkOverlapChars`
  (1200, 1600, 200), and `chunkingVersion` (1) is what `chunks.chunking` records: it is raised
  whenever a size or a rule changes. No chunk may be longer than 2,000 characters, whatever a
  stack says: the model reads at most 8,192 tokens.
- **A chunk's digest** is the SHA-256 of its text in UTF-8, the text stored beside its vector.
  Its `word_start` and `word_end` are the first and last of the page's words that begin in it,
  by their position in the page's word list in the text object; both are empty when a page's
  words cannot be placed in its text.
- **A vector's metadata**: `document_id`, `attempt`, `page`, `chunk`, and the chunk's text
  under `text`. Vectors are written 100 a call.
- **Embedding calls are made one at a time**, each reserved against the attempt's cost cap
  before it is sent and recorded in `ai_usage` when it returns (job and step `embed`).
- **The final status** is `needs_review` if any step of the attempt recorded a reason for
  review, or a page is unread; otherwise `ready`. The reasons reach the last step in the
  task's memory, and its event lists them all.
- **A document is never final with part of its text unindexed**: the cost cap reached while
  indexing fails the document (`attempt_cost_cap`); every other failure of the step is
  `embed_failed`.
- **`ready` means search can find the document** (owner, 2026-12-01). A document from which
  no text at all was read has no chunk: it ends `needs_review`, with a reason of its own
  (`no_text`: "No text was found in this document, so search cannot find it.").
- **A failure that arrives after the final status is set** (the task's own ending, its time
  limit) changes nothing of the document and is not logged as a failed document: it has
  its own ERROR line (owner, 2026-12-01).
- **The retention statement was accepted as a statement by exclusion, for dev, where every
  document is a synthetic test file** (owner, 2026-12-01). The next item replaced it the
  same day with a test.
- **Zero data retention** (owner, 2026-12-01). The account's Bedrock data-retention mode is
  `none` in `us-east-1` and `us-east-2`, set by the owner. Under `none` Bedrock stores no
  request and no response and blocks a model that requires retention; all four catalog
  models answered under it (`seed.py`'s test calls, and the isolation run).
  `scripts/check_deployment.py --ai-services` requires `none` in every Region of stack
  config `zeroDataRetentionRegions`, and that each catalog model Bedrock's models endpoint
  lists allows `none`; a model it does not list is reported as "cannot be read". The
  script sets nothing. **Open:** which Region governs a call a `us.` profile routes (a
  call served in `us-west-2`, whose setting this account can neither read nor set); the
  foundation stack's rule that refuses any other mode; and the models endpoint's own
  setting, which reads `inherit` and governs no call of this build. **The owner's decision
  (2026-12-01):** that setting is not set here and the check does not require it; the
  foundation stack's rule must also cover the models endpoint, by refusing its use for model
  calls in this account or by requiring `none` there, decided when the rule is written.
  Whether AWS means the two settings to be one is a question for AWS. A test holds that
  nothing in the project calls the models endpoint but the check's one read.
- **Dev holds two real documents, both the owner's own** (owner, 2026-12-01). The acceptance
  above was made for synthetic files, not for them. No value from either is written into
  code, tests or this specification.
- **Signers are read from an e-signature audit-trail page and from the companion file, and
  from nothing else.** A signature stamped on a page is a third source, kept apart from
  both (owner, 2026-12-01 and 2026-12-02; built 2026-12-02, migration `0019`):
  - **A stamp is what the page shows, never a signer.** Stamps live in `signature_stamps`
    only; `signers.source` is unchanged, and a stamp's time is no signer's. Anyone can type
    such a line.
  - **Read by rule, in code, never by a model**, on the pages of forms only and never on an
    audit-trail page. One platform's form is read (Adobe Acrobat Sign: a name, then
    brackets that hold the date as a short month, a day and a four-digit year, a 24-hour
    time and a zone's abbreviation). A stamp no pattern knows is on the page and not read,
    and the panel says "none of a kind that is read".
  - **The patterns take time in proportion to the text's length**: bounded repeats only, a
    name of at most 6 words and 80 characters looked for on the stamp's own line, at most
    500 stamps a document.
  - **A stamp's name is a value from the page**: data like every extracted value, also in
    any export. No master role sees a name, a time or an ID; the master view has a count.
  - **A time** is typed only for EST, EDT, CST, CDT, MST, MDT, PST, PDT, AKST, AKDT, HST,
    UTC and GMT, read as the United States zones; otherwise kept as written, with a note.
  - **Compared with the audit trail when one was read and names a signer.** A stamp that
    names someone the trail does not have as signed is a reason for review
    (`signers_disagree`); a time more than 2 minutes from the trail's is one
    (`signing_times_disagree`); a time that cannot be compared is a note; a signed signer
    with no stamp is a note, for now. Names agree when one name's words are all in the
    other's, in order, and the shorter has at least two words.
  - **A trail that could not be read, or that names no signer, is nothing to compare
    with** (owner, 2026-12-02): the stamps are then not compared, none is a disagreement,
    and the reason raised for the trail stands on its own.
  - **The panel's Signing section says which sources were found and which were not**,
    always, each as found, not found, or not read when the document was processed. The
    envelope ID's line shows only when a stamp was found or the document has an audit
    trail.
  - **Known limits:** a stamp written "Last, First" reads only the part after the comma;
    a label word with no punctuation before a name becomes part of the name shown.
  - The worker probe makes 192 checks (five for a stamp row); the isolation Lambda 88.
  - **Deployed and verified in dev on 2026-12-02.**
- **An audit trail's answer that names a signer and no event at all is asked once more**
  (owner, 2026-12-03; about one answer in ten on made-up certificates). The first answer
  stands if the second is no better: its signers are kept, and the missing event is
  flagged as before. Still at most two calls a question.
  - **The signature check is a second deploy, with no migration**, on or after 2026-12-03.
    `pyHanko`'s advisories are published only on its own repository, so the dependency
    audit will also read that list and fail on an advisory that covers the locked version,
    or if the list cannot be read. That a signature is a certifying one is not stored.
- **The signature check** (owner, 2026-12-03; built that day; no migration, grant or
  permission).
  - **Where it runs.** A sandbox child only (`sandbox.jobs.signature`). PDFium decides
    whether the PDF has a signature; `pyHanko` (0.38.2) is loaded only when it has one,
    inside one function of the child's jobs, with its strict reader and its synchronous
    integrity functions. No certificate is validated, nothing is fetched and no time is
    read. The task's main process never loads `pyHanko` or what came with it (a source
    test, an image test and a probe check).
  - **What it answers.** `none`, `not_modified`, `modified` or `unchecked`, with a count
    of signatures. It says whether the PDF changed after it was signed, never who signed
    it; no line says "valid", "trusted" or "verified".
  - **A reason code from a fixed set of thirteen** goes with `modified`
    (`covered_bytes_changed`, `signature_does_not_hold`, `less_than_a_revision`,
    `later_changes`) and with `unchecked` (`not_opened`, `too_many_signatures`,
    `readers_disagree`, `weak_digest`, `unknown_kind`, `pdf_refused`,
    `signature_refused`, `error`), and one with `not_modified`
    (`tolerated_free_entry`, below). It is kept in the `signers` event's detail
    (`signature_why`). No panel wording for it yet. **Showing it in the master step
    view needs a migration (one more column of `platform.ingestion_events_v`): not
    built, the owner decides.**
  - **An encrypted PDF is opened with the empty password, and with no other.** A signed
    PDF that is permission-restricted with no password (an e-signing service's sealed
    download can be one) is judged like any other. A PDF that needs a real password is
    held at inspection and never reaches the check.
  - **One tolerance** (owner, 2026-12-03). An e-signing service's own writer gives the
    free entry for object 0 of a cross-reference stream the generation 4294967295,
    which the strict reader refuses. The reader stays strict, and that one entry
    (object 0, free, exactly that generation) is left out before the library's check
    sees it; a "not modified" answer read that way carries `tolerated_free_entry`.
    Never a lenient read. Any other strict fault stays `unchecked`. **The list has
    one entry and grows only on the owner's word.** `pyHanko` is bound below 0.39,
    and a test fails if the library stops refusing the file without the tolerance.
  - **Not judged** (`unchecked`): a signature whose digest is SHA-1, MD5 or MD2; a file
    on whose signature count PDFium and `pyHanko` disagree; more than 1,000 signatures;
    a check that ended at a sandbox limit.
  - **Known limits:** a damaged certificate inside a signature is not judged (no
    certificate is validated); bytes appended after the file's end that are no revision
    are not counted as a change.
  - **Dependencies.** `lxml` is held below 6.2 until 2026-12-14, as a bound in the
    worker's extra. The worker image sets `AWS_CA_BUNDLE` to botocore's own file,
    because `certifi` came in with `pyHanko` and botocore would otherwise prefer it.
    The dependency audit reads `pyHanko`'s own advisory list (`audit-sources.toml`)
    with the CI job's own token. It had no exception path for it until 2026-12-25. Since
    then (owner) a dated exception may cover an advisory on that list, under a limit: the
    entry says the day it was added and names the test that pins what the signature check
    runs of the package (`tests/unit/test_certvalidator_reach.py`); an entry without either
    fails the audit. **It ends no later than 30 days after the advisory was published, as
    the list gives that day** (owner, 2026-12-26; never counted from the entry's own
    `added`, so a renewed entry gains nothing).
- **A specific form type needs evidence** (owner, 2026-12-03; measured twice on made-up
  pages, then applied). As it was, the model called nearly every page about a loan a
  loan application (54 of 130 measured answers), and such a page lost about a third of
  its values.
  - The page-assignment tool takes `evidence`: the page's own title line that names the
    form. The instructions say what is not an application (a note, an authorization, a
    disclosure, an agreement, a notice, a letter about a loan).
  - **Code keeps a specific type only if the evidence is on the page as a title**: a
    whole line of the text the model was shown that holds one of the type's title words
    (the rules', and for evidence only "mortgage application", "request for a ... loan"
    and "statement of earnings"), or part of such a line that is at most 60 characters
    and written as a title (no full stop at its end; every word capitalised but for a
    title's small words). Otherwise the page is a general form: counted in the `split`
    event (`pages_made_general`), and no reason for review.
  - The split rules are unchanged: they place no page by the three added forms.
  - **Known limits:** a sentence about a form, quoted whole, passes; so does a short
    line in a title's shape that holds the words and names something else. In 250
    measured answers the model gave neither.
  - No migration, grant, permission or read path.
- **The document panel's diagnostic file** (owner, 2026-12-03).
  `GET /documents/{id}/diagnostic`, tenant admins only for now: a JSON download of exactly
  what the document panel shows that admin (stored codes, not the panel's wording; a
  sensitive value as its last four characters), for checking how a document was processed.
  Every download is audited like every export. **A stated exception to the export rule:
  its values are not neutralised for spreadsheets**, because a changed value would spoil a
  comparison; the file's notice says so. Before the pilot: a variant without values, for
  sending to support. **Since migration `0023` (owner, 2026-12-04) the file also holds
  `evidence`, beside the panel's answer and at version 2**: why a field was flagged and
  how each page was split, in numbers and fixed codes (the two section 14 entries on
  evidence, below). No other answer carries it.
- **A confirmation in the document panel shows only on the document it was raised for**
  (owner, 2026-12-03), and so does an action's error.
- **A certifying signature's time is never shown as the time a person signed** (owner,
  2026-12-01). An e-signing service certifies a PDF when it is downloaded or sealed. The
  signature check says only whether the PDF changed after it was signed: it stores and shows
  no time of the signature's, and none becomes a signer's or a signing event's time.
- **Four changes after the first real documents** (owner, 2026-12-01; built and approved
  that day; migration `0017`, which must be in before the new code runs):
  - **Which grounding rule failed is recorded**: for each field in the tenant's fields
    object, whether its quote is on the page and whether the quote confirms the value; on
    the `extract` event, a count of each. Counts only in the event and the log.
  - **The looser grounding check.** The two rules stay. A value they refuse is still
    grounded when the page itself shows it: a text value by its words (punctuation and line
    breaks ignored; a value of three words or more also as at most two unbroken runs of the
    page's words, in order, with at most 25 words between them); a code of six characters or
    more when the whole value is one unbroken run of the page, never from parts. A date, an
    amount and a whole number keep the two rules. Such a value carries a note
    (`grounded_loosely`, shown on its row), never a reason for review;
    `extracted_fields.grounded_by` says how each grounded value was found.
  - **A general form's reference number that equals an identifier the same document already
    stores whole is stored whole too.** The reference number only: never a tax ID, an
    identity document number or a bank number. Decided in code once every form is read,
    from the values, never from a label.
  - **A form field with no area, or hidden, does not send its page to Textract.** A visible
    field still does. (A digital signature's field is usually one that draws nothing.)
  - **Text reuse knows the rules** (owner, 2026-12-01): a text object records the version
    of the rules that choose which pages go to Textract, and a later attempt does not reuse
    text read under older rules. After a change to those rules, "Process again" reads a
    document's text afresh, once; a scanned page then pays Textract a second time.
  - **Never work a value out** (owner, 2026-12-01). The forms' instructions say to record a
    value only if a page prints it (never calculated from other values, converted into
    another unit or put together from pieces; a value printed across consecutive lines is
    one value), and only under a name it matches. A loan's term is recorded in months as a
    plain number only where a page states the term; in another unit it is kept as the page
    writes it; a loan date and a maturity date are not a stated term. Measured on made-up
    pages before it was applied (`scripts/check_extraction_tools.py --wording`). The
    grounding check stays the backstop.
  - **A field's page** (owner, 2026-12-01). Where a call shows one page, the code sets
    every field's page and does not take it from the model. Where a call shows several, a
    field that names a page outside them is dropped on its own, counted and is a reason
    for review (`page_not_shown`); the rest of the answer is kept. A whole answer is
    refused only when it cannot be read at all.
  - **A number in brackets** (owner, 2026-12-01) is a negative, as in a table of amounts,
    unless the words just before it spell that same number ("twelve (12) months",
    "twenty-five thousand dollars ($25,000.00)", "six percent (6%)"): then the grounding
    check reads it as the number itself. No sign is ever changed: the stored value keeps
    the sign the model gave, and a value and a quote that disagree in sign are not
    confirmed.
  - **A long form read in several windows** (owner, 2026-12-01; migration `0018`): for a
    field a form has once, the first window at or above the low-confidence threshold wins,
    and if none reaches it, the highest confidence. Windows that give the same value (case
    and spacing ignored) agree. Windows that give different values raise a note of their own
    on that field's row; the low-confidence note is for a field under the threshold only.
- **The state machine**: Fingerprint, Companion, Claim, Worker, Release (the plan's decision
  10; confirmed by the owner on 2026-12-01). The companion step therefore also runs for a
  document the task then holds or fails. **A failure of the companion step itself is never
  silent**: after its retries the document is `failed` with `companion_failed`, the failure
  is alarmed, no task is started, and "Process again" runs everything.
- **"Process again"**: no rule changed. Final statuses were already accepted at once, and the
  five-minute rule was already for a `processing` document alone.
- **The worker's listing refusal** (owner, 2026-12-01): the isolation probe asks S3 Vectors
  to list its own tenant's index, once, in one function, and must be refused. It is the one
  listing call in the pipeline's code; the source test names that function as its one
  exemption. The probe makes 187 checks.
- **The portal** shows a Search index line with the number of passages; a notice for a
  document that needs review, with every reason in plain words and that it is left out of
  search until it is marked as reviewed; and, before a Ready document is processed again,
  that it will be out of search until processing finishes. The "later steps are not available
  yet" note is gone; a document that rests at `processing` from before the Search index step
  says so, and that "Process again" finishes it.
- **Test files**: `26-needs-review.pdf` ends `needs_review` by a rule in code (a page of fine
  print with more text than is read of one page at once), not by a model's answer;
  `27-hundred-pages.pdf` (`--pages-100`) is the 100-page run, about 20 cents.

**Audit and what master roles see (sections 5 and 7a)**

- Both master roles see every audit row's actor and target, tenant users' email addresses
  included: the audit record is not an admin list view (2026-11-23).
- Who opened a PDF is shown to tenant admins only (2026-11-24).
- Master admins see a failed step's code and error type; tenants see plain words
  (2026-11-24).

**Build and deploy (sections 2 and 3)**

- Lambda and task images are built by `scripts/build_image.py` with attestations off, pinned
  base images, and their dependencies and code as two layers (2026-11-25).
- A file Git marks as LF is LF on disk (2026-11-27).
- CI holds no AWS credentials and signs in to no registry. It keeps the pinned base images
  in its cache and retries a failed pull with growing waits, because a public registry's
  anonymous limit (`429 Too Many Requests`) failed it during step 5 and again on 2026-11-27
  (2026-11-27).
- Pull request #5 stays open until stage 4 is complete and verified: both halves of step 6
  merge to `main` together (2026-11-27).
- Staging and Production: raise the Lambda concurrency quota before the first deploy
  (2026-11-25).

**Recorded on 2026-12-03 (owner): priorities, a known defect, and two requirements for after
step 6**

- **Priorities:** documents from the Crypton Mobile e-signature service come first, DocuSign
  documents second.
- **Known defect (step 6, split): forms of one type in a row are one part.** Only a page a
  rule places can start a part, so neighbouring general forms merge, and a form the model
  places by its title loses its later pages. The fix is measured on made-up documents (a
  page's own title, confirmed on the page in code, starts a new part: 20 of 45 answers right
  as deployed, 43 of 45 proposed) and waits for the owner. Not applied.
- **Known limit (step 7, signature check):** a signature made by an older method
  (`adbe.pkcs7.sha1`) reads "could not be checked": the checker does not list it.
- **Known limit (step 5, text):** text inside a picture on a page whose text layer is good is
  not read unless pictures cover more than about a tenth of the page.
- **Requirement, review preferences:** a tenant admin chooses, for each reason for review,
  whether it sends a document to review or is kept as a note only. With a platform ceiling on
  which reasons may be relaxed, reasons that are never relaxable (a PDF changed after
  signing), a relaxed value left out of what search and answers use, counts by reason, every
  change audited, and each document recording the treatment that applied.
- **Requirement, form types as data:** signing belongs to the envelope and is the same for
  every type; everything else follows the form's type (its fields, which are required, which
  are sensitive, what sends it to review). Types are built-in or defined by the tenant with
  title hints; the general form is the fallback. A tenant may also say a signature is
  expected. Later: an envelope's expected set of forms.

**Recorded on 2026-12-03, night (owner): what was applied, a known gap, and intended behaviour**

- **Applied (step 6, split): a page's own title starts a new form.** The model quotes each
  page's own title line; code keeps it only if it is on the page as a title, is not a line of
  the page before, is not numbered like a section and is not the heading of something
  attached (a schedule, exhibit, appendix, annex, attachment, addendum or rider). A page with
  its own title, different from the part's, starts a part; a page with no title goes on when
  the model gave it the type it gave the page before. The heading of something attached joins
  a page a model placed, never a page a rule placed. Every attempt splits afresh.
  **Known limits:** a table under a title-shaped heading of its own can become a general form
  of its own (seen in 2 answers of 5; no value lost); a title that begins with a section word
  and a number ("Section 8 ...") is read as a section's heading.
- **Applied (step 8, grounding): a quote is on its page as written, or by its words**: its
  words and numbers, in the same order with nothing between them, are a run of the page's.
  Only punctuation, the style of a quotation mark, a hyphen at a line's end and spacing are
  ignored. Every number is compared exactly as it is written.
- **Known gap (step 5, text): a choice made by ticking a box is not read on a page with a
  text layer.** A ticked box is a drawn shape and a signature a small picture; neither is in
  the text layer, and such a page does not go to OCR. (This replaces the "text inside a
  picture" limit above as the real gap on the owner's document; the picture plan is dropped.)
- **Known defect (step 5, text): on a form filled through an e-signature service the filled
  values come after the form's last line in the page's text**, apart from their labels: the
  text keeps the order the page draws it in. Values are then recorded under wrong labels,
  mostly without a flag. Measured on made-up forms; a fix (each piece of text placed where it
  is printed) is proposed and not applied. Test file 38 shows it.
- **Intended behaviour:** a field whose line on the form is blank, and for which the model
  takes a value from elsewhere on the page, is flagged "Not found on the page".
- **Models:** AWS has granted the dev and prod accounts access to Claude Sonnet 5.5 and Claude
  Haiku 5.5 (owner, 2026-12-03; tested on the US profiles from `us-east-1`). Both are to join
  the catalog; no tenant's model and no default changes until the owner says so. Claude Haiku
  5.5 has a second price for a prompt over 100,000 tokens, which the catalog's one price a
  model does not hold yet.

**Recorded on 2026-12-03, late night (owner): the older signing method, and marking many reviewed**

- **Applied (step 7, signature check): a signature made by an older method.** One
  `adbe.pkcs7.sha1` signature is judged by its SHA-1 digest, in the sandbox child. It
  replaces the known limit above (such a signature read "could not be checked").
  - A digest that matches, under a range that covers the whole file but the signature,
    with a signature that holds: "Digital signature: unchanged since signing, checked by
    an older method (SHA-1) that gives weaker assurance." No review.
  - **The exact limit:** SHA-1 cannot rule out a file that whoever built it prepared in
    advance, so that two versions share one digest. Nobody can change an already signed
    file they did not prepare that way. The panel says so under the line.
  - A digest that differs: "modified after signing", a reason for review.
  - **A digest that matches under a range that stops before the file's end, does not
    start at its beginning or leaves a second gap: "could not be checked"**, with a
    reason of its own, and a reason for review. Content outside the signed range was
    added after signing or was never signed.
  - Any other signature of an older method (`adbe.x509.rsa_sha1`, signed attributes, a
    second signature, contents that cannot be read, a signature that does not hold with
    its certificate): "Digital signature: made by an older method that is not checked."
    No review.
  - The reason is a code from a fixed set of 22, shown in words in the tenant's panel
    and as its code in the master step view. No time of a signature is read, and no
    line says who signed.
- **Applied (step 8): a field that is not grounded records which rule failed**
  (`quote_not_on_page`, `value_not_in_quote`, `quote_and_value`), on its row.
- **Applied: "Mark reviewed" for several documents** (tenant admins), in one request of
  at most `reviewManyMax` documents (stack config), each named with the attempt its row
  showed. A document whose attempt has moved on is skipped; one whose PDF was changed
  after signing is refused there and is marked only in its own panel. Each marked
  document has its own event and audit row. The history gains a "Reason for review"
  filter.
- **Applied (step 7, audit trail): a trail written as a history table has one event for
  each row**, the rows about the document as a whole among them (no signer). A cost to
  watch: on a certificate with no history table the model more often answers with its
  signers and no event, which is asked once more.
- **Built and not applied (step 5, text): a page whose text goes back up the page three
  times or more is written from where each word is printed**, rows from the top down,
  so that a filled value stands beside its label. It is the fix for the known defect
  above; it waits for the owner's decisions and the numbers from real copies.
- **Models (owner, 2026-12-03, late night; nothing built):** retention for Claude Sonnet
  5.5 and Claude Haiku 5.5 is accepted on the evidence of the owner's test calls under
  the account's `none` mode. Each takes the jobs of the model it could replace. The
  spend alarm is to become one alarm for each model.
  - **Measured: with a tool marked `strict`, as every step sends it, both new models
    return broken tool calls** (a list cut after its first field, a garbled list,
    empty strings). Without the mark every answer was whole, at about $0.0025 a
    five-page made-up document for Claude Haiku 5.5 (Claude Haiku 4.5: $0.022) and
    $0.050 for Claude Sonnet 5.5 (Claude Sonnet 4.6: $0.067). Neither model can take a
    job until the owner has decided on the mark.
  - **One price a model is enough if a request is held under 100,000 tokens by its
    size in bytes** (a token is never shorter than a byte): about 90,000 bytes a
    request. Today's largest request is 120,000 characters of page text, about 35,000
    tokens for English text.

**Recorded on 2026-12-04 (owner)**

- **The rule for a signature of an older method:** "made by an older method that is not
  checked", with no review, is only for a well-formed signature of a kind the check does
  not judge. Anything malformed or failing a test is a reason for review. (Being built:
  a right digest under a signature that does not hold with its certificate, and a byte
  range that cannot be read.)
- **Requirement (step 8, a field's page):** a quote that is not on its cited page and is
  on another page of the same form puts the field on the first page that has it, with a
  note. A quote on no page of the form is flagged. (Being built.)
- **Requirement (step 5, a page's text):** the whole page is never sorted into lines.
  Only the pieces drawn out of place are moved to where they are printed; the main text
  stays in the order its author drew it; a page placed by rule as an audit trail keeps
  its drawn order. No count of how often a page's text goes back up separates a filled
  form from a page that reads correctly (the owner's numbers from real copies).
- **Not stored:** a signer's phone number on an audit trail, as its location is not.
- **Known (step 8):** a footer line can be stored as a party of a general form. A
  defined form type with its own field list is the answer.
- **The `strict` mark on a tool stays for the models in the catalog.** With it the two new
  models returned a broken tool call in 53 of 220 measured calls, most of them a list cut
  after its first entry, which the step's own check cannot see (every field is
  optional). AWS's pages mark strict tools as supported for both and say nothing of it.
- **The `strict` mark is a setting for each model in the catalog** (owner, 2026-12-04):
  on for the three models there today, off for Claude Sonnet 5.5 and Claude Haiku 5.5.
  (Being built, as the catalog deploy.)
- **No guard against a list cut short** (owner, 2026-12-04). A count given before the
  list caught every cut list and refused one whole list in five, on every model. Cut
  lists were seen only with the mark on the two new models, which run without it.
- **A ceiling on a request's size applies only to a model that has a higher price for
  long prompts** (owner, 2026-12-04). The other models keep their windows as they are.
- **The made-up set goes to Claude Haiku 5.5 first, and real documents only after the
  owner has compared the made-up set and said so** (owner, 2026-12-04, night; before
  that: only made-up documents to the two new models). The evidence on retention: neither
  model is on AWS's full list of models requiring retention, a model that requires it is
  refused under mode `none`, and every call to the two was answered under `none`.
- **No request sets a sampling parameter** (`temperature`, `top_p`, `top_k`): Claude Sonnet
  5.5 refuses a request that does. A request's inference settings are its cap on output
  tokens.
- **Claude Sonnet 5.5 and Claude Haiku 5.5 are billed through AWS Marketplace**, under the
  model provider and not under Amazon Bedrock. The alarms read token counts and are not
  affected; a budget must cover that line.
- **Known:** with thinking on, a statement of 41 values took up to 3,311 of the extract
  step's 4,096 output tokens on Claude Haiku 5.5.
- **A reason code's meaning never changes once rows are stored under it** (owner,
  2026-12-04). A case that needs other words gets a code of its own, and the old code
  keeps its sentence for the rows that have it.
- **Every client that makes a billed call makes exactly one try at the SDK** (owner,
  2026-12-04). Retries are the pipeline's own: throttling, a passing service error and no
  answer, with backoff, for five minutes. Known: a try that got no answer may have been
  billed and has no usage row.
- **Known limit (signature check):** on a file with a signature of an older method,
  validation data added after the last signature reads "content added after signing", a
  reason for review; without the older signature the same file reads "not modified".
- **Not built (signature check):** among several signatures, each older signature's own
  signature is not tried.
- **Step 5, a page's text (built):** a page is changed when it has at least one piece
  drawn out of place and no rule places it as an audit trail. On the owner's four real
  copies no page's legible share falls.
- **Tool choice is `auto` in every request**, and exactly one call of the request's tool
  is an answer (recorded as known; owner, 2026-12-04).
- **Not known:** whether AWS credits cover a charge billed through AWS Marketplace.
- **Requirement (steps 6 to 8, the cap on output tokens):** 8,192 for every step and
  every model (owner, 2026-12-04; the signers and extract steps had 4,096). A reply cut
  at its cap is not one finished tool call: asked once more, then a reason for review.
  The isolation probe's call and the seed's test call have 1,024. (Built in the catalog
  deploy's worktree; not applied.)
- **Known (step 8):** on a made-up statement with thirty fee lines, the deployed model
  (Claude Haiku 4.5) sent everything but the fee lines in 9 answers of 10, as one
  finished and accepted tool call, and nothing notes the lines left out: every field is
  optional. Claude Haiku 5.5 sent all 41 values in 10 of 10.
- **A measurement script tries every call once** (owner, 2026-12-04):
  `scripts/check_extraction_tools.py` has no retry of its own, so that its cost limit
  means what it says. (Built in the catalog deploy's worktree; not applied.)
  Known: a call with no answer may still be billed, at most one a run.
- **Known gap (step 8), in the owner's words:** "The model in use leaves out the repeated
  lines of a long list without a note, and the document ends Ready. Measured 9 of 10 on a
  made-up statement of 41 values; Haiku 5.5 returned all 41, 10 of 10." No guard is built
  for it now. The statement is test file 42.
- **Step 5, a page's text (regression; fixed in 1d0030a, deployed 2026-12-04):** late words that stand
  side by side on a row are one piece and go together to the place of the piece's first
  word. Without it a signature stamp whose name is drawn as two pieces lost its first
  word where a word of the page's own text begins between them.
  Confirmed on one of the owner's documents on 2026-12-04, in numbers: the deployed code
  reads a 3-word name as 2 words on one page of three; with the fix every page reads the
  same names.
- **Step 6, the split (reported as a regression; not reproduced, open):** on a document
  whose pages carry the same notice line drawn last and printed at the top, that line is
  each page's first line since deploy 3. The merge rules are unchanged; the parts depend
  on the line the model quotes as a page's title. **Measured on 2026-12-04 on a made-up
  file of that kind: the model quoted each page's own title every time (Claude Haiku 4.5
  and Claude Haiku 5.5), and the parts were right as drawn, as deployed, and with a rule
  that hides such a line from the model.** The worker's log has the same number of parts
  for the real documents before and after deploy 3, and a different number in one
  attempt before it: a document's parts can differ between attempts. No rule is built.
  **Known:** leaving such a line where it was drawn would also leave an envelope stamp
  drawn last on every page unfound (a test now holds that the stamp is found on every
  page).
  **Known limit, and its cause (owner, 2026-12-04):** the split starts a part at a
  page's own title, which the model must quote and code must find written as a title:
  at most 60 characters, no full stop, question mark or exclamation mark at its end, and
  every word beginning with a capital or a digit but for ten small words. **A title in
  sentence case ("Payment receipt") fails that**, so a page under such a title, after an
  unrelated page of the same type, joins the page before it. Measured on a made-up
  document of the real kind (test file 44, 30 answers): the model quoted the true title
  every time and the split never counted it. **Decided (owner, 2026-12-04, night;
  applied in fa035b3, deployed and verified in dev the same night):** a quoted line also counts as a page's own title when it
  is in sentence case: at most 60 characters with no mark at its end, its first word
  beginning with a capital, every word letters only, and at most 4 words. On 184 saved
  answers it changes only that page, which then stands alone every time; on Claude Haiku
  5.5 the true parts came 10 times in 10 where the receipt had joined the agreement 10
  times in 10. The rule for a specific form type's evidence stays as it is. No version
  changes: a stored document's parts change at its next "Process again". **Known risk:**
  a short plain line that is no title counts if the model quotes it as one (none in 184
  saved answers).
  **The owner's condition on it (2026-12-04; applied in 7b4f49f, not yet deployed): a
  sentence-case line counts only if it is among the first 3 lines shown of its page**,
  blank lines not counted. A line written as a title counts wherever it stands. On the
  184 saved answers nothing changes against the rule without the condition (169 with the
  true parts; the receipt alone 30 times in 30). **Known limit: a page with three running
  lines above a sentence-case title would not count it.**
- **Step 6, split evidence (owner, 2026-12-04; migration `0023`, applied in 09ec128, not
  yet deployed):** `document_parts.split_evidence`, one JSON list with an entry a page of
  the part, **in numbers and codes from fixed lists and no text of a document**: what
  placed the page (a rule and which, the model, or no usable answer); the type the model
  gave and the type kept; its confidence; whether the model quoted a title and what code
  made of it (counted, or the rule that refused it); and the rule that joined the page to
  the part before it or began a part with it. The worker inserts it and cannot read it.
  For tenant admins, in the diagnostic file; in no other answer, and for no master role,
  lookup role or view in schema `platform`. Every record is made through
  `assay_schemas.evidence` and sent only as the same class accepts it.
  **To decide with the tenant-level phase (owner, 2026-12-04):** the type the model gave
  and the type kept are fixed codes today. When form types become a tenant's data, the
  evidence must still hold codes and never a tenant's wording.
- **Step 8, grounding (measured, nothing changed; owner, 2026-12-04: no change):**
  accepting a quote of a number as two runs within 25 words would ground a "label, then
  value" quote across a header table, and would ground a label joined with the wrong
  column's value as readily. No text-only rule tells the right column from the wrong one.
- **Step 8, why a field was flagged (owner, 2026-12-04; migration `0023`, applied in
  09ec128, not yet deployed):** `extracted_fields.not_grounded_evidence`, and the same in
  the fields object. For a field that is not grounded, **in numbers and codes from fixed
  lists and no text**: which rule refused it; which reading of the page its quote was
  compared with (text layer or OCR, placed or not); how often the value's own writing is
  on the page; and, where the quote is not on the page, how many of its words and numbers
  are there, the longest run of them in order, the kind of the piece the run stops at (a
  word not on the page, a number not on the page, a number written another way, a piece
  that is elsewhere on the page, characters only), and whether the quote is two runs and
  how far apart. Same grants and read paths as the split evidence. The quote itself is
  shown to nobody.
  **Known limit (owner, 2026-12-04; no work now):** the count of the value's own writing
  compares the stored form, so an amount can count 0 on a page that prints it with a
  sign.
- **Known (step 8; owner, 2026-12-04; no work now): a sensitive value of four or fewer
  characters shows as empty in its row.** Later it should show that a value is present.
- **Known limit, step 8: a value in a header table** (owner, 2026-12-05; seen on a real
  document through its evidence). Where a page prints a row of labels and, on the next
  row, each label's value, a model quotes the label joined to its value. That quote is
  not a run of the page's text, so the value is flagged, though the page prints it.
  The text alone cannot tell the right column from the wrong one. **Planned, not
  built: a check by the words' positions**: such a quote is grounded only when the
  value's cell stands directly under the label's cell and overlaps it more than any
  other; a value under another label stays flagged. `CLAUDE.md` has the plan, what
  it needs (a wider check on `grounded_by`, one more value on the tenant's panel)
  and made-up test file 45.
- **Known (owner, 2026-12-05): every call to Claude Haiku 5.5 and Claude Sonnet 5.5 is
  served in `us-west-2`** (CloudTrail, every call seen), where this account can neither
  read nor set the Bedrock data-retention mode. The three older models are served in
  `us-east-2`. Which Region's setting governs a routed call is a question for AWS.
- **Known, step 8 (owner, 2026-12-05): a general form has no name for a rate.** Its
  `amount` is an amount of money, and the instructions say to leave out a value no
  name fits: Claude Haiku 5.5 stores no percentage on a general form; Claude Haiku
  4.5 stored one as an amount. **Proposed, not built:** a kind `percent` and a name
  for a rate.
- **Known, step 6 (owner, 2026-12-05): two pages kept as the same type can be split.**
  A page with no title goes on when the model *said* the type it said for the page
  before; the types kept after the evidence gate are not compared. **Proposed, not
  built:** such a page also goes on when its kept type is the part's. Also proposed:
  a rule that places an audit trail's continuation page (a date line then a time
  line, and little else) with no model call.
- **Known, step 8 (owner, 2026-12-05): a filled value printed just above its label**
  (the label under the blank) shares no row with the form's own text, so it is
  written as a line of its own, away from its label, and a model must pair them. On
  a real document one model stored one such value under a neighbouring label,
  grounded. A made-up page whose values share their labels' rows did not reproduce
  it (0 of 260 on either model). **Planned, not built:** a guard by the words'
  positions for a grounded value under the wrong label.
- **Rule (owner, 2026-12-05, night): the owner's real documents go to Claude Haiku 5.5
  or Claude Sonnet 5.5 only once the AI services check passes for both, with each
  model's effective data-retention mode reading `none` in the source Region (the
  models endpoint's own record of the model). Made-up files may.** Every call to the
  two has been served in `us-west-2`; the owner's four documents ran on Claude Haiku
  5.5 at 15:41 UTC on 2026-12-05, before this was known. The endpoint does not list
  either model in `us-east-1`, so the check cannot pass today.
- **Planned, not built (owner, 2026-12-05): the model's catalog name for each attempt,
  in the document panel and the diagnostic file**, read from the attempt's own usage
  rows. It would be the first read path to `ai_usage`.
- **Requirement, envelope types (owner, 2026-12-05; the next major piece after step 6
  closes; plan only, nothing built).** An envelope is one uploaded PDF. An envelope
  type is the tenant's own data: a title, a code of up to 10 capital letters and
  digits (unique in the tenant, never changed or reused), the forms expected, and for
  each form its fields (name, kind, required or optional, a short hint). The system
  recognises a type in code, with no model call, and says why by evidence codes; an
  envelope of no known type is listed as unknown. A tenant admin teaches by example
  from a document's panel. Names and hints reach a model only as data. Each type has
  a review policy by reason, form and field; a waived reason is still stored and
  shown, and a document changed after signing and a scan hold can never be waived. A
  required field that is missing sets `needs_review` under a new code. The document
  panel becomes a pane that slides out from the right. **It changes section 1's scope
  ("tenant custom field definitions" is out of scope there) and needs a place in
  section 12; it replaces the two requirements of 2026-12-03 above where they
  differ, once the owner has answered the open questions.** **A type's policy may waive
  `low_split_confidence`** (owner, 2026-12-05, night). `CLAUDE.md` has the
  requirements R1 to R9, where this spec is silent, the plan and the questions.
- **Known (steps 6 to 8): a model without the `strict` mark can still return a damaged
  tool call.** One of 20 calls to Claude Haiku 5.5 on 2026-12-04 sent its list as one
  garbled string (none of 176 before). The step's own check refuses such an answer and
  asks once more.

**AI questions, the demo slice (owner, 2026-12-07; to review after the demo)**

- Vector search only; lexical search waits for step 8's plan. The answer arrives whole, not
  streamed. The citation chip opens the PDF at its page in a new tab; the PDF.js viewer with
  the passage highlighted comes after the demo.
- **Amendment to section 9, step 2:** the answer model gets the passages and, for the
  documents in play, their grounded, unflagged, unwaived fields (masked values stay masked)
  and their signers' names and signing times (no email). The documents in play are every
  `ready` document of the tenant while it has at most 50; above that, only the documents of
  the retrieved passages. A citation may name a passage's page or a field's page; any other
  citation is dropped.
- A search hit with no `chunks` row, or whose text or page differs from its row, is dropped
  and raises a security notice: an ERROR line (the API's error alarm) and a `security`
  audit row (`search_hit_mismatch`), IDs and codes only; no SNS publish from the API. A hit
  of a document that is not `ready`, or of an earlier attempt, is dropped quietly.
- The API task role may call `InvokeModel` only, on the profiles in stack config
  `apiQueryModels` (Claude Haiku 5.5 in dev) and on the embedding model, only through the
  Bedrock endpoint; the endpoint's policy admits exactly the worker and API roles. The
  storage service's `chat` access writes under `chat/` in the caller's tenant only.
- No question, passage, field or answer text is in any log or database row: they are under
  `chat/` in the tenant's bucket. A conversation has no title.
- One more route than section 10 lists: `GET /chat/conversations/{id}/messages` (the
  conversation's own user only), which reads the questions and answers back from `chat/`.

**Document types, the demo slice (owner, 2026-12-07; head 2; to review after the demo).
Replaced by slice 1 of envelope types on 2026-12-22 (migration `0032`, the block after
this one): the demo's four tables, seven routes and lookup function are gone, and its
rows were moved.**

- A tenant admin defines a document type (a code of up to 10 capital letters and digits,
  fixed once made; a title; up to five title hints; up to 40 expected fields, each optional
  unless required, of the kinds text, date, amount, number, code and percent) and the
  reasons for review it ignores. Migration `0026`: four tables with forced row-level
  security; the tenant role reads, adds and changes them and deletes nothing.
- The admin assigns a type to a document in its pane. A suggestion is made in code by
  matching the type's title and hints against the document's form titles and its file name;
  no model is asked. Recognition by the type's fingerprint (the plan of 2026-12-05) is not
  built.
- At the worker's last step: a required field that no stored field's name or label matches
  is a reason for review, `required_field_missing`; a reason the type ignores no longer
  sends the document to review and is recorded as ignored in the step's event. A change
  applies at the document's next attempt.
- **The platform's ceiling is held in code and in the database**: only
  `signature_unchecked`, `signing_times_disagree`, `low_split_confidence`,
  `ungrounded_value`, `value_under_another_label`, `role_term_differs` and
  `value_beside_a_blank` may be ignored; the never list above, and
  `required_field_missing`, never are.
- Expected fields do not yet change what the model is asked: extraction is as today, and
  the type's fields are matched against what was stored. No master route; audit rows hold
  IDs, the type's code and reason codes only.

**Envelope types, slice 1: fields, forms and envelope types by definition (owner,
2026-12-22; migration `0032`; `proposals/envelope-types-slice-1.md` is the design)**

- **Two levels and shared fields.** A tenant's **field definition** has a name and a kind
  (text, date, amount, integer, code, percent) and may be marked sensitive; it is shared by
  every form that uses it. A **form** has a code, a title, up to five title hints and up to
  40 fields, each one of the tenant's definitions or one of the platform's own fields
  (read-only), each optional unless marked required. An **envelope type** has a code, a
  title, an optional range of total pages, up to 20 forms in order (one of the tenant's or
  a built-in form, each expected or not, with its own page range) and the reasons for
  review it ignores.
- **One namespace of codes** for forms and envelope types (`type_codes`): up to 10 capital
  letters and digits, never changed or reused. `PAYSTUB`, `IDDOCUMENT` and `AUDITTRAIL`
  are refused: they read as a built-in form.
- **A field definition's name may not be one of the platform's fields' names**, compared
  without case, spacing or punctuation. Its kind never changes. **Sensitive is add-only.**
  A definition a form uses cannot be retired.
- **Versions.** What a version says is stored by version and never changed in place: a
  form's title and title hints and an envelope type's title and total pages in a row of
  their own for each version; a form's fields, an envelope type's forms and its ignored
  reasons as rows with `version_from` and `version_to`. Outside a version: a type's code
  (it never changes), its status (whether it can be given now; retiring makes no version)
  and the pointer to its current version; and a field definition's name, sensitive mark
  and status (a definition is shared and has no versions).
- **The database holds the version rules for every role** (triggers): a type is made at
  version 1; its version rises by exactly one; the current version has its version row
  when a transaction ends; a version row is written once; a range row is written at its
  type's current version; `version_to` is set once, to the current version, and nothing
  else of a range row ever changes.
- **A changed form makes a new version of every envelope type that holds it**, in the same
  transaction; the screen says which ones before it saves.
- **A document's envelope type** (`document_envelopes`, one row a document): given by a
  tenant admin in the document's pane, or chosen by a tenant admin for a batch on Upload
  (every PDF of the batch takes it; the split still runs). Its origin is `assigned`,
  `upload` or `cleared`. Each time a person gives a type, an example is recorded
  (`envelope_type_examples`, insert-only). **Rule for recognition (slice 5): an example
  teaches only while the document's row still names that example's type.**
- **At the worker's last step** the document's type is read through
  `pipeline.worker_envelope_type()`: a required field no stored field matches is
  `required_field_missing`; a reason the type ignores is recorded as ignored. The event
  holds the type's ID and version. The ceiling on what may be ignored is as the demo had
  it, in code and in the database.
- **"Save as a new envelope type"** in a document's pane proposes forms and fields from
  what the document stores (names and kinds, no value); nothing is saved until the admin
  edits and saves it.
- **Ingestion history** (tenant): a filter by envelope type, or for documents with none;
  an optional column with the type's code. No export carries a type.
- **Limits:** 50 forms, 50 envelope types and 200 field definitions a tenant.
- **Not in slice 1:** recognition; extraction by a form's own fields (the model is asked
  as before, and a type's fields are matched against what was stored); an override of a
  shared form's required mark for one envelope type. **Open: tenant users choosing a type
  for a batch, once recognition can check the choice. For slice 2: whether a definition's
  name may change once values are stored under it.**

**Demo head 3: Billing, what an answer cost, the histories' range (owner, 2026-12-07)**

- **Billing**, a screen for both master roles: AI usage per tenant, model and job (ingest,
  embed, AI query; Amazon Textract by page), with calls, tokens in, tokens out, cost and
  totals; filters Tenant and a time range; an audited CSV export with spreadsheet formulas
  neutralised. Read through one platform view (migration `0027`,
  `platform.ai_usage_totals_v`: tenant, day in UTC, service, model, job, calls, tokens in,
  tokens out, cost), owned by `platform_view_owner`, SELECT for `platform_reader` only; no
  document, attempt, chat or text. A range covers every UTC day it touches. A cost is the
  one recorded with each call, at the catalog's prices of that day.
- **Ask**: under each answer, for tenant admins only, the answer model's name, the tokens of
  the answer and of the question's embedding, and the question's cost, from its own usage
  rows.
- **The ingestion histories and Billing start with no time range and ask for nothing until
  Apply**; the CSV export is available once results are shown. **Since 2026-12-08 they open
  with "Last 24 hours" chosen**, and still ask for nothing until Apply. **With the range
  cleared, Apply says "Choose a time range." and sends no request** (held again by the
  rendered check on all three pages since 2026-12-13).
- **Billing's costs** (owner, 2026-12-13): a row's cost is shown to four decimal places and
  the total's to two.
- **Document types**: the form checks each field before Save and keeps unsaved work (a
  click outside never closes it; Cancel, the close button and Escape ask first). Audit
  rows name their target: a type by its code, a document by its ID, never a file name.

**Envelope types and supporting files (owner, 2026-12-06)**

- Envelope types are build step 7, straight after step 6; section 1 brings tenant-defined
  envelope types and the review policy into scope (goal 10). Steps 7 to 9 become 8 to 10.
- A matched type's forms take their pages from the type, with no split call; pages it does
  not claim go through today's split. The five built-in form types stay for envelopes of
  no known type.
- A tenant may mark a field sensitive (it can add masking, never remove the built-in
  masking); a field's kind may be percent.
- A review policy is for one type only; there is no tenant-wide policy. The platform's
  ceiling is the list of reasons that can never be waived: changed after signing, a scan
  hold, `envelope_ids_disagree`, `signers_disagree`, `no_text`, `pages_unread`,
  `validation_failed`, `extraction_incomplete`, `page_text_truncated` and
  `supporting_file_hash_mismatch` (the system did not finish its own work, or the parts do
  not belong together). A policy may waive `signature_unchecked`, `signing_times_disagree`,
  `low_split_confidence`, a field not grounded, `another_label`, `role_term_differs` (a
  party bound by a defined term to another role than its label names; owner, 2026-12-06)
  and `value_beside_a_blank` (owner, 2026-12-06; built with item 2's change). It cannot waive a
  missing required field: the field is made optional instead.
- A waived document is `ready`; a flagged value stays marked and is left out of search and
  AI answers.
- A master role sees counts and state codes only. A platform audit row holds IDs, versions
  and reason codes; the tenant's own audit row may hold the type's code.
- A type's signals are objects in the tenant's bucket; the worker's new permission reads its
  own tenant's type objects only (listed for decision with the build).
- The companion file does not name a type.
- A type may say "a digital signature is expected" and "an audit trail is expected"; one
  missing sets `needs_review` under its own code.
- A type may list the supporting file types it expects (section 8a); this replaces the
  deferred question of stipulations.
- "Process again" applies the type's and the policy's current version to the new attempt.
- Supporting files are linked from the companion file (version 2, section 8), not uploaded
  by a tenant admin or paired by file name (section 8a).

**Model selection (owner, 2026-12-13; migration `0028`)**

- **A model's status is `active` or `retired`**, held by the database. A tenant's selection
  must name an active model, and a model that any tenant has selected cannot be retired:
  the database refuses both, for every role (two foreign keys from `tenants` to a generated
  column of `ai_models` that holds the model's ID only while it is active).
- **Retiring is config's and the seed's.** An `aiModels` entry says `retired: true`;
  `scripts/seed.py` first names every tenant that still selects such a model (tenant ID,
  name, job) and stops if there is one; otherwise the catalog load gives the model that
  status. There is no button and no route, and no application role writes the catalog.
  A retired entry keeps its permissions and its spend alarm until the entry itself is
  removed, and the catalog load stops when an active chat model has no entry: retire first,
  remove afterwards.
- **New tenants start with Claude Haiku 5.5 for both jobs** (`defaultIngestModel`,
  `defaultQueryModel`). A tenant that exists keeps its selection.
- **Every catalog model with the `query` job may be chosen for AI questions.** The API task
  role's Bedrock permission, the Bedrock endpoint's statement for it and `QUERY_PROFILES`
  follow the catalog; the stack setting `apiQueryModels` is gone. `InvokeModel` only, only
  through the VPC's endpoint, no streaming call. The third-party rule is unchanged.
- **Long prompts.** The catalog holds, for a model AWS charges more above a number of prompt
  tokens, that number and the two higher prices (`longPromptTokens`, `longPromptPriceIn`,
  `longPromptPriceOut`). The worker and the API each hold a request under the number, by
  its size in bytes (a token is never shorter than a byte). A call a reply still reports
  above it is costed at the higher prices, in both paths, and logged at ERROR.
- **A request to answer a question has a ceiling of 128,000 bytes** (instructions, tool,
  question and data), or less for a model with a long-prompt number.
- **A cap per question** (`questionCostCap`, US dollars; 1.00 when a stack does not say). A
  call's worst case is its bytes as tokens, the request's own overhead and its whole output
  cap, at the catalog's prices. If one call at the model's ceiling, with the question's
  embedding, could cost more than the cap, the question is refused before any model is
  called (`question_over_cost_cap`), and the user is told why and that a tenant admin can
  choose another model. The second try (made when a reply is not one valid tool call) is
  made only if what was spent and its own worst case stay inside the cap. So no question
  costs more than the cap.

**Tenant profile (owner, 2026-12-13; migration `0029`)**

- **A tenant has a profile**: a display name, an EIN, a United States address, a phone
  number and three contact email addresses (primary, billing, alerts). One row a business
  tenant in `tenant_profile`, made with the tenant under its legal name. `tenants` and its
  grants are unchanged.
- **Two names.** `tenants.name` is the legal name: **only a master admin changes it**
  (`PUT /admin/tenants/{id}/name`, audited as `renamed`). The display name is the tenant
  admin's to edit, and is what the portal shows its users (`GET /me`). Changing one never
  changes the other.
- **The EIN** is stored in the database as `NN-NNNNNNN`; a Social Security number's form is
  refused by a code of its own. **It is returned in full only to that tenant's admins**
  (`GET /settings/profile`). Master roles, every audit row and every log see at most its
  last four digits: master roles read `platform.tenant_profiles_v`, which has no `ein`
  column, and no role but the tenant's own has the column.
- **Master roles see everything else of a profile** (`GET /admin/tenants/{id}/profile`), and
  the changes in Audit history, with each value before and after.
- **The three email addresses are stored only.** There is no mail service and no
  confirmation link, and nothing is sent to them. Both portals say so beside them.
- **The tenant's role** reads its own row and updates the profile's columns, by column: never
  the key, the country or the generated last four digits. It adds and removes no row.
  `platform_writer` inserts the row (the tenant and its display name) and can neither read
  nor change it.
- **Forms.** State: a United States Postal Service abbreviation. ZIP: five digits, or nine
  with a hyphen. Phone: a United States number, stored as `+1` and ten digits however it was
  typed. Country: `US`. Each is checked by the API and again by the database.
- **Not built:** which notices each address may receive, sending anything, a tenant-wide
  deletion of a profile.

**Question step timings (owner, 2026-12-19; migration `0030`)**

- **Every question records how long its steps took** (section 7): the wait for the
  database, the search, the answer model's calls and the whole request. Numbers only: no
  question text, no document content and no name is in any of them.
- **Shown where a question's cost is shown**: to tenant admins, as a second line under an
  answer on the Ask page ("took 3.8 s · database 0.3 s · search 0.5 s · answer model
  3.0 s"). A tenant user gets neither line. An answer from before the migration has no
  timing line.
- The API's own log line for an answered question carries the same numbers, and the
  embedding call's by itself.
- **Master roles see none of it**: the usage totals view is unchanged.
- **The worker's calls record no duration**: its INSERT on `ai_usage` is by column, and
  the new column is not granted. **Approved (owner, 2026-12-20): `app_worker` gains
  INSERT on `ai_usage.duration_ms` in the next migration that is made anyway.**

**AI questions: a list answered by code (owner, 2026-12-21 and 2026-12-22; no migration)**

- Section 9, step 2a, is the rule. It rests on the typed columns of migration `0031`
  (`extracted_fields.kind`, `value_number`, `value_date`), which are derived from the
  stored text; the stored text stays the contract.
- **Why the narrow version** (three measurements on made-up documents, 2026-12-22, 480
  calls). Over a field list of free labels (a general form's label is a model's own
  reading of a page) the plan was right in 54 of 80 answers on the model in use, and in
  39 of 80 in a yes-or-no form: a second label for the same thing was left out. Over the
  built-in forms' fields and the signed date it was right in 100 of 100. So a general
  form's fields are not covered, and every list answer says how many ready documents that
  leaves out. **A tenant's own fields join the list when they come from definitions**
  (envelope types).
- **The sentence on "has no value" was measured apart** (2026-12-22, 21 calls on the
  build's own request): "has no value" is asked only of the documents that have the
  field's form, so no other condition is to be added. Without it, the model in use added a
  condition of its own (10 of 10); with it, none (0 of 10), and the rows were right both
  times. Code asks "has no value" of those documents whatever the plan adds.
- **The list is 34 lines**: the 33 fields of the three built-in forms that are not masked,
  and the signed date.
- **A list row shows no value the same user cannot read in that document's own pane**
  (owner's condition, 2026-12-22): the same stored values, of the same attempt, read as
  the same role. Held by a test for both tenant roles.
- **Known limits.**
  - A plan is run in the API's memory, over the stored values of the fields it names for
    every ready document of the tenant. Right for today's volume. **Moving it into the
    statement is an item for the scale review** (owner, 2026-12-22).
  - **The plan's values are the model's reading of the question**: a wrong year or amount
    in a plan is shown above the rows, in the code's words, and not caught.
  - "The past 30 days" was planned from 30 days back in 5 answers of 8 and from 31 in 3
    (the measurement of 2026-12-22): a day either way at the far end.
  - The request without the list tool (asked once more after a refused plan) states no
    date, as before.
  - A model can still plan a list for a question no field covers (Claude Sonnet 4.6 did
    once of two in the measurement; the model in use never, in 20). Code cannot tell: the
    answer's own line names the fields that were used.
  - A follow-up about "those" carries at most 20 of a list's documents into the next
    question.
  - A document with a built-in form and general forms is covered in its built-in form
    only. Text is compared for equality only: no "contains".
  - How many documents the field list says have a field does not ask whether each value
    reads as its kind.

**Ask: what an answer draws on and how it is shown (owner, 2026-12-20; no migration)**

- **The index is asked for 100 hits, and once more for 300** when hits were dropped, the
  first answer was full and fewer than 12 passages are left. An earlier attempt's vectors
  are kept, and a document that is not ready is indexed too: both are dropped when a hit
  is checked against its `chunks` row, and on 2026-12-20 they were 15 to 23 of the nearest
  24. **A stopgap**: removing an earlier attempt's vectors is proposed apart.
- **The hits of one page of a document are one passage** (their overlap written once, at
  most three chunks), **and a document gives at most two passages**, of at most 12.
- **Every answer says what it drew on**, for every user: how many of the tenant's ready
  documents the model was sent anything of, and how many ready documents there were.
  With more than 50 ready documents only the documents the search returned are in play,
  so a list, a count or a filter is answered from those alone: the line is how a reader
  sees that. No answer comes from the extracted fields by code yet.
- **A citation says when its document was received.** Two documents of one file name
  keep their own links; where the day does not tell them apart, the time is added.
- **An answer's two-asterisk bold is shown as bold**, as elements made from text. An
  answer is never read as HTML; no other mark is read.
- **The timing line names the rest of the total**, "storage and records": the API's
  requests for storage credentials, the earlier turns read, the answer's record written
  and its database statements. The log line times the first three apart.
- A request's stored answers are read together on one S3 client; the write has other
  credentials and its own.
- **Stored with an answer** (the tenant's bucket): each citation's received time, the
  two numbers it drew on, and each passage's chunk numbers. An answer stored before
  this has neither, and is shown without them.
- **The answer's instructions are one of two fixed texts, chosen in code** (owner,
  2026-12-21; measured on made-up data on 2026-12-20). Both say to answer in plain text
  with no markdown. The second also says that the data holds only the documents a search
  found, and that a list, a count or a total covers those documents only; it is sent
  when the documents in play are fewer than the tenant's ready documents. Nothing of a
  question, a document or a tenant's wording is in either text.
- **A follow-up question carries the documents the earlier answers cited** (owner,
  2026-12-21). The documents the last three answers cited join the documents in play, the
  latest turn's first, at most 20, and stand first in the data: each as it is now, only if
  it is `ready`, with its values and signers. Never its earlier passages: only the search's
  own hits are checked against the `chunks` rows.
- **A label the answer names is replaced by code** (owner, 2026-12-21): a whole word that is
  exactly a label of a document of the request becomes that document's file name, with when
  it was received where two share a name; a label that also stands elsewhere in the request
  as other text is left alone. The answer is stored as shown, and beside it as the model
  gave it with which document each label was, so that the next question is shown it with
  the labels of its own data. **No file name reaches the model.**

**Stale vectors (owner, 2026-12-21; built 2026-12-22)**

- **An earlier attempt's vectors are removed once a later attempt is the document's
  content**, by the sweeper and by nothing else. They were already ignored by search (a
  hit counts only at the document's content attempt); they filled the index's nearest
  hits.
- **One kind of storage session removes vectors, `vector_cleanup`**: `DeleteVectors` on
  the tenant's one index and the key use it needs, and nothing else. The sweeper's role
  may ask for it, and the isolation runner's in development stacks, **for the two
  isolation test tenants only**: the storage service refuses the runner every access
  for any other tenant (owner, 2026-12-22). S3 Vectors has no
  permission narrower than an index, so which vectors go is held in code.
- **The keys come from the `chunks` table, never from a listing**: the rows of `ready`
  documents whose attempt is before the document's content attempt, with no removal
  recorded. **A content attempt's vectors are never chosen.**
- **Counting comes first.** Stack config `staleVectorRemoval` is `count` unless the
  owner sets `remove`: in `count` a run logs the count for each tenant and removes
  nothing. At most 2,000 vectors are removed a run, an attempt whole or not at all.
- **Each removal is recorded with counts and IDs only** (`vector_removals`, section 7).
  The `chunks` rows stay. A removal that fails is tried again at the next sweep.
- **Not reached:** a vector with no `chunks` row. Finding one needs a listing, which no
  session may make.

**The authenticator entry's name: the third way (owner, 2026-12-20; the replica checks
built, nothing deployed)**

- **The tenant pool goes on requiring MFA.** A new tenant user's first sign-in is to be
  made on a screen of the portal's own, through Cognito's API: the temporary password,
  the new password, then the `MFA_SETUP` challenge, where the portal asks for the secret
  with the challenge's session and draws its own QR code ("Assay Insights: <email>").
  Later sign-ins stay on Cognito's page. The platform pool is unchanged.
- **A second app client of the tenant pool, used for set-up only**: the plain password
  flow and nothing else, with user-existence errors prevented. The portal's own client
  keeps refusing every programmatic sign-in, and the API accepts no token of the set-up
  client.
- **Built so far: the rehearsal on the replica pool** (`tests/isolation/cognito_clients.py`,
  `setup_client_rehearsal`), run by every isolation run and, with one more check that
  waits out a session, by `scripts/run_isolation.py --replica-only`.
- **Built on 2026-12-21, on the owner's go of that day** (the replica run passed, 52 of
  52):
  - The tenant pool's set-up client: the password flow alone, no OAuth flow and no
    callback (managed login cannot use it), no secret, existence errors prevented, a
    challenge session of 15 minutes, tokens of the least lifetime Cognito allows.
  - **The set-up page** (`/setup` on the tenant portal): email and password, a new
    password where Cognito asks for one, the QR code, the first code. **It stops when the
    code is verified.** It never answers the set-up challenge, so no token is issued, and
    it holds none. The user then signs in on Cognito's page with the password and a code.
  - It serves a new user, a user who chose a password and stopped (the temporary password
    is refused by then), and a user whose app an admin reset. A user who has an app is
    told so and sent to sign in.
  - A challenge's session that has expired gets a fixed sentence and a restart. No
    message of Cognito's is shown.
  - **The tenant pool's invitation links to the set-up page** and says the app will list
    the entry as "Assay Insights" with the user's email. The platform pool's invitation
    is as it was (the sign-in host and a long ID). The Reset MFA dialog names the set-up
    link.
  - Setting up on the page writes no `mfa_enabled` audit row: the page has no token to
    report with. Cognito's own page still sets up a user who goes there.
  - The isolation run checks the deployed set-up client (its flows, session, tokens and
    attributes; every other programmatic sign-in refused; the pool has those two clients
    and no other), and rehearses a set-up after an admin's reset on the replica.

**Contract Analysis: findings among one applicant's documents (owner, 2026-12-25; migration
`0033`; `proposals/contract-analysis.md` is the design and says what is built)**

- **What it is.** A page of its own in the tenant portal, and a button in a document's
  pane. A person chooses documents of one applicant and one of the tenant's allowed
  models; the platform returns a commentary on where the documents disagree or raise a
  concern. Tenant admins and users run analyses and read their own tenant's results.
- **Findings only.** A finding says what the documents state and where. It never says
  approve, decline, fraud or forged, never recommends anything about the loan and never
  scores the applicant. A fixed sentence on the page says so, and a finding whose words
  use a term of the fixed list is not shown.
- **Every finding is grounded**: a document, a page and quoted words, checked in code with
  the rule an extracted value's quote is checked with (`assay_schemas.quotes`). A finding
  whose quote is not on its page is not shown.
- **Code first.** Values that disagree across the documents and pay arithmetic are found
  in code from the stored, grounded values. A model adds what code cannot see, through one
  tool with fixed finding codes, and code judges every finding it gave.
- **One findings record.** The database holds, for each finding, a fixed code for its
  kind, what it concerns, evidence as codes and numbers, and the check's version. The
  commentary's words and every value stay in the tenant's bucket only. A whole sensitive
  number is never shown: its last four.
- **A fourth designation of models for each tenant**: the models allowed for Contract
  Analysis, one or more, with one default, set by a tenant admin from the active catalog
  models the API may call. A model a tenant allows cannot be retired. Until an admin
  chooses, the stack's default analysis model alone is allowed.
- **No master role sees a file, a commentary or a finding**: calls, tokens and cost under
  a job of its own on Billing, and audit rows of counts.
- **A document's words are data, never instructions**, and no file name goes to a model.
  No face is found, stored or compared: an identity document is read as text only.
- **Each analysis has a usage row** (job `analysis`) **and a cost reservation** before its
  call (`analysisCostCap`). Cost and model lines show to tenant admins only.
- **Built so far (Head 23): stored, ready documents.** Uploaded, temporary files are
  designed and not built: a cases bucket for each tenant as section 8b of the analysis API
  amendment has it, nothing read before a clean scan verdict, the files deleted once read.
- **Since Head 28 (owner, 2026-12-26; migration `0035`; the check's version is 2):**
  - **An audit trail's checks, in code**, for a chosen document that has an audit-trail
    part, from the signer and signing-event rows stored today: two signers the trail names
    differently share an email address; no signer has the name of an applicant the loan
    application names, or the signer who has it has another email address than the
    application gives; and two stored times no trail could have so (the document recorded
    as completed before a signer signed; a signer signing before the document was first
    sent to that signer). **One IP address for every signer is not a finding**, and no IP
    address is read. The order a trail lists its rows in is not stored, so it is not judged.
  - **The check digits of a machine-readable zone**, where an identity document's stored
    text holds one (ICAO 9303's forms), worked out again in code. A finding on a page read
    by OCR says that one misread character gives the same result.
  - **A fixed finding code for text addressed to the reader** (`text_addressed_to_reader`):
    the model reports the page and quotes the text; code checks the quote on its page and
    shows the finding under a fixed sentence of its own. No word of the model's statement
    is shown for it.
  - **Taken off with Head 32 (owner, 2026-12-27), because it keeps a file as a document:**
    tenant admins could add files on the page. They went through the ordinary upload's own
    requests and no other, and **were kept as documents**. Files reach an analysis through
    the Upload page until temporary packages are built.
  - **Open:** also cut a number whose last four match a masked stored field of the chosen
    documents.
- **The upload path for temporary files is built in slices** (owner, 2026-12-26): way A
  first (the model alone reads uploaded files). **The plan
  (`proposals/contract-analysis-upload-path.md`) is accepted as a design and stays on
  file; none of it is built until the owner says so** (owner, 2026-12-26, night). Until
  then "Add files" through the ordinary upload is how files reach an analysis.
  **A commentary is kept thirteen months**, as the spec's findings, **in a
  prefix of its own in the tenant's cases bucket**, deleted by the retention job with a
  lifecycle rule behind it; uploaded files keep a one-day rule on their own prefix.
  Commentaries already in the archive bucket stay as they are.
- **To settle before any real tenant uses Contract Analysis** (owner, 2026-12-26): a
  commentary cannot be deleted at thirteen months while it lives in the archive bucket
  (no role deletes a version there, and it has no lifecycle rule); and a file added on
  the page is kept as a document.
- **With no finding the page says what that does not mean** (owner, 2026-12-27; Head 31):
  "No conflict or concern was found among these documents. That is what this analysis
  found, not everything that could be found." The sentence for the checks in code alone
  ends the same way.
- **The document picker opens on the last 12 months** (owner, 2026-12-27; Head 31), newest
  first, 50 a page. **Open, not approved:** a search by file name, which needs a route of
  its own (the words must not travel in a URL, which the edge logs).
- **An overview written by code stands above the findings** (owner, 2026-12-27; Head 32):
  what the group of documents holds, and for each thing code compares across the documents
  (the applicant's name, the employer, the date of birth, the stated income against a pay
  stub's pay, the audit trail's signer against the applicant), which documents gave a value
  and one of three words: agree, differ, not compared. It says "differ" only where code
  made the finding, and "agree" only where the check's own comparison found no difference.
  It holds fixed codes and document numbers and is stored with the commentary. **It is
  never called a summary.** Tenant admins see the model of each earlier analysis.
- **The third-party gate is unchanged**: made-up documents and the owner's own only.

**Draft packages and the Envelope summary (owner, 2026-12-27; the designs are
`proposals/draft-packages-and-contract-analysis.md` and `proposals/envelope-summary.md`,
written as the work goes)**

- **Both features are used before signing.** What they read is a draft or unsigned copy of
  a loan package: one group of files that belong together (a loan application and
  supporting documents; commonly the application, a pay stub as a PDF or a photo, and a
  photo ID front and back). A package is often checked several times as it is corrected.
  The signed document arrives later through regular ingestion.
- **Nothing uploaded for either feature is ever kept as a document**: not in the archive
  bucket, not in Ingestion history, not in Ask. A package's files are temporary.
- **The same engine will later serve a real-time API**: the portal and that API share it.
- **Two outputs, never mixed.**
  - **Contract Analysis is internal**: for risk, compliance and underwriting. It says where
    a package disagrees, raises a concern or is incomplete. No signer ever sees it.
  - **The Envelope summary is external**: what a signer is shown before signing, what the
    envelope says in plain words. It states what the envelope says and gives no advice. A
    tenant admin can see it, and what the admin sees is exactly what a signer would be
    given, not a version of it.
  - The two never share text. No finding appears in a summary. Each has its own page, its
    own model designation, its own wording rules and its own record. Tests hold the
    separation.
  - **"Summary" means the Envelope summary and nothing else**, in the portal and the
    records.
  - **For now a summary is made and shown to a tenant admin only. Nothing delivers one to
    a signer until its wording has had a legal review. No delivery is built.**
- **Retention is set by the tenant admin on Settings**, inside limits the database holds
  for every role:

  | What | Default | Limits |
  | --- | --- | --- |
  | Commentary on drafts | 13 months | 1 day to 13 months |
  | The Envelope summary | 13 months | 1 day to 13 months |
  | Photo IDs | 1 day | Deleted once read, up to 30 days |
  | A package's other uploaded files | The photo ID period | The photo ID period |

  Before a shorter period is saved, the page says what it will remove. A change writes an
  audit row. Deletion is proved as the upload path's plan has it.
- **A photo of an ID** is kept for the tenant's period and no longer. No face is located,
  cropped, measured or compared. **No image goes to a Claude model: text only.** Specimens
  only, in tests and measurements.
- **Nothing reads an uploaded file before its scan verdict is clean.**
- **What stands as everywhere:** the third-party gate, the AI-services and
  invocation-logging checks, no file name to a model, no document content in a log, a
  document's words as data and never instructions, made-up documents and specimens only in
  tests and measurements.
- **The order of work:** the Contract Analysis page without "Add files", with the overview
  (Head 32); the Envelope summary on stored documents; a group checked against one of the
  tenant's envelope types; temporary packages (the upload path's plan, with files kept for
  the tenant's period, JPEG and PNG beside PDF, each file's kind chosen by the person and
  checked by code where it can be, and values extracted from uploaded files); the name
  across a package, with the PDF417 barcode on the back of a driver's license decoded in
  the sandbox; then both pages take a package in place of stored documents.

**Temporary packages, slice 1: each tenant's cases bucket (Head 35, 2026-12-27;
`proposals/contract-analysis-upload-path.md`, part 4, as changed by
`proposals/draft-packages-and-contract-analysis.md`, part 5)**

- Each business tenant has a second bucket, `<prefix>-c-<8 hex>` (the same 8 hex digits as
  its bucket): what is uploaded for a draft package and what is made from it. Block Public
  Access; SSE-KMS with the tenant's key and Bucket Keys; **no versioning and no Object
  Lock**; a second GuardDuty malware protection plan, on `uploads/` only; CORS for a PUT
  from the tenant portal.
- Its layout: `uploads/{package_id}/{file_id}`, `text/`, `commentary/`, `summary/`. No key
  holds a file name.
- **Lifecycle rules exist on cases buckets only, as a backstop at each rule's longest
  limit** (31, 31, 400 and 400 days). A tenant's own period is kept by the jobs that delete
  on time and record each removal; a rule is never the proof.
- **No role may set a lifecycle rule on a tenant's archive bucket.** The provisioning
  role's one lifecycle statement names `<prefix>-c-*`.
- Its bucket policy admits the tenant role tagged for that tenant, the scan role (read and
  tag under `uploads/`) and the provisioning role (settings, never an object). The
  break-glass role is not admitted.
- The tenant role's sessions carry a fourth tag, `cases_bucket`; the trust policy admits it
  only when it names a cases bucket; the role's template names the cases bucket by that
  tag. **In slice 1 no access kind exists for it: every session is refused everything
  there**, which `tests/isolation` shows for each kind.
- No database column: the bucket's name is derived from the tenant's ID.
- Known limits: the bucket's settings can be read only by the provisioning role, so its
  probe is what shows them and what shows that the bucket exists; scan results for a cases
  bucket are routed nowhere until slice 2; each tenant uses two of the account's protected
  buckets (1,000 a Region by default).

**Temporary packages, slice 2: packages, verdicts, removal and its proof (Head 36,
2026-12-27; migration `0037`; `proposals/draft-packages-and-contract-analysis.md`, part 5)**

- **A package is a draft loan package's files, uploaded to be analysed or summarised
  before signing. Nothing of it is ever a document**: no `documents`, `batches` or
  `batch_files` row, nothing in the archive bucket, in Ingestion history or in Ask.
- Tables `packages` and `package_files`, under forced row-level security. A file is an
  opaque ID, a kind, a media type, a size and a SHA-256. **No file name is stored or
  sent.** Its key is `uploads/{package_id}/{file_id}` in the tenant's cases bucket, which
  the database holds to that form.
- **Made in one request, with all its files** (`POST /packages`, tenant admins): 1 to 12
  files. Kinds: `envelope` (a PDF; one at most), `application`, `paystub`, `id_front`,
  `id_back`, `other` (each a PDF, a JPEG or a PNG). A PDF at most 100 MB, an image 10 MB.
  One presigned PUT a file, signed for its size, type and SHA-256, good for 15 minutes.
- **Nothing reads an uploaded file before its scan verdict is clean, and in this slice
  nothing reads one at all.** A package is `ready` when every file scanned clean.
- **Verdicts are recorded by a function of its own, with a role of its own**, invoked for
  scan results about cases buckets only. A threat, or a file that could not be scanned,
  refuses the whole package and removes every file of it at once. A threat writes a
  `security` audit row and sends a security notice. No quarantine copy is kept.
- **Removal is final and is proved.** A file's `removed_at` is when S3 accepted the
  removal. A package's `emptied_at` is when its prefix was listed and seen empty, **and is
  recorded only once its upload links have ended**; the database refuses it earlier.
- **Two kinds of storage session, each bound to one package**: `case_upload` (put under the
  package's prefix; the API) and `case_remove` (delete there, and list exactly that prefix;
  the cases function and the sweeper). Neither reads an object or reaches the archive
  bucket. **These are the first sessions that delete an object for good and the first that
  list**, in cases buckets only.
- **The file period**: `tenants.package_file_retention_days`, 1 by default, 0 to 30, held
  by the database for every role, set by a tenant admin on Settings. 0 means removed once
  read (by the clock, a day). A package's files are kept for the shorter of the period it
  was made under and the tenant's period of today. Before a shorter period is saved the
  page says how many files it removes; a change writes `retention_changed`.
- The sweeper, every five minutes: a package with no verdict after 30 minutes is refused;
  a live package whose period is over is expired; every ended package's files are removed,
  and the removal proved once its links have ended. A withdrawn package's files are gone
  within about five minutes.
- Audit: `package_created`, `package_withdrawn`, `package_files_removed` (category
  `document`), `package_threat_found` (category `security`). IDs, counts and fixed codes.
- No master route, no master view and no worker role has anything of a package.
- Known limits: a file's first bytes are not checked against its media type until a later
  slice reads files in the sandbox; "removed once read" is a day by the clock until then;
  the storage service does not look a package up, so a caller names the package and can
  reach only its own tenant's cases bucket; an object under a prefix no package has is
  removed only by the bucket's 31-day rule (only the isolation runner can make one).

**Two rules of draft packages (owner, 2026-12-28)**

- Code may list one package's prefix in a cases bucket, to remove its files and see them
  gone. No other listing by the API or the pipeline, and none of an archive bucket.
- In Contract Analysis's overview a name or a date of birth that could not be read from one
  of the documents that carry it is "not compared", never "agree".

**A refused read counts only on an object that is there (owner, 2026-12-28; Head 62).** S3
answers a missing key with "no such key" to a caller that may list it, and with access denied for
the listing to one that may not; neither says anything about the read. So every isolation check
of a refused read is made on an object that exists, and fails on either of those answers. What
was read from a package is tried after the worker's probe has written it, in both test tenants.

**The Envelope summary: two sentences, two words, and what was left out (Head 61, 2026-12-28).**
Where a condition, a limit or a right stands in another sentence than its term, one statement
says both and quotes both; each quote is checked on its page and every number is in one of them.
Code does not catch a condition joined to another term. "Error" and "mistake" may stand only
where one of the statement's quotes has the same word. Each statement code leaves out is named to
the tenant admin by its page and a fixed reason, outside the signer's box, with nothing of what
it said. No summary is delivered to a signer (owner, restated 2026-12-28).

**The Envelope summary: a stored document again, numbers in the quote, and conditions (Head
60, 2026-12-28).** Where an entry below says that the page has no list of stored documents, or
that a number may stand in the sentence around a quote, this holds.

- A tenant admin makes a summary of a draft package or of a stored, ready document. The list of
  stored documents stands on that page only and is empty until a filter is applied.
  `POST /documents/search` (tenant admins) takes a part of the file name and a range in the
  request's body; no word of it and no file name goes to a log.
- A statement is shown only if every number and date it writes is in its own quoted words, and
  if it leaves out no condition, limit, end date or right that those words hold, as far as code
  can see by a fixed list.
- **A summary is not to be delivered to a signer at the measured rate, legal review or not**
  (owner, 2026-12-28): on made-up documents the wording was not tuned on, 93 of 100 conditions
  and rights were kept.

**A package's files removed once they have been read (Head 59, 2026-12-28). Where an entry
below says that a file period of 0 is a day, this holds.**

- **With a file period of 0**, a package's uploaded files are removed at the first sweep
  after its read is recorded, whether the read succeeded or failed: within about five
  minutes. The text and values read from them stay until the package ends, a day after it
  was made or when it is withdrawn, and the package can be used until then. Files that were
  never read go when the package ends.
- With a period of 1 to 30 days the files and the text go together, when it is over.
- The shorter of the package's own period and the tenant's of today decides. The removal is
  audited (`package_files_removed`, reason `read`) and proved as every other: seen gone only
  from an empty listing after the upload links have ended.
- Settings says when the files go and when the text goes.

**Tenant users' packages, a read started with the last verdict, and the barcode's dates
(Heads 56 to 58, 2026-12-28). Where an entry below says otherwise, this holds.**

- **Tenant users make draft packages and run Contract Analysis on them.** A tenant user
  reaches only the packages they made and the analyses of those; another person's package,
  and an analysis of one, answer 404. A tenant admin reaches all of the tenant's. The API
  enforces it on every route. No model or cost is shown to a tenant user. The Envelope
  summary and Settings are for tenant admins.
- **The verdict that makes a package ready queues its read**; the sweeper queues whatever is
  still due. A job for a package whose read is under way starts nothing.
- **A license's barcode gives three values that code compares**: the name, the date of birth
  and the expiry date. Never its number, its address or its issuer.
- **For the legal review** (owner): the text of an ID, its whole number included, goes to the
  ingest model and to the Contract Analysis model, and its photograph to Textract. **No real
  ID is uploaded before that review.**
- Until Head 59 a file period of 0 kept a package's files for a day.

**The forms inside a draft envelope (Head 54, 2026-12-28)**

- When a package is read, its envelope is split into forms and each form is read, by the
  document pipeline's own steps. With no usable ingest model or no room under the cost cap
  the envelope is stored without them, and the read stands.
- An analysis of a package may name one of the tenant's envelope types. It is held against
  the forms inside the envelope only, never against a file added beside it.

**A ready package is read for real in every isolation run (Head 53, 2026-12-28)**

- The worker's probe is given the grant of a ready fixture package: it must read that
  package's file, write and read its one text object and record its read, and must be refused
  another ready package of the same tenant. The session that reads a package's text back is
  then tried on what the worker wrote. The fixture packages are withdrawn afterwards.

**The isolation checks on a draft package's rows (Head 52, 2026-12-28)**

- Each test tenant holds one row, written once, in each of the six tables of a draft package
  and of the Envelope summary; the isolation run shows that no tenant sees, changes, writes
  or uses another's.

**The table goes (Head 51, 2026-12-28; the portal only)**

- Neither Contract Analysis nor Envelope summary lists stored documents. Both take a draft
  package.
- Contract Analysis opened from a stored document's pane is about that one document, for
  tenant admins and users.

**Both pages take a draft package (Head 50, 2026-12-28; no migration)**

- Contract Analysis and Envelope summary each begin with a "Draft package" block, for tenant
  admins: files are added, each is said to be something, and a package whose files have been
  read is chosen. No file name is sent.
- The block says that nothing added there is kept as a document.
- Settings has the commentary's period beside the summary's and the files', and each says how
  many a shorter period removes before it is saved.
- A package's state says whether its files were read (`read`, `failed` or nothing).

**How long a draft's commentary and Envelope summary are kept (Head 49, 2026-12-28; migration
`0044`)**

- Each has the tenant's own period, set by its admin: 396 days unless fewer, never under 1.
  The database holds both limits for every role.
- The sweeper removes what is past its period from the tenant's cases bucket and **records a
  removal only when the object is seen gone**. The rows with counts and codes stay.
- A removed one answers with its counts, `removed_at` and no word.
- A stored document's commentary is in the archive bucket and is never removed.

**The Envelope summary of a draft package (Head 48, 2026-12-28; migration `0043`)**

- `POST /summaries` takes a ready, read draft package in place of a stored document: exactly
  one of the two. Tenant admins only. It reads the package's envelope files and nothing else
  of the package.
- **A package's summary is kept, word for word as it was answered**, in the tenant's cases
  bucket (`summary/{package}/{summary}.json`), and is served back whole or not at all. A
  stored document's summary is kept nowhere, as before.
- A summary that could not be stored is not shown.
- Nothing of Contract Analysis is in a summary or its record.

**Contract Analysis on a draft package (Head 47, 2026-12-28; migration `0042`)**

- `POST /analyses` takes a ready, read draft package in place of stored documents: exactly
  one of the two. Tenant admins only, for a package and for what was made of one.
- The same engine, limits, models and third-party gate. Each file is one document, by its
  kind in fixed words. No envelope type with a package.
- **A draft's commentary is in the tenant's cases bucket and never in the archive bucket**,
  and the database holds it.
- A place whose words are a barcode's says so.

**The API's sessions for a draft package (Head 46, 2026-12-28; migration `0041`)**

- Three storage sessions, each bound to one package: what was read from it
  (`case_text_read`, read only, only while the package is `ready`), its commentaries
  (`case_commentary`) and its Envelope summaries (`case_summary`).
- **A commentary's session reaches no summary, and a summary's no commentary.** None reaches
  an uploaded file, the archive bucket or another package; none removes or lists.
- The storage service asks the database whether the package is ready
  (`pipeline.package_is_ready`), never the caller.
- Keys in the tenant's cases bucket: `commentary/{package}/{analysis}.json` and
  `summary/{package}/{summary}.json`.

**A draft package as documents, and the name across it (Head 45, 2026-12-28)**

- Contract Analysis reads every file of a package as one document each; the Envelope
  summary reads its envelope files and nothing else. **The two share the reading of the
  package's text object and no text.**
- A file has no name: its kind in fixed words stands where a file name would. Never sent to
  a model.
- **The name in the barcode on the back of a license joins the names that must be the
  applicant's** (the application, the pay stub, the front of the ID). A finding says "the
  barcode on page N". Nothing else of the barcode is compared, and a name the card says was
  cut short is not.
- The text object is checked, not trusted: a wrong shape refuses it by a fixed code.
- **No route analyses or summarises a package yet.**

**Temporary packages, slice 3, part 2d: what starts a ready package's read (Head 44,
2026-12-27)**

- **The sweeper starts a read, and nothing else does.** Every five minutes, for each
  active tenant with a ready package: a ready package with no record of a read and no live
  grant gets one job on the ingest queue (the tenant's ID and the package's ID). A read
  started three times and never recorded is given up (`failed`, `read_failed`).
- The starter starts one execution of **a state machine of its own**
  (`<prefix>-pipeline-packages`), named after the package and the try. **The state machine
  that ingests a document is not changed.**
- Its claim step makes the package's grant and hands the task the grant's token and the
  list of the package's files: IDs, kinds, media types, sizes and SHA-256. **No key and no
  file name.** Its release step ends the grant, however the task ended.
- A document's attempt and a package's read share the tenant's worker slots.
- A suspended tenant's packages wait.
- Nothing that starts a read reads a file or asks for a storage session.
- `pipeline.tenants_with_ready_packages()` (migration `0040`) answers tenant IDs and reads
  `packages (tenant_id, status)` only.

**Temporary packages, slice 3, part 2c: values from the files that are forms (Head 43,
2026-12-27)**

- A package's file of kind `application`, `paystub` or `id_front` is read for its values
  as a loan application, a pay stub or an identity document. **The person's choice of kind
  decides the form: no model assigns a page.** The envelope, the back of an ID and a file
  of kind `other` are not read for values.
- The request, the checks and the grounding are the extract step's own. **Text only: what
  the text layer said, or what Textract read on a picture. No image goes to a Claude
  model.** The model is the tenant's selected ingest model.
- **The values are in the package's text object and in no database table.** A sensitive
  value is its last four characters there, and no quote is kept.
- Each call that returned has its `ai_usage` row (the package's ID, the step
  `package_extract`) before its reply is looked at. Textract's pages and the model's calls
  are reserved against one cost cap for the read.
- A tenant with no usable ingest model ends the read by name (`no_ingest_model`). A model
  that cannot be reached is the task's failure, and nothing is written.
- **Nothing starts this task for a package yet.**

**Temporary packages, slice 3, part 2b: the read of a ready package (Head 42, 2026-12-27)**

- The worker task, started for a package, is handed the package's ID, its grant's token and
  the list of its files by ID. It looks no file up, and no key or file name is handed over.
- **Nothing is read before its scan verdict is clean**: the reading session and the
  database binding are both for a `ready` package only, checked at every use.
- Each file must be the size and the SHA-256 it was registered with, and begin as its media
  type does, before anything opens it. One file is on the task's disk at a time.
- A PDF is read as a document's is. **A picture is one page: its own bytes go to Textract.
  No image goes to a Claude model.** The back of an ID, as a picture, is looked at for a
  PDF417 barcode in a sandbox child; the name, the dates and the issuer are kept, **not the
  card's number or the address**.
- The kind the person chose is checked where code can (three kinds, by the split step's
  titles), as a note. Nothing is refused for it.
- What was read is one object, `text/{package}.json`, in the tenant's cases bucket, and one
  `package_reads` row of counts. **The read writes nothing once its binding is gone.**
- The tenant's page limit and the cost cap per attempt each hold a package as a whole.
- **Nothing starts this task for a package yet.**

**Temporary packages: what was read from a package is removed with it (Head 41,
2026-12-27)**

- What is read from a package (its text and values) is one object,
  `text/{package}.json`, in the tenant's cases bucket. It is kept no longer than the
  package's uploaded files.
- A session of its own removes it (`case_text_remove`): delete on that one key, and a
  listing for exactly that key. The session that removes uploaded files (`case_remove`)
  is unchanged and does not reach it.
- **A package is recorded as emptied only when its uploaded files and what was read from
  them are both seen gone.**
- Known limit: a text object written after its package was emptied would wait for the
  bucket's 31-day rule; the read must not write once its binding is gone.

**Temporary packages, slice 3, part 2a: what the reading task may do in the database
(Head 40, 2026-12-27; migration `0039`)**

- The task that reads a package signs in as `app_worker` and is bound to its one package
  by its grant's token (`pipeline.bind_package_worker`). The binding is checked again on
  every use, **the package's state included**: once the package is no longer `ready`, or
  its grant is over, the session is bound to nothing and writes nothing.
- **A session is bound to a document or to a package, never to both.**
- Bound to a package, the task learns that tenant's selected ingest model and page limit
  (`pipeline.worker_model()`, `pipeline.worker_limits()`: each as it was for a document,
  with a second branch), and may write two things: a usage row for that package
  (`ai_usage.package_id`; the ingest job's, naming no document) and the record of its read
  (`package_reads`: `read` or `failed` with a fixed code, and seven counts in whole-number
  columns). It reads neither table. No embedding is made for a package.
- **The record of a read has no column that could hold a document's words.**
- Known limits: nothing binds a package yet (the read itself is the next part); Billing
  counts a package's calls under the ingest job; a read whose package ends while it reads
  cannot record its own failure, and the pipeline does.

**Temporary packages, slice 3, part 1: who may read a ready package (Head 39, 2026-12-27;
migration `0038`)**

- **Nothing reads an uploaded file before its scan verdict is clean, as a storage
  control.** The one session that reads a cases bucket (`case_read`) is issued only against
  a **package grant**, and a grant answers only while its package is `ready`: every file
  scanned clean, and not refused, withdrawn or expired.
- A grant (`package_grants`) is written by the pipeline just before the worker task that
  reads the package starts; it holds the SHA-256 of a random token. The task presents the
  token on its own route (`/resolve-worker`); the storage service takes the tenant from the
  grant's row (`pipeline.package_grant`), never from the caller.
- The session: read under `uploads/{package}/`, read and write `text/{package}.json`, the
  tenant's key. No removal, no listing, no other package, no archive bucket, no vector, no
  face collection. Issued to the worker task alone, and to nobody by name.
- A grant is one of the tenant's worker slots. `app_tenant` may end a grant and never
  extend one.
- **Nothing makes a grant yet**: the read itself (the worker given a package, each file
  opened in the sandbox, Textract for a photo, extraction by kind) is the next part.
- Known limits: the session is by the package's prefix, not by each file's key (twelve
  keys do not fit a session policy); a session already issued lasts its 15 minutes after a
  package stops being ready; not shown in AWS until something reads a package.

**The barcode on the back of a license (Head 38, 2026-12-27;
`proposals/draft-packages-and-contract-analysis.md`, part 7)**

- A PNG or a JPEG is read for one thing, a PDF417 barcode, in a sandbox child and nowhere
  else (`sandbox/jobs.py`, the page job `barcode`). The picture's bytes are wrapped in a
  one-page PDF written by hand (`sandbox/pictures.py`, which decodes nothing), PDFium draws
  it in greys, and `zxing-cpp` is asked for that one format. One record leaves the child: a
  text of at most 4,096 characters, or a fixed code (`not_a_picture`, `picture_not_read`,
  `picture_too_large`, `no_barcode`).
- **No image library is in any image.** The task's main process never loads the reader and
  never opens a picture.
- What the barcode says is read by plain code (`assay_schemas/aamva.py`): data like every
  extracted value. **Nothing says a card is genuine**, and no face is located, cropped,
  measured or compared.
- **The job has no caller yet.** The worker's reading of a ready package calls it for a
  file whose chosen kind is the back of a photo ID; the name it gives is then compared with
  the application's, the pay stub's and the ID front's, as a finding of code's.
- **Known limits:** HEIC, a PNG of 16 bits a sample and an interlaced PNG are not read; a
  picture over 12 MiB or 50 million pixels is refused; a real card has not been read.
- **uv refuses a release younger than 14 days** since this head (`exclude-newer` in the
  root `pyproject.toml`).

**Contract Analysis: a group checked against an envelope type (Head 34, 2026-12-27;
`proposals/draft-packages-and-contract-analysis.md`, part 3)**

- The person running an analysis (a tenant admin or user) may choose one of the tenant's
  active envelope types. A type that is not the tenant's own, or is retired, stops the
  analysis before anything is read or asked.
- **Code says, of the chosen documents, which of the type's forms are present and which
  required fields of its forms are filled**, and nothing else. A built-in form is present
  when a chosen document has a part of that fixed type; one of the tenant's own forms when
  a general form's stored title holds every word of the form's title or of one of its title
  hints. A required field is filled when a value was stored under a name or label that
  holds every word of its name (the pipeline's rule for a missing required field).
- Two words for a form (present, not found) and two for a field (filled, not filled). Only
  a form the type expects counts as missing; only required fields are listed.
- **By code alone: nothing of a tenant's type goes to a model**, and the model's request is
  what it is without a type. A title, a hint and a name are matched as whole words, never
  as a pattern.
- The result is a block of its own above the findings, never a finding. It is kept with the
  commentary in the tenant's bucket; no database row holds a title, a code or a name. The
  analysis's audit row has the type's ID, its version and two counts.
- Known limits: a tenant's form is told only by a stored form title; a required field is
  looked for among every value stored for the group; filled does not say a value is right.

**The Envelope summary on stored documents (Head 33, 2026-12-27; migration `0036`;
`proposals/envelope-summary.md` is the design as built)**

- **A tenant's third model designation**, job `summary`, as the analysis API spec has it: a
  master admin makes catalog models available for the job, a tenant admin selects one, a
  selected model cannot be retired, and there is no fallback. A catalog model with the job
  must also have the `query` job, so the API's role calls it with the permission it has.
- **Tenant admins only**, for every route: `POST /summaries`, `GET /summaries`,
  `GET /summaries/{id}`, `GET` and `PUT /settings/retention`,
  `GET /settings/retention/effect`. No master route.
- **One stored, ready document of the caller's own tenant a summary**, until temporary
  packages exist. One call to the tenant's selected summary model, with every page's text
  as data under labels: no file name, no ID, no tenant.
- **Code judges each statement and composes the summary.** A statement is shown only if the
  tool's class reads it; each place's quote is on its page (code sets the page when the
  quote is on exactly one other page of the document); it uses no word of advice, opinion
  or report and points at no page or label; every number it writes is in the page's own
  sentence around its quote; every name it writes is a word of a page it cites; and it was
  not already said. Each other statement is counted under a fixed reason and not shown.
- **The summary is the statements under code's own headings, in a fixed order of eight
  topics, and code's closing sentences.** A sensitive number is cut to its last four. The
  model writes no heading and no closing.
- **Never cut**: over 120 pages, over 240,000 bytes of text, over the model's ceiling or
  over `summaryCostCap` for one call is refused before any call.
- **A summary's words are kept nowhere**: they are in the answer to the request that made
  them. The database holds a record of counts and fixed codes (`envelope_summaries`). When
  the cases bucket exists, the words are kept there for the tenant's period.
- **The page shows exactly what a signer would be given** in one box, which holds the API's
  sections and closing sentences and nothing else; where each statement comes from, the
  counts and the cost stand outside it, each marked as not given to a signer. Nothing
  sends, shares or exports a summary.
- **The two engines share no code but plain helpers** (masking a sensitive number, reading a
  document's text, the quote check): the summary engine imports nothing of Contract
  Analysis, and tests hold that neither page shows the other's words.
- **Retention**: `tenants.summary_retention_days`, 396 (13 months) by default, 1 to 396 by
  a check on the table for every role. The page says how many summaries a shorter period
  reaches before it is saved; a change writes `retention_changed`. **Nothing is removed by
  the period yet**; the job arrives with the cases bucket.
- **Audit**: `envelope_summary_made` (category `document`; IDs, counts, the model's catalog
  name; never a statement), `retention_changed` (category `tenant`).
- **Known limits**: code checks that each statement is in the envelope, not that the
  summary is complete; two summaries of one envelope differ in wording; an earlier summary
  cannot be read again, only made again.
