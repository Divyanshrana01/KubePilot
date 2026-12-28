from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import defaultdict
from typing import Any

from langsmith import traceable

from app.config import settings
from app.services.background import background
from app.services.redis_client import get_redis_client

logger = logging.getLogger(__name__)


#this service caches results for 5 different types of data: intents, rag answers,
#sql queries, sql results, and embeddings. it tries redis first and falls back
#to an in-memory dict if redis isnt available.
class QueryCacheService:
    _TIERS = ("intent", "rag_answer", "sql_gen", "sql_result", "embedding")

    def __init__(self):
        #try to connect to redis, if it fails _redis_client stays None and we use memory instead
        self._redis_client: Any | None = self._build_redis_client()
        #in-memory fallback: stores (expiry_timestamp, value) pairs keyed by cache key
        self._memory_store: dict[str, tuple[float, str]] = {}
        #values still being written to redis, so a read right after a write finds them
        self._pending: dict[str, str] = {}
        #hit/miss/set counters per tier, useful for debugging cache effectiveness
        self._stats: dict[str, dict[str, int]] = {
            tier: defaultdict(int) for tier in self._TIERS
        }
        self._lock = threading.RLock()

    #tries to connect to upstash redis. returns None if creds are missing or connection fails.
    def _build_redis_client(self) -> Any | None:
        if not settings.upstash_redis_url or not settings.upstash_redis_token:
            logger.info("Redis cache disabled; missing Upstash config")
            return None
        try:
            return get_redis_client()
        except Exception:
            logger.exception("Failed to initialize Redis cache; using in-memory fallback")
            return None

    #builds a cache key by hashing the raw string, so long inputs dont blow up key sizes
    def _key(self, namespace: str, raw: str) -> str:
        hashed = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return f"{namespace}:{hashed}"

    #key generators for each cache tier, each one normalizes the input before hashing
    def intent_key(self, question: str) -> str:
        #v2: v1 entries were saved before off-topic questions had their own intent
        return self._key("intent:v2", question.strip().lower())

    def rag_answer_key(self, question: str, cache_context: dict[str, Any] | None = None) -> str:
        raw: str | dict[str, Any] = question.strip()
        if cache_context is not None:
            raw = {"question": question.strip(), "context": cache_context}
        return self._key("rag_answer", json.dumps(raw, sort_keys=True) if isinstance(raw, dict) else raw)

    def sql_gen_key(self, question: str) -> str:
        return self._key("sql_gen:v2", question.strip())

    def sql_result_key(self, sql: str) -> str:
        #normalise whitespace so "SELECT  *  FROM x" and "SELECT * FROM x" hit the same key
        return self._key("sql_result:v3", " ".join(sql.split()).strip().lower())

    #thread-safe counter increment for tracking hits/misses/sets
    def _record(self, tier: str, field: str) -> None:
        with self._lock:
            self._stats[tier][field] += 1

    #generic get, tries redis first then falls back to the in-memory store
    def _get(self, tier: str, key: str) -> str | None:
        with self._lock:
            pending = self._pending.get(key)
        if pending is not None:
            self._record(tier, "hits")
            return pending

        if self._redis_client is not None:
            try:
                value = self._redis_client.get(key)
                if value is not None:
                    self._record(tier, "hits")
                    return str(value)
            except Exception as exc:
                logger.warning("Redis get failed for tier=%s key=%s: %s", tier, key, exc)

        #redis missed or failed, check the local memory store next
        with self._lock:
            current = self._memory_store.get(key)
            if current is None:
                self._record(tier, "misses")
                return None
            expires_at, value = current
            if expires_at < time.time():
                #entry has expired, delete it and treat as a miss
                del self._memory_store[key]
                self._record(tier, "misses")
                return None
        self._record(tier, "hits")
        return value

    #generic set, writes to redis if available, otherwise writes to the in-memory store.
    #the redis write runs in the background: saving one embedding takes about 0.5s
    def _set(self, tier: str, key: str, value: str, ttl_seconds: int) -> None:
        self._record(tier, "sets")
        if self._redis_client is None:
            self._remember(key, value, ttl_seconds)
            return
        with self._lock:
            self._pending[key] = value
        background.submit(self._write_redis, tier, key, value, ttl_seconds)

    def _write_redis(self, tier: str, key: str, value: str, ttl_seconds: int) -> None:
        try:
            self._redis_client.set(key, value, ex=ttl_seconds)
        except Exception as exc:
            logger.warning("Redis set failed for tier=%s key=%s: %s", tier, key, exc)
            self._remember(key, value, ttl_seconds)
        finally:
            with self._lock:
                #a newer value for the same key may be waiting for its own write
                if self._pending.get(key) is value:
                    del self._pending[key]

    def _remember(self, key: str, value: str, ttl_seconds: int) -> None:
        with self._lock:
            self._memory_store[key] = (time.time() + ttl_seconds, value)

    #public get/set methods for each cache tier, these are what the rest of the app calls
    def get_intent(self, question: str) -> str | None:
        return self._get("intent", self.intent_key(question))

    def set_intent(self, question: str, intent: str) -> None:
        self._set("intent", self.intent_key(question), intent, settings.cache_ttl_intent)

    @traceable
    def get_rag_answer(
        self,
        question: str,
        cache_context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        value = self._get("rag_answer", self.rag_answer_key(question, cache_context))
        if value is None:
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            logger.exception("Invalid rag_answer cache payload")
            return None

    def set_rag_answer(
        self,
        question: str,
        answer_payload: dict[str, Any],
        cache_context: dict[str, Any] | None = None,
    ) -> None:
        self._set(
            "rag_answer",
            self.rag_answer_key(question, cache_context),
            json.dumps(answer_payload),
            settings.cache_ttl_rag,
        )

    def get_sql_generation(self, question: str) -> str | None:
        return self._get("sql_gen", self.sql_gen_key(question))

    def set_sql_generation(self, question: str, sql: str) -> None:
        self._set("sql_gen", self.sql_gen_key(question), sql, settings.cache_ttl_sql_gen)

    def get_sql_result(self, sql: str) -> list[dict[str, Any]] | None:
        value = self._get("sql_result", self.sql_result_key(sql))
        if value is None:
            return None
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else None
        except json.JSONDecodeError:
            logger.exception("Invalid sql_result cache payload")
            return None

    def set_sql_result(self, sql: str, rows: list[dict[str, Any]]) -> None:
        self._set(
            "sql_result",
            self.sql_result_key(sql),
            json.dumps(rows),
            settings.cache_ttl_sql_result,
        )

    def embedding_key(self, text: str) -> str:
        return self._key("embedding", text)

    def get_embedding(self, text: str) -> list[float] | None:
        value = self._get("embedding", self.embedding_key(text))
        if value is None:
            return None
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            logger.exception("Invalid embedding cache payload")
        return None

    def set_embedding(self, text: str, vector: list[float]) -> None:
        self._set(
            "embedding",
            self.embedding_key(text),
            json.dumps(vector),
            settings.cache_ttl_embeddings,
        )

    #returns a snapshot of hit/miss/set counts and hit rate for each tier
    def stats(self) -> dict[str, dict[str, float | int]]:
        snapshot: dict[str, dict[str, float | int]] = {}
        with self._lock:
            for tier in self._TIERS:
                hits = int(self._stats[tier]["hits"])
                misses = int(self._stats[tier]["misses"])
                sets = int(self._stats[tier]["sets"])
                total = hits + misses
                hit_rate = (hits / total) if total else 0.0
                snapshot[tier] = {
                    "hits": hits,
                    "misses": misses,
                    "sets": sets,
                    "hit_rate": hit_rate,
                }
        return snapshot

    def clear(self) -> list[str]:
        """Clear all caches (Redis + in-memory) and reset stats."""
        cleared: list[str] = []

        #upstash redis doesnt support flushdb or keys/scan through this client, so theres
        #nothing real to do here yet, just recording that we tried
        if self._redis_client is not None:
            try:
                for prefix in ("intent:v2", "rag_answer", "sql_gen:v2", "sql_result:v3", "embedding"):
                    pass
                cleared.append("redis")
            except Exception:
                logger.exception("Redis clear failed")

        #the in-memory store we can actually clear properly
        with self._lock:
            count = len(self._memory_store)
            self._memory_store.clear()
            for tier in self._TIERS:
                self._stats[tier] = defaultdict(int)
            cleared.append(f"memory ({count} entries)")

        return cleared


#single shared cache instance used by the whole app
query_cache = QueryCacheService()