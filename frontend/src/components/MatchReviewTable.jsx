import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  evidenceUrl,
  formatDateTime,
  hostOf,
  truncateMiddle,
  vaultImageUrl,
} from "../api";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Icon,
  Modal,
  SectionHeading,
  Spinner,
  useToast,
} from "./ui";

const TYPE_META = {
  exact: { label: "Identical photo", tone: "alert", icon: "copy" },
  edited: { label: "Edited copy", tone: "amber", icon: "image" },
  facial: { label: "Facial match", tone: "brand", icon: "user" },
  visual: { label: "Visual lead", tone: "amber", icon: "search" },
};

const STATUS_META = {
  pending: { label: "Pending review", tone: "amber" },
  verified: { label: "Verified leak", tone: "alert" },
  false_positive: { label: "False positive", tone: "slate" },
};

const FILTERS = [
  { id: "pending", label: "Pending review" },
  { id: "verified", label: "Verified leaks" },
  { id: "false_positive", label: "Dismissed" },
  { id: "all", label: "Everything" },
];

function typeMeta(type) {
  return TYPE_META[type] || { label: type, tone: "neutral", icon: "image" };
}

export default function MatchReviewTable({ onChanged, highlightId, embedded = false }) {
  const toast = useToast();
  const [matches, setMatches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState("pending");
  const [busyId, setBusyId] = useState(null);
  const [screenshot, setScreenshot] = useState(null);
  const [lightbox, setLightbox] = useState(null);
  const [report, setReport] = useState(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [selected, setSelected] = useState([]);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [clearOpen, setClearOpen] = useState(false);
  const [clearBusy, setClearBusy] = useState(false);

  const [lastScan, setLastScan] = useState(null);

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/matches?status=all");
      setMatches(body.matches);
    } catch (error) {
      toast.push(`Could not load findings: ${error.message}`, "error");
    } finally {
      setLoading(false);
    }
    try {
      const stats = await api.get("/api/stats");
      setLastScan(stats.last_scan || null);
    } catch {
      /* the notice is a bonus, not a requirement */
    }
  }, [toast]);

  useEffect(() => {
    load();
    const interval = window.setInterval(load, 8000);
    return () => window.clearInterval(interval);
  }, [load]);

  useEffect(() => {
    if (!highlightId) return;
    setFilter("all");
  }, [highlightId]);

  useEffect(() => {
    setSelected([]);
  }, [filter]);

  const coverageNotice = useMemo(() => {
    if (!lastScan || !lastScan.login_walls) return null;
    const pictures = lastScan.images_scanned || 0;
    return (
      `The last scan compared ${pictures} picture${pictures === 1 ? "" : "s"}, but ` +
      "some pages only show a public preview — the rest sits behind a login " +
      "that KidGuard never uses. Paste a public post link to check it directly."
    );
  }, [lastScan]);

  const counts = useMemo(
    () => ({
      pending: matches.filter((match) => match.status === "pending").length,
      verified: matches.filter((match) => match.status === "verified").length,
      false_positive: matches.filter((match) => match.status === "false_positive").length,
      all: matches.length,
    }),
    [matches]
  );

  const visible = useMemo(
    () => (filter === "all" ? matches : matches.filter((match) => match.status === filter)),
    [matches, filter]
  );

  const review = async (match, status) => {
    setBusyId(match.id);
    try {
      const body = await api.patch(`/api/matches/${match.id}`, { status });
      setMatches((current) => current.map((item) => (item.id === match.id ? { ...item, ...body.match } : item)));
      if (status === "verified") {
        toast.push("Marked as a verified leak. Evidence locked and the .zip bundle is ready.", "error");
      } else if (status === "false_positive") {
        toast.push("Dismissed. This image will be ignored in future scans.", "success");
      } else {
        toast.push("Moved back to pending review.", "info");
      }
      onChanged?.();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBusyId(null);
    }
  };

  const toggleSelected = (id) => {
    setSelected((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id]
    );
  };

  const toggleAll = () => {
    setSelected((current) =>
      current.length === visible.length ? [] : visible.map((match) => match.id)
    );
  };

  const clearFindings = async (keepVerified) => {
    setClearBusy(true);
    try {
      const body = await api.post("/api/matches/clear", { keep_verified: keepVerified });
      await load();
      setSelected([]);
      setClearOpen(false);
      onChanged?.();
      toast.push(
        body.cleared
          ? `Cleared ${body.cleared} finding${body.cleared === 1 ? "" : "s"}. Its screenshots and image copies went too.`
          : "There was nothing left to clear.",
        "success"
      );
    } catch (error) {
      toast.push(`Could not clear findings: ${error.message}`, "error");
    } finally {
      setClearBusy(false);
    }
  };

  const bulkReview = async (status) => {
    if (!selected.length) return;
    setBulkBusy(true);
    try {
      const body = await api.post("/api/matches/bulk", { ids: selected, status });
      await load();
      setSelected([]);
      const label =
        status === "verified"
          ? "verified leaks — evidence locked and bundles ready"
          : status === "false_positive"
            ? "dismissed as false positives"
            : "moved back to pending review";
      toast.push(`${body.updated} finding(s) ${label}.`, status === "verified" ? "error" : "success");
      onChanged?.();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBulkBusy(false);
    }
  };

  const bulkExport = async () => {
    if (!selected.length) return;
    setBulkBusy(true);
    try {
      const response = await fetch("/api/matches/bulk/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: selected }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `Export failed (HTTP ${response.status}).`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "kidguard-evidence-bundles.zip";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      toast.push(`Downloaded ${selected.length} evidence bundle(s).`, "success");
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setBulkBusy(false);
    }
  };

  const openReport = async (match) => {
    setReport({ match, text: null });
    setReportLoading(true);
    try {
      const body = await api.get(`/api/matches/${match.id}/report`);
      setReport({ match, text: body.report, metadata: body.metadata });
    } catch (error) {
      toast.push(error.message, "error");
      setReport(null);
    } finally {
      setReportLoading(false);
    }
  };

  const heading = (
    <SectionHeading
      eyebrow="Proof"
      title="Verify what was found"
      description="Every finding shows who posted it, where it lives, and exactly why it matched. You make the final call."
      action={
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="amber" icon="clock">{counts.pending} pending</Badge>
          <Badge tone="alert" icon="flag">{counts.verified} verified</Badge>
          <Button size="sm" variant="secondary" icon="radar" onClick={load}>
            Refresh
          </Button>
          {counts.all ? (
            <Button
              size="sm"
              variant="ghost"
              icon="trash"
              onClick={() => setClearOpen(true)}
              title="Remove every finding and start with an empty list"
            >
              Clear findings
            </Button>
          ) : null}
        </div>
      }
    />
  );

  return (
    <div className="space-y-6">
      {embedded ? null : heading}
      <Modal
        open={clearOpen}
        onClose={() => (clearBusy ? null : setClearOpen(false))}
        title="Clear the findings list?"
        description={`${counts.all} finding${counts.all === 1 ? "" : "s"} will be removed, together with the screenshots and image copies saved as proof. Your photos, the site list and the images you dismissed stay as they are.`}
        footer={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button variant="ghost" onClick={() => setClearOpen(false)} disabled={clearBusy}>
              Cancel
            </Button>
            {counts.verified ? (
              <Button
                variant="secondary"
                icon="flag"
                disabled={clearBusy}
                onClick={() => clearFindings(true)}
              >
                Keep {counts.verified} verified leak{counts.verified === 1 ? "" : "s"}
              </Button>
            ) : null}
            <Button variant="danger" icon="trash" disabled={clearBusy} onClick={() => clearFindings(false)}>
              Clear {counts.all} finding{counts.all === 1 ? "" : "s"}
            </Button>
            {clearBusy ? <Spinner className="size-4 text-brand" /> : null}
          </div>
        }
      />

      {coverageNotice ? (
        <div className="flex flex-col gap-2 rounded-xl border border-amber/40 bg-amber-soft/60 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex items-start gap-2 text-[13px] leading-snug text-ink-soft">
            <Icon name="lock" className="mt-0.5 size-4 shrink-0 text-amber" />
            <span>{coverageNotice}</span>
          </p>
          <Button
            size="sm"
            variant="secondary"
            icon="link"
            onClick={() => {
              window.location.hash = "#watchlist";
            }}
          >
            Check a public link
          </Button>
        </div>
      ) : null}

      <div className="flex flex-wrap gap-1.5 rounded-xl border border-line bg-white p-1.5">
        {FILTERS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setFilter(tab.id)}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors ${
              filter === tab.id ? "bg-brand text-paper" : "text-ink-soft hover:bg-paper-deep"
            }`}
          >
            {tab.label}
            <span className={`text-[11px] ${filter === tab.id ? "text-paper/70" : "text-ink-faint"}`}>
              {counts[tab.id]}
            </span>
          </button>
        ))}
      </div>

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-ink-soft">
          <Spinner /> Loading findings…
        </div>
      ) : visible.length === 0 ? (
        <EmptyState
          icon={filter === "verified" ? "flag" : "shield"}
          title={
            filter === "pending"
              ? "Nothing waiting for review"
              : filter === "verified"
                ? "No verified leaks yet"
                : filter === "false_positive"
                  ? "No dismissed findings"
                  : "No findings yet"
          }
          description={
            filter === "pending"
              ? "When a scan finds a matching photo, it will appear here for you to check."
              : "Run a scan from the Scan tab to look for your child's photos on the watchlist."
          }
        />
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-white px-3 py-2">
            <label className="inline-flex cursor-pointer items-center gap-2 text-[13px] font-medium text-ink-soft">
              <input
                type="checkbox"
                className="size-4 accent-[#0f6b5f]"
                checked={visible.length > 0 && selected.length === visible.length}
                onChange={toggleAll}
              />
              Select all {visible.length} shown
            </label>
            {selected.length ? (
              <div className="ml-auto flex flex-wrap items-center gap-1.5">
                <span className="text-[12px] font-semibold text-ink">{selected.length} selected</span>
                <Button size="sm" variant="secondary" icon="flag" disabled={bulkBusy} onClick={() => bulkReview("verified")}>
                  Verified leak
                </Button>
                <Button size="sm" variant="secondary" icon="check" disabled={bulkBusy} onClick={() => bulkReview("false_positive")}>
                  False positive
                </Button>
                <Button size="sm" variant="ghost" icon="clock" disabled={bulkBusy} onClick={() => bulkReview("pending")}>
                  Back to pending
                </Button>
                <Button size="sm" variant="good" icon="download" disabled={bulkBusy} onClick={bulkExport}>
                  Export bundles (.zip)
                </Button>
                <Button size="sm" variant="ghost" icon="x" disabled={bulkBusy} onClick={() => setSelected([])}>
                  Clear
                </Button>
                {bulkBusy ? <Spinner className="size-4 text-brand" /> : null}
              </div>
            ) : null}
          </div>
          {visible.map((match) => (
            <MatchCard
              key={match.id}
              match={match}
              busy={busyId === match.id}
              highlighted={highlightId === match.id}
              selected={selected.includes(match.id)}
              onToggle={toggleSelected}
              onReview={review}
              onScreenshot={setScreenshot}
              onReport={openReport}
              onLightbox={setLightbox}
            />
          ))}
        </div>
      )}

      <Modal
        open={Boolean(lightbox)}
        onClose={() => setLightbox(null)}
        title={lightbox?.title || "Image"}
        description={lightbox?.subtitle}
        size="xl"
      >
        {lightbox ? (
          <div className="space-y-2">
            <img
              src={lightbox.url}
              alt={lightbox.title}
              className="max-h-[72vh] w-full rounded-xl border border-line bg-paper-deep object-contain"
            />
            <a
              href={lightbox.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs font-semibold text-brand hover:underline"
            >
              Open in a new tab <Icon name="external" className="size-3" />
            </a>
          </div>
        ) : null}
      </Modal>

      <Modal
        open={Boolean(screenshot)}
        onClose={() => setScreenshot(null)}
        title="Full-page screenshot proof"
        description={
          screenshot
            ? `${screenshot.page_title || hostOf(screenshot.page_url)} · captured ${formatDateTime(screenshot.discovered_at)}`
            : ""
        }
        size="xl"
        footer={
          screenshot ? (
            <a
              href={evidenceUrl(screenshot.id, "screenshot")}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs font-semibold text-brand hover:underline"
            >
              Open the original screenshot file <Icon name="external" className="size-3" />
            </a>
          ) : null
        }
      >
        {screenshot ? (
          <img
            src={evidenceUrl(screenshot.id, "screenshot")}
            alt="Full page screenshot evidence"
            className="max-h-[70vh] w-full rounded-xl border border-line bg-paper-deep object-contain"
          />
        ) : null}
      </Modal>

      <Modal
        open={Boolean(report)}
        onClose={() => setReport(null)}
        title="Evidence report"
        description="Plain-text version of this finding, safe to attach to a platform or legal complaint."
        size="lg"
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-ink-faint">
              {report?.metadata ? `Case ${report.metadata.case_id}` : ""}
            </span>
            <Button
              size="sm"
              variant="secondary"
              icon="copy"
              disabled={!report?.text}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(report?.text || "");
                  toast.push("Report copied to the clipboard.", "success");
                } catch {
                  toast.push("Could not access the clipboard.", "error");
                }
              }}
            >
              Copy report
            </Button>
          </div>
        }
      >
        {reportLoading ? (
          <div className="flex items-center gap-2 text-sm text-ink-soft">
            <Spinner /> Building report…
          </div>
        ) : (
          <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded-xl border border-line bg-white p-4 font-mono text-[12px] leading-relaxed text-ink">
            {report?.text}
          </pre>
        )}
      </Modal>
    </div>
  );
}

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

const DISCOVERY_LABEL = {
  expand: "site expansion",
  keywords: "word search",
  // Rows written before the app stopped doing reverse-image search keep their
  // provenance, in plain words instead of a provider name.
  lens: "an image search an older version ran",
  yandex: "an image search an older version ran",
};

/* A score alone is not a decision: the tier says how much to trust it, and the
   runner-up margin says whether the winner actually won. */
const TIER_META = {
  high_review: { tone: "alert", label: "Strong lead", note: "clear winner — review first" },
  borderline: { tone: "amber", label: "Borderline", note: "compare the two photos" },
  visual_lead: { tone: "brand", label: "Visual lead", note: "composition only, experimental" },
};

const CAPTURE_LABEL = {
  public: "public page",
  plugin: "public plugin",
  embed: "public embed",
  mobile: "mobile view",
  json: "public JSON",
  manual: "pasted image link",
};

function MatchCard({ match, busy, highlighted, selected, onToggle, onReview, onScreenshot, onReport, onLightbox }) {
  const meta = typeMeta(match.match_type);
  const status = STATUS_META[match.status] || STATUS_META.pending;
  const verified = match.status === "verified";
  const dismissed = match.status === "false_positive";

  return (
    <Card
      id={`match-${match.id}`}
      className={`overflow-hidden transition-shadow ${
        verified ? "border-alert/45 bg-alert-soft/25 ring-1 ring-alert/20" : ""
      } ${dismissed ? "opacity-75" : ""} ${highlighted ? "ring-2 ring-brand/40" : ""}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line-soft px-4 py-3">
        <input
          type="checkbox"
          className="mt-1 size-4 shrink-0 accent-[#0f6b5f]"
          checked={selected}
          onChange={() => onToggle(match.id)}
          aria-label={`Select finding ${match.id}`}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={meta.tone} icon={meta.icon}>{meta.label}</Badge>
            <Badge tone={status.tone}>{status.label}</Badge>
            {match.platform ? (
              <Badge tone="neutral" icon="globe">
                {PLATFORM_LABEL[match.platform] || match.platform}
              </Badge>
            ) : null}
            {match.capture_tier ? (
              <span className="text-[11px] text-ink-faint">via {CAPTURE_LABEL[match.capture_tier] || match.capture_tier}</span>
            ) : null}
            {match.discovered_via ? (
              <Badge tone="brand" icon="search">
                found by {DISCOVERY_LABEL[match.discovered_via] || match.discovered_via}
              </Badge>
            ) : null}
            <span className="text-[11px] text-ink-faint">#{match.id}</span>
          </div>
          <p className="mt-1.5 flex flex-wrap items-baseline gap-x-2 text-[15px] font-semibold text-ink">
            <Icon name="user" className="size-3.5 self-center text-ink-faint" />
            {match.account_name || hostOf(match.page_url) || "Unknown account"}
            <span className="text-xs font-normal text-ink-faint">on {match.domain || hostOf(match.page_url)}</span>
          </p>
          <p className="mt-0.5 text-xs text-ink-faint">
            {match.page_title ? <span className="text-ink-soft">{match.page_title} · </span> : null}
            found {formatDateTime(match.discovered_at)}
            {match.watchlist_label ? ` · via “${match.watchlist_label}”` : ""}
          </p>
        </div>
        <div className="w-44 shrink-0">
          {(() => {
            const tier = TIER_META[match.review_tier];
            const score = match.best_score != null ? Number(match.best_score) : null;
            const margin = match.margin != null ? Number(match.margin) : null;
            const gated = match.faces_detected != null && match.faces_scored != null
              ? Number(match.faces_detected) - Number(match.faces_scored)
              : 0;
            return (
              <>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
                    How sure
                  </span>
                  <span
                    className={`font-mono text-sm font-semibold ${
                      tier?.tone === "alert" ? "text-alert" : tier?.tone === "amber" ? "text-amber" : "text-ink"
                    }`}
                  >
                    {tier ? tier.label : Number(match.confidence).toFixed(1) + "%"}
                  </span>
                </div>
                {score != null ? (
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-paper-deep">
                    <div
                      className={`h-full rounded-full ${
                        tier?.tone === "alert" ? "bg-alert" : tier?.tone === "amber" ? "bg-amber" : "bg-brand"
                      }`}
                      style={{ width: `${Math.min(100, Math.max(0, score * 100))}%` }}
                    />
                  </div>
                ) : null}
                <p className="mt-1 text-right text-[10px] text-ink-faint">
                  {score != null ? `score ${(score * 100).toFixed(1)}%` : `score ${Number(match.confidence).toFixed(1)}%`}
                  {margin != null ? ` · runner-up ${(Math.max(0, score - margin) * 100).toFixed(1)}%` : ""}
                </p>
                <p className="text-right text-[10px] text-ink-faint">
                  pHash Δ{match.phash_distance}
                  {match.face_similarity != null ? ` · face ${(match.face_similarity * 100).toFixed(1)}%` : ""}
                  {match.visual_similarity != null ? ` · visual ${(match.visual_similarity * 100).toFixed(1)}%` : ""}
                </p>
                {margin != null && margin < 0.05 ? (
                  <p className="mt-1 text-right text-[10px] font-semibold text-amber">
                    two vault photos score almost the same
                  </p>
                ) : null}
                {gated > 0 ? (
                  <p className="text-right text-[10px] text-ink-faint">
                    {gated} face{gated === 1 ? "" : "s"} too small or unclear to judge
                  </p>
                ) : null}
              </>
            );
          })()}
        </div>
      </div>

      <div className="grid gap-3 px-4 py-3 sm:grid-cols-2">
        <figure>
          <button
            type="button"
            onClick={() =>
              onLightbox({
                url: vaultImageUrl(match.vault_photo_id, "full"),
                title: "Your vault photo",
                subtitle: match.reference?.filename,
              })
            }
            className="block w-full overflow-hidden rounded-xl border border-line bg-paper-deep"
          >
            <img
              src={evidenceUrl(match.id, "reference")}
              alt="Reference vault photo"
              loading="lazy"
              className="h-56 w-full object-contain"
            />
          </button>
          <figcaption className="mt-1 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-faint">
            <Icon name="lock" className="size-3" /> Your child (vault)
          </figcaption>
        </figure>
        <figure>
          {match.has_image ? (
            <button
              type="button"
              onClick={() =>
                onLightbox({
                  url: evidenceUrl(match.id, "matched"),
                  title: "Found image copy",
                  subtitle: match.image_url,
                })
              }
              className="block w-full overflow-hidden rounded-xl border border-alert/30 bg-paper-deep"
            >
              <img
                src={evidenceUrl(match.id, "matched")}
                alt="Matched image found online"
                loading="lazy"
                className="h-56 w-full object-contain"
              />
            </button>
          ) : (
            <div className="flex h-56 items-center justify-center rounded-xl border border-dashed border-line text-xs text-ink-faint">
              Image copy unavailable
            </div>
          )}
          <figcaption className="mt-1 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-[0.1em] text-alert/80">
            <Icon name="globe" className="size-3" /> Found online
          </figcaption>
        </figure>
      </div>

      <div className="space-y-2 px-4 pb-3">
        <div className="rounded-xl border border-line-soft bg-paper px-3 py-2">
          <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-faint">Why it matched</p>
          <p className="mt-0.5 text-sm leading-snug text-ink">{match.reason}</p>
        </div>
        <dl className="grid gap-1 text-xs sm:grid-cols-2">
          <div className="flex min-w-0 gap-1.5">
            <dt className="shrink-0 font-semibold text-ink-faint">Page:</dt>
            <dd className="min-w-0">
              <a
                href={match.page_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex max-w-full items-center gap-1 truncate text-brand hover:underline"
                title={match.page_url}
              >
                <span className="truncate">{truncateMiddle(match.page_url, 72)}</span>
                <Icon name="external" className="size-3 shrink-0" />
              </a>
            </dd>
          </div>
          <div className="flex min-w-0 gap-1.5">
            <dt className="shrink-0 font-semibold text-ink-faint">Image:</dt>
            <dd className="min-w-0">
              <a
                href={match.image_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex max-w-full items-center gap-1 truncate text-brand hover:underline"
                title={match.image_url}
              >
                <span className="truncate">{truncateMiddle(match.image_url, 72)}</span>
                <Icon name="external" className="size-3 shrink-0" />
              </a>
            </dd>
          </div>
        </dl>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-line-soft bg-white/70 px-4 py-3">
        <Button
          size="sm"
          variant={verified ? "danger" : "secondary"}
          icon="flag"
          disabled={busy}
          onClick={() => onReview(match, "verified")}
        >
          {verified ? "Verified leak" : "Mark verified leak"}
        </Button>
        <Button
          size="sm"
          variant="secondary"
          icon="check"
          disabled={busy}
          onClick={() => onReview(match, "false_positive")}
        >
          False positive
        </Button>
        <Button size="sm" variant="ghost" icon="clock" disabled={busy || match.status === "pending"} onClick={() => onReview(match, "pending")}>
          Back to pending
        </Button>
        <span className="mx-1 hidden h-5 w-px bg-line sm:block" />
        <Button size="sm" variant="ghost" icon="eye" onClick={() => onScreenshot(match)} disabled={!match.has_screenshot}>
          Screenshot proof
        </Button>
        {match.has_snapshot ? (
          <a
            href={evidenceUrl(match.id, "snapshot")}
            download
            title="Download the page as one HTML file with its images inside — still readable if the page is taken down"
            className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-semibold text-ink-soft transition-colors hover:bg-surface-raised hover:text-ink"
          >
            <Icon name="file" className="size-3.5" /> Saved page
          </a>
        ) : null}
        <Button size="sm" variant="ghost" icon="file" onClick={() => onReport(match)}>
          Report
        </Button>
        <Button
          size="sm"
          variant={verified ? "good" : "subtle"}
          icon="download"
          className="ml-auto"
          disabled={!verified}
          title={verified ? "Download screenshot, image, metadata and report as a .zip" : "Verify the finding first"}
          onClick={() => {
            window.location.href = evidenceUrl(match.id, "bundle");
          }}
        >
          Export evidence bundle (.zip)
        </Button>
        {busy ? <Spinner className="size-4 text-brand" /> : null}
      </div>
    </Card>
  );
}
