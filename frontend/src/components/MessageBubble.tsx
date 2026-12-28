import { useMemo, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import type { ChatMessage } from "@/chat/types";
import { Spinner } from "@/components/ui/spinner";
import { CITE_PREFIX, findSource, linkCitations } from "@/lib/sources";
import { colourSql } from "@/lib/sql";
import { cn } from "@/lib/utils";
import { CodeBlock } from "./CodeBlock";
import { HowAnswered, Query, Sources } from "./Evidence";
import { SqlApprovalCard } from "./SqlApprovalCard";

interface MessageBubbleProps {
  message: ChatMessage;
  isFirst: boolean;
  onApproveSql: (queryId: string, approved: boolean) => Promise<void>;
}

// Below this the answer gets a note asking the reader to check the sources.
const WEAK_CONFIDENCE = 0.6;

const BUBBLE = "w-fit max-w-full rounded-[1.4rem] rounded-bl-md bg-bubble px-5 py-4";

type Panel = { name: "sources"; only?: string } | { name: "query" } | { name: "how" } | null;

export function MessageBubble({ message, isFirst, onApproveSql }: MessageBubbleProps) {
  const [panel, setPanel] = useState<Panel>(null);
  const response = message.role === "assistant" ? message.response : null;

  const components = useMemo<Components>(
    () => ({
      pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
      code: ({ className, children }) => (
        <code>{className === "language-sql" ? colourSql(String(children)) : children}</code>
      ),
      a: ({ href = "", children }) => {
        if (!href.startsWith(CITE_PREFIX)) {
          return (
            <a href={href} target="_blank" rel="noopener noreferrer" className="font-medium underline underline-offset-4">
              {children}
            </a>
          );
        }
        const cited = decodeURIComponent(href.slice(CITE_PREFIX.length));
        const source = response ? findSource(cited, response.sources) : undefined;
        return (
          <button
            type="button"
            disabled={!source}
            onClick={() =>
              setPanel((p) => (p?.name === "sources" && p.only === source ? null : { name: "sources", only: source }))
            }
            className="mx-0.5 whitespace-nowrap rounded-md bg-marker px-1.5 py-0.5 align-baseline text-[0.8125rem] font-semibold leading-5 text-marker-foreground transition enabled:hover:brightness-95"
          >
            {children}
          </button>
        );
      },
    }),
    [response],
  );

  if (message.role === "user") {
    return (
      <p
        data-question
        className={cn(
          "max-w-[85%] self-end whitespace-pre-wrap rounded-[1.4rem] rounded-br-md bg-foreground px-5 py-3 text-lg font-medium leading-snug text-background [overflow-wrap:anywhere] sm:max-w-[70%]",
          // the first question arrives from the ask box instead
          !isFirst && "mt-8",
          !isFirst && !message.saved && "ask-in",
        )}
      >
        {message.text}
      </p>
    );
  }

  const { error, streamedText } = message;

  if (error) {
    return (
      <p role="alert" className={cn(BUBBLE, "self-start font-medium text-destructive")}>
        {error}
      </p>
    );
  }

  const text = response ? response.answer || "No answer came back. Try asking again." : streamedText;

  if (!text && !response) {
    return (
      <p role="status" className="self-start px-2 py-3 text-muted-foreground">
        <Spinner />
        <span className="sr-only">Working on the answer</span>
      </p>
    );
  }

  if (response?.pending_sql) {
    const { pending_sql } = response;
    return (
      <div className={cn(BUBBLE, "self-start sm:max-w-[44rem]")}>
        <SqlApprovalCard block={pending_sql} onDecision={(ok) => onApproveSql(pending_sql.query_id, ok)} />
      </div>
    );
  }

  // A greeting or a refusal has no answer to explain.
  const isAnswer = response && !["chitchat", "off_topic"].includes(response.metadata.route);
  const isWeak = isAnswer && response.metadata.route === "rag" && response.confidence < WEAK_CONFIDENCE;
  const sql = response?.metadata.route === "sql" ? response.metadata.executed_sql : null;
  const count = response?.sources.length ?? 0;

  const tabs: { label: string; panel: NonNullable<Panel> }[] = [];
  if (sql) tabs.push({ label: "Query", panel: { name: "query" } });
  else if (count > 0) tabs.push({ label: count === 1 ? "1 source" : `${count} sources`, panel: { name: "sources" } });
  tabs.push({ label: "How this was answered", panel: { name: "how" } });

  return (
    <div className="w-full max-w-[44rem] space-y-3 self-start">
      <div className={cn(BUBBLE, "prose-chat text-[1.0625rem]")}>
        <Markdown components={components}>{linkCitations(text ?? "", !response)}</Markdown>
      </div>
      {isWeak && !response.metadata.crag_triggered && (
        <p className="px-1 text-muted-foreground">
          The sources only partly cover this question, so check them before relying on it.
        </p>
      )}
      {isAnswer && (
        <div className="flex gap-1">
          {tabs.map(({ label, panel: target }) => {
            const open = panel?.name === target.name;
            return (
              <button
                key={label}
                type="button"
                aria-expanded={open}
                onClick={() => setPanel(open ? null : target)}
                className={cn(
                  "rounded-lg px-3 py-1.5 text-[0.9375rem] font-medium transition-colors hover:bg-bubble hover:text-foreground",
                  open ? "bg-bubble text-foreground" : "text-muted-foreground",
                )}
              >
                {label}
              </button>
            );
          })}
        </div>
      )}
      {response && panel?.name === "sources" && <Sources response={response} only={panel.only} />}
      {sql && panel?.name === "query" && <Query sql={sql} />}
      {response && panel?.name === "how" && <HowAnswered response={response} />}
    </div>
  );
}
