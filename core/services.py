"""Domain operations.

These run under the caller's own RLS context (the request user, or acting_as()
in scripts/tests). No privileged/bypass role is involved:

- create_circle / create_meeting: the caller is a member, so circle-scoped
  inserts pass RLS.
- invite_member: creates an Invite row (no RLS) — the *view* gates this to circle
  admins.
- accept_invite: runs as the invitee; the token is the authorization that they
  may join. The membership insert passes RLS because user_id = the invitee.
"""
import re

from django.db import transaction
from django.utils import timezone

from . import models as m

def is_member(user, circle_id):
    return m.CircleMember.objects.filter(circle_id=circle_id, user=user).exists()


def is_admin(user, circle_id):
    return m.CircleMember.objects.filter(
        circle_id=circle_id, user=user, role=m.CircleRole.ORGANIZER).exists()


# ── Roles & permissions ──────────────────────────────────────────────────────
# What each role is allowed to *do*. Reads (viewing pages) are open to every
# member; these caps gate the actions that change the village.
#   edit_care      — tasks, meds, journal, calendar, care plan, the loved one's info
#   manage_money   — expenses, budget, providers, payments
#   manage_members — invites, role changes, rename, delete
#   send_love      — post a family message / greeting (everyone, incl. the loved one)
CAPS = {
    m.CircleRole.ORGANIZER: {"edit_care", "manage_money", "manage_members", "send_love"},
    m.CircleRole.CAREGIVER: {"edit_care", "send_love"},
    m.CircleRole.LOVED_ONE: {"send_love"},
}


def role_of(user, circle_id):
    """The member's real role in this circle, or None if they're not a member."""
    if not getattr(user, "is_authenticated", False):
        return None
    cm = m.CircleMember.objects.filter(circle_id=circle_id, user=user).only("role").first()
    return cm.role if cm else None


def can(user, circle_id, capability):
    """True if the user's real role in this circle grants `capability`."""
    return capability in CAPS.get(role_of(user, circle_id), set())


# ── "View as" preview ────────────────────────────────────────────────────────
# An organizer can preview the app as a caregiver or loved one would see it. It
# only ever *lowers* their view (never grants more), and only an organizer can
# use it — so it's a safe, reversible lens, not an escalation path.
PREVIEWABLE = (m.CircleRole.CAREGIVER, m.CircleRole.LOVED_ONE)


def preview_role(real_role, view_as):
    if real_role == m.CircleRole.ORGANIZER and view_as in PREVIEWABLE:
        return view_as
    return real_role


def effective_role(request, circle_id):
    """The role the UI should behave as: the real role, unless an organizer is
    previewing a lesser one (stored in the session)."""
    real = role_of(request.user, circle_id)
    return preview_role(real, request.session.get("view_as"))


def request_can(request, circle_id, capability):
    """Capability check that honours an organizer's active 'view as' preview."""
    return capability in CAPS.get(effective_role(request, circle_id), set())


def set_member_role(circle, member, new_role):
    """Organizer changes a member's role. Refuses to remove the last organizer
    so a village can never be left with nobody able to manage it.
    Returns (ok, message)."""
    if new_role not in dict(m.CircleRole.choices):
        return False, "Unknown role."
    if member.role == m.CircleRole.ORGANIZER and new_role != m.CircleRole.ORGANIZER:
        others = m.CircleMember.objects.filter(
            circle=circle, role=m.CircleRole.ORGANIZER).exclude(pk=member.pk).exists()
        if not others:
            return False, "Every village needs at least one organizer."
    member.role = new_role
    member.save(update_fields=["role"])
    return True, "Role updated."


def create_circle(owner, name):
    with transaction.atomic():
        circle = m.Circle.objects.create(name=name, created_by=owner)
        m.CircleMember.objects.create(circle=circle, user=owner, role=m.CircleRole.ORGANIZER)
    return circle


def invite_member(circle, inviter, email, role=m.CircleRole.CAREGIVER):
    return m.Invite.objects.create(circle=circle, email=email, role=role, invited_by=inviter)


def accept_invite(user, token):
    """Add `user` to the circle via a REUSABLE invite link. Returns circle id or None.
    The link isn't consumed, so a whole family can use the same link."""
    invite = m.Invite.objects.filter(token=token).first()
    if invite is None:
        return None
    m.CircleMember.objects.get_or_create(
        circle_id=invite.circle_id, user=user, defaults={"role": invite.role})
    return invite.circle_id


def owner_family_circle(circle):
    """True for a village created by the app owner's family (the Harris/Orr
    family). Gates owner-only touches like the welcome email and suggestions."""
    from django.conf import settings
    email = circle.created_by.email if circle.created_by_id else ""
    return email in settings.SUGGESTIONS_OWNER_EMAILS


def suggestions_enabled(circle):
    """Suggestion board is limited to the owner's family village(s) for now."""
    return owner_family_circle(circle)


def village_chat(circle):
    """The circle's always-on Village-Wide chat (everyone's in it). Created lazily."""
    chat = m.Chat.objects.filter(circle=circle, kind="village").first()
    if chat is None:
        chat = m.Chat.objects.create(circle=circle, kind="village",
                                     name="Village-Wide Messages", created_by=circle.created_by)
    return chat


def create_chat(circle, creator, name, kind, users):
    """Create a group/private chat with an explicit member list (creator always
    included). Returns the chat."""
    with transaction.atomic():
        chat = m.Chat.objects.create(circle=circle, name=name, kind=kind, created_by=creator)
        seen = set()
        for u in list(users) + [creator]:
            uid = getattr(u, "pk", u)
            if uid in seen:
                continue
            seen.add(uid)
            m.ChatMember.objects.create(circle=circle, chat=chat, user_id=uid)
    return chat


def chat_visible(chat, user):
    """Can this user see this chat? Village → any circle member; else → a member."""
    if chat.kind == "village":
        return is_member(user, chat.circle_id)
    return m.ChatMember.objects.filter(chat=chat, user=user).exists()


def post_chat_message(chat, sender, body):
    return m.ChatMessage.objects.create(circle_id=chat.circle_id, chat=chat, sender=sender, body=body)


def leave_chat(chat, user):
    """Leave a group/private chat (village can't be left)."""
    if chat.kind != "village":
        m.ChatMember.objects.filter(chat=chat, user=user).delete()


def create_meeting(circle, creator, title, scheduled_at, video_url="", location="", notes="", attendees=None):
    """attendees: iterable of (user, required_bool) — or bare users (optional)."""
    with transaction.atomic():
        meeting = m.Meeting.objects.create(
            circle=circle, title=title, scheduled_at=scheduled_at,
            video_url=video_url, location=location, notes=notes, created_by=creator)
        for entry in (attendees or []):
            user, required = entry if isinstance(entry, tuple) else (entry, False)
            m.MeetingAttendee.objects.create(
                circle=circle, meeting=meeting, user=user, required=required)
    return meeting
