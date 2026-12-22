# Proposal: the authenticator entry's name (2026-12-19)

**Built on 2026-12-21 for the tenant pool** (the set-up page and its set-up-only client;
CLAUDE.md, "Start here"). The platform pool keeps option 1.

**Corrected on 2026-12-20: there is a third way, and the owner chose it** (the tenant pool
only; section 7, at the end). Where sections 1 and 5 below say "two ways, and no third",
that holds for Cognito's own page only.

**Decided by the owner on 2026-12-19: option 1, for both pools.** Step 2 of both
invitations says what the app will list (the pool's sign-in host, followed by a long ID) and
that most apps let it be renamed; built the same day (CLAUDE.md, "Start here"). Option 2 is
not built. What follows is the proposal as it was written for the owner's
decision after the invite test of 2026-12-19, where the entry read
`signin.dev.assayinsights.ai: <the user's pool username, a UUID>`. The owner wants
"Assay Insights: <email>", as the portal's own set-up screen writes it.

What was read for it, all on 2026-12-19 and all read-only: AWS's pages (quoted where a
sentence matters; each quotation was checked against the saved page), and the repository on
`build-step-7`. No AWS call was made for it, and no billed call.

## 1. Why the entry reads as it does, and what can change it

- **Cognito's own page writes the name, and nothing documented changes it.**
  - AWS says only: "Amazon Cognito prompts your user to choose an MFA method, displays a QR
    code to set up their authenticator app, and verifies their MFA registration."
  - The API hands out the secret alone (`AssociateSoftwareToken`: "A unique generated shared
    secret code that is used by the TOTP algorithm to generate a one-time code."). A name
    exists only where an app draws its own QR code: "Your app presents the user with the
    private key, or a QR code that you generate from the private key."
  - The text of the pages: "You can't modify or localize text in the branding editor."
  - The branding settings have no key for MFA, TOTP, a QR code or an issuer (the settings
    schema was searched). `FriendlyDeviceName` on `VerifySoftwareToken` is "A friendly name
    for the device that's running the TOTP authenticator", and nothing ties it to the QR
    code.
- **No user attribute is documented to change it.** Not `preferred_username`, `email`,
  `name`, the pool's name, the app client's name or the domain.
- **What was seen, twice:** the first part is the address the page is served at
  (`amazoncognito.com` on 2026-12-18, our own name on 2026-12-19). The second part is the
  pool username.
- **The username is a UUID because the pools sign in by email** (`username_attributes`),
  and that is fixed when a pool is made: a pool cannot be replaced without losing its
  users. So the account part cannot be made the email on these pools by any setting.
- **No documented setting makes Cognito's page leave the set-up to the application while the
  pool requires MFA.** AWS: "When you set MFA to required in a user pool and a user signs in
  with managed login, Amazon Cognito prompts them to select an MFA method ... Managed login
  handles the collection of an email address or phone number and the setup of TOTP." And
  "Amazon Cognito managed login doesn't support custom authentication with custom
  authentication challenge Lambda triggers."
  - One page says something else, **and it is not what the invite tests showed**: "When
    your user pool requires TOTP for a user who has not configured it, your user receives a
    one-time access token that your app can use to activate TOTP MFA for the user." On both
    invite tests Cognito's own page did the set-up, straight after the new password. Not to
    be relied on.

**So there are two ways, and no third:** leave the set-up to Cognito's page and say what the
entry will read (option 1), or take the set-up back to the portal's own screen, which only
an optional pool allows (option 2).

## 2. Option 1: the pool as it is, and a sentence in the invitation

- **What changes:** step 2 of both invitations gains, after its present words:
  `Your app will list it as "<that pool's sign-in host>" followed by a long ID. Most apps let
  you rename it to Assay Insights.`
  - The host comes from stack config, through the function that writes the rest. The rule
    that nothing follows a placeholder on its line is not touched.
- **The preview:** both user pools updated in place (`~adminCreateUserConfig`), and the
  isolation function with its image if its checks change. Nothing else. A pool on a
  `replace` line: stop.
- **Existing assertions it would change** (numbers 5, 7, 8 and 9 of
  `proposals/sign-in-addresses.md`, section 13): the invitation's three fields in both pool
  tests, the words of step 2, `write(...)` taking the sign-in host, and the deployed
  invitation check.
- **What it does not do:** the entry still reads the address and a UUID. Emails already sent
  do not have the sentence.

## 3. Option 2: the tenant pool's MFA optional again, set-up on the portal's screen

### 3a. What changes, and the preview

- One line of stack config: `tenantMfaRequired: "false"`.
- **The preview: 1 to update**, `assay-dev-auth-tenant-pool`
  (`~ mfaConfiguration: "ON" => "OPTIONAL"`), in place, and one output
  (`tenant_mfa_required: true => false`). The way there was rehearsed on the replica pool on
  2026-12-14 (its seventh check). `replace` on that line, or a second resource: stop.
- No program code has to change for it to work: everything below exists and ran this way
  until 2026-12-14.
  - Cognito's page: "When you set MFA to optional in a user pool, managed login doesn't
    prompt users to set up MFA, but it does prompt users for an MFA code when they have a
    preferred MFA method."
  - The pre-token trigger asks the pool first. For a pool that does not require MFA, the
    user's own setting decides the `mfa` claim.
  - The API refuses a tenant token without the claim, and the portal then shows its set-up
    screen, whose QR code reads "Assay Insights: <email>".
- **Three things I would build with it, each small** (section 3g says why): the first sign-in
  made complete only by a session that passed MFA; a test that exactly five routes admit a
  session without MFA; and, if the owner wants it, an audit row when a user's MFA is found
  switched off.

### 3b. What a session issued after the password alone can and cannot do

Such a session exists in two cases: a new user before set-up, and a user whose MFA is off
(reset by an admin, or switched off by themselves). Its access token has `mfa: false`.

**At our API** (one dependency decides it, `security.require`; only `AnySignedIn` passes
`allow_without_mfa`):

| Endpoint | Allowed | What it gives |
| --- | --- | --- |
| `GET /api/me` | Yes | The user's own name, email, role, the tenant's display name, and `mfa_required: true` |
| `POST /api/auth/session-started` | Yes | Writes the user's own `session_started` audit row. **Today it also makes an invited user Active** (3g) |
| `POST /api/auth/signed-out` | Yes | Writes the user's own `sign_out` row |
| `POST /api/auth/password-changed` | Yes | Writes the user's own `password_changed` row |
| `POST /api/auth/mfa-enabled` | Yes | Writes `mfa_enabled`, and only if Cognito itself says the user's authenticator app is on |
| Every other route, tenant and admin | **No**: 403 `mfa_required` | Nothing: no document, batch, upload link, PDF link, user list, setting, profile or answer |

- **What proves it today:** `test_tenant_user_without_mfa_gets_me_but_nothing_else` and
  `test_me_for_a_tenant_user` (`test_api_routes.py`),
  `test_a_tenant_admin_without_mfa_reaches_no_step5_route` (every tenant-admin route of step
  5), and the refusal in `test_api_first_sign_in.py`.
- **What is not proven by a test today: that the list above is complete.** It follows from
  the code (one flag, used in one place). With option 2 that list becomes the control, so a
  test should walk every route of the application and fail unless exactly those five admit a
  session without MFA. Proposed with the option.

**At Cognito, directly, with the same access token** (it carries
`aws.cognito.signin.user.admin`, as every portal token does; AWS's own list of
"Token-authorized user operations"):

| Operation | Effect for such a session |
| --- | --- |
| `GetUser` | Reads the user's own attributes |
| `UpdateUserAttributes` | Only `name`: the app client may write nothing else (checked against Cognito in the isolation run) |
| `ChangePassword` | With the present password. The same holder already has the password |
| `AssociateSoftwareToken`, `VerifySoftwareToken`, `SetUserMFAPreference` | **Sets up an authenticator app. This is the set-up itself** |
| `GlobalSignOut`, `RevokeToken` | Ends the user's own sessions |
| `DeleteUser` | **Deletes the user's own Cognito account.** True of every session today, with or without MFA |
| Device and passkey operations | Not in use: the program configures neither device tracking nor passkey sign-in on a pool |

- **So whoever holds the password alone, of a user with no authenticator app, can set up
  their own app and is then fully in.** That is so today too: with the pool requiring MFA,
  Cognito's page offers the same set-up to whoever enters the password. The first set-up
  rests on the invitation's temporary password in both options.
- **The difference is the user who already has an app** (3c).
- No tenant content is reachable from Cognito's API at all.

### 3c. Can a user turn their own MFA off, and what follows

- **In an optional pool: yes, with their own access token.** AWS: "To deactivate TOTP MFA for
  your user, call SetUserMFAPreference to modify your user to use no MFA".
- **In a pool that requires MFA: no.** AWS: "You can't turn off TOTP MFA for any of your
  users when MFA is required in your user pool; you can only set the type that your user
  prefers."
- The portal offers no such button. The call is Cognito's own, open to anything that holds
  the user's access token: the user with a browser's developer tools, or a script running in
  their session.
- **What follows:**
  1. The open session carries on until its token expires. At its next refresh the trigger
     reads the setting, the claim becomes `mfa: false`, and the API refuses everything but
     the five routes.
  2. From then on **the password alone signs in**, and whoever signs in is offered the
     set-up. Until the real user sets up again, the account is protected by its password
     only.
  3. **We would not be told.** No Cognito trigger runs for it and no audit row is written.
     CloudTrail records the call (`SetUserMFAPreference`), as it did on 2026-12-14.
- So under option 2 "every tenant user has MFA" is true only for users who have not switched
  it off, and an attacker who gets one access token (60 minutes) can remove the second
  factor for good. Under the pool's own requirement neither is possible.

### 3d. What a new user sees at first sign-in

1. The invitation, as today. Follow the link, choose Sign in.
2. Cognito's page at the tenant sign-in host: email and temporary password, then a new
   password. **No set-up page.**
3. Back at the portal: "Set up multi-factor authentication", signed in as their email.
   "Set up authenticator" shows a QR code. **The app names the entry
   "Assay Insights: <their email>".**
4. Enter the code: "Multi-factor authentication is on. Sign in again to continue."
5. Sign in again: email, password and a code. The portal opens.

One sign-in more than today, where the code entered on Cognito's page lets the user straight
in.

### 3e. Users who set up on Cognito's page

- A set-up made on Cognito's page is not listed as the user's setting (found on 2026-12-14:
  that page never calls `SetUserMFAPreference`). Every tenant user who set up since
  2026-12-14 is such a user.
- With the pool optional again the trigger reads `mfa: false` for them. **Each meets the
  portal's set-up screen at the next sign-in and sets up once more.** The new set-up replaces
  the old one (AWS: "Amazon Cognito disassociates the existing software token when your user
  verifies a new one"), so the old entry gives codes that are refused and should be deleted
  from the app. The new entry reads "Assay Insights: <email>".
- **Not known: whether Cognito's page asks such a user for a code before that.** AWS's page
  says two things: a code is asked for when "One MFA factor is set as preferred", and "If
  they have set up TOTP, prompt for TOTP MFA". The replica pool can show it.
- On dev these are test users only. Before real users, the same step can be spared them by
  an administrator's call that lists their setting (`AdminSetUserMFAPreference`): a new
  permission, and their entry would keep its present name.

### 3f. Checks and existing assertions that would change

| Where | Is | Would be |
| --- | --- | --- |
| `infra/Pulumi.dev.yaml` | `tenantMfaRequired: "true"` | `"false"` |
| `tests/unit/test_tenant_mfa_switch.py`, the dev stack's line | `config["assay-platform:tenantMfaRequired"] == "true"` | `== "false"`; the file's words about the switch being on |
| The isolation run, "tenant pool: MFA is as the stack says" | expects `ON` | expects `OPTIONAL` (it follows the stack's output; no code change) |
| The isolation run, the deployed trigger's check | `mfa:true` for a pool that requires MFA | `mfa:false` for a user that does not exist (it follows the same output) |
| The Cognito checks' count | 60 | 60, unless the checks of 3g are added |
| The replica's eight invited-user checks | Rehearse a pool that requires MFA, and the way back | Unchanged: both directions are already rehearsed |
| `test_api_first_sign_in.py` | A valid token completes the first sign-in | With 3g: only a token with `mfa: true` does |
| The portal's rendered checks (`mfa.e2e.ts`) | Both cases, the set-up screen and none | Unchanged |

The exact list comes from a build, shown before anything is changed.

### 3g. What I would add, so that the API's rule can carry the weight

1. **The first sign-in.** `POST /auth/session-started` makes an invited tenant user Active on
   the strength of a valid token, "because Cognito issues none before ... an authenticator
   app is set up" (2026-12-14). In an optional pool that is no longer so: a user who set a
   password and never set up an app would show Active. It should require `mfa: true`.
2. **A test of the five routes** (3b).
3. **The claim says "this user has an app", not "this session entered a code".** In an
   optional pool the trigger can know nothing else. The gap it leaves: a session that began
   with the password alone, and whose holder then set up an app, gets `mfa: true` at its next
   refresh without signing in again. The portal does send the user to sign in again; the
   token does not force it.
   - **AWS now documents a claim that says what a session really did**: "Amazon Cognito adds
     the acr and amr claims to access tokens and ID tokens", `amr` being "an array of strings
     that indicates the authentication methods that the user completed, for example
     ["pwd", "otp", "mfa"]", kept through a refresh, and not changeable by any trigger. The
     API could require `mfa` in `amr` and stop trusting the trigger for it.
   - **Not known whether our pools have it:** "Authentication levels with ACR and AMR claims
     is rolling out gradually. This feature might not yet be available to your user pool."
     Only a real token shows it. The replica pool's sign-in in the isolation run could read
     its own token and say, at no cost.

### 3h. The platform pool

**It should stay required, whichever option the tenant pool takes.**

- It is the pool whose users can add tenants and read every tenant's audit history. Its
  users are few and are staff.
- Its sign-in has never used the portal's set-up screen, so option 2 would be new behaviour
  there, not a return to an earlier one.
- The cost of staying is the entry's name for a handful of people, who can rename it once.

## 4. How each option reads as SOC 2 evidence

| | Option 1: the pool requires MFA | Option 2: the pool leaves it optional, the API requires it |
| --- | --- | --- |
| The control, in a sentence | "The identity provider refuses to issue a token to a tenant user without a second factor" | "The identity provider may issue a token without a second factor; our API refuses such a token everything but five routes, and our portal makes the user set one up" |
| Where it is enforced | In Amazon Cognito, a service inside AWS's own SOC 2 report | In our code: a Lambda trigger that writes the claim, and the API's rule that reads it |
| The evidence | One setting (`MfaConfiguration: ON`), read from the deployed pool on every wake | The same read (now `OPTIONAL`), the trigger's code and tests, the API's code and tests, the list of exempt routes |
| What an auditor has to test | That the setting is on, and that nobody but the deploying identity can change it | The setting, and then our own control: every route, the claim's meaning, the exempt routes, what the trigger does when a lookup fails |
| Can a user weaken it | No | Yes: their own MFA, with their own token, with no record of ours (3c) |
| A token without a second factor | Never exists | Exists at every first sign-in and after every reset; limited to five routes |
| "The session passed MFA" | True of every token, by the provider | Inferred from a user setting, until `amr` is available and used |
| Enrolment in our audit history | No row (CloudTrail only): the known limit of 2026-12-14 | A row, `mfa_enabled`, written by the portal's screen |
| Exceptions to explain | None | The five routes, the self-service switch, the first-session gap |

- **Option 1 is the shorter story and the stronger one.** The control is a provider setting
  with configuration evidence.
- Option 2 can be defended as a compensating control, and it gains the enrolment row. It
  needs more words in the system description, more tests kept alive, and one accepted
  weakness (3c) written down.

## 5. Recommendation

**Option 1, for both pools.**

- The whole gain of option 2 is the entry's name in a list the user sees for a second at
  each sign-in. Its price is the control itself moving from the identity provider into our
  code, a second factor that its holder (or a stolen token) can switch off unseen, and one
  more sign-in for every new user.
- The entry already reads our own domain, not AWS's, since 2026-12-19. What is left is the
  UUID after it, and a sentence in the invitation tells the user what to expect and that it
  can be renamed.
- The owner's time on this was spent making MFA the pool's own rule (2026-12-13 and
  2026-12-14). Option 2 undoes that for a label.

**If the owner still prefers option 2:** tenant pool only, with the three additions of 3g,
`amr` read from a real token first, and 3c recorded as an accepted limit. Then the name
would be exactly "Assay Insights: <email>".

**A wording for option 1's sentence**, from what the entry really reads:
`Your app will list it as "signin.dev.assayinsights.ai" followed by a long ID. Most apps let
you rename it to Assay Insights.` (The host is each pool's own, from stack config.)

## 6. For the owner's decision

1. Option 1 or option 2 for the tenant pool.
2. With option 1: the sentence as worded, in its own head.
3. With option 2: the three additions of 3g, and whether the replica should first show
   whether our pools have the `amr` claim and what an optional pool asks of a user who set up
   on Cognito's page.
4. The platform pool: stay required (recommended).

## 7. The third way (owner, 2026-12-20): the pool stays required, and the first sign-in is made on the portal's own screen

- **AWS documents it for a pool that requires MFA.**
  - InitiateAuth, on the `MFA_SETUP` challenge: "To set up time-based one-time password
    (TOTP) MFA, use the session returned in this challenge from `InitiateAuth` or
    `AdminInitiateAuth` as an input to `AssociateSoftwareToken`. Then, use the session
    returned by `VerifySoftwareToken` as an input to `RespondToAuthChallenge` or
    `AdminRespondToAuthChallenge` with challenge name `MFA_SETUP` to complete sign-in."
  - The TOTP page: "Amazon Cognito doesn't issue one-time tokens to an
    administrator-created user who signs in with the InitiateAuth or AdminInitiateAuth API
    operations. After your user succeeds in the challenge to set their initial password, or
    if you set a permanent password for the user, Amazon Cognito immediately challenges
    the user to set up MFA."
  - So the sentence section 1 distrusted ("one-time access token") is about managed login
    and self sign-up; the same page says the API path is challenged at once.
- **Decided:** the tenant pool only; the plain password flow (`USER_PASSWORD_AUTH`), which
  needs no cryptography in the browser and sends the temporary password over TLS to
  Cognito, where Cognito's own page sends it; on a second app client used for set-up
  only.
- **The control, beside section 4's two:** "The identity provider refuses to issue a
  token to a tenant user without a second factor; a new user enrols that factor on our
  screen through the provider's API, which issues nothing until the code is verified."
  The evidence is option 1's, and one more app client to describe.
- **What it widens** (for decision again with Head B, when it is built): a sign-in flow
  that anyone can call at Cognito's API for that one client, with Cognito's own limits
  (the lockout wording is in CLAUDE.md, with Head A). It gives a set of credentials
  nothing Cognito's page does not; it can be scripted.
- **Built so far:** the rehearsal on the replica pool (Head A). Head B (the deployed
  client, the portal's screen, the invitation's link and words) waits for the owner's run
  of `--replica-only`.
- **What a user who does not follow the invitation's link gets:** Cognito's own set-up,
  and an entry that reads the sign-in host and a long ID, as today. The same after an
  admin's reset, unless the user takes the portal's set-up screen.
