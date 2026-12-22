"""Minimal JSON-over-HTTP helper (standard library only) with retry on throttling and 5xx."""
import json
import time
import urllib.error
import urllib.request


class HttpError(Exception):
    def __init__(self, status, body, url):
        super().__init__(f"HTTP {status} for {url}: {body[:400]}")
        self.status = status
        self.body = body
        self.url = url


def request(method, url, headers=None, body=None, retries=3, timeout=60):
    h = dict(headers or {})
    data = None
    if body is not None:
        if isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = resp.read()
                if not payload:
                    return None
                return json.loads(payload.decode("utf-8"))
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(2 ** attempt, 20))
                continue
            raise HttpError(e.code, text, url)
        except OSError as e:  # URLError, and resets or timeouts while reading the reply
            if attempt < retries:
                time.sleep(min(2 ** attempt, 20))
                continue
            raise HttpError(0, str(e), url)
