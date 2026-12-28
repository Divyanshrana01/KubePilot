import { useRef, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import { colourSql } from "@/lib/sql";

// A plain string is SQL from the app. Code inside an answer arrives as an element.
export function CodeBlock({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLPreElement>(null);
  const [copied, setCopied] = useState(false);

  async function copy() {
    await navigator.clipboard.writeText(ref.current?.innerText ?? "");
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  return (
    <div className="relative">
      <pre ref={ref} className="code-block whitespace-pre-wrap">
        {typeof children === "string" ? <code>{colourSql(children)}</code> : children}
      </pre>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={copied ? "Copied" : "Copy code"}
        className="absolute right-2 top-2 rounded-lg p-2 text-white/70 hover:bg-white/10 hover:text-white"
      >
        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
      </button>
    </div>
  );
}
