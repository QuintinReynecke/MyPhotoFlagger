import { useState } from "react";
import { Icon } from "./ui";

/* Every page the scan opened, with a tick, so nobody has to take "we looked
   everywhere" on faith — plus one chip per social site saying what happened
   there. */
const LOOK = {
  queued: { icon: "clock", tone: "text-ink-faint", label: "waiting" },
  complete: { icon: "check", tone: "text-good", label: "checked" },
  ok: { icon: "check", tone: "text-good", label: "checked" },
  partial: { icon: "check", tone: "text-amber", label: "partly readable" },
  browser_assisted: { icon: "check", tone: "text-brand", label: "read in your browser" },
  empty: { icon: "check", tone: "text-ink-faint", label: "no photos on it" },
  blocked_auth: { icon: "lock", tone: "text-amber", label: "login wall" },
  blocked_robots: { icon: "shield", tone: "text-amber", label: "robots.txt said stop" },
  login_wall: { icon: "lock", tone: "text-amber", label: "login wall" },
  error: { icon: "alert", tone: "text-alert", label: "could not be opened" },
  stopped: { icon: "stop", tone: "text-ink-faint", label: "stopped" },
};

const PLATFORM_LOOK = {
  checked: {
    icon: "check",
    tone: "border-good/40 bg-good/5 text-good",
    word: "checked",
  },
  waiting: {
    icon: "clock",
    tone: "border-line bg-paper-deep text-ink-faint",
    word: "waiting",
  },
  blocked: {
    icon: "lock",
    tone: "border-amber/40 bg-amber-soft text-amber",
    word: "blocked",
  },
  failed: {
    icon: "alert",
    tone: "border-alert/30 bg-alert-soft text-alert",
    word: "failed",
  },
  saved: {
    icon: "clock",
    tone: "border-line bg-paper-deep text-ink-faint",
    word: "saved, not reached",
  },
  missing: {
    icon: "x",
    tone: "border-line bg-white text-ink-faint",
    word: "not checked",
  },
};

function hostOf(url) {
  try {
    return new URL(url).host.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function Row({ source }) {
  const look = LOOK[source.status] || LOOK.ok;
  const photos = source.images || 0;
  const findings = source.matches || 0;
  const social = source.platform && source.platform !== "web";
  return (
    <li className="flex items-start gap-2.5 px-3 py-2">
      <Icon
        name={look.icon}
        className={`mt-0.5 size-4 shrink-0 ${look.tone}`}
      />
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-1.5 text-[13px] font-semibold text-ink">
          {social ? (
            <span className="shrink-0 rounded bg-brand-soft px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-brand-ink">
              {source.platform_name || source.platform}
            </span>
          ) : null}
          <span className="truncate" title={source.label}>
            {source.label || hostOf(source.url)}
          </span>
        </p>
        <a
          href={source.url}
          target="_blank"
          rel="noreferrer noopener"
          title={source.url}
          className="block truncate text-[11px] text-ink-faint hover:text-brand-ink hover:underline"
        >
          {hostOf(source.url)}
        </a>
        {["blocked_auth", "login_wall", "partial", "error"].includes(source.status) ? (
          <p className="mt-0.5 text-[11px] text-amber">{look.label}</p>
        ) : null}
      </div>
      <div className="shrink-0 text-right text-[11px] text-ink-faint">
        <p className={look.tone}>{look.label}</p>
        <p>
          {photos} photo{photos === 1 ? "" : "s"}
        </p>
        {findings ? (
          <p className="font-semibold text-brand-ink">
            {findings} finding{findings === 1 ? "" : "s"}
          </p>
        ) : null}
      </div>
    </li>
  );
}

function PlatformChip({ platform }) {
  const look = PLATFORM_LOOK[platform.state] || PLATFORM_LOOK.missing;
  const detail =
    platform.state === "checked"
      ? `${platform.images} photo${platform.images === 1 ? "" : "s"} on ${platform.sources} page${
          platform.sources === 1 ? "" : "s"
        }${platform.matches ? ` · ${platform.matches} finding${platform.matches === 1 ? "" : "s"}` : ""}`
      : platform.hint || look.word;
  return (
    <span
      title={detail}
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${look.tone}`}
    >
      <Icon name={look.icon} className="size-3" />
      {platform.name}
      {platform.state === "checked" && platform.matches ? (
        <span className="rounded-full bg-white/70 px-1 text-[10px] font-bold">
          {platform.matches}
        </span>
      ) : null}
    </span>
  );
}

export default function SourceChecklist({
  sources = [],
  platforms = [],
  running = false,
  onOpenSavedSites,
}) {
  const [open, setOpen] = useState(false);
  const social = platforms.filter((platform) => platform.key !== "web");
  const missing = social.filter((platform) => platform.state === "missing");
  const blocked = social.filter((platform) => platform.state === "blocked");
  const ticked = sources.filter((source) => source.status !== "queued").length;
  const findings = sources.reduce(
    (total, source) => total + (source.matches || 0),
    0,
  );
  const unopened = sources.filter(
    (source) => ["blocked_auth", "login_wall", "error"].includes(source.status),
  ).length;

  if (!sources.length && !platforms.length) return null;

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-white">
      <div className="space-y-2 px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-faint">
            <Icon name="globe" className="size-3.5" />
            Where we looked
          </span>
          {platforms.map((platform) => (
            <PlatformChip key={platform.key} platform={platform} />
          ))}
        </div>

        {missing.length ? (
          <div className="flex flex-wrap items-center gap-2 rounded-lg bg-paper-deep/60 px-2 py-1.5">
            <p className="text-[11px] leading-snug text-ink-soft">
              {missing.length === social.length ? (
                <>
                  <span className="font-semibold text-ink">
                    No social site was checked.
                  </span>{" "}
                  They only show public photos of a page you name, so KidGuard
                  needs the profile link.
                </>
              ) : (
                <>
                  <span className="font-semibold text-ink">
                    {missing.map((platform) => platform.name).join(", ")}
                  </span>{" "}
                  {missing.length === 1 ? "was" : "were"} not checked — no
                  profile there was in this scan.
                </>
              )}
            </p>
            {onOpenSavedSites ? (
              <button
                type="button"
                onClick={onOpenSavedSites}
                className="shrink-0 rounded-md border border-brand/30 bg-white px-2 py-0.5 text-[11px] font-semibold text-brand-ink hover:bg-brand-soft"
              >
                Add a profile link
              </button>
            ) : null}
          </div>
        ) : null}

        {blocked.length ? (
          <p className="text-[11px] leading-snug text-ink-soft">
            <span className="font-semibold text-amber">
              {blocked.map((platform) => platform.name).join(", ")}
            </span>{" "}
            showed a login wall — the public view gave us nothing. Turn on “Use
            my own browser session” to scan with your own login.
          </p>
        ) : null}
      </div>

      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 border-t border-line-soft px-3 py-2 text-left hover:bg-paper-deep/40"
      >
        <Icon name="check" className="size-4 shrink-0 text-good" />
        <span className="min-w-0 flex-1 truncate text-xs font-semibold text-ink">
          {ticked} of {sources.length} pages checked
          {findings ? ` · ${findings} finding${findings === 1 ? "" : "s"}` : ""}
          {unopened ? ` · ${unopened} blocked` : ""}
          {running ? " so far" : ""}
        </span>
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold text-ink-soft">
          {open ? "Hide the pages" : "Show the pages"}
          <Icon
            name="chevron"
            className={`size-3.5 transition-transform ${open ? "rotate-180" : ""}`}
          />
        </span>
      </button>
      {open ? (
        <ul className="max-h-72 divide-y divide-line-soft overflow-y-auto border-t border-line-soft">
          {sources.map((source, index) => (
            <Row key={`${source.url}-${index}`} source={source} />
          ))}
        </ul>
      ) : null}
    </div>
  );
}
