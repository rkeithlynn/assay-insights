/** The signed-in portal: MFA setup first if required, otherwise the shell and its screens. */

import { BrowserRouter, Navigate, Route, Routes } from "react-router";

import { Backdrop } from "./components/Backdrop";
import { canSee, landingFor } from "./navigation";
import { AdminIngestion } from "./pages/AdminIngestion";
import { Ask } from "./pages/Ask";
import { ContractAnalysis } from "./pages/ContractAnalysis";
import { EnvelopeSummary } from "./pages/EnvelopeSummary";
import { Audit } from "./pages/Audit";
import { Billing } from "./pages/Billing";
import { Home } from "./pages/Home";
import { Ingestion } from "./pages/Ingestion";
import { MfaSetup } from "./pages/MfaSetup";
import { Settings } from "./pages/Settings";
import { Tenants } from "./pages/Tenants";
import { Upload } from "./pages/Upload";
import { Users } from "./pages/Users";
import { useSession } from "./session";
import { Shell } from "./Shell";

export function App() {
  const { me, pool } = useSession();
  // A tenant user without MFA can use nothing else until it is set up (the API refuses
  // every other route with mfa_required).
  if (me.mfa_required) return <MfaSetup />;
  const role = me.role;
  const landing = landingFor(role);
  return (
    <BrowserRouter>
      <Shell>
        <Routes>
          {/* The two home pages have a backdrop (owner, 2026-12-01): the tenant portal's
              Home, and Tenants, where the admin portal's roles land. No other screen. */}
          {canSee(role, "/") && (
            <Route
              path="/"
              element={
                <Backdrop kind="tenant">
                  <Home />
                </Backdrop>
              }
            />
          )}
          {canSee(role, "/ask") && <Route path="/ask" element={<Ask />} />}
          {canSee(role, "/analysis") && <Route path="/analysis" element={<ContractAnalysis />} />}
          {canSee(role, "/summary") && <Route path="/summary" element={<EnvelopeSummary />} />}
          {canSee(role, "/upload") && <Route path="/upload" element={<Upload />} />}
          {canSee(role, "/ingestion") && (
            <Route path="/ingestion" element={pool.kind === "platform" ? <AdminIngestion /> : <Ingestion />} />
          )}
          {canSee(role, "/tenants") && (
            <Route
              path="/tenants"
              element={
                <Backdrop kind="admin">
                  <Tenants />
                </Backdrop>
              }
            />
          )}
          {canSee(role, "/users") && <Route path="/users" element={<Users />} />}
          {canSee(role, "/settings") && <Route path="/settings" element={<Settings />} />}
          {canSee(role, "/audit") && <Route path="/audit" element={<Audit />} />}
          {canSee(role, "/billing") && <Route path="/billing" element={<Billing />} />}
          <Route path="*" element={<Navigate to={landing} replace />} />
        </Routes>
      </Shell>
    </BrowserRouter>
  );
}
