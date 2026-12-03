"""Let a user create their own circle under RLS — no bypass role, one DB role.

Only the `circles` INSERT rule changes: a user may create a circle attributed to
themselves (created_by = you). They then self-join via the existing
circle_members policy (user_id = you). That's the whole bootstrap, all under the
app's own RLS context, so no BYPASSRLS/superuser role is needed and it deploys
to any managed Postgres.

We deliberately do NOT try to encode "self-join only circles you created" in the
circle_members policy — that makes circles and circle_members reference each
other and Postgres rejects the cycle ("infinite recursion in policy"). Instead,
granting membership stays a controlled *server* operation (core.services), the
same posture as circle creation. The DB still guarantees: you can only insert a
membership for YOURSELF (user_id = you), and all data reads/writes are scoped to
your circles.
"""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"

FORWARD = [
    "DROP POLICY circle_isolation ON circles",
    f"CREATE POLICY circle_isolation ON circles "
    f"USING ({MEMBER}) WITH CHECK (created_by_id = {UID})",
]
REVERSE = [
    "DROP POLICY circle_isolation ON circles",
    f"CREATE POLICY circle_isolation ON circles "
    f"USING ({MEMBER}) WITH CHECK ({MEMBER})",
]


class Migration(migrations.Migration):
    dependencies = [("core", "0002_rls")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
