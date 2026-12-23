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
            ? "Google Lens and Yandex, for the whole open web"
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
  const [consent, setConsent] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/sites");
      setSites(body.sites || []);
      setConsent(Boolean(body.consent));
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
        description="Every place KidGuard can look, in one list. Anything switched on is checked when you press “Scan the internet”; switch a site off to leave it alone. All of them are on to begin with."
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
            public view was blocked. Your own saved session (More options →
            Watchlist scan) can get further.
          </li>
          <li>
            <span className="font-semibold text-ink">Not checked yet</span> —
            run a search to test it.
          </li>
          <li>
            <span className="font-semibold text-ink">
              Needs your permission
            </span>{" "}
            — the Internet row sends the photo to Google Lens and Yandex.
            Nothing is uploaded until you allow it in the search step.
          </li>
        </ul>
        <p className="text-[11px] leading-snug text-ink-faint">
          WhatsApp chats are end-to-end encrypted and cannot be read by any
          scanner; public channel links still can. Everything else stays on this
          computer — the sites are opened, the photos are compared locally, and
          nothing about your child is uploaded.
        </p>
        {!consent ? (
          <p className="text-[11px] leading-snug text-amber">
            Photo upload to the image search engines is currently off, so the
            Internet row will only check pages it can reach without sending your
            photo anywhere.
          </p>
        ) : null}
      </Card>
    </div>
  );
}
