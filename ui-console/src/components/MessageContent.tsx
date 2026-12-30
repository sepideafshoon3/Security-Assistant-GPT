// src/components/MessageContent.tsx
import { Children, isValidElement, useState, type ReactElement, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy } from "lucide-react";

interface MessageContentProps {
  text: string;
  /** Render as-is (user messages): no Markdown, keep line breaks. */
  plain?: boolean;
}

function CodeBlock({ code, language }: { code: string; language?: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard can be unavailable (http, permissions); nothing to do
    }
  };

  return (
    <div
      className="relative my-3 rounded-xl bg-black/80 border border-white/10 overflow-hidden"
      dir="ltr"
    >
      <div className="flex items-center justify-between px-3 py-1.5 text-xs bg-black/60 border-b border-white/10">
        <span className="font-mono text-brand-cyan/80">{language || "code"}</span>
        <button
          type="button"
          onClick={handleCopy}
          aria-label="Copy code"
          className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] text-slate-300 hover:text-white hover:bg-white/10 transition-colors"
        >
          {copied ? (
            <Check className="w-3 h-3" aria-hidden />
          ) : (
            <Copy className="w-3 h-3" aria-hidden />
          )}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="max-h-[480px] overflow-auto p-3 text-xs md:text-[13px] leading-relaxed">
        <code className="font-mono text-cyan-50 whitespace-pre">{code}</code>
      </pre>
    </div>
  );
}

type CodeProps = { className?: string; children?: ReactNode };

const components: Components = {
  pre({ children }) {
    const child = Children.toArray(children)[0];
    if (isValidElement(child)) {
      const props = (child as ReactElement<CodeProps>).props;
      const language = /language-([\w+#.-]+)/.exec(props.className ?? "")?.[1];
      const code = String(props.children ?? "").replace(/\n$/, "");
      return <CodeBlock code={code} language={language} />;
    }
    return <pre>{children}</pre>;
  },
  code({ className, children }) {
    return <code className={className ?? "md-inline-code"}>{children}</code>;
  },
  a({ href, children }) {
    return (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    );
  },
  table({ children }) {
    return (
      <div className="md-table-wrap">
        <table>{children}</table>
      </div>
    );
  },
  p: ({ children }) => <p dir="auto">{children}</p>,
  li: ({ children }) => <li dir="auto">{children}</li>,
  ul: ({ children }) => <ul dir="auto">{children}</ul>,
  ol: ({ children, start }) => (
    <ol dir="auto" start={start}>
      {children}
    </ol>
  ),
  h1: ({ children }) => <h1 dir="auto">{children}</h1>,
  h2: ({ children }) => <h2 dir="auto">{children}</h2>,
  h3: ({ children }) => <h3 dir="auto">{children}</h3>,
  h4: ({ children }) => <h4 dir="auto">{children}</h4>,
  blockquote: ({ children }) => <blockquote dir="auto">{children}</blockquote>,
  th: ({ children }) => <th dir="auto">{children}</th>,
  td: ({ children }) => <td dir="auto">{children}</td>,
};

export function MessageContent({ text, plain }: MessageContentProps) {
  if (plain) {
    return (
      <p dir="auto" className="whitespace-pre-wrap break-words leading-relaxed">
        {text}
      </p>
    );
  }
  return (
    <div className="markdown-body">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
