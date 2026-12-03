"""Let an organizer change another member's role — still no bypass role.

The base circle_members policy (0006) keeps WITH CHECK self-only
(user_id = you), so a member can only ever write their OWN row. That's right for
joining, but it blocks the organizer from re-assigning someone else's role.

We add a SECOND permissive policy scoped to UPDATE. Postgres OR-combines
permissive policies, so the effective rule becomes:
    write your own row  OR  (you are an organizer of this circle AND the row is
    in this circle).

The "am I an organizer" test reads circle_members, but only the caller's OWN
row (me.user_id = current_app_user_id()), which the base SELECT policy already
allows — a self read, not a table-wide scan — so there's no policy recursion.
The circle scoping uses current_app_circles() (a GUC value read), same as 0006.
"""
from django.db import migrations

UID = "current_app_user_id()"
IS_ORGANIZER = (
    "EXISTS (SELECT 1 FROM circle_members me "
    "WHERE me.circle_id = circle_members.circle_id "
    f"AND me.user_id = {UID} AND me.role = 'admin')"
)
SCOPE = f"(circle_id = ANY(current_app_circles()) AND {IS_ORGANIZER})"

FORWARD = [
    "DROP POLICY IF EXISTS member_role_admin ON circle_members",
    f"CREATE POLICY member_role_admin ON circle_members FOR UPDATE "
    f"USING {SCOPE} WITH CHECK {SCOPE}",
]
REVERSE = [
    "DROP POLICY IF EXISTS member_role_admin ON circle_members",
]


class Migration(migrations.Migration):
    dependencies = [("core", "0026_appointment_is_community")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
