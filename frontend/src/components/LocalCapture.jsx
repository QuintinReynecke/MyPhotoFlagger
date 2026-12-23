import { useCallback, useEffect, useRef, useState } from "react";
import { api, formatDateTime } from "../api";
import {
  Badge,
  Button,
  Card,
  Field,
  SectionHeading,
  Switch,
  inputClass,
  useToast,
} from "./ui";

/* Two things a headless scanner cannot do on its own: read a page the parent is
   signed in to, and stay on duty after they close the tab. Both stay on this
   machine. */
function CapturePanel({ onFound }) {
  const toast = useToast();
  const [status, setStatus] = useState(null);
  const [statusError, setStatusError] = useState("");
  const [busy, setBusy] = useState(false);
  const [label, setLabel] = useState("");
  const [platform, setPlatform] = useState("");
  const [result, setResult] = useState(null);
  const fileRef = useRef(null);

  useEffect(() => {
    api
      .get("/api/ingest")
      .then((body) => {
        setStatus(body);
        setStatusError("");
      })
      .catch((error) => {
        setStatus(null);
        setStatusError(
          error?.status === 403
            ? "Open KidGuard on the computer that runs it (127.0.0.1). The token is never shown to a browser on another machine."
            : "KidGuard could not read its local capture settings."
        );
      });
  }, []);

  const copyToken = async () => {
    if (!status?.token) return;
    try {
      await navigator.clipboard.writeText(status.token);
      toast.push("Token copied. Paste it into the extension.", "success");
    } catch {
      toast.push("Could not copy. Select the token text and copy it by hand.", "error");
    }
  };

  const upload = async (event) => {
    event.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file) {
      toast.push("Choose a saved page first (.html, .mhtml or .zip).", "error");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    form.append("label", label);
    form.append("platform", platform);
    setBusy(true);
    setResult(null);
    try {
      const response = await fetch("/api/ingest/archive", {
        method: "POST",
        headers: { Authorization: `Bearer ${status?.token || ""}` },
        body: form,
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || "The import failed.");
      setResult(body);
      if (body.findings?.length) {
        toast.push(`${body.findings.length} finding(s) from the saved page.`, "success");
        onFound?.();
      } else {
        toast.push(
          `Checked ${body.media_scored} of ${body.images_seen} picture(s) — no match.`
        , "info");
      }
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <SectionHeading
        eyebrow="Your own browser"
        title="Read a page you are signed in to"
        description="Social sites show a login wall to any automated visitor. Instead of logging the scanner in, the extension reads the page you are already looking at and posts the pictures here, to this machine only."
      />

      <div className="mt-4 space-y-4">
        <div className="rounded-xl border border-line bg-paper-deep/60 p-4">
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
            Step 1 · your local token
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded-lg border border-line bg-white px-3 py-2 font-mono text-xs text-ink">
              {status?.token || (statusError ? "not available here" : "loading…")}
            </code>
            <Button
              size="sm"
              variant="secondary"
              icon="lock"
              onClick={copyToken}
              disabled={!status?.token}
            >
              Copy
            </Button>
          </div>
          {statusError ? (
            <p className="mt-2 text-[11px] text-amber">{statusError}</p>
          ) : null}
          <p className="mt-2 text-[11px] text-ink-faint">
            Kept in {status?.token_path || "data/ingest_token"} on this computer.
            It only authorises captures from this machine.
          </p>
        </div>

        <div className="rounded-xl border border-line p-4">
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
            Step 2 · load the extension once
          </p>
          <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm text-ink-soft">
            <li>Open your browser's extensions page and switch on “developer mode”.</li>
            <li>Choose “Load unpacked” and pick the folder below.</li>
            <li>Paste the token into the extension popup and save.</li>
            <li>Open any public page, click the KidGuard icon, press “Scan this page”.</li>
          </ol>
          <code className="mt-2 block truncate rounded-lg border border-line bg-white px-3 py-2 font-mono text-xs text-ink-soft">
            {status?.extension_dir || "extension/"}
          </code>
          <p className="mt-2 text-[11px] text-ink-faint">
            Prefer no extension? Open the bookmarklet file in the same folder and
            drag it to your bookmarks bar.
          </p>
        </div>

        <form className="rounded-xl border border-line p-4" onSubmit={upload}>
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
            Or import a page you saved
          </p>
          <p className="mt-1 text-xs text-ink-faint">
            Save a page from your browser (Ctrl+S → “Webpage, complete” or .mhtml)
            and drop it here. Nothing is fetched from the internet.
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <Field label="Saved page" htmlFor="archive-file">
              <input
                id="archive-file"
                ref={fileRef}
                type="file"
                accept=".html,.htm,.mhtml,.mht,.zip"
                className="w-full text-sm text-ink-soft"
              />
            </Field>
            <Field label="What is this page?" htmlFor="archive-label" hint="Shown as the account name on the finding.">
              <input
                id="archive-label"
                className={inputClass}
                value={label}
                onChange={(event) => setLabel(event.target.value)}
                placeholder="Grandma's public page"
              />
            </Field>
            <Field label="Site" htmlFor="archive-platform">
              <select
                id="archive-platform"
                className={inputClass}
                value={platform}
                onChange={(event) => setPlatform(event.target.value)}
              >
                <option value="">Not sure</option>
                <option value="facebook">Facebook</option>
                <option value="instagram">Instagram</option>
                <option value="tiktok">TikTok</option>
                <option value="twitter">X</option>
                <option value="blog">Blog or website</option>
              </select>
            </Field>
            <div className="flex items-end">
              <Button type="submit" icon="image" disabled={busy}>
                {busy ? "Reading…" : "Check this page"}
              </Button>
            </div>
          </div>
          {result ? (
            <div className="mt-3 rounded-lg border border-line bg-paper-deep/60 p-3 text-xs text-ink-soft">
              <p className="font-semibold text-ink">
                {result.images_seen} picture(s) found, {result.media_scored} scored,{" "}
                {result.findings.length} match(es).
              </p>
              {result.warnings?.length ? (
                <ul className="mt-1 list-disc pl-4 text-amber">
                  {result.warnings.map((warning) => (
                    <li key={warning}>{warning}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </form>
      </div>
    </Card>
  );
}

function PivotPanel({ onQueued }) {
  const toast = useToast();
  const [status, setStatus] = useState(null);
  const [keywords, setKeywords] = useState("");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState(null);

  useEffect(() => {
    api
      .get("/api/text-pivot")
      .then((body) => {
        setStatus(body);
        setKeywords(body.keywords || "");
      })
      .catch(() => setStatus(null));
  }, []);

  const run = async () => {
    if (!keywords.trim()) {
      toast.push("Type a school name, a club tag or a public handle.", "error");
      return;
    }
    setBusy(true);
    setReport(null);
    try {
      const body = await api.post("/api/text-pivot", { keywords });
      setReport(body);
      if (body.queued) {
        toast.push(`${body.queued} page(s) added to your saved sites.`, "success");
        onQueued?.();
      } else if (body.errors?.length) {
        toast.push(body.errors[0], "error");
      } else {
        toast.push("Searched. No new pages to add.", "info");
      }
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <SectionHeading
        eyebrow="Words, not photos"
        title="Search by name instead of uploading a face"
        description="Reverse-image search means handing your child's photo to Google or Yandex. This searches your own words instead — a school, a club tag, a public handle — and adds whatever public pages come back to your saved sites."
      />
      <div className="mt-4 space-y-3">
        <Field
          label="Words to search for"
          htmlFor="pivot-keywords"
          hint="Comma-separated. One search per phrase, paced politely."
        >
          <input
            id="pivot-keywords"
            className={inputClass}
            value={keywords}
            onChange={(event) => setKeywords(event.target.value)}
            placeholder="Little Sprouts daycare, #RiversideFC u9, @grandma.public"
          />
        </Field>
        <div className="flex flex-wrap items-center gap-2">
          <Button icon="search" onClick={run} disabled={busy}>
            {busy ? "Searching…" : "Search and save pages"}
          </Button>
          {status?.engines?.map((engine) => (
            <Badge
              key={engine.key}
              tone={engine.enabled ? "good" : "neutral"}
              icon={engine.enabled ? "check" : "clock"}
            >
              {engine.name}
              {engine.needs_setup && !engine.enabled ? " — set up" : ""}
            </Badge>
          ))}
        </div>
        <p className="text-[11px] text-ink-faint">{status?.privacy}</p>
        {report ? (
          <div className="rounded-lg border border-line bg-paper-deep/60 p-3 text-xs text-ink-soft">
            <p className="font-semibold text-ink">
              {report.results.length} result(s), {report.queued} queued.
            </p>
            {report.results.length ? (
              <ul className="mt-1 space-y-1">
                {report.results.slice(0, 6).map((item) => (
                  <li key={item.url} className="truncate">
                    <a
                      className="text-brand underline decoration-brand/30"
                      href={item.url}
                      target="_blank"
                      rel="noreferrer noopener"
                    >
                      {item.title || item.url}
                    </a>
                  </li>
                ))}
              </ul>
            ) : null}
            {report.errors?.length ? (
              <ul className="mt-1 list-disc pl-4 text-amber">
                {report.errors.map((error) => (
                  <li key={error}>{error}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </div>
    </Card>
  );
}

const JOB_LABEL = {
  watchlist: "Saved sites",
  text_pivot: "Word search",
};

function SchedulerPanel({ onRun }) {
  const toast = useToast();
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api
      .get("/api/scheduler")
      .then(setState)
      .catch(() => setState(null));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = async (enabled) => {
    try {
      await api.patch("/api/settings", { scheduler_enabled: enabled });
      load();
      toast.push(enabled ? "Automatic checking is on." : "Automatic checking is off.", "success");
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const runNow = async () => {
    setBusy(true);
    try {
      const result = await api.post("/api/scheduler/run", {});
      if (result.ran) {
        toast.push("Scheduled checks ran.", "success");
        onRun?.();
      } else {
        toast.push(result.reason || "Nothing was due.", "info");
      }
      load();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <SectionHeading
        eyebrow="While you are away"
        title="Check again on a schedule"
        description="Runs the same local scan and the same word search at an interval you choose. Nothing leaves the computer and nothing is uploaded."
      />
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Switch
          checked={Boolean(state?.enabled)}
          onChange={toggle}
          label={state?.enabled ? "On" : "Off"}
        />
        <span className="text-xs text-ink-faint">
          every {state?.interval_minutes ? Math.round(state.interval_minutes / 60) : 6} hour(s)
        </span>
        <Button size="sm" variant="secondary" icon="radar" onClick={runNow} disabled={busy}>
          {busy ? "Running…" : "Run the checks now"}
        </Button>
      </div>
      <dl className="mt-4 grid gap-2 sm:grid-cols-2">
        {Object.entries(state?.jobs || {}).map(([key, job]) => (
          <div key={key} className="rounded-xl border border-line p-3">
            <dt className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-faint">
              {JOB_LABEL[key] || key}
            </dt>
            <dd className="mt-1 text-sm text-ink-soft">
              {job.last_run_at ? formatDateTime(job.last_run_at) : "never run"}
              {job.last_status ? (
                <Badge
                  className="ml-2"
                  tone={job.last_status === "ok" || job.last_status === "started" ? "good" : "amber"}
                >
                  {job.last_status}
                </Badge>
              ) : null}
            </dd>
            {job.last_message ? (
              <dd className="mt-1 text-[11px] text-ink-faint">{job.last_message}</dd>
            ) : null}
          </div>
        ))}
      </dl>
    </Card>
  );
}

export default function LocalCapture({ onFound, onQueued }) {
  return (
    <div className="space-y-5">
      <CapturePanel onFound={onFound} />
      <PivotPanel onQueued={onQueued} />
      <SchedulerPanel onRun={onFound} />
    </div>
  );
}
