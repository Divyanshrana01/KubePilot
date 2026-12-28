import { forwardRef, useRef, type KeyboardEvent } from "react";
import { ArrowUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface ComposerProps {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  busy: boolean;
  className?: string;
}

// Opening the page should not pop up the keyboard on a phone.
const canAutoFocus = window.matchMedia("(hover: hover)").matches;

export const Composer = forwardRef<HTMLDivElement, ComposerProps>(
  ({ value, onChange, onSend, busy, className }, ref) => {
    const inputRef = useRef<HTMLTextAreaElement>(null);

    function submit() {
      if (value.trim() && !busy) onSend();
      else inputRef.current?.focus();
    }

    function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
      if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
        e.preventDefault();
        submit();
      }
    }

    return (
      <div
        ref={ref}
        className={cn("ask-box flex items-end gap-2 p-2", className)}
      >
        <textarea
          ref={inputRef}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          aria-label="Your question"
          placeholder="Ask a question"
          rows={1}
          autoFocus={canAutoFocus}
          className="max-h-44 min-h-12 flex-1 resize-none bg-transparent px-3 py-2.5 text-lg leading-7 !outline-none [field-sizing:content] placeholder:text-muted-foreground"
        />
        <Button size="icon" aria-label="Ask" onClick={submit} disabled={busy}>
          <ArrowUp className="h-5 w-5" strokeWidth={2.5} />
        </Button>
      </div>
    );
  },
);
Composer.displayName = "Composer";
