import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, ApiError, queryStream } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import type { ChatSummary } from "@/api/types";
import type { AssistantMessage, ChatMessage } from "@/chat/types";
import { Button } from "@/components/ui/button";
import { ChatList } from "./ChatList";
import { Composer } from "./Composer";
import { Header } from "./Header";
import { MessageBubble } from "./MessageBubble";
import { Welcome } from "./Welcome";

const EXAMPLES = [
  "What is the difference between a liveness probe and a readiness probe?",
  "When should I use a StatefulSet instead of a Deployment?",
  "How many critical incidents started in May 2026?",
];

function newId() {
  return crypto.randomUUID();
}

export function Chat() {
  const { logout } = useAuth();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  // Made here and sent with each question. The server saves the chat with its first answer.
  const [chatId, setChatId] = useState<string>(newId);
  const [chats, setChats] = useState<ChatSummary[] | null>(null);
  const [chatsError, setChatsError] = useState<string | null>(null);
  const drawerRef = useRef<HTMLDialogElement>(null);
  // The opening screen stays mounted until the first question has left it.
  const [welcome, setWelcome] = useState(true);
  const welcomeRef = useRef<HTMLDivElement>(null);
  const welcomeComposerRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const started = messages.length > 0;

  // The first question rises from behind the ask box to its place at the top, while the ask box
  // drops to the bottom of the page.
  useLayoutEffect(() => {
    if (!started || !welcome) return;
    const from = welcomeComposerRef.current?.getBoundingClientRect();
    const bubble = scrollRef.current?.querySelector("[data-question]");
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!from || !bubble || !composerRef.current || !welcomeRef.current || still) {
      setWelcome(false);
      return;
    }
    for (const el of [bubble, composerRef.current]) {
      const to = el.getBoundingClientRect();
      el.animate([{ transform: `translate(${from.right - to.right}px, ${from.top - to.top}px)` }, { transform: "none" }], {
        duration: 560,
        easing: "cubic-bezier(0.6, 0, 0.1, 1)",
      });
    }
    void welcomeRef.current
      .animate([{ opacity: 1 }, { opacity: 0 }], { duration: 180, fill: "both" })
      .finished.then(() => setWelcome(false));
  }, [started, welcome]);

  // Follow the answer as it is written, unless the reader has scrolled up.
  useEffect(() => {
    const el = scrollRef.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  function startOver() {
    drawerRef.current?.close();
    setChatId(newId());
    setMessages([]);
    setInput("");
    setWelcome(true);
  }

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
        if (err.message.startsWith("injection_blocked") || err.status === 422) {
          return "The safety check blocked this question. Try wording it differently.";
        }
        // these carry a raw server error, which means nothing to the person asking
        if (err.status >= 500 && err.status !== 503) {
          return "Something went wrong while answering. Try again in a minute.";
        }
        return err.message;
      }
      return "Can't reach the server. Check that the API is running.";
    },
    [logout],
  );

  useEffect(() => {
    api.chats().then(
      // keep a chat that was started before the list arrived
      (saved) => setChats((now) => [...(now ?? []), ...saved.filter((c) => !now?.some((n) => n.id === c.id))]),
      (err) => setChatsError(handleAuthError(err)),
    );
  }, [handleAuthError]);

  async function openChat(id: string) {
    drawerRef.current?.close();
    if (id === chatId && started) return;
    setBusy(true);
    try {
      const turns = await api.chat(id);
      atBottom.current = true;
      setChatId(id);
      setMessages(
        turns.flatMap((t): ChatMessage[] => [
          { id: `q${t.id}`, role: "user", text: t.question, saved: true },
          { id: `a${t.id}`, role: "assistant", response: t.response },
        ]),
      );
      setInput("");
      setWelcome(false);
      setChatsError(null);
    } catch (err) {
      setChatsError(handleAuthError(err));
    } finally {
      setBusy(false);
    }
  }

  async function renameChat(id: string, title: string) {
    try {
      await api.renameChat(id, title);
      setChats((prev) => prev && prev.map((c) => (c.id === id ? { ...c, title } : c)));
      setChatsError(null);
    } catch (err) {
      setChatsError(handleAuthError(err));
    }
  }

  async function deleteChat(id: string) {
    try {
      await api.deleteChat(id);
      setChats((prev) => prev && prev.filter((c) => c.id !== id));
      setChatsError(null);
      if (id === chatId) startOver();
    } catch (err) {
      setChatsError(handleAuthError(err));
    }
  }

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
      atBottom.current = true;

      // The stream stays open after the answer to name the chat, so the next question
      // is allowed as soon as this one is settled.
      let settled = false;
      const settle = (patch: Partial<AssistantMessage>) => {
        if (settled) return;
        settled = true;
        patchMessage(assistantId, patch);
        setBusy(false);
      };

      try {
        await queryStream(
          { question, chat_id: chatId },
          {
            onToken: (text) => appendToken(assistantId, text),
            onDone: (response) => {
              settle({ response });
              // newest first, under its first question until the title arrives
              setChats((prev) => [
                prev?.find((c) => c.id === chatId) ?? { id: chatId, title: question },
                ...(prev ?? []).filter((c) => c.id !== chatId),
              ]);
            },
            onTitle: (title) =>
              setChats((prev) => prev && prev.map((c) => (c.id === chatId ? { ...c, title } : c))),
            onError: (err) => settle({ error: handleAuthError(err) }),
          },
        );
        settle({ error: "The connection closed before the answer was finished. Try again." });
      } catch (err) {
        if (!settled) settle({ error: handleAuthError(err) });
      }
    },
    [busy, chatId, patchMessage, appendToken, handleAuthError],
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

  const actions = (
    <>
      <Button variant="ghost" size="sm" className="lg:hidden" onClick={() => drawerRef.current?.showModal()}>
        Chats
      </Button>
      <Button variant="ghost" size="sm" onClick={logout}>
        Sign out
      </Button>
    </>
  );
  const chatList = (
    <ChatList
      chats={chats}
      error={chatsError}
      activeId={chatId}
      disabled={busy}
      onOpen={(id) => void openChat(id)}
      onNew={startOver}
      onRename={(id, title) => void renameChat(id, title)}
      onDelete={(id) => void deleteChat(id)}
    />
  );
  const composer = { value: input, onChange: setInput, onSend: send, busy };

  return (
    <div className="flex h-dvh">
      <aside className="hidden w-64 shrink-0 border-r lg:block">{chatList}</aside>
      {/* the same list on a small screen, as a drawer */}
      <dialog
        ref={drawerRef}
        aria-label="Your chats"
        onClick={(e) => e.target === e.currentTarget && e.currentTarget.close()}
        className="m-0 h-dvh max-h-none w-72 bg-background text-foreground backdrop:bg-black/40"
      >
        {chatList}
      </dialog>

      <div className="relative min-w-0 flex-1">
        {welcome && (
          <Welcome ref={welcomeRef} actions={actions}>
            <Composer ref={welcomeComposerRef} {...composer} />
            <ul className="mt-9 grid gap-x-6 gap-y-4 sm:grid-cols-3">
              {EXAMPLES.map((example) => (
                <li key={example} className="border-t-2 border-border pt-3 transition-colors hover:border-marker">
                  <button
                    type="button"
                    onClick={() => void runQuery(example)}
                    className="w-full text-left font-medium leading-snug"
                  >
                    {example}
                  </button>
                </li>
              ))}
            </ul>
          </Welcome>
        )}

        {started && (
          <div className="flex h-full flex-col">
            <Header>{actions}</Header>
            <div
              ref={scrollRef}
              onScroll={(e) => {
                const el = e.currentTarget;
                atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
              }}
              className="min-h-0 flex-1 overflow-y-auto [mask-image:linear-gradient(transparent,black_1.25rem)]"
            >
              <main className="mx-auto flex w-full max-w-4xl flex-col gap-4 px-5 py-6 sm:px-8">
                {messages.map((m, i) => (
                  <MessageBubble key={m.id} message={m} isFirst={i === 0} onApproveSql={approveSql} />
                ))}
              </main>
            </div>
            <div className="mx-auto w-full max-w-4xl px-5 pb-5 pt-2 sm:px-8">
              <Composer ref={composerRef} {...composer} className="relative z-40" />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
