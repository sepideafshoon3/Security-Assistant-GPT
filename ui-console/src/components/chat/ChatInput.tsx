import { useState, useRef, useEffect } from "react";
import { Send, Plus, Paperclip, Square, ImagePlus } from "lucide-react";
import { cn } from "../ui/utils";
import { PendingAttachmentList, type PendingAttachment } from "./Attachments";

export const FILE_ACCEPT =
  ".pdf,.docx,.txt,.md,.csv,.tsv,.json,.jsonl,.yaml,.yml,.toml,.ini,.cfg,.conf,.env,.xml,.html,.css,.log,.sql," +
  ".py,.js,.jsx,.mjs,.ts,.tsx,.java,.kt,.go,.rs,.c,.h,.cc,.cpp,.hpp,.cs,.rb,.php,.pl,.lua,.r,.swift,.dart," +
  ".sh,.bash,.zsh,.ps1,.bat,.vue,.svelte,.sol,.tf,.hcl,.gradle,.ipynb,text/*";

interface ChatInputProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: (e: React.FormEvent) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onFocus?: () => void;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  showHint: boolean;
  disabled?: boolean;
  isGenerating?: boolean;
  onStop?: () => void;
  attachments: PendingAttachment[];
  onAddFiles: (files: File[]) => void;
  onRemoveAttachment: (localId: string) => void;
}

export function ChatInput({
  value,
  onChange,
  onSubmit,
  onKeyDown,
  onFocus,
  textareaRef,
  showHint,
  disabled,
  isGenerating,
  onStop,
  attachments,
  onAddFiles,
  onRemoveAttachment,
}: ChatInputProps) {
  const [isAttachMenuOpen, setIsAttachMenuOpen] = useState(false);
  const attachMenuRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);

  const isUploading = attachments.some((a) => a.status === "uploading");
  const readyCount = attachments.filter((a) => a.status === "ready").length;
  const canSend = !disabled && !isUploading && (!!value.trim() || readyCount > 0);

  useEffect(() => {
    if (!isAttachMenuOpen) return;

    const handlePointerDown = (e: PointerEvent) => {
      if (!attachMenuRef.current?.contains(e.target as Node)) {
        setIsAttachMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsAttachMenuOpen(false);
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isAttachMenuOpen]);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (textarea) {
      textarea.style.height = "auto";
      const maxHeight = 200;
      textarea.style.height = `${Math.min(textarea.scrollHeight, maxHeight)}px`;
    }
  }, [value, textareaRef]);

  const pickFiles = (input: HTMLInputElement | null) => {
    setIsAttachMenuOpen(false);
    input?.click();
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const files = Array.from(e.clipboardData.files ?? []);
    if (files.length === 0) return;
    e.preventDefault();
    onAddFiles(files);
  };

  return (
    <div className="w-full">
      <PendingAttachmentList attachments={attachments} onRemove={onRemoveAttachment} />

      <form
        onSubmit={onSubmit}
        className="flex items-center gap-3 rounded-3xl bg-surface-panel/55 backdrop-blur-2xl p-2 pl-5 ring-1 ring-accent-hover/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.1),0_0_0_1px_var(--accent-soft),0_12px_40px_-8px_rgba(0,0,0,0.3),0_0_24px_-4px_var(--accent-glow)] transition-shadow focus-within:ring-accent-hover/40 focus-within:shadow-[inset_0_1px_0_rgba(255,255,255,0.15),0_0_0_1px_var(--accent-soft),0_12px_40px_-8px_rgba(0,0,0,0.3),0_0_32px_-2px_var(--accent-glow)]"
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={FILE_ACCEPT}
          className="hidden"
          onChange={(e) => {
            onAddFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        <input
          ref={imageInputRef}
          type="file"
          multiple
          accept="image/png,image/jpeg,image/gif,image/webp"
          className="hidden"
          onChange={(e) => {
            onAddFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        <div ref={attachMenuRef} className="relative flex-shrink-0">
          <button
            type="button"
            onClick={() => setIsAttachMenuOpen((v) => !v)}
            aria-label="Add attachment"
            aria-expanded={isAttachMenuOpen}
            className={cn(
              "w-9 h-9 p-0 leading-none flex-shrink-0 inline-flex items-center justify-center rounded-full transition-all",
              isAttachMenuOpen
                ? "bg-secondary text-fg-primary rotate-45"
                : "text-fg-tertiary hover:text-fg-primary hover:bg-secondary",
            )}
          >
            <Plus className="w-4 h-4 block" aria-hidden />
          </button>

          {isAttachMenuOpen && (
            <div
              role="menu"
              className="absolute bottom-full left-0 mb-2 w-56 bg-surface-panel/95 backdrop-blur-xl border border-border rounded-2xl shadow-xl shadow-black/20 p-1.5 motion-safe:animate-in motion-safe:fade-in motion-safe:slide-in-from-bottom-2 duration-150"
            >
              <button
                type="button"
                role="menuitem"
                onClick={() => pickFiles(imageInputRef.current)}
                className="w-full flex items-center gap-2.5 text-left text-sm text-fg-primary hover:bg-secondary rounded-xl px-3 py-2 transition-colors"
              >
                <ImagePlus className="w-4 h-4 text-fg-tertiary" aria-hidden />
                Add images
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => pickFiles(fileInputRef.current)}
                className="w-full flex items-center gap-2.5 text-left text-sm text-fg-primary hover:bg-secondary rounded-xl px-3 py-2 transition-colors"
              >
                <Paperclip className="w-4 h-4 text-fg-tertiary" aria-hidden />
                <span>
                  Add files
                  <span className="block text-[11px] text-fg-tertiary">PDF, Word, code, text</span>
                </span>
              </button>
            </div>
          )}
        </div>

        <div className="flex-1 relative">
          <label htmlFor="chat-input" className="sr-only">
            Message
          </label>
          <textarea
            id="chat-input"
            ref={textareaRef}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={onKeyDown}
            onFocus={onFocus}
            onPaste={handlePaste}
            dir="auto"
            placeholder="Ask anything, or attach a file…"
            aria-describedby="chat-input-hint"
            rows={1}
            disabled={disabled}
            className="w-full bg-transparent text-fg-primary placeholder-fg-faint focus:outline-none resize-none overflow-y-auto py-2.5 disabled:opacity-50"
            style={{ minHeight: "40px", maxHeight: "200px" }}
          />
          <span id="chat-input-hint" className="sr-only">
            Press Enter to send, Shift plus Enter for a new line.
          </span>
        </div>
        {isGenerating ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop generating"
            className="w-11 h-11 mb-0.5 rounded-full flex items-center justify-center hover:opacity-90 active:scale-95 transition-all shadow-[0_0_16px_-2px_var(--accent-glow)] flex-shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-strong"
            style={{
              backgroundColor: "var(--bg-primary)",
              color: "var(--fg-primary)",
            }}
          >
            <Square className="w-3.5 h-3.5 text-fg-tertiary" fill="currentColor" />
          </button>
        ) : (
          <button
            type="submit"
            disabled={!canSend}
            aria-label={isUploading ? "Waiting for uploads" : "Send message"}
            className="w-11 h-11 mb-0.5 bg-accent rounded-full flex items-center justify-center hover:bg-accent-hover active:scale-95 transition-all disabled:opacity-40 disabled:cursor-not-allowed shadow-[0_0_16px_-2px_var(--accent-glow)] flex-shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-strong"
          >
            <Send className="w-4 h-4 text-white" aria-hidden />
          </button>
        )}
      </form>
      {showHint && (
        <p className="mt-2 text-xs text-center text-fg-faint">
          Shift+Enter for a new line · drop or paste files to attach
        </p>
      )}
    </div>
  );
}
