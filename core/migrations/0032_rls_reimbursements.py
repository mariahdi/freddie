"""RLS for reimbursement requests — circle-scoped, same as expenses/greetings."""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


class Migration(migrations.Migration):
    dependencies = [("core", "0031_reimbursement")]
    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE reimbursements ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE reimbursements FORCE ROW LEVEL SECURITY",
                f"CREATE POLICY circle_isolation ON reimbursements USING ({MEMBER}) WITH CHECK ({MEMBER})",
            ],
            [
                "DROP POLICY IF EXISTS circle_isolation ON reimbursements",
                "ALTER TABLE reimbursements NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE reimbursements DISABLE ROW LEVEL SECURITY",
            ],
        ),
    ]
