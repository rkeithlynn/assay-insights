# Proposal: prompt caching, large prompts and a bulk lane (2026-12-19)

**A proposal, kept so that its figures are not lost. Nothing of it is built, and nothing is
measured with a billed call.** The owner's decisions on it (2026-12-19):

| What | Decision |
| --- | --- |
| Prompt caching (section 1) | Not built and not measured |
| Batch inference (section 3) | Not built |
| The bulk lane (section 3) | Built when a preload is first wanted |
| The catalog's `batch` and `flex` fields (section 4) | Built in the head that adds Claude Opus 5.5 |

What was read for it, all on 2026-12-19 and all read-only: AWS's pages and its Price List,
Service Quotas, Bedrock's own listings, this stack's CloudWatch metrics, CloudTrail and the
worker's own log lines. Prices are US dollars for a million tokens, for the US inference
profiles. "Not stated" means AWS's pages do not say.

## 0. What AWS offers for each catalog model

| Model | In, out | Batch | Flex, Priority | Cached read | 5-minute write | Least a cached part may be | Long-prompt rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Haiku 4.5 | 1.10, 5.50 | Yes: 0.55, 2.75 | No | 0.11 | 1.375 | 4,096 tokens | None |
| Claude Sonnet 4.6 | 3.30, 16.50 | Yes: 1.65, 8.25 | No | 0.33 | 4.125 | 1,024 tokens | None |
| Claude Opus 4.6 | 5.50, 27.50 | Yes: 2.75, 13.75 | No | 0.55 | 6.875 | 4,096 tokens | None |
| Claude Haiku 5.5 | 0.11, 0.55 | No | No | 0.011 | 0.1375 | 512 tokens | Over 100,000 tokens: 0.55, 2.75 |
| Claude Sonnet 5.5 | 2.20, 11.00 | No | No | 0.11 | 2.75 | 512 tokens | None |
| Claude Opus 5.5 (not in the catalog) | 4.40, 22.00 | No | No | 0.22 | 5.50 | 512 tokens | None |

- A one-hour cache write costs double the input price on every model. Each model takes four
  cache points.
- **Flex and Priority are offered for no Claude model in the catalog.** AWS: "A Flex request
  to an unsupported model fails with a ValidationException instead of silently running on
  Standard."
- **Batch is offered only for the three 4.x models. Claude Haiku 4.5 at the batch price is
  five times Claude Haiku 5.5 on demand.** So batch would raise the cost of ingest as it is
  run today, not lower it.
- AWS: "Prompt caching is only supported for on-demand inference endpoints. It is not
  supported with the batch inference API."
- The catalog's prices for the five models match the Price List. The catalog holds no
  cache price and nothing about batch or Flex.

## 1. Prompt caching

**No model call uses it today.** `model.request` is the one place a worker request is
built, and it sets no cache point; the API's question request sets none either.

### 1.1 What a document's calls look like

- **A document gets 3 to 5 model calls**: at most one to place its pages (only for pages no
  rule placed), one for each audit-trail part, one for each form, and one more where a
  reply was not usable. Measured: 459 calls for 137 processings on Claude Haiku 5.5, 3.35
  each (section 5).
- **They fall within about 5 to 20 seconds**, two at a time, inside one task. Embedding
  calls follow, one for each passage; the embedding model has no caching.
- **Each kind of call has its own tool and its own instructions**, and a cached part
  begins with the tools: AWS, "Cache checkpoints are processed in this order: `tools` →
  `system` → `messages`". So six kinds of call are six different cached parts. **Within one
  document nothing repeats**, unless it has two forms of one type or a form long enough to
  be read in windows.
- **The fixed part of a call** (instructions and tool, read from the code): 3.2 to 4.1 KB,
  about 900 to 1,150 tokens, before what Bedrock adds for a tool (not measured apart). Over
  Claude Haiku 5.5's least of 512 tokens; under Claude Haiku 4.5's 4,096, so nothing could
  be cached on that model at all.

### 1.2 Option 1: cache the platform's instructions, the tools and a tenant's definitions

The request would be ordered tools, then the platform's instructions (a cache point), then
the tenant's document-type definitions as data (a second cache point), then the document.

| Case, on Claude Haiku 5.5 | Per envelope |
| --- | --- |
| A steady batch, where each kind of call was made in the last five minutes | **Saves about $0.0006**: about 6,500 fixed tokens read at a tenth of the price |
| One document by itself | **Costs about $0.0002 more**: every fixed part is written at 25% over the price, and nothing reads it |
| Break-even | One read for every 3.6 writes |

- Against a measured model cost of $0.0025 an envelope (section 5), the steady-batch saving
  is about a quarter.
- A tenant's definitions (planned at up to 8,000 characters, about 2,200 tokens) would
  save up to $0.0002 a call more, in a batch.
- On Claude Sonnet 5.5 the same fixed part read from the cache would save about $0.014 an
  envelope: its price is twenty times higher and its cached read a twentieth.
- **These are estimates from prompt sizes and prices, not measurements.**
- Things that lower the saving: two calls sent at once on the same fixed part both write
  it; a call served in another Region writes it again (AWS: "Requests that are served by a
  different server, such as one in another Region ... write a new entry instead of reading
  one"); AWS: "Support for prompt caching doesn't guarantee a cache hit for any request."

### 1.3 Option 2: also cache the document between the calls made on it

**It would cost more than today, about $0.0003 an envelope, and save almost nothing.**

- Today a page's whole text goes to a model once (to the step that reads its form or its
  audit trail), and its first 1,500 characters once more (to the step that places pages,
  only for pages no rule placed). The calls of a document carry different parts of it,
  after different tools.
- So there is nothing to read back but a repeated call (2 of 120 in the batches of
  2026-12-05) and the one page two windows of a long form share. Every call would pay 25%
  more for its text, and almost none would be read.
- Rebuilding the steps so that every call begins with the same tools and the whole
  document would cost more still: five calls would be one write and four reads, 1.65 times
  the document, against about 1.2 times today.
- **Where it could pay:** where several questions are asked of the same whole text within
  minutes. The analysis API's summary and its field calls on one envelope, or follow-up
  questions in one Ask conversation.
- **It puts document content into AWS's cache for at least five minutes**, in the Region
  that served the call. That is the owner's decision, and it waits for AWS's answer on
  retention (1.5).

### 1.4 Could a cached part be read across tenants?

- AWS: "Your cache is specific to your account", and "within the same account and Region,
  cache entries might be shared across requests". A read needs a part that is the same to
  the byte. Nothing narrower is stated: not by role, by endpoint or by tenant.
- **The platform's instructions and tools are the same for every tenant and hold no tenant
  content.** They would be shared between tenants by design, and nothing of a tenant is in
  them.
- **A tenant's definitions** would be read by another tenant's call only if the two
  tenants' definitions were the same to the byte. No content can leak that way: a cached
  read returns nothing, it only costs less. What it could show is that fact itself, to a
  tenant admin who sees what a call cost. AWS's own advice closes it: a value of the
  tenant's own at the start of its cached part (about 16 tokens). It must be a keyed value,
  never the tenant's ID: no request names a tenant.
- **A document** (option 2) would be read back only by a call with the same text after the
  same tenant's part: the same tenant's own.

### 1.5 What it would take

- **The catalog and the Billing page cannot price cached tokens today.** `ai_models` has no
  cache price, and `ai_usage` no count of cached tokens. Bedrock's `inputTokens` leaves the
  cached tokens out (AWS: "total input tokens = inputTokens + cacheReadInputTokens +
  cacheWriteInputTokens"), so a cached call's cost would be recorded too low until both
  are added.
- A migration: cache prices for each model (and their long-prompt rates for Claude Haiku
  5.5), two token counts on `ai_usage`, the worker's model lookup (dropped and made again
  with the usage policy, as migrations `0022` and `0028` did), the usage totals view and
  the Billing page.
- The cost cap's reservation would have to assume the write price, or a call could be
  billed more than was reserved for it.
- The per-model spend alarms read `InputTokenCount`, which leaves cached tokens out: they
  would need `CacheReadInputTokenCount` and `CacheWriteInputTokenCount` as well.
- **The long-prompt threshold is not helped by caching**: on Anthropic's own page, cached
  tokens count towards it. AWS's pages do not say. The worker's ceiling counts the whole
  request in bytes, so it holds either way.
- **Retention: not stated.** No AWS page says whether a cache entry is storage under the
  account's `none` mode. A question for AWS, beside the six that wait.
- **Measuring it is a billed call**: about 200 calls on made-up files on Claude Haiku 5.5,
  about $0.20, to see whether each step's fixed part clears 512 tokens, how often two
  calls in flight both write, and whether reads survive being served in `us-west-2`. Not
  run.

## 2. Large prompts

- **The largest input on one call so far: 32,451 tokens** (Claude Haiku 4.5, 2026-12-05
  UTC). On Claude Haiku 5.5: 31,402 (2026-12-07 UTC). On the others: 11,311 (Claude Sonnet
  4.6), 2,262 (Claude Sonnet 5.5), 1,447 (Claude Opus 4.6).
- **No call has exceeded 100,000 tokens**: none of 4,622 calls to the five chat models in
  the account between 2026-11-20 and 2026-12-19, the measurements and the seed's test calls
  among them.
- Three records agree: CloudWatch's largest `InputTokenCount` for each model; no metric
  with the `ContextWindow` dimension, which Bedrock publishes "only for requests that are
  billed at a model's long-context rate"; and no "billed above the model's long-prompt
  threshold" line in the worker's log or the API's.
- These are the account's metrics, not the usage rows: `ai_usage` has no read path from
  outside the VPC.
- **How a call is kept under it** (built on 2026-12-04, and for questions on 2026-12-13):
  for a model that has a threshold, a request (instructions, tool, text and an allowance
  of 2,048) is held to 90% of the threshold in bytes. A token is never shorter than a byte,
  so 90,000 bytes cannot be more than 100,000 tokens. A long form is read in more windows;
  the page-placing step shows fewer pages a call; a question's data is cut to fit. A reply
  that still reports more is logged at ERROR.

## 3. A bulk lane, and what batch would need

### 3.1 Today

- One ingest queue, one state machine. A tenant runs five worker tasks at once
  (`workerMaxPerTenant`); the account's Fargate quota allows about 29. "Process again"
  goes onto the same queue.
- Measured on 2026-12-06: 41 documents in 11.6 minutes, about 66 seconds of a slot each. A
  preload of 500 files would hold a tenant's five slots for about 2¼ hours, and that
  tenant's own new uploads would wait behind it. Other tenants would share only Fargate's
  and Bedrock's limits with it.

### 3.2 The lane

1. **Each attempt has a lane**, `live` or `bulk`, set where the work is made: an upload is
   live unless its batch is marked a preload; reprocessing many documents at once is bulk.
   A column on the attempt.
2. **Its own queue and its own slots.** The step that claims a slot counts the two lanes
   apart: `workerMaxPerTenant` for live as today, and for bulk a limit for each tenant and
   one for the platform, low enough that bulk can never take the Fargate tasks live needs.
3. **Its own limit on model calls**: one call in flight for a bulk task where live has
   two, and bulk backs off first when Bedrock throttles. Bedrock's quota is one for the
   account, so this is what keeps a preload from slowing a live document's calls.
4. **The same worker image and the same steps.** The lane is an input, not a second code
   path. A step already asks its question through one function; the lane chooses who
   sends it. Live keeps today's sender. Bulk's sender is on demand today, and could later
   be Flex (one field of the request, when a model offers it) or batch (3.3), without the
   live path changing.
5. Its cost is recorded as every call's is; the cost cap for an attempt is the same.

### 3.3 What batch would need

| Need | What it means here |
| --- | --- |
| **A role Bedrock assumes** | Trusted for `bedrock.amazonaws.com`, limited to this account's batch jobs. It reads the input files, writes the output files, uses the tenant's key through S3, and calls the model. **A widening, for the owner's decision, in four parts:** a new principal in each tenant's bucket policy and key policy (today: the tenant role, the scan role, the provisioning role and break glass), so every tenant's stack is run again; a Bedrock permission that cannot carry the VPC endpoint condition, because Bedrock makes the calls itself (inferred; not stated); something must create the job, which is a control-plane call the VPC has no endpoint for today; and one such role for each tenant, so that "one tenant a job" is held by IAM and not by our code |
| **Files under the tenant's own prefix and key** | Not the archive bucket: every version there is kept and no role may delete one, so "removed after the job" cannot be done there. It needs a bucket where deleting is allowed: the cases-bucket kind of the analysis API's amendment, with a prefix for batch jobs |
| **Files removed after the job** | With the deletion proof the cases bucket has. **The output file repeats each record's input** (AWS's format: `recordId`, `modelInput`, `modelOutput`), so document text is in both files |
| **One tenant a job** | Yes, by the role above |
| **At least 100 records a job** | Service Quotas, not adjustable (at most 100,000; 1 GB a file). A tenant's round of fewer than 100 calls cannot be a job and runs on demand |
| **Steps that depend on each other** | The page-placing step's answer decides what the next steps ask. So two rounds a document at least: placing, then signers and fields; then embedding. Each round takes up to a day (the window is 24 to 168 hours; AWS: "Best-effort completion; jobs are not guaranteed to complete"). What a job leaves undone runs on demand |
| **A place for a document between rounds** | Today a task holds a document's text and parts in its memory from the first step to the last. Batch needs them kept between rounds: a real change to how the worker's steps run, for that lane |
| **Another request** | AWS: "Batch inference doesn't support tool calling (function calling) for jobs that use the Converse invocation type." So either the model's own request form (tied to one vendor), or structured output in place of the tool. Neither is what was measured |
| **Not stated** | Whether a batch job runs under the account's `none` retention mode; whether the Region rule lets a job run through a US profile; that the endpoint condition fails as inferred |

- **And the price** (section 0): batch would cost more than Claude Haiku 5.5 on demand. It
  could only pay for a tenant that ingests on Claude Sonnet 4.6 or Claude Opus 4.6.
- **Proposed:** build the lane (queue, slots, limits) when a preload is first wanted, as
  the owner decided. Leave batch until a 5.5 model offers it.

## 4. The catalog

- Each `aiModels` entry would say `batch` and `flex`, each true or false, required, with
  no default: a model added without that decision stops the preview, as `strictTools`
  does. `ai_models` records both, and the master's Models panel shows them.
- **Checked when a model is added**: the AI services check compares each entry with what
  AWS lists, by free reads. Batch: Service Quotas has a batch quota named for the model,
  and the Price List a batch row. Flex: the Price List has a Flex row. It fails when the
  catalog and AWS disagree.
- Today's values: batch for Claude Haiku 4.5, Claude Sonnet 4.6 and Claude Opus 4.6, and
  not for the two 5.5 models; Flex for none.
- Built in the head that adds Claude Opus 5.5 (owner, 2026-12-19).

## 5. Measured since: what a document costs on Claude Haiku 5.5

From existing records on 2026-12-19, with no billed call: the worker's own "billed call"
lines (each call's cost at the catalog's prices), its page counts, and CloudTrail's record
of each call's model and tokens. The two agree to a hundredth of a cent.

| | Model calls | Embedding calls |
| --- | --- | --- |
| Processings counted | 137, of 114 different documents | The same |
| Pages | 626 | 626 |
| Calls | 459 | 1,283 |
| Tokens | 1,340,991 in, 364,529 out | 309,929 in |
| Cost | $0.3482 | $0.0068 |
| **A processing** | **$0.0025** (half of them $0.0015 or less; $0.0003 to $0.0417) | **$0.00005** |
| **A page** | **$0.00056** | **$0.000011** |

- By step: placing pages 82 calls, $0.067; signers 81 calls, $0.045; fields 296 calls,
  $0.236.
- Without the two long documents (69 and 100 pages): 135 processings, 457 pages, $0.0021
  a processing and $0.00063 a page.
- 2026-12-05 to 2026-12-14, three tenants, every call served in `us-west-2`. 27 of the 137
  were "Process again" on text already read.
- **What the figure is of:** almost all made-up test files of one to seven pages, and the
  owner's own four documents processed several times. It is not a sample of real
  envelopes.
- **What it leaves out:** Textract ($0.0015 for each page read by OCR: 24 pages, $0.036,
  more than a tenth of the model cost); the worker task itself (about $0.001 for a
  document at 66 seconds of one task); the malware scan, storage, the vector index, keys,
  queues and functions; the questions asked later; and a call whose task died before it
  returned, of which none is known.
