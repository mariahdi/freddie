"""Build a populated sample village so families can see the app full of life.

Everything is seeded into a brand-new circle owned by the requesting user and
flagged is_demo=True — it never touches a real family's data, and it can be
deleted in one click. Single-member by design (RLS only lets you insert your
own membership), so it shows one caregiver's-eye view of a lived-in village.
"""
import datetime

from django.db import transaction
from django.utils import timezone

from . import journal_advisor
from . import models as m
from .db import acting_as


def build(owner):
    with transaction.atomic():
        circle = m.Circle.objects.create(
            name="The Rivera family (demo)", created_by=owner,
            is_demo=True, monthly_budget_cents=180000)
        m.CircleMember.objects.create(circle=circle, user=owner, role=m.CircleRole.ORGANIZER)

    # acting_as() recomputes "my circles" from the (now-committed) membership,
    # so the seeded child rows pass RLS insert checks.
    today = timezone.localdate()
    now = timezone.localtime()

    def dt(days, hour, minute=0):
        base = now + datetime.timedelta(days=days)
        return base.replace(hour=hour, minute=minute, second=0, microsecond=0)

    with acting_as(owner):
        rose = m.CareRecipient.objects.create(
            circle=circle, name="Rose Rivera", relationship="Mom / Grandma",
            care_type="Home care", dob=datetime.date(1946, 4, 12), created_by=owner)

        m.CarePlan.objects.create(
            circle=circle,
            topics=["tasks", "medications", "appointments", "journal", "money", "dates", "providers"],
            notifications={"medications": "due", "appointments": "before", "dates": "on", "tasks": "due"},
            updated_by=owner)

        # Tasks — a mix of open, due-soon, and done
        m.Task.objects.create(circle=circle, care_recipient=rose, title="Refill Rose's blood-pressure prescription",
                              due_at=dt(2, 17), assigned_to=owner, created_by=owner)
        m.Task.objects.create(circle=circle, care_recipient=rose, title="Call about physical therapy",
                              due_at=dt(1, 10), created_by=owner)
        m.Task.objects.create(circle=circle, care_recipient=rose, title="Schedule yearly eye exam", created_by=owner)
        m.Task.objects.create(circle=circle, care_recipient=rose, title="Pick up groceries", status="done",
                              completed_by=owner, completed_at=now - datetime.timedelta(hours=5), created_by=owner)

        # Medications — with schedules; log a dose so "taken today" shows
        metformin = m.Medication.objects.create(circle=circle, care_recipient=rose, name="Metformin 500mg",
                                                purpose="Diabetes · with meals", schedule={"times": ["8:00 AM", "6:00 PM"]}, created_by=owner)
        m.Medication.objects.create(circle=circle, care_recipient=rose, name="Lisinopril 10mg",
                                    purpose="Blood pressure", schedule={"times": ["8:00 AM"]}, created_by=owner)
        m.Medication.objects.create(circle=circle, care_recipient=rose, name="Vitamin D",
                                    purpose="Bone health", schedule={"times": ["9:00 AM"]}, created_by=owner)
        m.MedicationEvent.objects.create(circle=circle, medication=metformin,
                                         event_type=m.MedEventType.ADMINISTERED, performed_by=owner)

        # Appointments
        m.Appointment.objects.create(circle=circle, care_recipient=rose, title="Dr. Chen — Cardiology",
                                     starts_at=dt(5, 10, 30), location="Mercy Heart Center", created_by=owner)
        m.Appointment.objects.create(circle=circle, care_recipient=rose, title="Dental cleaning",
                                     starts_at=dt(12, 14), location="Bright Smiles Dental", created_by=owner)

        # Important dates
        m.ImportantDate.objects.create(circle=circle, title="Rose's birthday", on_date=datetime.date(1946, 4, 12),
                                       recurring=True, created_by=owner)
        m.ImportantDate.objects.create(circle=circle, title="Rose & Frank's anniversary", on_date=datetime.date(1968, 6, 3),
                                       recurring=True, created_by=owner)

        # Journal — spread across the past week so "This week" fills in
        for days_ago, mood, obs, text in [
            (5, "good", None, "Rose was in great spirits today. Ate a full lunch and we walked around the block together. Slept well last night."),
            (3, "hard", {"pain": "5"}, "Rough night — Rose didn't sleep well and seemed a little confused this morning. Her appetite was low and she barely ate breakfast."),
            (1, "okay", {"bp": "128/80", "pain": "4"}, "Better day. Hip pain was around a 4 but she managed the stairs with her cane. She lit up during a video call with the grandkids."),
        ]:
            m.JournalEntry.objects.create(
                circle=circle, care_recipient=rose, author=owner,
                entry_date=today - datetime.timedelta(days=days_ago),
                mood=mood, body=text, observations=obs,
                insights=journal_advisor.analyze(text, [], mood, obs))

        # Money — providers + expenses (budget already set on the circle)
        aide = m.Provider.objects.create(circle=circle, name="Anna's Home Care", kind=m.Provider.Kind.AIDE,
                                         specialty="Daily home aide", phone="(555) 204-1180",
                                         monthly_cost_cents=120000, pay_method="venmo", pay_handle="@annas-homecare",
                                         created_by=owner)
        m.Provider.objects.create(circle=circle, name="Dr. Chen", kind=m.Provider.Kind.PHYSICIAN,
                                  specialty="Cardiology", org="Mercy Heart Center", phone="(555) 661-2200", created_by=owner)
        # NB: no payee_id — leave the aide unpaid this month so the demo shows the Pay options
        m.Expense.objects.create(circle=circle, care_recipient=rose, category=m.ExpenseCategory.HOME_AIDE,
                                 amount_cents=90000, out_of_pocket_cents=90000,
                                 incurred_on=today - datetime.timedelta(days=20),
                                 note="Home aide — earlier this month", created_by=owner)
        m.Expense.objects.create(circle=circle, care_recipient=rose, category=m.ExpenseCategory.MEDICATION,
                                 amount_cents=8500, out_of_pocket_cents=8500,
                                 incurred_on=today - datetime.timedelta(days=4), note="Pharmacy copays", created_by=owner)
        m.Expense.objects.create(circle=circle, care_recipient=rose, category=m.ExpenseCategory.MEDICAL,
                                 amount_cents=6000, out_of_pocket_cents=6000,
                                 incurred_on=today - datetime.timedelta(days=9), note="Cardiology copay", created_by=owner)

        # Village wall
        m.Greeting.objects.create(circle=circle, author=owner, body="Thinking of you, Mom. I'll call tonight. 💛")
        m.Greeting.objects.create(circle=circle, author=owner, body="Thank you all for pitching in this week — it means the world.")

    return circle
