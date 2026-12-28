import { useState } from "react";
import { Ellipsis, Plus } from "lucide-react";
import type { ChatSummary } from "@/api/types";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface ChatListProps {
  // null until the list has loaded
  chats: ChatSummary[] | null;
  error: string | null;
  activeId: string;
  disabled: boolean;
  onOpen: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
}

const ROW = "w-full rounded-lg px-3 py-2 text-left font-medium transition-colors hover:bg-bubble disabled:opacity-60";

export function ChatList({ chats, error, activeId, disabled, onOpen, onNew, onRename, onDelete }: ChatListProps) {
  // The one chat being changed, and how far along that is.
  const [edit, setEdit] = useState<{ id: string; step: "menu" | "rename" | "delete" } | null>(null);

  return (
    <nav
      aria-label="Your chats"
      className="flex h-full flex-col gap-3 px-3 py-4"
      onKeyDown={(e) => {
        if (e.key !== "Escape" || !edit) return;
        e.preventDefault(); // close this, not the drawer around it
        setEdit(null);
      }}
    >
      <button type="button" onClick={onNew} disabled={disabled} className={cn(ROW, "flex items-center gap-2")}>
        <Plus className="h-4 w-4" strokeWidth={2.5} />
        New chat
      </button>
      {error && (
        <p role="alert" className="px-3 text-[0.9375rem] text-destructive">
          {error}
        </p>
      )}
      {!error && chats?.length === 0 && (
        <p className="px-3 text-[0.9375rem] leading-snug text-muted-foreground">Your chats will be saved here.</p>
      )}
      <ul className="-mx-1 min-h-0 flex-1 space-y-0.5 overflow-y-auto px-1 py-0.5">
        {chats?.map(({ id, title }) => {
          const step = edit?.id === id ? edit.step : null;
          if (step === "rename") {
            return (
              <li key={id}>
                <input
                  autoFocus
                  aria-label="Chat title"
                  defaultValue={title}
                  maxLength={80}
                  onFocus={(e) => e.currentTarget.select()}
                  // leaving the field saves, so Enter only has to leave it, and Escape puts the title back first
                  onKeyDown={(e) => {
                    if (e.key === "Escape") e.currentTarget.value = title;
                    if (e.key === "Escape" || (e.key === "Enter" && !e.nativeEvent.isComposing)) e.currentTarget.blur();
                  }}
                  onBlur={(e) => {
                    const next = e.currentTarget.value.trim();
                    setEdit(null);
                    if (next && next !== title) onRename(id, next);
                  }}
                  className="w-full rounded-lg border-2 border-foreground bg-background px-2.5 py-1.5 text-[0.9375rem] font-medium !outline-none"
                />
              </li>
            );
          }
          return (
            <li key={id} className={cn("group rounded-lg", (id === activeId || step) && "bg-bubble")}>
              <div className="relative">
                <button
                  type="button"
                  aria-current={id === activeId || undefined}
                  disabled={disabled}
                  onClick={() => onOpen(id)}
                  className={cn(ROW, "pr-9 text-[0.9375rem] leading-snug")}
                >
                  <span className="line-clamp-2">{title}</span>
                </button>
                <button
                  type="button"
                  aria-label={`Rename or delete ${title}`}
                  aria-expanded={step !== null}
                  disabled={disabled}
                  onClick={() => setEdit(step ? null : { id, step: "menu" })}
                  className={cn(
                    "absolute right-1.5 top-1.5 rounded-md p-1.5 text-muted-foreground hover:text-foreground focus-visible:opacity-100 disabled:invisible group-hover:opacity-100 [@media(hover:none)]:opacity-100",
                    !step && "opacity-0",
                  )}
                >
                  <Ellipsis className="h-4 w-4" />
                </button>
              </div>
              {step === "menu" && (
                <div className="flex gap-1 px-1.5 pb-1.5">
                  <Button variant="ghost" size="sm" className="px-2" onClick={() => setEdit({ id, step: "rename" })}>
                    Rename
                  </Button>
                  <Button variant="ghost" size="sm" className="px-2" onClick={() => setEdit({ id, step: "delete" })}>
                    Delete
                  </Button>
                </div>
              )}
              {step === "delete" && (
                <div className="px-1.5 pb-1.5">
                  <p className="px-2 text-sm text-muted-foreground">This can&rsquo;t be undone.</p>
                  <div className="flex gap-1">
                    <Button
                      variant="ghost"
                      size="sm"
                      autoFocus
                      disabled={disabled}
                      className="px-2 text-destructive"
                      onClick={() => {
                        setEdit(null);
                        onDelete(id);
                      }}
                    >
                      Delete chat
                    </Button>
                    <Button variant="ghost" size="sm" className="px-2" onClick={() => setEdit(null)}>
                      Keep it
                    </Button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
