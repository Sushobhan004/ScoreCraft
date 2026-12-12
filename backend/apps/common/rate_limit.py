import time
from django.core.cache import cache


def check_rate_limit(bucket: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    """
    Fixed-window counter rate limiter backed by Django cache (Redis in production).
    Returns (allowed, retry_after_seconds).
    """
    now = int(time.time())
    window_id = now // window_seconds
    cache_key = f"rl:{bucket}:{window_id}"
    added = cache.add(cache_key, 1, timeout=window_seconds)
    if added:
        return True, 0
    try:
        current = cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=window_seconds)
        return True, 0
    if current > limit:
        retry_after = window_seconds - (now % window_seconds)
        return False, max(retry_after, 1)
    return True, 0
