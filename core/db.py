"""Helpers that drive Postgres Row-Level Security.

Two GUCs carry the request identity:
  app.current_user_id  — who you are (fail closed: unset → see nothing)
  app.current_circles  — the circles you belong to, so co-member reads work
                         without a self-referential (recursive) policy

Both are derived from the user's own self-readable memberships and set together.
A single ordinary (non-superuser) database role is all this needs.
"""
from contextlib import contextmanager

from django.db import connection, transaction

GUC_USER = "app.current_user_id"
GUC_CIRCLES = "app.current_circles"


def _apply(cur, user_id, is_local):
    uid = str(user_id) if user_id else ""
    cur.execute("SELECT set_config(%s, %s, %s)", [GUC_USER, uid, is_local])
    circles = ""
    if uid:
        # self-only read (current_circles still empty here) → the user's own rows
        cur.execute("SELECT circle_id FROM circle_members WHERE user_id = %s", [uid])
        circles = ",".join(str(row[0]) for row in cur.fetchall())
    cur.execute("SELECT set_config(%s, %s, %s)", [GUC_CIRCLES, circles, is_local])


@contextmanager
def acting_as(user):
    """Run a block as `user` for RLS (User, uuid, or None), scoped to a
    transaction via SET LOCAL so it can't leak onto a pooled connection."""
    user_id = getattr(user, "pk", user)
    with transaction.atomic():
        with connection.cursor() as cur:
            _apply(cur, user_id, True)
        yield


def set_app_user(user_id):
    """Session-level set for request middleware (reset in a finally)."""
    with connection.cursor() as cur:
        _apply(cur, user_id, False)
