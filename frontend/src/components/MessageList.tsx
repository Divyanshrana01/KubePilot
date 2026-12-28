import { useEffect, useRef } from "react";
import type { ChatMessage } from "@/chat/types";
import { MessageBubble } from "./MessageBubble";

interface MessageListProps {
  messages: ChatMessage[];
  busy: boolean;
  onAsk: (question: string) => void;
  onApproveSql: (queryId: string, approved: boolean) => Promise<void>;
}

const EXAMPLES = [
  "What is the difference between a liveness probe and a readiness probe?",
  "When should I use a StatefulSet instead of a Deployment?",
  "How many critical incidents started in May 2026?",
];

export function MessageList({
  messages,
  busy,
  onAsk,
  onApproveSql,
}: MessageListProps) {
  const endRef = useRef<HTMLDivElement>(null);

  // Keep the latest message in view as the conversation grows.
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  if (messages.length === 0) {
    return (
      <div>
        <h1 className="font-display text-4xl font-bold leading-tight sm:text-5xl">
          Ask about your cluster
        </h1>
        <ul className="mt-6 space-y-1">
          {EXAMPLES.map((example) => (
            <li key={example}>
              <button
                type="button"
                disabled={busy}
                onClick={() => onAsk(example)}
                className="rounded-sm py-1.5 text-left text-lg text-muted-foreground underline-offset-4 hover:text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {example}
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      {messages.map((m) => (
        <MessageBubble
          key={m.id}
          message={m}
          onApproveSql={onApproveSql}
        />
      ))}
      <div ref={endRef} />
    </div>
  );
}
