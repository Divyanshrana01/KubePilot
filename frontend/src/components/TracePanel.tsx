import type { ChatResponse } from "@/api/types";

// The numbers behind one answer. Steps that did not run are left out.
export function TracePanel({ response }: { response: ChatResponse }) {
  const { metadata: m } = response;
  const rows: [string, string | number | null | undefined | false][] = [
    ["Answered from", response.cache_hit ? "Cache" : m.route === "sql" ? "Database" : "Documents"],
    ["Confidence", `${Math.round(response.confidence * 100)}%`],
    ["Relevance of the passages", m.crag_relevance_score?.toFixed(2)],
    ["Searched the web", m.crag_relevance_score != null && (m.crag_triggered ? "Yes" : "No")],
  ];

  return (
    <dl className="max-w-md space-y-1">
      {rows.map(
        ([label, value]) =>
          value && (
            <div key={label} className="flex justify-between gap-6">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="text-right font-medium">{value}</dd>
            </div>
          ),
      )}
    </dl>
  );
}
