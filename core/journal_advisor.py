"""Journal categorizer / advisor.

Built-in and private by default: it tags entries and surfaces plain,
non-medical flags from symptoms, mood, vitals, and keywords in the note —
nothing leaves the server. If an ANTHROPIC_API_KEY is configured it also
asks Claude for a short written summary; any failure falls back silently to
the built-in result, so the app always works.
"""
import json
import urllib.request
from collections import Counter

from django.conf import settings

SYMPTOM_OPTIONS = [
    ("pain", "Pain"),
    ("sleep", "Sleep"),
    ("appetite", "Appetite"),
    ("mobility", "Mobility"),
    ("mood", "Mood / spirits"),
    ("confusion", "Confusion / memory"),
    ("breathing", "Breathing"),
    ("nausea", "Nausea"),
    ("fever", "Fever"),
    ("swelling", "Swelling"),
    ("fall", "Fall"),
    ("skin", "Skin / wound"),
]
_LABEL = dict(SYMPTOM_OPTIONS)

_KEYWORDS = {
    "pain": ["pain", "ache", "aching", "sore", "hurts", "hurting"],
    "sleep": ["sleep", "slept", "insomnia", "awake", "restless", "nap", "tired"],
    "appetite": ["appetite", "eat", "eating", "ate", "meal", "hungry", "food"],
    "mobility": ["walk", "walking", "cane", "walker", "wheelchair", "balance", "steady", "unsteady", "mobility"],
    "mood": ["mood", "sad", "happy", "cheerful", "anxious", "depressed", "spirits", "cried", "smiled", "agitated"],
    "confusion": ["confus", "forgot", "forgetful", "memory", "disorient"],
    "breathing": ["breath", "breathing", "cough", "wheez", "short of breath"],
    "nausea": ["nausea", "vomit", "threw up", "queasy"],
    "fever": ["fever", "temperature", "chills"],
    "swelling": ["swell", "swollen", "edema"],
    "fall": ["fall", "fell", "tripped", "slipped"],
    "skin": ["rash", "bruise", "wound", "bedsore", "pressure sore"],
}


def _local(text, symptoms, mood, obs):
    t = (text or "").lower()
    tags = set(symptoms or [])
    for key, words in _KEYWORDS.items():
        if any(w in t for w in words):
            tags.add(key)
    obs = obs or {}
    flags = []

    pain = None
    try:
        pain = int(obs.get("pain")) if str(obs.get("pain") or "").strip() else None
    except (TypeError, ValueError):
        pain = None
    if pain is not None and pain >= 7:
        flags.append(f"High pain reported ({pain}/10) — worth telling the doctor.")
        tags.add("pain")

    if "fall" in tags:
        flags.append("A fall was noted — consider mentioning it to the care team.")
    if obs.get("appetite") == "Poor" or ("appetite" in tags and any(
            w in t for w in ["didn't eat", "did not eat", "barely ate", "no appetite", "wouldn't eat"])):
        flags.append("Low appetite noted — keep an eye on eating and fluids.")
        tags.add("appetite")
    if "breathing" in tags:
        flags.append("Breathing trouble noted — monitor closely; call the doctor if it worsens.")
    if "confusion" in tags:
        flags.append("A change in memory or confusion was noted.")
    if mood == "hard":
        flags.append("Marked as a hard day.")

    tag_list = [{"key": k, "label": lbl} for k, lbl in SYMPTOM_OPTIONS if k in tags]
    return {"tags": tag_list, "flags": flags, "summary": ""}


_AI_PROMPT = (
    "You are a caregiving journal assistant. A family caregiver wrote the note below "
    "about the person they care for. Respond with ONLY a JSON object (no other text) with keys:\n"
    '  "summary": 1-2 plain, level-headed sentences for the caregiver. Supportive but not sentimental. No medical diagnosis, no alarming language.\n'
    '  "tags": array of any of these exact keys that apply: '
    + ", ".join(k for k, _ in SYMPTOM_OPTIONS) + ".\n"
    '  "flags": array of at most 3 short, kind, non-medical reminders for the caregiver '
    '(e.g. "Low appetite noted — keep an eye on fluids"). Use [] if nothing stands out.\n\n'
    "Note:\n"
)


def _ai_analyze(text):
    """Optional Claude categorization. Returns dict or None; never raises."""
    key = (getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip()
    if not key or not (text or "").strip():
        return None
    try:
        body = json.dumps({
            "model": getattr(settings, "ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
            "max_tokens": 400,
            "messages": [{"role": "user", "content": _AI_PROMPT + text[:2500]}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", data=body,
            headers={"content-type": "application/json", "x-api-key": key,
                     "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
        raw = "".join(p.get("text", "") for p in (data.get("content") or []) if p.get("type") == "text")
        obj = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        return {
            "summary": (obj.get("summary") or "").strip(),
            "tags": [k for k in (obj.get("tags") or []) if k in _LABEL],
            "flags": [str(f).strip() for f in (obj.get("flags") or []) if str(f).strip()][:3],
        }
    except Exception:
        return None


def analyze(text, symptoms=None, mood="", observations=None):
    """Return {"tags":[{key,label}], "flags":[str], "summary":str}.

    Built-in categorizer always runs; Claude (when configured) refines it.
    """
    result = _local(text, symptoms, mood, observations)
    ai = _ai_analyze(text)
    if ai:
        keys = {t["key"] for t in result["tags"]} | set(ai["tags"])
        result["tags"] = [{"key": k, "label": lbl} for k, lbl in SYMPTOM_OPTIONS if k in keys]
        for f in ai["flags"]:
            if f not in result["flags"]:
                result["flags"].append(f)
        if ai["summary"]:
            result["summary"] = ai["summary"]
    return result


def weekly_overview(entries):
    """Cheap, always-on roll-up of recent entries (no API call)."""
    tag_counts, tag_label, flags, moods = Counter(), {}, [], Counter()
    for e in entries:
        ins = e.insights or {}
        for t in ins.get("tags", []):
            tag_counts[t["key"]] += 1
            tag_label[t["key"]] = t["label"]
        for f in ins.get("flags", []):
            if f not in flags:
                flags.append(f)
        if e.mood:
            moods[e.mood] += 1
    return {
        "count": len(entries),
        "top_tags": [{"key": k, "label": tag_label[k], "n": n} for k, n in tag_counts.most_common(6)],
        "flags": flags[:5],
        "hard_days": moods.get("hard", 0),
        "summary": "",
    }


def week_summary_ai(entries):
    """Optional Claude recap of the week. Returns str or None; never raises."""
    key = (getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip()
    notes = [f"{e.entry_date}: {e.body}" for e in entries if e.body]
    if not key or not notes:
        return None
    try:
        prompt = (
            "Here are a family caregiver's journal notes from the past week about the person "
            "they care for. In 2-3 plain, level-headed sentences, give the family a clear overview of how "
            "the week went and anything worth keeping an eye on. No medical diagnosis or alarming "
            "language. Notes:\n\n" + "\n".join(notes)[:4000]
        )
        body = json.dumps({
            "model": getattr(settings, "ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
            "max_tokens": 220,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", data=body,
            headers={"content-type": "application/json", "x-api-key": key,
                     "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
        out = "".join(p.get("text", "") for p in (data.get("content") or []) if p.get("type") == "text").strip()
        return out or None
    except Exception:
        return None
