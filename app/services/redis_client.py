import httpx
from upstash_redis import Redis

from app.config import settings

_client: Redis | None = None


#one client for the whole app, so the rate limiter, token budget and cache share a connection
#instead of each opening its own on every question
def get_redis_client() -> Redis:
    global _client
    if _client is None:
        client = Redis(
            url=settings.upstash_redis_url,
            token=settings.upstash_redis_token,
            rest_retries=0,  #callers fail open; the default sleeps 3s before retrying
        )
        #upstash offers no option for these: it never times out, and drops idle connections after 5s
        client._http._client = httpx.Client(timeout=5.0, limits=httpx.Limits(keepalive_expiry=120))
        _client = client
    return _client
