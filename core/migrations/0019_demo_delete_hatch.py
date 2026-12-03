"""Let the demo-delete path remove medication_events, staying append-only.

medication_events is append-only (trigger forbids UPDATE/DELETE). Deleting a
sample village would cascade into its events and hit that trigger. We add one
narrow escape hatch: DELETE is allowed only when the session GUC
`app.allow_med_delete` = '1', which the delete-demo view sets and nothing else.
UPDATE stays forbidden always.
"""
from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' AND current_setting('app.allow_med_delete', true) = '1' THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION 'medication_events is append-only (% not allowed)', TG_OP;
END;
$$
"""
REVERSE = """
CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'medication_events is append-only (% not allowed)', TG_OP;
END;
$$
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0018_circle_is_demo")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
