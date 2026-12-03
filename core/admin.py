"""Back-office admin registrations.

NOTE: admin queries run through the RLS-bound app role, so what a staff user
sees here is still scoped to their circle memberships. True cross-circle
back-office (a support agent viewing any family) needs the BYPASSRLS "admin"
alias wired into a custom AdminSite — deferred (see ADR 0003). For now, admin
sees the circles they belong to.
"""
from django.contrib import admin

from . import models as m

for model in (
    m.Circle, m.CircleMember, m.CareRecipient, m.Task, m.Medication,
    m.MedicationEvent, m.Provider, m.ProviderAssignment, m.Appointment,
    m.JournalEntry, m.Expense, m.RateSchedule,
    m.Invite, m.Meeting, m.MeetingAttendee,
):
    admin.site.register(model)
