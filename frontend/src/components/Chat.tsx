import { useCallback, useState } from "react";
import { LogOut } from "lucide-react";
import { api, ApiError, queryStream } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import type { AssistantMessage, ChatMessage } from "@/chat/types";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Composer } from "./Composer";
import { Header } from "./Header";
import { MessageList } from "./MessageList";

function newId() {
  return crypto.randomUUID();
}

export function Chat() {
  const { logout } = useAuth();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);

  // Replace a single assistant message in place (used when a request resolves).
  const patchMessage = useCallback((id: string, patch: Partial<AssistantMessage>) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === id && m.role === "assistant" ? { ...m, ...patch } : m)),
    );
  }, []);

  // Append a streamed token to an assistant message's running text.
  const appendToken = useCallback((id: string, text: string) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === id && m.role === "assistant"
          ? { ...m, streamedText: (m.streamedText ?? "") + text }
          : m,
      ),
    );
  }, []);

  const handleAuthError = useCallback(
    (err: unknown): string => {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          logout();
          return "Your session expired. Please sign in again.";
        }
        return err.message;
      }
      return "Network error — is the API running?";
    },
    [logout],
  );

  const runQuery = useCallback(
    async (question: string) => {
      if (!question || busy) return;

      const userMsg: ChatMessage = { id: newId(), role: "user", text: question };
      const assistantId = newId();
      const assistantMsg: AssistantMessage = {
        id: assistantId,
        role: "assistant",
        response: null,
        streamedText: "",
      };
      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      setBusy(true);

      try {
        await queryStream(
          { question },
          {
            onToken: (text) => appendToken(assistantId, text),
            onDone: (response) => {
              patchMessage(assistantId, { response });
            },
            onError: (err) =>
              patchMessage(assistantId, { error: handleAuthError(err) }),
          },
        );
      } catch (err) {
        patchMessage(assistantId, { error: handleAuthError(err) });
      } finally {
        setBusy(false);
      }
    },
    [busy, patchMessage, appendToken, handleAuthError],
  );

  const send = useCallback(() => {
    const question = input.trim();
    if (!question || busy) return;
    setInput("");
    void runQuery(question);
  }, [input, busy, runQuery]);

  // Resume the paused graph run after the user approves/rejects the generated SQL.
  const approveSql = useCallback(
    async (queryId: string, approved: boolean) => {
      // Find the assistant message currently showing this pending SQL block.
      const target = messages.find(
        (m): m is AssistantMessage =>
          m.role === "assistant" && m.response?.pending_sql?.query_id === queryId,
      );
      try {
        const response = await api.approveSql({ query_id: queryId, approved });
        if (target) {
          patchMessage(target.id, { response });
        }
      } catch (err) {
        if (target) patchMessage(target.id, { error: handleAuthError(err) });
      }
    },
    [messages, patchMessage, handleAuthError],
  );

  return (
    <div className="flex h-dvh flex-col">
      <Header>
        <Button variant="ghost" size="sm" onClick={logout}>
          <LogOut className="h-4 w-4" />
          Sign out
        </Button>
      </Header>

      <main className="flex min-h-0 flex-1 flex-col">
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 sm:px-6">
          <div className={cn("mx-auto w-full max-w-2xl py-6", messages.length === 0 && "my-auto")}>
            <MessageList
              messages={messages}
              busy={busy}
              onAsk={(question) => void runQuery(question)}
              onApproveSql={approveSql}
            />
          </div>
        </div>
        <div className="px-4 sm:px-6">
          <Composer
            value={input}
            onChange={setInput}
            onSend={send}
            busy={busy}
          />
        </div>
      </main>
    </div>
  );
}
