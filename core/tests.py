"""Circle-isolation qualification campaign.

Treated like a fault-detection campaign, not a unit test: the goal is to *try to
break* tenant isolation and prove Postgres RLS holds. A user in circle A must
not read or write anything in circle B, and the default (no user set) must
reveal nothing. Enforcement lives in the database (migrations 0002/0003), on a
single ordinary role — no bypass role. Fixtures are seeded under each owner's
own RLS context via acting_as().
"""
import datetime

from django.db import Error as DBError
from django.db import transaction
from django.test import TransactionTestCase

from accounts.models import User
from core import models as m
from core.db import acting_as
from core.services import create_circle

TODAY = datetime.date(2026, 7, 12)

TENANT_MODELS = [
    m.Circle, m.CircleMember, m.CareRecipient, m.Task, m.Medication,
    m.MedicationEvent, m.Provider, m.ProviderAssignment, m.Appointment,
    m.JournalEntry, m.Expense, m.RateSchedule,
]


class CircleIsolationTests(TransactionTestCase):

    def _seed_circle(self, name, owner):
        """Create a fully-populated circle as `owner`, entirely under RLS."""
        with acting_as(owner):
            circle = create_circle(owner, name)  # owner creates + self-joins as admin
            recip = m.CareRecipient.objects.create(circle=circle, name=f"{name}-recipient", created_by=owner)
            task = m.Task.objects.create(circle=circle, care_recipient=recip, title=f"{name}-task", created_by=owner)
            med = m.Medication.objects.create(circle=circle, care_recipient=recip, name="Metformin", created_by=owner)
            event = m.MedicationEvent.objects.create(
                circle=circle, medication=med, event_type=m.MedEventType.ADMINISTERED, performed_by=owner)
            journal = m.JournalEntry.objects.create(
                circle=circle, care_recipient=recip, author=owner, entry_date=TODAY, mood=m.JournalMood.GOOD)
            expense = m.Expense.objects.create(
                circle=circle, category=m.ExpenseCategory.HOME_AIDE, amount_cents=96000, incurred_on=TODAY, created_by=owner)
        return dict(circle=circle, recip=recip, task=task, med=med, event=event,
                    journal=journal, expense=expense)

    def setUp(self):
        self.alice = User.objects.create(email="alice@example.com", full_name="Alice")
        self.bob = User.objects.create(email="bob@example.com", full_name="Bob")
        self.carol = User.objects.create(email="carol@example.com", full_name="Carol")  # no memberships
        self.A = self._seed_circle("A", self.alice)
        self.B = self._seed_circle("B", self.bob)

    # ── the core guarantee ───────────────────────────────────────────────────
    def test_member_sees_only_own_circle(self):
        with acting_as(self.alice):
            self.assertEqual(list(m.Task.objects.values_list("id", flat=True)), [self.A["task"].id])
            self.assertTrue(m.CareRecipient.objects.filter(pk=self.A["recip"].pk).exists())
            self.assertFalse(m.Task.objects.filter(pk=self.B["task"].pk).exists())
            self.assertFalse(m.CareRecipient.objects.filter(pk=self.B["recip"].pk).exists())
            self.assertFalse(m.JournalEntry.objects.filter(pk=self.B["journal"].pk).exists())
            self.assertFalse(m.Expense.objects.filter(pk=self.B["expense"].pk).exists())
            self.assertFalse(m.Medication.objects.filter(pk=self.B["med"].pk).exists())
            self.assertFalse(m.MedicationEvent.objects.filter(pk=self.B["event"].pk).exists())
            with self.assertRaises(m.Task.DoesNotExist):
                m.Task.objects.get(pk=self.B["task"].pk)

    def test_symmetry_bob_sees_only_b(self):
        with acting_as(self.bob):
            self.assertEqual(list(m.Circle.objects.values_list("id", flat=True)), [self.B["circle"].id])
            self.assertFalse(m.Task.objects.filter(pk=self.A["task"].pk).exists())

    # ── fail closed ──────────────────────────────────────────────────────────
    def test_unset_user_sees_nothing(self):
        with acting_as(None):
            for Model in TENANT_MODELS:
                self.assertEqual(Model.objects.count(), 0, f"{Model.__name__} leaked with no user set")

    def test_non_member_sees_nothing(self):
        with acting_as(self.carol):
            for Model in TENANT_MODELS:
                self.assertEqual(Model.objects.count(), 0, f"{Model.__name__} leaked to a non-member")

    # ── writes are scoped too ────────────────────────────────────────────────
    def test_cannot_write_into_other_circle(self):
        with acting_as(self.alice):
            with self.assertRaises(DBError):
                with transaction.atomic():
                    m.Task.objects.create(circle=self.B["circle"], title="sneaky", created_by=self.alice)

    def test_cannot_add_another_user_to_a_circle(self):
        # membership inserts are self-only at the DB layer (user_id must = you).
        # Granting membership to others is a controlled server op, never a raw
        # insert — so alice cannot bulk-add bob by writing a row directly.
        with acting_as(self.alice):
            with self.assertRaises(DBError):
                with transaction.atomic():
                    m.CircleMember.objects.create(
                        circle=self.A["circle"], user=self.bob, role=m.CircleRole.CAREGIVER)

    def test_can_write_into_own_circle(self):
        with acting_as(self.alice):
            t = m.Task.objects.create(circle=self.A["circle"], title="ok", created_by=self.alice)
            self.assertTrue(m.Task.objects.filter(pk=t.pk).exists())

    def test_membership_rows_are_self_only(self):
        with acting_as(self.alice):
            self.assertEqual(set(m.CircleMember.objects.values_list("user_id", flat=True)), {self.alice.id})

    # ── clinical append-only ─────────────────────────────────────────────────
    def test_medication_events_cannot_be_updated_or_deleted(self):
        with acting_as(self.alice):
            with self.assertRaises(DBError):
                with transaction.atomic():
                    m.MedicationEvent.objects.filter(pk=self.A["event"].pk).update(reason="rewrite history")
            with self.assertRaises(DBError):
                with transaction.atomic():
                    m.MedicationEvent.objects.filter(pk=self.A["event"].pk).delete()

    def test_medication_event_correction_can_be_appended(self):
        with acting_as(self.alice):
            corr = m.MedicationEvent.objects.create(
                circle=self.A["circle"], medication=self.A["med"],
                event_type=m.MedEventType.CORRECTION, performed_by=self.alice,
                supersedes=self.A["event"], reason="logged against the wrong dose")
            self.assertIsNotNone(corr.pk)
            self.assertTrue(m.MedicationEvent.objects.filter(pk=self.A["event"].pk).exists())
