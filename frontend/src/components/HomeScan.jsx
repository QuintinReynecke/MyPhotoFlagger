import { useCallback, useEffect, useRef, useState } from "react";
import { api, formatDateTime } from "../api";
import { INTAKE_EVENT, intakePhotos } from "../intake";
import MatchReviewTable from "./MatchReviewTable";
import SourceChecklist from "./SourceChecklist";
import { Badge, Button, Icon, useToast } from "./ui";

/* The whole product in two steps: put a photo in, press Scan. Everything else
   on this screen exists to answer "did it actually look?" and "what did it
   find?" — no account, no login, no extension. */

const RUNNING = new Set(["running", "discovering", "scanning"]);

const STAGE_TEXT = {
  idle: "Ready when you are.",
  discovering: "Finding public pages to check…",
  scanning: "Comparing pictures on those pages…",
  finished: "Scan finished.",
  stopped: "Scan stopped.",
  error: "The scan could not finish.",
};

function PhotoStrip({ photos, onRemove, busy }) {
  if (!photos.length) return null;
  return (
    <ul className="mt-3 flex flex-wrap gap-2">
      {photos.map((photo) => (
        <li key={photo.id} className="group relative">
          <img
            src={`/api/vault/${photo.id}/image?variant=thumb`}
            alt={photo.original_name || "vault photo"}
            className="size-16 rounded-lg border border-line object-cover"
          />
          <button
            type="button"
            onClick={() => onRemove(photo)}
            disabled={busy}
            title="Remove from vault"
            className="absolute -right-1.5 -top-1.5 inline-flex size-5 items-center justify-center rounded-full border border-line bg-white text-ink-soft opacity-0 shadow-sm transition group-hover:opacity-100 hover:text-alert"
          >
            <Icon name="x" className="size-3" />
          </button>
        </li>
      ))}
    </ul>
  );
}

function Progress({ status }) {
  const percent = Math.max(0, Math.min(100, Number(status?.percent) || 0));
  const running = RUNNING.has(status?.state);
  return (
    <div className="space-y-2">
      <div className="h-2 overflow-hidden rounded-full bg-paper-deep">
        <div
          className={`h-full rounded-full transition-[width] duration-500 ${
            status?.state === "error" ? "bg-alert" : "bg-brand"
          }`}
          style={{ width: `${running ? Math.max(4, percent) : percent}%` }}
        />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-faint">
        <span className="font-semibold text-ink-soft">
          {STAGE_TEXT[status?.state] || status?.message || "Working…"}
        </span>
        {status?.pages_total ? (
          <span>
            {status.pages_done || 0} of {status.pages_total} pages
          </span>
        ) : null}
        {status?.images_scanned ? (
          <span>{status.images_scanned} pictures compared</span>
        ) : null}
        {status?.matches_found ? (
          <span className="font-semibold text-brand-ink">
            {status.matches_found} possible match
            {status.matches_found === 1 ? "" : "es"}
          </span>
        ) : null}
        {status?.login_walls ? (
          <span>
            {status.login_walls}{" "}
            {status.login_walls === 1 ? "page showed" : "pages showed"} a login wall
          </span>
        ) : null}
      </div>
    </div>
  );
}

export default function HomeScan({ onMatchFound, onOpenSavedSites }) {
  const toast = useToast();
  const [status, setStatus] = useState(null);
  const [photos, setPhotos] = useState([]);
  const [keywords, setKeywords] = useState("");
  const [keywordsSaved, setKeywordsSaved] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [dropping, setDropping] = useState(false);
  const [resultsKey, setResultsKey] = useState(0);
  const fileInput = useRef(null);
  const saveTimer = useRef(null);
  const runningRef = useRef(false);
  const keywordsRef = useRef("");

  const running = RUNNING.has(status?.state);

  const loadPhotos = useCallback(async () => {
    try {
      const body = await api.get("/api/vault");
      setPhotos(body.photos || []);
    } catch {
      /* server may still be starting */
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      const body = await api.get("/api/scan/all");
      setStatus(body);
      if (!keywordsRef.current) setKeywords(body.keywords || "");
      if (runningRef.current && !RUNNING.has(body.state)) {
        runningRef.current = false;
        setResultsKey((value) => value + 1);
        onMatchFound?.();
        if (body.matches_found > 0) {
          toast.push(
            `Scan finished: ${body.matches_found} possible match${
              body.matches_found === 1 ? "" : "es"
            } waiting for you below.`,
            "error",
          );
        } else {
          toast.push(
            body.message || "Scan finished — nothing matched this time.",
            "success",
          );
        }
      }
      runningRef.current = RUNNING.has(body.state);
    } catch {
      /* ignore */
    }
  }, [onMatchFound, toast]);

  useEffect(() => {
    keywordsRef.current = keywords;
  }, [keywords]);

  useEffect(() => {
    loadPhotos();
    loadStatus();
    const interval = window.setInterval(loadStatus, 2000);
    return () => window.clearInterval(interval);
  }, [loadPhotos, loadStatus]);

  useEffect(() => {
    const onIntake = () => {
      loadPhotos();
      loadStatus();
      setResultsKey((value) => value + 1);
    };
    window.addEventListener(INTAKE_EVENT, onIntake);
    return () => window.removeEventListener(INTAKE_EVENT, onIntake);
  }, [loadPhotos, loadStatus]);

  const saveKeywords = useCallback((value) => {
    setKeywords(value);
    setKeywordsSaved(false);
    window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(async () => {
      try {
        await api.put("/api/scan/all/keywords", { keywords: value });
        setKeywordsSaved(true);
      } catch {
        setKeywordsSaved(false);
      }
    }, 700);
  }, []);

  const upload = useCallback(
    async (files) => {
      if (!files || !files.length) return;
      setUploading(true);
      try {
        const { added, rejected } = await intakePhotos(files);
        if (added.length) {
          toast.push(
            `${added.length} photo${added.length === 1 ? "" : "s"} added. They stay on this computer.`,
            "success",
          );
        }
        if (rejected.length) {
          toast.push(
            rejected.map((item) => `${item.filename}: ${item.reason}`).join(" · "),
            "error",
          );
        }
        await loadPhotos();
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setUploading(false);
      }
    },
    [loadPhotos, toast],
  );

  const removePhoto = useCallback(
    async (photo) => {
      try {
        await api.delete(`/api/vault/${photo.id}`);
        await loadPhotos();
      } catch (error) {
        toast.push(error.message, "error");
      }
    },
    [loadPhotos, toast],
  );

  const startScan = useCallback(async () => {
    if (!photos.length) {
      toast.push("Add a photo first — then KidGuard can look for it.", "error");
      return;
    }
    setStarting(true);
    try {
      const body = await api.post("/api/scan/all", { keywords });
      setStatus(body.status || null);
      runningRef.current = true;
      toast.push("Scan started. This can take a few minutes.", "success");
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setStarting(false);
    }
  }, [keywords, photos.length, toast]);

  const stopScan = useCallback(async () => {
    try {
      const body = await api.post("/api/scan/all/stop");
      setStatus(body);
    } catch (error) {
      toast.push(error.message, "error");
    }
  }, [toast]);

  const hasRun = Boolean(status?.scan_id) || status?.state === "finished";
  const queries = status?.queries || [];

  return (
    <div className="space-y-5">
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">
          Two steps
        </p>
        <h1 className="mt-1 font-display text-3xl tracking-tight text-ink">
          Find public photos of your child
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-soft">
          Add one clear photo, then scan. KidGuard checks the public web for
          pictures that match it and shows you exactly what it found, so you can
          judge for yourself.
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-2xl border border-line bg-white p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-brand">
                Step 1
              </p>
              <h2 className="mt-1 font-display text-xl text-ink">
                Add a photo
              </h2>
            </div>
            <Badge tone="brand" icon="lock">
              100% local
            </Badge>
          </div>

          <div
            onDragOver={(event) => {
              event.preventDefault();
              setDropping(true);
            }}
            onDragLeave={() => setDropping(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDropping(false);
              upload(event.dataTransfer.files);
            }}
            className={`mt-4 flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed px-4 py-7 text-center transition-colors ${
              dropping
                ? "border-brand bg-brand-soft"
                : "border-line bg-paper-deep/40"
            }`}
          >
            <span className="inline-flex size-11 items-center justify-center rounded-2xl bg-white text-brand shadow-sm">
              <Icon name={uploading ? "clock" : "upload"} className="size-5" />
            </span>
            <p className="text-sm font-semibold text-ink">
              {uploading ? "Adding…" : "Drag a photo here, paste it, or choose a file"}
            </p>
            <p className="text-[11px] text-ink-faint">
              JPG, PNG or WebP. Nothing is uploaded to the internet.
            </p>
            <input
              ref={fileInput}
              type="file"
              accept="image/*"
              multiple
              className="hidden"
              onChange={(event) => {
                upload(event.target.files);
                event.target.value = "";
              }}
            />
            <Button
              variant="secondary"
              size="sm"
              icon="folder"
              onClick={() => fileInput.current?.click()}
              disabled={uploading}
            >
              Choose a file
            </Button>
          </div>

          <PhotoStrip photos={photos} onRemove={removePhoto} busy={uploading} />

          <p className="mt-3 flex items-start gap-1.5 text-[11px] leading-snug text-brand-ink">
            <Icon name="lock" className="mt-0.5 size-3.5 shrink-0" />
            100% local storage: your originals stay on this device. No account,
            no login, no cloud. Scans send a 320px copy with no camera data to
            two image indexes, because that is how a stolen copy is found — the
            switch is under Sites &amp; settings.
          </p>

          <label className="mt-4 block">
            <span className="text-[12px] font-semibold text-ink">
              Optional: words that might appear with them
            </span>
            <input
              value={keywords}
              onChange={(event) => saveKeywords(event.target.value)}
              placeholder="e.g. Riverdale Primary, under-9 soccer, Hilltop"
              className="mt-1.5 w-full rounded-xl border border-line bg-paper px-3 py-2 text-sm text-ink outline-none focus:border-brand"
            />
          </label>
          <p className="mt-1.5 text-[11px] leading-snug text-ink-faint">
            Only these words are searched for — the photo itself is never sent
            anywhere. {keywordsSaved ? "Saved." : "Saving…"}
          </p>
        </section>

        <section className="rounded-2xl border border-line bg-white p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-brand">
                Step 2
              </p>
              <h2 className="mt-1 font-display text-xl text-ink">
                Scan the public web
              </h2>
            </div>
            {hasRun ? (
              <Badge tone={running ? "amber" : "neutral"} icon={running ? "clock" : "check"}>
                {running ? "running" : status?.state === "error" ? "error" : "done"}
              </Badge>
            ) : null}
          </div>

          <p className="mt-2 text-[12px] leading-relaxed text-ink-soft">
            KidGuard opens public pages without signing in to anything: the
            platform front pages, the links you saved, and any page the words
            above point to.
          </p>

          <div className="mt-3 flex flex-wrap gap-2">
            {running ? (
              <Button variant="danger" icon="stop" onClick={stopScan}>
                Stop
              </Button>
            ) : (
              <Button
                variant="primary"
                icon="radar"
                onClick={startScan}
                disabled={starting || !photos.length}
              >
                {starting ? "Starting…" : "Scan now"}
              </Button>
            )}
            {!photos.length ? (
              <span className="self-center text-[11px] text-ink-faint">
                Add a photo first.
              </span>
            ) : null}
          </div>

          {status ? (
            <div className="mt-4">
              <Progress status={status} />
            </div>
          ) : null}

          {queries.length ? (
            <details className="mt-3 rounded-xl border border-line-soft bg-paper-deep/40 px-3 py-2">
              <summary className="cursor-pointer text-[11px] font-semibold text-ink-soft">
                The {queries.length} search{queries.length === 1 ? "" : "es"} this
                scan sends (words only)
              </summary>
              <ul className="mt-1.5 space-y-0.5">
                {queries.map((query) => (
                  <li key={query} className="font-mono text-[11px] text-ink-faint">
                    {query}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}

          <div className="mt-4">
            <SourceChecklist
              sources={status?.sources || []}
              platforms={status?.platforms || []}
              running={running}
              onOpenSavedSites={onOpenSavedSites}
            />
          </div>

          {status?.state === "finished" && status?.message ? (
            <p className="mt-3 text-[11px] leading-snug text-ink-soft">
              {status.message}
            </p>
          ) : null}
          {status?.finished_at ? (
            <p className="mt-1 text-[11px] text-ink-faint">
              Finished {formatDateTime(status.finished_at)}
            </p>
          ) : null}
        </section>
      </div>

      <section className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="font-display text-xl text-ink">What was found</h2>
            <p className="text-[12px] text-ink-soft">
              Check each one yourself, then keep it or dismiss it.
            </p>
          </div>
        </div>
        <MatchReviewTable key={resultsKey} onChanged={onMatchFound} embedded />
      </section>
    </div>
  );
}
