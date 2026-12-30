import { useEffect, useState } from "react";
import { FileText, FileCode, Image as ImageIcon, Loader2, AlertCircle, X } from "lucide-react";
import { fetchAttachmentBlob } from "../../api/chat";
import type { MessageAttachment } from "../../App";
import { cn } from "../ui/utils";
import { formatBytes } from "../../utils/format";

const CODE_EXT =
  /\.(py|js|jsx|ts|tsx|go|rs|java|kt|c|h|cc|cpp|hpp|cs|rb|php|sh|bash|sql|json|ya?ml|toml|xml|html|css|tf)$/i;

function FileIcon({ name, className }: { name: string; className?: string }) {
  const Icon = CODE_EXT.test(name) ? FileCode : FileText;
  return <Icon className={className} aria-hidden />;
}

// Blob URLs for attachments fetched from the API, kept for the page's
// lifetime so scrolling/re-rendering a conversation doesn't refetch them.
const blobUrlCache = new Map<string, Promise<string>>();

function getBlobUrl(id: string): Promise<string> {
  let p = blobUrlCache.get(id);
  if (!p) {
    p = fetchAttachmentBlob(id).then((b) => URL.createObjectURL(b));
    p.catch(() => blobUrlCache.delete(id));
    blobUrlCache.set(id, p);
  }
  return p;
}

function AuthImage({ attachment }: { attachment: MessageAttachment }) {
  const [url, setUrl] = useState<string | null>(attachment.previewUrl ?? null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (attachment.previewUrl) return;
    let cancelled = false;
    getBlobUrl(attachment.id)
      .then((u) => {
        if (!cancelled) setUrl(u);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [attachment.id, attachment.previewUrl]);

  if (failed) {
    return (
      <div className="w-40 h-28 rounded-xl border border-border bg-secondary/50 flex flex-col items-center justify-center gap-1 text-xs text-fg-tertiary">
        <ImageIcon className="w-5 h-5" aria-hidden />
        <span className="max-w-[140px] truncate px-2">{attachment.filename}</span>
      </div>
    );
  }
  if (!url) {
    return (
      <div className="w-40 h-28 rounded-xl border border-border bg-secondary/50 flex items-center justify-center">
        <Loader2 className="w-4 h-4 animate-spin text-fg-tertiary" aria-hidden />
      </div>
    );
  }
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" title={attachment.filename}>
      <img
        src={url}
        alt={attachment.filename}
        className="max-h-56 max-w-full sm:max-w-xs rounded-xl border border-white/20 object-contain bg-black/5"
      />
    </a>
  );
}

function FileChip({ attachment, onDark }: { attachment: MessageAttachment; onDark?: boolean }) {
  const [busy, setBusy] = useState(false);

  const download = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const url = await getBlobUrl(attachment.id);
      const a = document.createElement("a");
      a.href = url;
      a.download = attachment.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (e) {
      console.error("[attachment] download failed", e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      onClick={download}
      title={`Download ${attachment.filename}`}
      className={cn(
        "flex items-center gap-2.5 rounded-xl border px-3 py-2 text-left max-w-full transition-colors",
        onDark
          ? "border-white/25 bg-white/10 hover:bg-white/20 text-white"
          : "border-border bg-secondary/60 hover:bg-secondary text-fg-primary",
      )}
    >
      {busy ? (
        <Loader2 className="w-5 h-5 shrink-0 animate-spin" aria-hidden />
      ) : (
        <FileIcon name={attachment.filename} className="w-5 h-5 shrink-0 opacity-80" />
      )}
      <span className="min-w-0">
        <span className="block text-sm truncate max-w-[220px]">{attachment.filename}</span>
        <span className={cn("block text-[11px]", onDark ? "text-white/70" : "text-fg-tertiary")}>
          {formatBytes(attachment.sizeBytes)}
        </span>
      </span>
    </button>
  );
}

/** Attachments shown inside a sent message. */
export function MessageAttachments({
  attachments,
  onDark,
}: {
  attachments: MessageAttachment[];
  onDark?: boolean;
}) {
  if (attachments.length === 0) return null;
  const images = attachments.filter((a) => a.kind === "image");
  const files = attachments.filter((a) => a.kind !== "image");
  return (
    <div className="flex flex-col gap-2 items-end">
      {images.length > 0 && (
        <div className="flex flex-wrap gap-2 justify-end">
          {images.map((a) => (
            <AuthImage key={a.id} attachment={a} />
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2 justify-end">
          {files.map((a) => (
            <FileChip key={a.id} attachment={a} onDark={onDark} />
          ))}
        </div>
      )}
    </div>
  );
}

export interface PendingAttachment {
  localId: string;
  file: File;
  previewUrl?: string;
  status: "uploading" | "ready" | "error";
  error?: string;
  uploaded?: MessageAttachment;
}

/** Attachments waiting in the composer. */
export function PendingAttachmentList({
  attachments,
  onRemove,
}: {
  attachments: PendingAttachment[];
  onRemove: (localId: string) => void;
}) {
  if (attachments.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2 mb-2 px-1">
      {attachments.map((att) => (
        <div
          key={att.localId}
          title={att.error ?? att.file.name}
          className={cn(
            "relative flex items-center gap-2 bg-surface-panel/80 backdrop-blur-xl border rounded-xl pl-2 pr-7 py-1.5 max-w-[240px]",
            att.status === "error" ? "border-status-danger/60" : "border-border",
          )}
        >
          <div className="relative w-9 h-9 shrink-0 rounded-lg overflow-hidden bg-secondary flex items-center justify-center">
            {att.previewUrl ? (
              <img src={att.previewUrl} alt="" className="w-full h-full object-cover" />
            ) : (
              <FileIcon name={att.file.name} className="w-4 h-4 text-fg-tertiary" />
            )}
            {att.status === "uploading" && (
              <div className="absolute inset-0 bg-black/40 flex items-center justify-center">
                <Loader2 className="w-4 h-4 animate-spin text-white" aria-hidden />
              </div>
            )}
          </div>
          <div className="min-w-0">
            <div className="text-xs text-fg-primary truncate">{att.file.name}</div>
            <div
              className={cn(
                "text-[11px] truncate",
                att.status === "error" ? "text-status-danger-strong" : "text-fg-tertiary",
              )}
            >
              {att.status === "error" ? (
                <span className="inline-flex items-center gap-1">
                  <AlertCircle className="w-3 h-3 shrink-0" aria-hidden />
                  {att.error}
                </span>
              ) : att.status === "uploading" ? (
                "Uploading…"
              ) : (
                formatBytes(att.file.size)
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={() => onRemove(att.localId)}
            aria-label={`Remove ${att.file.name}`}
            className="absolute right-1.5 top-1.5 w-5 h-5 flex items-center justify-center rounded-full text-fg-tertiary hover:text-fg-primary hover:bg-secondary"
          >
            <X className="w-3 h-3" aria-hidden />
          </button>
        </div>
      ))}
    </div>
  );
}
