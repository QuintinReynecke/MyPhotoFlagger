import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { Badge, Button, Card, Icon, Spinner, useToast } from "./ui";

const ENGINES = {
  insightface: {
    label: "InsightFace buffalo",
    vector: "512 numbers per face",
    license: "Model weights: non-commercial use only",
    summary:
      "The default. Strongest on hard angles and low light, but the downloadable buffalo weights are licensed for non-commercial use.",
  },
  opencv: {
    label: "OpenCV YuNet + SFace",
    vector: "128 numbers per face",
    license: "MIT + Apache-2.0, weights included",
    summary:
      "Slightly less accurate on difficult photos, but everything — code and weights — is licensed for any use, including commercial.",
  },
};

// Decimal MB, so the number on the button matches the size quoted in the docs.
export function formatSize(bytes) {
  if (!bytes) return "—";
  const mb = bytes / 1_000_000;
  return mb >= 1000 ? `${(mb / 1000).toFixed(1)} GB` : `${Math.round(mb)} MB`;
}

export default function AccuracyPanel({ onChanged }) {
  const toast = useToast();
  const [state, setState] = useState(null);
  const [busyKey, setBusyKey] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setState(await api.get("/api/models"));
      setError("");
    } catch (loadError) {
      setError(loadError.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const install = async (key) => {
    setBusyKey(key);
    try {
      const result = await api.post(`/api/models/${key}/install`);
      toast(`Installed ${result.pack.name}`, "good");
      if (result.rebuilt && (result.rebuilt.hashes || result.rebuilt.visual)) {
        toast(
          `Re-indexed ${result.rebuilt.visual} vault photo(s) with the new pack`,
          "good",
        );
      }
      await load();
      onChanged?.();
    } catch (installError) {
      toast(installError.message, "alert");
    } finally {
      setBusyKey(null);
    }
  };

  const remove = async (key) => {
    setBusyKey(key);
    try {
      await api.delete(`/api/models/${key}`);
      toast("Pack removed from this computer", "neutral");
      await load();
      onChanged?.();
    } catch (removeError) {
      toast(removeError.message, "alert");
    } finally {
      setBusyKey(null);
    }
  };

  const rebuildFaces = async () => {
    setBusyKey("rebuild");
    try {
      const result = await api.post("/api/vault/faces/rebuild");
      toast(
        `Re-read ${result.photos} photo(s) with ${ENGINES[result.engine].label}: ${result.faces} face(s) found`,
        result.failed.length ? "neutral" : "good",
      );
      if (result.failed.length) {
        toast(`Could not re-read: ${result.failed.join(", ")}`, "alert");
      }
      await load();
      onChanged?.();
    } catch (rebuildError) {
      toast(rebuildError.message, "alert");
    } finally {
      setBusyKey(null);
    }
  };

  const patchSettings = async (patch) => {
    setSaving(true);
    try {
      await api.put("/api/settings", patch);
      await load();
      onChanged?.();
    } catch (saveError) {
      toast(saveError.message, "alert");
    } finally {
      setSaving(false);
    }
  };

  if (!state) {
    return (
      <Card className="p-5">
        <div className="flex items-center gap-2 text-sm text-ink-soft">
          <Spinner className="size-3.5" /> Checking optional accuracy packs…
        </div>
        {error ? <p className="mt-2 text-sm text-alert">{error}</p> : null}
      </Card>
    );
  }

  const staleFaces = Object.entries(state.face_engines_in_use || {}).reduce(
    (total, [engine, count]) => (engine === state.face_engine ? total : total + count),
    0,
  );
  const visual = state.packs.find((pack) => pack.key === "visual-leads");
  const visualInstalled = Boolean(visual?.installed && state.visual_available);

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="cpu" className="size-4 text-brand" /> Accuracy packs
          </h3>
          <p className="mt-1 max-w-xl text-sm text-ink-soft">
            Small optional models that make matching stronger. They download once, are checked against a
            pinned checksum, and then run entirely on this computer — no account, no per-scan cost.
          </p>
        </div>
        <Badge tone="neutral" icon="lock">
          100% local
        </Badge>
      </div>

      <div className="mt-4 space-y-3">
        {state.packs.map((pack) => (
          <div
            key={pack.key}
            className="rounded-xl border border-line-soft bg-surface-raised/60 p-4"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-sm font-semibold text-ink">{pack.name}</p>
                <p className="mt-1 text-xs leading-snug text-ink-soft">{pack.summary}</p>
                <p className="mt-2 text-[11px] text-ink-faint">
                  {formatSize(pack.installed ? pack.size_bytes : pack.download_bytes)} ·{" "}
                  {pack.license} · {pack.cpu_note}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {pack.active ? (
                  <Badge tone="good" icon="check">
                    In use
                  </Badge>
                ) : pack.installed ? (
                  <Badge tone="neutral" icon="check">
                    Installed
                  </Badge>
                ) : null}
                {pack.installed ? (
                  <>
                    {pack.active ? null : (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => install(pack.key)}
                        disabled={busyKey === pack.key}
                      >
                        {busyKey === pack.key ? <Spinner className="size-3.5" /> : "Use this pack"}
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => remove(pack.key)}
                      disabled={busyKey === pack.key}
                    >
                      {busyKey === pack.key ? <Spinner className="size-3.5" /> : "Remove"}
                    </Button>
                  </>
                ) : (
                  <Button
                    variant="secondary"
                    size="sm"
                    icon="download"
                    onClick={() => install(pack.key)}
                    disabled={busyKey === pack.key}
                  >
                    {busyKey === pack.key ? (
                      <span className="inline-flex items-center gap-2">
                        <Spinner className="size-3.5" /> Downloading…
                      </span>
                    ) : (
                      `Install ${formatSize(pack.download_bytes)}`
                    )}
                  </Button>
                )}
              </div>
            </div>
            <p className="mt-2 text-[11px] leading-snug text-ink-faint">{pack.why}</p>
          </div>
        ))}
      </div>

      {state.visual_error ? (
        <p className="mt-3 rounded-lg bg-alert-soft/40 px-3 py-2 text-xs text-alert">
          The visual pack is installed but would not load: {state.visual_error}
        </p>
      ) : null}

      <div className="mt-4 rounded-xl border border-line-soft p-4">
        <label className="flex items-start gap-3">
          <input
            type="checkbox"
            className="mt-1 size-4 accent-[#0f6b5f]"
            checked={Boolean(state.use_visual_leads)}
            disabled={!visualInstalled || saving}
            onChange={(event) => patchSettings({ use_visual_leads: event.target.checked })}
          />
          <span>
            <span className="text-sm font-semibold text-ink">Surface visual leads</span>
            <span className="mt-0.5 block text-xs leading-snug text-ink-soft">
              {visualInstalled
                ? "When crops, rotations or screenshots defeat the hash and the face is hidden, compare overall composition and add the photo as a lead you review by eye."
                : "Install the visual similarity pack above to switch this on."}
            </span>
          </span>
        </label>

        <div className="mt-3">
          <div className="flex items-baseline justify-between gap-2">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
              Lead threshold
            </p>
            <span className="font-mono text-xs font-semibold text-brand">
              {Math.round((state.visual_similarity_threshold || 0.8) * 100)}%
            </span>
          </div>
          <input
            type="range"
            min={0.7}
            max={0.95}
            step={0.01}
            value={state.visual_similarity_threshold || 0.8}
            disabled={!visualInstalled || saving}
            onChange={(event) =>
              patchSettings({ visual_similarity_threshold: Number(event.target.value) })
            }
            className="mt-2 w-full accent-[#0f6b5f] disabled:opacity-50"
            aria-label="Visual lead threshold"
          />
          <p className="mt-1 text-xs leading-snug text-ink-soft">
            Higher is stricter. Leads are always marked “Visual lead” and never auto-confirmed — you decide.
          </p>
        </div>
      </div>

      <div className="mt-4 rounded-xl border border-line-soft p-4">
        <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
          Face engine
        </p>
        <p className="mt-1 max-w-xl text-xs leading-snug text-ink-soft">
          How a face becomes numbers. Both run on this CPU; neither sends anything anywhere. Switching
          engines means your photos have to be read again — press the button below and it is done.
        </p>
        <div className="mt-3 space-y-2">
          {Object.entries(ENGINES).map(([key, engine]) => {
            const active = state.face_engine === key;
            return (
              <button
                key={key}
                type="button"
                disabled={saving}
                onClick={() => patchSettings({ face_engine: key })}
                className={`w-full rounded-lg border px-3 py-2 text-left transition-colors ${
                  active
                    ? "border-brand bg-brand/5"
                    : "border-line-soft hover:border-brand/60"
                } disabled:opacity-60`}
              >
                <span className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold text-ink">{engine.label}</span>
                  {active ? <Badge tone="good" icon="check">In use</Badge> : null}
                  <span className="text-[11px] text-ink-faint">
                    {engine.vector} · {engine.license}
                  </span>
                </span>
                <span className="mt-1 block text-xs leading-snug text-ink-soft">
                  {engine.summary}
                </span>
              </button>
            );
          })}
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            icon="activities"
            onClick={rebuildFaces}
            disabled={busyKey === "rebuild"}
          >
            {busyKey === "rebuild" ? (
              <span className="inline-flex items-center gap-2">
                <Spinner className="size-3.5" /> Reading photos…
              </span>
            ) : (
              "Re-read my photos with this engine"
            )}
          </Button>
          {staleFaces ? (
            <span className="text-xs text-alert">
              {staleFaces} stored face vector(s) come from another engine and are not being used.
            </span>
          ) : null}
        </div>
      </div>
    </Card>
  );
}
