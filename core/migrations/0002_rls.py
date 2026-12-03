"""Row-Level Security + append-only enforcement.

Isolation is enforced *in Postgres*, not in Python. Each tenant table gets a
policy that filters to circles the current user (GUC app.current_user_id)
belongs to. FORCE ROW LEVEL SECURITY makes the policy apply even to the table
owner — which is the role the app connects as — so there is no owner bypass.

Privileged bootstrap/seeding (creating a circle before its first membership
exists) is done through a separate BYPASSRLS role (the "admin" DB alias), NOT
by SET row_security=off — under FORCE the owner cannot bypass that way.

Each RunSQL is given a *list* of single statements: psycopg3 does not reliably
run multiple semicolon-separated statements in one execute().
"""
from django.db import migrations

# current_app_user_id(): NULL when unset → policies match nothing → fail closed.
CREATE_FN = """
CREATE OR REPLACE FUNCTION current_app_user_id() RETURNS uuid
LANGUAGE sql STABLE AS $$
  SELECT NULLIF(current_setting('app.current_user_id', true), '')::uuid
$$
"""
DROP_FN = "DROP FUNCTION IF EXISTS current_app_user_id()"

# membership predicate, reused by every data table
MEMBER_CIRCLES = (
    "circle_id IN (SELECT circle_id FROM circle_members "
    "WHERE user_id = current_app_user_id())"
)

# table -> row predicate for its policy
TABLES = {
    "circles": "id IN (SELECT circle_id FROM circle_members "
               "WHERE user_id = current_app_user_id())",
    # a user sees only their own membership rows (non-recursive, strict);
    # admin member management arrives with a SECURITY DEFINER op in M2/M3.
    "circle_members": "user_id = current_app_user_id()",
    "care_recipients": MEMBER_CIRCLES,
    "tasks": MEMBER_CIRCLES,
    "medications": MEMBER_CIRCLES,
    "medication_events": MEMBER_CIRCLES,
    "providers": MEMBER_CIRCLES,
    "provider_assignments": MEMBER_CIRCLES,
    "appointments": MEMBER_CIRCLES,
    "journal_entries": MEMBER_CIRCLES,
    "expenses": MEMBER_CIRCLES,
    "rate_schedules": MEMBER_CIRCLES,
}


def enable_ops(table, pred):
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY circle_isolation ON {table} USING ({pred}) WITH CHECK ({pred})",
    ]


def disable_ops(table):
    return [
        f"DROP POLICY IF EXISTS circle_isolation ON {table}",
        f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
    ]


# append-only: medication_events can be inserted and read, never mutated
APPEND_ONLY = [
    """
    CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      RAISE EXCEPTION 'medication_events is append-only (% not allowed)', TG_OP;
    END;
    $$
    """,
    """
    CREATE TRIGGER med_events_immutable
      BEFORE UPDATE OR DELETE ON medication_events
      FOR EACH ROW EXECUTE FUNCTION forbid_mutation()
    """,
]
APPEND_ONLY_REVERSE = [
    "DROP TRIGGER IF EXISTS med_events_immutable ON medication_events",
    "DROP FUNCTION IF EXISTS forbid_mutation()",
]


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = (
        [migrations.RunSQL([CREATE_FN], [DROP_FN])]
        + [migrations.RunSQL(enable_ops(t, p), disable_ops(t)) for t, p in TABLES.items()]
        + [migrations.RunSQL(APPEND_ONLY, APPEND_ONLY_REVERSE)]
    )
