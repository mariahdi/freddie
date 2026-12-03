"""Activity feed — aggregates recent attributed events across the circle into
one timeline. "Half the value is a family seeing that someone showed up."
"""
from . import models as m


def _name(u):
    return (u.full_name or u.email) if u else "Someone"


def recent_activity(circle, limit=40):
    events = []

    for t in (m.Task.objects.filter(circle=circle, status="done", completed_at__isnull=False)
              .select_related("completed_by", "care_recipient").order_by("-completed_at")[:limit]):
        who_for = f" for {t.care_recipient.name}" if t.care_recipient else ""
        events.append(dict(kind="tasks", when=t.completed_at, who=_name(t.completed_by), who_id=t.completed_by_id,
                           icon="ti-check", bg="var(--bsu)", fg="var(--tsu)", text=f"completed “{t.title}”{who_for}"))

    for e in (m.MedicationEvent.objects.filter(circle=circle, event_type=m.MedEventType.ADMINISTERED)
              .select_related("performed_by", "medication", "medication__care_recipient").order_by("-occurred_at")[:limit]):
        rec = e.medication.care_recipient.name
        verb = "logged" if e.event_type == m.MedEventType.ADMINISTERED else e.get_event_type_display().lower()
        events.append(dict(kind="med_doses", when=e.occurred_at, who=_name(e.performed_by), who_id=e.performed_by_id,
                           icon="ti-pill", bg="var(--ba)", fg="var(--ta)", text=f"{verb} {e.medication.name} for {rec}"))

    for j in (m.JournalEntry.objects.filter(circle=circle)
              .select_related("author", "care_recipient").order_by("-created_at")[:limit]):
        events.append(dict(kind="journal", when=j.created_at, who=_name(j.author), who_id=j.author_id,
                           icon="ti-pencil", bg="var(--bw)", fg="var(--tw)", text=f"added a journal note for {j.care_recipient.name}"))

    for g in (m.Greeting.objects.filter(circle=circle).select_related("author").order_by("-created_at")[:limit]):
        events.append(dict(kind="messages", when=g.created_at, who=_name(g.author), who_id=g.author_id,
                           icon="ti-heart", bg="#FBEAF0", fg="#72243E", text="left a note for the village"))

    for f in (m.GreetingFavorite.objects.filter(circle=circle)
              .select_related("user", "greeting", "greeting__author").order_by("-created_at")[:limit]):
        target = _name(f.greeting.author)
        events.append(dict(kind="reactions", when=f.created_at, who=_name(f.user), who_id=f.user_id,
                           icon="ti-heart-filled", bg="#FBEAF0", fg="#72243E",
                           text=f"favorited {target}'s post"))

    for c in (m.GreetingComment.objects.filter(circle=circle)
              .select_related("author", "greeting", "greeting__author").order_by("-created_at")[:limit]):
        target = _name(c.greeting.author)
        events.append(dict(kind="reactions", when=c.created_at, who=_name(c.author), who_id=c.author_id,
                           icon="ti-message-circle", bg="var(--bw)", fg="var(--tw)",
                           text=f"commented on {target}'s post"))

    for cm in (m.CircleMember.objects.filter(circle=circle).select_related("user").order_by("-created_at")[:limit]):
        events.append(dict(kind="members", when=cm.created_at, who=_name(cm.user), who_id=cm.user_id,
                           icon="ti-user-plus", bg="var(--ba)", fg="var(--ta)", text="joined the village"))

    events.sort(key=lambda x: x["when"], reverse=True)
    return events[:limit]


# Streams a member can subscribe to — the label is what they see on the page.
SUBSCRIPTIONS = [
    ("med_doses", "Medication doses", "Every dose someone logs"),
    ("journal", "Journal entries", "New daily notes about how she's doing"),
    ("messages", "Family messages", "Notes people leave for the village"),
    ("reactions", "Post reactions", "Favorites and comments on village posts"),
    ("outings", "Helping hands", "When someone asks the family for a hand"),
    ("tasks", "Completed tasks", "When someone checks a task off"),
    ("members", "New members", "When someone joins the village"),
    ("newsletter", "Weekly newsletter", "A once-a-week digest of everything"),
]
# Kinds that show in the activity feed (newsletter is a digest; helping-hand
# pushes are actioned on their own tab, not mirrored as feed rows).
FEED_KINDS = [k for k, _, _ in SUBSCRIPTIONS if k not in ("newsletter", "outings")]


def followed_kinds(member):
    """Feed kinds this member follows. Empty/never-set → follows everything."""
    subs = (getattr(member, "subscriptions", None) or {})
    if not subs:
        return None  # not customized yet → show all
    return {k for k in FEED_KINDS if subs.get(k, True)}


def inbox_for(circle, member, limit=60):
    """This member's notification inbox: recent activity they follow, from other
    people, each flagged unread if newer than when they last opened it.
    Returns (unread_count, events)."""
    if not member:
        return 0, []
    followed = followed_kinds(member)          # None = follows everything
    seen = getattr(member, "notifications_seen_at", None)
    me = member.user_id
    out = []
    for e in recent_activity(circle, limit):
        if e.get("who_id") == me:               # don't notify me of my own actions
            continue
        if followed is not None and e.get("kind") not in followed:
            continue
        e["unread"] = seen is None or e["when"] > seen
        out.append(e)
    return sum(1 for e in out if e["unread"]), out
