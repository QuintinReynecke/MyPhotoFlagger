import { useCallback, useEffect, useRef, useState } from "react";
import { api, formatDateTime, relativeTime, vaultImageUrl } from "../api";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  Icon,
  IconButton,
  Modal,
  SectionHeading,
  Spinner,
  inputClass,
  useToast,
} from "./ui";

function summarize(results) {
  const added = results.filter((item) => item.added);
  const faces = added.reduce((total, item) => total + (item.faces || 0), 0);
  const duplicates = results.filter((item) => item.reason === "duplicate").length;
  const failed = results.filter((item) => !item.added && item.reason !== "duplicate");
  const parts = [];
  if (added.length) parts.push(`${added.length} photo${added.length > 1 ? "s" : ""} added`);
  if (faces) parts.push(`${faces} face${faces > 1 ? "s" : ""} indexed`);
  if (duplicates) parts.push(`${duplicates} already in the vault`);
  failed.forEach((item) => parts.push(`${item.filename}: ${item.reason}`));
  return { parts, failed };
}

export default function VaultManager({ onChanged }) {
  const toast = useToast();
  const [photos, setPhotos] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [report, setReport] = useState(null);
  const [folder, setFolder] = useState("");
  const [preview, setPreview] = useState(null);
  const [searchFor, setSearchFor] = useState(null);
  const [engines, setEngines] = useState([]);
  const fileInput = useRef(null);

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/vault");
      setPhotos(body.photos);
    } catch (error) {
      toast.push(`Could not load the vault: ${error.message}`, "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  const uploadFiles = async (files) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    setReport(null);
    try {
      const body = await api.upload("/api/vault/upload", files);
      const { parts, failed } = summarize(body.results);
      setReport(body.results);
      toast.push(parts.join(" · "), failed.length ? "warning" : "success");
      await load();
      onChanged?.();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  const importFolder = async () => {
    if (!folder.trim()) return;
    setBusy(true);
    try {
      const body = await api.post("/api/vault/import-folder", { path: folder.trim() });
      const { parts } = summarize(body.results);
      setReport(body.results);
      toast.push(parts.join(" · "), "success");
      await load();
      onChanged?.();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (photo) => {
    if (!window.confirm(`Remove “${photo.filename}” from the vault? Any findings that used it will be deleted too.`)) {
      return;
    }
    try {
      await api.delete(`/api/vault/${photo.id}`);
      toast.push("Photo removed from the vault.", "success");
      await load();
      onChanged?.();
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const openSearch = async (photo) => {
    setSearchFor(photo);
    setEngines([]);
    try {
      const body = await api.get(`/api/vault/${photo.id}/reverse-search`);
      setEngines(body.engines);
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  return (
    <div className="space-y-6">
      <SectionHeading
        eyebrow="Saved photos"
        title="Your child's photo vault"
        description="Add the photos you have already posted or shared. KidGuard uses them as the reference for every scan."
        action={<Badge tone="brand" icon="lock">100% local storage</Badge>}
      />

      <div className="grid gap-4 lg:grid-cols-[1.6fr_1fr]">
        <Card
          className={`relative flex flex-col items-center justify-center gap-3 border-dashed px-6 py-10 text-center transition-colors ${
            dragging ? "border-brand bg-brand-soft/50" : "border-line bg-white/80"
          }`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            uploadFiles(event.dataTransfer.files);
          }}
        >
          <span className="inline-flex size-14 items-center justify-center rounded-full bg-brand-soft text-brand">
            {busy ? <Spinner className="size-6" /> : <Icon name="upload" className="size-6" />}
          </span>
          <div>
            <p className="font-display text-xl text-ink">Drop photos here</p>
            <p className="mt-1 text-sm text-ink-soft">
              or <button type="button" className="font-semibold text-brand underline decoration-brand/30 underline-offset-2" onClick={() => fileInput.current?.click()}>choose files</button> from this computer
            </p>
          </div>
          <p className="text-xs text-ink-faint">JPG, PNG, WEBP or BMP · metadata is stripped on import · nothing is uploaded</p>
          <input
            ref={fileInput}
            type="file"
            accept="image/jpeg,image/png,image/webp,image/bmp"
            multiple
            className="hidden"
            onChange={(event) => uploadFiles(event.target.files)}
          />
        </Card>

        <Card className="flex flex-col justify-between gap-3 p-5">
          <div>
            <h3 className="flex items-center gap-2 text-base font-semibold text-ink">
              <Icon name="folder" className="size-4 text-brand" /> Import a whole folder
            </h3>
            <p className="mt-1 text-sm text-ink-soft">
              Point KidGuard at a folder of approved photos on this computer. Files are copied and indexed locally.
            </p>
          </div>
          <div className="space-y-2">
            <Field label="Folder path" htmlFor="vault-folder">
              <input
                id="vault-folder"
                className={inputClass}
                placeholder="/Users/you/Pictures/approved"
                value={folder}
                onChange={(event) => setFolder(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") importFolder();
                }}
              />
            </Field>
            <Button variant="secondary" icon="folder" className="w-full" onClick={importFolder} disabled={busy}>
              Import folder
            </Button>
          </div>
        </Card>
      </div>

      {report ? (
        <Card className="border-brand/25 bg-brand-soft/40 p-4">
          <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-brand-ink">Import report</p>
          <ul className="mt-2 space-y-1 text-sm text-ink">
            {report.map((item, index) => (
              <li key={`${item.filename}-${index}`} className="flex items-start gap-2">
                <Icon
                  name={item.added ? "check" : item.reason === "duplicate" ? "copy" : "alert"}
                  className={`mt-0.5 size-3.5 ${item.added ? "text-good" : item.reason === "duplicate" ? "text-slate" : "text-alert"}`}
                />
                <span>
                  <span className="font-medium">{item.filename}</span>{" "}
                  <span className="text-ink-soft">
                    {item.added
                      ? `indexed${item.faces ? ` · ${item.faces} face${item.faces > 1 ? "s" : ""} found` : " · no face detected (hash matching only)"}`
                      : item.reason === "duplicate"
                        ? "· already in the vault"
                        : `· ${item.reason}`}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-ink-soft">
          <Spinner /> Loading your vault…
        </div>
      ) : photos.length === 0 ? (
        <EmptyState
          icon="image"
          title="No reference photos yet"
          description="Add one or two clear photos of your child's face. More photos mean the facial matcher can recognise unseen pictures later."
          action={<Button icon="upload" onClick={() => fileInput.current?.click()}>Add photos</Button>}
        />
      ) : (
        <div>
          <div className="mb-3 flex items-center justify-between">
            <p className="text-sm text-ink-soft">
              <span className="font-semibold text-ink">{photos.length}</span> approved photo
              {photos.length > 1 ? "s" : ""} · {photos.reduce((total, photo) => total + photo.face_count, 0)} faces indexed
            </p>
            <Badge tone="good" icon="lock">Never leaves this device</Badge>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
            {photos.map((photo) => (
              <Card key={photo.id} className="group overflow-hidden">
                <button
                  type="button"
                  onClick={() => setPreview(photo)}
                  className="relative block aspect-4/5 w-full overflow-hidden bg-paper-deep"
                  aria-label={`Open ${photo.filename}`}
                >
                  <img
                    src={vaultImageUrl(photo.id)}
                    alt={photo.filename}
                    loading="lazy"
                    className="size-full object-cover transition-transform duration-500 group-hover:scale-[1.03]"
                  />
                  <span className="absolute left-2 top-2">
                    <Badge tone={photo.face_count ? "brand" : "slate"} icon={photo.face_count ? "user" : "image"}>
                      {photo.face_count ? `${photo.face_count} face${photo.face_count > 1 ? "s" : ""}` : "no face"}
                    </Badge>
                  </span>
                </button>
                <div className="flex items-center justify-between gap-2 px-3 py-2">
                  <div className="min-w-0">
                    <p className="truncate text-[13px] font-medium text-ink" title={photo.filename}>
                      {photo.filename}
                    </p>
                    <p className="text-[11px] text-ink-faint">
                      {photo.width}×{photo.height} · {relativeTime(photo.created_at)}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-1">
                    <IconButton icon="search" label="Reverse image search" onClick={() => openSearch(photo)} />
                    <IconButton icon="trash" label="Remove photo" tone="danger" onClick={() => remove(photo)} />
                  </div>
                </div>
              </Card>
            ))}
          </div>
        </div>
      )}

      <Modal
        open={Boolean(preview)}
        onClose={() => setPreview(null)}
        title={preview?.filename || "Reference photo"}
        description="This is the exact photo stored in your local vault."
        size="md"
        footer={
          preview ? (
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-faint">
              <span>
                Added {formatDateTime(preview.created_at)} · pHash {preview.phash}
              </span>
              <Button size="sm" variant="secondary" icon="search" onClick={() => { const photo = preview; setPreview(null); openSearch(photo); }}>
                Search the web for this photo
              </Button>
            </div>
          ) : null
        }
      >
        {preview ? (
          <img
            src={vaultImageUrl(preview.id, "full")}
            alt={preview.filename}
            className="max-h-[65vh] w-full rounded-xl border border-line object-contain"
          />
        ) : null}
      </Modal>

      <Modal
        open={Boolean(searchFor)}
        onClose={() => setSearchFor(null)}
        title="Reverse image search"
        description="Open a search engine, then drag this photo into its search box."
        size="lg"
      >
        <div className="grid gap-4 sm:grid-cols-[220px_1fr]">
          <div className="space-y-2">
            {searchFor ? (
              <img
                src={vaultImageUrl(searchFor.id, "full")}
                alt={searchFor.filename}
                draggable
                className="w-full cursor-grab rounded-xl border border-line object-contain active:cursor-grabbing"
              />
            ) : null}
            <p className="text-center text-[11px] text-ink-faint">Drag this image into the search tab</p>
          </div>
          <div className="space-y-2">
            {engines.length === 0 ? <Spinner /> : null}
            {engines.map((engine) => (
              <div key={engine.id} className="flex items-start justify-between gap-3 rounded-xl border border-line bg-white p-3">
                <div>
                  <p className="text-sm font-semibold text-ink">{engine.name}</p>
                  <p className="text-xs text-ink-soft">{engine.note}</p>
                </div>
                <a
                  href={engine.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 text-xs font-semibold text-brand hover:border-brand/40"
                >
                  Open <Icon name="external" className="size-3" />
                </a>
              </div>
            ))}
            <p className="rounded-lg bg-paper-deep px-3 py-2 text-xs text-ink-soft">
              KidGuard never uploads anything itself — these searches only happen if you drop the image in your own browser.
            </p>
          </div>
        </div>
      </Modal>
    </div>
  );
}
