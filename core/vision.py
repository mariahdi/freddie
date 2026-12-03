"""Read events off a photo of a calendar using Claude's vision.

Needs ANTHROPIC_API_KEY (same key as the journal AI). Returns a list of
{"date": "M/D", "time": "h:mmam", "title": "..."} dicts, or None if the key is
missing or the call fails — the caller then falls back to manual paste.
"""
import json
import re
import urllib.request

from django.conf import settings

_DATA_URI = re.compile(r"^data:([^;]+);base64,(.+)$", re.S)

_PROMPT = (
    "This image (or images) is a monthly activities calendar for a senior living "
    "community. Extract EVERY scheduled event you can read. Return ONLY a JSON array, "
    "no other text. Each item: "
    '{{"date": "M/D", "time": "h:mmam", "title": "..."}} '
    "where date uses the month/day shown, time is like \"9:00am\" or \"1:30pm\", and "
    "title is the activity name (keep any location code in parentheses). Use year {year} "
    "for context. If a day has many activities, include them all. Skip the location legend."
)


def extract_events(data_uris, year):
    """Returns (events, reason). On success events is a list (possibly empty);
    on failure it's None. reason is a short code for the UI: 'ok', 'no_key',
    'no_images', or 'error'."""
    key = (getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip()
    if not key:
        return None, "no_key"
    content = []
    for uri in (data_uris or [])[:8]:  # cap images per request
        m = _DATA_URI.match(uri or "")
        if not m:
            continue
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": m.group(1), "data": m.group(2)}})
    if not content:
        return None, "no_images"
    content.append({"type": "text", "text": _PROMPT.format(year=year)})
    try:
        body = json.dumps({
            "model": getattr(settings, "ANTHROPIC_VISION_MODEL", "claude-sonnet-4-6"),
            "max_tokens": 8000,
            "messages": [{"role": "user", "content": content}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", data=body,
            headers={"content-type": "application/json", "x-api-key": key,
                     "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.load(resp)
        raw = "".join(p.get("text", "") for p in (data.get("content") or []) if p.get("type") == "text")
        arr = json.loads(raw[raw.index("["):raw.rindex("]") + 1])
        return [e for e in arr if isinstance(e, dict)], "ok"
    except Exception:
        return None, "error"
