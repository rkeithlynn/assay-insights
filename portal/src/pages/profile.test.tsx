import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, type TenantOut, type TenantProfile, type TenantProfileForAdmins } from "../api/client";
import { messageFor } from "../errors";
import { type Session, SessionContext } from "../session";
import { OrganizationProfile, TenantProfilePanel } from "./ProfilePanel";
import {
  addressLines,
  bodyOf,
  differs,
  draftOf,
  einMasked,
  NOTHING_IS_SENT,
  phoneDigits,
  phoneShown,
  problems,
  type ProfileDraft,
  STATES,
} from "./profile";

// Made up: an EIN's form and no organization's.
const EIN = "00-1234567";
const FOR_ADMINS: TenantProfileForAdmins = {
  legal_name: "Example Lender, LLC",
  display_name: "Example Lender",
  ein_last4: "4567",
  address_line1: "100 Example Street",
  address_line2: "Suite 200",
  city: "Springfield",
  state: "GA",
  zip: "30301-0001",
  country: "US",
  phone: "+14045550100",
  primary_email: "office@example.test",
  billing_email: "billing@example.test",
  alerts_email: "alerts@example.test",
  updated_at: "2026-12-10T15:04:00Z",
};
const OWN: TenantProfile = { ...FOR_ADMINS, ein: EIN };
const EMPTY: TenantProfile = {
  legal_name: "Example Lender, LLC",
  display_name: "Example Lender, LLC",
  ein: null,
  ein_last4: null,
  address_line1: null,
  address_line2: null,
  city: null,
  state: null,
  zip: null,
  country: "US",
  phone: null,
  primary_email: null,
  billing_email: null,
  alerts_email: null,
  updated_at: null,
};

function draft(changed: Partial<ProfileDraft> = {}): ProfileDraft {
  return { ...draftOf(OWN), ...changed };
}

describe("what the profile form holds and sends", () => {
  it("shows an empty field where nothing is set, and sends nothing for it", () => {
    const empty = draftOf(EMPTY);
    expect(empty.ein).toBe("");
    expect(empty.display_name).toBe("Example Lender, LLC");
    expect(bodyOf(empty)).toEqual({
      display_name: "Example Lender, LLC",
      ein: null,
      address_line1: null,
      address_line2: null,
      city: null,
      state: null,
      zip: null,
      phone: null,
      primary_email: null,
      billing_email: null,
      alerts_email: null,
    });
  });

  it("sends every field with its spacing collapsed, and never the legal name or the country", () => {
    const body = bodyOf(draft({ display_name: "  Example   Lender ", city: " Spring  field " }));
    expect(body.display_name).toBe("Example Lender");
    expect(body.city).toBe("Spring field");
    expect(Object.keys(body).sort()).toEqual(
      [
        "address_line1",
        "address_line2",
        "alerts_email",
        "billing_email",
        "city",
        "display_name",
        "ein",
        "phone",
        "primary_email",
        "state",
        "zip",
      ].sort(),
    );
  });

  it("knows when the form differs from the profile, and that a phone number typed another way does not", () => {
    expect(differs(draftOf(OWN), OWN)).toBe(false);
    expect(differs(draft({ phone: "(404) 555-0100" }), OWN)).toBe(false);
    expect(differs(draft({ phone: "404-555-0199" }), OWN)).toBe(true);
    expect(differs(draft({ city: "Shelbyville" }), OWN)).toBe(true);
    expect(differs(draft({ ein: "" }), OWN)).toBe(true);
    expect(differs(draft({ city: " Springfield " }), OWN)).toBe(false);
  });
});

describe("what is wrong with a value, before it is sent", () => {
  it("finds nothing wrong with a whole profile or an empty one", () => {
    expect(problems(draftOf(OWN))).toEqual({});
    expect(problems(draftOf(EMPTY))).toEqual({});
  });

  it("needs a display name", () => {
    expect(problems(draft({ display_name: "   " })).display_name).toBe("Enter a display name.");
    expect(problems(draft({ display_name: "x".repeat(201) })).display_name).toBe("Enter at most 200 characters.");
  });

  it("takes an EIN only in its own form, and says so of a Social Security number's", () => {
    expect(problems(draft({ ein: "12-3456789" })).ein).toBeUndefined();
    for (const typed of ["123456789", "12-345678", "AB-1234567", "12 3456789"]) {
      expect(problems(draft({ ein: typed })).ein).toBe("Enter the EIN as two digits, a hyphen and seven digits: 12-3456789.");
    }
    expect(problems(draft({ ein: "123-45-6789" })).ein).toContain("Social Security number");
  });

  it("takes a ZIP code as five digits, or nine with a hyphen", () => {
    expect(problems(draft({ zip: "30301" })).zip).toBeUndefined();
    expect(problems(draft({ zip: "30301-0001" })).zip).toBeUndefined();
    for (const typed of ["3030", "30301-12", "K1A 0B1", "303010001"]) {
      expect(problems(draft({ zip: typed })).zip).toBe("Enter a ZIP code as 12345 or 12345-6789.");
    }
  });

  it("takes a United States phone number however it is typed, and no other", () => {
    for (const typed of ["404-555-0100", "(404) 555-0100", "404.555.0100", "1 404 555 0100", "+1 (404) 555-0100"]) {
      expect(phoneDigits(typed)).toBe("4045550100");
      expect(problems(draft({ phone: typed })).phone).toBeUndefined();
    }
    for (const typed of ["555-0100", "+44 20 7946 0958", "104-555-0100", "call me", "404-555-0100 x12", "404+5550100"]) {
      expect(phoneDigits(typed)).toBeNull();
      expect(problems(draft({ phone: typed })).phone).toContain("United States phone number");
    }
  });

  it("takes only a state from the list, and needs a first address line for a second", () => {
    expect(problems(draft({ state: "ga" })).state).toBeUndefined();
    expect(problems(draft({ state: "ZZ" })).state).toBe("Choose a state from the list.");
    expect(problems(draft({ address_line1: "" })).address_line1).toBe("Enter the first address line.");
    expect(problems(draft({ address_line1: "", address_line2: "" }))).toEqual({});
  });

  it("takes only what reads as an email address, in each of the three fields", () => {
    for (const field of ["primary_email", "billing_email", "alerts_email"] as const) {
      expect(problems(draft({ [field]: "not-an-address" }))[field]).toBe("Enter an email address, such as name@example.com.");
      expect(problems(draft({ [field]: "two@@example.test" }))[field]).toBeDefined();
      expect(problems(draft({ [field]: "" }))[field]).toBeUndefined();
    }
  });

  it("has the 59 postal abbreviations the API accepts, each once", () => {
    expect(STATES).toHaveLength(59);
    expect(new Set(STATES.map((s) => s.value)).size).toBe(59);
    expect(STATES.every((s) => /^[A-Z]{2}$/.test(s.value))).toBe(true);
  });
});

describe("how a profile is shown", () => {
  it("shows an EIN to roles that may not read it as its last four digits", () => {
    expect(einMasked("4567")).toBe("••-•••4567");
    expect(einMasked(null)).toBe("Not set");
  });

  it("writes a stored phone number as people do", () => {
    expect(phoneShown("+14045550100")).toBe("(404) 555-0100");
    expect(phoneShown(null)).toBe("");
    expect(phoneShown("something else")).toBe("something else");
  });

  it("puts an address on up to three lines", () => {
    expect(addressLines(FOR_ADMINS)).toEqual(["100 Example Street", "Suite 200", "Springfield, GA 30301-0001"]);
    expect(addressLines({ ...FOR_ADMINS, address_line2: null, zip: null })).toEqual(["100 Example Street", "Springfield, GA"]);
    expect(addressLines(EMPTY)).toEqual([]);
  });

  it("has words for every refusal the profile routes give", () => {
    for (const code of [
      "profile_not_found",
      "display_name_invalid",
      "ein_invalid",
      "ein_is_ssn",
      "address_invalid",
      "state_invalid",
      "zip_invalid",
      "phone_invalid",
      "email_invalid",
      "profile_value_invalid",
      "tenant_name_invalid",
    ]) {
      const text = messageFor(new ApiError(422, code));
      expect(text, code).not.toContain(code);
      expect(text.length, code).toBeGreaterThan(20);
    }
  });
});

// --- The two panels ---------------------------------------------------------------------------

interface Calls {
  get: ReturnType<typeof vi.fn>;
  put: ReturnType<typeof vi.fn>;
  reloadMe: ReturnType<typeof vi.fn>;
}

function session(answer: unknown): { value: Session; calls: Calls } {
  const calls: Calls = {
    get: vi.fn(() => Promise.resolve({ data: answer, response: { ok: true, status: 200 } })),
    put: vi.fn(() => Promise.resolve({ data: answer, response: { ok: true, status: 200 } })),
    reloadMe: vi.fn(() => Promise.resolve()),
  };
  const value = { api: { GET: calls.get, PUT: calls.put }, reloadMe: calls.reloadMe } as unknown as Session;
  return { value, calls };
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("the organization profile on Settings", () => {
  it("shows the legal name as words, the EIN in full, and says nothing is sent to the addresses", async () => {
    const { value } = session(OWN);
    render(
      <SessionContext.Provider value={value}>
        <OrganizationProfile />
      </SessionContext.Provider>,
    );
    expect(await screen.findByTestId("legal-name")).toHaveTextContent("Example Lender, LLC");
    // The legal name is no field: there is nothing to type it into.
    expect(screen.queryByRole("textbox", { name: "Legal name" })).toBeNull();
    expect(screen.getByText("Only Assay Insights can change the legal name.")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "EIN" })).toHaveValue(EIN);
    expect(screen.getByRole("textbox", { name: "Display name" })).toHaveValue("Example Lender");
    expect(screen.getByRole("textbox", { name: "Phone" })).toHaveValue("(404) 555-0100");
    expect(screen.getByTestId("nothing-is-sent")).toHaveTextContent(NOTHING_IS_SENT);
    expect(screen.getByRole("button", { name: "Save profile" })).toBeDisabled();
  });

  it("saves what was typed, and reloads the banner's name when the display name changed", async () => {
    const { value, calls } = session(OWN);
    render(
      <SessionContext.Provider value={value}>
        <OrganizationProfile />
      </SessionContext.Provider>,
    );
    const name = await screen.findByRole("textbox", { name: "Display name" });
    await userEvent.clear(name);
    await userEvent.type(name, "Example Lending");
    await userEvent.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Organization profile saved.")).toBeInTheDocument();
    expect(calls.put).toHaveBeenCalledExactlyOnceWith("/api/settings/profile", {
      body: {
        display_name: "Example Lending",
        ein: EIN,
        address_line1: "100 Example Street",
        address_line2: "Suite 200",
        city: "Springfield",
        state: "GA",
        zip: "30301-0001",
        phone: "(404) 555-0100",
        primary_email: "office@example.test",
        billing_email: "billing@example.test",
        alerts_email: "alerts@example.test",
      },
    });
    expect(calls.reloadMe).toHaveBeenCalledOnce();
  });

  it("does not send a value that is not in its form, and says what is wrong", async () => {
    const { value, calls } = session(OWN);
    render(
      <SessionContext.Provider value={value}>
        <OrganizationProfile />
      </SessionContext.Provider>,
    );
    const ein = await screen.findByRole("textbox", { name: "EIN" });
    await userEvent.clear(ein);
    await userEvent.type(ein, "123-45-6789");
    expect(await screen.findByText(/has the form of a Social Security number/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save profile" })).toBeDisabled();
    expect(calls.put).not.toHaveBeenCalled();
    expect(calls.reloadMe).not.toHaveBeenCalled();
  });
});

describe("a tenant's profile in the admin portal", () => {
  const tenant = { id: "00000000-0000-4000-8000-0000000000a1", name: "Example Lender, LLC", kind: "business" } as unknown as TenantOut;

  function show(canEdit: boolean, answer: unknown = FOR_ADMINS) {
    const { value, calls } = session(answer);
    const renamed = vi.fn();
    render(
      <SessionContext.Provider value={value}>
        <TenantProfilePanel tenant={tenant} canEdit={canEdit} onRenamed={renamed} />
      </SessionContext.Provider>,
    );
    return { calls, renamed };
  }

  it("shows the EIN as its last four digits, and says nothing is sent to the addresses", async () => {
    show(false);
    expect(await screen.findByText("••-•••4567")).toBeInTheDocument();
    expect(screen.getByText("Springfield, GA 30301-0001")).toBeInTheDocument();
    expect(screen.getByText("(404) 555-0100")).toBeInTheDocument();
    expect(screen.getByTestId("nothing-is-sent")).toHaveTextContent(NOTHING_IS_SENT);
    // Read-only: nothing to type into, and the master user has no way to change the name.
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Change legal name" })).toBeNull();
  });

  it("says Not set where a tenant entered nothing", async () => {
    show(false, { ...EMPTY, ein: undefined });
    expect(await screen.findAllByText("Not set")).toHaveLength(6);
    expect(screen.getByText("Never")).toBeInTheDocument();
  });

  it("lets the master admin change the legal name, and nothing else", async () => {
    const { calls, renamed } = show(true);
    await userEvent.click(await screen.findByRole("button", { name: "Change legal name" }));
    const dialog = await screen.findByRole("dialog");
    const input = within(dialog).getByRole("textbox", { name: "Legal name" });
    expect(input).toHaveValue("Example Lender, LLC");
    // The same name is nothing to save.
    expect(within(dialog).getByRole("button", { name: "Change legal name" })).toBeDisabled();
    await userEvent.clear(input);
    await userEvent.type(input, "  Example Lender,   Inc. ");
    await userEvent.click(within(dialog).getByRole("button", { name: "Change legal name" }));
    expect(await screen.findByText("Legal name changed.")).toBeInTheDocument();
    expect(calls.put).toHaveBeenCalledExactlyOnceWith("/api/admin/tenants/{tenant_id}/name", {
      params: { path: { tenant_id: tenant.id } },
      body: { name: "Example Lender, Inc." },
    });
    expect(renamed).toHaveBeenCalledOnce();
  });
});
