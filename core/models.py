"""Willow Village M1–M2 domain models.

Every tenant-scoped table carries `circle` (→ circle_id) and is protected by
Postgres Row-Level Security (see migration 0002_rls). Clinical events are
append-only. Everything is attributed (created_by / performed_by + timestamps).
"""
import secrets
import uuid

from django.conf import settings
from django.db import models

USER = settings.AUTH_USER_MODEL


class UUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


# ── Tenancy ──────────────────────────────────────────────────────────────────
class AppConfig(models.Model):
    """Tiny site-wide settings singleton (no RLS — holds only public content)."""
    welcome_images = models.JSONField(default=dict)  # {slot: data-URI} app snapshots for the welcome email
    vapid_public = models.TextField(blank=True)   # Web Push server key (public — sent to browsers)
    vapid_private = models.TextField(blank=True)  # Web Push private key (PEM); generated once, kept server-side
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "app_config"

    @classmethod
    def get(cls):
        return cls.objects.first() or cls()


class LandingVideo(models.Model):
    """The commercial/overview video shown on the public landing page. Bytes live
    in the DB (survive Render's ephemeral disk); one row, served with Range so it
    plays on iPhones. Kept out of AppConfig so the blob isn't loaded everywhere."""
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField(default=0)
    data = models.BinaryField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "landing_video"


class OutingCategory(models.TextChoices):
    OUTING = "outing", "Outing"
    ERRAND = "errand", "Errand"
    MEAL = "meal", "Meal"
    CALL = "call", "Call or visit"
    ACTIVITY = "activity", "Activity"
    OTHER = "other", "Something else"


class Outing(UUIDModel):
    """Something a member (often the loved one) would like to do and wants
    company or a hand with — a grocery run, a dinner out, a ride to an
    appointment, a FaceTime call. Others volunteer to fill the open spots, and
    it can be marked done like a to-do. May also open up an existing calendar
    activity for a "plus one or two."
    """
    STATUS = [("open", "Open"), ("done", "Done")]
    circle = models.ForeignKey("Circle", on_delete=models.CASCADE, related_name="outings")
    created_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    title = models.CharField(max_length=200)
    category = models.CharField(max_length=20, choices=OutingCategory.choices, default=OutingCategory.OTHER)
    notes = models.CharField(max_length=500, blank=True)
    when_at = models.DateTimeField(null=True, blank=True)         # exact time, if known
    when_text = models.CharField(max_length=120, blank=True)      # or a loose "sometime this week"
    capacity = models.PositiveSmallIntegerField(default=1)        # how many can join (the plus-one/two)
    status = models.CharField(max_length=10, choices=STATUS, default="open")
    source_appointment = models.ForeignKey("Appointment", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        db_table = "outings"
        ordering = ["status", "when_at", "-created_at"]


class OutingSignup(UUIDModel):
    """One member volunteering for / joining an outing."""
    circle = models.ForeignKey("Circle", on_delete=models.CASCADE, related_name="+")
    outing = models.ForeignKey(Outing, on_delete=models.CASCADE, related_name="signups")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")

    class Meta:
        db_table = "outing_signups"
        constraints = [
            models.UniqueConstraint(fields=["outing", "user"], name="uq_outing_user"),
        ]


class Circle(UUIDModel):
    name = models.CharField(max_length=255)
    monthly_budget_cents = models.BigIntegerField(default=0)  # 0 = no budget set
    is_demo = models.BooleanField(default=False)  # sample village, safe to delete
    facetime_link = models.URLField(max_length=500, blank=True)  # reusable family FaceTime link
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "circles"

    def __str__(self):
        return self.name


class CircleRole(models.TextChoices):
    # DB values are kept stable ("admin"/"viewer") so renaming labels needs no
    # data migration; the display names are what families see.
    ORGANIZER = "admin", "Organizer"        # runs the village: money + members
    CAREGIVER = "caregiver", "Caregiver"    # active care team
    LOVED_ONE = "viewer", "Loved one"       # stays in the loop, sends love


class CircleMember(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=16, choices=CircleRole.choices)
    invited_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    notifications = models.JSONField(default=dict)  # this member's own reminder levels
    subscriptions = models.JSONField(default=dict)  # streams they follow (doses, journal, …)
    notif_channels = models.JSONField(default=dict)  # {"email": bool, "sms": bool} — in-app always on
    notifications_seen_at = models.DateTimeField(null=True, blank=True)  # inbox last opened
    loved_config = models.JSONField(default=dict)  # loved one's enabled abilities: {meds, tasks, notes}
    reminders_sent = models.JSONField(default=dict)  # {date: [reminder keys already sent]} — dedup
    organizer_requested = models.BooleanField(default=False)  # loved one asked to graduate to organizer

    class Meta:
        db_table = "circle_members"
        constraints = [
            models.UniqueConstraint(fields=["circle", "user"], name="uq_circle_user"),
        ]


class CareRecipient(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="care_recipients")
    name = models.CharField(max_length=255)
    relationship = models.CharField(max_length=64, blank=True)
    care_type = models.CharField(max_length=64, blank=True)
    dob = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "care_recipients"

    def __str__(self):
        return self.name


# ── Coordination (M2) ────────────────────────────────────────────────────────
class Task(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="tasks")
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks")
    title = models.CharField(max_length=255)
    due_at = models.DateTimeField(null=True, blank=True)
    assigned_to = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    status = models.CharField(max_length=16, default="open")  # open | done
    completed_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "tasks"


class Medication(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="medications")
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.CASCADE, related_name="medications")
    name = models.CharField(max_length=255)
    purpose = models.CharField(max_length=255, blank=True)
    schedule = models.JSONField(null=True, blank=True)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "medications"


class MedEventType(models.TextChoices):
    ADMINISTERED = "administered", "Administered"
    SKIPPED = "skipped", "Skipped"
    REFUSED = "refused", "Refused"
    CORRECTION = "correction", "Correction"


class MedicationEvent(UUIDModel):
    """Append-only clinical telemetry. Never edited or deleted — corrections
    supersede. Immutability is enforced in Postgres (migration 0002_rls)."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="medication_events")
    medication = models.ForeignKey(Medication, on_delete=models.PROTECT, related_name="events")
    event_type = models.CharField(max_length=16, choices=MedEventType.choices)
    scheduled_for = models.DateTimeField(null=True, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)
    performed_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    supersedes = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="superseded_by")
    reason = models.TextField(blank=True)

    class Meta:
        db_table = "medication_events"


class Provider(UUIDModel):
    class Kind(models.TextChoices):
        PHYSICIAN = "physician", "Physician"
        AIDE = "aide", "Aide"
        THERAPIST = "therapist", "Therapist"
        OTHER = "other", "Other"

    class PayMethod(models.TextChoices):
        VENMO = "venmo", "Venmo"
        PAYPAL = "paypal", "PayPal"
        CASHAPP = "cashapp", "Cash App"
        ZELLE = "zelle", "Zelle"

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="providers")
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    specialty = models.CharField(max_length=128, blank=True)
    org = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    monthly_cost_cents = models.BigIntegerField(default=0)  # 0 = not a payee
    pay_method = models.CharField(max_length=12, choices=PayMethod.choices, blank=True)
    pay_handle = models.CharField(max_length=128, blank=True)  # @username / email / $cashtag
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "providers"

    @property
    def monthly_cost(self):
        return self.monthly_cost_cents // 100


class ProviderAssignment(UUIDModel):
    # circle denormalized here so RLS is uniform (scope by circle_id everywhere).
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="provider_assignments")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="assignments")
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.CASCADE, related_name="provider_assignments")

    class Meta:
        db_table = "provider_assignments"
        constraints = [
            models.UniqueConstraint(fields=["provider", "care_recipient"], name="uq_provider_recipient"),
        ]


class Appointment(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="appointments")
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.CASCADE, related_name="appointments")
    provider = models.ForeignKey(Provider, on_delete=models.SET_NULL, null=True, blank=True, related_name="appointments")
    title = models.CharField(max_length=255)
    starts_at = models.DateTimeField()
    location = models.CharField(max_length=255, blank=True)
    kind = models.CharField(max_length=16, default="appointment")  # appointment (medical) | activity (social/community)
    is_community = models.BooleanField(default=False)  # community/facility calendar vs her own
    transport_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "appointments"


class JournalMood(models.TextChoices):
    GOOD = "good", "Good day"
    OKAY = "okay", "Okay"
    HARD = "hard", "Hard day"


class JournalEntry(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="journal_entries")
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.CASCADE, related_name="journal_entries")
    author = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    entry_date = models.DateField()
    mood = models.CharField(max_length=8, choices=JournalMood.choices, blank=True)
    body = models.TextField(blank=True)
    observations = models.JSONField(null=True, blank=True)  # {"bp":"122/78","pain":6}
    symptoms = models.JSONField(null=True, blank=True)      # ["pain","sleep",...]
    photo = models.TextField(blank=True)                    # resized data: URI (browser-side)
    insights = models.JSONField(null=True, blank=True)      # {"tags":[...],"flags":[...],"summary":""}
    # Dog recovery fields
    walk_minutes = models.PositiveSmallIntegerField(null=True, blank=True)  # total walk time today
    incision_ok = models.BooleanField(null=True, blank=True)               # incision looks clean/dry
    cone_on = models.BooleanField(null=True, blank=True)                   # wearing E-collar

    class Meta:
        db_table = "journal_entries"


# ── Money (M4-facing; time series feeds the estimator) ───────────────────────
class ExpenseCategory(models.TextChoices):
    HOME_AIDE = "home_aide", "Home aide"
    LIVE_IN_CARE = "live_in_care", "Live-in care"
    MEDICAL = "medical", "Medical"
    THERAPY = "therapy", "Therapy"
    MEDICATION = "medication", "Medication"
    MEDICARE = "medicare", "Medicare"
    INSURANCE = "insurance", "Insurance"
    OTHER = "other", "Other"


class ExpenseSource(models.TextChoices):
    MANUAL = "manual", "Manual"
    PLAID = "plaid", "Plaid"
    PAYROLL = "payroll", "Payroll"
    IMPORT = "import", "Import"


class Expense(UUIDModel):
    """Clean, categorized spend time series. `incurred_on` is the measurement
    time (y(t)); `recorded_at` guards reporting lag. Amounts are integer cents."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="expenses")
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses")
    payee_id = models.UUIDField(null=True, blank=True)  # FK added with payees in M5
    category = models.CharField(max_length=16, choices=ExpenseCategory.choices)
    amount_cents = models.BigIntegerField()
    currency = models.CharField(max_length=3, default="USD")
    incurred_on = models.DateField()
    out_of_pocket_cents = models.BigIntegerField(default=0)
    insurance_cents = models.BigIntegerField(default=0)
    source = models.CharField(max_length=8, choices=ExpenseSource.choices, default=ExpenseSource.MANUAL)
    recurrence_id = models.UUIDField(null=True, blank=True)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    recorded_at = models.DateTimeField(auto_now_add=True)

    @property
    def dollars(self):
        return self.amount_cents // 100

    class Meta:
        db_table = "expenses"
        indexes = [
            models.Index(fields=["circle", "category", "incurred_on"]),
            models.Index(fields=["circle", "incurred_on"]),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount_cents__gte=0), name="expense_amount_nonneg"),
        ]


class RateSchedule(UUIDModel):
    """Known, dated recurring costs and their scheduled changes — the
    deterministic control input u(t) for the spend estimator (e.g. aide rate
    ↑ Aug 1). Modeled as steps, not inferred from noisy residuals."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="rate_schedules")
    payee_id = models.UUIDField(null=True, blank=True)
    care_recipient = models.ForeignKey(CareRecipient, on_delete=models.SET_NULL, null=True, blank=True, related_name="rate_schedules")
    category = models.CharField(max_length=16, choices=ExpenseCategory.choices)
    amount_cents = models.BigIntegerField()
    period = models.CharField(max_length=16)  # monthly | weekly | per_session
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)  # null = open-ended
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "rate_schedules"


# ── Invites & coordination meetings ──────────────────────────────────────────
def _invite_token():
    return secrets.token_urlsafe(32)


class Invite(UUIDModel):
    """A pending invitation to join a circle. No RLS: looked up by an
    unguessable token so a not-yet-member can accept it. Creation and listing
    are gated in the app (only a circle admin can invite)."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="invites")
    email = models.EmailField(blank=True)  # optional — a link can just be shared
    role = models.CharField(max_length=16, choices=CircleRole.choices, default=CircleRole.CAREGIVER)
    token = models.CharField(max_length=64, unique=True, default=_invite_token)
    invited_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, related_name="+")
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "invites"


class Meeting(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="meetings")
    title = models.CharField(max_length=255)
    scheduled_at = models.DateTimeField()
    video_url = models.URLField(max_length=600, blank=True)   # FaceTime/Zoom links can be long
    location = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "meetings"


class AttendeeResponse(models.TextChoices):
    PENDING = "pending", "Pending"
    ACKNOWLEDGED = "acknowledged", "Acknowledged"   # "I've seen this"
    SIGNED_OFF = "signed_off", "Signed off"         # "I approve / I'm committed"
    DECLINED = "declined", "Declined"


class MeetingAttendee(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="attendees")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    required = models.BooleanField(default=False)  # required vs optional attendee/sign-off
    response = models.CharField(max_length=16, choices=AttendeeResponse.choices, default=AttendeeResponse.PENDING)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "meeting_attendees"
        constraints = [
            models.UniqueConstraint(fields=["meeting", "user"], name="uq_meeting_user"),
        ]


class Greeting(UUIDModel):
    """A note of encouragement / update posted to the village wall — the way
    far-away family stay present without doing logistics."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="greetings")
    author = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    body = models.TextField(blank=True)  # blank when it's just a photo/video
    media = models.TextField(blank=True)  # data-URI: a photo or short video
    media_kind = models.CharField(max_length=8, blank=True)  # "image" | "video" | ""

    class Meta:
        db_table = "greetings"
        ordering = ["-created_at"]


class GreetingFavorite(UUIDModel):
    """A member favoriting a village post."""
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    greeting = models.ForeignKey(Greeting, on_delete=models.CASCADE, related_name="favorites")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")

    class Meta:
        db_table = "greeting_favorites"
        constraints = [
            models.UniqueConstraint(fields=["greeting", "user"], name="uq_greeting_favorite"),
        ]


class GreetingComment(UUIDModel):
    """A short comment on a village post."""
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    greeting = models.ForeignKey(Greeting, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    body = models.CharField(max_length=500)

    class Meta:
        db_table = "greeting_comments"
        ordering = ["created_at"]


class Suggestion(UUIDModel):
    """A family member's idea/comment for the app. May be anonymous (author left
    null) or signed. Each one is filed as a Jira ticket for Mariah to review
    before anything is built."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="suggestions")
    author = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    body = models.TextField()
    jira_key = models.CharField(max_length=32, blank=True)  # filled if the ticket was created
    # new → in_progress → (implemented | planned | declined)
    status = models.CharField(max_length=16, default="new")

    class Meta:
        db_table = "suggestions"
        ordering = ["-created_at"]


class SuggestionLove(UUIDModel):
    """A member showing love for a suggestion — a lightweight upvote so the
    family can rally behind the ideas they want most."""
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    suggestion = models.ForeignKey(Suggestion, on_delete=models.CASCADE, related_name="loves")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")

    class Meta:
        db_table = "suggestion_loves"
        constraints = [
            models.UniqueConstraint(fields=["suggestion", "user"], name="uq_suggestion_love"),
        ]


class Reimbursement(UUIDModel):
    """"I paid $X for the loved one — please pay me back." A request the village
    can see and settle by hand (Venmo/PayPal/etc.); Willow never moves money."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="reimbursements")
    requester = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    amount_cents = models.BigIntegerField()
    note = models.CharField(max_length=255, blank=True)
    pay_method = models.CharField(max_length=16, blank=True)  # venmo|paypal|cashapp|zelle
    pay_handle = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=12, default="open")  # open | settled
    settled_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    settled_at = models.DateTimeField(null=True, blank=True)

    @property
    def amount(self):
        return self.amount_cents / 100

    class Meta:
        db_table = "reimbursements"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount_cents__gte=0), name="reimb_amount_nonneg"),
        ]


# ── In-app chat ──────────────────────────────────────────────────────────────
class Chat(UUIDModel):
    """A conversation in a circle. 'village' = everyone in the circle (auto);
    'group' = a named subset; 'private' = a 1:1."""
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="chats")
    name = models.CharField(max_length=120, blank=True)
    kind = models.CharField(max_length=12, default="group")  # village | group | private
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "chats"


class ChatMember(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="chat_memberships")
    archived = models.BooleanField(default=False)
    last_read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "chat_members"
        constraints = [
            models.UniqueConstraint(fields=["chat", "user"], name="uq_chat_user"),
        ]


class ChatMessage(UUIDModel):
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    body = models.TextField()

    class Meta:
        db_table = "chat_messages"
        ordering = ["created_at"]


class PersonalItem(UUIDModel):
    """A private note / to-do that only its owner can see (for the loved one's
    'my notes & to-dos'). RLS is user-scoped, so no one else in the village
    ever sees them."""
    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="personal_items")
    text = models.CharField(max_length=500)
    done = models.BooleanField(default=False)

    class Meta:
        db_table = "personal_items"
        ordering = ["done", "-created_at"]


class PushSubscription(UUIDModel):
    """A browser/device Web Push endpoint for out-of-app + lock-screen alerts.
    Per-user, spans circles. No RLS (infra, like AppConfig) — the server reads
    recipients' subscriptions to send; views only ever touch your own."""
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)

    class Meta:
        db_table = "push_subscriptions"


class CarePlan(UUIDModel):
    """The village's tailored setup, from the intake questionnaire: which topics
    they track + their reminder levels."""

    circle = models.OneToOneField(Circle, on_delete=models.CASCADE, related_name="care_plan")
    topics = models.JSONField(default=list)          # ["medications", "money", ...]
    notifications = models.JSONField(default=dict)   # {"medications": "due", "dates": "on", ...}
    updated_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        db_table = "care_plans"


class ImportantDate(UUIDModel):
    """Birthdays, anniversaries, med-refill dates, milestones — feeds reminders."""

    circle = models.ForeignKey(Circle, on_delete=models.CASCADE, related_name="important_dates")
    title = models.CharField(max_length=255)
    on_date = models.DateField()
    recurring = models.BooleanField(default=True)  # annual vs one-time
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "important_dates"
        ordering = ["on_date"]
