"""The reminders engine: computes what needs attention for a circle, honoring
the care plan's notification preferences. Pure read logic — used to surface
in-app alerts now, and (later) to drive push delivery.
"""
from datetime import timedelta

from django.utils import timezone

from . import models as m


def _effective_notif(circle, user):
    """Village defaults (CarePlan), overlaid with this member's own choices."""
    plan = m.CarePlan.objects.filter(circle=circle).first()
    base = dict(plan.notifications) if plan else {}
    cm = m.CircleMember.objects.filter(circle=circle, user=user).first()
    if cm and cm.notifications:
        base.update({k: v for k, v in cm.notifications.items() if v})
    return base


def _next_birthday(dob, today):
    try:
        b = dob.replace(year=today.year)
    except ValueError:  # Feb 29 on a non-leap year
        b = dob.replace(year=today.year, day=28)
    if b < today:
        try:
            b = dob.replace(year=today.year + 1)
        except ValueError:
            b = dob.replace(year=today.year + 1, day=28)
    return (b - today).days


def due_reminders(circle, user):
    """Returns a list of alert dicts (icon/bg/fg/title/sub), most urgent first,
    filtered by this user's effective notification preferences."""
    notif = _effective_notif(circle, user)
    today = timezone.localdate()
    now_hhmm = timezone.localtime().strftime("%H:%M")
    out = []

    # Medications — doses scheduled for earlier today that aren't logged yet
    if notif.get("medications", "due") != "off":
        taken = {}
        for ev in m.MedicationEvent.objects.filter(
                circle=circle, event_type=m.MedEventType.ADMINISTERED, occurred_at__date=today):
            taken[ev.medication_id] = taken.get(ev.medication_id, 0) + 1
        for med in m.Medication.objects.filter(circle=circle, active=True).select_related("care_recipient"):
            times = (med.schedule or {}).get("times", []) if med.schedule else []
            due_by_now = sum(1 for t in times if t <= now_hhmm)
            missing = due_by_now - taken.get(med.id, 0)
            if missing > 0:
                who = med.care_recipient.name if med.care_recipient else circle.name
                out.append(dict(icon="ti-pill", bg="var(--bd)", fg="var(--tdr)", urgency=0,
                                key=f"med:{med.id}:{due_by_now}",
                                title=f"Medication due — {who}",
                                sub=f"{med.name}: {missing} dose{'s' if missing > 1 else ''} not logged yet today."))

    # Tasks assigned to this user that are past due
    if notif.get("tasks", "due") != "off":
        now = timezone.now()
        for t in m.Task.objects.filter(circle=circle, assigned_to=user).exclude(status="done").select_related("care_recipient"):
            if t.due_at and t.due_at <= now:
                who = f" {t.care_recipient.name}." if t.care_recipient else ""
                out.append(dict(icon="ti-checkbox", bg="var(--bw)", fg="var(--tw)", urgency=0,
                                key=f"task:{t.id}",
                                title=f"Task due — {t.title}", sub=f"Assigned to you.{who}"))

    # Appointments — within the next 2 days
    if notif.get("appointments", "before") != "off":
        soon = timezone.now() + timedelta(days=2)
        for ap in m.Appointment.objects.filter(
                circle=circle, starts_at__gte=timezone.now(), starts_at__lte=soon).select_related("care_recipient"):
            when = timezone.localtime(ap.starts_at).strftime("%a %b %d · %I:%M %p")
            out.append(dict(icon="ti-calendar", bg="var(--ba)", fg="var(--ta)", urgency=1,
                            key=f"appt:{ap.id}",
                            title=f"Appointment — {ap.care_recipient.name}", sub=f"{ap.title} · {when}"))

    # Birthdays & important dates — within 7 days
    if notif.get("dates", "on") != "off":
        for r in m.CareRecipient.objects.filter(circle=circle).exclude(dob__isnull=True):
            days = _next_birthday(r.dob, today)
            if days <= 7:
                when = "today 🎂" if days == 0 else ("tomorrow" if days == 1 else f"in {days} days")
                out.append(dict(icon="ti-cake", bg="#FBEAF0", fg="#72243E", urgency=2,
                                key=f"bday:{r.id}",
                                title=f"{r.name}'s birthday", sub=f"Coming up {when}."))
        for d in m.ImportantDate.objects.filter(circle=circle):
            days = _next_birthday(d.on_date, today) if d.recurring else (d.on_date - today).days
            if 0 <= days <= 7:
                when = "today" if days == 0 else ("tomorrow" if days == 1 else f"in {days} days")
                out.append(dict(icon="ti-calendar-event", bg="#FBEAF0", fg="#72243E", urgency=2,
                                key=f"date:{d.id}",
                                title=d.title, sub=f"Coming up {when}."))

    # Journal nudge — daily, if nothing logged today
    if notif.get("journal", "off") == "daily":
        for r in m.CareRecipient.objects.filter(circle=circle):
            if not m.JournalEntry.objects.filter(circle=circle, care_recipient=r, entry_date=today).exists():
                out.append(dict(icon="ti-pencil", bg="var(--bw)", fg="var(--tw)", urgency=3,
                                key=f"journal:{r.id}",
                                title=f"Journal — {r.name}", sub="No entry yet today. However it went is fine."))

    out.sort(key=lambda a: a["urgency"])
    return out
