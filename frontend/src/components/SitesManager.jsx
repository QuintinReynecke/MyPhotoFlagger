import { useCallback, useEffect, useState } from "react";
import { api, relativeTime } from "../api";
import {
  Badge,
  Button,
  Card,
  Field,
  Icon,
  IconButton,
  SectionHeading,
  Spinner,
  Switch,
  useToast,
  inputClass,
} from "./ui";

/* One status pill per row: green means this scan can read the site. */
const TONES = {
  connected: "good",
  ready: "good",
  empty: "neutral",
  never: "neutral",
  blocked: "amber",
  needs_permission: "amber",
  error: "alert",
};

const DOTS = {
  connected: "bg-good",
  ready: "bg-good",
  empty: "bg-slate",
  never: "bg-ink-faint",
  blocked: "bg-amber",
  needs_permission: "bg-amber",
  error: "bg-alert",
};

function SiteRow({ site, busy, onToggle, onRemove }) {
  return (
    <li
      className={`flex flex-wrap items-center gap-3 border-b border-line-soft px-4 py-3 last:border-b-0 ${
        site.enabled ? "" : "bg-paper/60"
      }`}
    >
      <Switch
        checked={site.enabled}
        disabled={busy}
        onChange={(next) => onToggle(site, next)}
        label={<span className="sr-only">Check {site.name}</span>}
      />

      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-ink">
          <span className={site.enabled ? "" : "text-ink-soft"}>
            {site.name}
          </span>
          {site.builtin ? (
            <Badge tone="slate">Default</Badge>
          ) : (
            <Badge tone="brand">Added by you</Badge>
          )}
        </p>
        <p className="truncate text-xs text-ink-faint">
          {site.kind === "internet"
            ? "The words you typed and the links you saved, across the open web"
            : site.host || site.url}
        </p>
      </div>

      <div className="flex items-center gap-3">
        <div className="text-right">
          <p className="flex items-center justify-end gap-1.5 text-[13px] font-medium text-ink-soft">
            <span
              className={`size-1.5 rounded-full ${DOTS[site.status] || "bg-ink-faint"}`}
            />
            {site.status_label}
          </p>
          <p className="text-[11px] text-ink-faint">
            {site.last_checked_at
              ? `Checked ${relativeTime(site.last_checked_at)}${
                  site.last_images ? ` · ${coverageText(site)}` : ""
                }`
              : site.status_detail}
          </p>
        </div>
        <Badge
          tone={TONES[site.status] || "neutral"}
          className="hidden sm:inline-flex"
        >
          {site.enabled ? "Selected" : "Off"}
        </Badge>
        {site.builtin ? null : (
          <IconButton
            icon="trash"
            label={`Remove ${site.name}`}
            tone="danger"
            disabled={busy}
            onClick={() => onRemove(site)}
          />
        )}
      </div>
    </li>
  );
}

/* The list of places is not fixed: on every scan a model running on this
   computer is asked where this child's photos could be. It is on out of the
   box — nothing to switch on — and it only ever receives words. */
function AdvisorCard({ toast }) {
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(false);
  const [showSetup, setShowSetup] = useState(false);
  const [url, setUrl] = useState("");
  const [model, setModel] = useState("");

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/advisor");
      setState(body);
      setUrl(body.url || "");
      setModel(body.configured_model || "");
    } catch (error) {
      toast.push(error.message, "error");
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  const save = useCallback(
    async (patch, message) => {
      setBusy(true);
      try {
        await api.put("/api/settings", patch);
        await load();
        toast.push(message, "success");
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setBusy(false);
      }
    },
    [load, toast],
  );

  if (!state) return null;

  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-brand-ink">
            <Icon name="radar" className="size-3.5" /> Where to look, decided
            every scan
          </p>
          <p className="mt-1 max-w-prose text-[13px] leading-relaxed text-ink-soft">
            Before each scan KidGuard asks a model running on this computer where
            your child&apos;s photos could plausibly be — a school gallery, a club
            page, a local news site — and visits every place it names. Only the
            words you typed are sent. Never a photo.
          </p>
        </div>
        <Badge tone={state.available ? "good" : "neutral"} icon={state.available ? "check" : "search"}>
          {state.available ? "On" : "Searching by words"}
        </Badge>
      </div>

      <p className="rounded-xl border border-line bg-paper/70 px-3 py-2 text-[13px] leading-relaxed text-ink-soft">
        {state.available ? (
          <>
            <span className="font-semibold text-ink">{state.model}</span> is
            answering at {state.url} — its list of places is added to every scan.
          </>
        ) : (
          <>
            No local model is answering at {state.url || "a model address"}, so
            scans use the words you typed and the sites you saved. Install{" "}
            <a
              className="font-semibold text-brand-ink underline decoration-brand/40 underline-offset-2"
              href="https://ollama.com"
              target="_blank"
              rel="noreferrer"
            >
              Ollama
            </a>{" "}
            and pull any model to turn this on — nothing else to configure.
          </>
        )}
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" size="sm" icon="settings" onClick={() => setShowSetup((v) => !v)}>
          {showSetup ? "Hide model settings" : "Model settings"}
        </Button>
        <Button
          variant="ghost"
          size="sm"
          icon="activities"
          onClick={load}
          disabled={busy}
        >
          Check again
        </Button>
        <Button
          variant="ghost"
          size="sm"
          onClick={() =>
            save(
              { advisor_enabled: !state.enabled },
              state.enabled
                ? "The advisor is off; scans use your words and saved sites."
                : "The advisor will be asked on your next scan.",
            )
          }
          disabled={busy}
        >
          {state.enabled ? "Turn off" : "Turn on"}
        </Button>
      </div>

      {showSetup ? (
        <div className="flex flex-wrap items-end gap-3 border-t border-line-soft pt-3">
          <Field
            label="Model address"
            htmlFor="advisor-url"
            className="min-w-[240px] flex-[2]"
            hint="Ollama answers at http://127.0.0.1:11434. Any OpenAI-compatible address ending in /v1 also works."
          >
            <input
              id="advisor-url"
              className={inputClass}
              value={url}
              maxLength={2048}
              placeholder="http://127.0.0.1:11434"
              onChange={(event) => setUrl(event.target.value)}
            />
          </Field>
          <Field
            label="Model name (optional)"
            htmlFor="advisor-model"
            className="min-w-[160px] flex-1"
            hint="Leave empty to use whichever model is installed."
          >
            <input
              id="advisor-model"
              className={inputClass}
              value={model}
              maxLength={200}
              placeholder="whichever is installed"
              onChange={(event) => setModel(event.target.value)}
            />
          </Field>
          <Button
            type="button"
            icon="check"
            disabled={busy}
            onClick={() =>
              save(
                { advisor_url: url.trim(), advisor_model: model.trim() },
                "Saved. The next scan will ask this model where to look.",
              )
            }
          >
            Save
          </Button>
        </div>
      ) : null}
    </Card>
  );
}

function coverageText(site) {
  const photos = `${site.last_images} photo${site.last_images === 1 ? "" : "s"}`;
  if (!site.last_walked) return photos;
  const posts = `${site.last_walked} post${site.last_walked === 1 ? "" : "s"}${
    site.last_walk_total ? ` of ~${site.last_walk_total}` : ""
  }`;
  return `${photos} from ${posts} walked`;
}

export default function SitesManager() {
  const toast = useToast();
  const [sites, setSites] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/sites");
      setSites(body.sites || []);
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
    const interval = window.setInterval(load, 15000);
    return () => window.clearInterval(interval);
  }, [load]);

  const apply = useCallback((body) => {
    if (body?.sites) setSites(body.sites);
  }, []);

  const toggle = useCallback(
    async (site, enabled) => {
      setBusy(true);
      setSites((current) =>
        current.map((row) => (row.id === site.id ? { ...row, enabled } : row)),
      );
      try {
        apply(await api.patch(`/api/sites/${site.id}`, { enabled }));
      } catch (error) {
        toast.push(error.message, "error");
        load();
      } finally {
        setBusy(false);
      }
    },
    [apply, load, toast],
  );

  const remove = useCallback(
    async (site) => {
      setBusy(true);
      try {
        apply(await api.delete(`/api/sites/${site.id}`));
        toast.push(`${site.name} removed from the list.`, "success");
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setBusy(false);
      }
    },
    [apply, toast],
  );

  const selectAll = useCallback(
    async (enabled) => {
      setBusy(true);
      try {
        apply(await api.post("/api/sites/select-all", { enabled }));
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setBusy(false);
      }
    },
    [apply, toast],
  );

  const clearAll = useCallback(async () => {
    setBusy(true);
    try {
      const body = await api.post("/api/sites/clear-all");
      apply(body);
      setConfirmClear(false);
      toast.push(
        `Cleared: ${body.custom_removed} added site(s) and ${body.saved_removed} saved link(s) removed, everything switched off.`,
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
    }
  }, [apply, toast]);

  const restore = useCallback(async () => {
    setBusy(true);
    try {
      apply(await api.post("/api/sites/restore-defaults"));
      toast.push("The default list is back and switched on.", "success");
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusy(false);
    }
  }, [apply, toast]);

  const addSite = useCallback(
    async (event) => {
      event.preventDefault();
      if (!url.trim()) {
        toast.push("Paste the web address you want checked.", "error");
        return;
      }
      setBusy(true);
      try {
        const body = await api.post("/api/sites", {
          name: name.trim(),
          url: url.trim(),
        });
        apply(body);
        setName("");
        setUrl("");
        toast.push(
          body.created
            ? "Added — it will be checked on the next search."
            : "That site was already on the list; it is switched on again.",
          "success",
        );
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setBusy(false);
      }
    },
    [apply, name, toast, url],
  );

  const selected = sites.filter((site) => site.enabled).length;
  const custom = sites.filter((site) => !site.builtin).length;

  return (
    <div className="space-y-5">
      <SectionHeading
        eyebrow="Settings"
        title="Sites we check"
        description="Every place KidGuard can look, in one list. Anything switched on is checked when you press “Scan now”; switch a site off to leave it alone. All of them are on to begin with."
        action={
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="secondary"
              size="sm"
              icon="check"
              onClick={() => selectAll(true)}
              disabled={busy}
            >
              Select all
            </Button>
            <Button
              variant="subtle"
              size="sm"
              icon="x"
              onClick={() => selectAll(false)}
              disabled={busy}
            >
              Select none
            </Button>
            {confirmClear ? (
              <>
                <Button
                  variant="danger"
                  size="sm"
                  icon="trash"
                  onClick={clearAll}
                  disabled={busy}
                >
                  Yes, clear everything
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setConfirmClear(false)}
                  disabled={busy}
                >
                  Cancel
                </Button>
              </>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                icon="trash"
                onClick={() => setConfirmClear(true)}
                disabled={busy}
              >
                Clear all
              </Button>
            )}
          </div>
        }
      />

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-paper/70 px-4 py-2.5">
          <p className="text-[13px] font-semibold text-ink-soft">
            {selected} of {sites.length} selected
            {custom ? ` · ${custom} added by you` : ""}
          </p>
          <p className="text-[11px] text-ink-faint">
            {loading
              ? "Loading…"
              : "Status comes from the last search that opened the site"}
          </p>
        </div>

        {loading && !sites.length ? (
          <p className="flex items-center gap-2 px-4 py-8 text-sm text-ink-soft">
            <Spinner /> Reading the list…
          </p>
        ) : sites.length === 0 ? (
          <p className="px-4 py-8 text-sm leading-relaxed text-ink-soft">
            Everything is cleared. Use “Select all” to switch the default list
            back on, or add a site below.
          </p>
        ) : (
          <ul>
            {sites.map((site) => (
              <SiteRow
                key={site.id}
                site={site}
                busy={busy}
                onToggle={toggle}
                onRemove={remove}
              />
            ))}
          </ul>
        )}

        <div className="border-t border-line bg-paper/70 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              icon="radar"
              onClick={restore}
              disabled={busy}
            >
              Restore the default list
            </Button>
            <p className="text-[11px] leading-snug text-ink-faint">
              Clear all removes every site you added and every saved profile
              link, and switches the rest off — a clean start. Nothing is
              deleted from your computer except those entries.
            </p>
          </div>
        </div>
      </Card>

      <Card className="p-4">
        <form onSubmit={addSite} className="flex flex-wrap items-end gap-3">
          <Field
            label="Name (optional)"
            htmlFor="site-name"
            className="min-w-[180px] flex-1"
          >
            <input
              id="site-name"
              className={inputClass}
              value={name}
              maxLength={120}
              placeholder="Daycare blog"
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field
            label="Web address"
            htmlFor="site-url"
            className="min-w-[240px] flex-[2]"
            hint="A public page you found — a profile, a gallery, a blog post. It is checked with everything else."
          >
            <input
              id="site-url"
              className={inputClass}
              value={url}
              maxLength={2048}
              placeholder="https://example.org/gallery"
              onChange={(event) => setUrl(event.target.value)}
            />
          </Field>
          <Button type="submit" icon="link" disabled={busy}>
            Add site
          </Button>
        </form>
      </Card>

      <AdvisorCard toast={toast} />

      <Card className="space-y-2 p-4">
        <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-brand-ink">
          <Icon name="lock" className="size-3.5" /> What each status means
        </p>
        <ul className="space-y-1 text-[13px] leading-relaxed text-ink-soft">
          <li>
            <span className="font-semibold text-ink">Connected</span> — the last
            search read photos from it.
          </li>
          <li>
            <span className="font-semibold text-ink">Login wall</span> — the
            public view was blocked. KidGuard never signs in, so the scan stays
            partial and says so.
          </li>
          <li>
            <span className="font-semibold text-ink">Not checked yet</span> —
            run a search to test it.
          </li>
          <li>
            <span className="font-semibold text-ink">Ready</span> — the open
            Internet row: searched by the words you typed and the links you
            saved. No photo is ever uploaded.
          </li>
        </ul>
        <p className="text-[11px] leading-snug text-ink-faint">
          WhatsApp chats are end-to-end encrypted and cannot be read by any
          scanner; public channel links still can. Everything else stays on this
          computer — the sites are opened, the photos are compared locally, and
          nothing about your child is uploaded.
        </p>
      </Card>
    </div>
  );
}
