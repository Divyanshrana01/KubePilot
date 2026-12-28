// These types mirror the Pydantic models in app/models.py. Keep them in sync with the
// backend — or, later, generate this file from the FastAPI /openapi.json (openapi-typescript).

export interface QueryRequest {
  question: string;
  // the saved chat this question belongs to
  chat_id?: string;
}

export interface ChatSummary {
  id: string;
  title: string;
}

export interface SavedTurn {
  id: number;
  question: string;
  response: ChatResponse;
}

export interface RetrievedChunkPreview {
  text: string;
  source: string;
  score: number;
}

export interface ResponseMetadata {
  route: string;
  retrieved_chunks: RetrievedChunkPreview[];
  cache_hit: boolean;
  crag_triggered: boolean;
  crag_relevance_score: number | null;
  reflection_iterations: number;
  reflection_score: number | null;
  refined_question: string | null;
  executed_sql: string | null;
}

export interface PendingSQLBlock {
  sql: string;
  query_id: string;
  explanation: string;
}

export interface ChatResponse {
  answer: string;
  sources: string[];
  confidence: number;
  pending_sql: PendingSQLBlock | null;
  cache_hit: boolean;
  metadata: ResponseMetadata;
}

export interface SQLApprovalRequest {
  query_id: string;
  approved: boolean;
}

export interface AuthResponse {
  token: string;
}
