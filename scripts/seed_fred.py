"""Run after first deploy to create Fred's circle, care recipient, and meds.

Usage:
    python manage.py shell < scripts/seed_fred.py

Prompts for your email (must already have an account). Creates:
  - A circle named "Fred's Village"
  - Fred as the care recipient
  - His 4 post-surgery medications
  - His recheck appointment (~Dec 16)
"""
import sys
from datetime import date, time
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.utils import timezone

import core.models as m

User = get_user_model()

ET = ZoneInfo("America/New_York")

email = input("Your account email: ").strip()
try:
    user = User.objects.get(email=email)
except User.DoesNotExist:
    print(f"No account found for {email}. Sign up first.")
    sys.exit(1)

# Circle
circle, created = m.Circle.objects.get_or_create(
    name="Fred's Village",
    defaults={"created_by": user},
)
if created:
    print("Created circle: Fred's Village")
else:
    print("Circle already exists — updating Fred's data")

# Organizer membership
m.CircleMember.objects.get_or_create(
    circle=circle, user=user,
    defaults={
        "role": m.CircleRole.ORGANIZER,
        "notifications": {"medications": "due", "tasks": "due", "appointments": "on"},
        "subscriptions": {"med_doses": True, "journal": True, "tasks": True},
        "notif_channels": {"email": True, "sms": False},
    },
)

# Fred as care recipient
fred, _ = m.CareRecipient.objects.get_or_create(
    circle=circle, name="Fred",
    defaults={"relationship": "Dog", "created_by": user},
)
print(f"Care recipient: {fred.name}")

# Medications from discharge (Dec 2, 2026 surgery)
meds = [
    {
        "name": "Meloxicam",
        "purpose": "Anti-inflammatory / pain (post-CCL surgery)",
        "schedule": {"times": ["08:00"]},  # once daily with food — confirm exact time with vet
    },
    {
        "name": "Amoxicillin-Clavulanate (Clavamox)",
        "purpose": "Antibiotic — started Dec 3 at 10pm with food",
        "schedule": {"times": ["08:00", "20:00"]},  # twice daily — confirm schedule
    },
    {
        "name": "Gabapentin",
        "purpose": "Nerve pain / post-surgical pain management",
        "schedule": {"times": ["08:00", "14:00", "20:00"]},  # confirm dosing frequency
    },
    {
        "name": "Trazodone",
        "purpose": "Sedative — keeps Fred from overdoing it during recovery",
        "schedule": {"times": ["08:00", "20:00"]},  # confirm schedule
    },
]
for med_data in meds:
    med, created = m.Medication.objects.get_or_create(
        circle=circle,
        care_recipient=fred,
        name=med_data["name"],
        defaults={
            "purpose": med_data["purpose"],
            "schedule": med_data["schedule"],
            "created_by": user,
            "active": True,
        },
    )
    status = "Created" if created else "Already exists"
    print(f"  {status}: {med.name}")

# Recheck appointment (~2 weeks post-surgery = Dec 16)
recheck_time = timezone.datetime(2026, 12, 16, 10, 0, tzinfo=ET)
appt, created = m.Appointment.objects.get_or_create(
    circle=circle,
    care_recipient=fred,
    title="Post-surgery recheck — right stifle",
    defaults={
        "starts_at": recheck_time,
        "location": "Potomac Valley Veterinary Surgical Specialists, 6651 Backlick Rd, Springfield VA",
        "kind": "appointment",
        "created_by": user,
    },
)
print(f"{'Created' if created else 'Already exists'}: recheck appointment Dec 16")

# Recovery milestones as tasks
tasks = [
    ("Ice incision 3–5 min, 3–4× today", None),
    ("Ice incision 3–5 min, 3–4× today — Day 2", None),
    ("Check incision for redness, discharge, swelling", None),
]
for title, due in tasks:
    m.Task.objects.get_or_create(
        circle=circle,
        title=title,
        defaults={"care_recipient": fred, "created_by": user, "status": "open"},
    )

print("\nDone. Next steps:")
print("  1. Go to Settings → invite Hannah with her email")
print("  2. Check medication times against the discharge paper and edit as needed")
print("  3. Turn on push notifications in the browser for reminders")
