import { useCallback, useEffect, useRef, useState } from "react";
import { api, formatDateTime, relativeTime, vaultImageUrl } from "../api";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  Icon,
  SectionHeading,
  Spinner,
  Switch,
  inputClass,
  useToast,
} from "./ui";

const ENGINE_STATUS = {
  ok: { tone: "good", label: "Found sources" },
  empty: { tone: "neutral", label: "Nothing found" },
  blocked: { tone: "amber", label: "Blocked by the provider" },
  error: { tone: "alert", label: "Failed" },
  skipped: { tone: "neutral", label: "Skipped" },
};

const LOG_TONE = {
  match: "text-good font-semibold",
  warn: "text-amber",
  error: "text-alert",
  info: "text-ink-soft",
};

const STEPS = [
  { id: "discovering", label: "Finding sources", hint: "Ask the engines where else this photo appears" },
  { id: "scanning", label: "Checking sources", hint: "Open each page and verify with the local matcher" },
  { id: "finished", label: "Done", hint: "Review what was flagged" },
];

function stageIndex(stage) {
  if (stage === "scanning") return 1;
  if (stage === "finished") return 2;
  if (stage === "discovering") return 0;
  return -1;
}

export default function DiscoverPanel({ onNavigate, onMatchFound }) {
  const toast = useToast();
  const [status, setStatus] = useState(null);
  const [engines, setEngines] = useState([]);
  const [photos, setPhotos] = useState([]);
  const [chosenPhotos, setChosenPhotos] = useState([]);
  const [chosenEngines, setChosenEngines] = useState([]);
  const [seed, setSeed] = useState("");
  const [starting, setStarting] = useState(false);
  const [consentSaving, setConsentSaving] = useState(false);
  const previousRunning = useRef(false);
  const logRef = useRef(null);

  const loadEngines = useCallback(async () => {
    try {
      const body = await api.get("/api/discovery/engines");
      setEngines(body.engines);
      return body;
    } catch (error) {
      toast.push(`Could not load engines: ${error.message}`, "error");
      return null;
    }
  }, [toast]);

  useEffect(() => {
    loadEngines();
    api
      .get("/api/vault")
      .then((body) => setPhotos(body.photos || []))
      .catch((error) => toast.push(`Could not load the vault: ${error.message}`, "error"));
  }, [loadEngines, toast]);

  useEffect(() => {
    let cancelled = false;
    let timer = null;
    const tick = async () => {
      let body = null;
      try {
        body = await api.get("/api/discover/status");
        if (cancelled) return;
        setStatus(body);
        if (body.engines_available) setEngines(body.engines_available);
        const running = body.state === "running";
        if (previousRunning.current && !running) onMatchFound?.();
        previousRunning.current = running;
      } catch {
        /* keep polling quietly */
      }
      if (!cancelled) timer = window.setTimeout(tick, body?.state === "running" ? 1300 : 6000);
    };
    tick();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [onMatchFound]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [status?.log?.length]);

  const running = status?.state === "running";
  const consent = Boolean(status?.allow_photo_upload_for_search);

  // Granting consent is an intent to search the indexes, so switch them on with it.
  const consentBefore = useRef(consent);
  useEffect(() => {
    if (consent && !consentBefore.current) {
      setChosenEngines((current) => [
        ...current,
        ...engines
          .filter((engine) => engine.uploads_photo && engine.ready && !current.includes(engine.key))
          .map((engine) => engine.key),
      ]);
    }
    consentBefore.current = consent;
  }, [consent, engines]);

  // Only engines the parent is actually allowed to run stay selected.
  useEffect(() => {
    const ready = (engine) => !engine.uploads_photo || consent;
    if (!engines.length) return;
    setChosenEngines((current) => {
      if (!current.length) return engines.filter(ready).map((engine) => engine.key);
      const next = current.filter((key) =>
        engines.some((engine) => engine.key === key && ready(engine))
      );
      return next.length === current.length ? current : next;
    });
  }, [engines, consent]);

  const toggleEngine = (key) => {
    setChosenEngines((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key]
    );
  };

  const setConsent = async (value) => {
    setConsentSaving(true);
    try {
      await api.put("/api/settings", { allow_photo_upload_for_search: value });
      setStatus((current) => ({ ...current, allow_photo_upload_for_search: value }));
      await loadEngines();
      toast.push(
        value
          ? "Search engines may now receive the photo you choose to search with."
          : "Photo upload is off — only site expansion will run.",
        value ? "warning" : "success"
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setConsentSaving(false);
    }
  };

  const start = async () => {
    setStarting(true);
    try {
      await fetchStatusAndFlag();
      await api.post("/api/discover", {
        photo_ids: chosenPhotos.length ? chosenPhotos : null,
        engines: chosenEngines,
        seed_urls: seed.trim() ? [seed.trim()] : null,
      });
      previousRunning.current = true;
      setStatus(await api.get("/api/discover/status"));
      onMatchFound?.();
    } catch (error) {
      toast.push(error.message, "error");
      previousRunning.current = false;
    } finally {
      setStarting(false);
    }
  };

  const fetchStatusAndFlag = async () => {
    const body = await api.get("/api/discover/status");
    if (body.state === "running") throw new Error("A search is already running.");
  };

  const stop = async () => {
    try {
      await api.post("/api/discover/stop");
      toast.push("Stopping after the current page…", "warning");
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const current = stageIndex(status?.stage);
  const findings = status?.matches_found || 0;

  return (
    <div className="space-y-6">
      <SectionHeading
        eyebrow="Find"
        title="Search the internet for this photo"
        description="Pick a photo, and KidGuard asks the image search engines where else it appears — then opens every source it gets back and lets the local matcher decide what really matches."
        action={
          <div className="flex flex-wrap items-center gap-2">
            {status?.sources_found ? (
              <Badge tone="brand" icon="globe">{status.sources_found} sources found</Badge>
            ) : null}
            {findings ? <Badge tone="alert" icon="flag">{findings} findings</Badge> : null}
            <Button size="sm" variant="secondary" icon="radar" onClick={() => loadEngines()}>
              Refresh engines
            </Button>
          </div>
        }
      />

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line-soft px-5 py-4">
          <div>
            <h3 className="flex items-center gap-2 text-lg text-ink">
              <Icon name="search" className="size-4 text-brand" /> Start a search
            </h3>
            <p className="mt-0.5 text-sm text-ink-soft">
              {status?.message || "Nothing has been searched yet."}
              {running && status?.current_label ? ` · now: ${status.current_label}` : ""}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {running ? (
              <Button variant="danger" icon="stop" onClick={stop}>
                Stop search
              </Button>
            ) : (
              <Button
                icon="search"
                size="lg"
                onClick={start}
                disabled={starting || !photos.length || !chosenEngines.length}
              >
                {starting ? "Starting…" : "Search now"}
              </Button>
            )}
          </div>
        </div>

        <div className="space-y-5 px-5 py-4">
          {!photos.length ? (
            <EmptyState
              icon="image"
              title="Add a reference photo first"
              description="KidGuard needs at least one approved photo of your child before it can look for copies."
            />
          ) : (
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-faint">
                Which photo? {chosenPhotos.length ? `${chosenPhotos.length} selected` : "all vault photos"}
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {photos.map((photo) => {
                  const selected = chosenPhotos.includes(photo.id);
                  return (
                    <button
                      key={photo.id}
                      type="button"
                      onClick={() =>
                        setChosenPhotos((current) =>
                          current.includes(photo.id)
                            ? current.filter((id) => id !== photo.id)
                            : [...current, photo.id]
                        )
                      }
                      className={`relative overflow-hidden rounded-xl border-2 transition-colors ${
                        selected ? "border-brand ring-2 ring-brand/25" : "border-line hover:border-brand/40"
                      }`}
                      title={photo.filename}
                    >
                      <img
                        src={vaultImageUrl(photo.id, "thumb")}
                        alt={photo.filename}
                        className="size-20 object-cover"
                      />
                      {selected ? (
                        <span className="absolute right-1 top-1 rounded-full bg-brand p-0.5 text-paper">
                          <Icon name="check" className="size-3" />
                        </span>
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-faint">Where to look</p>
            <div className="mt-2 space-y-2">
              {engines.map((engine) => {
                const selected = chosenEngines.includes(engine.key);
                const locked = engine.uploads_photo && !consent;
                return (
                  <label
                    key={engine.key}
                    className={`flex cursor-pointer items-start gap-3 rounded-xl border px-3 py-2.5 text-sm transition-colors ${
                      selected && !locked ? "border-brand/40 bg-brand-soft/40" : "border-line bg-white"
                    } ${locked ? "cursor-not-allowed opacity-70" : ""}`}
                  >
                    <input
                      type="checkbox"
                      className="mt-0.5 size-4 accent-[#0f6b5f]"
                      checked={selected && !locked}
                      disabled={locked || running}
                      onChange={() => toggleEngine(engine.key)}
                    />
                    <span className="min-w-0">
                      <span className="flex flex-wrap items-center gap-2 font-medium text-ink">
                        {engine.name}
                        {engine.uploads_photo ? (
                          <Badge tone="amber" icon="upload">uploads the photo</Badge>
                        ) : (
                          <Badge tone="good" icon="lock">stays local</Badge>
                        )}
                      </span>
                      <span className="mt-0.5 block text-xs text-ink-soft">{engine.note}</span>
                    </span>
                  </label>
                );
              })}
            </div>

            <div className="mt-3 rounded-xl border border-amber/40 bg-amber-soft/40 px-3 py-2.5">
              <Switch
                checked={consent}
                disabled={consentSaving}
                onChange={setConsent}
                label="Send the chosen photo to the search engines"
              />
              <p className="mt-1 text-xs text-ink-soft">
                {consent
                  ? "On: the photo you pick is sent to the search engine you switch on, because that index can only answer if it has the photo. Comparing the results still happens on this computer. Turn it off at any time."
                  : "Reverse image search is the only way to reach a provider's index, and it needs the photo itself. With this off, KidGuard only expands sites you already watch and never uploads anything. Turn it off again at any time — the setting lives in this app's local database."}
              </p>
            </div>

            <Field
              className="mt-3"
              label="Site to expand (optional)"
              hint="Leave empty to expand every active watchlist site. Site expansion needs no photo."
              htmlFor="discover-seed"
            >
              <input
                id="discover-seed"
                className={inputClass}
                placeholder="https://www.yourdaycare.example/gallery"
                value={seed}
                onChange={(event) => setSeed(event.target.value)}
              />
            </Field>
          </div>
        </div>
      </Card>

      <Card className="overflow-hidden">
        <div className="border-b border-line-soft px-5 py-4">
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="activities" className="size-4 text-brand" /> Progress
          </h3>
          <p className="mt-0.5 text-sm text-ink-soft">
            {running
              ? "Working — you can leave this page open, or come back later."
              : status?.finished_at
                ? `Last search finished ${relativeTime(status.finished_at)}.`
                : "The three stages of a search appear here."}
          </p>
        </div>

        <div className="space-y-4 px-5 py-4">
          <ol className="grid gap-2 sm:grid-cols-3">
            {STEPS.map((step, index) => {
              const done = current > index || (current === index && status?.state !== "running" && index === 2);
              const active = current === index && status?.state === "running";
              return (
                <li
                  key={step.id}
                  className={`rounded-xl border px-3 py-2 ${
                    active
                      ? "border-brand/40 bg-brand-soft/50"
                      : done
                        ? "border-good/30 bg-good-soft/30"
                        : "border-line bg-paper"
                  }`}
                >
                  <p className="flex items-center gap-2 text-[13px] font-semibold text-ink">
                    {done ? (
                      <Icon name="check" className="size-3.5 text-good" />
                    ) : active ? (
                      <Spinner className="size-3.5 text-brand" />
                    ) : (
                      <span className="inline-flex size-3.5 items-center justify-center rounded-full border border-line text-[9px] text-ink-faint">
                        {index + 1}
                      </span>
                    )}
                    {step.label}
                  </p>
                  <p className="mt-0.5 text-[11px] text-ink-soft">{step.hint}</p>
                </li>
              );
            })}
          </ol>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Metric label="Sources found" value={status?.sources_found || 0} tone={status?.sources_found ? "brand" : undefined} />
            <Metric label="Pages checked" value={`${status?.pages_done || 0}/${status?.pages_total || 0}`} />
            <Metric label="Images checked" value={status?.images_scanned || 0} />
            <Metric label="Findings" value={findings} tone={findings ? "good" : undefined} />
          </div>

          {status?.engines?.length ? (
            <div className="flex flex-wrap gap-2">
              {status.engines.map((engine, index) => {
                const meta = ENGINE_STATUS[engine.status] || ENGINE_STATUS.empty;
                return (
                  <span
                    key={`${engine.key}-${index}`}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-white px-2.5 py-1 text-[12px] text-ink-soft"
                    title={engine.note}
                  >
                    <Badge tone={meta.tone}>{meta.label}</Badge>
                    {engine.name}
                    <span className="text-ink-faint">· {engine.pages} pages</span>
                  </span>
                );
              })}
            </div>
          ) : null}

          {status?.duplicates ? (
            <p className="rounded-xl border border-line bg-white px-3 py-2 text-[12px] text-ink-soft">
              {status.duplicates} photo(s) this search turned up are already in your findings list — nothing was
              duplicated. Check the Matches tab for the existing entries.
            </p>
          ) : null}

          {findings ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-alert/35 bg-alert-soft/40 px-3 py-2.5">
              <p className="text-sm font-medium text-ink">
                {findings} finding{findings === 1 ? "" : "s"} to review — each one shows who posted it, where, and why it
                matched.
              </p>
              <Button size="sm" icon="flag" onClick={() => onNavigate?.("matches")}>
                Review findings
              </Button>
            </div>
          ) : null}

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-faint">Activity log</p>
              <span className="text-[11px] text-ink-faint">{status?.log?.length || 0} entries</span>
            </div>
            <div
              ref={logRef}
              className="scrollbar-thin h-56 overflow-y-auto rounded-xl border border-line bg-paper px-3 py-2 font-mono text-[12px] leading-relaxed"
            >
              {status?.log?.length ? (
                status.log.map((entry, index) => (
                  <div key={`${entry.ts}-${index}`} className="flex gap-2">
                    <span className="shrink-0 text-ink-faint">
                      {new Date(entry.ts).toLocaleTimeString(undefined, {
                        hour: "2-digit",
                        minute: "2-digit",
                        second: "2-digit",
                      })}
                    </span>
                    <span className={LOG_TONE[entry.level] || "text-ink-soft"}>{entry.message}</span>
                  </div>
                ))
              ) : (
                <p className="py-6 text-center text-ink-faint">Search activity will appear here.</p>
              )}
            </div>
            {status?.started_at ? (
              <p className="mt-2 text-[11px] text-ink-faint">
                Started {formatDateTime(status.started_at)}
                {status?.finished_at ? ` · finished ${relativeTime(status.finished_at)}` : ""}
              </p>
            ) : null}
          </div>
        </div>
      </Card>
    </div>
  );
}

function Metric({ label, value, tone }) {
  const tones = { good: "text-good", brand: "text-brand", amber: "text-amber" };
  return (
    <div className="rounded-xl border border-line-soft bg-paper px-3 py-2">
      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-faint">{label}</p>
      <p className={`text-lg font-semibold ${tones[tone] || "text-ink"}`}>{value}</p>
    </div>
  );
}
