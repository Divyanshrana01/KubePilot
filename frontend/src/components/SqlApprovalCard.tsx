import { useState } from "react";
import type { PendingSQLBlock } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { CodeBlock } from "./CodeBlock";

interface SqlApprovalCardProps {
  block: PendingSQLBlock;
  onDecision: (approved: boolean) => Promise<void>;
}

// Human-in-the-loop gate: the backend paused the LangGraph run with interrupt() and handed
// us the generated SQL. Nothing runs against the database until the user approves here.
export function SqlApprovalCard({ block, onDecision }: SqlApprovalCardProps) {
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);

  async function decide(approved: boolean) {
    setBusy(approved ? "approve" : "reject");
    try {
      await onDecision(approved);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-xl font-bold">Run this query?</h2>
        {block.explanation && <p className="mt-1.5 leading-relaxed">{block.explanation}</p>}
      </div>
      <CodeBlock>{block.sql}</CodeBlock>
      <div className="flex gap-2">
        <Button disabled={busy !== null} onClick={() => decide(true)}>
          {busy === "approve" && <Spinner />}
          Run query
        </Button>
        <Button variant="ghost" disabled={busy !== null} onClick={() => decide(false)}>
          {busy === "reject" && <Spinner />}
          Don&rsquo;t run
        </Button>
      </div>
    </div>
  );
}
