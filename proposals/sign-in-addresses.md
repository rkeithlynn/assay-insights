# Proposal: our own addresses for sign-in (2026-12-18)

**Decided by the owner on 2026-12-18 (below). The switch is built (way B for the minimum
TLS), deployed on 2026-12-18 and verified by the owner's invite test on 2026-12-19. The
prefix addresses are removed in the head of 2026-12-19 (deploy C, without the invitation's
sentence). The invitation's sentence followed on 2026-12-19, as the owner decided on
`proposals/authenticator-name.md` (option 1). CLAUDE.md, "Start here", has each. Still to
come: the web ACL's host rule.** Written for the owner's decision
after the fresh-invite test of 2026-12-18, where the authenticator entry was named after the
pool's `amazoncognito.com` sign-in address.

## The owner's decisions (2026-12-18), and where the build stopped

On section 15:

| # | Decision |
| --- | --- |
| 1 | Go ahead |
| 2 | A second certificate, for the two exact sign-in names |
| 3 | **No rehearsal.** So no rehearsal name on the certificate, no script and no record outside Pulumi. **Deploy A is folded into deploy B: one head, one deploy** |
| 4 | The prefix addresses go in a later head (deploy C), after the owner has verified the switch |
| 5 | The web ACL's host rule: later, its own head |
| 6 | The invitation's sentence: not in this head. After the invite test the owner says what the entry reads, and the sentence goes with deploy C |
| 7 | Accepted: sign-in on dev may fail for up to an hour |

Also decided:

- AAAA records as the portal has.
- **A minimum TLS of `TLS_V1_2_2021` or stricter. If the locked `pulumi-aws` cannot set it,
  stop.**
- Of section 13, assertions 1, 2, 3, 4 (in its deploy B form) and 10 may change. Numbers 5
  to 9 wait for the sentence and deploy C.
- The new read-only checks as proposed, with their new counts reported.

**Where the build stopped (2026-12-18): the locked `pulumi-aws` cannot set the minimum TLS.**

- `aws.cognito.UserPoolDomain` in `pulumi-aws` 7.55.0 (the locked one) takes `domain`,
  `user_pool_id`, `certificate_arn`, `managed_login_version` and `region`, and nothing for
  the security policy. **7.56.0 and 7.58.0, the newest, are the same** (each read from its
  published package). No date for one that can.
- What AWS's API has: `CustomDomainConfig.SecurityPolicy` on `CreateUserPoolDomain` and
  `UpdateUserPoolDomain`, "Required: No", values `TLS_V1`, `TLS_V1_2_2021`, `TLS_V1_3_2025`.
  **What Cognito applies when it is left out is not stated.**
- What AWS's developer guide says of our case, word for word: "Custom domains that use
  managed login (branding version 2) require a minimum TLS version of `TLS_V1_2_2021` or
  higher. A request that sets `TLS_V1` for a managed login domain returns an
  `InvalidInputException` error." Our domains are created at version 2. **So a domain of
  ours should not be able to have less than the owner asked for; that the default obeys the
  same rule is an inference, not a sentence of AWS's.**
- `DescribeUserPoolDomain` returns the domain's `CustomDomainConfig`, so a read-only check
  can read which policy a domain has.
- **Nothing of the sign-in head is built.** The ways on, for the owner's decision:

  | Way | What it is | To know |
  | --- | --- | --- |
  | A | Wait for a `pulumi-aws` release that takes the setting | None exists, and a search of the upstream provider's issues found no request for it. No date |
  | B | Create the domain with the provider as it is (version 2, no policy sent), and make the deployment check and the isolation run **fail unless each domain reads `TLS_V1_2_2021` or `TLS_V1_3_2025`** | Rests on AWS's rule for version 2, above. If a domain read anything else, it would be up with that policy when the check failed, and setting it right is way C |
  | C | As B, and a local command of the Pulumi program sets the policy straight after the domain is created (`UpdateUserPoolDomain`, with the owner's credentials, as the image builds and the IAM wait are local commands). The same check reads it back | The setting is then made beside the provider, not by it: Pulumi's state does not hold it, and only the check sees a change. AWS: a change to a custom domain "can take up to five minutes to propagate" |
  | D | Not this provider for the domain at all (another provider, or a resource of our own) | More of the same reservation as C, for the whole domain |

  Claude's view: B. AWS refuses anything weaker for a version 2 domain, the check proves
  what each domain really has on every wake, and nothing is set outside the provider. C only
  if the owner wants the value sent by us and not left to Cognito.

**The owner's decision (2026-12-18): way B. Built the same day.**

Where what was built differs from the proposal below:

- **The alias records are made with each pool** (in the auth component), not with the
  portal's own records.
- **The portal's config and the content security policy follow the domains themselves**, not
  the config keys: an update that fails at a domain leaves the portal on the address that
  works.
- **A stack that is new can fail its first `pulumi up` at a sign-in domain** (the portal's
  address records are made after it), and the second finds the parent. Dev's parent
  record has existed since November.
- The checks wait for nothing: the provider itself waits, during the update, until Cognito
  reports a new domain as active (up to 60 minutes).
- The certificate says outright that it cannot be exported.

## The proposal, as it was written

What follows is the proposal as the owner read it. Where it says nothing is decided, or
proposes a rehearsal, three deploys or the invitation's sentence now, the decisions above
hold.

What was read for it, all on 2026-12-18 and all read-only: AWS's pages (quoted where a
sentence matters), the repository on `build-step-7`, and public DNS. No AWS call was made
in the account, and no billed call.

## 1. Two facts that differ from the request, and make this smaller

- **The zone, its delegation and the portal on our own address already exist** (build step
  1, verified 2026-11-23; build step 5 put the portal on it).
  - Public DNS today: `dev.assayinsights.ai` is served by four Route 53 name servers
    (`ns-1101.awsdns-09.org`, `ns-665.awsdns-19.net`, `ns-1719.awsdns-22.co.uk`,
    `ns-508.awsdns-63.com`), and both `dev.assayinsights.ai` and
    `admin.dev.assayinsights.ai` answer with CloudFront's addresses.
  - Stack config has `hostedZone: dev.assayinsights.ai`, `tenantHost: dev.assayinsights.ai`
    and `adminHost: admin.dev.assayinsights.ai`. The zone is protected in the program, and
    one DNS-validated certificate lists exactly those two names.
- **So nothing is to be done at Squarespace, and no deploy is needed for a zone.** The only
  `amazoncognito.com` addresses left are the two sign-in addresses
  (`assay-dev-tenant.auth.us-east-1.amazoncognito.com` and `assay-dev-admin...`).
- What is new in this proposal is therefore only: two sign-in names, one more certificate,
  and what follows from them.

## 2. What is proposed

| Name | Today | Proposed |
| --- | --- | --- |
| Tenant portal | `dev.assayinsights.ai` | unchanged |
| Admin portal | `admin.dev.assayinsights.ai` | unchanged |
| Tenant sign-in | `assay-dev-tenant.auth.us-east-1.amazoncognito.com` | `signin.dev.assayinsights.ai` |
| Platform sign-in | `assay-dev-admin.auth.us-east-1.amazoncognito.com` | `admin-signin.dev.assayinsights.ai` |

- **Both names fit AWS's rules.** The parent of each is `dev.assayinsights.ai`, which has an
  address record. AWS: "Its *parent domain* must have a valid DNS **A record**. You can
  assign any value to this record." and "Where custom domains use the same TLD, keep them at
  the same subdomain level." The two are siblings.
- **Stack config, no name in code:** two new keys, `tenantSignInHost` and
  `platformSignInHost`. The program checks each is inside the hosted zone, exactly one label
  under a name of the zone that has an address record, and different from each other and
  from the two portal hosts.
- **A second certificate for the two sign-in names, not one certificate for all four.**
  - Free, in `us-east-1`, validated by DNS in the existing zone, exact names, no wildcard,
    export not enabled (ACM's default; a test would hold it).
  - Why a second one: the present certificate is in use by the portal's distribution and by
    the API's load balancer. A certificate's names cannot be changed in place, so one
    certificate for four names means replacing the one both of those use. A second
    certificate touches neither. It is also the only certificate handed to the two
    distributions Cognito manages.
  - If the owner prefers one certificate of four names, it can be done; the preview then
    shows the certificate replaced and the distribution and the listener updated.
- **Production later:** every name is stack config and the zone is the stack's own, so a
  production stack in its own account has its own zone, certificates and sign-in names with
  no code change. The limit below is per account and Region.

## 3. What AWS does when a pool gets a custom address

- "Amazon Cognito creates a Amazon CloudFront distribution, secured in transit with your ACM
  certificate. Because you own the domain, you must create a DNS record that directs traffic
  to the CloudFront distribution for your custom domain." It is AWS's: "You can't change the
  configuration of the CloudFront distribution that Amazon Cognito associated with your user
  pool."
- The record: type A, an alias to that distribution. Pulumi creates it in the zone.
- "A public SSL/TLS certificate managed by ACM in US East (N. Virginia)."
- **A pool can have both at once:** "You can set up one custom domain and one prefix domain
  per user pool." But "a prefix domain isn't fully functional when you also have a custom
  domain—the `.well-known` OIDC discovery endpoints *only* present custom-domain paths."
  - **This matters for the order of work.** The portal reads the sign-in and token addresses
    from that discovery document. So the moment a pool gets its custom address, the portal
    is sent to it, ready or not.
- Timing, in AWS's words (two pages, not the same): "Your custom domain is online within
  five minutes, but it can take up to one hour to distribute your SSL certificate." and "New
  custom domains can take up to one hour to propagate."
- **Limit: 4 custom domains per Region in an account, not adjustable.** Dev would use 2, and
  a third during a rehearsal.
- Branding version is set per domain; the new domain is created with version 2, as the
  prefix domains are. The branding itself belongs to the app client and is not touched.
- For managed login version 2 the minimum TLS setting is `TLS_V1_2_2021`. Whether the
  locked `pulumi-aws` can set it is to be read when it is built.

## 4. The order of work

Three deploys and one rehearsal. None changes a migration.

**Deploy A: the certificate, and nothing else.**

- Adds the two config keys, the second certificate, its two validation records and its
  waiter.
- **Its preview should show:** 1 certificate, 2 Route 53 records and 1 validation waiter to
  create; nothing to update or replace; new stack outputs. A user pool, a distribution or an
  app client on any line: stop.
- Nothing a user can see changes.

**The rehearsal, on the replica pool** (section 9). It settles what AWS's pages do not say,
before a deployed pool is touched.

**Deploy B: the switch.** Done when nobody else is signing in.

- For each pool: the custom domain (created beside the prefix domain, which stays for now),
  and the alias record for it.
- In the same update: the portal's `config.json` (`loginUrl`), the content security policy
  (`connect-src`), and the invitation's new sentence (section 11).
- **Its preview should show:** 2 user pool domains and 2 alias records (4 if AAAA records
  are added as for the portal) to create; to update: the response headers policy, the
  `config.json` object, **both user pools in place** (`~adminCreateUserConfig`, the
  invitation), the isolation function and its image, and whatever else the changed files
  rebuild. No prefix domain deleted. **The word `replace` on a user pool or on an existing
  user pool domain: stop.**
- **Known effect: sign-in on dev may fail for up to an hour after it**, until Cognito has
  distributed the certificate. Sessions already open carry on.
- Then: `check_deployment.py` and the isolation run with their new checks, and the owner's
  invite test, which is the proof of the authenticator's name.

**Deploy C: the old sign-in addresses go** (a day or more after B is verified).

- Deletes the two prefix domains and their config keys, and takes the two
  `amazoncognito.com` sources out of what the program knows.
- **Its preview should show:** 2 user pool domains to delete, and nothing about a pool.
- Optional, in C or apart: a rule that closes the CloudFront address (section 6).

**For production, later, not for dev:** the portal could be given its sign-in addresses from
`config.json` and not from the discovery document, so that the switch happens when we say
and not when the domain is created. A small portal change; not proposed now.

## 5. Hand steps at Squarespace

- **None for dev.** The four NS records for `dev` were added on 2026-11-23 and answer today.
- For a later zone (production), the same once: at Squarespace, in the DNS settings of
  `assayinsights.ai`, four records, each **Host** the zone's first label (for
  `dev.assayinsights.ai` it was `dev`), **Type** `NS`, **Data** one of the four values that
  `pulumi stack output name_servers --cwd infra --stack <stack>` prints. Never a DS record
  for that host: the parent zone is signed and the delegation is deliberately not.
- If production is to use the bare `assayinsights.ai`, that is a different decision (the
  whole domain's DNS would leave Squarespace). Not proposed here.

## 6. Everything that names the addresses, and what changes

| Where | Today | Change |
| --- | --- | --- |
| App clients' callback and sign-out addresses (`auth.py`) | `https://<portal host>/auth/callback`, `https://<portal host>/` | None: the portal's hosts do not change |
| Portal `config.json`, `loginUrl` (`edge.py`) | Built from the prefix and the Region | The pool's sign-in host from config (B) |
| Content security policy, `connect-src` (`edge.py`) | `'self'`, the Cognito API, the two prefix addresses, S3 | The two sign-in hosts in place of the two prefix addresses (B). Two of our names in, two of AWS's out |
| API cross-origin rules | None exist: the API is same-origin behind CloudFront | None |
| Tenant buckets' CORS (`UPLOAD_ORIGINS`) | The tenant portal host | None; no tenant stack run |
| Web ACL | On the portal's distribution; no rule names a host | None needed. Optional host rule, below |
| Invitation emails (`invitation.py`) | Link to the portal; step 2 says an app is set up | Step 2 gains one sentence with the pool's sign-in host (B). Both pools update in place |
| The API | Verifies tokens against the pool's issuer, which is not the sign-in address | None. AWS: the issuer is `https://cognito-idp.<Region>.amazonaws.com/<pool ID>` |
| `check_deployment.py` | Reads no sign-in address | New, read-only: each pool's custom domain exists, is active, uses the stack's certificate, and its name resolves; after C, no prefix domain |
| The Cognito checks (`cognito_clients.py`) | The invitation check takes the portal host from the client's callback address | It also takes the sign-in host, from the pool's own record of its custom domain. New checks: each pool's domain is the stack's, at version 2; the discovery document names it |
| Portal code and tests | Read `loginUrl`; tests use `example.test` names | None |
| Stack outputs `tenant_login_domain`, `platform_login_domain` | The prefix | The sign-in host |
| The portal's own MFA screen (`cognito.ts`) | Names its entry "Assay Insights" | None. It shows only where a pool leaves MFA optional |
| `scripts/ingest_check.py --host` | The portal host | None |

## 7. The old addresses

- **The two prefix addresses: go, in deploy C.** They cannot redirect (they are AWS's), and
  beside a custom address AWS calls them not fully functional.
  - Nothing we send names them: the invitation links to the portal.
  - **To know:** a deleted prefix can be taken by any AWS customer afterwards. Whoever took
    `assay-dev-tenant` would have a sign-in page at the old address, which only an old
    bookmark or an old authenticator entry's name points to. Keeping the prefix domains for
    ever would prevent it and leave two ways in. The owner's lean is one way in.
- **The CloudFront address of the portal** (`<id>.cloudfront.net`) has never been a way to
  sign in: Cognito accepts a callback only to our two hosts. It does still answer, and
  serves the portal's files and the API to a caller who already has a token.
  - **Optional, to make it one way in:** one rule in the portal's existing web ACL that
    blocks a request whose Host is not one of the two portal hosts. A narrowing. It costs
    what one WAF rule costs a month (about a dollar by AWS's WAF price list, **not read
    today**).
  - It is independent of the sign-in addresses and can be decided apart.
- **The two distributions Cognito makes** have addresses of their own too. They are AWS's;
  nothing of ours can be attached to them.

## 8. Permissions, each for decision

| # | What | Who |
| --- | --- | --- |
| 1 | `cognito-idp:CreateUserPoolDomain`, `DescribeUserPoolDomain`, later `DeleteUserPoolDomain`; `acm:RequestCertificate` and its reads; Route 53 record changes in the zone. **And `cloudfront:UpdateDistribution` on `*`**, which AWS documents for this: "Amazon Cognito initially uses your IAM permissions to configure the CloudFront distribution" | The deploying identity (the owner's administrator role). It holds all of them today; this is a new use, not a new grant |
| 2 | The sign-in certificate's private key is used by two distributions that AWS manages for Cognito | AWS, for the two pools |
| 3 | Two new public names, and their publication in Certificate Transparency logs. The admin sign-in name becomes findable there, as the admin portal's already is | Public |
| 4 | `DescribeUserPoolDomain`, read-only, in `check_deployment.py` and the isolation run | The owner's credentials |
| 5 | The rehearsal creates and deletes a custom domain on the replica pool, **and one alias record in the hosted zone, outside Pulumi**. The replica pool is already made and deleted outside Pulumi; a record in the protected zone would be the first of its kind | The owner's credentials, when the owner runs it |
| 6 | The content security policy admits two more hosts of ours (and, after C, two fewer of AWS's) | Browsers |
| 7 | Optional: the web ACL's host rule. A narrowing | - |

- **No deployed role changes.** No task, function, endpoint, bucket, key, queue or database
  grant is touched, and no tenant stack.
- Not proposed: a web ACL on the user pools themselves (AWS allows one per pool). Filed
  under pilot if wanted.

## 9. Cost, and sleep

| Item | A month |
| --- | --- |
| Cognito custom domains | Nothing. AWS: "There isn't a cost difference between the Amazon Cognito domain option and the custom domain option." |
| The certificate | Nothing. AWS: "Public certificates are available at no additional charge" |
| Route 53 | Nothing new. The zone is already paid for ($0.50); "Queries for Alias records are provided at no additional cost" for CloudFront |
| The optional WAF host rule | About $1 (not read today) |

- **Awake and asleep are the same: nothing, or about a dollar with the rule.**
- **Nothing new of ours runs during sleep.** The two distributions are AWS's and always on,
  so the sign-in pages answer asleep exactly as the prefix addresses do today.

## 10. The rehearsal, and how long Cognito takes

- **It can be rehearsed on the replica pool**, with a third name. Nothing AWS states ties a
  name to more than "one user pool" at a time, and the limit of 4 leaves room for one.
- **What it needs:** a rehearsal name (for example `signin-check.dev.assayinsights.ai`) as a
  third exact name on the sign-in certificate, from deploy A. A script the owner runs
  (as `run_isolation.py --replica-only` is run), which makes the replica pool with a client
  and the default branding, gives it the custom domain, writes the alias record, waits, and
  afterwards deletes the domain, the record and the pool.
- **What it would show, by name:**
  1. Cognito accepts a custom domain whose parent's address record is an alias to
     CloudFront. (AWS's own steps for the parent say "**Alias**: Don't enable" and "the
     value of the record doesn't matter". Whether an alias counts is **not stated**.)
  2. How long until the domain reads active and its page answers over HTTPS: the real
     figure for the "up to an hour".
  3. That the discovery document names the custom address as soon as it exists, as quoted
     in section 3. This is what decides deploy B's known effect.
  4. That a user who set up an authenticator app before the domain existed signs in
     afterwards with the same app (section 12).
  5. **The authenticator entry's name**, seen by the owner: sign in to the replica's page as
     a made-up invited user and scan the code. If it is not the custom address, **stop: the
     custom address does not fix what the owner saw**, and deploy B is pointless as a fix.
  6. How long a deletion takes, which AWS does not state.
- **Without a rehearsal** all six are first seen on the deployed pools. On dev that is
  survivable (test users only, and the prefix domains are still there to go back to).
- **How long:** five minutes to an hour to come up, by AWS's two statements. A certificate
  change later: "up to 1 hour". A deletion: not stated.

## 11. The authenticator entry

- **AWS states nothing about its name.** Not on the TOTP page, the MFA page, the managed
  login pages or `AssociateSoftwareToken`. And: "Currently, you can't modify the text that's
  displayed on your managed login pages".
- **What is known:** the owner saw the pool's `amazoncognito.com` sign-in address there on
  2026-12-18. **That it will show the custom address is an inference from that, not a
  documented fact.**
- **No check can read it.** The API hands out only the secret; the name is put into the QR
  code by Cognito's page. Reading it would mean driving that page in a browser with a real
  sign-in, which no check here does.
- **So the owner's test is the proof**: on the replica in the rehearsal, or on a fresh
  invitation after deploy B.
- It will read `signin.dev.assayinsights.ai`, not "Assay Insights". Nothing documented sets
  other words (recorded on 2026-12-14).

## 12. The invitation's new sentence

- Step 2 of both invitations gains, after its present words:
  `Your app will list it as "<that pool's sign-in host>". Most apps let you rename it to
  Assay Insights.`
- The host comes from config, through the same function that writes the rest. The module
  still holds no address (its own test stays).
- The rule that nothing follows a placeholder on its line is not touched: the sentence is in
  step 2, and holds neither placeholder.
- **It goes in with deploy B and not before**, and only in the words the rehearsal or the
  first test bears out: a sentence that names the wrong entry would be worse than none.
- Emails already sent do not have it.

## 13. Existing assertions that would change (none is changed)

| # | Where (`tests/unit/`) | Is | Would be |
| --- | --- | --- | --- |
| 1 | `test_infra_edge.py`, `test_csp_allows_scripts_only_from_the_portal` | `connect-src` is `'self'`, the Cognito API, `https://a.auth.us-east-1.amazoncognito.com`, `https://b.auth...`, S3 | The two sign-in hosts in place of the two prefix addresses |
| 2 | The same file, `test_portal_bucket_is_private_and_read_only_by_the_distribution` | `loginUrl` starts `https://t-login.auth.` | `loginUrl` is `https://<the tenant sign-in host>` |
| 3 | The same file, `test_portal_config_lists_both_pools` | `"loginUrl": "https://d2.auth.us-east-1.amazoncognito.com"` | The sign-in host given to it |
| 4 | `test_infra_auth_api.py`, `test_managed_login_domains_and_branding` | One domain a pool, `domain == prefix`, version 2 | B: two a pool (the prefix, and the sign-in host with the certificate). C: the sign-in host alone |
| 5 | The same file, `_assert_only_the_invitation` (both pool tests) | The three fields for the portal host and 7 days | And the pool's sign-in host |
| 6 | The same file, `test_auth_config_rejects` (C) | The prefix rules | The sign-in host rules; the prefix cases go with the prefix |
| 7 | `test_invitation.py`, `test_the_words_are_the_owners` | Step 2's two lines as read | And the new sentence |
| 8 | The same file, `test_each_pool_invites_to_its_own_portal_with_its_own_days`, and every call of `write(sign_in_url, days)` | Two arguments | Three: and the sign-in host |
| 9 | `test_cognito_invitation_checks.py` | `_pools_invitation(pool, client, write) == write("https://portal.example.test/", 5)` | With the sign-in host the pool reports |
| 10 | The Cognito checks' count | 54 (and 31 for `--replica-only`) | More, by the new checks: the number is read from the code when it is built |

- Unchanged with a second certificate: `test_dns.py` (with one certificate of four names,
  `[domain, *sans] == HOSTS` changes).
- Unchanged: every portal test (they use `example.test` names), the callback and sign-out
  assertions, the tenant bucket CORS tests.
- Test setup to extend, no assertion: the mocks for the new domain's distribution target
  and the second certificate; the stand-in configs' two new keys.

## 14. Sessions and existing users

- **Nobody has to set up an authenticator app again.** The app's secret is kept with the
  user in the pool, and neither a user nor the set-up calls name a sign-in address. AWS does
  **not state** this for adding a domain; the rehearsal's fourth check shows it.
- **Existing entries keep the name they have.** An app stores the name at set-up, so a user
  who set up before the switch still sees the `amazoncognito.com` address (or "Assay
  Insights", for those who set up on the portal's own screen) until they rename it or set up
  again.
- **Passwords, users and the tokens' issuer do not change.** The API needs no new key set
  and no redeploy for it.
- **Open sessions.** A tab that was open before deploy B keeps refreshing at the prefix
  address, which still exists. After deploy C such a tab's next refresh fails once and
  shows "Your session has ended. Sign in again to continue." A session lasts 8 hours at
  most, so a day between B and C leaves none.
- **The sign-in page's own session** belongs to its address. The portal already goes through
  the sign-out address before every sign-in, so nobody is let in without a password and a
  code either way.
- **Invitations not yet used** still work: the temporary password is the pool's.

## 15. For the owner's decision

1. Go ahead at all, given that the zone and the portal's addresses are already ours.
2. A second certificate (proposed), or one certificate of four names.
3. The rehearsal on the replica first (proposed), with its one record written outside
   Pulumi, or straight to the deployed pools.
4. The prefix addresses: delete in deploy C (proposed), or keep them parked.
5. The web ACL's host rule for the CloudFront address: yes, no, or later.
6. The invitation's sentence, as worded, once the entry's name is seen.
7. An hour of possibly failing sign-in on dev at deploy B: accepted, or the portal change
   that avoids it first.
