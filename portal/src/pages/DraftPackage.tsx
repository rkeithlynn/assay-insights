/**
 * A draft loan package, before it is signed (owner, 2026-12-27): choose its files, say what
 * each one is, upload them, and choose a package whose files have been read. On
 * the two pages that take one. **A tenant user is sent only the packages they made, and a
 * tenant admin all of the organization's** (owner, 2026-12-28; the API decides it): an
 * admin's list says who made another person's. The page that shows this block says what is done
 * with the chosen package; this block names neither page and none of what they make.
 *
 * **Nothing uploaded here becomes a document.** The files go to the package's own upload
 * links and are removed for good when the organization's period is over, or at once when
 * they are taken back here.
 *
 * **No file name is sent.** The browser keeps the names: the API is told each file's kind,
 * type, size and SHA-256, and answers with a link signed for exactly that content. A file is
 * matched to its link by its SHA-256.
 *
 * What a file is said to be is the person's word; code checks what it can (the type a kind
 * may have, here and again in the API; what the bytes really are, when they are read).
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import FileInput from "@cloudscape-design/components/file-input";
import FormField from "@cloudscape-design/components/form-field";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useEffect, useRef, useState } from "react";

import { call, type PackageSummary } from "../api/client";
import { Confirm } from "../components/Confirm";
import { useSession } from "../session";
import { putFile, runLimited, sha256Hex } from "../upload";
import { useLoad } from "../useLoad";
import {
  fileLabel,
  fileProblemText,
  inProgress,
  KINDS,
  MAX_PACKAGE_FILES,
  mediaTypeOf,
  packageLabel,
  packageMessage,
  FILES_REMOVED_ONCE_READ,
  packageStateText,
  type PackageFileKind,
  setProblem,
  UPLOAD_TEXT,
  usable,
} from "./packageText";

const WRAP = { overflowWrap: "anywhere" } as const;
/** How often the state of a package that is not finished is asked for, and for how long. */
export const POLL_MS = 5_000;
export const POLL_FOR_MS = 30 * 60_000;

interface Row {
  key: number;
  file: File;
  kind: PackageFileKind | null;
}

export function DraftPackage({
  chosen,
  onChoose,
  disabled = false,
}: {
  chosen: string | null;
  onChoose: (packageId: string | null) => void;
  disabled?: boolean;
}) {
  const { api, me } = useSession();
  const nextKey = useRef(1);
  const [rows, setRows] = useState<Row[]>([]);
  const [sending, setSending] = useState<{ done: number; of: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [made, setMade] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const fetchPackages = useCallback(async () => call(api.GET("/api/packages")), [api]);
  const packages = useLoad(fetchPackages);
  const all = packages.data?.packages ?? [];
  const ready = all.filter(usable);
  const waiting = all.filter(inProgress);
  const mine = all.find((p) => p.id === made) ?? null;

  // Asked again while a package is being checked or read, for a bounded time after the last
  // thing the person did here.
  const { reload } = packages;
  const [since, setSince] = useState(() => Date.now());
  const anyWaiting = waiting.length > 0;
  useEffect(() => {
    if (!anyWaiting) return;
    const timer = window.setInterval(() => {
      if (Date.now() - since > POLL_FOR_MS) window.clearInterval(timer);
      else void reload();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [anyWaiting, reload, since]);

  // A package uploaded here is chosen once its files have been read; one that ended is let go.
  const chooseMine = mine !== null && usable(mine);
  const chosenGone = chosen !== null && packages.data !== null && !ready.some((p) => p.id === chosen);
  const offered = useRef<string | null>(null);
  useEffect(() => {
    if (chooseMine && offered.current !== made) {
      offered.current = made;
      onChoose(made);
    } else if (chosenGone) onChoose(null);
  }, [chooseMine, chosenGone, made, onChoose]);

  const problem = setProblem(rows);
  const add = (files: File[]) => {
    setError(null);
    setRows((now) => [...now, ...files.map((file) => ({ key: nextKey.current++, file, kind: null }))]);
  };

  const upload = async () => {
    setError(null);
    setSending({ done: 0, of: rows.length });
    try {
      // One at a time: a file is read whole to be hashed, and twelve can be large together.
      const hashed: { row: Row; sha256: string }[] = [];
      for (const row of rows) hashed.push({ row, sha256: await sha256Hex(row.file) });
      const created = await call(
        api.POST("/api/packages", {
          body: {
            files: hashed.map(({ row, sha256 }) => ({
              kind: row.kind ?? "other",
              media_type: mediaTypeOf(row.file) ?? "application/pdf",
              size_bytes: row.file.size,
              sha256,
            })),
          },
        }),
      );
      const bySha = new Map(hashed.map(({ row, sha256 }) => [sha256, row.file]));
      const sent = await runLimited(
        created.files.map((entry) => async () => {
          const file = bySha.get(entry.sha256);
          if (!file) throw new Error("no file for this link");
          await putFile({ url: entry.upload.url, method: "PUT", headers: entry.upload.headers }, file, () => undefined);
          setSending((now) => (now ? { ...now, done: now.done + 1 } : now));
        }),
      );
      if (sent.some((result) => result.status === "rejected")) {
        // A package is whole or it is nothing: what did arrive is taken back.
        await call(api.POST("/api/packages/{package_id}/withdraw", { params: { path: { package_id: created.id } } })).catch(() => undefined);
        setError(UPLOAD_TEXT.notWhole);
      } else {
        setMade(created.id);
        setRows([]);
      }
      setSince(Date.now());
      await reload();
    } catch (caught) {
      setError(packageMessage(caught));
    } finally {
      setSending(null);
    }
  };

  const remove = async () => {
    if (removing === null) return;
    setBusy(true);
    setError(null);
    try {
      await call(api.POST("/api/packages/{package_id}/withdraw", { params: { path: { package_id: removing } } }));
      if (removing === made) setMade(null);
      await reload();
    } catch (caught) {
      setError(packageMessage(caught));
    } finally {
      setBusy(false);
      setRemoving(null);
    }
  };

  const options: SelectProps.Option[] = ready.map((p) => ({ value: p.id, label: packageLabel(p) }));
  const shown: PackageSummary[] = mine && !usable(mine) && !waiting.includes(mine) ? [mine, ...waiting] : waiting;

  return (
    <SpaceBetween size="m">
      <Box color="text-body-secondary" data-testid="package-never-kept">
        {me.role === "tenant-admin" ? UPLOAD_TEXT.neverKept : UPLOAD_TEXT.neverKeptUser}
      </Box>
      <FormField label={UPLOAD_TEXT.add} description={UPLOAD_TEXT.addHelp}>
        <FileInput
          multiple
          accept=".pdf,.jpg,.jpeg,.png"
          value={[]}
          onChange={({ detail }) => add(detail.value)}
          ariaLabel={UPLOAD_TEXT.add}
        >
          {UPLOAD_TEXT.choose}
        </FileInput>
      </FormField>
      {rows.length > 0 && (
        <div data-testid="package-files">
          <SpaceBetween size="s">
            {rows.map((row) => {
              const wrong = fileProblemText(row.file, row.kind);
              return (
                <FormField key={row.key} label={<span style={WRAP}>{row.file.name}</span>} errorText={wrong ?? undefined}>
                  <SpaceBetween direction="horizontal" size="xs">
                    <div style={{ width: 240 }}>
                      <Select
                        ariaLabel={fileLabel(row.file.name)}
                        placeholder={UPLOAD_TEXT.kindPlaceholder}
                        selectedOption={KINDS.find((k) => k.value === row.kind) ?? null}
                        options={KINDS}
                        disabled={sending !== null}
                        onChange={({ detail }) =>
                          setRows((now) =>
                            now.map((r) => (r.key === row.key ? { ...r, kind: detail.selectedOption.value as PackageFileKind } : r)),
                          )
                        }
                      />
                    </div>
                    <Button
                      variant="icon"
                      iconName="close"
                      ariaLabel={`${UPLOAD_TEXT.leaveOut} ${row.file.name}`}
                      disabled={sending !== null}
                      onClick={() => setRows((now) => now.filter((r) => r.key !== row.key))}
                    />
                  </SpaceBetween>
                </FormField>
              );
            })}
            {problem && (
              <Box color="text-body-secondary" data-testid="package-problem">
                {problem}
              </Box>
            )}
            <span data-testid="package-upload">
              <Button loading={sending !== null} disabled={problem !== null || disabled} onClick={() => void upload()}>
                {UPLOAD_TEXT.upload}
              </Button>
            </span>
          </SpaceBetween>
        </div>
      )}
      {rows.length >= MAX_PACKAGE_FILES && <Box color="text-body-secondary">{UPLOAD_TEXT.most}</Box>}
      {sending && (
        <Box data-testid="package-sending">
          {UPLOAD_TEXT.sending} {sending.done} / {sending.of}
        </Box>
      )}
      {error && (
        <div data-testid="package-error">
          <Alert type="error" dismissible onDismiss={() => setError(null)}>
            {error}
          </Alert>
        </div>
      )}
      {shown.length > 0 && (
        <ul data-testid="package-states" style={{ margin: 0, paddingInlineStart: "1.4em" }}>
          {shown.map((p) => (
            <li key={p.id} data-state={p.status}>
              {packageLabel(p)}: {packageStateText(p)}{" "}
              {inProgress(p) && (
                <Button variant="inline-link" ariaLabel={`${UPLOAD_TEXT.removeNow}: ${packageLabel(p)}`} onClick={() => setRemoving(p.id)}>
                  {UPLOAD_TEXT.removeNow}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {packages.error ? (
        <Alert type="error" action={<Button onClick={() => void reload()}>{UPLOAD_TEXT.retry}</Button>}>
          {packages.error}
        </Alert>
      ) : (
        <FormField label={UPLOAD_TEXT.use} description={UPLOAD_TEXT.useHelp}>
          <SpaceBetween direction="horizontal" size="xs">
            <div style={{ width: 360 }} data-testid="package-choice">
              <Select
                selectedOption={options.find((o) => o.value === chosen) ?? null}
                options={options}
                placeholder={UPLOAD_TEXT.usePlaceholder}
                empty={UPLOAD_TEXT.useNone}
                loadingText={UPLOAD_TEXT.loading}
                statusType={packages.data === null ? "loading" : "finished"}
                disabled={disabled}
                onChange={({ detail }) => onChoose(detail.selectedOption.value ?? null)}
              />
            </div>
            {chosen !== null && !chosenGone && (
              <Button disabled={disabled} onClick={() => setRemoving(chosen)}>
                {UPLOAD_TEXT.removeNow}
              </Button>
            )}
          </SpaceBetween>
        </FormField>
      )}
      {ready.some((p) => p.id === chosen && p.files_removed) && (
        <Box color="text-body-secondary" data-testid="package-files-removed">
          {FILES_REMOVED_ONCE_READ}
        </Box>
      )}
      <Confirm
        request={
          removing === null
            ? null
            : { title: UPLOAD_TEXT.removeTitle, body: UPLOAD_TEXT.removeBody, action: UPLOAD_TEXT.removeNow, run: remove }
        }
        busy={busy}
        onConfirm={() => void remove()}
        onCancel={() => setRemoving(null)}
      />
    </SpaceBetween>
  );
}
