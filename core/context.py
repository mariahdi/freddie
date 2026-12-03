"""Template context: the viewer's role & permissions in the current circle.

Every circle page lives under /app/circles/<circle_id>/..., so we read the id
straight off the resolved URL and hand templates a few ready-made flags. This
keeps per-role UI (hiding edit buttons, trimming the nav for the loved one) out
of every individual view.
"""
from django.conf import settings

from . import models as m
from . import services

EMPTY = {
    "my_role": None,
    "my_role_label": "",
    "suggestions_on": False,
    "can_edit_care": False,
    "can_manage_money": False,
    "can_manage_members": False,
    "is_loved_one": False,
    "real_is_organizer": False,
    "previewing_role": False,
}


def _is_owner(user):
    return (getattr(user, "is_authenticated", False)
            and (user.email or "").lower() in [e.lower() for e in settings.SUGGESTIONS_OWNER_EMAILS])


def circle_perms(request):
    user = getattr(request, "user", None)
    match = getattr(request, "resolver_match", None)
    if not match or not getattr(user, "is_authenticated", False):
        return {**EMPTY, "is_owner": _is_owner(user)}
    circle_id = match.kwargs.get("circle_id")
    if not circle_id:
        return {**EMPTY, "is_owner": _is_owner(user)}
    real = services.role_of(user, circle_id)
    if real is None:
        return {**EMPTY, "is_owner": _is_owner(user)}
    creator_email = m.Circle.objects.filter(pk=circle_id).values_list("created_by__email", flat=True).first()
    suggestions_on = creator_email in settings.SUGGESTIONS_OWNER_EMAILS
    # An organizer may be previewing the app as a caregiver / loved one.
    role = services.preview_role(real, request.session.get("view_as"))
    caps = services.CAPS.get(role, set())
    labels = dict(m.CircleRole.choices)
    return {
        "my_role": role,
        "my_role_label": labels.get(role, ""),
        "can_edit_care": "edit_care" in caps,
        "can_manage_money": "manage_money" in caps,
        "can_manage_members": "manage_members" in caps,
        "is_loved_one": role == m.CircleRole.LOVED_ONE,
        "suggestions_on": suggestions_on,
        # The switcher: shown only to real organizers; a banner appears while
        # they're previewing a lesser role so they can always get back.
        "real_is_organizer": real == m.CircleRole.ORGANIZER,
        "previewing_role": role != real,
        "roles_preview": m.CircleRole.choices,
        "is_owner": _is_owner(user),
    }
