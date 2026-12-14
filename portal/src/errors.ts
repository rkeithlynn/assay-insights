/** Plain-language messages for the API's error codes (`detail`). */

import { ApiError } from "./api/client";

const MESSAGES: Record<string, string> = {
  user_exists: "A user with that email address is already in this organization.",
  email_in_use: "That email address is already used by another organization.",
  last_admin: "The organization must keep at least one admin who is not disabled.",
  cannot_change_self: "You cannot change your own role or disable yourself.",
  wrong_state: "The user is not in a state that allows this. Refresh the list and try again.",
  user_not_found: "That user no longer exists. Refresh the list.",
  tenant_not_found: "That tenant no longer exists. Refresh the list.",
  not_failed: "Only a tenant whose provisioning failed can be retried.",
  status_change_not_allowed: "The tenant's status does not allow that change.",
  first_admin_unknown: "The tenant's first admin is not on record, so it cannot be retried.",
  cognito_failed: "The sign-in service did not respond. Try again in a minute.",
  forbidden: "You do not have permission to do that.",
  mfa_required: "Set up multi-factor authentication to continue.",
  tenant_suspended: "Your organization's access is suspended. Contact Assay Insights.",
  tenant_not_active: "Your organization is not active yet.",
  user_disabled: "Your account is disabled. Contact your organization's admin.",
  account_not_found: "No account was found for this sign-in.",
  role_mismatch: "Your role has changed. Sign in again.",
  session_revoked: "Your session has ended. Sign in again.",
  invalid_token: "Your session has ended. Sign in again.",
  // A tenant session older than a session may last (owner, 2026-12-13).
  session_expired: "Your session has ended. Sign in again.",
  invalid_input: "Some of the values are not valid.",
  model_not_available: "That model is not available to your organization.",
  model_not_in_catalog: "That model is not in the catalog or not approved for that job.",
  // The tenant page limit.
  page_limit_over_ceiling: "That is more pages than your organization may allow. Choose a number up to the ceiling shown.",
  page_ceiling_over_platform: "That is more pages than the platform allows. Choose a number up to the one shown.",
  // A tenant's profile (owner, 2026-12-13).
  profile_not_found: "Your organization's profile is not available. Contact Assay Insights.",
  display_name_invalid: "Enter a display name of 1 to 200 characters.",
  ein_invalid: "Enter the EIN as two digits, a hyphen and seven digits: 12-3456789.",
  ein_is_ssn: "That has the form of a Social Security number. Enter the organization's EIN, as 12-3456789.",
  address_invalid: "Check the address: each line may have up to 100 characters, the city up to 60, and a second line needs a first.",
  state_invalid: "Choose a state from the list.",
  zip_invalid: "Enter a ZIP code as 12345 or 12345-6789.",
  phone_invalid: "Enter a United States phone number with its area code: (404) 555-0100.",
  email_invalid: "Enter an email address, such as name@example.com.",
  profile_value_invalid: "A value has characters that cannot be stored. Type it again.",
  tenant_name_invalid: "Enter a legal name of 1 to 200 characters.",
  invalid_range: "Choose a date range of up to 13 months, with the start before the end.",
  // AI questions (owner, 2026-12-07).
  query_not_available: "Asking questions is not switched on for this environment.",
  query_model_not_available: "Your organization's AI query model cannot answer questions yet. A tenant admin can choose another in Settings.",
  // The cap per question (owner, 2026-12-13): refused before any model was called.
  question_over_cost_cap:
    "This question was not sent. With the AI query model your organization selected, one question could cost more than the limit set for a single question. A tenant admin can choose a less costly model in Settings.",
  answer_failed: "The answer could not be produced. Try asking again.",
  conversation_not_found: "That conversation is not available. Start a new one.",
  question_empty: "Type a question first.",
  // Build step 6: batches and uploads.
  batch_already_open: "You already have an open batch. Close or discard it first.",
  batch_not_open: "That batch is no longer open. Refresh the page.",
  batch_not_found: "That batch no longer exists. Refresh the page.",
  not_batch_owner: "Only the admin who opened a batch can change it.",
  batch_not_ready: "The batch cannot close yet. See the files marked below.",
  file_not_found: "That file is no longer in the batch. Refresh the page.",
  unsupported_file_type: "Only PDF files and their JSON companion files can be uploaded.",
  invalid_file_name: "A file name may not be empty or contain slashes or control characters.",
  file_too_large: "A PDF may be at most 100 MB and a companion file at most 64 KB.",
  empty_file: "That file is empty.",
  duplicate_file_name: "The batch already has a file with that name.",
  too_many_pdfs: "A batch may hold at most 200 PDFs.",
  too_many_companion_files: "A batch may hold at most one companion file per PDF.",
  too_many_files_in_request: "Add at most 50 files at a time.",
  // Marking several documents as reviewed: more were sent than the stack's limit allows.
  too_many_documents: "Too many documents were selected to mark at once. Select fewer and try again.",
  no_files: "Choose at least one file.",
  storage_unavailable: "Storage did not respond. Try again in a minute.",
  pdf_not_available: "This document's PDF is not available to view.",
  document_not_found: "That document was not found.",
  // Build step 6, second half: process again, mark as reviewed, the companion file.
  not_reprocessable: "This document cannot be processed again.",
  attempt_running: "This document is being processed, or was a few minutes ago. Try again shortly.",
  not_needs_review: "This document is not waiting for review. Refresh the page.",
  companion_not_allowed: "A companion file cannot be attached to this document.",
  companion_pending: "A companion file for this document is already on its way. Wait for it to finish.",
};

/** Codes after which the user must sign in again. */
export const SIGN_IN_AGAIN = new Set(["role_mismatch", "session_revoked", "invalid_token", "session_expired"]);

export function messageFor(error: unknown): string {
  if (error instanceof ApiError) {
    return MESSAGES[error.code] ?? `The request failed (${error.code}).`;
  }
  return "Something went wrong. Check your connection and try again.";
}
