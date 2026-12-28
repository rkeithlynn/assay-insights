/**
 * The rendered portal, signed in, with a stand-in API (build step 5).
 *
 * The real production build (`vite build`) is served by `vite preview`; nothing here runs
 * against AWS. `/config.json` and every `/api/*` call are answered by Playwright, every other
 * request is refused, and the user is signed in by putting a stored oidc-client-ts user into
 * sessionStorage, exactly where the portal keeps it after a real sign-in. The tokens are
 * placeholders: the portal never reads them, and the API that would is not here.
 *
 * The two hosts are two origins of the same server, so each has its own sessionStorage and
 * the portal picks the pool from the host, as it does behind CloudFront: the tenant portal is
 * `localhost`, the admin portal `127.0.0.1`.
 */

import type { BrowserContext, Page, Route } from "@playwright/test";

export const PORT = 4173;
export const HOSTS = { tenant: `localhost:${PORT}`, admin: `127.0.0.1:${PORT}` } as const;
const REGION = "us-east-1";
const POOLS = {
  tenant: {
    userPoolId: "us-east-1_TENANTPOOL",
    clientId: "tenantclient",
    loginUrl: "https://tenant.auth.example.test",
    setupClientId: "tenantsetupclient",
  },
  platform: { userPoolId: "us-east-1_PLATFORMPOOL", clientId: "platformclient", loginUrl: "https://admin.auth.example.test" },
} as const;

export type Persona = "tenant-admin" | "tenant-user" | "master-admin" | "master-user";

const TENANT_ID = "00000000-0000-4000-8000-0000000000a1";
const PLATFORM_ID = "00000000-0000-4000-8000-0000000000e1";
const HAIKU = "00000000-0000-4000-8000-00000000c001";
const SONNET = "00000000-0000-4000-8000-00000000c002";
const OPUS = "00000000-0000-4000-8000-00000000c003";

export function hostFor(persona: Persona): string {
  return persona.startsWith("tenant") ? HOSTS.tenant : HOSTS.admin;
}

function me(persona: Persona, mfaRequired: boolean) {
  const tenant = persona.startsWith("tenant")
    ? { id: TENANT_ID, name: "Infinity Loans" }
    : { id: PLATFORM_ID, name: "Assay Insights, LLC" };
  return {
    mfa_required: mfaRequired,
    pool: persona.startsWith("tenant") ? "tenant" : "platform",
    role: persona,
    tenant,
    user: { id: "00000000-0000-4000-8000-0000000000u0", name: "Ada Lovelace", email: "ada@example.test" },
  };
}

const ROLES = ["tenant-admin", "tenant-user"] as const;
const STATUSES = ["active", "active", "invited", "disabled"] as const;
const USERS = Array.from({ length: 9 }, (_, i) => ({
  id: `00000000-0000-4000-8000-0000000001${String(i).padStart(2, "0")}`,
  name: `User Number ${i + 1}`,
  email: `user${i + 1}@example.test`,
  role: ROLES[i % 2],
  status: STATUSES[i % 4],
  last_sign_in_at: i % 4 === 2 ? null : "2026-11-24T15:04:05Z",
}));

const TENANTS = [
  { id: PLATFORM_ID, name: "Assay Insights, LLC", kind: "platform", status: "active", users: 2, documents: 0 },
  { id: TENANT_ID, name: "Infinity Loans", kind: "business", status: "active", users: 9, documents: 120 },
  { id: "00000000-0000-4000-8000-0000000000a2", name: "Isolation Test A", kind: "business", status: "active", users: 1, documents: 0 },
  { id: "00000000-0000-4000-8000-0000000000a3", name: "Isolation Test B", kind: "business", status: "suspended", users: 1, documents: 0 },
  { id: "00000000-0000-4000-8000-0000000000a4", name: "Northwind Credit", kind: "business", status: "failed", users: 0, documents: 0 },
].map((t) => ({ ...t, created_at: "2026-11-23T10:00:00Z" }));

const CATALOG = [
  { id: HAIKU, name: "Claude Haiku", profile_id: "us.example.haiku", jobs: ["ingest", "query", "summary"], price_in: "1.000000", price_out: "5.000000" },
  { id: SONNET, name: "Claude Sonnet", profile_id: "us.example.sonnet", jobs: ["ingest", "query"], price_in: "3.000000", price_out: "15.000000" },
  { id: OPUS, name: "Claude Opus", profile_id: "us.example.opus", jobs: ["query"], price_in: "15.000000", price_out: "75.000000" },
];
// The catalog as a master role is answered with it (the catalog deploy): each model also says
// whether its tool is marked strict, and one has a long-prompt threshold. A tenant's own
// Settings is answered with neither.
const ADMIN_CATALOG = CATALOG.map((model) => ({
  ...model,
  strict_tools: model.id !== SONNET,
  long_prompt_tokens: model.id === SONNET ? 100000 : null,
}));

// Long, realistic addresses and the longest action names: the table must still fit at 1280 px.
// Actor addresses up to about 33 characters (the longest here) fit at 1280 px on one line; a longer
// target wraps.
const ACTORS = ["compliance@northwindcredit.com", "alexandra.richardson@infinity.com", "ada@example.test"];
const LONG_EMAILS = [
  "alexandra.richardson-whitfield@infinityloans.example",
  "operations.compliance.team@northwindcredit.example",
  "ada@example.test",
];
const AUDIT_EVENTS = Array.from({ length: 12 }, (_, i) => ({
  id: `00000000-0000-4000-8000-0000000002${String(i).padStart(2, "0")}`,
  at: new Date(Date.UTC(2026, 10, 24, 15, 59 - i)).toISOString(),
  tenant_id: TENANT_ID,
  tenant_name: i % 3 === 1 ? "Assay Insights, LLC" : "Infinity Loans",
  actor_email: i % 5 === 4 ? null : (ACTORS[i % 3] ?? null),
  actor_role: i % 5 === 4 ? null : "tenant-admin",
  category: i % 2 ? "auth" : "user",
  action: ["temporary_password_accepted", "session_started", "models_available_changed", "mfa_enabled"][i % 4],
  target_type: "user",
  target_id: USERS[i % 9]?.id ?? null,
  target_label: LONG_EMAILS[(i + 1) % 3] ?? null,
  outcome: "success",
  detail: { pool: "tenant" },
  ip_address: "198.51.100.7",
  user_agent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/142.0",
}));

// Build step 6: an open batch, ingestion history for both views. Long names on purpose: the
// tables must still fit at 1280 px.
const BATCH_ID = "cfd08356-aac4-4dfe-a3f5-0000000003b1";
// Realistic IDs: the table shows each one's first 8 characters.
const DOC = (i: number) => `${(0x3f2d2180 + i * 0x1111).toString(16)}-2e99-4991-8cee-0000000004${String(i).padStart(2, "0")}`;
const batchFile = (i: number, name: string, kind: "pdf" | "companion", status: string, extra = {}) => ({
  id: `00000000-0000-4000-8000-0000000005${String(i).padStart(2, "0")}`,
  name,
  kind,
  size_bytes: kind === "pdf" ? 2_400_000 + i * 1000 : 812,
  status,
  error_code: null,
  errors: [],
  matched: false,
  document_id: kind === "pdf" ? DOC(i) : null,
  registered_at: "2026-11-24T15:00:00Z",
  scanned_at: status === "registered" ? null : "2026-11-24T15:01:00Z",
  ...extra,
});
const BATCH = {
  id: BATCH_ID,
  name: "October applications, Atlanta branch",
  status: "open",
  opened_by: "Ada Lovelace",
  mine: true,
  opened_at: "2026-11-24T14:55:00Z",
  closed_at: null,
  closes_by: "2026-11-25T14:55:00Z",
  pdf_count: 4,
  files: [
    batchFile(1, "smith-package-final-signed-2026-10-28.pdf", "pdf", "clean", { matched: true }),
    batchFile(2, "smith-package-final-signed-2026-10-28.json", "companion", "clean", { matched: true }),
    batchFile(3, "jones-application.pdf", "pdf", "clean"),
    batchFile(4, "garcia-package.pdf", "pdf", "clean", { matched: true }),
    // Every problem at once (owner decision A2).
    batchFile(5, "garcia-package.json", "companion", "invalid", {
      matched: true,
      error_code: "companion_invalid",
      errors: [
        { code: "tenant_mismatch", key: "TenantID" },
        { code: "must_be_a_date", key: "CreateDate" },
        { code: "must_be_a_whole_number", key: "LoanTerm" },
      ],
    }),
    batchFile(6, "eicar-test.pdf", "pdf", "infected", { error_code: "threats_found" }),
    // On hold, with its reason and what to do.
    batchFile(7, "password-protected-statement.pdf", "pdf", "unsupported", { error_code: "scan_unsupported" }),
  ],
  // Only the rejected companion file stands in the way, so Close opens its dialog.
  problems: [{ file_id: "00000000-0000-4000-8000-000000000505", code: "companion_invalid" }],
};
const DOC_STATUSES = ["ready", "processing", "duplicate", "quarantined", "on_hold", "failed", "needs_review", "scanning"];
const DOCUMENTS = Array.from({ length: 10 }, (_, i) => ({
  id: DOC(i),
  received_at: new Date(Date.UTC(2026, 10, 24, 15, 50 - i)).toISOString(),
  batch_id: BATCH_ID,
  batch_name: i % 2 ? "October applications, Atlanta branch" : "Weekly upload",
  file_name: i % 3 ? `application-package-${i}.pdf` : "smith-package-final-signed-2026-10-28-with-cosigner.pdf",
  page_count: 12 + i,
  size_bytes: 2_400_000 + i * 150_000,
  has_companion: i % 2 === 0,
  status: DOC_STATUSES[i % DOC_STATUSES.length],
  error_code: i % 8 === 4 ? "pdf_encrypted" : null,
  forms_found: i % 4,
  completed_at: i % 8 === 1 ? null : new Date(Date.UTC(2026, 10, 24, 15, 52 - i)).toISOString(),
  duration_seconds: i % 8 === 1 ? null : 120 + i,
  uploaded_by: "Alexandra Richardson-Whitfield",
  // The attempt the row shows, and why it needs review, if it does (codes).
  attempt: 1,
  review: DOC_STATUSES[i % DOC_STATUSES.length] === "needs_review" ? ["ungrounded_value", "pages_unread", "page_text_truncated"] : [],
  // Every third document has an envelope type (owner, 2026-12-22); the others have no such key.
  ...(i % 3 === 1 ? { envelope_type: { id: "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1c", code: "ELOAN", title: "Loan packet" } } : {}),
}));
const EVENTS = [
  { step: "scan", status: "clean", at: "2026-11-24T15:01:00Z", error_code: null, viewer: null, attempt: 1 },
  { step: "queued", status: "queued", at: "2026-11-24T15:02:00Z", error_code: null, viewer: null, attempt: 1 },
  { step: "start", status: "started", at: "2026-11-24T15:02:05Z", error_code: null, viewer: null, attempt: 1 },
  { step: "fingerprint", status: "continue", at: "2026-11-24T15:02:09Z", error_code: null, viewer: null, attempt: 1 },
  // The processing task's first step (build step 6, second half): it opened the PDF.
  { step: "inspect", status: "continue", at: "2026-11-24T15:03:20Z", error_code: null, viewer: null, attempt: 1 },
  // Step 5 (stage 2): the page counts, with large numbers and a page that could not be read,
  // to check the line fits and wraps in both views.
  {
    step: "text",
    status: "continue",
    at: "2026-11-24T15:03:26Z",
    error_code: null,
    viewer: null,
    attempt: 1,
    text_pages: { total: 1000, native: 612, ocr: 385, unread: 3 },
  },
  // Step 9 (build step 6, second half): the companion file's values were stored.
  { step: "companion", status: "stored", at: "2026-11-24T15:03:30Z", error_code: null, viewer: null, attempt: 1 },
  // Who opened it: sent to tenant admins only. A long address, to check it wraps.
  { step: "viewed", status: "pdf_url", at: "2026-11-24T15:10:00Z", error_code: null, viewer: "alexandra.richardson-whitfield@infinityloans.example", attempt: 1 },
];
// Steps 6 to 8 (stage 3b), as the tenant's panel gets them: counts, the reasons for review
// as codes (the panel puts them into words), and the Text step's reuse of stored text.
const STAGE_3B_EVENTS = [
  ...EVENTS.slice(0, 5),
  {
    step: "text",
    status: "continue",
    at: "2026-11-24T15:03:26Z",
    error_code: null,
    viewer: null,
    attempt: 1,
    text_pages: { total: 12, native: 9, ocr: 3, unread: 0 },
    summary: { text_reused: true, review: [] },
  },
  {
    step: "split",
    status: "continue",
    at: "2026-11-24T15:03:28Z",
    error_code: null,
    viewer: null,
    attempt: 1,
    summary: { parts: 4, model_calls: 1, model_retries: 0, review_reasons: 1, review: ["low_split_confidence"], text_reused: false },
  },
  {
    step: "signers",
    status: "continue",
    at: "2026-11-24T15:03:31Z",
    error_code: null,
    viewer: null,
    attempt: 1,
    summary: { signers: 2, signing_events: 4, model_calls: 1, model_retries: 0, review_reasons: 0, review: [], text_reused: false },
  },
  {
    step: "extract",
    status: "continue",
    at: "2026-11-24T15:03:40Z",
    error_code: null,
    viewer: null,
    attempt: 1,
    summary: {
      parts: 3,
      fields: 27,
      fields_flagged: 3,
      model_calls: 4,
      model_retries: 1,
      review_reasons: 4,
      // Every kind the panel may have to put into words, and one it has no wording for.
      review: ["ungrounded_value", "low_confidence", "validation_failed", "some_new_reason"],
      text_reused: false,
    },
  },
  { step: "companion", status: "none", at: "2026-11-24T15:03:45Z", error_code: null, viewer: null, attempt: 1 },
];
// The same events as the tenant's panel of that document gets them (owner, 2026-11-29): the
// signers step left a value out and says so, and someone opened the PDF afterwards, which
// the panel lists under "Activity" and not among the steps. (The master view's fixture is
// built from the list above, as it was.)
// And a note on the extract step (owner, 2026-11-30): notes have a list of their own, apart
// from the reasons for review, and are printed as "Note: ...".
const STAGE_3B_PANEL_EVENTS = [
  ...STAGE_3B_EVENTS.map((e) => {
    if (e.step === "signers" && "summary" in e) return { ...e, summary: { ...e.summary, review_reasons: 1, review: ["value_dropped"] } };
    if (e.step === "extract" && "summary" in e) return { ...e, summary: { ...e.summary, notes: ["value_as_written"] } };
    return e;
  }),
  { step: "viewed", status: "pdf_url", at: "2026-11-24T15:12:00Z", error_code: null, viewer: "alexandra.richardson-whitfield@infinityloans.example", attempt: 1 },
];
// What was read from the PDF: a masked value, flagged ones, long ones (one with no spaces),
// and a general form whose fields carry the form's own labels.
const field = (part: number, name: string, value: string, page: number, confidence: number | null, extra = {}) => ({
  part,
  field: name,
  value,
  masked: false,
  page,
  confidence,
  grounded: true,
  text_layer_match: null,
  ...extra,
});
const STAGE_3B_CONTENT = {
  parts: [
    { start_page: 1, end_page: 4, form_type: "loan_application", method: "rule", confidence: null },
    { start_page: 5, end_page: 6, form_type: "paystub", method: "model", confidence: 0.62 },
    { start_page: 7, end_page: 10, form_type: "general_form", method: "model", confidence: 0.82 },
    { start_page: 11, end_page: 12, form_type: "audit_trail", method: "rule", confidence: null },
  ],
  low_confidence_below: 0.7,
  fields: [
    field(0, "applicant_name", "Alexandra Bartholomea Richardson-Whitfield Featherstonehaugh-Montgomery", 1, 0.98),
    field(0, "applicant_ssn", "6789", 1, 0.95, { masked: true }),
    field(0, "applicant_address", "100 Example Street, Apartment 4B, Building C, Atlanta, GA 30301, United States of America", 1, 0.9),
    field(0, "loan_amount", "250000.00", 2, 0.55, { grounded: false }),
    field(0, "loan_number", "LN-2026-0000000000000000000000000000000000000000000000000000000000000123456789-ATL", 2, 0.93),
    // Cited to page 1 by the model; its quote is on page 4, so the code shows it there
    // (owner, 2026-12-04): a note on its own row.
    field(0, "application_date", "2026-10-28", 4, 0.99, { page_cited: 1 }),
    // Stored as the page writes it: a unit is never taken off a number (owner, 2026-11-30).
    field(0, "loan_term_months", "360 months", 2, 0.92, { as_written: true }),
    field(0, "bank_account_number", "4411", 3, 0.88, { masked: true, text_layer_match: "absent" }),
    field(1, "employee_name", "Alexandra Richardson-Whitfield", 5, 0.97, { text_layer_match: "same" }),
    field(1, "gross_pay", "4000.00", 5, 0.41, { grounded: false, text_layer_match: "absent" }),
    // Grounded by the looser check (owner, 2026-12-01): a note on its own row.
    field(1, "net_pay", "3000.00", 5, 0.96, { grounded_loosely: true }),
    field(2, "title: Title", "Residential purchase and sale agreement, with addendum", 7, 0.9),
    field(2, "party: Seller", "Bartholomew Featherstonehaugh-Montgomery", 7, 0.86),
    field(2, "reference_number: Policy number", "9012", 8, 0.91, { masked: true }),
    field(2, "amount: Earnest money deposit", "5000.00", 9, 0.67),
    field(3, "envelope_id", "3f2d2180-2e99-4991-8cee-000000000401", 11, null),
  ],
  signers: [
    { name: "Alexandra Richardson-Whitfield", email: "alexandra.richardson-whitfield@infinityloans.example", signed_at: "2026-11-02T14:05:00Z" },
    { name: null, email: "cosigner@example.test", signed_at: null },
  ],
  signing_events: [
    { signer: null, event: "Envelope sent", occurred_at: "2026-11-02T13:50:00Z", ip_address: null, auth_method: null },
    { signer: 0, event: "Viewed", occurred_at: "2026-11-02T14:01:00Z", ip_address: "198.51.100.7", auth_method: "Email, and a one-time passcode sent by text message" },
    { signer: 0, event: "Signed", occurred_at: "2026-11-02T14:05:00Z", ip_address: "2001:db8:85a3:8d3:1319:8a2e:370:7348", auth_method: "email" },
    { signer: 1, event: "Signed", occurred_at: null, ip_address: "198.51.100.9", auth_method: null },
  ],
  // The check's sandbox job does not exist yet: the line says so, and claims no check.
  signature: { state: "not_checked", signatures: 0 },
  // Processed before the stamps on the pages were read (owner, 2026-12-01): the third state.
  // Never "none found".
  stamps: [],
  signing_sources: {
    audit_trail: "found",
    audit_trail_pages: [11, 12],
    stamps: "not_read",
    stamp_count: 0,
    stamp_pages: [],
    pages_unread: 0,
    compared: false,
    envelope: null,
    envelope_pages: [],
  },
};
// A document with an audit trail and stamps that do not agree (owner, 2026-12-01): a stamp
// that names someone the trail does not have, one whose time is not the trail's, one whose
// zone is not read, a signer with no stamp, and an envelope stamp that is not the trail's.
// Long values, to check that each wraps in its cell.
const STAMPS_CONTENT = {
  ...STAGE_3B_CONTENT,
  signers: [
    {
      name: "Alexandra Richardson-Whitfield",
      email: "alexandra.richardson-whitfield@infinityloans.example",
      signed_at: "2026-11-02T14:05:00Z",
      stamp: "found",
      stamp_time_differs: true,
    },
    { name: "Bartholomew Featherstonehaugh-Montgomery", email: "cosigner@example.test", signed_at: "2026-11-02T14:20:00Z", stamp: "not_found", stamp_time_differs: false },
  ],
  stamps: [
    {
      name: "Alexandra Bartholomea Richardson-Whitfield Featherstonehaugh-Montgomery",
      time_written: "Nov 2, 2026 10:05 EST",
      time: "2026-11-02T15:05:00Z",
      pages: [1, 2, 3, 4, 6],
      platform: "acrobat_sign",
      comparison: "when",
      text_layer_match: "absent",
    },
    {
      name: "Someone Otherperson",
      time_written: "Nov 2, 2026 09:07 EST",
      time: "2026-11-02T14:07:00Z",
      pages: [5],
      platform: "acrobat_sign",
      comparison: "who",
      text_layer_match: null,
    },
    {
      name: "Alexandra Richardson-Whitfield",
      time_written: "Nov 2, 2026 15:05 CET",
      time: null,
      pages: [9],
      platform: "acrobat_sign",
      comparison: "not_comparable",
      text_layer_match: "same",
    },
  ],
  signing_sources: {
    audit_trail: "found",
    audit_trail_pages: [11, 12],
    stamps: "found",
    stamp_count: 7,
    stamp_pages: [1, 2, 3, 4, 5, 6, 9],
    pages_unread: 1,
    compared: true,
    envelope: "differs",
    envelope_pages: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
  },
};

const MASTER_ROWS = DOCUMENTS.map((d, i) => ({
  document_id: d.id,
  tenant_id: TENANT_ID,
  tenant_name: i % 2 ? "Infinity Loans" : "Northwind Credit",
  batch_id: d.batch_id,
  // The first row (opened in the detail check) failed before step-level codes existed.
  status: i === 0 ? "failed" : d.status,
  error_code: i === 0 ? "pipeline_error" : d.error_code,
  page_count: d.page_count,
  size_bytes: d.size_bytes,
  has_companion: d.has_companion,
  forms_found: d.forms_found,
  received_at: d.received_at,
  completed_at: d.completed_at,
  duration_seconds: d.duration_seconds,
}));

const CONVERSATION_ID = "5a1c9e2b-7d3f-4b6a-8c9d-0e1f2a3b4c5d";

const PROFILE = {
  legal_name: "Infinity Loans of the Greater Metropolitan Area, LLC",
  display_name: "Infinity Loans",
  ein_last4: "4567",
  address_line1: "1200 Example Parkway Northwest",
  address_line2: "Building C, Suite 450",
  city: "Springfield",
  state: "GA",
  zip: "30301-0001",
  country: "US",
  phone: "+14045550100",
  primary_email: "operations.office@infinity-loans.example.test",
  billing_email: "accounts.payable@infinity-loans.example.test",
  alerts_email: "document.alerts@infinity-loans.example.test",
  updated_at: "2026-12-10T15:04:00Z",
};

// Contract Analysis (owner, 2026-12-25): made-up documents, findings and models. Two of the
// analysed documents have one file name, a statement holds markup and asterisks (shown as
// text), and a quote holds a masked number.
export const ANALYSIS_ID = "9d2e4f6a-1b3c-4d5e-8f70-a1b2c3d4e5f6";
export const ANALYSIS_DOCUMENT = DOC(8);
const ANALYSIS_MODELS = {
  models: [
    { id: HAIKU, name: "Claude Haiku" },
    { id: SONNET, name: "Claude Sonnet" },
  ],
  default: HAIKU,
};
// No admin has saved a choice yet: the default alone is allowed, and the block says so.
const ANALYSIS_MODEL_SETTINGS = {
  catalog: CATALOG.map(({ id, name, price_in, price_out }) => ({ id, name, price_in, price_out })),
  allowed: [HAIKU],
  default: HAIKU,
  chosen: false,
};
const ANALYSIS_SUMMARIES = [
  { id: ANALYSIS_ID, requested_at: "2026-12-24T15:20:00Z", status: "complete", error: null, documents: 3, findings: 3, model: "Claude Haiku 5.5", by: "alexandra.richardson-whitfield@infinityloans.example" },
  { id: "9d2e4f6a-1b3c-4d5e-8f70-a1b2c3d4e5f7", requested_at: "2026-12-23T10:05:00Z", status: "complete", error: null, documents: 1, findings: 0, model: "Claude Sonnet 5.5", by: "ada@example.test" },
  { id: "9d2e4f6a-1b3c-4d5e-8f70-a1b2c3d4e5f8", requested_at: "2026-12-22T09:00:00Z", status: "failed", error: "record_not_stored", documents: 12, findings: 0, model: "Claude Haiku 5.5", by: "ada@example.test" },
];
// The Envelope summary (owner, 2026-12-27): a made-up summary as the API answers the request
// that made it, and two earlier records (counts only). One statement holds markup and
// asterisks, which must show as text; a quote holds a masked number.
export const SUMMARY_TEXT = {
  sections: [
    {
      topic: "parties",
      heading: "Who the documents name",
      statements: ["The borrower is Mia Testperson, and the lender is Cobalt Harbor Lending, LLC (fictional)."],
    },
    {
      topic: "payments",
      heading: "What is paid, and when",
      statements: [
        "The borrower pays 48 monthly payments of $462.71, the first on December 15, 2026.",
        "Payments are taken from the checking account ending in 4321. <b>Not bold</b> and **not bold**.",
      ],
    },
    {
      topic: "costs",
      heading: "Interest, fees and other charges",
      statements: ["A payment more than 10 days late adds a late charge of $25.00."],
    },
  ],
  disclaimer:
    "This is a summary of the documents in plain words. It does not replace them and it is not advice. Where the summary and a document differ, the document is what counts.",
};
const SUMMARY_RECORDS = [
  {
    id: "7c1d3e5f-0a2b-4c4d-9e6f-b1c2d3e4f5a6",
    requested_at: "2026-12-27T15:20:00Z",
    status: "complete",
    error: null,
    document: { id: DOC(8), file_name: "application-package-8.pdf", received_at: "2026-11-24T15:42:00Z" },
    pages: 6,
    statements_given: 5,
    statements_shown: 4,
    not_shown: { wording: 1 },
    by_topic: { parties: 1, payments: 2, costs: 1 },
    places_corrected: 1,
    wording_version: 1,
    model: "Claude Haiku 5.5",
    requested_by: "alexandra.richardson-whitfield@infinityloans.example",
    usage: null,
  },
  {
    id: "7c1d3e5f-0a2b-4c4d-9e6f-b1c2d3e4f5a7",
    requested_at: "2026-12-26T10:05:00Z",
    status: "failed",
    error: "no_statement_shown",
    document: { id: DOC(0), file_name: "smith-package-final-signed-2026-10-28-with-cosigner.pdf", received_at: "2026-11-24T15:50:00Z" },
    pages: 12,
    statements_given: 2,
    statements_shown: 0,
    not_shown: { not_grounded: 2 },
    by_topic: {},
    places_corrected: 0,
    wording_version: 1,
    model: "Claude Sonnet 5.5",
    requested_by: "ada@example.test",
    usage: null,
  },
];
const SUMMARY_MADE = {
  ...SUMMARY_RECORDS[0],
  usage: { model: "Claude Haiku 5.5", tokens_in: 3120, tokens_out: 4318, cost: "0.002718", duration_ms: 14400 },
  summary: SUMMARY_TEXT,
  sources: [
    { topic: "parties", statement: 1, places: [{ page: 1, quote: "Borrower: Mia Testperson" }, { page: 1, quote: "Lender: Cobalt Harbor Lending, LLC (fictional)" }] },
    { topic: "payments", statement: 1, places: [{ page: 2, quote: "48 monthly payments of $462.71 each, beginning December 15, 2026" }] },
    { topic: "payments", statement: 2, places: [{ page: 5, quote: "checking account ending in •••• 4321" }] },
    { topic: "costs", statement: 1, places: [{ page: 3, quote: "a late charge of $25.00 if a payment is more than 10 days late" }] },
  ],
  dropped_statements: [{ reason: "wording", pages: [{ page: 4 }, { page: 5 }] }],
};

export const PACKAGE_ID = "7f3a9c10-5b2d-4e6f-8a90-b1c2d3e4f506";
const PACKAGES = [
  { id: PACKAGE_ID, status: "ready", reason: null, read: "read", created_at: "2026-12-28T14:05:00Z", ended_at: null, emptied_at: null, files: 5 },
  { id: "7f3a9c10-5b2d-4e6f-8a90-b1c2d3e4f507", status: "ready", reason: null, read: null, created_at: "2026-12-28T14:20:00Z", ended_at: null, emptied_at: null, files: 4 },
  { id: "7f3a9c10-5b2d-4e6f-8a90-b1c2d3e4f508", status: "expired", reason: "period_over", read: "read", created_at: "2026-12-26T09:00:00Z", ended_at: "2026-12-27T09:00:00Z", emptied_at: "2026-12-27T09:04:00Z", files: 3 },
];

function analysisSummaries(persona: Persona) {
  // Who asked, and the model: tenant admins only, as the API answers.
  const admin = persona === "tenant-admin";
  return ANALYSIS_SUMMARIES.map(({ by, model, ...summary }) => ({ ...summary, requested_by: admin ? by : null, model: admin ? model : null }));
}
function analysis(persona: Persona) {
  return {
    ...analysisSummaries(persona)[0],
    document_list: [
      { seq: 1, document_id: DOC(0), file_name: "smith-package-final-signed-2026-10-28-with-cosigner.pdf", received_at: "2026-11-24T15:50:00Z" },
      { seq: 2, document_id: DOC(8), file_name: "application-package-8.pdf", received_at: "2026-11-24T15:42:00Z" },
      { seq: 3, document_id: DOC(9), file_name: "application-package-8.pdf", received_at: "2026-11-24T09:05:00Z" },
    ],
    finding_list: [
      {
        seq: 1,
        code: "amount_differs",
        subject: "loan_amount",
        kind: "conflict",
        source: "code",
        statement: "The loan amount is 250,000.00 in one document and 205,000.00 in another.",
        places: [
          { document: 1, page: 1, quote: "Loan amount: $250,000.00" },
          { document: 2, page: 4, quote: "Amount financed (the amount of credit provided to you or on your behalf): $205,000.00" },
        ],
      },
      {
        seq: 2,
        code: "model_conflict",
        subject: "employer",
        kind: "conflict",
        source: "model",
        statement: "The employer is <b>Example Employer, Inc.</b> on the application and **Example Staffing, LLC** on the pay stub.",
        places: [
          { document: 2, page: 2, quote: "Employer: Example Employer, Inc." },
          { document: 3, page: 1, quote: "EXAMPLE STAFFING, LLC - Statement of Earnings and Deductions" },
        ],
      },
      {
        seq: 3,
        code: "model_concern",
        subject: "deposit_account",
        kind: "concern",
        source: "model",
        statement: "The payment authorization names a deposit account that no other document of the set names.",
        places: [{ document: 1, page: 6, quote: "Deposit account \u2022\u2022\u2022\u2022 9917" }],
      },
    ],
    findings_code: 1,
    findings_model: 2,
    not_shown: { not_grounded: 1, wording: 1 },
    // What code wrote above the findings (owner, 2026-12-27): codes and places in the list.
    overview: {
      holds: [
        { document: 1, forms: ["loan_application", "paystub"] },
        { document: 2, forms: ["loan_application", "audit_trail"] },
        { document: 3, forms: ["paystub"] },
      ],
      compared: [
        { subject: "applicant_name", documents: [1, 2, 3], state: "agree" },
        { subject: "employer", documents: [2, 3], state: "differ" },
        { subject: "birth_date", documents: [1], state: "not_compared" },
        { subject: "income", documents: [1, 3], state: "agree" },
        { subject: "signer", documents: [], state: "not_compared" },
      ],
    },
    // The group checked against an envelope type (owner, 2026-12-27): the tenant's own
    // titles and names, two words for a form and two for a field.
    type_check: {
      version: 1,
      envelope_type_id: "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1c",
      envelope_type_version: 4,
      code: "ELOAN",
      title: "Loan packet",
      forms: [
        { position: 1, title: "Promissory note and disclosure statement", built_in: null, expected: true, state: "present", documents: [1] },
        { position: 2, title: "", built_in: "loan_application", expected: true, state: "present", documents: [1, 2] },
        { position: 3, title: "", built_in: "id_document", expected: true, state: "not_found", documents: [] },
        { position: 4, title: "", built_in: "audit_trail", expected: false, state: "present", documents: [2] },
      ],
      fields: [
        { form: 1, name: "Borrower", state: "filled", places: [{ document: 1, page: 1 }, { document: 2, page: 3 }] },
        { form: 1, name: "Maturity date of the note as stated", state: "not_filled", places: [] },
        { form: 1, name: "loan_amount", state: "filled", places: [{ document: 1, page: 2 }] },
      ],
      forms_missing: 1,
      fields_missing: 1,
    },
    checks_run: 9,
    check_version: 1,
    model_answered: true,
    disclaimer:
      "This commentary lists what the documents state and where they disagree or raise a concern. It makes no decision and no recommendation about the loan, and it does not judge the applicant or any document's origin.",
    // What it cost: tenant admins only, as the API answers.
    usage: persona === "tenant-admin" ? { model: "Claude Haiku 5.5", tokens_in: 48210, tokens_out: 1304, cost: "0.006021", duration_ms: 21400 } : null,
  };
}

function apiResponse(persona: Persona, mfaRequired: boolean, method: string, path: string): unknown {
  if (path === "/api/me") return me(persona, mfaRequired);
  // "Save as a new envelope type" asks what a document's content would make (a POST that
  // changes nothing).
  if (method === "POST" && path === "/api/envelope-types/proposal") return PROPOSAL;
  // Contract Analysis: a run answers with its findings; saving the allowed models answers
  // with the choice as saved.
  if (method === "POST" && path === "/api/analyses") return analysis(persona);
  if (method === "PUT" && path === "/api/settings/analysis-models") return { ...ANALYSIS_MODEL_SETTINGS, chosen: true };
  // The Envelope summary: the request that makes one answers with its words; no other does.
  if (method === "POST" && path === "/api/summaries") return SUMMARY_MADE;
  if (method === "PUT" && path === "/api/settings/retention") return { summary_days: 30, summary_days_least: 1, summary_days_most: 396 };
  if (method === "PUT" && path === "/api/settings/retention/package-files") return { days: 1, days_least: 0, days_most: 30 };
  // The Envelope summary page's search (owner, 2026-12-28): ready documents by name and time.
  if (method === "POST" && path === "/api/documents/search") {
    return {
      documents: [
        { id: DOC(8), file_name: "application-package-8.pdf", received_at: "2026-11-24T15:42:00Z", page_count: 6 },
        { id: DOC(0), file_name: "smith-package-final-signed-2026-10-28-with-cosigner.pdf", received_at: "2026-11-24T15:50:00Z", page_count: 12 },
      ],
      total: 2, page: 1, page_size: 50,
    };
  }
  if (method !== "GET") return null;
  if (path === "/api/users") return { users: USERS };
  // AI questions (the demo slice of 2026-12-07): one conversation with one cited answer.
  if (path === "/api/chat/conversations") {
    return [{ id: CONVERSATION_ID, created_at: "2026-12-07T14:05:00Z", last_asked_at: "2026-12-07T14:06:00Z", questions: 1 }];
  }
  if (path === `/api/chat/conversations/${CONVERSATION_ID}/messages`) {
    return [
      {
        id: "0b7e3f1a-5c2d-4e8f-9a1b-2c3d4e5f6a7b",
        asked_at: "2026-12-07T14:06:00Z",
        question: "Which loans have an annual percentage rate above 30 percent?",
        answered: true,
        answer:
          // The model's own two-asterisk bold, which the page shows as bold (owner, 2026-12-20).
          "Two loans have an annual percentage rate above 30 percent: the loan of **Maya Example** at 31.90% and the loan of **Priya Example** at 34.50%. A third loan, at 29.99%, is just under the threshold.",
        // Two documents of one file name, cited at the same page: each keeps its own link, told
        // apart by when it was received (owner, 2026-12-20).
        citations: [
          { document_id: "7c1f0a52-3b9d-4e6a-8f21-5d4c3b2a1e01", file_name: "01-loan-packet-with-a-long-file-name-for-the-layout-check.pdf", page: 1, received_at: "2026-12-01T15:10:00Z" },
          { document_id: "7c1f0a52-3b9d-4e6a-8f21-5d4c3b2a1e03", file_name: "03-loan-packet.pdf", page: 2, received_at: "2026-12-03T15:40:00Z" },
          { document_id: "7c1f0a52-3b9d-4e6a-8f21-5d4c3b2a1e04", file_name: "03-loan-packet.pdf", page: 2, received_at: "2026-12-05T15:05:00Z" },
        ],
        // What the answer drew on: for every user.
        drew_on: { documents: 3, ready_documents: 112 },
        // What the question cost: tenant admins only, as the API answers (owner, 2026-12-07).
        usage:
          persona === "tenant-admin"
            ? {
                model: "Claude Haiku 5.5",
                answer_tokens_in: 12480,
                answer_tokens_out: 214,
                embedding_tokens_in: 14,
                embedding_tokens_out: 0,
                cost: "0.001491",
                // How long it took (owner, 2026-12-19), in milliseconds.
                total_ms: 4160,
                db_wait_ms: 120,
                search_ms: 540,
                answer_ms: 3400,
              }
            : null,
      },
    ];
  }
  // Billing (owner, 2026-12-07): usage per tenant, model and job, with totals.
  if (path === "/api/admin/billing") {
    return {
      rows: [
        { tenant_id: TENANTS[0]?.id, tenant_name: "Northwind Credit", model: "Claude Haiku 5.5", job: "Ingest", calls: 1284, tokens_in: 3402118, tokens_out: 612904, cost: "0.711348" },
        { tenant_id: TENANTS[0]?.id, tenant_name: "Northwind Credit", model: "Amazon Titan Text Embeddings V2", job: "Embed", calls: 9310, tokens_in: 2810455, tokens_out: 0, cost: "0.056209" },
        { tenant_id: TENANTS[0]?.id, tenant_name: "Northwind Credit", model: "Claude Haiku 5.5", job: "AI query", calls: 42, tokens_in: 512300, tokens_out: 9120, cost: "0.061369" },
        { tenant_id: TENANTS[0]?.id, tenant_name: "Northwind Credit", model: "Amazon Textract (pages)", job: "Ingest", calls: 318, tokens_in: 0, tokens_out: 0, cost: "0.477000" },
      ],
      totals: { calls: 10954, tokens_in: 6724873, tokens_out: 622024, cost: "1.305926" },
      first_day: "2026-12-01",
      last_day: "2026-12-07",
    };
  }
  if (path === "/api/analysis/models") return ANALYSIS_MODELS;
  if (path === "/api/settings/analysis-models") return ANALYSIS_MODEL_SETTINGS;
  if (path === "/api/analyses") return analysisSummaries(persona);
  if (/^\/api\/analyses\/[^/]+$/.test(path)) return analysis(persona);
  if (path === "/api/settings/models") {
    return {
      available: { ingest: CATALOG.slice(0, 2), query: CATALOG, summary: CATALOG.slice(0, 1) },
      selected: { ingest: HAIKU, query: SONNET, summary: HAIKU },
    };
  }
  if (path === "/api/summaries") return SUMMARY_RECORDS;
  if (path === "/api/settings/retention") return { summary_days: 396, summary_days_least: 1, summary_days_most: 396 };
  if (path === "/api/settings/retention/effect") return { summary_days: 30, summaries: 3 };
  // What is made from a draft package and kept: the commentary's own period, and what a
  // shorter period would remove of each.
  if (path === "/api/settings/retention/kept-summaries/effect") return { days: 30, records: 3 };
  if (path === "/api/settings/retention/commentary") return { days: 396, days_least: 1, days_most: 396 };
  if (path === "/api/settings/retention/commentary/effect") return { days: 30, records: 5 };
  // Draft packages (tenant admins): one ready to use, one being read, one that has ended.
  if (path === "/api/packages") return { packages: PACKAGES };
  // A draft package's uploaded files: kept seven days here, so that one day is shorter.
  if (path === "/api/settings/retention/package-files") return { days: 7, days_least: 0, days_most: 30 };
  if (path === "/api/settings/retention/package-files/effect") return { days: 1, files: 4 };
  // The tenant page limit: the tenant's own (Settings), and its ceiling (the tenant's page).
  if (path === "/api/settings/limits") return { max_pages: 100, max_pages_ceiling: 250 };
  if (/^\/api\/admin\/tenants\/[^/]+\/limits$/.test(path)) {
    return { max_pages: 100, max_pages_ceiling: 250, platform_ceiling: 1000 };
  }
  // A tenant's profile (owner, 2026-12-13): made up, with an EIN's form and no organization's.
  // The tenant's own admins get the EIN in full; master roles its last four digits and no EIN.
  if (path === "/api/settings/profile") return { ...PROFILE, ein: "00-1234567" };
  if (/^\/api\/admin\/tenants\/[^/]+\/profile$/.test(path)) return PROFILE;
  if (path === "/api/admin/tenants") return { tenants: TENANTS };
  if (/^\/api\/admin\/tenants\/[^/]+\/admins$/.test(path)) {
    return {
      admins: [
        { id: USERS[0]?.id, name: "User Number 1", email: "user1@example.test", role: "tenant-admin", status: "active", mfa_resettable: true },
      ],
    };
  }
  if (/^\/api\/admin\/tenants\/[^/]+\/models$/.test(path)) {
    return {
      catalog: ADMIN_CATALOG,
      available: { ingest: [HAIKU, SONNET], query: [HAIKU, SONNET, OPUS], summary: [HAIKU] },
      selected: { ingest: HAIKU, query: SONNET, summary: HAIKU },
    };
  }
  // Envelope types, slice 1 (owner, 2026-12-22): the tenant's fields, forms and envelope
  // types, and a document's view of its type.
  if (path === "/api/field-definitions") return { definitions: DEFINITIONS, platform: PLATFORM_FIELDS, kinds: FIELD_KINDS };
  if (path === "/api/forms") return { forms: FORMS };
  if (/^\/api\/forms\/[^/]+\/used-by$/.test(path)) {
    return { envelope_types: ENVELOPE_TYPES.slice(0, 2).map(({ id, code, title, status }) => ({ id, code, title, status })) };
  }
  if (path === "/api/envelope-types") {
    return { envelope_types: ENVELOPE_TYPES, ignorable: IGNORABLE, never_ignored: NEVER_IGNORED, built_in_forms: BUILT_IN_FORMS };
  }
  // One document has no envelope type yet: a type is suggested for it, and its pane offers
  // "Save as a new envelope type".
  if (path === `/api/documents/${DOC(4)}/envelope`) {
    return {
      document_id: DOC(4),
      envelope_type: null,
      origin: null,
      assigned_at: null,
      assigned_by: null,
      suggestions: [{ envelope_type_id: ENVELOPE_TYPE.id, code: ENVELOPE_TYPE.code, title: ENVELOPE_TYPE.title, score: 2 }],
      expected: [],
      review: [],
      ignored: [],
      applied: false,
      applied_version: null,
      ignorable: IGNORABLE,
      never_ignored: NEVER_IGNORED,
    };
  }
  if (/^\/api\/documents\/[^/]+\/envelope$/.test(path)) {
    return {
      document_id: path.split("/")[3],
      envelope_type: ENVELOPE_TYPE,
      origin: "assigned",
      assigned_at: "2026-12-20T15:04:00Z",
      // Who gave it: tenant admins only, as the API answers.
      assigned_by: persona === "tenant-admin" ? "ada.lovelace@infinity-loans.example.test" : null,
      suggestions: [],
      expected: [
        { name: "Loan amount", kind: "amount", required: true, present: true, platform: false },
        { name: "Borrower with a long name for the layout check", kind: "text", required: true, present: false, platform: false },
        { name: "Maturity date", kind: "date", required: false, present: false, platform: false },
        { name: "applicant_name", kind: "text", required: false, present: true, platform: true },
      ],
      review: ["low_split_confidence", "ungrounded_value", "validation_failed"],
      ignored: [],
      applied: false,
      applied_version: null,
      ignorable: IGNORABLE,
      never_ignored: NEVER_IGNORED,
    };
  }
  if (path === "/api/batches") {
    const summary = { id: BATCH.id, name: BATCH.name, status: BATCH.status, opened_by: BATCH.opened_by, mine: true };
    return { batches: [{ ...summary, opened_at: BATCH.opened_at, closed_at: null, pdf_count: BATCH.pdf_count }] };
  }
  if (path === `/api/batches/${BATCH_ID}`) return BATCH;
  if (path === "/api/documents") {
    return { documents: DOCUMENTS, total: DOCUMENTS.length, page: 1, page_size: 50, start: "2026-11-17T16:00:00Z", end: "2026-11-24T16:00:00Z" };
  }
  if (path === `/api/documents/${DOC(6)}`) {
    // A document the pipeline finished (stage 4b): it went through every step, its text is in
    // the search index, and it needs review for four reasons the Search index step lists.
    // It has no e-signature audit trail page (owner, 2026-12-01): no signers were read, and
    // its Signing section says so.
    const forms = STAGE_3B_CONTENT.parts.filter((part) => part.form_type !== "audit_trail");
    return {
      ...DOCUMENTS[6],
      status: "needs_review",
      error_code: null,
      forms_found: forms.length,
      duplicate_of: null,
      pdf_available: true,
      attempt: 1,
      companion: null,
      companion_files: [],
      events: [
        ...STAGE_3B_PANEL_EVENTS.map((e) => {
          if (e.step !== "signers" || !("summary" in e)) return e;
          const summary = (e as { summary: Record<string, unknown> }).summary;
          return { ...e, summary: { ...summary, signers: 0, signing_events: 0, model_calls: 0, review_reasons: 0, review: [] } };
        }),
        {
          step: "embed",
          status: "continue",
          at: "2026-11-24T15:03:55Z",
          error_code: null,
          viewer: null,
          attempt: 1,
          summary: {
            chunks: 41,
            model_calls: 41,
            review: ["ungrounded_value", "validation_failed", "pages_unread", "page_text_truncated"],
            notes: [],
            text_reused: false,
          },
        },
      ],
      ...STAGE_3B_CONTENT,
      parts: forms,
      fields: STAGE_3B_CONTENT.fields.filter((f) => f.part < forms.length),
      signers: [],
      signing_events: [],
      // Neither source: no audit trail, and no stamp of a kind that is read.
      stamps: [],
      signing_sources: {
        audit_trail: "not_found",
        audit_trail_pages: [],
        stamps: "none",
        stamp_count: 0,
        stamp_pages: [],
        pages_unread: 0,
        compared: false,
        envelope: null,
        envelope_pages: [],
      },
    };
  }
  if (path === `/api/documents/${DOC(5)}`) {
    // An audit trail and stamps that do not agree: Needs review, for the three reasons the
    // comparison can give.
    const reasons = ["signers_disagree", "signing_times_disagree", "envelope_ids_disagree"];
    return {
      ...DOCUMENTS[5],
      status: "needs_review",
      error_code: null,
      forms_found: STAGE_3B_CONTENT.parts.length,
      duplicate_of: null,
      pdf_available: true,
      attempt: 1,
      companion: null,
      companion_files: [],
      events: [
        ...STAGE_3B_PANEL_EVENTS.map((e) => {
          if (e.step !== "signers" || !("summary" in e)) return e;
          const summary = (e as { summary: Record<string, unknown> }).summary;
          return { ...e, summary: { ...summary, stamps: 7, review_reasons: 3, review: reasons } };
        }),
        {
          step: "embed",
          status: "continue",
          at: "2026-11-24T15:03:55Z",
          error_code: null,
          viewer: null,
          attempt: 1,
          summary: { chunks: 41, model_calls: 41, review: reasons, notes: [], text_reused: false },
        },
      ],
      ...STAMPS_CONTENT,
    };
  }
  if (path === `/api/documents/${DOC(2)}`) {
    // A document that went through steps 6 to 8 (stage 3b): forms, fields, signers.
    return {
      ...DOCUMENTS[2],
      status: "processing",
      error_code: null,
      forms_found: STAGE_3B_CONTENT.parts.length,
      duplicate_of: null,
      pdf_available: true,
      attempt: 1,
      companion: null,
      companion_files: [],
      events: STAGE_3B_PANEL_EVENTS,
      ...STAGE_3B_CONTENT,
    };
  }
  if (path === `/api/documents/${ANALYSIS_DOCUMENT}`) {
    // A ready document (owner, 2026-12-25): its pane has the "Contract analysis" button.
    return {
      ...DOCUMENTS[8],
      status: "ready",
      duplicate_of: null,
      pdf_available: true,
      attempt: 1,
      companion: null,
      companion_files: [],
      events: EVENTS,
      parts: [{ start_page: 1, end_page: 20, form_type: "general_form", method: "model", confidence: 0.9 }],
      fields: [],
      signers: [],
      signing_events: [],
      signature: null,
      low_confidence_below: null,
    };
  }
  if (/^\/api\/documents\/[^/]+$/.test(path)) {
    // The document with no envelope type keeps its own ID and name: its pane asks for its
    // own envelope view.
    const row = path.endsWith(DOC(4)) ? { ...DOCUMENTS[0], id: DOC(4), file_name: "application-package-4.pdf" } : DOCUMENTS[0];
    return {
      ...row,
      // Passed fingerprint, so the panel shows the "later steps not available yet" note.
      status: "processing",
      duplicate_of: null,
      pdf_available: true,
      attempt: 1,
      // The companion file's values, with long ones to check they wrap, and its uploads.
      companion: {
        version: 2,
        application_ref: "APP-2026-00123",
        loan_number: null,
        cosigner_name: "Bartholomew Featherstonehaugh-Montgomery",
        package_created_on: "2026-10-28",
        package_completed_on: "2026-11-02",
        loan_term_months: 360,
        loan_maturity_date: "2056-12-01",
        loan_interest_rate: 6.125,
        signers: [
          { name: "Alexandra Richardson-Whitfield", email: "alexandra.richardson-whitfield@infinityloans.example", phone: "+14045550100", location: "Atlanta, GA" },
        ],
        labels: [
          { key: "Branch", value: "Atlanta" },
          { key: "UnderwritingQueueAssignmentReference", value: "a-long-value-without-any-spaces-in-it-to-check-wrapping-0123456789" },
        ],
      },
      companion_files: [
        // Two rejected uploads (owner, 2026-11-25): their problems show in plain words and wrap.
        { id: "00000000-0000-4000-8000-000000000a04", name: "smith-package-second-try.json", status: "invalid", error_code: "companion_invalid", errors: [{ code: "must_be_a_number", key: "LoanInterestRate" }, { code: "must_be_a_date", key: "LoanMaturityDate" }, { code: "invalid_key", key: "Underwriting Queue Assignment Reference" }], replacement: true, registered_at: "2026-11-24T15:30:00Z", applied_at: null, current: false },
        { id: "00000000-0000-4000-8000-000000000a03", name: "smith-package-first-try.json", status: "invalid", error_code: "companion_invalid", errors: [{ code: "not_json", key: null }], replacement: true, registered_at: "2026-11-24T15:25:00Z", applied_at: null, current: false },
        { id: "00000000-0000-4000-8000-000000000a02", name: "smith-package-corrected.json", status: "clean", error_code: null, errors: [], replacement: true, registered_at: "2026-11-24T15:20:00Z", applied_at: "2026-11-24T15:21:00Z", current: true },
        { id: "00000000-0000-4000-8000-000000000a01", name: "smith-package.json", status: "clean", error_code: null, errors: [], replacement: false, registered_at: "2026-11-24T15:00:00Z", applied_at: "2026-11-24T15:03:30Z", current: false },
      ],
      events: EVENTS,
      parts: [
        { start_page: 1, end_page: 4, form_type: "loan_application", method: "rule", confidence: null },
        { start_page: 5, end_page: 12, form_type: "general_form", method: "model", confidence: 0.82 },
      ],
      // Processed before steps 7 and 8 existed: no fields, no signers, no signature line.
      fields: [],
      signers: [],
      signing_events: [],
      signature: null,
      low_confidence_below: null,
    };
  }
  if (path === "/api/admin/ingestion") {
    return { documents: MASTER_ROWS, total: MASTER_ROWS.length, page: 1, page_size: 50, start: "2026-11-17T16:00:00Z", end: "2026-11-24T16:00:00Z" };
  }
  if (/^\/api\/admin\/ingestion\/[^/]+$/.test(path)) {
    return {
      document_id: MASTER_ROWS[0]?.document_id,
      events: [
        // The master view never has `viewed` events.
        ...EVENTS.filter((e) => e.step !== "viewed").map((e) => ({
          step: e.step,
          status: e.status,
          at: e.at,
          error_code: e.error_code,
          error_type: null,
          text_pages: "text_pages" in e ? e.text_pages : null,
        })),
        // The text step's own stops: a document over the page limit, and a page a sandbox
        // limit stopped (the master view also shows which).
        { step: "text", status: "failed", at: "2026-11-24T15:03:36Z", error_code: "too_many_pages", error_type: null },
        { step: "text", status: "failed", at: "2026-11-24T15:03:38Z", error_code: "page_unreadable", error_type: "sandbox.cpu_limit" },
        // Both kinds of failure, to check both fit: a row from before step-level codes, and one after.
        { step: "failed", status: "failed", at: "2026-11-24T15:03:40Z", error_code: "pipeline_error", error_type: null },
        { step: "failed", status: "failed", at: "2026-11-24T15:04:40Z", error_code: "fingerprint_failed", error_type: "Lambda.TooManyRequestsException" },
        // The processing task's own marks and codes: a step that stopped, and why.
        { step: "inspect", status: "error", at: "2026-11-24T15:05:10Z", error_code: null, error_type: "TssRequestError" },
        { step: "failed", status: "failed", at: "2026-11-24T15:05:12Z", error_code: "inspect_failed", error_type: "TssRequestError" },
        // Steps 6 to 8 (stage 3b), as the master view gets them: counts only. No form type,
        // no field name, no value, and how many reasons for review, never which.
        ...STAGE_3B_EVENTS.filter((e) => ["split", "signers", "extract"].includes(e.step)).map((e) => {
          const summary = (e as { summary: Record<string, unknown> }).summary;
          const counts = Object.fromEntries(Object.entries(summary).filter(([key]) => key !== "review" && key !== "text_reused"));
          return { step: e.step, status: e.status, at: e.at, error_code: null, error_type: null, counts };
        }),
        // Their own stops: no usable model, the text not in the task's hands, the cost cap.
        { step: "split", status: "error", at: "2026-11-24T15:06:10Z", error_code: null, error_type: "NoIngestModel" },
        { step: "failed", status: "failed", at: "2026-11-24T15:06:12Z", error_code: "split_failed", error_type: "NoIngestModel" },
        { step: "extract", status: "error", at: "2026-11-24T15:06:20Z", error_code: null, error_type: "TextNotInHand" },
        { step: "text", status: "failed", at: "2026-11-24T15:06:30Z", error_code: "attempt_cost_cap", error_type: null },
      ],
    };
  }
  if (path === "/api/admin/audit") {
    return { events: AUDIT_EVENTS, total: AUDIT_EVENTS.length, page: 1, page_size: 50, start: "2026-11-17T16:00:00Z", end: "2026-11-24T16:00:00Z" };
  }
  return undefined;
}

/** The stored user oidc-client-ts reads at start-up (its `user:<authority>:<client>` key). */
function storedUser(persona: Persona): { key: string; value: string } {
  const pool = persona.startsWith("tenant") ? POOLS.tenant : POOLS.platform;
  const authority = `https://cognito-idp.${REGION}.amazonaws.com/${pool.userPoolId}`;
  const user = {
    id_token: "placeholder.id.token",
    access_token: "placeholder.access.token",
    refresh_token: "placeholder-refresh-token",
    token_type: "Bearer",
    scope: "openid email profile aws.cognito.signin.user.admin",
    profile: { sub: "placeholder-sub", iss: authority, aud: pool.clientId, exp: 4102444800, iat: 1795500000 },
    expires_at: 4102444800,
  };
  return { key: `oidc.user:${authority}:${pool.clientId}`, value: JSON.stringify(user) };
}

const IGNORABLE = [
  "signature_unchecked",
  "signing_times_disagree",
  "low_split_confidence",
  "ungrounded_value",
  "value_under_another_label",
  "role_term_differs",
  "value_beside_a_blank",
];
const NEVER_IGNORED = ["signature_modified", "no_text", "validation_failed", "required_field_missing"];
// Envelope types, slice 1 (owner, 2026-12-22): made-up fields, forms and envelope types.
const FID = (n: number) => `6f1e0b8c-2d3f-4a4b-9c5d-7e8f9a0b1c${String(n).padStart(2, "0")}`;
const FIELD_KINDS = ["text", "date", "amount", "integer", "code", "percent"];
const DEFINITIONS = [
  { id: FID(1), name: "Loan amount", kind: "amount", sensitive: false, status: "active", used_by: 2 },
  { id: FID(2), name: "Borrower with a long name for the layout check", kind: "text", sensitive: false, status: "active", used_by: 1 },
  { id: FID(3), name: "Maturity date", kind: "date", sensitive: false, status: "active", used_by: 1 },
  { id: FID(4), name: "Deposit account number", kind: "code", sensitive: true, status: "active", used_by: 1 },
  { id: FID(5), name: "Old reference", kind: "code", sensitive: false, status: "retired", used_by: 0 },
];
const PLATFORM_FIELDS = [
  { name: "applicant_name", kind: "text", sensitive: false },
  { name: "applicant_ssn", kind: "code", sensitive: true },
  { name: "loan_amount", kind: "amount", sensitive: false },
  { name: "loan_term_months", kind: "integer", sensitive: false },
  { name: "interest_rate", kind: "percent", sensitive: false },
  { name: "pay_period_end", kind: "date", sensitive: false },
];
const fieldUse = (n: number, required: boolean) => {
  const d = DEFINITIONS[n - 1];
  return { definition_id: d?.id, platform_field: null, name: d?.name, kind: d?.kind, sensitive: d?.sensitive, required, hint: null };
};
const FORM_NOTE = {
  id: FID(11),
  code: "NOTE",
  title: "Promissory note",
  title_hints: ["promissory note", "note and security agreement"],
  status: "active",
  version: 3,
  current_version: 3,
  fields: [
    fieldUse(1, true),
    fieldUse(2, true),
    fieldUse(3, false),
    { definition_id: null, platform_field: "applicant_name", name: "applicant_name", kind: "text", sensitive: false, required: false, hint: null },
  ],
};
const FORM_DISC = {
  id: FID(12),
  code: "DISC",
  title: "Loan disclosure statement with a long title for the layout check",
  title_hints: ["loan disclosure statement"],
  status: "active",
  version: 1,
  current_version: 1,
  fields: [fieldUse(1, false), fieldUse(4, true)],
};
const FORM_OLD = { id: FID(13), code: "RECEIPT", title: "Receipt", title_hints: [], status: "retired", version: 2, current_version: 2, fields: [] };
const FORMS = [FORM_NOTE, FORM_DISC, FORM_OLD];
const held = (form: typeof FORM_NOTE, low: number | null, high: number | null, expected = true) => ({
  form_type_id: form.id,
  built_in_form: null,
  code: form.code,
  title: form.title,
  form_version: form.version,
  expected,
  pages_min: low,
  pages_max: high,
});
const builtIn = (name: string, expected: boolean) => ({
  form_type_id: null,
  built_in_form: name,
  code: null,
  title: null,
  form_version: null,
  expected,
  pages_min: 1,
  pages_max: null,
});
const ENVELOPE_TYPE = {
  id: "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1c",
  code: "ELOAN",
  title: "Loan packet",
  status: "active",
  version: 4,
  current_version: 4,
  pages_min: 4,
  pages_max: 12,
  forms: [held(FORM_NOTE, 2, 5), held(FORM_DISC, 1, 2), builtIn("paystub", false), builtIn("audit_trail", true)],
  ignored_reasons: ["low_split_confidence"],
};
const ENVELOPE_TYPES = [
  ENVELOPE_TYPE,
  {
    id: "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1d",
    code: "ECARD",
    title: "Credit card agreement packet with a long title for the layout check",
    status: "active",
    version: 1,
    current_version: 1,
    pages_min: null,
    pages_max: null,
    forms: [held(FORM_DISC, null, null)],
    ignored_reasons: [],
  },
  {
    id: "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1e",
    code: "EOLD",
    title: "Earlier packet",
    status: "retired",
    version: 2,
    current_version: 2,
    pages_min: 1,
    pages_max: 3,
    forms: [],
    ignored_reasons: [],
  },
];
const BUILT_IN_FORMS = ["loan_application", "paystub", "id_document", "audit_trail", "general_form"];
// What "Save as a new envelope type" proposes from a document: its forms and their fields.
const PROPOSAL = {
  document_id: "00000000-0000-4000-8000-000000000000",
  title: "Promissory note",
  pages_min: 12,
  pages_max: 12,
  forms: [
    {
      built_in_form: null,
      title: "Promissory note",
      pages_min: 4,
      pages_max: 4,
      fields: [
        { definition_id: FID(1), name: "Loan amount", kind: "amount", sensitive: false },
        { definition_id: null, name: "Annual percentage rate with a long name for the layout check", kind: "percent", sensitive: false },
        { definition_id: null, name: "Reference number", kind: "code", sensitive: true },
      ],
    },
    { built_in_form: "paystub", title: null, pages_min: 2, pages_max: 2, fields: [] },
    { built_in_form: "audit_trail", title: null, pages_min: 1, pages_max: 1, fields: [] },
  ],
};

/** Serve config.json and the API for this persona, refuse everything off the portal's server. */
export async function signIn(
  context: BrowserContext,
  persona: Persona,
  { mfaRequired = false, signedIn = true } = {},
): Promise<void> {
  if (signedIn) {
    const { key, value } = storedUser(persona);
    await context.addInitScript(
      ([k, v]) => {
        window.sessionStorage.setItem(k, v);
      },
      [key, value] as const,
    );
  }
  await context.route("**/*", async (route: Route) => {
    const url = new URL(route.request().url());
    const local = url.host === HOSTS.tenant || url.host === HOSTS.admin;
    if (!local) return route.abort("blockedbyclient");
    if (url.pathname === "/config.json") {
      return route.fulfill({
        json: { region: REGION, hosts: { tenant: HOSTS.tenant, admin: HOSTS.admin }, pools: POOLS },
      });
    }
    if (url.pathname.startsWith("/api/")) {
      const body = apiResponse(persona, mfaRequired, route.request().method(), url.pathname);
      if (body === undefined) return route.fulfill({ status: 404, json: { detail: "not_found" } });
      if (body === null) return route.fulfill({ status: 204 });
      return route.fulfill({ json: body });
    }
    return route.continue();
  });
}

export async function open(page: Page, persona: Persona, path: string): Promise<void> {
  await page.goto(`http://${hostFor(persona)}${path}`);
  // A history and Billing open with "Last 24 hours" chosen and ask for nothing until Apply
  // (owner, 2026-12-07 and 2026-12-08): the screens are checked as a viewer sees them once a
  // range is applied.
  if (path === "/ingestion" || path === "/billing") await applyRange(page);
}

/** Choose a Received (or Period) range and apply it, as a viewer does. */
export async function applyRange(page: Page, label = "Last 7 days"): Promise<void> {
  await page.getByText("Last 24 hours", { exact: true }).click();
  await page.getByText(label, { exact: true }).click();
  await page.locator('button[class*="awsui_apply-button"]').click();
  await page.locator("[data-testid=filter-apply] button").click();
}
