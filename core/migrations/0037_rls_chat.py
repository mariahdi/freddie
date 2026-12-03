"""RLS for chat — circle-scoped (same posture as greetings/reimbursements).

Cross-circle isolation is enforced here at the database. Within a circle,
who-can-see-which-chat (group / private membership) is enforced in the views,
which check ChatMember before showing or posting to a thread.
"""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


def _policy(table):
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY circle_isolation ON {table} USING ({MEMBER}) WITH CHECK ({MEMBER})",
    ]


def _drop(table):
    return [
        f"DROP POLICY IF EXISTS circle_isolation ON {table}",
        f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
    ]


class Migration(migrations.Migration):
    dependencies = [("core", "0036_chat_chatmessage_chatmember")]
    operations = [
        migrations.RunSQL(_policy("chats"), _drop("chats")),
        migrations.RunSQL(_policy("chat_members"), _drop("chat_members")),
        migrations.RunSQL(_policy("chat_messages"), _drop("chat_messages")),
    ]
