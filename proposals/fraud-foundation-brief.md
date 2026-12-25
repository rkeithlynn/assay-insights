# The fraud foundation: the brief before its design (2026-12-25)

**For the owner's decision. No code, no migration and no billed call was made for it.**
Written on 2026-12-25, as the envelope-types brief was. Parts 1 and 2 are the record,
gathered in one place and unchanged. Parts 3 and 4 test the owner's two leanings of
2026-12-25 (B and C) against that record. Part 5 is Claude's recommendation of slices,
part 6 the questions for the owner, and part 7 what could not be established.

Where a fact was read, it says so: "the code" is `main` at `3d169c1`, read on 2026-12-25;
"the spec" is `SPEC_AMENDMENT_ANALYSIS_API.md` on the branch `spec-analysis-api` at
`f4a2257`, approved on 2026-12-19; "the two samples" are the owner's own two seven-page
Crypton Mobile documents, read offline in kinds and counts only.

**In short.**

- **The record holds no rule on "Crypton's ID verification result".** The words are in no
  file of the repository, and neither sample prints a verification line. It is question 1
  of part 6, not a rule this brief can restate.
- **Leaning B, match keys: yes for four of the six, with a correction.** An ID number and
  a bank account are keys of their own. A phone and an email are keys for "the same
  contact detail", not "the same person". An address and an employer are not keys alone:
  8b.16's own reasoning refuses them. And the useful finding is rarely "seen before": it
  is "seen before under another name", which needs a name digest stored beside each key.
- **Leaning C, the order: yes, with one thing ahead of it.** The trail's rows as stored
  today cannot carry most trail checks: on the two samples no event, or 4 of 11, names its
  signer, and the phone and the place the trail prints are stored nowhere. Storing what the
  trail prints comes first, and that is what live documents are needed for.
- **Nothing here needs a model call.** The one billed thing is the ID slice's measurement
  on specimens, which is the spec's own and already inside its $10.

## 1. The record

### 1.1 Build step 9 and its two fraud scores

BUILD_SPEC.md on `main`, section 12: "9. Supporting files linked from the companion file,
the two fraud scores and the Fraud review screen (section 8a)." Section 1, goal 9:
underwriters "can see an identity photo score and a stipulation authenticity score for each
document, with reasons, and record a review. This is a first version, labelled
experimental."

Section 8a, "Scores", as written:

- Both scores are integers from 0 to 100, low means look closer. Each starts at 100 and
  loses points per signal. Signals, points and thresholds live in one versioned rules
  module (`rules_version`). Every deduction is stored as a reason with its code, text,
  points and the page or attachment. A document with nothing to score gets no row.
- **Stipulation authenticity score**, one per attachment: editing software named in
  metadata, or a PDF modified after creation (code); an image identical by SHA-256 to an
  attachment on another document in the tenant (code); paystub arithmetic (the extraction
  model, pass or fail per check); employer, borrower name or income disagreeing with the
  primary document's fields (code); the same employer and figures under a different
  borrower in the tenant (SQL under row-level security).
- **Identity photo score**, one per primary document, only when
  `tenants.identity_scoring_enabled` is true: `DetectFaces`, `CompareFaces` between the ID
  face and the live photo, `IndexFaces` into the tenant's collection and `SearchFaces`
  across documents; deductions for a mismatch, for the same face under another name, birth
  date or ID number, and for a reused image file.
- "Scores never block, reject or change a document."

**Where it stands.** **Deferred** (owner, 2026-12-13, decision 4 of the spec: "Section 8a
stays in the spec, marked deferred. Build none of it. The face collections are left as they
are."). The spec's section 3.10 has the mark to add to section 8a and to everything that
depends on it. **BUILD_SPEC.md on `main` does not carry the mark yet**: the spec file says
of itself that BUILD_SPEC.md is unchanged.

### 1.2 Supporting files

Section 8a, "Supporting files", and "Companion file, version 2" in section 8 (owner,
2026-12-06; designed, to be built with step 9):

- Files that belong to one primary PDF and are never its pages. The companion file links
  each by `FileName`, `Sha256` and `TypeCode` (`id_verification_photo`,
  `id_document_front`, `id_document_back`, `stipulation`, `proof_of_income`,
  `proof_of_address`). A tenant cannot add a code.
- Codes: `supporting_file_missing`, `supporting_file_unlinked` (the batch still closes),
  `supporting_file_hash_mismatch` (never waivable), `supporting_file_expected`.
- Metadata is removed in a sandbox child without re-encoding the pixels. Storage only in
  the tenant's bucket. "No supporting file goes to any AI service in this design; scoring
  is decided with the step that builds it."
- Open in the spec itself: whether HEIC is accepted; a retention rule for `inbox/`.
- **Where it stands:** designed, not built, and under the same deferral as 8a.

### 1.3 The analysis API spec and its slices

Approved with changes on 2026-12-19. Nothing of it is built. "Slice 1a starts when the
owner says go"; each widening is still stated for decision when it is built.

| Order | Slice | Contents | Stands |
| --- | --- | --- | --- |
| 1 | 1a | Cases bucket, sweeper and deletion proof; the client pool and its token endpoint; the API host; create, upload, submit, poll, withdraw; retention and its function | Waits for the owner's go |
| 2 | 1b | The always-on analysis service; reading before the verdict with nothing released until it is clean; the summary model as a third designation; the envelope summary | After 1a |
| 3 | Envelope types | Build step 7. Slice 1 is deployed (migration `0032`); slices 2 to 6 wait (owner, 2026-12-25) | - |
| 4 | 2 | IDs: AnalyzeID fields, expiry, MRZ check digits, the barcode against the front, ID against the envelope, readability; the face comparison behind its switch. Repeat applicants only if approved after the legal review | After envelope types |
| 5 | 3 | Stipulations and tamper signals: kind, fields, arithmetic, comparisons with the envelope; metadata and editor traces; text layer against OCR; fonts inside a value; the repeated file | After slice 2 |
| 6 | 4 | Webhooks | Last |
| later | The pre-funding package check | A case's envelope checked against the tenant's envelope type before funding. Planned, not designed | After envelope types |

What the spec fixes that a fraud design must keep (8b.9, 8b.10): each check is fixed code
with a code of its own; a model returns fields and code compares them, and a model never
decides a finding; a finding is `passed`, `failed` or `not_checked` with a level and a code
and a small record of numbers and codes; a check that cannot run is never `passed`.

### 1.4 The tables that exist, and what writes each

Read from the code (`db/assay_db/models.py`, migration `0001`, and a search of every
package for each name). All four have `tenant_id` and forced row-level security.
`app_tenant` holds SELECT, INSERT and UPDATE on each, by the table grants of `0001`. No
other role holds anything on them: not the worker, no master role, no view in schema
`platform`.

| Table | Columns, in kinds | Written today by |
| --- | --- | --- |
| `attachments` | The document; a kind (`paystub`, `bank_statement`, `tax_form`, `id_document`, `live_photo`, `other`); **a file name**; an S3 key; a SHA-256; size; content type; page count; a status | **Nothing** |
| `faces` | The document; an attachment or a page; a kind (`id_document`, `live_photo`); a Rekognition face ID; an S3 key of the crop; the image's SHA-256 | **Nothing** |
| `face_matches` | Two faces; a similarity from 0 to 100; a scope (`same_document`, `other_document`) | **Nothing** |
| `fraud_scores` | The document; an attachment; a kind (`identity_photo`, `stipulation`); a score from 0 to 100; reasons as JSON (code, **text**, points, page or attachment); a rules version; a model version; the review state, reviewer and **note** | **Nothing** |

- No route, no worker step, no script and no test fixture inserts into any of the four.
  All four are empty in every tenant.
- `tenants.identity_scoring_enabled` exists, false by default. Nothing sets or reads it.
- `keys.attachment_key` (`originals/{doc}/attachments/{id}.{ext}`) exists and has no
  caller.
- **Each tenant has a Rekognition face collection**, named after its bucket, made by the
  tenant program. The tenant role's template and the PIPELINE session policy carry
  `DescribeCollection`, `IndexFaces`, `ListFaces`, `SearchFaces`, `SearchFacesByImage` and
  `DeleteFaces` on it. **No code calls Rekognition at all.** The collections are empty.
  `ai_usage` admits the services `bedrock` and `textract` only.
- **To know before any of these tables is used:** `fraud_scores.reasons` holds text and
  `attachments` holds a file name. Both were designed before the findings-only rule and
  before "the commentary's words and every value stay in the tenant's bucket only"
  (2026-12-25). Claude's view is in part 5: none of the four is the findings record.

### 1.5 The owner's rules

| Rule | As recorded | Where and when |
| --- | --- | --- |
| Findings only | A finding says what was compared and what came of it. A test fails on "verified", "authentic", "genuine", "valid", "trusted", "fraud", "fraudulent", "fake" and "forged", in any finding, code, level or API field. No text from a file in a finding; a document's number as its last four only | The spec, 8b.10 (2026-12-13, approved 2026-12-19) |
| Findings only, in the portal | The commentary "never says approve, decline, fraud or forged, never recommends anything about the loan, and never scores the applicant" | Owner, 2026-12-25, Contract Analysis rule 1 |
| The signature line | Never "valid", "trusted" or "verified": it says whether the PDF changed after signing, never who signed it | Owner, 2026-11-29; a portal test |
| A stamp and a certifying signature | A stamp is what the page shows, never a signer. A certifying signature's time is never shown as the time a person signed | Working rules, 2026-12-01 and 2026-12-02 |
| Real faces | "The legal review of the consent statement is mine. No real face goes through before it." Face checks are off for the stack until then | The spec, section 1 and 8b.11 |
| Faces and models | Never send a face image to a Claude model; never ask a model to identify or compare faces | Section 8a; kept by 8b.9 |
| No face template in 8b | `IndexFaces` and `SearchFaces` are not called at all; a person cannot be matched across cases by a face | The spec, 8b.9 |
| Specimens | A real layout only from an officially published specimen. Anything generated has a fictional issuer, a SPECIMEN mark cropping cannot remove, and never a real person's photo | The spec, decision 9 (2026-12-13) |
| Scores change nothing | "Scores never block, reject or change a document" | Section 8a |
| Repeat applicants | Design only, marked for the owner's legal review. Two digests to begin with (`id_document`, `name_birth`); the tenant's own key; off by default; never visible to master roles; nothing matched across tenants. Built with slice 2 only if approved | The spec, 8b.16 (2026-12-19) |
| ID numbers across documents | "The fraud rules that compare ID numbers across documents should use a keyed hash, so the full number is never needed in the database" | Owner, 2026-11-29 |
| Loan numbers | Option 2: masked in the database, with a keyed hash under the tenant's key for exact-match search, built together with the keyed hash the supporting-files step needs | Owner, 2026-12-06 |
| **Crypton's ID verification result** | **Nothing.** The repository was searched for "ID verification", "verification result", "identity verification" and "Crypton" (CLAUDE.md, BUILD_SPEC.md, the spec, `proposals/`). The only hits are the supporting-file type code `id_verification_photo` and the priority of Crypton Mobile documents | **No rule is recorded. Question 1 of part 6** |

### 1.6 Today's decisions that bear on it (owner, 2026-12-25)

- Pilots and first tenants are Crypton Mobile documents, not DocuSign. Signature and
  audit-trail work leans toward that platform's structure.
- Document processing is not tuned further until there are live documents to sample.
- Contract Analysis is the portal's face of the spec's stipulation analysis, and uses the
  spec's rules for cases, scanning, release and retention wherever they fit.
- Its rule 6: no face is found, stored or compared. An identity document is read as text
  only.
- The findings record (leaning A, now decided): a fixed code for the kind of finding, what
  it concerns, evidence as codes and numbers, and the check's version. The commentary's
  words and every value stay in the tenant's bucket only. A whole sensitive number is never
  shown: the last four.

## 2. What the audit-trail part stores, against what a Crypton Mobile trail prints

### 2.1 What is stored, from the code

| Where | What it holds | Written by |
| --- | --- | --- |
| `signers` (source `audit_trail`) | Name, email, the signed time as an instant. **The table also has `phone` and `location`** since `0001`, and the worker holds INSERT on both | The worker's signers step writes name, email and signed time only. `phone` and `location` are written for companion-file signers alone |
| `signing_events` | The signer it is about (or none), the event in the model's own few words, the time, an IP address, an authentication method | The signers step |
| An extracted field of the audit-trail part | `envelope_id`, grounded if it is on the trail's pages | The signers step |
| `signature_stamps` | A name and time printed on a page, or an envelope ID in a page's heading; compared with the trail. One platform pattern, Adobe Acrobat Sign | The signers step, by rule |
| `signature_check` | One row an attempt: whether the PDF changed after signing, a count of signatures. No time, no signer | The signers step |

- **What the tool asks a model for** (`AuditTrail` in `assay_schemas/extraction.py`): an
  envelope ID; for each signer a name, an email and a signed time; for each event its
  signer by position, what happened, a time, an IP address and an authentication method.
  **It has no place for a phone number, a place, a delivery method or a device.**
- A time is kept only with its zone; an IP address only if it is one.
- **A correction to the record:** CLAUDE.md says of the trail's phone number and location
  "no place in the tool, no column" (2026-12-03 and 2026-12-04). The first half is right.
  The columns exist on `signers`, and the worker may insert them. What is missing is a
  place in the tool and in the insert, and a place for a location that belongs to one
  event and not to one signer.
- Faults seen on real trails and left as they are (owner, 2026-12-04): a delivery method
  and a consent's name stored as the sign-in method; "sent for signature" rows that name a
  signer stored without one; a phone number stored nowhere.

### 2.2 What the two samples print, in kinds and counts

Read offline on 2026-12-25 with the worker's own page reader and split rules, by a script
that prints numbers and its own fixed labels. No value, name, word or file name was
printed or kept. "A row" is the text from one date to the next.

| On the trail's pages | Sample A | Sample B |
| --- | --- | --- |
| Pages the rules place as trail | 1 (page 6) | 2 (pages 5 and 6) |
| Rows | 6 | 11 |
| Rows with a date, a time to the second and a time-zone mark | 6 | 11 |
| Rows with an email address (distinct addresses) | 5 (1) | 10 (2) |
| Rows with a phone-shaped number (distinct) | 5 (1) | 0 |
| Rows with an IP address (distinct) | 3 (1) | 6 (1) |
| Rows with a place written as a town and a state | 3 | 6 |
| Rows with a device or browser word | 0 | 0 |
| Rows or lines with a verification, identity or authentication word | 0 | 0 |
| Identifiers shaped as a UUID (the document's own ID) | 1 | 1 |
| The same kinds on the document's other pages | none | none |

- **Sample B's six rows with an IP address all carry the same one, across two signers.**
- **Neither sample prints an ID verification line, an authentication method or a device.**

### 2.3 What was stored for the same two documents

From the owner's diagnostic files in `.test-files/diagnostics`, the latest attempt of
each, in counts.

| Stored | Sample A | Sample B |
| --- | --- | --- |
| Signers, each with name, email and signed time | 1 | 2 |
| Signing events | 6 of 6 rows | 11 of 11 rows |
| Events with a time | 6 | 11 |
| **Events that name their signer** | **0** | **4** |
| Events with an IP address (distinct) | 3 (1) | 6 (1) |
| Events with an authentication method | 0 | 0 |
| Events that say a signer signed | 1 | 2 |
| Different wordings among the events | 6 | 7 |
| Envelope ID field | 1 | 1 |
| Stamps on the pages | 0 | 0 |
| Signature check | 1 signature, unchanged, by the older method | the same |

### 2.4 Printed against stored

| The trail prints | Stored today |
| --- | --- |
| Every row's date and time, with a zone | Yes, every row |
| Who the row is about (an email or a phone on 5 of 6 and 10 of 11 rows) | **Rarely**: the signer link is set on 0 of 6 and 4 of 11 events |
| The row's action | As a model's own words, not as a fixed kind. Only "signed" is recognised in code (`signing.is_signing`) |
| An IP address on about half the rows | Yes |
| A place on about half the rows | **No** |
| A phone number (sample A) | **No** |
| How the document was delivered (email or phone) | **No**, or wrongly as the sign-in method (owner, 2026-12-04) |
| The document's own ID | Yes, as the envelope ID |
| A signature on the pages | Not as text: the service's signatures are pictures, so there is no stamp to compare with the trail |
| An ID verification result | **Not printed on either sample** |

**Not known:** what a Crypton Mobile trail prints when the platform's own ID verification
was used, when a signer declines, when a document is voided or re-sent, or for more than
two signers. Two samples of one tenant's own documents are all that is in dev. The made-up
file 37 has the form of the history table and nothing more.

## 3. Leaning B: match keys for each tenant

**The leaning:** keyed hashes of phone, email, address, employer, bank account and ID
number, under a key of the tenant's own, so that repeats are found without reading whole
values.

### 3.1 Against 8b.16's own reasoning

8b.16 makes two digests (`id_document`, `name_birth`) and says: "A digest of a date of
birth alone, an address alone or a name alone is never made: each is shared by many people
or is easy to guess." Held to that, the six values divide:

| Value | Shared by many? | Says what, when it repeats | Claude's view |
| --- | --- | --- | --- |
| ID number, with its type and issuer | No | The same card or passport | A key of its own. It is 8b.16's `id_document` |
| Bank account, with its routing number | A joint account only | The same account | A key of its own, always with the routing number |
| Phone | A household, sometimes an employer's line | The same contact detail | A key, named for what it is: not "the same person" |
| Email | Rarely | The same contact detail | A key, as phone |
| Address | **Yes**: a household, a whole building where no unit is written | Little by itself | **Not alone.** Only as a pair with something else, if at all |
| Employer | **Yes, by its nature** | Nothing by itself | **Not a match key.** 8a's own signal is "the same employer and figures under a different borrower": a compound, and a stipulation check, not a key |

- **"Easy to guess" changes under a keyed hash, and it does not go away.** With the key
  inside KMS, nobody can try values without `kms:GenerateMac` on that key, and every use
  is in CloudTrail. But whoever may ask "is there a digest for this value" has an oracle:
  ten digits of a phone number can be tried through it. So no route may take a value and
  answer whether it was seen. Only the pipeline makes digests, and only counts come back.
- **The loan-number decision is the other case, and should stay apart.** It wants a user
  to type a loan number and find the document: an oracle on purpose, for a value that is
  no secret. One HMAC key for each tenant can serve both, with the kind written into what
  is hashed (`loan_number`, `phone`, ...), so that a digest of one kind never equals a
  digest of another. The search route would then be allowed the loan-number kind and no
  other.

### 3.2 What repeats are worth finding

- "This phone was seen before" is ordinary: a returning customer.
- **The finding that matters is "seen before under another name"**: one bank account, ID
  number, phone or email with two different applicants. That needs, beside each key's
  digest, a digest of the name it came with, compared in code. Still no whole value.
- So the record is: tenant, kind, key digest, name digest, the document or case, a time.
  And the finding: kind, in how many earlier documents, how many of them under another
  name digest, how many days since the latest. Numbers and codes, which is the findings
  record as decided.

### 3.3 Where the values come from today

| Value | Stored today | For a digest |
| --- | --- | --- |
| Phone, email, address, employer (a loan application's own fields) | Whole, in `extracted_fields` | In hand in the worker when the field is written |
| Bank account, routing, ID document number | Last four in the database; **whole only in the fields object**, in the tenant's bucket | In hand in the worker at that moment, and never again without reading the object |
| A signer's email | Whole, in `signers` | In hand |
| A signer's phone on the trail | Not stored (part 2) | Not available |
| Anything on a general form | Under a label the model chose | **Not usable as a key**: measured on 2026-12-22, free labels named one thing two ways in about a third of answers |

- **So the digests are made in the worker's extract step, at the moment it holds the whole
  value**, from built-in fields and later from a tenant's field definitions that are marked
  as one of the key kinds. Never from a general form's label.
- **One form before hashing, in code:** a phone as its last ten digits; an email
  lower-cased and trimmed, with nothing else rewritten; an account as digits only, with its
  routing number; an ID number as letters and digits in one case, with its type and issuer;
  a name as 8b.16 has it (letters and digits only, one case). **An address and an employer
  have no one form that is safe to rely on** ("St" and "Street", "Inc." and "LLC"), which is
  a second reason against them.
- **Documents already processed get no digest** unless they are processed again, which is
  billed. 8b.16 says the same of cases: switching it on makes no digest for earlier ones.

### 3.4 What it would widen

Each for the owner's decision if it is built. It is 8b.16's list, moved from cases to
documents:

- One more KMS key for each tenant, of the HMAC kind ($1 a month a tenant), made by the
  tenant program, so `update_tenants.py` gains an allowed change and every tenant's stack
  is run.
- `kms:GenerateMac` on it for the tenant role, narrowed by the session policy to the
  worker's session. **It would be the first key a tenant session calls KMS for itself**:
  a tenant's existing key admits the tenant role through S3 and S3 Vectors only.
- A table of digests under forced row-level security: the worker inserts, bound to its
  attempt, and reads none. One function answers a bound session with counts for a digest.
- No master role, lookup role or view in schema `platform` has the table. A tenant admin
  sees no digest, only a finding.
- A tenant setting, off by default, with its audit rows.

### 3.5 What speaks against it, said plainly

- **It is 8b.16 widened from two digests to five, and 8b.16 is not approved.** Its five
  legal questions apply to every key here: disclosure or consent for recognising a
  returning applicant; whether a keyed digest is personal data; how long it may be kept;
  removal on request; use in a credit decision.
- **Retention has no answer on the archive side.** A case's digests go with the case after
  the tenant's retention. An archived document is kept for good, and no designed deletion
  exists (filed under pilot). A digest table for documents needs its own retention rule.
- "Nothing can be matched across tenants" holds by design, and should stay a test.
- A wrong extraction makes a wrong digest. The check can only be as good as the field.

**Claude's view.** Build the mechanism once, for both this and the loan number. Start with
`id_document`, bank account, phone and email, each with its name digest. Leave address and
employer out. Nothing of it before the legal review, which now has six keys to look at
where it had two.

## 4. Leaning C: the order of checks after Contract Analysis

**The leaning:** all in code with no model call: e-sign trail anomalies first; then repeat
applicants; then ID findings through the analysis API.

### 4.1 E-sign trail anomalies

What the stored rows allow today, and what each would need:

| Check | Possible today | Needs |
| --- | --- | --- |
| Two signers share one email address | Yes (`signers.email`) | Nothing |
| The trail signer's email or name differs from the application's own applicant | Yes: `applicant_email` and `applicant_name` are stored whole | A document with a loan application part |
| Every signer's rows come from one IP address | Yes, for the document as a whole | **Care: it is true of sample B, an ordinary document.** A note at most |
| Events out of time order | Yes | Nothing |
| A signer signed within seconds of viewing; two signers seconds apart | The times are there to the second | **A fixed kind for each event and a signer on each event.** Neither is stored: wordings are a model's own, and 0 of 6 and 4 of 11 events name their signer |
| A signer with no signing event | Only for the whole trail (`no_signing_event_read`, built) | The same two |
| The place changes between one signer's rows; the place and the application's address differ | No | The place stored, for each event |
| The trail's phone differs from the application's phone | No | The phone stored |
| Delivered by one channel, signed from another | No | The delivery method stored |
| A stamp on a page against the trail | Built for Adobe Acrobat Sign | **Does not apply to Crypton Mobile**: its signatures are pictures |
| The envelope ID on the pages against the trail | Built | The samples carry no ID on their pages |

- **So the first step of C is thin on today's rows.** Three checks stand on them, and one
  of the three fires on an ordinary document.
- **What gives it substance is storing what the trail prints** (part 2.4): the signer of
  each row, a fixed kind for each row, the place, the phone, the delivery method. For a
  history table that is a rule's work, not a model's: planned on 2026-12-03 ("reading this
  form's history table by rule, the model as the fallback") and never built.
- **Two things stand in the way, both the owner's to decide:**
  1. BUILD_SPEC.md section 1 lists "vendor-specific audit-trail parsers" as out of scope.
     A rule that reads Crypton Mobile's table is one. Today's decision to lean toward that
     platform's structure points the other way.
  2. "Document processing is not tuned further until there are live documents." A rule
     written from two samples of one tenant would be tuned on too little.
- A trail finding is a note in the document's pane. **Claude's view: never a reason for
  review at first**, as 8a's scores "never block, reject or change a document", until live
  documents show how often each fires.

### 4.2 Repeat applicants

Needs all of leaning B: the key, the digests, the counting function, the setting, and the
legal review. Nothing of it exists. It also needs a findings table for a document:
Contract Analysis's findings belong to an analysis.

### 4.3 ID findings through the analysis API

The spec's slice 2, as approved: AnalyzeID fields and expiry, the MRZ check digits, the
barcode decoded in the sandbox and compared with the front, the ID against the envelope's
fields, readability.

- **What it needs that does not exist:** the spec's slices 1a and 1b before it (the cases
  bucket, the client pool, the public host, the always-on service); Textract `AnalyzeID`
  for a role and in the Textract endpoint's policy; a barcode decoder, a new dependency
  that opens images from outside; `case_findings`; test IDs made to decision 9.
- **Billed:** $0.025 an ID page. Its measurement on specimens is inside the $10 of the
  spec's answer 13 and is told first. AnalyzeID reads US driver's licenses and US passports
  only.
- **The face comparison stays off**: the consent statement's legal review, and today's
  rule 6 for Contract Analysis.
- **A shorter road exists, and part of it is built** (Head 23, 2026-12-25; not deployed):
  Contract Analysis reads a stored identity document as text and values, and its code
  checks already compare the ID's name and date of birth with the application's and say
  when the printed expiry date has passed. MRZ check digits on the text could join them
  with no public API and no new service. AnalyzeID on the image would still be a new
  billed service call and a new row in the data-flow notes.

### 4.4 The order, tested

Trail first is right in principle: it costs nothing to run, reads no new file, and the
first tenants' documents all carry a Crypton Mobile trail. But each of the three steps
waits on something outside the code: the trail on live documents, repeat applicants on a
legal review, ID findings on the spec's earlier slices. **Claude's view: keep the order C
gives, and put "store what the trail prints" in front of it**, designed now and built when
live trails can be counted.

## 5. The slices recommended

Migrations are numbered in the order they are built. Contract Analysis's first head (Head
23) is migration `0033`, so the next free number is `0034` today. Each row below says "the
next free number".

| # | Slice | Model call | Billed | Migration | Waits on |
| --- | --- | --- | --- | --- | --- |
| F1 | Trail findings from the rows stored today | None | Nothing | The next free number: as built, a finding belongs to an analysis (`analysis_findings`), so a document's own findings need a table of their own with the same record | The owner's word on levels |
| F2 | Store what a Crypton Mobile trail prints | None in the reader; the model stays the fallback | Nothing | The next free number | **Live documents**; the scope line of section 1 |
| F3 | Trail findings that need F2 | None | Nothing | None expected | F2 |
| F4 | Match keys, then repeat findings (two deploys: capture, then findings) | None | $1 a month a tenant for the key | The next free number | **The legal review** |
| F5 | ID findings | None for the checks | $0.025 an ID page; the specimen measurement | Numbered when built | The spec's slices 1a and 1b, or the owner's choice of the shorter road; specimens |
| - | Crypton's ID verification result | - | - | - | Question 1 |

**F1. Trail findings from the rows stored today.** Two signers sharing an email; the
trail's signer against the application's applicant; events out of time order; one IP for
every signer as a note. Written as findings with fixed codes, numbers and the check's
version, shown in the document's pane to the tenant's own members. Widenings: the worker
(or the step that makes the final status) inserts findings bound to its attempt, if they
are stored in the worker; a new value on the tenant's document detail; master roles get a
count at most. No permission, no key. It can be built before live documents, and its value
is small until F2.

**F2. Store what the trail prints.** A rule reads the history table by position (the
header's columns, a row at each date), and answers only when the table is whole by its own
checks; otherwise the model is asked, as today. It stores each row's signer, a fixed kind
(sent, viewed, agreed, signed, completed, other), the place, and the signer's phone and
delivery method. Widenings: columns on `signing_events` and the worker's INSERT on them
(`signers.phone` and `signers.location` need neither a column nor a grant); the new values
on the tenant's document detail and in the diagnostic file; no master view. A document
already processed gets them only by "Process again". The owner's numbers-only readout on
real copies comes before anything is applied, as for the placement work.

**F3. Trail findings that need F2.** Signed within seconds of viewing; a signer with no
signing row; the place against the application's address; the trail's phone against the
application's phone; delivery against signing. Thresholds are stack config, set from counts
on live documents.

**F4. Match keys and repeat findings.** As part 3: one HMAC key a tenant; digests of ID
number, bank account, phone and email, each with a name digest, made in the worker's
extract step; a counting function; a tenant setting, off by default; then the findings.
Widenings as in 3.4. The loan-number search can ride on the same key in the same slice or
after it. **Nothing before the legal review.**

**F5. ID findings.** The spec's slice 2 as approved, in the spec's order; or, by the
owner's choice, its text-only checks inside Contract Analysis first. Faces stay off.

**The four old tables.** Claude's view: leave `attachments`, `faces`, `face_matches` and
`fraud_scores` empty and unused, as 8a's deferral leaves the face collections. None fits
the rules of 2026-12-25: a score is what Contract Analysis may not give, a reason's text is
what a finding may not hold, and no face is stored. Whether to drop them is a later,
separate decision.

## 6. Questions for the owner

| # | Question | Claude's view |
| --- | --- | --- |
| 1 | **What is the rule on Crypton's ID verification result?** The record has none. Is it a result the platform reports for a signer, and where does it arrive: on the audit trail, in the companion file, or as a supporting file? | If it is the platform's own result, store and show it as what the platform reported, with its source named, never as a finding of ours. It needs a sample that carries one: neither sample does |
| 2 | Section 1 puts "vendor-specific audit-trail parsers" out of scope. Is a rule for Crypton Mobile's history table now in scope? | Yes, with the model as the fallback, so that another platform's trail is read as today |
| 3 | Does F2 count as tuning document processing, and so wait for live documents? | It should wait for them in any case: two samples are too few to write the rule from |
| 4 | Is F1 worth building before F2? | It needs a findings table for a document (a migration), since Contract Analysis's findings belong to an analysis. So: fold it into F3, unless the owner wants the three checks sooner |
| 5 | May a trail finding ever be a reason for review? | Not at first: notes only, until live documents show the rates |
| 6 | Match keys: which of the six? | ID number, bank account with routing, phone and email, each with a name digest. Not address, not employer |
| 7 | Is "seen before under another name" the finding wanted, with "seen before" as a count beside it? | Yes |
| 8 | One HMAC key a tenant for match keys and the loan-number search together? | Yes, with the kind written into what is hashed, and a search route for the loan-number kind only |
| 9 | How long is a document's digest kept, when the document itself is kept for good? | For the legal review. Proposed until then: the findings retention of 8b.10, 13 months at most |
| 10 | Once Contract Analysis takes uploaded, temporary files (designed, not built): do their values feed the match keys? | No, at first: a temporary file's values should not outlive it as a digest without the review saying so |
| 11 | ID findings: the spec's order (after slices 1a and 1b), or text-only checks inside Contract Analysis first? | Text-only checks first (three are built in Head 23: name, date of birth, expiry); AnalyzeID with the spec's slice 2 |
| 12 | The four old tables and the face collections: leave, or plan to remove? | Leave, unused. Write 8a's deferral mark into BUILD_SPEC.md, which the spec's section 3.10 already words |

## 7. Not established

- What a Crypton Mobile trail prints beyond these two samples (part 2.4, "Not known").
- Whether the place and the IP address stand on the same rows of a trail: the counts are
  equal (3 and 3, 6 and 6), which suggests it and does not show it.
- Why the signer link is missing on most stored events. It was counted, not diagnosed, and
  no model was asked.
- Whether KMS's HMAC keys and `kms:GenerateMac` work through the VPC's KMS endpoint under a
  session policy as 8b.16 assumes: read in the spec, not tried.
- Nothing more on the findings record: it is built (Head 23, `proposals/contract-analysis.md`,
  part 4). A finding there belongs to one analysis and names its documents by their place
  in that analysis. F1 and F4 make findings about one document with no analysis, so each
  needs a table of its own that holds the same record (`FindingRecord`: codes and numbers).
