import { useCallback, useEffect, useState } from "react";
import { api, relativeTime } from "../api";
import { Badge, Card, Icon } from "./ui";

const STATUS_META = {
  ok: { tone: "good", label: "Returning images" },
  blocked: { tone: "amber", label: "Login wall" },
  warning: { tone: "alert", label: "No images lately" },
};

const PLATFORM_LABEL = {
  facebook: "Facebook",
  instagram: "Instagram",
  tiktok: "TikTok",
  twitter: "X",
  reddit: "Reddit",
  pinterest: "Pinterest",
  youtube: "YouTube",
  web: "Other websites",
};

export default function SourceHealth({ refreshKey = 0 }) {
  const [sources, setSources] = useState([]);

  const load = useCallback(async () => {
    try {
      const body = await api.get("/api/sources");
      setSources(body.sources || []);
    } catch {
      setSources([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  if (!sources.length) return null;
  const troubled = sources.filter(
    (source) => !["complete", "ok", "browser_assisted"].includes(source.status)
  );

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="activities" className="size-4 text-brand" /> Source health
          </h3>
          <p className="mt-1 max-w-xl text-sm text-ink-soft">
            What each site actually gave back on this computer. Scan order adapts to these results, so a
            renamed page layout moves to the next working entry point automatically.
          </p>
        </div>
        <Badge tone={troubled.length ? "amber" : "good"}>
          {troubled.length ? `${troubled.length} needs a hand` : "All sources working"}
        </Badge>
      </div>

      <ul className="mt-3 space-y-2">
        {sources.map((source) => {
          const meta = STATUS_META[source.status] || STATUS_META.ok;
          return (
            <li
              key={source.platform}
              className="rounded-xl border border-line-soft bg-surface-raised/60 px-3 py-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-semibold text-ink">
                  {PLATFORM_LABEL[source.platform] || source.platform}
                </span>
                <Badge tone={meta.tone}>{meta.label}</Badge>
              </div>
              <p className="mt-1 text-[11px] text-ink-faint">
                {source.entries_scanned} page(s) scanned · {source.images_checked} image(s) checked ·{" "}
                last {relativeTime(source.last_scan_at)}
              </p>
              {source.hint ? (
                <p className="mt-1 text-xs leading-snug text-ink-soft">{source.hint}</p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
