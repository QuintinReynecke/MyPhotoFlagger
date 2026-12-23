import { useCallback, useEffect, useState } from "react";
import { api, formatDateTime, hostOf, relativeTime } from "../api";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  Icon,
  IconButton,
  SectionHeading,
  Spinner,
  Switch,
  inputClass,
  useToast,
} from "./ui";

const STATUS = {
  complete: { tone: "good", label: "Last scan read the page" },
  partial: { tone: "amber", label: "Partial scan – not everything was read" },
  blocked_auth: { tone: "amber", label: "Login wall – nothing public was read" },
  blocked_robots: { tone: "amber", label: "robots.txt asked us to stop" },
  browser_assisted: { tone: "brand", label: "Read in your own browser" },
  empty: { tone: "neutral", label: "Opened, no images" },
  error: { tone: "alert", label: "Could not open page" },
  // Rows written by older versions keep their meaning.
  ok: { tone: "good", label: "Last scan OK" },
  login_wall: { tone: "amber", label: "Login wall – partial scan" },
};

const PLATFORM_LABEL = {
  facebook: "Facebook",
  instagram: "Instagram",
  tiktok: "TikTok",
  twitter: "X",
  reddit: "Reddit",
  pinterest: "Pinterest",
  youtube: "YouTube",
  web: "Website",
};

export default function WatchlistManager({ onScanQueued }) {
  const toast = useToast();
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [label, setLabel] = useState("");
  const [url, setUrl] = useState("");
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [platforms, setPlatforms] = useState({});

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/watchlist");
      setEntries(body.entries);
    } catch (error) {
      toast.push(`Could not load the watchlist: ${error.message}`, "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
    api
      .get("/api/platforms")
      .then((body) => {
        const map = {};
        body.platforms.forEach((item) => {
          map[item.key] = item;
        });
        setPlatforms(map);
      })
      .catch(() => setPlatforms({}));
  }, [load]);

  const add = async (event) => {
    event.preventDefault();
    if (!label.trim() || !url.trim()) return;
    setSaving(true);
    try {
      await api.post("/api/watchlist", { label: label.trim(), url: url.trim() });
      setLabel("");
      setUrl("");
      toast.push("Added to your watchlist.", "success");
      await load();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (entry, active) => {
    setBusyId(entry.id);
    try {
      const body = await api.patch(`/api/watchlist/${entry.id}`, { active });
      setEntries((current) => current.map((item) => (item.id === entry.id ? body.entry : item)));
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusyId(null);
    }
  };

  const scanNow = async (entry) => {
    setBusyId(entry.id);
    try {
      await api.post("/api/scans/run", { watchlist_ids: [entry.id] });
      toast.push(`Scanning “${entry.label}” …`, "info");
      onScanQueued?.();
      await load();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusyId(null);
    }
  };

  const detectKey = (value) => {
    const cleaned = value.trim().toLowerCase();
    if (!cleaned) return null;
    const rules = [
      ["facebook", ["facebook.com", "fb.com", "fb.watch"]],
      ["instagram", ["instagram.com", "instagr.am"]],
      ["tiktok", ["tiktok.com"]],
      ["twitter", ["twitter.com", "x.com"]],
      ["reddit", ["reddit.com", "redd.it"]],
      ["pinterest", ["pinterest.com", "pin.it"]],
      ["youtube", ["youtube.com", "youtu.be"]],
    ];
    const host = cleaned.replace(/^https?:\/\//, "").split("/")[0];
    const match = rules.find(([, hosts]) => hosts.some((item) => host === item || host.endsWith(`.${item}`)));
    return match ? match[0] : cleaned.includes(".") ? "web" : null;
  };

  const detected = platforms[detectKey(url)] || null;

  const remove = async (entry) => {
    if (!window.confirm(`Stop watching “${entry.label}”?`)) return;
    try {
      await api.delete(`/api/watchlist/${entry.id}`);
      setEntries((current) => current.filter((item) => item.id !== entry.id));
      toast.push("Removed from the watchlist.", "success");
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  return (
    <div className="space-y-6">
      <SectionHeading
        eyebrow="Saved sites"
        title="Public pages to watch"
        description="Add public profiles, school or daycare galleries, club pages and blogs. Only pages anyone can open without an account work reliably."
      />

      <Card className="p-5">
        <form onSubmit={add} className="grid gap-3 sm:grid-cols-[1fr_1.4fr_auto] sm:items-end">
          <Field label="Label" htmlFor="watch-label" hint="A name you will recognise later">
            <input
              id="watch-label"
              className={inputClass}
              placeholder="Grandma's public Facebook"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              maxLength={120}
            />
          </Field>
          <Field
            label="Public URL"
            htmlFor="watch-url"
            hint={
              detected
                ? `${detected.name} — ${detected.coverage.split(".")[0]}.`
                : "https:// is added automatically"
            }
          >
            <input
              id="watch-url"
              className={inputClass}
              placeholder="facebook.com/grandma.public.page"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
            />
          </Field>
          <Button type="submit" icon="link" disabled={saving || !label.trim() || !url.trim()}>
            {saving ? "Adding…" : "Add page"}
          </Button>
        </form>
        <p className="mt-3 flex items-start gap-2 rounded-lg bg-paper-deep px-3 py-2 pr-4 text-xs leading-snug text-ink-soft">
          <Icon name="alert" className="mt-0.5 size-3.5 shrink-0 text-amber" />
          Pages behind a login can still be scanned, but only the public preview is visible, so results are partial.
          KidGuard reports that clearly instead of failing silently.
        </p>
      </Card>

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-ink-soft">
          <Spinner /> Loading watchlist…
        </div>
      ) : entries.length === 0 ? (
        <EmptyState
          icon="globe"
          title="Nothing on the watchlist yet"
          description="Add the first public page above, or paste a suspect link in the Scan tab to check it immediately."
        />
      ) : (
        <ul className="space-y-2">
          {entries.map((entry) => {
            const status = STATUS[entry.last_scan_status] || {
              tone: "neutral",
              label: "Not scanned yet",
            };
            return (
              <li key={entry.id}>
                <Card className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="truncate font-semibold text-ink">{entry.label}</p>
                      <Badge tone={status.tone}>{status.label}</Badge>
                      <Badge tone="neutral">
                        {PLATFORM_LABEL[entry.platform] || platforms[entry.platform]?.name || (entry.platform || "web")}
                      </Badge>
                      {entry.active ? null : <Badge tone="slate">Paused</Badge>}
                    </div>
                    <a
                      href={entry.url}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-0.5 inline-flex max-w-full items-center gap-1 truncate text-sm text-brand hover:underline"
                      title={entry.url}
                    >
                      <Icon name="globe" className="size-3.5 shrink-0" />
                      <span className="truncate">{hostOf(entry.url)}</span>
                      <Icon name="external" className="size-3 shrink-0 opacity-60" />
                    </a>
                    <p className="mt-1 text-[11px] text-ink-faint">
                      {entry.last_scanned_at
                        ? `Last scanned ${relativeTime(entry.last_scanned_at)} · ${formatDateTime(entry.last_scanned_at)}`
                        : "Never scanned"}
                      {entry.last_scan_message && !["complete", "ok"].includes(entry.last_scan_status)
                        ? ` · ${entry.last_scan_message}`
                        : ""}
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <Switch
                      checked={Boolean(entry.active)}
                      onChange={(value) => toggle(entry, value)}
                      label={entry.active ? "Active" : "Paused"}
                      disabled={busyId === entry.id}
                    />
                    <Button
                      size="sm"
                      variant="secondary"
                      icon="radar"
                      onClick={() => scanNow(entry)}
                      disabled={busyId === entry.id}
                    >
                      Scan now
                    </Button>
                    <IconButton icon="trash" label="Remove from watchlist" tone="danger" onClick={() => remove(entry)} />
                  </div>
                </Card>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
