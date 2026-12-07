"""Minimal Ollama chat client for recommendations. Standard library only.

The server only ever sends book titles, authors, genres, lengths, descriptions
(for the meaning-search index and one sentence per candidate book) and the
listener's own request text, to the local Ollama container. Nothing here is logged except timing and the
error type, so prompts and listening history never reach the container log.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

MAX_RESPONSE_BYTES = 1024 * 1024
# Models that support Ollama's "think" switch; it's turned off so answers come back fast.
_THINKING_PREFIXES = ("qwen3", "deepseek-r1", "magistral")


class AIUnavailable(Exception):
    """The model could not produce a usable answer; callers fall back to rule-based picks."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a prompt to a different host.
        raise urllib.error.HTTPError(req.full_url, code, "AI redirect refused", headers, fp)


def enabled():
    return config.AI_PROVIDER == "ollama"


def _base_url(url):
    if not isinstance(url, str) or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        raise AIUnavailable("invalid OLLAMA_URL")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or "\\" in parsed.netloc):
        raise AIUnavailable("OLLAMA_URL must be a plain http(s) address")
    _ = parsed.port  # validates the port
    return url.rstrip("/")


def _post_json(path, payload, timeout, max_bytes=MAX_RESPONSE_BYTES):
    url = _base_url(config.OLLAMA_URL) + path
    opener = urllib.request.build_opener(_NoRedirect())
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    # Scheme and host validated above; redirects are refused.
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise AIUnavailable("response too large")
    return json.loads(raw)


_warm_lock = threading.Lock()
_warming = False


def _keep_alive(payload):
    if config.AI_KEEP_ALIVE:
        payload["keep_alive"] = config.AI_KEEP_ALIVE
    return payload


def _warm_up():
    global _warming
    started = time.monotonic()
    try:
        # A one-token chat with the same options as real requests. (An empty /api/generate prompt returns at once
        # when the model is already loaded with a different context size, and the next real request then pays
        # for the reload and times out.)
        payload = {"model": config.OLLAMA_MODEL, "stream": False,
                   "messages": [{"role": "user", "content": "Reply with OK."}],
                   "options": {"num_ctx": config.AI_NUM_CTX, "num_predict": 1}}
        if config.OLLAMA_MODEL.lower().startswith(_THINKING_PREFIXES):
            payload["think"] = False
        _post_json("/api/chat", _keep_alive(payload), config.AI_LOAD_TIMEOUT_SECONDS)
        print(f"AI model loaded in {time.monotonic() - started:.1f}s", flush=True)
    except (AIUnavailable, OSError, ValueError, urllib.error.URLError) as e:
        print(f"AI model load failed: {type(e).__name__} after {time.monotonic() - started:.1f}s", flush=True)
    try:
        # Meaning search uses a second model. Ollama loads it on first use, which after an Ollama restart takes
        # longer than a listener's request waits, so that Ask fell back to keywords. Load it here too.
        if config.AI_EMBED_MODEL:
            started = time.monotonic()
            _post_json("/api/embed", _keep_alive({"model": config.AI_EMBED_MODEL, "input": ["warm up"],
                                                  "truncate": True}),
                       config.AI_LOAD_TIMEOUT_SECONDS, max_bytes=16 * 1024 * 1024)
            print(f"Embedding model loaded in {time.monotonic() - started:.1f}s", flush=True)
    except (AIUnavailable, OSError, ValueError, urllib.error.URLError) as e:
        print(f"Embedding model load failed: {type(e).__name__} after {time.monotonic() - started:.1f}s",
              flush=True)
    finally:
        with _warm_lock:
            _warming = False


def warm_up_async():
    """Load the chat and embedding models in the background with a long timeout.

    Ollama cancels a model load when the client hangs up, so a request that times out during a cold
    start would otherwise leave the model unloaded forever. This runs once at a time."""
    global _warming
    if not enabled():
        return False
    with _warm_lock:
        if _warming:
            return False
        _warming = True
    threading.Thread(target=_warm_up, name="ai-warm-up", daemon=True).start()
    return True


def chat_json(system, user, schema, *, timeout=None):
    """Ask the model for a JSON object matching `schema`. Returns the parsed dict or raises AIUnavailable."""
    if not enabled():
        raise AIUnavailable("AI is turned off")
    model = config.OLLAMA_MODEL
    payload = {
        "model": model,
        "stream": False,
        "format": schema,
        "options": {"temperature": config.AI_TEMPERATURE, "num_ctx": config.AI_NUM_CTX},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    if model.lower().startswith(_THINKING_PREFIXES):
        payload["think"] = False
    _keep_alive(payload)
    started = time.monotonic()
    try:
        reply = _post_json("/api/chat", payload, timeout or config.AI_TIMEOUT_SECONDS)
        content = reply["message"]["content"]
        result = json.loads(content)
        if not isinstance(result, dict):
            raise ValueError("not an object")
    except AIUnavailable:
        raise
    except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as e:
        print(f"AI request failed: {type(e).__name__} after {time.monotonic() - started:.1f}s", flush=True)
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            # Most likely a cold start: finish loading in the background so the next request is fast.
            warm_up_async()
        raise AIUnavailable(type(e).__name__) from None
    print(f"AI request ok in {time.monotonic() - started:.1f}s", flush=True)
    return result


def embed(texts, *, timeout=None):
    """Vectors for `texts` from AI_EMBED_MODEL (Ollama /api/embed). Raises AIUnavailable."""
    if not enabled() or not config.AI_EMBED_MODEL:
        raise AIUnavailable("meaning search is turned off")
    payload = _keep_alive({"model": config.AI_EMBED_MODEL, "input": list(texts), "truncate": True})
    try:
        reply = _post_json("/api/embed", payload, timeout or config.AI_TIMEOUT_SECONDS, max_bytes=16 * 1024 * 1024)
        vectors = reply["embeddings"]
        if (not isinstance(vectors, list) or len(vectors) != len(payload["input"])
                or not all(isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v) for v in vectors)):
            raise ValueError("unexpected embeddings")
    except AIUnavailable:
        raise
    except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as e:
        raise AIUnavailable(type(e).__name__) from None
    return vectors
