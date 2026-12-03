"""RLS for the coordination-meeting tables.

meetings and meeting_attendees are tenant data → same circle-scoped policy as
every other data table. `invites` is intentionally NOT covered: it's looked up
by an unguessable token by someone who is not yet a member, so it can't sit
behind a membership policy; its access is gated in the app (only admins create,
token secrecy for accept).
"""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


def enable(t):
    return [
        f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY circle_isolation ON {t} USING ({MEMBER}) WITH CHECK ({MEMBER})",
    ]


def disable(t):
    return [
        f"DROP POLICY IF EXISTS circle_isolation ON {t}",
        f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY",
    ]


class Migration(migrations.Migration):
    dependencies = [("core", "0004_invite_meeting_meetingattendee")]
    operations = [
        migrations.RunSQL(enable("meetings"), disable("meetings")),
        migrations.RunSQL(enable("meeting_attendees"), disable("meeting_attendees")),
    ]
