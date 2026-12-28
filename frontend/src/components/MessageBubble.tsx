import { useState, type ReactNode } from "react";
import Markdown from "react-markdown";
import { ExternalLink } from "lucide-react";
import type { ChatResponse } from "@/api/types";
import type { ChatMessage } from "@/chat/types";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/utils";
import { SqlApprovalCard } from "./SqlApprovalCard";
import { TracePanel } from "./TracePanel";

interface MessageBubbleProps {
  message: ChatMessage;
  onApproveSql: (queryId: string, approved: boolean) => Promise<void>;
}

// Below this the answer gets a note asking the reader to check the sources.
const WEAK_CONFIDENCE = 0.6;

// A source string is rendered as a real link when it looks like a URL (e.g. web-search
// fallback results), otherwise as plain text (local document / table names aren't links).
function SourceLabel({ source }: { source: string }) {
  const isUrl = /^https?:\/\//i.test(source);
  if (isUrl) {
    return (
      <a
        href={source}
        target="_blank"
        rel="noopener noreferrer"
        title={source}
        className="inline-flex min-w-0 items-center gap-1 truncate text-base font-medium text-primary hover:underline"
      >
        <span className="truncate">{source}</span>
        <ExternalLink className="h-3 w-3 shrink-0" />
      </a>
    );
  }
  return (
    <span className="truncate text-base font-medium" title={source}>
      {source}
    </span>
  );
}

// The passages the answer was grounded on, or just the source names when there are none.
function Sources({ response }: { response: ChatResponse }) {
  const chunks = response.metadata.retrieved_chunks;
  return (
    <ul className="space-y-3">
      {chunks.length > 0
        ? chunks.map((c, i) => (
            <li key={i}>
              <div className="flex items-center justify-between gap-4">
                <SourceLabel source={c.source || "unknown"} />
                <span className="text-muted-foreground">{c.score.toFixed(2)}</span>
              </div>
              <p className="line-clamp-2 text-muted-foreground">{c.text}</p>
            </li>
          ))
        : response.sources.map((s, i) => (
            <li key={i} className="flex">
              <SourceLabel source={s} />
            </li>
          ))}
    </ul>
  );
}

// Everything beyond the answer itself stays closed until asked for, one panel at a time.
function AnswerExtras({ response }: { response: ChatResponse }) {
  const [open, setOpen] = useState<string | null>(null);
  const { route, executed_sql } = response.metadata;
  const count = response.sources.length;

  const panels: [string, ReactNode][] = [];
  if (route === "sql" && executed_sql) {
    panels.push([
      "SQL query",
      <pre className="whitespace-pre-wrap text-sm leading-relaxed">
        <code>{executed_sql}</code>
      </pre>,
    ]);
  } else if (count > 0) {
    panels.push([`${count} source${count === 1 ? "" : "s"}`, <Sources response={response} />]);
  }
  panels.push(["Details", <TracePanel response={response} />]);

  return (
    <div className="space-y-3">
      <div className="flex gap-5">
        {panels.map(([label]) => (
          <button
            key={label}
            type="button"
            aria-expanded={open === label}
            onClick={() => setOpen(open === label ? null : label)}
            className={cn(
              "rounded-sm py-1 underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              open === label ? "text-foreground underline" : "text-muted-foreground",
            )}
          >
            {label}
          </button>
        ))}
      </div>
      {panels.find(([label]) => label === open)?.[1]}
    </div>
  );
}

export function MessageBubble({ message, onApproveSql }: MessageBubbleProps) {
  if (message.role === "user") {
    return (
      <p className="mt-6 max-w-[80%] self-end whitespace-pre-wrap rounded-2xl rounded-br-sm bg-primary px-4 py-2.5 text-primary-foreground [overflow-wrap:anywhere] first:mt-0">
        {message.text}
      </p>
    );
  }

  const { response, error, streamedText } = message;

  if (error) {
    return (
      <p role="alert" className="max-w-[90%] self-start text-destructive">
        {error}
      </p>
    );
  }

  const text = response ? response.answer || "_(empty answer)_" : streamedText;
  // A greeting or a query still waiting for approval has no answer to explain or improve.
  const isAnswer = response && !response.pending_sql && response.metadata.route !== "chitchat";
  const isWeak = isAnswer && response.metadata.route === "rag" && response.confidence < WEAK_CONFIDENCE;

  return (
    <div className="w-full max-w-[90%] space-y-3 self-start">
      {!text && !response && (
        <p role="status" className="py-2 text-primary">
          <Spinner />
          <span className="sr-only">Working on the answer</span>
        </p>
      )}
      {response?.pending_sql ? (
        <SqlApprovalCard
          block={response.pending_sql}
          onDecision={(approved) => onApproveSql(response.pending_sql!.query_id, approved)}
        />
      ) : (
        text && (
          <div className="prose-chat w-fit rounded-2xl rounded-bl-sm border bg-card px-4 py-3">
            <Markdown>{text}</Markdown>
          </div>
        )
      )}
      {isWeak && (
        <p className="text-muted-foreground">
          The sources only partly cover this question, so check them before relying on it.
        </p>
      )}
      {isAnswer && <AnswerExtras response={response} />}
    </div>
  );
}
