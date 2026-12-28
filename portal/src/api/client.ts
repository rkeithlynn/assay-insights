/**
 * The API client, generated from the API's OpenAPI schema (BUILD_SPEC.md section 10):
 * `uv run scripts/export_openapi.py`, then `npm run gen:api`. Same origin (`/api/*` goes to
 * the API through CloudFront), so no CORS and no credentials in cookies: the access token
 * goes in the Authorization header.
 */

import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Me = Schemas["Me"];
export type UserOut = Schemas["UserOut"];
export type TenantOut = Schemas["TenantOut"];
export type AdminOut = Schemas["AdminOut"];
export type AuditEvent = Schemas["AuditEvent"];
export type AuditPage = Schemas["AuditPage"];
export type TenantModels = Schemas["TenantModels"];
export type SettingsModels = Schemas["SettingsModels"];
// A catalog model as a tenant's Settings is answered with it: its name, jobs and prices.
export type CatalogModel = Schemas["AvailableModel"];
// As a master role is answered with it: also its two request settings.
export type AdminCatalogModel = Schemas["AdminCatalogModel"];
export type TenantLimits = Schemas["TenantLimits"];
export type TenantLimitsForAdmins = Schemas["TenantLimitsForAdmins"];
// A tenant's profile (owner, 2026-12-13): as its own admins see it (the EIN in full), as
// they save it, and as master roles see it (the EIN's last four digits only).
export type TenantProfile = Schemas["ProfileOut"];
export type ProfileIn = Schemas["ProfileIn"];
export type TenantProfileForAdmins = Schemas["ProfileForAdmins"];
// Build step 6: batches, uploads and ingestion history.
export type BatchOut = Schemas["BatchOut"];
export type BatchSummary = Schemas["BatchSummary"];
export type FileOut = Schemas["FileOut"];
export type RegisteredFile = Schemas["RegisteredFile"];
export type DocumentRow = Schemas["DocumentRow"];
export type DocumentPage = Schemas["DocumentPage"];
export type DocumentDetail = Schemas["DocumentDetail"];
export type DocumentStatus = DocumentRow["status"];
export type IngestionRow = Schemas["IngestionRow"];
export type IngestionPage = Schemas["IngestionPage"];
export type IngestionDetail = Schemas["IngestionDetail"];
// AI questions (the demo slice of 2026-12-07).
export type Conversation = Schemas["ConversationOut"];
export type Answer = Schemas["AnswerOut"];
// Contract Analysis (owner, 2026-12-25): a run with its findings, the list of earlier
// runs, the models a run may use, and a tenant admin's choice of them.
export type AnalysisOut = Schemas["AnalysisOut"];
export type AnalysisSummary = Schemas["AnalysisSummary"];
export type AnalysisFinding = Schemas["FindingOut"];
export type AnalysisDocument = Schemas["AnalysisDocumentOut"];
export type AnalysisModels = Schemas["AnalysisModels"];
export type AnalysisModelSettings = Schemas["AnalysisModelSettings"];
/** The Envelope summary (owner, 2026-12-27): one summary as answered, and its record alone. */
export type EnvelopeSummaryOut = Schemas["SummaryOut"];
export type FoundDocument = Schemas["FoundDocument"];
export type FoundDocuments = Schemas["FoundDocuments"];
export type EnvelopeSummaryRecord = Schemas["SummaryRecordOut"];
export type TenantRetention = Schemas["Retention"];
/** Temporary packages (owner, 2026-12-27): how long a package's uploaded files are kept. */
export type PackageFileRetention = Schemas["FileRetention"];
export type PackageSummary = Schemas["PackageSummary"];
export type RecordRetention = Schemas["RecordRetention"];
// Envelope types, slice 1 (owner, 2026-12-22): fields, forms, envelope types.
export type FieldDefinition = Schemas["DefinitionOut"];
export type DefinitionList = Schemas["DefinitionList"];
export type FormType = Schemas["FormOut"];
export type FormList = Schemas["FormList"];
export type EnvelopeType = Schemas["EnvelopeOut"];
export type EnvelopeList = Schemas["EnvelopeList"];
export type DocumentEnvelopeView = Schemas["DocumentEnvelopeView"];
export type EnvelopeProposal = Schemas["ProposalOut"];
export type BillingPage = Schemas["BillingOut"];
export type BillingRow = Schemas["BillingRow"];

export type Api = ReturnType<typeof createClient<paths>>;

/** An API error: the HTTP status and the API's short code (`detail`). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
    this.name = "ApiError";
  }
}

export function errorFrom(status: number, body: unknown): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return new ApiError(status, detail);
  if (status === 422) return new ApiError(status, "invalid_input");
  return new ApiError(status, `http_${status}`);
}

/** The API's code for a tenant session older than it may be (owner, 2026-12-13). */
export const SESSION_EXPIRED = "session_expired";

/** Whether the API refused the request because the session is too old: 401 with that code. */
export async function saysSessionExpired(response: Response): Promise<boolean> {
  if (response.status !== 401) return false;
  const body = (await response
    .clone()
    .json()
    .catch(() => null)) as { detail?: unknown } | null;
  return body?.detail === SESSION_EXPIRED;
}

/**
 * `onSessionExpired` is called when the API refuses a request because the session's sign-in
 * is older than a session may last: the portal then ends the session on its sign-in screen,
 * whichever page made the request.
 */
export function apiClient(token: () => string | null, onSessionExpired?: () => void): Api {
  const auth: Middleware = {
    onRequest({ request }) {
      const value = token();
      if (value) request.headers.set("Authorization", `Bearer ${value}`);
      return request;
    },
    async onResponse({ response }) {
      if (onSessionExpired && (await saysSessionExpired(response))) onSessionExpired();
      return response;
    },
  };
  const client = createClient<paths>({ baseUrl: "" });
  client.use(auth);
  return client;
}

/** Unwrap an openapi-fetch result: the data, or an ApiError. */
export async function call<T>(
  promise: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await promise;
  if (!response.ok) throw errorFrom(response.status, error);
  return data as T;
}
