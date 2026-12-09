"""Minimal HTTP client for llama-server over a Unix domain socket.

Standard library only. The review path must not depend on anything that can
break between pip resolver runs, so there is no requests/httpx here.
"""

import http.client
import json
import socket


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path, timeout):
        super().__init__("localhost", timeout=timeout)
        self._sock_path = str(sock_path)

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self._sock_path)
        except OSError:
            s.close()
            raise
        self.sock = s


class ServerError(RuntimeError):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {str(body)[:300]}")
        self.status = status
        self.body = body


def request(sock_path, method, path, body=None, timeout=600.0):
    """Send one request; return (status, parsed JSON or raw text)."""
    conn = UnixHTTPConnection(sock_path, timeout)
    try:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"} if data is not None else {}
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw.decode(errors="replace")
        return resp.status, parsed
    finally:
        conn.close()


def health(sock_path, timeout=2.0):
    """'ok', 'loading', or 'down'."""
    try:
        status, _ = request(sock_path, "GET", "/health", timeout=timeout)
    except OSError:
        return "down"
    if status == 200:
        return "ok"
    if status == 503:
        return "loading"
    return "down"


def sleeping(sock_path, timeout=5.0):
    """True if GET /props says the server has unloaded its model to sleep.
    /props does not wake it. False when the answer is unreadable: the server
    passed /health, so it most likely still holds the model."""
    try:
        status, body = request(sock_path, "GET", "/props", timeout=timeout)
    except OSError:
        return False
    return status == 200 and isinstance(body, dict) and body.get("is_sleeping") is True


def tokenize(sock_path, text, timeout=60.0):
    status, body = request(sock_path, "POST", "/tokenize",
                           {"content": text, "add_special": False},
                           timeout=timeout)
    if status != 200:
        raise ServerError(status, body)
    return len(body["tokens"])


def chat(sock_path, messages, params, timeout=600.0):
    """One non-streaming chat completion.

    Returns a dict: content, reasoning, prompt_tokens, completion_tokens,
    finish_reason, and the server's raw timings block; contents and
    finish_reasons list every completion when params ask for several ("n").
    """
    body = {"messages": messages, "stream": False, **params}
    status, data = request(sock_path, "POST", "/v1/chat/completions", body,
                           timeout=timeout)
    if status != 200:
        raise ServerError(status, data)
    choices = data["choices"]
    msgs = [c.get("message", {}) for c in choices]
    usage = data.get("usage", {})
    return {
        "content": msgs[0].get("content") or "",
        "reasoning": msgs[0].get("reasoning_content") or "",
        # With "n" > 1 the server returns several completions of one prompt.
        "contents": [m.get("content") or "" for m in msgs],
        "reasoning_chars": sum(len(m.get("reasoning_content") or "") for m in msgs),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "finish_reason": choices[0].get("finish_reason"),
        "finish_reasons": [c.get("finish_reason") for c in choices],
        "timings": data.get("timings", {}),
    }
