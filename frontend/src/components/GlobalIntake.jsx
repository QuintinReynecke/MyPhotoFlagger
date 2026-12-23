import { useEffect, useRef, useState } from "react";
import {
  announce,
  filesFrom,
  hasFiles,
  intakePhotos,
  intakeUrl,
  looksLikeImageUrl,
  looksLikeUrl,
} from "../intake";
import { Icon, useToast } from "./ui";

/* Drop a photo anywhere in the window, or press Ctrl/Cmd+V, and it lands in the
   vault. Paste a public link and that page is scanned straight away. */

function isTypingTarget(target) {
  if (!target || !(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    target.isContentEditable
  );
}

export default function GlobalIntake({ onIntake }) {
  const toast = useToast();
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const depth = useRef(0);

  useEffect(() => {
    const handlePhotos = async (files) => {
      if (!files.length) return;
      setBusy(true);
      try {
        const { added, rejected } = await intakePhotos(files);
        if (added.length) {
          toast.push(
            `${added.length} photo${added.length === 1 ? "" : "s"} added to your vault.`,
            "success",
          );
          onIntake?.({ type: "photos", added });
          announce({ type: "photos", added });
        }
        if (rejected.length) {
          toast.push(
            rejected
              .map((item) => `${item.filename}: ${item.reason}`)
              .join(" · "),
            "error",
          );
        }
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setBusy(false);
      }
    };

    const handleUrl = async (url) => {
      setBusy(true);
      try {
        const body = await intakeUrl(url);
        toast.push(
          body?.entry
            ? `Scanning the page you pasted: ${body.entry.label}.`
            : "Scanning the page you pasted.",
          "success",
        );
        onIntake?.({ type: "url", url, body });
        announce({ type: "url", url, body });
      } catch (error) {
        toast.push(error.message, "error");
      } finally {
        setBusy(false);
      }
    };

    const onDragEnter = (event) => {
      if (!hasFiles(event.dataTransfer)) return;
      event.preventDefault();
      depth.current += 1;
      setDragging(true);
    };
    const onDragOver = (event) => {
      if (hasFiles(event.dataTransfer)) event.preventDefault();
    };
    const onDragLeave = (event) => {
      if (!hasFiles(event.dataTransfer)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (depth.current === 0) setDragging(false);
    };
    const onDrop = (event) => {
      if (!hasFiles(event.dataTransfer)) return;
      event.preventDefault();
      depth.current = 0;
      setDragging(false);
      handlePhotos(filesFrom(event.dataTransfer));
    };

    const onPaste = (event) => {
      const clipboard = event.clipboardData;
      if (!clipboard) return;
      const files = filesFrom(clipboard);
      if (files.length) {
        event.preventDefault();
        handlePhotos(files);
        return;
      }
      if (isTypingTarget(event.target)) return;
      const text = clipboard.getData("text/plain") || "";
      if (looksLikeUrl(text)) {
        event.preventDefault();
        handleUrl(text.trim());
        return;
      }
      if (looksLikeImageUrl(text)) {
        event.preventDefault();
        toast.push(
          "Paste the page the picture is on, not the picture file — KidGuard needs the page address.",
          "error",
        );
      }
    };

    window.addEventListener("dragenter", onDragEnter);
    window.addEventListener("dragover", onDragOver);
    window.addEventListener("dragleave", onDragLeave);
    window.addEventListener("drop", onDrop);
    window.addEventListener("paste", onPaste);
    return () => {
      window.removeEventListener("dragenter", onDragEnter);
      window.removeEventListener("dragover", onDragOver);
      window.removeEventListener("dragleave", onDragLeave);
      window.removeEventListener("drop", onDrop);
      window.removeEventListener("paste", onPaste);
    };
  }, [onIntake, toast]);

  if (!dragging) return null;

  return (
    <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-brand-ink/25 p-6 backdrop-blur-sm">
      <div className="flex max-w-md flex-col items-center gap-2 rounded-3xl border-2 border-dashed border-brand bg-white px-8 py-10 text-center shadow-xl">
        <span className="inline-flex size-12 items-center justify-center rounded-2xl bg-brand text-paper">
          <Icon name={busy ? "clock" : "upload"} className="size-5" />
        </span>
        <p className="font-display text-lg text-ink">Drop the photo here</p>
        <p className="text-sm text-ink-soft">
          It is added to your local vault and stays on this computer.
        </p>
      </div>
    </div>
  );
}
