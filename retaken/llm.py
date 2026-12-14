"""Host-side model calls.

The buyer's brain lives inside the sandbox (see `app/buyer.py`). Reading a
uploaded deck is a host job — there is no reason to put a user's PDF into a VM
just to extract four fields — so it gets its own client here.

NaraRouter (and Cloudflare in front of it) rejects Python's default
User-Agent, so every request sends an explicit one.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request


def _post(url, payload, headers, timeout=120):
    data = json.dumps(payload).encode()
    last_err = None
    for attempt in range(3):
        request = urllib.request.Request(url, data=data, method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("User-Agent", "retaken/1.0")
        for key, value in headers.items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            last_err = exc
            body = ""
            try:
                body = exc.read().decode(errors="ignore")[:500]
            except Exception:
                pass
            # retry on rate limit / transient server errors
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                wait = 1.5 * (attempt + 1)
                # honor Retry-After if present
                ra = exc.headers.get("Retry-After") if getattr(exc, "headers", None) else None
                if ra:
                    try:
                        wait = max(wait, min(float(ra), 8))
                    except Exception:
                        pass
                time.sleep(wait)
                continue
            # preserve HTTPError for caller-specific handling (e.g. 400 json_mode fallback)
            if exc.code == 400:
                raise
            raise RuntimeError(f"Model request failed ({exc.code}): {body or exc.reason}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise
    if last_err:
        raise last_err
    raise RuntimeError("Model request failed")


def available(provider):
    return bool(provider and provider.get("key"))


def ping(provider, timeout=20):
    """Verify model credentials with a tiny completion request."""
    if not available(provider):
        raise ValueError("no model key configured")
    return complete(
        [{"role": "user", "content": "Reply with OK"}],
        provider,
        timeout=timeout,
        json_mode=False,
        temperature=0.0,
    )


def complete(messages, provider, timeout=120, json_mode=True, temperature=0.2):
    """Return the model's text. Raises on transport or provider errors."""
    kind = provider.get("kind")
    if kind == "openai":
        payload = {"model": provider["model"], "messages": messages,
                   "temperature": temperature}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            body = _post(provider["base"] + "/chat/completions", payload,
                         {"Authorization": "Bearer %s" % provider["key"]}, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and "response_format" in payload:
                payload.pop("response_format", None)
                body = _post(provider["base"] + "/chat/completions", payload,
                             {"Authorization": "Bearer %s" % provider["key"]}, timeout)
            else:
                raise
        return body["choices"][0]["message"]["content"]
    if kind == "anthropic":
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        payload = {"model": provider["model"], "max_tokens": 1500,
                   "system": system, "temperature": temperature,
                   "messages": [m for m in messages if m["role"] != "system"]}
        body = _post(provider["base"] + "/v1/messages", payload,
                     {"x-api-key": provider["key"],
                      "anthropic-version": "2023-06-01"}, timeout)
        return "".join(block.get("text", "") for block in body.get("content", []))
    raise RuntimeError("no model provider configured")


def parse_json(text, fallback=None):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            return json.loads(match.group(0))
        except ValueError:
            pass
    return fallback
