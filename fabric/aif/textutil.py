"""Small text helpers: HTML to text, tags, slugs, tolerant JSON extraction."""
import html
import json
import re
from html.parser import HTMLParser


class _Strip(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, d):
        self.parts.append(d)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "li", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("p", "div", "li", "tr"):
            self.parts.append("\n")


def html_to_text(s):
    if not s:
        return ""
    p = _Strip()
    p.feed(s)
    p.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(p.parts)).strip()


def to_html(text):
    """Plain text to the HTML that Azure Boards comments take: escaped, links kept, newlines kept."""
    esc = html.escape(text or "")
    esc = re.sub(r'(https?://[^\s<>"]+)', r'<a href="\1">\1</a>', esc)
    return esc.replace("\n", "<br>")


def slug(s, max_len=40):
    out = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return (out[:max_len].strip("-")) or "task"


# Everything the fabric writes runs under a shared identity, so the owner tells it apart by this mark.
AI_MARK = "[ai-fabric]"
AI_LABEL = "ai-fabric"


def marked(s):
    s = s or ""
    return s if s.startswith(AI_MARK) else f"{AI_MARK} {s}"


def truncate(s, n):
    s = s or ""
    return s if len(s) <= n else s[:n] + " ...[truncated]"


def parse_tags(s):
    return [t.strip() for t in (s or "").split(";") if t.strip()]


def join_tags(tags):
    return "; ".join(tags)


def extract_json(text):
    """Return the JSON object in a model reply: a fenced block, or the outermost braces."""
    if not text:
        raise ValueError("empty reply")
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        cand = m.group(1)
    else:
        a, b = text.find("{"), text.rfind("}")
        if a < 0 or b <= a:
            raise ValueError("no JSON object found in reply")
        cand = text[a:b + 1]
    return json.loads(cand)
