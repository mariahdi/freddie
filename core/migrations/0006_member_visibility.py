"""Let members see their co-members — without recursion or a bypass role.

"Show everyone in the village" needs a member to read *other* members' rows. A
membership policy that computes "my circles" from circle_members itself is
self-referential and Postgres rejects it ("infinite recursion in policy"). So we
lift "my circles" out of the table and into a per-request GUC:
`app.current_circles`, set by CurrentUserMiddleware / acting_as() from the
user's own (self-readable) memberships. The policy then checks membership against
that GUC array — a value read, not a table read — so no recursion.

WITH CHECK stays self-only (user_id = you): you can insert only your OWN
membership; granting membership to others remains a controlled server op.
"""
from django.db import migrations

CREATE_FN = """
CREATE OR REPLACE FUNCTION current_app_circles() RETURNS uuid[]
LANGUAGE sql STABLE AS $$
  SELECT COALESCE(
    string_to_array(NULLIF(current_setting('app.current_circles', true), ''), ',')::uuid[],
    ARRAY[]::uuid[]
  )
$$
"""
DROP_FN = "DROP FUNCTION IF EXISTS current_app_circles()"

FORWARD = [
    CREATE_FN,
    "DROP POLICY circle_isolation ON circle_members",
    "CREATE POLICY circle_isolation ON circle_members "
    "USING (user_id = current_app_user_id() OR circle_id = ANY(current_app_circles())) "
    "WITH CHECK (user_id = current_app_user_id())",
]
REVERSE = [
    "DROP POLICY circle_isolation ON circle_members",
    "CREATE POLICY circle_isolation ON circle_members "
    "USING (user_id = current_app_user_id()) WITH CHECK (user_id = current_app_user_id())",
    DROP_FN,
]


class Migration(migrations.Migration):
    dependencies = [("core", "0005_rls_meetings")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
