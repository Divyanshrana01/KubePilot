import { useEffect, useRef } from "react";
import { ExternalLink } from "lucide-react";
import type { ChatResponse } from "@/api/types";
import { describeSource } from "@/lib/sources";
import { CodeBlock } from "./CodeBlock";

// Scrolls a panel into view when it opens under the last answer.
function useReveal(key: unknown) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // braces matter: some browsers return a promise here, and React would call it as a cleanup
    ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [key]);
  return ref;
}

// The page text starts with its title twice: "Pods | Kubernetes\nPodsPods are the smallest..."
// A passage cut from the middle of a page starts mid-sentence, so mark it.
function cleanPassage(text: string): string {
  const clean = text.replace(/^(.+) \| Kubernetes\n\1/, "").trim();
  return /^[a-z]/.test(clean) ? `… ${clean}` : clean;
}

// Best matches first; the page itself is one press away for the rest.
const PASSAGES_SHOWN = 2;

// The passages behind an answer, one block per page. `only` narrows it to the page just pressed.
export function Sources({ response, only }: { response: ChatResponse; only?: string }) {
  const ref = useReveal(only);
  const chunks = response.metadata.retrieved_chunks;
  const names = [...new Set([...chunks.map((c) => c.source), ...response.sources])];

  return (
    <div ref={ref} className="unroll scroll-mb-4 space-y-2">
      {names
        .filter((source) => !only || source === only)
        .map((source) => {
          const { name, url } = describeSource(source);
          const passages = chunks.filter((c) => c.source === source).slice(0, PASSAGES_SHOWN);
          return (
            <section key={source} className="rounded-2xl bg-evidence px-5 py-4">
              <h3 className="font-bold">
                {url ? (
                  <a
                    href={url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 underline-offset-4 hover:underline"
                  >
                    {name}
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                ) : (
                  name
                )}
              </h3>
              {passages.map((c, i) => (
                <p key={i} className="mt-2 line-clamp-3 text-[0.9375rem] leading-relaxed">
                  {cleanPassage(c.text)}
                </p>
              ))}
            </section>
          );
        })}
    </div>
  );
}

export function Query({ sql }: { sql: string }) {
  const ref = useReveal(sql);
  return (
    <div ref={ref} className="unroll scroll-mb-4">
      <CodeBlock>{sql}</CodeBlock>
    </div>
  );
}

// One plain sentence on what the app did, instead of a table of internals.
export function HowAnswered({ response }: { response: ChatResponse }) {
  const ref = useReveal(response);
  const { route, crag_triggered, crag_relevance_score: score, refined_question, executed_sql } = response.metadata;
  const graded = score != null ? `The Kubernetes docs scored ${score.toFixed(2)} out of 1 for relevance` : null;

  let text = "This was answered from the Kubernetes docs.";
  if (route === "sql") {
    text = executed_sql
      ? "This came from the incident database, using the query you approved."
      : "No database query was run.";
  } else if (graded) {
    text = crag_triggered
      ? `${graded}, which is too low, so this was answered from a web search.`
      : `${graded}, so this was answered from them without searching the web.`;
  }
  if (response.cache_hit) text += " It had been asked before, so the saved answer was used.";

  if (refined_question) text = `Following on from this chat, your question was read as “${refined_question}” ${text}`;

  return (
    <p ref={ref} className="unroll scroll-mb-4 max-w-[38rem] px-1 leading-relaxed text-muted-foreground">
      {text}
    </p>
  );
}
