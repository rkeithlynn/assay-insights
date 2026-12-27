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
  // Contract Analysis (owner, 2026-12-25).
  analysis_model_not_available: "That model is not available for Contract Analysis. Choose another.",
  document_not_ready: "One of the documents is not ready. Only ready documents can be analysed.",
  document_given_twice: "A document was chosen twice.",
  analysis_too_many_pages: "The documents have more pages together than one analysis reads (120). Choose fewer.",
  analysis_too_large:
    "The documents have more text together than this model reads at once. Choose fewer documents, or a model with more room.",
  analysis_over_cost_cap: "This analysis could cost more than the limit for one analysis. Choose fewer documents or another model.",
  document_text_unavailable: "A document's text could not be read. Try again.",
  analysis_not_available: "Contract Analysis is not available on this system.",
  analysis_not_found: "That analysis was not found.",
  // The Envelope summary and retention (owner, 2026-12-27).
  summary_model_not_available: "That model is not available to your organization for the Envelope summary. Choose another.",
  summary_not_available: "The Envelope summary is not available on this system.",
  retention_not_changed: "The retention period could not be saved. Refresh the page and try again.",
  // Build step 6, second half: process again, mark as reviewed, the companion file.
  not_reprocessable: "This document cannot be processed again.",
  attempt_running: "This document is being processed, or was a few minutes ago. Try again shortly.",
  not_needs_review: "This document is not waiting for review. Refresh the page.",
  companion_not_allowed: "A companion file cannot be attached to this document.",
  companion_pending: "A companion file for this document is already on its way. Wait for it to finish.",
  // Envelope types, slice 1 (owner, 2026-12-22): fields, forms, envelope types.
  code_taken: "A form or an envelope type already has this code.",
  code_not_allowed: "This code is reserved or not in the right form. Use up to 10 capital letters and digits.",
  too_many_forms: "Your organization has as many forms as it may have.",
  too_many_envelope_types: "Your organization has as many envelope types as it may have.",
  too_many_field_definitions: "Your organization has as many fields as it may have.",
  too_many_fields: "A form may use at most 40 fields.",
  field_not_allowed: "A field in this form is not one it can use. Refresh the page and choose again.",
  platform_field_unknown: "A field in this form is not one of the platform's. Refresh the page and choose again.",
  field_used_twice: "A form uses each field once.",
  field_definition_retired: "A retired field cannot be added to a form.",
  field_definition_not_found: "That field no longer exists. Refresh the page.",
  field_definition_in_use: "A form still uses this field. Take it out of every form before retiring it.",
  field_name_taken: "Another field already has this name.",
  field_name_is_the_platforms: "This is the name of one of the platform's own fields. Use that field in a form, or choose another name.",
  field_name_not_allowed: "Use only letters, digits, spaces and - ' & . , / ( ) in a field's name.",
  sensitive_is_not_taken_back: "Once a field is marked sensitive it stays so.",
  forms_not_allowed: "An envelope type may hold at most 20 forms.",
  form_not_allowed: "A form in this envelope type is not one it can hold. Refresh the page and choose again.",
  built_in_form_unknown: "A form in this envelope type is not one of the built-in forms. Refresh the page and choose again.",
  pages_not_allowed: "A number of pages is from 1 to 1000, and the fewest cannot be more than the most.",
  form_used_twice: "An envelope type holds each form once.",
  form_not_found: "That form no longer exists. Refresh the page.",
  form_retired: "A retired form cannot be added to an envelope type.",
  envelope_type_not_found: "That envelope type no longer exists. Refresh the page.",
  envelope_type_retired: "That envelope type is retired. Choose another.",
  reason_never_ignored: "One of those reasons can never be ignored.",
  reason_not_ignorable: "One of those reasons is not one an envelope type can ignore.",
  status_not_allowed: "That status is not one to choose from.",
};

/** Codes after which the user must sign in again. */
export const SIGN_IN_AGAIN = new Set(["role_mismatch", "session_revoked", "invalid_token", "session_expired"]);

export function messageFor(error: unknown): string {
  if (error instanceof ApiError) {
    return MESSAGES[error.code] ?? `The request failed (${error.code}).`;
  }
  return "Something went wrong. Check your connection and try again.";
}
