import type { ChatResponse } from "@/api/types";

export interface UserMessage {
  id: string;
  role: "user";
  text: string;
  // loaded from a saved chat, so it doesn't animate in
  saved?: boolean;
}

export interface AssistantMessage {
  id: string;
  role: "assistant";
  // null while the request is in flight; populated once the backend responds.
  response: ChatResponse | null;
  error?: string;
  // streaming UI state, populated as SSE events arrive (cleared once `response` is set):
  streamedText?: string; // answer text accumulated token-by-token during generation
}

export type ChatMessage = UserMessage | AssistantMessage;
