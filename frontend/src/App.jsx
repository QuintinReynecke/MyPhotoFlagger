import { useCallback, useEffect, useState } from "react";
import { api, relativeTime } from "./api";
import BrowserBanner from "./components/BrowserBanner";
import DiscoverPanel from "./components/DiscoverPanel";
import LocalCapture from "./components/LocalCapture";
import MatchReviewTable from "./components/MatchReviewTable";
import QuickScan from "./components/QuickScan";
import ScanRunner from "./components/ScanRunner";
import SitesManager from "./components/SitesManager";
import VaultManager from "./components/VaultManager";
import WatchlistManager from "./components/WatchlistManager";
import { Badge, Icon, ToastProvider, useToast } from "./components/ui";

const HOME = {
  id: "home",
  label: "Scan a photo",
  icon: "search",
  hint: "Add a photo, press go",
};

const SECTIONS = [
  HOME,
  {
    id: "more",
    label: "More options",
    icon: "folder",
    hint: "Sites, self-test, history",
  },
];

/* The optional tools. Reachable, but never in the parent's way. */
const EXTRAS = [
  { id: "settings", label: "Sites & settings", icon: "settings" },
  { id: "watchlist", label: "Saved sites", icon: "globe" },
  { id: "vault", label: "Saved photos", icon: "image" },
  { id: "scan", label: "Watchlist scan", icon: "radar" },
  { id: "find", label: "Find online", icon: "search" },
  { id: "capture", label: "My browser & auto-watch", icon: "lock" },
  { id: "matches", label: "All findings", icon: "flag" },
];

function Brand() {
  return (
    <div className="flex items-center gap-2.5">
      <span className="inline-flex size-10 items-center justify-center rounded-xl bg-brand text-paper shadow-[inset_0_1px_0_rgba(255,255,255,0.2)]">
        <Icon name="shield" className="size-5" filled />
      </span>
      <div className="leading-none">
        <p className="font-display text-[21px] tracking-tight text-ink">
          KidGuard
        </p>
        <p className="mt-1 text-[10px] font-semibold uppercase tracking-[0.22em] text-brand">
          Local
        </p>
      </div>
    </div>
  );
}

function NavButton({ section, active, count, onClick }) {
  return (
    <button
      type="button"
      onClick={() => onClick(section.id)}
      aria-current={active ? "page" : undefined}
      className={`group flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors ${
        active
          ? "border-brand/25 bg-brand-soft text-brand-ink"
          : "border-transparent text-ink-soft hover:border-line hover:bg-white"
      }`}
    >
      <Icon
        name={section.icon}
        className={`size-4 shrink-0 ${active ? "text-brand" : "text-ink-faint group-hover:text-ink-soft"}`}
      />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold">{section.label}</span>
        <span className="block truncate text-[11px] text-ink-faint">
          {section.hint}
        </span>
      </span>
      {count ? (
        <span
          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
            active ? "bg-white text-brand-ink" : "bg-paper-deep text-ink-soft"
          }`}
        >
          {count}
        </span>
      ) : null}
    </button>
  );
}

const EXTRA_IDS = EXTRAS.map((item) => item.id);

function sectionFromHash() {
  const value = window.location.hash.replace("#", "");
  if (value === "more" || EXTRA_IDS.includes(value)) return value;
  return "home";
}

function MoreOptions({
  section,
  navigate,
  health,
  onScanFinished,
  onMatchFound,
  refreshStats,
}) {
  const active = EXTRA_IDS.includes(section) ? section : "settings";
  return (
    <div className="space-y-5">
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">
          Optional
        </p>
        <h1 className="mt-1 font-display text-3xl tracking-tight text-ink">
          More options
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-soft">
          You do not need any of this to scan a photo. Choose which sites are
          checked, add ones you found, save a profile link, run the self-test,
          and read the full history.
        </p>
      </div>

      <div className="scrollbar-thin flex gap-1.5 overflow-x-auto pb-1">
        {EXTRAS.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => navigate(item.id)}
            className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] font-semibold transition-colors ${
              active === item.id
                ? "border-brand bg-brand text-paper"
                : "border-line bg-white text-ink-soft hover:border-brand/30"
            }`}
          >
            <Icon name={item.icon} className="size-3.5" />
            {item.label}
          </button>
        ))}
      </div>

      {active === "settings" ? (
        <SitesManager />
      ) : active === "watchlist" ? (
        <WatchlistManager onScanQueued={() => navigate("scan")} />
      ) : active === "vault" ? (
        <VaultManager onChanged={refreshStats} />
      ) : active === "scan" ? (
        <ScanRunner
          health={health}
          onScanQueued={() => navigate("scan")}
          onScanFinished={onScanFinished}
          onMatchFound={() => navigate("matches")}
          onOpenCapture={() => navigate("capture")}
        />
      ) : active === "find" ? (
        <DiscoverPanel onNavigate={navigate} onMatchFound={refreshStats} />
      ) : active === "capture" ? (
        <LocalCapture
          onFound={refreshStats}
          onQueued={() => navigate("watchlist")}
        />
      ) : (
        <MatchReviewTable onChanged={refreshStats} />
      )}
    </div>
  );
}

function Dashboard() {
  const toast = useToast();
  const [section, setSection] = useState(sectionFromHash);
  const [stats, setStats] = useState(null);
  const [health, setHealth] = useState(null);

  useEffect(() => {
    const onHashChange = () => setSection(sectionFromHash());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const navigate = useCallback((next) => {
    setSection(next);
    if (window.location.hash !== `#${next}`)
      window.history.replaceState(null, "", `#${next}`);
  }, []);

  const refreshStats = useCallback(async () => {
    try {
      const body = await api.get("/api/stats");
      setStats(body);
    } catch {
      /* the server may still be starting */
    }
  }, []);

  useEffect(() => {
    refreshStats();
    const interval = window.setInterval(refreshStats, 6000);
    return () => window.clearInterval(interval);
  }, [refreshStats]);

  const refreshHealth = useCallback(
    () =>
      api
        .get("/api/health")
        .then(setHealth)
        .catch(() => setHealth(null)),
    [],
  );

  useEffect(() => {
    refreshHealth();
    const interval = window.setInterval(refreshHealth, 20000);
    return () => window.clearInterval(interval);
  }, [refreshHealth]);

  const handleScanFinished = useCallback(
    (status) => {
      refreshStats();
      if (status.matches_found > 0) {
        navigate("matches");
        toast.push(
          `Scan finished: ${status.matches_found} possible match${status.matches_found > 1 ? "es" : ""} waiting for your review.`,
          "error",
        );
      } else if (status.state === "error") {
        toast.push(status.message || "The scan could not finish.", "error");
      } else {
        toast.push(
          status.message || "Scan finished — nothing matched this time.",
          "success",
        );
      }
    },
    [navigate, refreshStats, toast],
  );

  const counts = {
    home: stats?.pending_matches || 0,
  };
  const faceReady = health?.engine?.face?.available;

  return (
    <div className="min-h-screen lg:flex">
      <aside className="sticky top-0 hidden h-screen w-[264px] shrink-0 flex-col gap-6 border-r border-line bg-white/55 px-5 py-6 backdrop-blur lg:flex">
        <Brand />
        <nav className="space-y-1.5" aria-label="Sections">
          {SECTIONS.map((item) => (
            <NavButton
              key={item.id}
              section={item}
              active={section === item.id}
              count={counts[item.id]}
              onClick={navigate}
            />
          ))}
        </nav>

        <div className="mt-auto space-y-3">
          <div className="rounded-xl border border-brand/20 bg-brand-soft/70 p-3">
            <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-brand-ink">
              <Icon name="lock" className="size-3.5" /> 100% local storage
            </p>
            <p className="mt-1 text-[11px] leading-snug text-brand-ink/80">
              Photos never leave your device. No account, no cloud, no fees.
            </p>
          </div>
          <div className="text-[11px] leading-relaxed text-ink-faint">
            <p className="flex items-center gap-1.5">
              <span
                className={`size-1.5 rounded-full ${faceReady ? "bg-good" : "bg-amber"}`}
              />
              {faceReady
                ? `Face engine ready · ${health?.engine?.face?.model}`
                : "Hash matching only"}
            </p>
            <p className="mt-1">
              {health?.version
                ? `Version ${health.version}`
                : "Connecting to the local server…"}
            </p>
            {stats?.last_scan ? (
              <p className="mt-1">
                Last scan {relativeTime(stats.last_scan.started_at)}
              </p>
            ) : null}
          </div>
        </div>
      </aside>

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-30 border-b border-line bg-paper/90 px-4 py-3 backdrop-blur lg:hidden">
          <div className="flex items-center justify-between">
            <Brand />
            <Badge tone="brand" icon="lock">
              Local only
            </Badge>
          </div>
          <nav
            className="scrollbar-thin mt-3 flex gap-1.5 overflow-x-auto pb-0.5"
            aria-label="Sections"
          >
            {SECTIONS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => navigate(item.id)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] font-semibold transition-colors ${
                  section === item.id
                    ? "border-brand bg-brand text-paper"
                    : "border-line bg-white text-ink-soft"
                }`}
              >
                <Icon name={item.icon} className="size-3.5" />
                {item.label}
                {counts[item.id] ? (
                  <span
                    className={
                      section === item.id ? "text-paper/75" : "text-ink-faint"
                    }
                  >
                    {counts[item.id]}
                  </span>
                ) : null}
              </button>
            ))}
          </nav>
        </header>

        <main className="mx-auto w-full max-w-6xl px-4 py-7 sm:px-6 lg:px-10 lg:py-10">
          <BrowserBanner health={health} onInstalled={refreshHealth} />
          {section === "home" ? (
            <QuickScan
              onMatchFound={refreshStats}
              onOpenSavedSites={() => navigate("watchlist")}
            />
          ) : (
            <MoreOptions
              section={section}
              navigate={navigate}
              health={health}
              onScanFinished={handleScanFinished}
              onMatchFound={() => navigate("matches")}
              refreshStats={refreshStats}
            />
          )}

          <footer className="mt-12 border-t border-line pt-5 text-[11px] leading-relaxed text-ink-faint">
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="font-semibold text-ink-soft">
                KidGuard Local · Phase 1
              </span>
              <span>
                Detection and evidence logging only — no automatic reporting.
              </span>
            </p>
            <p className="mt-2">
              Saved sites, the engine self-test and the full history live under{" "}
              <button
                type="button"
                onClick={() => navigate("watchlist")}
                className="font-semibold text-brand underline decoration-brand/30 underline-offset-2 hover:decoration-brand"
              >
                More options
              </button>
              .
            </p>
            <p className="mt-1">
              {health?.data_dir ? (
                <>
                  Everything is stored in{" "}
                  <span className="font-mono text-ink-soft">
                    {health.data_dir}
                  </span>
                  . You can copy that folder to back up your vault and evidence.
                </>
              ) : (
                "Everything stays on this computer."
              )}
            </p>
          </footer>
        </main>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <Dashboard />
    </ToastProvider>
  );
}
