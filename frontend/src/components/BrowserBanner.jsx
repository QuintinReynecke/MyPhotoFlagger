import { useState } from "react";
import { api } from "../api";
import { Button, Icon, Spinner, useToast } from "./ui";

/**
 * Shown on every tab while the Playwright Chromium build is missing, because a
 * scan cannot open a single page without it and the download needs a click.
 */
export default function BrowserBanner({ health, onInstalled }) {
  const toast = useToast();
  const [installing, setInstalling] = useState(false);
  const chromium = health?.chromium;

  if (!chromium || chromium.installed) return null;

  const install = async () => {
    setInstalling(true);
    try {
      const result = await api.post("/api/browser/install");
      toast.push(result.message, result.ok ? "success" : "error");
      if (result.ok) onInstalled?.();
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setInstalling(false);
    }
  };

  return (
    <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber/40 bg-amber-soft/60 px-4 py-3">
      <div className="flex items-start gap-2.5">
        <Icon name="alert" className="mt-0.5 size-4 shrink-0 text-amber" />
        <div className="text-sm leading-snug text-ink">
          <p className="font-semibold">
            The hidden browser is missing, so scans cannot open any page.
          </p>
          <p className="text-ink-soft">
            Downloading it is a one-time step on this computer, about 130 MB.
            {chromium.reason ? ` ${chromium.reason}` : ""}
          </p>
        </div>
      </div>
      <Button
        size="sm"
        icon={installing ? undefined : "download"}
        onClick={install}
        disabled={installing}
      >
        {installing ? (
          <>
            <Spinner className="size-3.5" /> Downloading…
          </>
        ) : (
          "Download browser"
        )}
      </Button>
    </div>
  );
}
