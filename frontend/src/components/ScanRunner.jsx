import { useEffect, useRef, useState } from "react";
import { api, formatDateTime, relativeTime } from "../api";
import AccessPanel from "./AccessPanel";
import AccuracyPanel from "./AccuracyPanel";
import SourceHealth from "./SourceHealth";
import {
  Badge,
  Button,
  Card,
  Field,
  Icon,
  SectionHeading,
  Spinner,
  Switch,
  inputClass,
  useToast,
} from "./ui";

const STATE_LABEL = {
  idle: "Idle",
  running: "Scanning",
  finished: "Finished",
  stopped: "Stopped",
  error: "Error",
};

const LOG_TONE = {
  match: "text-good font-semibold",
  warn: "text-amber",
  error: "text-alert",
  info: "text-ink-soft",
};

const ROBOTS_POLICIES = [
  {
    value: "user_initiated",
    label: "Fetch once, as me",
    hint: "Reads the page once, the way your own browser would, and records the site's robots.txt objection in the evidence.",
  },
  {
    value: "respect",
    label: "Obey robots.txt",
    hint: "Stops at any page the site asks crawlers to skip. Facebook and Instagram profiles will be skipped.",
  },
  {
    value: "ignore",
    label: "Don't check",
    hint: "Never fetches robots.txt. Fastest, and the least defensible if you ever have to explain the capture.",
  },
];

const TEST_STATUS = {
  pass: { tone: "good", icon: "check", label: "Passed" },
  skip: { tone: "neutral", icon: "lock", label: "Optional" },
  warn: { tone: "amber", icon: "alert", label: "Needs attention" },
  fail: { tone: "alert", icon: "x", label: "Failed" },
};

export default function ScanRunner({
  health,
  onScanQueued,
  onScanFinished,
  onMatchFound,
  onOpenCapture,
}) {
  const toast = useToast();
  const [status, setStatus] = useState(null);
  const [settings, setSettings] = useState(null);
  const [starting, setStarting] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState(null);
  const [session, setSession] = useState(null);
  const [oneOff, setOneOff] = useState({ label: "", url: "" });
  const previousRunning = useRef(false);
  const logRef = useRef(null);
  const saveTimer = useRef(null);

  useEffect(() => {
    let cancelled = false;
    let timer = null;
    const tick = async () => {
      let body = null;
      try {
        body = await api.get("/api/scans/status");
        if (cancelled) return;
        setStatus(body);
        const running = body.state === "running";
        if (previousRunning.current && !running) onScanFinished?.(body);
        previousRunning.current = running;
      } catch {
        /* keep polling quietly */
      }
      if (!cancelled)
        timer = window.setTimeout(
          tick,
          body?.state === "running" ? 1200 : 5000,
        );
    };
    tick();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [onScanFinished]);

  useEffect(() => {
    api
      .get("/api/session")
      .then(setSession)
      .catch(() => setSession(null));
  }, []);

  useEffect(() => {
    api
      .get("/api/settings")
      .then(setSettings)
      .catch((error) =>
        toast.push(`Could not load settings: ${error.message}`, "error"),
      );
  }, [toast]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [status?.log?.length]);

  useEffect(() => () => window.clearTimeout(saveTimer.current), []);

  const running = status?.state === "running";

  const startScan = async (payload) => {
    setStarting(true);
    try {
      const started = await api.post("/api/scans/run", payload);
      if (started?.cleared) {
        toast.push(
          `Cleared ${started.cleared} finding(s) from the previous scan. Verified leaks were kept.`,
          "success",
        );
      }
      previousRunning.current = true;
      setStatus(await api.get("/api/scans/status"));
      onScanQueued?.();
    } catch (error) {
      toast.push(error.message, "error");
      previousRunning.current = false;
    } finally {
      setStarting(false);
    }
  };

  const resetSession = async () => {
    try {
      const body = await api.delete("/api/session");
      setSession(body.session);
      toast.push(
        body.cleared
          ? "Session reset — saved login deleted. Scans are public-only again."
          : "Nothing was saved, so scans are already public-only.",
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const stopScan = async () => {
    try {
      await api.post("/api/scans/stop");
      toast.push("Stopping after the current image…", "warning");
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const updateSetting = (key, value) => {
    setSettings((current) => ({ ...current, [key]: value }));
    window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(async () => {
      try {
        const saved = await api.put("/api/settings", { [key]: value });
        setSettings(saved);
      } catch (error) {
        toast.push(error.message, "error");
      }
    }, 350);
  };

  const runSelfTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const body = await api.post("/api/test-pipeline");
      setTestResult(body);
      toast.push(
        body.overall === "pass"
          ? "Self-test passed — the local engines work on this machine."
          : "Self-test finished with warnings. Check the details below.",
        body.overall === "pass" ? "success" : "warning",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setTesting(false);
    }
  };

  const faceEngine = health?.engine?.face;
  const sessionActive = Boolean(
    session?.use_own_session ||
    session?.cookies_file ||
    session?.profile_exists,
  );
  const pagesTotal = status?.pages_total || 0;
  const progress = pagesTotal
    ? Math.min(100, Math.round(((status?.pages_done || 0) / pagesTotal) * 100))
    : 0;

  return (
    <div className="space-y-6">
      <SectionHeading
        eyebrow="Optional scan"
        title="Run a scan"
        description="KidGuard opens each public page in a hidden browser on this computer, scrolls it, and compares every visible photo with your vault."
        action={
          <Badge tone={faceEngine?.available ? "brand" : "slate"} icon="shield">
            {faceEngine?.available
              ? `Face engine ready · ${faceEngine.model}`
              : "Hash matching only"}
          </Badge>
        }
      />

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-line-soft bg-white px-5 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span
                className={`size-2 rounded-full ${
                  running
                    ? "animate-pulse bg-good"
                    : status?.state === "error"
                      ? "bg-alert"
                      : "bg-ink-faint/40"
                }`}
              />
              <h3 className="text-lg text-ink">
                {STATE_LABEL[status?.state] || "Ready"}
              </h3>
              {status?.scan_id ? (
                <Badge tone="neutral">run #{status.scan_id}</Badge>
              ) : null}
            </div>
            <p className="mt-0.5 text-sm text-ink-soft">
              {status?.message || "No scan has run yet."}
              {status?.current_label && running
                ? ` · now: ${status.current_label}`
                : ""}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge
              tone={sessionActive ? "brand" : "good"}
              icon={sessionActive ? "user" : "globe"}
            >
              {sessionActive ? "Using your saved session" : "Public only"}
            </Badge>
            <Button
              variant="ghost"
              size="sm"
              icon="trash"
              onClick={resetSession}
              title="Deletes the saved login from this computer and scans public content again."
            >
              Reset session
            </Button>
            {running ? (
              <Button variant="danger" icon="stop" onClick={stopScan}>
                Stop scan
              </Button>
            ) : (
              <Button
                icon="play"
                size="lg"
                onClick={() => startScan({})}
                disabled={starting}
              >
                {starting ? "Starting…" : "Run Scan Now"}
              </Button>
            )}
          </div>
        </div>

        <div className="space-y-4 px-5 py-4">
          <div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-paper-deep">
              <div
                className={`h-full rounded-full transition-all duration-500 ${status?.state === "error" ? "bg-alert" : "bg-brand"}`}
                style={{ width: `${progress}%` }}
              />
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
              <Metric
                label="Pages"
                value={`${status?.pages_done || 0}/${pagesTotal}`}
              />
              <Metric
                label="Images checked"
                value={status?.images_scanned || 0}
              />
              <Metric
                label="Matches"
                value={status?.matches_found || 0}
                tone={status?.matches_found ? "good" : undefined}
              />
              <Metric
                label="Login walls"
                value={status?.login_walls || 0}
                tone={status?.login_walls ? "amber" : undefined}
              />
            </div>
            {status?.login_walls && onOpenCapture ? (
              <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border border-amber/30 bg-amber-soft/50 px-3 py-2">
                <p className="flex-1 text-[11px] text-amber">
                  {status.login_walls} site(s) showed only their public part because
                  nobody was signed in. You can read those pages yourself without
                  giving KidGuard your password.
                </p>
                <Button size="sm" variant="secondary" icon="lock" onClick={onOpenCapture}>
                  Read them from my browser
                </Button>
              </div>
            ) : null}
            {status?.coverage ? (
              <p className="mt-2 text-[11px] text-ink-faint">
                {status.coverage.candidates_found != null
                  ? `${status.coverage.candidates_found} picture link(s) found · `
                  : ""}
                {status.coverage.media_scored != null
                  ? `${status.coverage.media_scored} scored`
                  : ""}
                {status.coverage.media_gated_out
                  ? ` · ${status.coverage.media_gated_out} too small to judge`
                  : ""}
                {status.coverage.expired_urls
                  ? ` · ${status.coverage.expired_urls} link(s) already expired`
                  : ""}
                {status.coverage.faces_gated_out
                  ? ` · ${status.coverage.faces_gated_out} face(s) unjudgeable`
                  : ""}
              </p>
            ) : null}
            {status?.started_at ? (
              <p className="mt-2 text-[11px] text-ink-faint">
                Started {relativeTime(status.started_at)} ·{" "}
                {formatDateTime(status.started_at)}
                {status?.finished_at
                  ? ` · finished ${relativeTime(status.finished_at)}`
                  : ""}
              </p>
            ) : null}
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-faint">
                Activity log
              </p>
              <span className="text-[11px] text-ink-faint">
                {status?.log?.length || 0} entries
              </span>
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
                    <span className={LOG_TONE[entry.level] || "text-ink-soft"}>
                      {entry.message}
                    </span>
                  </div>
                ))
              ) : (
                <p className="py-6 text-center text-ink-faint">
                  {status?.state === "finished" || status?.state === "stopped"
                    ? "The log of that run is no longer in memory — run a new scan to watch it live."
                    : "Scan activity will appear here."}
                </p>
              )}
            </div>
          </div>
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-5">
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="link" className="size-4 text-brand" /> Check a link
            right now
          </h3>
          <p className="mt-1 text-sm text-ink-soft">
            Found a suspect page? Paste the public URL and scan it immediately —
            no need to add it to the watchlist.
          </p>
          <form
            className="mt-3 space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              if (!oneOff.url.trim()) return;
              startScan({
                urls: [
                  {
                    label: oneOff.label.trim() || oneOff.url.trim(),
                    url: oneOff.url.trim(),
                  },
                ],
              });
              setOneOff({ label: "", url: "" });
            }}
          >
            <Field label="Label (optional)" htmlFor="oneoff-label">
              <input
                id="oneoff-label"
                className={inputClass}
                placeholder="Suspicious blog post"
                value={oneOff.label}
                onChange={(event) =>
                  setOneOff((current) => ({
                    ...current,
                    label: event.target.value,
                  }))
                }
              />
            </Field>
            <Field label="Public URL" htmlFor="oneoff-url">
              <input
                id="oneoff-url"
                className={inputClass}
                placeholder="https://example.com/gallery"
                value={oneOff.url}
                onChange={(event) =>
                  setOneOff((current) => ({
                    ...current,
                    url: event.target.value,
                  }))
                }
              />
            </Field>
            <Button
              type="submit"
              variant="secondary"
              icon="radar"
              className="w-full"
              disabled={running || starting}
            >
              Scan this link
            </Button>
          </form>
        </Card>

        <Card className="p-5">
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="flask" className="size-4 text-brand" /> Test Match
            Pipeline
          </h3>
          <p className="mt-1 text-sm text-ink-soft">
            Runs the real pHash and facial engines against generated and sample
            images on this computer. Nothing is downloaded or uploaded.
          </p>
          <Button
            className="mt-3 w-full"
            variant="secondary"
            icon="flask"
            onClick={runSelfTest}
            disabled={testing}
          >
            {testing ? (
              <span className="inline-flex items-center gap-2">
                <Spinner className="size-3.5" /> Testing engines…
              </span>
            ) : (
              "Run engine self-test"
            )}
          </Button>

          {testResult ? (
            <div className="mt-4 space-y-2">
              <div className="flex items-center justify-between">
                <Badge
                  tone={TEST_STATUS[testResult.overall]?.tone || "neutral"}
                >
                  {testResult.overall === "pass"
                    ? "All checks passed"
                    : testResult.overall === "warn"
                      ? "Passed with warnings"
                      : "Check failed"}
                </Badge>
                <span className="text-[11px] text-ink-faint">
                  {testResult.duration_seconds}s
                </span>
              </div>
              <ul className="space-y-2">
                {testResult.steps.map((step) => {
                  const meta = TEST_STATUS[step.status] || TEST_STATUS.warn;
                  return (
                    <li
                      key={step.key}
                      className="rounded-xl border border-line bg-paper px-3 py-2"
                    >
                      <div className="flex items-start gap-2">
                        <span
                          className={`mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full ${
                            meta.tone === "good"
                              ? "bg-good-soft text-good"
                              : meta.tone === "amber"
                                ? "bg-amber-soft text-amber"
                                : "bg-alert-soft text-alert"
                          }`}
                        >
                          <Icon name={meta.icon} className="size-3" />
                        </span>
                        <div className="min-w-0">
                          <p className="text-sm font-semibold text-ink">
                            {step.name}
                          </p>
                          <p className="text-xs leading-snug text-ink-soft">
                            {step.detail}
                          </p>
                          {step.metrics && Object.keys(step.metrics).length ? (
                            <details className="mt-1">
                              <summary className="cursor-pointer text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-faint">
                                Measurements
                              </summary>
                              <pre className="mt-1 max-h-40 overflow-auto rounded-lg bg-white p-2 text-[11px] text-ink-soft">
                                {JSON.stringify(step.metrics, null, 2)}
                              </pre>
                            </details>
                          ) : null}
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : null}
        </Card>
      </div>

      <AccessPanel onFound={onMatchFound} />

      <AccuracyPanel />

      <SourceHealth refreshKey={status?.scan_id || 0} />

      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="radar" className="size-4 text-brand" /> Match
            sensitivity
          </h3>
          <span className="text-[11px] text-ink-faint">
            Saved automatically
          </span>
        </div>
        <p className="mt-1 max-w-2xl text-sm text-ink-soft">
          Higher sensitivity finds more possible leaks but also more false
          alarms. The defaults are tuned for family photos of children. Change
          them if the self-test hints at it.
        </p>

        {settings ? (
          <div className="mt-4 grid gap-5 md:grid-cols-2">
            <Slider
              label="Facial match confidence"
              value={settings.face_similarity_threshold}
              min={0.45}
              max={0.75}
              step={0.01}
              display={`${Math.round(settings.face_similarity_threshold * 100)}%`}
              hint={`A found face must be at least ${Math.round(settings.face_similarity_threshold * 100)}% similar to a vault face. Lower finds harder photos of the same child (other days, other angles) but shows more lookalikes.`}
              onChange={(value) =>
                updateSetting("face_similarity_threshold", Number(value))
              }
            />
            <Slider
              label="Edited-photo sensitivity"
              value={settings.phash_hamming_threshold}
              min={0}
              max={20}
              step={1}
              display={`${settings.phash_hamming_threshold} / 64 bits`}
              hint="0 only catches identical files. 10 catches resized, re-compressed and mildly cropped copies (recommended)."
              onChange={(value) =>
                updateSetting("phash_hamming_threshold", Number(value))
              }
            />
            <div className="md:col-span-2 rounded-xl border border-line-soft bg-paper px-3 py-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
                    Whole-feed walk
                  </p>
                  <p className="mt-1 text-xs leading-snug text-ink-soft">
                    Reads the profile the way the site's own app does, so a scan
                    reaches far past the first screen. Works anonymously on
                    TikTok, Pinterest and Reddit; Instagram and Facebook need an
                    optional login you already have. Each scan continues where
                    the last one stopped.
                  </p>
                </div>
                <Switch
                  checked={Boolean(settings.deep_walk)}
                  onChange={(next) => updateSetting("deep_walk", next)}
                  label="Walk the whole public feed"
                />
              </div>
              <div className="mt-3 grid gap-4 sm:grid-cols-2">
                <Field
                  label="Posts per source"
                  htmlFor="deep-walk-limit"
                  hint="How far one scan walks (20–2000)"
                >
                  <input
                    id="deep-walk-limit"
                    type="number"
                    min={20}
                    max={2000}
                    step={10}
                    className={inputClass}
                    disabled={!settings.deep_walk}
                    value={settings.deep_walk_limit}
                    onChange={(event) =>
                      updateSetting(
                        "deep_walk_limit",
                        Number(event.target.value),
                      )
                    }
                  />
                </Field>
              </div>
            </div>
            <div className="md:col-span-2 rounded-xl border border-line-soft bg-paper px-3 py-3">
              <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
                Permission to fetch
              </p>
              <p className="mt-1 max-w-2xl text-xs leading-snug text-ink-soft">
                Facebook and Instagram ask crawlers to stay off every profile
                page. A page you open yourself is not a crawl, so the default
                reads it once and writes the site's objection into the evidence.
                Choose "Obey robots.txt" to stop instead.
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                {ROBOTS_POLICIES.map((option) => {
                  const active = (settings.robots_policy || "user_initiated") === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      title={option.hint}
                      onClick={() => updateSetting("robots_policy", option.value)}
                      className={`rounded-full border px-3 py-1.5 text-xs transition-colors ${
                        active
                          ? "border-brand bg-brand text-white"
                          : "border-line bg-white text-ink-soft hover:border-brand"
                      }`}
                    >
                      {option.label}
                    </button>
                  );
                })}
              </div>
              <p className="mt-2 text-[11px] leading-snug text-ink-faint">
                {ROBOTS_POLICIES.find(
                  (option) => option.value === (settings.robots_policy || "user_initiated"),
                )?.hint}
              </p>
              <div className="mt-3 border-t border-line-soft pt-3">
                <Switch
                  checked={Boolean(settings.notarize_bundles)}
                  onChange={(next) => updateSetting("notarize_bundles", next)}
                  label="Anchor exported evidence bundles in Bitcoin (OpenTimestamps)"
                />
                <p className="mt-1 text-[11px] leading-snug text-ink-faint">
                  Proves a bundle existed at a point in time. Only a fingerprint
                  of the zip leaves this machine — never a photo.
                </p>
              </div>
            </div>
            <details className="md:col-span-2">
              <summary className="cursor-pointer text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
                Advanced scan limits
              </summary>
              <div className="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field
                  label="Min image size (px)"
                  htmlFor="min-size"
                  hint="Skips icons and logos"
                >
                  <input
                    id="min-size"
                    type="number"
                    min={32}
                    max={2000}
                    className={inputClass}
                    value={settings.min_image_dimension}
                    onChange={(event) =>
                      updateSetting(
                        "min_image_dimension",
                        Number(event.target.value),
                      )
                    }
                  />
                </Field>
                <Field
                  label="Max images / page"
                  htmlFor="max-images"
                  hint="Keeps scans quick"
                >
                  <input
                    id="max-images"
                    type="number"
                    min={5}
                    max={1000}
                    className={inputClass}
                    value={settings.max_images_per_page}
                    onChange={(event) =>
                      updateSetting(
                        "max_images_per_page",
                        Number(event.target.value),
                      )
                    }
                  />
                </Field>
                <Field
                  label="Max face checks / page"
                  htmlFor="max-faces"
                  hint="Photos after this are compared by hash only"
                >
                  <input
                    id="max-faces"
                    type="number"
                    min={1}
                    max={1000}
                    className={inputClass}
                    value={settings.max_faces_per_page}
                    onChange={(event) =>
                      updateSetting(
                        "max_faces_per_page",
                        Number(event.target.value),
                      )
                    }
                  />
                </Field>
                <Field
                  label="Scroll steps"
                  htmlFor="scroll-steps"
                  hint="Triggers lazy-loaded photos"
                >
                  <input
                    id="scroll-steps"
                    type="number"
                    min={0}
                    max={60}
                    className={inputClass}
                    value={settings.scroll_steps}
                    onChange={(event) =>
                      updateSetting("scroll_steps", Number(event.target.value))
                    }
                  />
                </Field>
              </div>
            </details>
          </div>
        ) : (
          <div className="mt-4 flex items-center gap-2 text-sm text-ink-soft">
            <Spinner /> Loading settings…
          </div>
        )}
      </Card>
    </div>
  );
}

function Metric({ label, value, tone }) {
  const tones = { good: "text-good", amber: "text-amber", alert: "text-alert" };
  return (
    <div className="rounded-xl border border-line-soft bg-paper px-3 py-2">
      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
        {label}
      </p>
      <p className={`text-lg font-semibold ${tones[tone] || "text-ink"}`}>
        {value}
      </p>
    </div>
  );
}

function Slider({ label, value, min, max, step, display, hint, onChange }) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
          {label}
        </p>
        <span className="font-mono text-xs font-semibold text-brand">
          {display}
        </span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="mt-2 w-full accent-[#0f6b5f]"
        aria-label={label}
      />
      <p className="mt-1 text-xs leading-snug text-ink-soft">{hint}</p>
    </div>
  );
}
