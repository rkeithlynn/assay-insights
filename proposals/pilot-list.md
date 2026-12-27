# The pilot list

**A proposal. No code** (owner, 2026-12-27: "the next block of work while features wait on
live documents and the legal review"). It gathers every item the records file under pilot,
and says for each why a pilot needs it, its size, what it widens, and where it stands in
the order of building. Each widening is listed again, for decision, when its item is built.

**Sizes.** S: one small head, no migration. M: one head with a migration, a new permission
or a new screen. L: a design first, then several heads.

## 1. What a pilot is, for this list

One or two beta customers, near SOC 2 (the operating levels of 2026-11-28). So: real
people's documents, a stack that cannot be put to sleep or redeployed at will, and costs
that somebody else's uploads run up.

**Two things outside code gate the pilot before any item here matters:**

- **No third party's document goes to any model** until AWS has answered what the effective
  retention mode is for the embedding model and the model in use (the owner's rule of
  2026-12-06). The questions are not sent yet; that stays with the owner.
- **The legal review** (the consent statement, the wording of findings, how long a
  document's digest and a commentary are kept).

**One question decides the size of a third of this list: does the pilot run on the dev
stack, or on a new stack in another account?** A new stack needs every "in each new
account" item below, a first deploy that has never been done twice, and its own DNS names
and certificates. The list assumes a new stack and marks those items.

## 2. The items

### A. Cost: nothing runs up cost without a limit

The owner's rule of 2026-11-28: the designed safeguards are built before pilot.

| # | Item | Why a pilot needs it | Size | Widenings |
| --- | --- | --- | --- | --- |
| A1 | **A monthly AI budget for each tenant, with a hard stop.** The month's sum of recorded cost, checked before a worker slot is claimed and before a question or an analysis is sent. Over budget: the document waits on hold and is released when the tenant is under budget again; a question or an analysis is refused with a sentence. Set by a master admin | Today a tenant's uploads are bounded per document (3 dollars an attempt) and per page count, and by nothing per month. Two alarms alert; nothing stops | M | A column or table for the budget, written by `platform_writer`; a lookup of the month's sum for the claim step and the API: **the first read of `ai_usage` sums by pipeline code**; a new hold code; audit rows. The overshoot is bounded, not zero: attempts already running finish |
| A2 | **The tenant's own lower limit, and its view of budget used** (Settings) | A beta customer must be able to see and cap its own spend | S, with A1 | `app_tenant` UPDATE on its own limit; **the first read path to cost for a tenant admin** (a sum, own tenant) |
| A3 | **A limit on attempts for one document** ("Process again" refused past it) | "Process again" has no limit, and each press is billed | S | A setting; a refusal code |
| A4 | **A record written before each AI call**, which the usage row then names | A call whose task dies before it returns has no usage row today. With somebody else's money on the bill, "sent, outcome unknown, at its worst case" must be visible | M | A table or columns; INSERT for `app_worker` bound to its attempt, and for the API; one more insert a call |
| A5 | **How long each call took, shown on Billing** | Recorded since migrations `0030` and `0031`; shown nowhere for ingest | S | One more number a row for both master roles |
| A6 | **Limits named and not designed**: bytes uploaded for a tenant, PDF views for a user, an alarm on log volume | Each is a way to run up cost or to carry data out that nothing bounds | S to M each, after a short design | To be listed with the design |
| A7 | An AWS Budget alert on the account **that covers the AWS Marketplace line** (Claude Haiku 5.5 and Claude Sonnet 5.5 are billed there, not under Amazon Bedrock) | The account-level backstop | The owner's, in the foundation stack | None here |

### B. Data: delete it, and get it back

| # | Item | Why | Size | Widenings |
| --- | --- | --- | --- | --- |
| B1 | **A designed way to delete a tenant's data**: offboarding, a retention period, a deletion request. Originals, derived objects, noncurrent versions, vectors and rows together | Nothing can delete anything today: no role may delete an object version, there is no lifecycle rule, and `app_tenant` has no DELETE. A customer who leaves, or a person who asks, cannot be answered | L: a design, then slices | **The first deletions anywhere**: a delete-capable storage session, DELETE grants in the database, a lifecycle rule or a governed bypass of Object Lock. Each for decision |
| B2 | **Contract Analysis's two items** (owner, 2026-12-26): a commentary cannot be deleted at thirteen months while it lives in the archive bucket; a file added on the page is kept as a document | The same gap, for the one feature a pilot would use first | L: the upload path's four slices, accepted as a design | As the plan lists them (`contract-analysis-upload-path.md`) |
| B3 | **The recovery point decision, and a tested restore** of the database and of one tenant's bucket | A backup nobody has restored is not known to work | M: a decision, a written procedure, one exercise | None in the product. The exercise is billed (a second cluster for an hour or two): told first |

### C. Operating a stack that stays awake

| # | Item | Why | Size | Widenings |
| --- | --- | --- | --- | --- |
| C1 | **Deploy order: a migration is in before the code that needs it serves a request** (designed 2026-12-01: two phases of one deploy script, and a test that a migration is additive) | Today the new code rolls first and the migration follows, safe only because nothing is uploaded in between | M | None. It changes the working rule on where a migration runs |
| C2 | **Real email through SES**, with our own sender address | Cognito's built-in sender allows 50 messages a day and names itself | M | A verified domain identity and its DNS records; the account out of the SES sandbox (the owner's request); each pool's sender set to SES; a service-linked role Cognito creates |
| C3 | **Provisioned concurrency of 1 for the storage function** | The first storage call after a quiet spell takes about 3.5 seconds | S to M | A published version and an alias; about $5.48 a month |
| C4 | **The portal's idle timeout back to 30 minutes** | Dev is at 60 by the owner's choice | S: one line of stack config | None |
| C5 | **A separate, approval-gated break-glass role; and the rule, log and alarm exercised once** | The role is the owner's own administrator role today, and the alarm has never fired | The role: the owner's, in IAM Identity Center. The exercise: S | The exercise raises the alarm on purpose |
| C6 | **A written procedure for a Cognito signing-key rotation** (it needs a deploy) | An unannounced rotation would refuse every token until someone knows why | S: a document | None |
| C7 | **Create one tenant in dev** | Six of the seven S3 Vectors calls that adding a tenant makes have never gone through the endpoint's policy | The owner's, minutes | None |
| C8 | Security findings emailed (GuardDuty's malicious-file finding was not, on 2026-11-24) | A quarantine nobody hears of | The owner's, in the foundation stack | None here |
| C9 | **In each new account**: the Lambda concurrency quota before the first deploy, then the two reservations; the Bedrock quotas; access to the models in use | A new account allows 10 concurrent executions and cannot invoke the newer models | The owner's requests | None |

### D. Smaller product items

| # | Item | Why | Size | Widenings |
| --- | --- | --- | --- | --- |
| D1 | **A variant of the diagnostic file without values**, for sending to support | The file holds the pane's values; support should not need them | S | None: less than the admin already downloads |
| D2 | **Whether opening a document's details writes an audit row**, as opening its PDF does | The pane shows extracted personal values | A decision, then S | One more audit action |
| D3 | **Cut a number whose last four match a masked stored field** (left open on 2026-12-27) | A commentary could show whole a number the pane masks, if its shape is not one the mask knows | S | None |
| D4 | **A ceiling on a tenant's Contract Analysis models, set by a master admin** (left open) | A tenant admin can allow the costliest catalog model with no master-admin step | M | A table written by `platform_writer`; a master route and panel; the master sees which models a tenant may allow |
| D5 | **The set-up client gives no usable token** (left open): the pre-token trigger refuses every token asked for on it | Today a completed set-up sign-in by the API yields a 5-minute token that Cognito itself honours | S to M | The trigger must know the client's ID: a read permission on the pool's clients, or a second deploy step |
| D6 | **The tenant user role on Contract Analysis**, checked in a browser | Not tested yet | The owner's check | None |

### E. Waits on real documents, not on building

- Right-size the worker task, and measure the concurrency numbers again.
- How often `no_signing_event_read` fires on real trails.

## 3. The order I would build in

What I can build without waiting on anyone, in this order:

1. **One small head: C4, D3, D1, A3.** Each is small, certain and needs no design.
2. **A1 and A2: the monthly budget, its stop, and the tenant's view.** It is the owner's
   standing rule, the design exists, and it is the item a customer's uploads can hurt most
   without.
3. **A4 and A5: the record before each call, and durations on Billing.** After A1, because
   the budget should count a call that is sent and never returns.
4. **C1: the deploy order.** Before the first stack that cannot be put to sleep.
5. **B1's design**, as a proposal. Then B2's slices (the plan is accepted), then the rest
   of B1.
6. **B3: the restore exercise**, once B1 has said what must be restorable.
7. **C2, C3, C5's exercise, C6.**
8. **D4 and D5**, and A6 after its design.

In parallel, and the owner's: the AWS questions, the legal review, A7, C7, C8, C9, the
break-glass role, the decision on D2, and the answer to the question in part 1.

## 4. Questions for the owner

1. Does the pilot run on the dev stack or on a new one?
2. Is the monthly budget one number for a tenant, or one each for ingest, questions and
   Contract Analysis?
3. When a tenant is over budget, are questions and analyses refused as well as uploads
   held, or only uploads?
4. D2: an audit row for opening a document's details, yes or no?
5. Is anything here not needed for the pilot you have in mind, or missing from it?
