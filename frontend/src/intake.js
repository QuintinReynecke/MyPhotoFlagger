import { api } from "./api";

/* One intake path for the whole app: a photo dropped or pasted anywhere becomes
   a vault photo, and a pasted link starts a scan of that page. No account, no
   login, no extension. */

export const INTAKE_EVENT = "kidguard:intake";

const IMAGE_URL = /\.(jpe?g|png|webp|gif|avif|bmp|heic)(\?|#|$)/i;

export function looksLikeUrl(text) {
  const value = String(text || "").trim();
  if (!/^https?:\/\/\S+$/i.test(value)) return false;
  try {
    const parsed = new URL(value);
    return Boolean(parsed.hostname) && parsed.hostname.includes(".");
  } catch {
    return false;
  }
}

export function looksLikeImageUrl(text) {
  return looksLikeUrl(text) && IMAGE_URL.test(String(text).trim());
}

export function filesFrom(transfer) {
  if (!transfer) return [];
  const files = Array.from(transfer.files || []);
  if (files.length) return files;
  return Array.from(transfer.items || [])
    .filter((item) => item.kind === "file")
    .map((item) => item.getAsFile())
    .filter(Boolean);
}

export function hasFiles(transfer) {
  if (!transfer) return false;
  return Array.from(transfer.types || []).includes("Files");
}

export async function intakePhotos(files) {
  const body = await api.upload("/api/vault/upload", files);
  const added = (body.results || []).filter((item) => item.added);
  const rejected = (body.results || []).filter((item) => !item.added);
  return { added, rejected, body };
}

export async function intakeUrl(url) {
  return api.post("/api/scan/all", { url });
}

export function announce(detail) {
  window.dispatchEvent(new CustomEvent(INTAKE_EVENT, { detail }));
}
