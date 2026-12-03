"""File family suggestions as Jira tickets.

Optional: works only when JIRA_* settings are configured. Uses the stdlib
urllib (same approach as core/vision.py) — no extra dependency — and fails
soft: if Jira is unreachable or unconfigured, the caller has already saved the
suggestion in the app, so nothing is lost.
"""
import base64
import json
import urllib.error
import urllib.request

from django.conf import settings

# Every suggestion ticket leads with this so nothing gets built without a review.
REVIEW_NOTE = "⚠️ Check with Mariah before implementing."


def _adf(body, who):
    """Minimal Atlassian Document Format body for the issue description."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [
                {"type": "text", "text": REVIEW_NOTE, "marks": [{"type": "strong"}]}]},
            {"type": "paragraph", "content": [{"type": "text", "text": body}]},
            {"type": "paragraph", "content": [
                {"type": "text", "text": f"— from {who}", "marks": [{"type": "em"}]}]},
        ],
    }


def create_suggestion_issue(body, signed_name=None):
    """Create a Jira ticket for a suggestion. Returns the issue key (e.g.
    'CARE-42') or None if Jira isn't configured or the request fails."""
    base = (settings.JIRA_BASE_URL or "").rstrip("/")
    email, token, project = settings.JIRA_EMAIL, settings.JIRA_API_TOKEN, settings.JIRA_PROJECT_KEY
    if not (base and email and token and project):
        return None

    # The Jira *title* has a hard 255-char cap, so keep it a short snippet — the
    # FULL suggestion always lives in the description (and on the in-app board),
    # never truncated (CARE-29/30).
    who = signed_name or "Anonymous"
    first_line = (body.strip().splitlines() or [""])[0]
    snippet = first_line if len(first_line) <= 100 else first_line[:100].rstrip() + "…"
    summary = f"Suggestion from {who}: {snippet}"
    payload = json.dumps({"fields": {
        "project": {"key": project},
        "summary": summary,
        "description": _adf(body.strip(), who),
        "issuetype": {"name": "Task"},
    }}).encode()

    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    req = urllib.request.Request(
        f"{base}/rest/api/3/issue", data=payload, method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read()).get("key") or None
    except (urllib.error.URLError, ValueError, TimeoutError):
        return None
