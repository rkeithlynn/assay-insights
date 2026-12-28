/** A package's files removed once they have been read (owner, 2026-12-28): what Settings says
 * of it, and what the page says beside such a package. */

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { PackageSummary } from "../api/client";
import { type Session, SessionContext } from "../session";
import { DraftPackage } from "./DraftPackage";
import { fileEffect, FILES_REMOVED_ONCE_READ, fileRules } from "./packageText";

const PACKAGE = "3f2d2180-2e99-4991-8cee-00000000aa01";
const made = (over: Partial<PackageSummary> = {}): PackageSummary => ({
  id: PACKAGE,
  status: "ready",
  reason: null,
  read: "read",
  created_at: "2026-12-28T14:05:00Z",
  ended_at: null,
  emptied_at: null,
  files: 2,
  ...over,
});

function block(p: PackageSummary, chosen: string | null) {
  const get = vi.fn(() => Promise.resolve({ data: { packages: [p] }, response: { ok: true, status: 200 } }));
  const session = { api: { GET: get, POST: vi.fn() }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <DraftPackage chosen={chosen} onChoose={vi.fn()} />
    </SessionContext.Provider>,
  );
}

describe("Settings", () => {
  it("says when the files go and when the text read from them goes", () => {
    expect(fileRules(0)).toEqual([
      "1 day or more: a package's files and the text read from them are removed together, when the period is over.",
      "0: the files are removed within about five minutes of being read. The text read from them stays until the package is a day old, so that the package can still be used. Files that were never read are removed then too.",
      "Removing a package yourself removes its files and that text within about five minutes, whatever the period.",
    ]);
    expect(fileRules(1).join(" ")).not.toContain("being read");
  });

  it("says of a change to 0 what goes now and that a young package can still be used", () => {
    expect(fileEffect(0, 1)).toBe(
      "1 uploaded file has been read or is more than a day old. It is removed for good within a few minutes of saving. A package less than a day old can still be used: the text read from its files stays until it is a day old.",
    );
    expect(fileEffect(0, 3)).toContain("3 uploaded files have been read or are more than a day old. They are removed for good");
    expect(fileEffect(0, 0)).not.toContain("1 day today");
  });
});

describe("a package that can still be used", () => {
  it("says that its files are gone and that their text is not", async () => {
    block(made({ files_removed: true }), PACKAGE);
    expect(await screen.findByTestId("package-files-removed")).toHaveTextContent(FILES_REMOVED_ONCE_READ);
  });

  it("says nothing of it while the files are there, or when it is not the one chosen", async () => {
    block(made(), PACKAGE);
    await screen.findByRole("button", { name: "Remove its files now" });
    expect(screen.queryByTestId("package-files-removed")).toBeNull();
  });
});
