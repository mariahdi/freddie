"""Dev-only: create an admin login + a demo circle to browse in Django admin.

Run: ./.venv/bin/python manage.py shell < scripts/dev_seed.py
Everything is created under the user's own RLS context (acting_as) — the same
path the web app uses. No bypass role.
"""
import datetime

from django.contrib.auth import get_user_model

from core import models as m
from core.db import acting_as
from core.services import create_circle

User = get_user_model()
today = datetime.date.today()

ADMIN_EMAIL = "mariah@habbaday.test"
ADMIN_PASSWORD = "habbaday-dev"

u, created = User.objects.get_or_create(
    email=ADMIN_EMAIL,
    defaults={"full_name": "Mariah Harris", "is_staff": True, "is_superuser": True},
)
if created:
    u.set_password(ADMIN_PASSWORD)
    u.save()

with acting_as(u):
    if m.Circle.objects.filter(name="The Harris family").exists():
        print("demo circle already exists")
    else:
        c = create_circle(u, "The Harris family")
        mae = m.CareRecipient.objects.create(
            circle=c, name="Grandma Mae", relationship="Grandmother", care_type="Home care", created_by=u)
        m.Task.objects.create(circle=c, care_recipient=mae, title="Morning meds", created_by=u)
        med = m.Medication.objects.create(
            circle=c, care_recipient=mae, name="Metformin 500mg", purpose="Diabetes · with dinner", created_by=u)
        m.MedicationEvent.objects.create(
            circle=c, medication=med, event_type=m.MedEventType.ADMINISTERED, performed_by=u)
        m.JournalEntry.objects.create(
            circle=c, care_recipient=mae, author=u, entry_date=today,
            mood=m.JournalMood.GOOD, body="Good day. Ate a full breakfast, BP 122/78.")
        m.Expense.objects.create(
            circle=c, category=m.ExpenseCategory.HOME_AIDE, amount_cents=96000, incurred_on=today, created_by=u)
        print("seeded demo circle 'The Harris family'")

print(f"admin login → {ADMIN_EMAIL} / {ADMIN_PASSWORD}")
