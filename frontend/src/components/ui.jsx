import { createContext, useCallback, useContext, useEffect, useId, useMemo, useState } from "react";
import { createPortal } from "react-dom";

/* ------------------------------------------------------------------ icons */
const ICONS = {
  shield: "M12 3l7 2.5v5.6c0 4.6-3 8.2-7 9.9-4-1.7-7-5.3-7-9.9V5.5L12 3z",
  image: "M4 5h16v14H4zM4 15l4.5-4.5L13 15l2.5-2.5L20 17",
  upload: "M12 16V4m0 0L7 9m5-5l5 5M4 17v3h16v-3",
  folder: "M3 6h6l2 2h10v10H3z",
  link: "M9 15l6-6M10.5 7.5l1.8-1.8a3.6 3.6 0 015 5L15.5 12.5M8.5 16.5l-1.8 1.8a3.6 3.6 0 01-5-5L3.5 11.5",
  radar: "M12 12l5-5M4 12a8 8 0 118 8M8 12a4 4 0 114 4",
  alert: "M12 4l9 16H3L12 4zm0 5v5m0 3v.5",
  check: "M4 12.5l5 5L20 6.5",
  x: "M6 6l12 12M18 6L6 18",
  search: "M11 4a7 7 0 100 14 7 7 0 000-14zm5 12l4 4",
  download: "M12 4v12m0 0l-5-5m5 5l5-5M4 20h16",
  external: "M14 4h6v6M20 4l-9 9M10 5H5v14h14v-5",
  trash: "M4 7h16M9 7V4h6v3m-8 0l1 13h8l1-13",
  play: "M7 4l12 8-12 8V4z",
  stop: "M6 6h12v12H6z",
  flask: "M9 3h6M10 3v6l-5 9a2 2 0 002 3h10a2 2 0 002-3l-5-9V3M8 15h8",
  eye: "M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6S2 12 2 12zm10 2.4a2.4 2.4 0 100-4.8 2.4 2.4 0 000 4.8z",
  clock: "M12 4a8 8 0 100 16 8 8 0 000-16zm0 4v4l3 2",
  copy: "M9 9h10v11H9zM5 15V4h10",
  lock: "M7 10V8a5 5 0 0110 0v2M5 10h14v10H5z",
  globe: "M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c3 3.5 3 14 0 18-3-4-3-14.5 0-18z",
  chevron: "M6 9l6 6 6-6",
  user: "M12 4a4 4 0 110 8 4 4 0 010-8zM4 21c0-4 3.6-6 8-6s8 2 8 6",
  flag: "M6 3v18M6 4h11l-2 4 2 4H6",
  file: "M6 3h8l4 4v14H6zM14 3v4h4",
  cpu: "M8 8h8v8H8zM5 10h2M5 14h2M17 10h2M17 14h2M10 5v2M14 5v2M10 17v2M14 17v2",
  activities: "M3 13h3l2.5-6 3.5 12 3-8 2 2h4",
  settings: "M4 7h9m4 0h3M4 12h3m4 0h9M4 17h11m4 0h1M15 4.5v5M9 9.5v5M17 14.5v5",
};

export function Icon({ name, className = "", filled = false }) {
  const path = ICONS[name] || ICONS.shield;
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      className={className}
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth={filled ? 0 : 1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={path} />
    </svg>
  );
}

/* ----------------------------------------------------------------- button */
const BUTTON_VARIANTS = {
  primary:
    "bg-brand text-paper hover:bg-brand-ink border border-brand-ink/20 shadow-[0_1px_0_rgba(255,255,255,0.15)_inset]",
  secondary: "bg-white text-ink border border-line hover:border-ink-faint hover:bg-white",
  ghost: "bg-transparent text-ink-soft border border-transparent hover:bg-paper-deep hover:text-ink",
  danger: "bg-alert text-white border border-alert/40 hover:bg-[#96170f]",
  subtle: "bg-paper-deep text-ink border border-line-soft hover:bg-line-soft",
  good: "bg-good text-white border border-good/40 hover:bg-[#186a41]",
};

const BUTTON_SIZES = {
  sm: "text-[13px] px-3 py-1.5 gap-1.5 rounded-lg",
  md: "text-sm px-4 py-2.5 gap-2 rounded-xl",
  lg: "text-[15px] px-5 py-3 gap-2.5 rounded-xl",
};

export function Button({
  children,
  variant = "primary",
  size = "md",
  icon,
  className = "",
  type = "button",
  ...props
}) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${BUTTON_VARIANTS[variant]} ${BUTTON_SIZES[size]} ${className}`}
      {...props}
    >
      {icon ? <Icon name={icon} className={size === "sm" ? "size-3.5" : "size-4"} /> : null}
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ badge */
const BADGE_TONES = {
  neutral: "bg-paper-deep text-ink-soft border-line",
  brand: "bg-brand-soft text-brand-ink border-brand/25",
  alert: "bg-alert-soft text-alert border-alert/30",
  amber: "bg-amber-soft text-amber border-amber/30",
  good: "bg-good-soft text-good border-good/30",
  slate: "bg-slate-soft text-slate border-slate/25",
};

export function Badge({ children, tone = "neutral", icon, className = "" }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-[0.06em] ${BADGE_TONES[tone]} ${className}`}
    >
      {icon ? <Icon name={icon} className="size-3" /> : null}
      {children}
    </span>
  );
}

/* ------------------------------------------------------------------- card */
export function Card({ children, className = "", as: Tag = "div", ...props }) {
  return (
    <Tag
      className={`rounded-2xl border border-line bg-white shadow-card ${className}`}
      {...props}
    >
      {children}
    </Tag>
  );
}

export function SectionHeading({ eyebrow, title, description, action, className = "" }) {
  return (
    <div className={`flex flex-wrap items-end justify-between gap-4 ${className}`}>
      <div className="max-w-2xl">
        {eyebrow ? (
          <p className="mb-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-brand">{eyebrow}</p>
        ) : null}
        <h2 className="text-2xl text-ink sm:text-[28px]">{title}</h2>
        {description ? <p className="mt-1.5 text-[15px] leading-relaxed text-ink-soft">{description}</p> : null}
      </div>
      {action}
    </div>
  );
}

/* ---------------------------------------------------------------- spinner */
export function Spinner({ className = "size-4" }) {
  return (
    <svg className={`animate-spin ${className}`} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
      <path d="M21 12a9 9 0 00-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

/* ------------------------------------------------------------------ empty */
export function EmptyState({ icon = "image", title, description, action }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-line bg-white/60 px-6 py-12 text-center">
      <span className="mb-3 inline-flex size-12 items-center justify-center rounded-full bg-brand-soft text-brand">
        <Icon name={icon} className="size-6" />
      </span>
      <p className="font-display text-lg text-ink">{title}</p>
      {description ? <p className="mt-1 max-w-md text-sm text-ink-soft">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ modal */
export function Modal({ open, onClose, title, description, children, footer, size = "lg" }) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => {
      if (event.key === "Escape") onClose?.();
    };
    document.addEventListener("keydown", onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = previous;
    };
  }, [open, onClose]);

  if (!open) return null;
  const widths = { sm: "max-w-md", md: "max-w-xl", lg: "max-w-3xl", xl: "max-w-6xl" };

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-ink/55 p-3 backdrop-blur-sm sm:p-6">
      <div
        className={`relative my-6 w-full ${widths[size]} rounded-2xl border border-line bg-paper shadow-float`}
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : "Dialog"}
      >
        <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
          <div>
            <h3 className="text-lg text-ink">{title}</h3>
            {description ? <p className="mt-0.5 text-sm text-ink-soft">{description}</p> : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-full border border-line bg-white p-1.5 text-ink-soft hover:text-ink"
          >
            <Icon name="x" className="size-4" />
          </button>
        </div>
        <div className="px-5 py-4">{children}</div>
        {footer ? <div className="border-t border-line px-5 py-3">{footer}</div> : null}
      </div>
    </div>,
    document.body
  );
}

/* ----------------------------------------------------------------- switch */
export function Switch({ checked, onChange, label, disabled = false }) {
  const id = useId();
  return (
    <label htmlFor={id} className="inline-flex cursor-pointer items-center gap-2 text-sm text-ink-soft">
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => onChange?.(!checked)}
        className={`relative h-5 w-9 shrink-0 rounded-full border transition-colors ${
          checked ? "border-brand bg-brand" : "border-line bg-paper-deep"
        } ${disabled ? "opacity-50" : ""}`}
      >
        <span
          className={`absolute top-0.5 size-3.5 rounded-full bg-white shadow transition-all ${
            checked ? "left-[18px]" : "left-0.5"
          }`}
        />
      </button>
      {label}
    </label>
  );
}

/* ------------------------------------------------------------------ toast */
const ToastContext = createContext({ push: () => {} });

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const dismiss = useCallback((id) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);
  const push = useCallback(
    (message, tone = "info") => {
      const id = `${Date.now()}-${Math.random().toString(16).slice(2)}`;
      setToasts((current) => [...current, { id, message, tone }]);
      window.setTimeout(() => dismiss(id), tone === "error" ? 9000 : 5500);
    },
    [dismiss]
  );
  const value = useMemo(() => ({ push }), [push]);

  const tones = {
    info: "border-line bg-white text-ink",
    success: "border-good/40 bg-good-soft text-good",
    error: "border-alert/40 bg-alert-soft text-alert",
    warning: "border-amber/40 bg-amber-soft text-amber",
  };

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed inset-x-0 bottom-4 z-[60] flex flex-col items-center gap-2 px-3">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            role="status"
            className={`pointer-events-auto flex w-full max-w-md items-start gap-2 rounded-xl border px-4 py-3 text-sm shadow-card ${tones[toast.tone] || tones.info}`}
          >
            <span className="mt-0.5">
              <Icon
                name={toast.tone === "error" ? "alert" : toast.tone === "success" ? "check" : "shield"}
                className="size-4"
              />
            </span>
            <p className="flex-1 leading-snug">{toast.message}</p>
            <button type="button" onClick={() => dismiss(toast.id)} aria-label="Dismiss notification">
              <Icon name="x" className="size-3.5 opacity-60" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}

/* ------------------------------------------------------------- icon button */
export function IconButton({ icon, label, onClick, tone = "neutral", disabled = false }) {
  const tones = {
    neutral: "border-line bg-white text-ink-soft hover:text-ink hover:border-ink-faint",
    danger: "border-line bg-white text-ink-faint hover:text-alert hover:border-alert/40",
  };
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className={`inline-flex size-8 items-center justify-center rounded-lg border transition-colors disabled:opacity-40 ${tones[tone]}`}
    >
      <Icon name={icon} className="size-3.5" />
    </button>
  );
}

/* ------------------------------------------------------------------ field */
export function Field({ label, hint, htmlFor, className = "", children }) {
  return (
    <div className={className}>
      {label ? (
        <label htmlFor={htmlFor} className="mb-1 block text-[12px] font-semibold uppercase tracking-[0.08em] text-ink-faint">
          {label}
        </label>
      ) : null}
      {children}
      {hint ? <p className="mt-1 text-xs leading-snug text-ink-faint">{hint}</p> : null}
    </div>
  );
}

export const inputClass =
  "w-full rounded-xl border border-line bg-white px-3.5 py-2.5 text-sm text-ink placeholder:text-ink-faint/70 focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/15";
