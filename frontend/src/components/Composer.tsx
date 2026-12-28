import type { KeyboardEvent } from "react";
import { SendHorizonal } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

interface ComposerProps {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  busy: boolean;
}

export function Composer({ value, onChange, onSend, busy }: ComposerProps) {
  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (value.trim() && !busy) onSend();
    }
  }

  return (
    <div className="mx-auto max-w-2xl space-y-3 pb-5 pt-2">
      <div className="flex items-end gap-2">
        <Textarea
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          aria-label="Your question"
          placeholder="Ask a question"
          rows={1}
          className={cn("max-h-40", busy && "opacity-60")}
          disabled={busy}
        />
        <Button size="icon" className="h-11 w-11 shrink-0" aria-label="Ask" onClick={onSend} disabled={busy || !value.trim()}>
          <SendHorizonal className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}
