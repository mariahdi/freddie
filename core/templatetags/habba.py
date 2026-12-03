from django import template

register = template.Library()

_AV = ["avpu", "avte", "avco", "avbl", "avpk", "avgr"]


@register.filter
def avatarcolor(value):
    """Deterministic pastel avatar class from a name/email."""
    v = str(value or "")
    return _AV[sum(ord(c) for c in v) % len(_AV)] if v else "avpu"


@register.filter
def initials(value):
    parts = str(value or "").split()
    if len(parts) >= 2:
        return (parts[0][:1] + parts[1][:1]).upper()
    return str(value or "?")[:2].upper()


@register.filter
def get_item(d, key):
    try:
        return d.get(key)
    except (AttributeError, TypeError):
        return None


@register.filter
def shortname(value):
    """'Grandma Harris' → 'Grandma H.'  ·  single word unchanged."""
    parts = str(value or "").split()
    if len(parts) >= 2 and parts[-1]:
        return f"{parts[0]} {parts[-1][0].upper()}."
    return str(value or "")


@register.filter
def ensure_scheme(value):
    """Make a pasted link absolute so it doesn't resolve as a relative 404.

    A link like `facetime.apple.com/join#..` (no scheme) is treated by the
    browser as a path on our own site → 404. Prefix http(s)/app schemes stay.
    """
    v = str(value or "").strip()
    if not v or "://" in v or v.startswith(("mailto:", "tel:", "sms:", "facetime:", "facetime-audio:")):
        return v
    return "https://" + v
