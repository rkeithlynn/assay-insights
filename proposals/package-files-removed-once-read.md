# A package's files removed once they have been read (a proposal, no code)

Asked by the owner on 2026-12-28: with the photo ID period at "deleted once read", what
removes the files and the text, and when?

## Built (Head 59, 2026-12-28)

The owner approved it as proposed on 2026-12-28. It is built on `head-59`, not deployed. The
record is in CLAUDE.md. "Today", below, is how it was before.

## Today

It is a day, not the read. With a period of 0:

- Nothing is removed when a package has been read.
- The sweeper ends the package once it is a day old. The uploaded files and the text read
  from them go together, about five minutes later. Withdrawing a package does the same at
  once.
- Settings says "0 removes a package's files once they have been read, and within a day at
  the latest". Only the second half is true.

## Proposed

**When the period is 0, the uploaded files go at the first sweep after the read is recorded:
within about five minutes of it.** The package stays usable.

| | Removed | When |
| --- | --- | --- |
| The uploaded files: the photographs of an ID, the pay stub, the PDFs | Yes | At the next sweep after the read, whether it succeeded or failed for good |
| The text and values read from them | No | With the package: after a day, or when it is withdrawn |

- **An analysis and a summary still work.** Both read the text object and never an uploaded
  file.
- **Nothing reads the files again.** A package with a recorded read is never read a second
  time.
- **The proof is as today.** Each file is marked removed when S3 accepts the removal, and
  "seen gone" only after a listing is empty and the upload links have ended (15 minutes
  after the package was made), because a link still open could put the same file back.
- An audit row says how many files were removed and why (`read`).
- The page says "Its files were removed once they had been read" beside such a package.
- A tenant that changes its period to 0 has it applied to packages already read.

## What stays, plainly

**The text of an ID, its whole number included, stays for up to a day.** Removing it at the
read would end the analysis. Two ways to shorten that, if wanted:

1. A shorter life for the package itself when the period is 0: hours, not a day.
2. The ID's number cut to its last four in the text object. The model would then never see
   it whole either. It would also weaken the check digits of a passport's zone.

## Widenings

None: the sweeper already holds the session that removes a package's uploaded files, and the
lookup that names tenants with ready packages. No migration, no permission, no new resource.

## Size

One small head: the sweeper, one audit reason, the page's words, their tests. Until it is
built, the sentence on Settings should say a day. That is one line, and can go in the same
head.
