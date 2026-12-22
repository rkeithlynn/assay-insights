/**
 * What the Reset MFA dialog says (owner, 2026-12-21): what the reset does, and which link the
 * user should follow afterwards. On the tenant portal's set-up page their app lists the new
 * entry as "Assay Insights" with their email; if they sign in the usual way instead, Cognito's
 * own page sets the app up and the entry is named after the sign-in address.
 */

import Box from "@cloudscape-design/components/box";
import SpaceBetween from "@cloudscape-design/components/space-between";

import { setupUrl } from "../setup";

export function ResetMfaBody({ who, host }: { who: string; host: string | undefined }) {
  return (
    <SpaceBetween size="s">
      <Box>
        Remove the authenticator of {who} and sign them out everywhere? They must set one up again before
        they can sign in.
      </Box>
      {host && (
        <Box>
          Send them this link to do it. They enter their email and their own password there, and their app
          lists the new entry as Assay Insights:
          <br />
          <Box variant="code" data-testid="reset-mfa-link">
            {setupUrl(host)}
          </Box>
        </Box>
      )}
    </SpaceBetween>
  );
}
