import { useCallback, useEffect, useRef, useState } from "react";
import { api, vaultImageUrl } from "../api";
import MatchReviewTable from "./MatchReviewTable";
import SourceChecklist from "./SourceChecklist";
import { Badge, Button, Card, Icon, Spinner, useToast } from "./ui";

const POLL_MS = 1500;

function PhotoTile({ photo, onRemove, disabled }) {
  return (
    <li className="group relative">
      <img
        src={vaultImageUrl(photo.id, "thumb")}
        alt={photo.filename}
        className="size-20 rounded-xl border border-line object-cover"
      />
      {!disabled ? (
        <button
          type="button"
          onClick={() => onRemove(photo)}
          title="Remove this photo"
          aria-label={`Remove ${photo.filename}`}
          className="absolute -right-1.5 -top-1.5 inline-flex size-5 items-center justify-center rounded-full border border-line bg-white text-ink-soft shadow-sm hover:text-bad"
        >
          <Icon name="x" className="size-3" />
        </button>
      ) : null}
    </li>
  );
}

function Stage({ scan, busy }) {
  const stage = scan?.stage;
  const steps = [
    { key: "discovering", label: "Asking where the photo appears" },
    { key: "scanning", label: "Checking the pages it found" },
    { key: "finished", label: "Done" },
  ];
  const activeIndex = steps.findIndex((step) => step.key === stage);
  return (
    <ol className="flex flex-wrap gap-2 text-[12px]">
      {steps.map((step, index) => {
        const done = activeIndex > index || stage === "finished";
        const active = activeIndex === index && stage !== "finished";
        return (
          <li
            key={step.key}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-semibold ${
              done
                ? "border-brand/25 bg-brand-soft text-brand-ink"
                : active
                  ? "border-brand bg-white text-brand-ink"
                  : "border-line bg-white text-ink-faint"
            }`}
          >
            {active && busy ? (
              <Spinner className="size-3" />
            ) : (
              <Icon name={done ? "check" : "clock"} className="size-3" />
            )}
            {step.label}
          </li>
        );
      })}
    </ol>
  );
}

export default function QuickScan({ onMatchFound, onOpenSavedSites }) {
  const toast = useToast();
  const [state, setState] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [askConsent, setAskConsent] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const inputRef = useRef(null);
  const wasRunning = useRef(false);

  const load = useCallback(async () => {
    try {
      setState(await api.get("/api/quick"));
    } catch {
      /* server may still be starting */
    }
  }, []);

  useEffect(() => {
    load();
    const interval = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(interval);
  }, [load]);

  const scan = state?.scan;
  const running = scan?.state === "running";
  const photos = state?.photos || [];

  useEffect(() => {
    if (wasRunning.current && !running) {
      onMatchFound?.();
      setRefreshKey((value) => value + 1);
      if (scan?.message)
        toast.push(scan.message, scan.matches_found ? "error" : "success");
    }
    wasRunning.current = running;
  }, [running, scan?.message, scan?.matches_found, onMatchFound, toast]);

  const upload = async (files) => {
    if (!files?.length) return;
    setUploading(true);
    try {
      const body = await api.upload("/api/quick/photos", files);
      setState(body);
      const rejected = (body.results || []).filter((item) => !item.added);
      if (rejected.length) {
        toast.push(
          rejected
            .map((item) => `${item.filename}: ${item.reason}`)
            .join(" · "),
          "error",
        );
      }
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const removePhoto = async (photo) => {
    try {
      const next = photos.filter((item) => item.id !== photo.id);
      setState((current) => ({ ...current, photos: next }));
      await api.delete(`/api/vault/${photo.id}`);
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      load();
    }
  };

  const beginScan = (body) => {
    setState(body);
    wasRunning.current = true;
    // The previous scan's findings are gone on the server; drop them here now
    // instead of leaving stale rows on screen until this scan finishes.
    onMatchFound?.();
    setRefreshKey((value) => value + 1);
  };

  const startScan = async () => {
    // Without consent the engines are off, but saved sites are still worth
    // checking — only ask when there would be nothing to search at all.
    if (!state?.consent && !state?.saved_sites) {
      setAskConsent(true);
      return;
    }
    setStarting(true);
    try {
      beginScan(await api.post("/api/quick/scan", {}));
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setStarting(false);
    }
  };

  const allowAndScan = async () => {
    setStarting(true);
    try {
      await api.post("/api/quick/consent", { allow: true });
      setAskConsent(false);
      beginScan(await api.post("/api/quick/scan", {}));
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setStarting(false);
    }
  };

  const stop = async () => {
    try {
      await api.post("/api/quick/stop", {});
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const finishSession = async () => {
    setFinishing(true);
    try {
      const body = await api.post("/api/quick/finish", {});
      setState(body);
      onMatchFound?.();
      setRefreshKey((value) => value + 1);
      toast.push(
        body.deleted_uploads
          ? `Session finished — the ${body.deleted_uploads} photo you uploaded was deleted. The evidence below is kept.`
          : "Session finished.",
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setFinishing(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">
          Step 1
        </p>
        <h1 className="mt-1 font-display text-3xl tracking-tight text-ink">
          Add a photo of your child
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-soft">
          It stays on this computer until you finish, so you can hold your own
          picture next to whatever was found. Nothing is uploaded anywhere
          except to the search engines below, and only if you say yes.
        </p>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-soft">
          KidGuard learns the face in this photo, then looks for{" "}
          <strong>that face in other pictures</strong> — a different day,
          different clothes, a different photo entirely. It is not only hunting
          for copies of this one file.
        </p>
      </div>

      <Card className="p-4 sm:p-5">
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            upload(event.dataTransfer.files);
          }}
          className={`rounded-2xl border-2 border-dashed px-4 py-8 text-center transition-colors ${
            dragging
              ? "border-brand bg-brand-soft/60"
              : "border-line bg-paper-deep/30"
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            accept="image/*"
            multiple
            className="hidden"
            onChange={(event) => upload(event.target.files)}
          />
          <div className="flex flex-col items-center gap-3">
            <span className="inline-flex size-12 items-center justify-center rounded-2xl bg-brand text-paper">
              {uploading ? (
                <Spinner className="size-5" />
              ) : (
                <Icon name="upload" className="size-5" />
              )}
            </span>
            <Button
              size="lg"
              onClick={() => inputRef.current?.click()}
              disabled={uploading || running}
            >
              {photos.length ? "Add another photo" : "Choose a photo"}
            </Button>
            <p className="text-xs text-ink-faint">
              or drag photos onto this box · JPG, PNG or WebP · up to 25 MB each
            </p>
          </div>
        </div>

        {photos.length ? (
          <ul className="mt-4 flex flex-wrap gap-3">
            {photos.map((photo) => (
              <PhotoTile
                key={photo.id}
                photo={photo}
                onRemove={removePhoto}
                disabled={running}
              />
            ))}
          </ul>
        ) : null}

        {photos.length ? (
          <p className="mt-4 flex items-center gap-2 rounded-xl border border-line bg-paper-deep/40 px-3 py-2 text-xs text-ink-soft">
            <Icon name="lock" className="size-4 text-brand" />
            100% local storage: this photo is only on your machine. It is
            deleted the moment you press “Finish session”.
          </p>
        ) : null}
      </Card>

      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">
          Step 2
        </p>
        <h2 className="mt-1 font-display text-2xl tracking-tight text-ink">
          Search the internet
        </h2>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-soft">
          One button. KidGuard asks the image search engines where this photo
          appears, opens what they return, and compares every picture it finds
          with yours on this computer.
        </p>
      </div>

      <Card className="p-4 sm:p-5">
        <div className="flex flex-wrap items-center gap-3">
          <Button
            size="lg"
            icon={running ? "stop" : "search"}
            variant={running ? "secondary" : "primary"}
            onClick={running ? stop : startScan}
            disabled={!photos.length || starting || uploading}
          >
            {running
              ? "Stop the search"
              : starting
                ? "Starting…"
                : "Scan the internet"}
          </Button>
          {!photos.length ? (
            <span className="text-xs text-ink-faint">
              Add a photo above to switch this on.
            </span>
          ) : null}
          {photos.length && !state?.consent ? (
            state?.saved_sites ? (
              <button
                type="button"
                onClick={() => setAskConsent(true)}
                className="inline-flex items-center gap-1.5 rounded-full border border-amber/40 bg-amber/5 px-3 py-1 text-[12px] font-semibold text-ink-soft hover:border-amber"
              >
                <Icon name="lock" className="size-3.5" />
                only your {state.saved_sites} saved site
                {state.saved_sites === 1 ? "" : "s"} — search wider?
              </button>
            ) : (
              <Badge tone="amber" icon="lock">
                one-time question about search engines
              </Badge>
            )
          ) : null}
        </div>

        {askConsent && !state?.consent ? (
          <div className="mt-4 rounded-2xl border border-amber/40 bg-amber/5 p-4">
            <p className="text-sm font-semibold text-ink">
              One thing to agree to first
            </p>
            <p className="mt-1 text-sm leading-relaxed text-ink-soft">
              To find your photo on the wider internet, KidGuard has to show it
              to the image search engines (Google and Yandex). They can only
              answer if they have the picture. Your photo is deleted from this
              computer straight after the search, and every comparison still
              happens here. Without this, KidGuard can only revisit sites you
              saved yourself.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button icon="search" onClick={allowAndScan} disabled={starting}>
                {starting ? "Starting…" : "Yes, search the internet"}
              </Button>
              <Button variant="ghost" onClick={() => setAskConsent(false)}>
                Not now
              </Button>
            </div>
          </div>
        ) : null}

        {running ||
        scan?.state === "finished" ||
        scan?.state === "stopped" ||
        scan?.state === "error" ? (
          <div className="mt-5 space-y-3 border-t border-line pt-4">
            <Stage scan={scan} busy={running} />
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                ["Sites to check", scan?.pages_total ?? 0],
                ["Pages opened", scan?.pages_done ?? 0],
                ["Photos compared", scan?.images_scanned ?? 0],
                ["Findings", scan?.matches_found ?? 0],
              ].map(([label, value]) => (
                <div
                  key={label}
                  className="rounded-xl border border-line bg-white px-3 py-2"
                >
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-ink-faint">
                    {label}
                  </p>
                  <p className="font-display text-xl text-ink">{value}</p>
                </div>
              ))}
            </div>
            {scan?.message ? (
              <p className="text-sm text-ink-soft">{scan.message}</p>
            ) : null}
            {scan?.duplicates ? (
              <p className="text-xs text-ink-faint">
                {scan.duplicates} link(s) were already in your list and were not
                added twice.
              </p>
            ) : null}
            {scan?.cleared ? (
              <p className="text-xs text-ink-faint">
                Cleared {scan.cleared} finding{scan.cleared === 1 ? "" : "s"}{" "}
                from the previous search, so this list only shows the new one.
                Verified leaks and false positives were kept.
              </p>
            ) : null}
            <SourceChecklist
              sources={scan?.sources || []}
              platforms={scan?.platforms || []}
              running={running}
              onOpenSavedSites={onOpenSavedSites}
            />
          </div>
        ) : null}

        {photos.length && !running ? (
          <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-line pt-4">
            <Button
              variant="secondary"
              icon="trash"
              onClick={finishSession}
              disabled={finishing || starting}
            >
              {finishing ? "Deleting…" : "Finish session"}
            </Button>
            <p className="text-xs text-ink-soft">
              Deletes the photo you uploaded and clears this report. The
              findings below, and their evidence, stay so you can still verify
              them.
            </p>
          </div>
        ) : null}
      </Card>

      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">
          Step 3
        </p>
        <h2 className="mt-1 font-display text-2xl tracking-tight text-ink">
          What was found
        </h2>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-soft">
          Each card shows where the photo was posted, who posted it, and a
          side-by-side comparison you can judge yourself.
        </p>
      </div>

      <MatchReviewTable key={refreshKey} onChanged={onMatchFound} embedded />
    </div>
  );
}
