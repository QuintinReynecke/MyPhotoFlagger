import { useEffect, useState } from "react";
import { api } from "../api";
import {
  Badge,
  Button,
  Card,
  Field,
  Icon,
  Spinner,
  Switch,
  inputClass,
  useToast,
} from "./ui";

const VERDICT = {
  public: { tone: "good", icon: "check", label: "Public content reachable" },
  partial: { tone: "amber", icon: "alert", label: "Partially reachable" },
  blocked: { tone: "alert", icon: "lock", label: "Login wall only" },
  session: { tone: "brand", icon: "user", label: "Needs your session" },
  empty: { tone: "neutral", icon: "search", label: "No images found" },
  error: { tone: "alert", icon: "x", label: "Could not check" },
};

const TIER = {
  public: "public page",
  plugin: "public plugin",
  embed: "public embed",
  mobile: "lightweight view",
  json: "public JSON",
};

function ProbeResult({ result }) {
  const meta = VERDICT[result.verdict] || VERDICT.error;
  return (
    <div className="mt-3 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={meta.tone} icon={meta.icon}>
          {meta.label}
        </Badge>
        <Badge tone="neutral">{result.platform?.name}</Badge>
        <span className="text-[11px] text-ink-faint">
          {result.seconds}s · {result.session?.mode?.replace("-", " ")}
        </span>
      </div>
      <p className="text-sm leading-snug text-ink-soft">{result.message}</p>
      <ul className="space-y-1.5">
        {result.attempts.map((attempt) => (
          <li
            key={attempt.url}
            className="rounded-lg border border-line-soft bg-paper px-3 py-2 text-xs text-ink-soft"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-ink">
                {TIER[attempt.tier] || attempt.tier}
              </span>
              {attempt.status ? (
                <Badge tone="neutral">HTTP {attempt.status}</Badge>
              ) : null}
              <Badge tone={attempt.images ? "good" : "neutral"} icon="image">
                {attempt.images} image{attempt.images === 1 ? "" : "s"}
              </Badge>
              {attempt.login_wall ? (
                <Badge tone="amber" icon="lock">
                  login wall
                </Badge>
              ) : null}
              {attempt.error ? (
                <Badge tone="alert">{attempt.error}</Badge>
              ) : null}
            </div>
            <p className="mt-1 leading-snug">{attempt.note}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function AccessPanel({ onFound }) {
  const toast = useToast();
  const [probeUrl, setProbeUrl] = useState("");
  const [probing, setProbing] = useState(false);
  const [probeResult, setProbeResult] = useState(null);

  const [image, setImage] = useState({ url: "", pageUrl: "", label: "" });
  const [checkingImage, setCheckingImage] = useState(false);

  const [session, setSession] = useState(null);
  const [cookiePath, setCookiePath] = useState("");
  const [savingCookies, setSavingCookies] = useState(false);
  const [openingLogin, setOpeningLogin] = useState(false);
  const [confirmingReset, setConfirmingReset] = useState(false);
  const [resetting, setResetting] = useState(false);

  const loadSession = () =>
    api
      .get("/api/session")
      .then((body) => {
        setSession(body);
        setCookiePath((current) => current || body.cookies_file || "");
      })
      .catch(() => setSession(null));

  useEffect(() => {
    loadSession();
  }, []);

  const runProbe = async (event) => {
    event.preventDefault();
    if (!probeUrl.trim()) return;
    setProbing(true);
    setProbeResult(null);
    try {
      const body = await api.post("/api/platforms/probe", {
        url: probeUrl.trim(),
      });
      setProbeResult(body);
      toast.push(
        body.message,
        body.verdict === "public" ? "success" : "warning",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setProbing(false);
    }
  };

  const checkImage = async (event) => {
    event.preventDefault();
    if (!image.url.trim()) return;
    setCheckingImage(true);
    try {
      const body = await api.post("/api/scans/image", {
        url: image.url.trim(),
        page_url: image.pageUrl.trim() || null,
        label: image.label.trim() || null,
      });
      if (body.matched) {
        toast.push(
          body.already_flagged
            ? `Already in your findings (${body.match.confidence.toFixed(1)}%) — nothing new to review.`
            : `Match found (${body.match.confidence.toFixed(1)}%) — open Matches to verify it.`,
          "error",
        );
        setImage({ url: "", pageUrl: "", label: "" });
        if (onFound) onFound();
      } else {
        toast.push(
          "No match in that image against your vault photos.",
          "success",
        );
      }
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setCheckingImage(false);
    }
  };

  const toggleOwnSession = async (value) => {
    try {
      await api.put("/api/settings", { use_own_session: value });
      await loadSession();
      toast.push(
        value
          ? "Scans will use your own local browser session."
          : "Scans will run anonymously again.",
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    }
  };

  const saveCookies = async (event) => {
    event.preventDefault();
    setSavingCookies(true);
    try {
      const body = await api.put("/api/session/cookies", {
        path: cookiePath.trim(),
      });
      setSession(body.session);
      toast.push(
        cookiePath.trim()
          ? "Cookies file linked — scans will use your own session."
          : "Cookies file cleared.",
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setSavingCookies(false);
    }
  };

  const openLoginWindow = async () => {
    setOpeningLogin(true);
    try {
      const body = await api.post("/api/session/login", {
        url: probeUrl.trim() || "https://www.instagram.com/accounts/login/",
      });
      setSession(body.session);
      toast.push(
        "Login window closed — your session stays on this computer.",
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setOpeningLogin(false);
    }
  };

  const resetSession = async () => {
    if (!confirmingReset) {
      setConfirmingReset(true);
      return;
    }
    setConfirmingReset(false);
    setResetting(true);
    try {
      const body = await api.delete("/api/session");
      setSession(body.session);
      setCookiePath("");
      toast.push(
        body.cleared
          ? "Session reset — saved login deleted. Scans are public-only again."
          : "Nothing was saved, so scans are already public-only.",
        "success",
      );
    } catch (error) {
      toast.push(error.message, "error");
    } finally {
      setResetting(false);
    }
  };

  const hasSavedSession = Boolean(
    session?.profile_exists ||
    session?.cookies_file ||
    session?.use_own_session,
  );

  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-5">
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="globe" className="size-4 text-brand" /> Check access
            before you scan
          </h3>
          <p className="mt-1 text-sm leading-snug text-ink-soft">
            Social sites decide what an anonymous visitor may see. This tells
            you exactly what KidGuard can reach for a URL — and what it cannot —
            without downloading a single photo.
          </p>
          <form className="mt-3 space-y-3" onSubmit={runProbe}>
            <Field label="Public profile, page or post URL" htmlFor="probe-url">
              <input
                id="probe-url"
                className={inputClass}
                placeholder="https://www.facebook.com/school.page"
                value={probeUrl}
                onChange={(event) => setProbeUrl(event.target.value)}
              />
            </Field>
            <Button
              type="submit"
              variant="secondary"
              icon="search"
              className="w-full"
              disabled={probing}
            >
              {probing ? (
                <span className="inline-flex items-center gap-2">
                  <Spinner className="size-3.5" /> Asking the site…
                </span>
              ) : (
                "Check public access"
              )}
            </Button>
          </form>
          {probeResult ? <ProbeResult result={probeResult} /> : null}
        </Card>

        <Card className="p-5">
          <h3 className="flex items-center gap-2 text-lg text-ink">
            <Icon name="image" className="size-4 text-brand" /> Check one image
            you already found
          </h3>
          <p className="mt-1 text-sm leading-snug text-ink-soft">
            For feeds KidGuard cannot reach (private groups, friends-only
            timelines): open the post in your own browser, right-click the
            photo, copy its image address, and paste it here. Only the
            comparison happens locally.
          </p>
          <form className="mt-3 space-y-3" onSubmit={checkImage}>
            <Field
              label="Image address (ends in .jpg/.png/…)"
              htmlFor="manual-image"
            >
              <input
                id="manual-image"
                className={inputClass}
                placeholder="https://scontent…/photo.jpg"
                value={image.url}
                onChange={(event) =>
                  setImage((current) => ({
                    ...current,
                    url: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Page where you saw it (optional)"
              htmlFor="manual-page"
            >
              <input
                id="manual-page"
                className={inputClass}
                placeholder="https://www.facebook.com/photo/?fbid=…"
                value={image.pageUrl}
                onChange={(event) =>
                  setImage((current) => ({
                    ...current,
                    pageUrl: event.target.value,
                  }))
                }
              />
            </Field>
            <Button
              type="submit"
              variant="secondary"
              icon="shield"
              className="w-full"
              disabled={checkingImage}
            >
              {checkingImage ? (
                <span className="inline-flex items-center gap-2">
                  <Spinner className="size-3.5" /> Comparing locally…
                </span>
              ) : (
                "Compare with my vault"
              )}
            </Button>
          </form>
        </Card>
      </div>

      <Card className="p-5" id="session">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-xl">
            <h3 className="flex items-center gap-2 text-lg text-ink">
              <Icon name="globe" className="size-4 text-brand" /> Public
              scanning first, a login only if a page needs it
            </h3>
            <p className="mt-1 text-sm leading-snug text-ink-soft">
              Public content needs no account: scans read exactly what a
              stranger sees, and that is the default. A login is{" "}
              <strong>optional</strong> and only helps when a public page still
              hides photos from logged-out visitors — friends-only Facebook
              timelines, Instagram profile grids, X. It is a browser session on
              this computer, not a KidGuard account, and it is never uploaded.
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Badge
                tone={hasSavedSession ? "brand" : "good"}
                icon={hasSavedSession ? "user" : "globe"}
              >
                {hasSavedSession
                  ? "Your saved session is in use"
                  : "Public only — no login needed"}
              </Badge>
              <Switch
                checked={Boolean(session?.use_own_session)}
                onChange={toggleOwnSession}
                label="Also use my saved session"
              />
            </div>
          </div>
          <div className="flex w-full flex-col items-stretch gap-1.5 sm:w-auto sm:min-w-[15rem]">
            <Button
              variant={confirmingReset ? "danger" : "secondary"}
              icon="trash"
              onClick={resetSession}
              disabled={resetting}
              title="Deletes the saved login and cookie copy from this computer, and switches scans back to public-only."
            >
              {resetting
                ? "Resetting…"
                : confirmingReset
                  ? "Click again to delete it"
                  : "Reset session"}
            </Button>
            <p className="text-center text-[11px] leading-snug text-ink-faint">
              {confirmingReset
                ? "This deletes the saved login and its cookie copy. Nothing else is touched."
                : "Forgets any saved login. Scans fall back to public content."}
            </p>
          </div>
        </div>

        <div className="mt-4 grid gap-3 md:grid-cols-2">
          <div className="rounded-xl border border-line-soft bg-paper px-3 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
              Optional A — sign in once in a local window
            </p>
            <p className="mt-1 text-xs leading-snug text-ink-soft">
              Opens a visible Chromium window on this desktop. Log in, close the
              window, and future scans reuse it.
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="secondary"
                icon="external"
                onClick={openLoginWindow}
                disabled={openingLogin}
              >
                {openingLogin ? "Window open…" : "Open login window"}
              </Button>
            </div>
            <p className="mt-2 text-[11px] text-ink-faint">
              {session?.profile_exists
                ? `Profile saved · last written ${session.profile_modified_at || "just now"}`
                : "No saved profile yet."}
            </p>
          </div>

          <form
            className="rounded-xl border border-line-soft bg-paper px-3 py-3"
            onSubmit={saveCookies}
          >
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
              Optional B — reuse a cookies.txt export
            </p>
            <p className="mt-1 text-xs leading-snug text-ink-soft">
              Point at a Netscape <code className="text-ink">cookies.txt</code>{" "}
              exported from the browser you already use.
            </p>
            <div className="mt-2 flex gap-2">
              <input
                className={inputClass}
                placeholder="/Users/you/cookies.txt"
                value={cookiePath}
                onChange={(event) => setCookiePath(event.target.value)}
              />
              <Button
                size="sm"
                variant="secondary"
                type="submit"
                disabled={savingCookies}
              >
                Link file
              </Button>
            </div>
            <p className="mt-2 text-[11px] text-ink-faint">
              {session?.cookies_file
                ? `Linked · ${session.cookies_file}`
                : "No cookies file linked — scans run anonymously."}
            </p>
          </form>
        </div>
      </Card>
    </div>
  );
}
