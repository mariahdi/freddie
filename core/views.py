import calendar as _calendar
import datetime
import functools
import hmac
import json
import math
import re
from collections import defaultdict
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.core import signing
from django.core.cache import cache
from django.db import connection, transaction
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from . import activity
from . import demo as demo_seed
from . import email as emailmod
from . import jira
from . import push as pushmod
from . import journal_advisor
from . import models as m
from . import sms as smsmod
from . import vision
from .db import acting_as
from . import reminders
from . import services


def _member_circle(request, circle_id):
    """Fetch a circle the user belongs to. RLS hides others → 404."""
    circle = m.Circle.objects.filter(pk=circle_id).first()
    if circle is None:
        raise Http404("No such circle")
    return circle


def require_cap(capability):
    """Gate a circle action on the viewer's role. GET requests pass through so a
    read-only member can still open a page; only the actual change is blocked
    (and the template already hides the form). Wrap inside @login_required."""
    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, circle_id, *args, **kwargs):
            if request.method != "GET" and not services.request_can(request, circle_id, capability):
                return HttpResponseForbidden("You don't have permission to do that in this village.")
            return view(request, circle_id, *args, **kwargs)
        return wrapped
    return decorator


def _greeting():
    h = timezone.localtime().hour
    return "morning" if h < 12 else ("afternoon" if h < 18 else "evening")


def _first_name(user):
    return (user.full_name or user.email).split()[0]


def _parse_times(raw):
    """"8:00 AM, 8:00 PM" / "08:00, 20:00" -> sorted ['08:00', '20:00']."""
    fmts = ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p")
    out = []
    for chunk in (raw or "").split(","):
        c = chunk.strip().upper()
        if not c:
            continue
        for fmt in fmts:
            try:
                out.append(datetime.datetime.strptime(c, fmt).strftime("%H:%M"))
                break
            except ValueError:
                continue
    return sorted(set(out))


def _annotate_med_status(circle, meds):
    """Mutates each med with today's dose status (times/taken/remaining/overdue)."""
    today = timezone.localdate()
    now_hhmm = timezone.localtime().strftime("%H:%M")
    taken = {}
    for ev in m.MedicationEvent.objects.filter(
            circle=circle, event_type=m.MedEventType.ADMINISTERED, occurred_at__date=today):
        taken[ev.medication_id] = taken.get(ev.medication_id, 0) + 1
    for med in meds:
        times = (med.schedule or {}).get("times", []) if med.schedule else []
        med.times = times
        med.scheduled_count = len(times)
        med.taken_today = taken.get(med.id, 0)
        med.remaining = max(0, med.scheduled_count - med.taken_today)
        due_by_now = sum(1 for t in times if t <= now_hhmm)
        med.overdue = med.taken_today < due_by_now
        med.doses = [{"time": t, "taken": idx < med.taken_today} for idx, t in enumerate(times)]
    return meds


def _annotate_greeting_feedback(greetings, user):
    """Mutates greeting rows with favorite + comment metadata for the UI."""
    if not greetings:
        return greetings
    ids = [g.id for g in greetings]
    favorites = list(m.GreetingFavorite.objects.filter(greeting_id__in=ids))
    comments = list(m.GreetingComment.objects.filter(greeting_id__in=ids)
                    .select_related("author").order_by("created_at"))
    fav_by_greeting = defaultdict(set)
    for f in favorites:
        fav_by_greeting[f.greeting_id].add(f.user_id)
    com_by_greeting = defaultdict(list)
    for c in comments:
        com_by_greeting[c.greeting_id].append(c)
    me = getattr(user, "pk", None)
    for g in greetings:
        fans = fav_by_greeting.get(g.id, set())
        rows = com_by_greeting.get(g.id, [])
        g.favorite_count = len(fans)
        g.i_favorited = bool(me and me in fans)
        g.comment_rows = rows
        g.comment_count = len(rows)
    return greetings


def _notify_member_channels(circle, user, kind, title, body, url):
    """Best-effort notify one member across push/email/text per their settings."""
    cm = m.CircleMember.objects.filter(circle=circle, user=user).first()
    if not cm:
        return
    followed = activity.followed_kinds(cm)
    if followed is not None and kind not in followed:
        return
    channels = cm.notif_channels or {}
    quiet = pushmod.in_quiet_hours(channels)
    if not quiet:
        pushmod.send_to_user(user, title, body, url, tag=kind)
    if channels.get("email") and user.email:
        emailmod.send_email(user.email, title, f"<p>{body}</p>")
    if channels.get("sms") and user.phone and not quiet:
        link = settings.SITE_URL.rstrip("/") + url
        smsmod.send_sms(user.phone, f"{title} — {body}\n{link}")


# ── Home tab ─────────────────────────────────────────────────────────────────
@login_required
def circle_detail(request, circle_id):
    circle = _member_circle(request, circle_id)
    # The loved one gets a big, simple, single-purpose screen: a rotating cycle of
    # family messages they can reply to (text or video). Nothing else to parse.
    if services.effective_role(request, circle.id) == m.CircleRole.LOVED_ONE:
        return _loved_home(request, circle)
    recipients = list(m.CareRecipient.objects.filter(circle=circle))
    today = timezone.localdate()
    open_tasks = m.Task.objects.filter(circle=circle).exclude(status="done").order_by("due_at")
    # For the list, keep things checked off *today* visible (open first, then
    # today's completed) — they roll off tomorrow.
    today_tasks = (m.Task.objects.filter(circle=circle)
                   .exclude(status="done", completed_at__date__lt=today)
                   .select_related("care_recipient", "assigned_to").order_by("status", "due_at"))
    for r in recipients:
        r.open_count = open_tasks.filter(care_recipient=r).count()
    spend_cents = sum(e.amount_cents for e in m.Expense.objects.filter(circle=circle))
    active_meds = list(m.Medication.objects.filter(circle=circle, active=True))
    _annotate_med_status(circle, active_meds)
    alerts = reminders.due_reminders(circle, request.user)
    greetings = list(m.Greeting.objects.filter(circle=circle).select_related("author")[:8])
    _annotate_greeting_feedback(greetings, request.user)
    ctx = {
        "circle": circle, "active": "plan",
        "alerts": alerts[:4],
        "alert_count": len(alerts),
        "greeting": _greeting(), "first_name": _first_name(request.user),
        "recipients": recipients,
        "members": m.CircleMember.objects.filter(circle=circle).select_related("user"),
        "n_recipients": len(recipients),
        "n_tasks": open_tasks.count(),
        "today_tasks": list(today_tasks[:10]),
        "greetings": greetings,
        "has_plan": m.CarePlan.objects.filter(circle=circle).exists(),
        "is_creator": circle.created_by_id == request.user.pk,
    }
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).first()
    ctx["notif_unread"], _ = activity.inbox_for(circle, cm)
    open_outings, _done = _outing_rows(circle, request.user)
    ctx["open_outings"] = open_outings[:4]
    ctx["n_outings"] = len(open_outings)
    return render(request, "circle_home.html", ctx)


def _loved_home(request, circle):
    """The loved one's simplified screen: a big rotating cycle of family
    messages (with photos/videos) plus one big way to reply."""
    greetings = list(m.Greeting.objects.filter(circle=circle)
                     .select_related("author")[:30])  # newest first; cycle opens here
    _annotate_greeting_feedback(greetings, request.user)
    today = timezone.localdate()
    todays = list(m.Appointment.objects.filter(
        circle=circle, is_community=False, starts_at__date=today).order_by("starts_at"))
    ctx = {
        "circle": circle, "active": "plan",
        "first_name": _first_name(request.user),
        "greeting": _greeting(),
        "greetings": greetings,
        "todays": todays,
    }
    # Extra abilities the organizer has switched on for this loved one (CARE-27/28)
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).only("loved_config", "organizer_requested").first()
    cfg = (cm.loved_config if cm else {}) or {}
    ctx["loved_cfg"] = cfg
    ctx["organizer_requested"] = bool(cm and cm.organizer_requested)
    open_rows, _ = _outing_rows(circle, request.user)
    ctx["my_outings"] = open_rows[:4]
    if cfg.get("meds"):
        meds = list(m.Medication.objects.filter(circle=circle, active=True).select_related("care_recipient"))
        _annotate_med_status(circle, meds)
        ctx["loved_meds"] = meds
    if cfg.get("tasks"):
        ctx["loved_tasks"] = list(m.Task.objects.filter(circle=circle, assigned_to=request.user)
                                  .exclude(status="done", completed_at__date__lt=today)
                                  .order_by("status", "due_at")[:15])
    if cfg.get("notes"):
        ctx["loved_items"] = list(m.PersonalItem.objects.filter(user=request.user, circle=circle)[:60])
    return render(request, "loved_home.html", ctx)


def _loved_can(request, circle, key):
    """The requester is the real loved one AND the organizer enabled `key`."""
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).only("role", "loved_config").first()
    return bool(cm and cm.role == m.CircleRole.LOVED_ONE and (cm.loved_config or {}).get(key))


@login_required
def loved_log_dose(request, circle_id, med_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST" and _loved_can(request, circle, "meds"):
        med = m.Medication.objects.filter(pk=med_id, circle=circle).first()
        if med:
            m.MedicationEvent.objects.create(circle=circle, medication=med,
                event_type=m.MedEventType.ADMINISTERED, performed_by=request.user)
            who = request.user.full_name or request.user.email
            pushmod.notify_stream(circle, "med_doses", request.user, "Medication",
                                  f"{who} took {med.name}", reverse("circle_medication", args=[circle.id]))
    return redirect("circle_detail", circle_id=circle.id)


@login_required
def loved_toggle_task(request, circle_id, task_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST" and _loved_can(request, circle, "tasks"):
        t = m.Task.objects.filter(pk=task_id, circle=circle, assigned_to=request.user).first()
        if t:  # toggle both ways so she can un-check
            if t.status == "done":
                t.status, t.completed_by, t.completed_at = "open", None, None
            else:
                t.status, t.completed_by, t.completed_at = "done", request.user, timezone.now()
            t.save()
    return redirect("circle_detail", circle_id=circle.id)


@login_required
def loved_add_item(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST" and _loved_can(request, circle, "notes"):
        text = (request.POST.get("text") or "").strip()
        if text:
            m.PersonalItem.objects.create(circle=circle, user=request.user, text=text[:500])
    return redirect("circle_detail", circle_id=circle.id)


@login_required
def loved_item_action(request, circle_id, item_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST" and _loved_can(request, circle, "notes"):
        it = m.PersonalItem.objects.filter(pk=item_id, user=request.user).first()
        if it:
            if request.POST.get("action") == "delete":
                it.delete()
            else:
                it.done = not it.done
                it.save(update_fields=["done"])
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("manage_members")
def set_loved_config(request, circle_id):
    """Organizer chooses what a loved one can see/do (CARE-27)."""
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        member = m.CircleMember.objects.filter(circle=circle, pk=request.POST.get("member_id")).first()
        if member and member.role == m.CircleRole.LOVED_ONE:
            member.loved_config = {k: bool(request.POST.get(k)) for k in ("meds", "tasks", "notes")}
            member.save(update_fields=["loved_config"])
    return redirect("circle_team", circle_id=circle.id)


# ── Outings & sign-ups ───────────────────────────────────────────────────────
# Things a member (often the loved one) would like to do and wants company or a
# hand with. Others volunteer to fill the open spots; they behave like to-dos.
OUTING_CATS = [
    ("outing", "Outing", "ti-map-pin"),
    ("errand", "Errand", "ti-shopping-cart"),
    ("meal", "Meal", "ti-tools-kitchen-2"),
    ("call", "Call or visit", "ti-video"),
    ("activity", "Activity", "ti-confetti"),
    ("other", "Something else", "ti-sparkles"),
]
_OUTING_ICON = {k: ic for k, _, ic in OUTING_CATS}


def _outing_rows(circle, user):
    """Split outings into open/done, annotated with sign-ups and spots left."""
    rows = (m.Outing.objects.filter(circle=circle)
            .select_related("created_by", "completed_by")
            .prefetch_related("signups__user"))
    open_rows, done_rows = [], []
    for o in rows:
        subs = list(o.signups.all())
        o.joiner_names = [_first_name(s.user) for s in subs]
        o.joined = any(s.user_id == user.pk for s in subs)
        o.spots_left = max(0, o.capacity - len(subs))
        o.full = o.spots_left == 0
        o.icon = _OUTING_ICON.get(o.category, "ti-sparkles")
        o.mine = o.created_by_id == user.pk
        (done_rows if o.status == "done" else open_rows).append(o)
    return open_rows, done_rows


@login_required
def circle_outings(request, circle_id):
    circle = _member_circle(request, circle_id)
    open_rows, done_rows = _outing_rows(circle, request.user)
    today = timezone.localdate()
    already = {o.source_appointment_id for o in open_rows if o.source_appointment_id}
    openable = [a for a in m.Appointment.objects.filter(
        circle=circle, is_community=False, starts_at__date__gte=today).order_by("starts_at")[:25]
        if a.id not in already]
    role = services.effective_role(request, circle.id)
    return render(request, "circle_outings.html", {
        "circle": circle, "active": "outings",
        "open_rows": open_rows, "done_rows": done_rows[:12],
        "openable": openable, "cats": OUTING_CATS,
        "is_loved_one": role == m.CircleRole.LOVED_ONE,
        "can_manage": services.request_can(request, circle.id, "edit_care"),
    })


@login_required
def add_outing(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        src = None
        appt_id = request.POST.get("appointment_id")
        if appt_id:
            src = m.Appointment.objects.filter(circle=circle, pk=appt_id).first()
        title = (request.POST.get("title") or "").strip() or (src.title if src else "")
        if title:
            cat = request.POST.get("category")
            if cat not in dict(m.OutingCategory.choices):
                cat = "activity" if src else "other"
            try:
                cap = max(1, min(20, int(request.POST.get("capacity"))))
            except (TypeError, ValueError):
                cap = 1
            when_at = parse_datetime(request.POST.get("when_at") or "")
            if when_at and timezone.is_naive(when_at):
                when_at = timezone.make_aware(when_at)
            if src and not when_at:
                when_at = src.starts_at
            o = m.Outing.objects.create(
                circle=circle, created_by=request.user, title=title[:200], category=cat,
                notes=(request.POST.get("notes") or "").strip()[:500],
                when_at=when_at, when_text=(request.POST.get("when_text") or "").strip()[:120],
                capacity=cap, source_appointment=src)
            pushmod.notify_stream(circle, "outings", request.user, "Helping hand needed 🤝",
                                  f"{_first_name(request.user)} needs a hand: {o.title}",
                                  reverse("circle_outings", args=[circle.id]))
    return redirect("circle_outings", circle_id=circle.id)


@login_required
def outing_signup(request, circle_id, outing_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        o = m.Outing.objects.filter(circle=circle, pk=outing_id, status="open").first()
        if o:
            existing = m.OutingSignup.objects.filter(outing=o, user=request.user).first()
            if existing:
                existing.delete()                       # tapping again = leave
            elif m.OutingSignup.objects.filter(outing=o).count() < o.capacity:
                m.OutingSignup.objects.create(circle=circle, outing=o, user=request.user)
                if o.created_by_id and o.created_by_id != request.user.pk:
                    pushmod.send_to_user(o.created_by, "Someone's in! 🎉",
                        f"{_first_name(request.user)} signed up for “{o.title}”.",
                        reverse("circle_outings", args=[circle.id]), tag="outings")
    return redirect("circle_outings", circle_id=circle.id)


@login_required
def outing_action(request, circle_id, outing_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        o = m.Outing.objects.filter(circle=circle, pk=outing_id).first()
        # the person who asked, or anyone on the care team, can manage it
        if o and (o.created_by_id == request.user.pk or services.request_can(request, circle.id, "edit_care")):
            action = request.POST.get("action")
            if action == "done":
                o.status, o.completed_at, o.completed_by = "done", timezone.now(), request.user
                o.save(update_fields=["status", "completed_at", "completed_by"])
            elif action == "reopen":
                o.status, o.completed_at, o.completed_by = "open", None, None
                o.save(update_fields=["status", "completed_at", "completed_by"])
            elif action == "delete":
                o.delete()
    return redirect("circle_outings", circle_id=circle.id)


# ── Growing up: loved one → organizer of their own care ──────────────────────
@login_required
def request_organizer(request, circle_id):
    """The loved one asks to help manage their own care. Organizers approve."""
    circle = _member_circle(request, circle_id)
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).first()
    if request.method == "POST" and cm and cm.role == m.CircleRole.LOVED_ONE:
        cm.organizer_requested = True
        cm.save(update_fields=["organizer_requested"])
        organizers = [x.user for x in m.CircleMember.objects.filter(
            circle=circle, role=m.CircleRole.ORGANIZER).select_related("user")]
        pushmod.notify_circle_users(circle, organizers, "A step forward 🌱",
            f"{_first_name(request.user)} would like to help manage their own care.",
            reverse("circle_team", args=[circle.id]), tag="members")
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("manage_members")
def approve_organizer(request, circle_id):
    """Organizer approves (or sets aside) a loved one's request to graduate."""
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        member = m.CircleMember.objects.filter(
            circle=circle, pk=request.POST.get("member_id"), organizer_requested=True).first()
        if member:
            if request.POST.get("action") == "approve":
                ok, _ = services.set_member_role(circle, member, m.CircleRole.ORGANIZER)
                if ok and member.user:
                    pushmod.send_to_user(member.user, "Welcome aboard 🌿",
                        f"You can now help manage {circle.name}.",
                        reverse("circle_detail", args=[circle.id]), tag="members")
            member.organizer_requested = False
            member.save(update_fields=["organizer_requested"])
    return redirect("circle_team", circle_id=circle.id)


@login_required
def circle_care(request, circle_id):
    # Retired tab — content now lives under Calendar / Journal / Medication.
    circle = _member_circle(request, circle_id)
    return redirect("circle_detail", circle_id=circle.id)


# ── Calendar tab ─────────────────────────────────────────────────────────────
def _next_occurrence(d, today):
    """The next date an important date falls on (this year or next for yearly
    ones), or None if a one-off has already passed."""
    od = d.on_date
    if not od:
        return None
    if not d.recurring:
        return od if od >= today else None
    for year in (today.year, today.year + 1):
        try:
            cand = od.replace(year=year)
        except ValueError:              # Feb 29 in a non-leap year
            cand = od.replace(year=year, day=28)
        if cand >= today:
            return cand
    return None


def _loved_calendar(request, circle):
    """A big, one-day-at-a-time agenda for the loved one: everything coming up,
    grouped by day, no filters or forms — just what's happening and when."""
    today = timezone.localdate()
    horizon = today + datetime.timedelta(days=120)
    items = []
    for ap in m.Appointment.objects.filter(
            circle=circle, is_community=False, starts_at__date__gte=today).order_by("starts_at"):
        lt = timezone.localtime(ap.starts_at)
        items.append({"date": lt.date(), "time": lt, "sort": lt.time(),
                      "label": ap.title, "sub": ap.location, "icon": "ti-calendar-event"})
    for mtg in m.Meeting.objects.filter(circle=circle, scheduled_at__date__gte=today).order_by("scheduled_at"):
        lt = timezone.localtime(mtg.scheduled_at)
        items.append({"date": lt.date(), "time": lt, "sort": lt.time(),
                      "label": mtg.title, "sub": "Family call", "icon": "ti-video"})
    for d in m.ImportantDate.objects.filter(circle=circle):
        occ = _next_occurrence(d, today)
        if occ and occ <= horizon:
            items.append({"date": occ, "time": None, "sort": datetime.time.min,
                          "label": d.title, "sub": "Special day", "icon": "ti-cake"})
    items.sort(key=lambda x: (x["date"], x["sort"]))
    days = []
    for it in items:
        if not days or days[-1]["date"] != it["date"]:
            days.append({"date": it["date"], "is_today": it["date"] == today, "items": []})
        days[-1]["items"].append(it)
    return render(request, "loved_calendar.html", {
        "circle": circle, "active": "calendar", "days": days, "today": today,
    })


@login_required
def circle_calendar(request, circle_id):
    circle = _member_circle(request, circle_id)
    if services.effective_role(request, circle.id) == m.CircleRole.LOVED_ONE:
        return _loved_calendar(request, circle)
    appts = list(m.Appointment.objects.filter(circle=circle, is_community=False).order_by("starts_at").select_related("care_recipient"))
    for ap in appts:
        st = ap.starts_at.astimezone(datetime.timezone.utc)
        en = (ap.starts_at + datetime.timedelta(hours=1)).astimezone(datetime.timezone.utc)
        ap.gcal_url = ("https://calendar.google.com/calendar/render?action=TEMPLATE&text=" + quote(ap.title)
                       + "&dates=" + st.strftime("%Y%m%dT%H%M%SZ") + "/" + en.strftime("%Y%m%dT%H%M%SZ")
                       + (("&location=" + quote(ap.location)) if ap.location else ""))
        ap.starts_local = timezone.localtime(ap.starts_at).strftime("%Y-%m-%dT%H:%M")
    appointments = [a for a in appts if a.kind != "activity"]
    activities = [a for a in appts if a.kind == "activity"]
    # community (facility) events + which are already on her calendar
    mine = {(a.title, a.starts_at) for a in appts}
    community = list(m.Appointment.objects.filter(circle=circle, is_community=True).order_by("starts_at"))
    cat_counts = {}
    for c in community:
        c.on_hers = (c.title, c.starts_at) in mine
        c.cat_key, c.cat_label = categorize_event(c.title)
        cat_counts[c.cat_key] = cat_counts.get(c.cat_key, 0) + 1
    # category chips in EVENT_CATS order (then "Other"), only those present
    order = [k for k, _, _ in EVENT_CATS] + ["other"]
    labels = dict((k, lbl) for k, lbl, _ in EVENT_CATS)
    labels["other"] = "Other"
    community_cats = [{"key": k, "label": labels[k], "count": cat_counts[k]}
                      for k in order if k in cat_counts]
    ctx = {
        "circle": circle, "active": "calendar",
        "recipients": m.CareRecipient.objects.filter(circle=circle),
        "appointments": appointments,
        "activities": activities,
        "all_events": appts,
        "community": community,
        "community_cats": community_cats,
        "important_dates": m.ImportantDate.objects.filter(circle=circle),
        "members": m.CircleMember.objects.filter(circle=circle).select_related("user"),
        "meetings": m.Meeting.objects.filter(circle=circle).order_by("scheduled_at"),
        "cal": _calendar_view(request, circle),
    }
    token = signing.dumps({"c": str(circle.id), "u": str(circle.created_by_id)}, salt=CAL_FEED_SALT)
    feed_url = request.build_absolute_uri(reverse("calendar_feed", args=[token]))
    ctx["cal_feed_url"] = feed_url
    ctx["cal_feed_webcal"] = "webcal://" + feed_url.split("://", 1)[-1]
    return render(request, "circle_calendar.html", ctx)


# ── Medication tab ───────────────────────────────────────────────────────────
@login_required
def circle_medication(request, circle_id):
    circle = _member_circle(request, circle_id)
    if services.effective_role(request, circle.id) == m.CircleRole.LOVED_ONE:
        return redirect("circle_detail", circle_id=circle.id)  # simple view: no meds tab
    meds = list(m.Medication.objects.filter(circle=circle, active=True).select_related("care_recipient"))
    _annotate_med_status(circle, meds)
    return render(request, "circle_medication.html", {
        "circle": circle, "active": "meds",
        "recipients": m.CareRecipient.objects.filter(circle=circle),
        "medications": meds,
    })


# ── Journal tab ──────────────────────────────────────────────────────────────
@login_required
def circle_journal(request, circle_id):
    circle = _member_circle(request, circle_id)
    entries = list(m.JournalEntry.objects.filter(circle=circle)
                   .order_by("-entry_date", "-created_at")
                   .select_related("care_recipient", "author")[:30])
    week_cutoff = timezone.localdate() - datetime.timedelta(days=7)
    week_entries = [e for e in entries if e.entry_date >= week_cutoff]
    week = journal_advisor.weekly_overview(week_entries)
    if week["count"]:
        ck = f"jweek:{circle.id}:{week_entries[0].id}:{week['count']}"
        summary = cache.get(ck)
        if summary is None:
            summary = journal_advisor.week_summary_ai(week_entries) or ""
            cache.set(ck, summary, 43200)  # 12h; keyed by latest entry so it refreshes on new entries
        week["summary"] = summary
    return render(request, "circle_journal.html", {
        "circle": circle, "active": "journal",
        "recipients": m.CareRecipient.objects.filter(circle=circle),
        "journal": entries, "week": week,
        "moods": m.JournalMood.choices,
        "symptom_options": journal_advisor.SYMPTOM_OPTIONS,
    })


# ── Demo village & housekeeping ──────────────────────────────────────────────
@login_required
def seed_demo(request):
    if request.method != "POST":
        return redirect("dashboard")
    existing = m.Circle.objects.filter(is_demo=True, created_by=request.user).first()
    if existing:
        return redirect("circle_detail", circle_id=existing.id)
    circle = demo_seed.build(request.user)
    return redirect("circle_detail", circle_id=circle.id)


@login_required
def delete_circle(request, circle_id):
    circle = _member_circle(request, circle_id)
    # Safety: this route only ever deletes a demo village, and only its creator's.
    if request.method == "POST" and circle.is_demo and circle.created_by_id == request.user.pk:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("SET LOCAL app.allow_med_delete = '1'")  # open the append-only hatch for this txn
            # Clinical events use a PROTECT FK to medications — remove them first,
            # then the circle cascade can take everything else.
            m.MedicationEvent.objects.filter(circle=circle).delete()
            circle.delete()
        return redirect("dashboard")
    return redirect("circle_detail", circle_id=circle.id)


def welcome(request):
    return render(request, "welcome.html", {
        "welcome_url": request.build_absolute_uri(reverse("welcome")),
        "share_text": (
            "Our family is using this to keep up with care — appointments, medications, "
            "and updates all in one place. Take a look:"),
    })


def healthz(request):
    """Liveness probe for Render — no DB, no template, so a DB blip can't fail
    the health check and trigger a restart of the whole instance."""
    return HttpResponse("ok", content_type="text/plain")


def faq(request):
    """Plain-language Q&A — the written help."""
    return render(request, "faq.html", {})


def privacy(request):
    return render(request, "privacy.html", {})


def terms(request):
    return render(request, "terms.html", {})


def landing_video(request):
    """Public: stream the landing-page video, with HTTP Range so it plays on iOS."""
    v = m.LandingVideo.objects.first()
    if v is None:
        raise Http404("No video")
    data = bytes(v.data)
    total = len(data)
    ctype = v.content_type or "video/mp4"
    rng = request.META.get("HTTP_RANGE", "")
    if rng.startswith("bytes="):
        first, _, last = rng[6:].partition("-")
        try:
            start = int(first) if first else 0
            end = int(last) if last else total - 1
        except ValueError:
            start, end = 0, total - 1
        end = min(end, total - 1)
        if start > end or start >= total:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{total}"
            return resp
        resp = HttpResponse(data[start:end + 1], status=206, content_type=ctype)
        resp["Content-Range"] = f"bytes {start}-{end}/{total}"
    else:
        resp = HttpResponse(data, content_type=ctype)
    resp["Accept-Ranges"] = "bytes"
    resp["Cache-Control"] = "public, max-age=3600"
    return resp


@login_required
def set_landing_video(request):
    """Owner uploads (or removes) the landing-page commercial video."""
    if not _is_owner(request):
        return HttpResponseForbidden("Only the app owner can change the landing video.")
    if request.method == "POST":
        if request.POST.get("remove"):
            m.LandingVideo.objects.all().delete()
        else:
            f = request.FILES.get("video")
            # Cap kept low: the video is served by loading it into memory, and the
            # free tier only has 512MB — a big file would OOM the box.
            if f and f.size <= 40 * 1024 * 1024 and (f.content_type or "").startswith("video/"):
                raw = f.read()
                m.LandingVideo.objects.all().delete()   # keep just one
                m.LandingVideo.objects.create(content_type=f.content_type, size=len(raw), data=raw)
    return redirect("dashboard")


@login_required
def app_stats(request):
    """Owner-only: how many people have signed up, across the whole app.
    (The users table has no RLS, so these counts are global and accurate.)"""
    if not _is_owner(request):
        return HttpResponseForbidden("This page is for the app owner.")
    from accounts.models import User
    now = timezone.now()
    users = User.objects.all()
    return render(request, "app_stats.html", {
        "total": users.count(),
        "active": users.filter(is_active=True).count(),
        "with_phone": users.exclude(phone="").count(),
        "last7": users.filter(date_joined__gte=now - datetime.timedelta(days=7)).count(),
        "last30": users.filter(date_joined__gte=now - datetime.timedelta(days=30)).count(),
        "recent": list(users.order_by("-date_joined")[:12]),
    })


def learn(request):
    # "How it works" is now the Q&A — send anyone landing here to the FAQ.
    return redirect("faq")


# App snapshots embedded in the welcome email. Email clients block data-URIs,
# so we store the upload as a data-URI but serve it back as a real image URL.
WELCOME_SHOTS = [
    ("hero", "Home screen", "Shows up top, right under the welcome note."),
    ("learn", "How it works", "Sits inside the “See how it works” card."),
    ("notif", "Notifications", "Sits inside the “Choose your notifications” card."),
    ("hands", "Helping Hands", "Sits inside the “Ask for a hand” card."),
    ("profile", "Your profile", "Sits inside the “Add your details” card."),
    ("suggest", "Suggestion board", "Sits inside the “Share ideas” card."),
]
WELCOME_SHOT_KEYS = {k for k, _, _ in WELCOME_SHOTS}


def _is_owner(request):
    return (request.user.is_authenticated
            and (request.user.email or "").lower() in
            [e.lower() for e in settings.SUGGESTIONS_OWNER_EMAILS])


def welcome_image(request, key):
    """Public: serve a stored welcome-email snapshot as a real image."""
    import base64
    data = (m.AppConfig.get().welcome_images or {}).get(key) or ""
    if not data.startswith("data:image/") or "," not in data:
        raise Http404("No such image")
    header, b64 = data.split(",", 1)
    ctype = header[5:].split(";", 1)[0] or "image/jpeg"
    try:
        raw = base64.b64decode(b64)
    except Exception:
        raise Http404("Bad image")
    resp = HttpResponse(raw, content_type=ctype)
    resp["Cache-Control"] = "public, max-age=86400"
    return resp


@login_required
def welcome_studio(request):
    if not _is_owner(request):
        return HttpResponseForbidden("Only the app owner can edit the welcome email.")
    imgs = m.AppConfig.get().welcome_images or {}
    shots = [{"key": k, "label": lbl, "help": hlp, "image": imgs.get(k, "")}
             for k, lbl, hlp in WELCOME_SHOTS]
    return render(request, "welcome_studio.html", {"shots": shots})


@login_required
def set_welcome_image(request):
    if not _is_owner(request):
        return HttpResponseForbidden("Only the app owner can edit the welcome email.")
    if request.method == "POST":
        slot = request.POST.get("slot")
        if slot in WELCOME_SHOT_KEYS:
            cfg = m.AppConfig.get()
            imgs = dict(cfg.welcome_images or {})
            img = request.POST.get("image") or ""
            if request.POST.get("remove_img"):
                imgs.pop(slot, None)
            elif img.startswith("data:image/") and len(img) < 3_000_000:
                imgs[slot] = img
            cfg.welcome_images = imgs
            cfg.save()
    return redirect("welcome_studio")


@login_required
def welcome_preview(request):
    if not _is_owner(request):
        return HttpResponseForbidden("Only the app owner can preview the welcome email.")
    from . import welcome

    def page(inner):
        # Full-page, mobile-sized wrapper so the email fills the screen (not a
        # tiny zoomed-out column) and reads like an email preview.
        return HttpResponse(
            '<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Welcome email preview</title></head>'
            '<body style="margin:0;background:#dedbce;padding:14px">'
            '<div style="max-width:600px;margin:0 auto;box-shadow:0 6px 28px rgba(0,0,0,.14)">'
            + inner + '</div></body></html>')

    mems = list(m.CircleMember.objects.filter(user=request.user).select_related("circle"))
    cm = next((x for x in mems if not x.circle.is_demo), None)  # a real village, never the demo
    if cm is None:
        return page(
            '<div style="background:#fff;padding:28px 24px;font-family:-apple-system,Segoe UI,Arial,sans-serif;color:#2E322B">'
            '<h2 style="margin:0 0 8px">Preview uses your family village</h2>'
            '<p style="line-height:1.5;color:#5B6153;margin:0">The only village on your account right now is the '
            'sample one (the Riveras). Create your family\'s village, then preview again and the welcome email '
            'will use its name.</p></div>')
    html = welcome.welcome_html(cm.circle, request.user, request.build_absolute_uri("/"))
    return page(html)


def _owner_family_village(user):
    """The owner's real (non-demo) family village, if any."""
    for cm in m.CircleMember.objects.filter(user=user).select_related("circle"):
        if not cm.circle.is_demo and services.owner_family_circle(cm.circle):
            return cm.circle
    return None


@login_required
def welcome_test(request):
    """Owner sends the welcome email to their own inbox, as a test."""
    if not _is_owner(request):
        return HttpResponseForbidden("Only the app owner can do that.")
    ok = False
    if request.method == "POST":
        circle = _owner_family_village(request.user)
        if circle and request.user.email:
            from . import welcome, email as emailmod
            base = request.build_absolute_uri("/")
            ok = emailmod.send_email(request.user.email,
                                     f"Welcome to {circle.name} on Willow Village 🌿",
                                     welcome.welcome_html(circle, request.user, base))
    return redirect(f"{reverse('welcome_studio')}?tested={'1' if ok else '0'}")


@login_required
def welcome_send_all(request):
    """Owner sends the welcome email to everyone in the family village."""
    if not _is_owner(request):
        return HttpResponseForbidden("Only the app owner can do that.")
    sent = 0
    if request.method == "POST":
        circle = _owner_family_village(request.user)
        if circle:
            from . import welcome, email as emailmod
            base = request.build_absolute_uri("/")
            for cm in m.CircleMember.objects.filter(circle=circle).select_related("user"):
                if cm.user.email and emailmod.send_email(
                        cm.user.email, f"Welcome to {circle.name} on Willow Village 🌿",
                        welcome.welcome_html(circle, cm.user, base)):
                    sent += 1
    return redirect(f"{reverse('welcome_studio')}?sent={sent}")


# ── Money tab ────────────────────────────────────────────────────────────────
CAT_COLORS = {
    "home_aide": "#862633", "live_in_care": "#1D9E75", "medical": "#185FA5",
    "therapy": "#D4537E", "medication": "#7F77DD", "medicare": "#BA7517",
    "insurance": "#3B6D11", "other": "#888780",
}
PROVIDER_CAT = {"physician": "medical", "aide": "home_aide", "therapist": "therapy", "other": "other"}

CARE_TOPICS = [
    ("tasks", "Daily tasks & to-dos"),
    ("medications", "Medications"),
    ("appointments", "Appointments"),
    ("journal", "Journal & mood"),
    ("money", "Costs & budget"),
    ("dates", "Birthdays & important dates"),
    ("providers", "Providers & contacts"),
]
CARE_NOTIFS = [
    ("tasks", "Task reminders (assigned to you)", [("off", "Off"), ("due", "When due")]),
    ("medications", "Medication reminders", [("off", "Off"), ("due", "When a dose is due"), ("daily", "Once a day")]),
    ("appointments", "Appointment reminders", [("off", "Off"), ("before", "The day before"), ("morning", "Morning of")]),
    ("journal", "Journal nudges", [("off", "Off"), ("daily", "Daily"), ("weekly", "Weekly")]),
    ("dates", "Birthday & important-date reminders", [("off", "Off"), ("on", "On")]),
    ("summary", "Weekly village summary", [("off", "Off"), ("on", "On")]),
]


@login_required
@require_cap("edit_care")
def care_setup(request, circle_id):
    circle = _member_circle(request, circle_id)
    plan = m.CarePlan.objects.filter(circle=circle).first()
    recipient = m.CareRecipient.objects.filter(circle=circle).first()
    if request.method == "POST":
        rname = (request.POST.get("recipient_name") or "").strip()
        dob = parse_date(request.POST.get("recipient_dob") or "")
        rel = (request.POST.get("recipient_relationship") or "").strip()
        if rname:
            if recipient:
                recipient.name, recipient.relationship = rname, rel
                if dob:
                    recipient.dob = dob
                recipient.save()
            else:
                m.CareRecipient.objects.create(
                    circle=circle, name=rname, relationship=rel, dob=dob, created_by=request.user)
        notif = {k: (request.POST.get("notify_" + k) or "off") for k, _, _ in CARE_NOTIFS}
        m.CarePlan.objects.update_or_create(circle=circle, defaults={
            "topics": request.POST.getlist("topics"), "notifications": notif,
            "updated_by": request.user})
        return redirect("circle_detail", circle_id=circle.id)
    return render(request, "care_setup.html", {
        "circle": circle, "recipient": recipient,
        "topics_all": CARE_TOPICS, "notifs_all": CARE_NOTIFS,
        "sel_topics": plan.topics if plan else [t for t, _ in CARE_TOPICS],
        "notif_vals": plan.notifications if plan else {},
    })


@login_required
def circle_money(request, circle_id):
    circle = _member_circle(request, circle_id)
    # Money is organizer-only. Caregivers coordinate care; the loved one just
    # stays in the loop — neither sees the finances.
    if not services.request_can(request, circle.id, "manage_money"):
        return redirect("circle_detail", circle_id=circle.id)
    month_start = timezone.localdate().replace(day=1)
    month = list(m.Expense.objects.filter(circle=circle, incurred_on__gte=month_start).select_related("care_recipient"))
    total = sum(e.amount_cents for e in month)
    labels = dict(m.ExpenseCategory.choices)
    by_cat = {}
    for e in month:
        by_cat[e.category] = by_cat.get(e.category, 0) + e.amount_cents
    cat_rows = [{
        "label": labels.get(c, c), "dollars": cents // 100,
        "pct": round(cents * 100 / total) if total else 0,
        "color": CAT_COLORS.get(c, "#862633"),
    } for c, cents in sorted(by_cat.items(), key=lambda kv: -kv[1])]
    # donut arc geometry (r=38)
    circ = 2 * math.pi * 38
    cum = 0.0
    for row in cat_rows:
        seg = row["pct"] / 100 * circ
        row["dash"] = f"{seg:.1f} {circ - seg:.1f}"
        row["offset"] = f"{-cum:.1f}"
        cum += seg
    budget = circle.monthly_budget_cents
    paid_ids = {str(e.payee_id) for e in month if e.payee_id}
    payees = list(m.Provider.objects.filter(circle=circle).exclude(monthly_cost_cents=0))
    for p in payees:
        p.paid_this_month = str(p.id) in paid_ids

    # ── Cost projection: last 6 months actual + next 3 months estimated ──
    ym = []
    yy, mm = timezone.localdate().year, timezone.localdate().month
    for _ in range(6):
        ym.append((yy, mm))
        mm -= 1
        if mm == 0:
            mm, yy = 12, yy - 1
    ym.reverse()
    hist_start = datetime.date(ym[0][0], ym[0][1], 1)
    buckets = defaultdict(int)
    for e in m.Expense.objects.filter(circle=circle, incurred_on__gte=hist_start):
        buckets[(e.incurred_on.year, e.incurred_on.month)] += e.amount_cents
    hist = [{"label": datetime.date(y, mo, 1).strftime("%b"), "cents": buckets.get((y, mo), 0),
             "projected": False} for y, mo in ym]
    recent = [h["cents"] for h in hist[-3:]]
    avg3 = sum(recent) // max(1, len(recent))
    run_rate = sum(p.monthly_cost_cents for p in payees)  # recurring commitments
    projected_monthly = max(avg3, run_rate)
    fy, fm = timezone.localdate().year, timezone.localdate().month
    proj = []
    for _ in range(3):
        fm += 1
        if fm == 13:
            fm, fy = 1, fy + 1
        proj.append({"label": datetime.date(fy, fm, 1).strftime("%b"),
                     "cents": projected_monthly, "projected": True})
    proj_series = hist + proj
    peak = max([s["cents"] for s in proj_series] + [1])
    for s in proj_series:
        s["h"] = round(s["cents"] * 100 / peak)
        s["dollars"] = s["cents"] // 100
    open_reimbs = list(m.Reimbursement.objects.filter(circle=circle, status="open"))
    ctx = {
        "circle": circle, "active": "money",
        "payees": payees,
        "reimb_count": len(open_reimbs),
        "reimb_owed": sum(r.amount_cents for r in open_reimbs) / 100,
        "total": total // 100, "budget": budget // 100,
        "over": (total - budget) // 100 if budget and total > budget else 0,
        "remaining": (budget - total) // 100 if budget and total <= budget else 0,
        "cat_rows": cat_rows,
        "proj_series": proj_series,
        "projected_monthly": projected_monthly // 100,
        "projected_year": projected_monthly * 12 // 100,
        "run_rate": run_rate // 100,
        "expenses": sorted(month, key=lambda e: e.incurred_on, reverse=True)[:15],
        "recipients": m.CareRecipient.objects.filter(circle=circle),
        "categories": m.ExpenseCategory.choices,
        "is_creator": circle.created_by_id == request.user.pk,
    }
    return render(request, "circle_money.html", ctx)


# ── Team tab ─────────────────────────────────────────────────────────────────
@login_required
def circle_team(request, circle_id):
    circle = _member_circle(request, circle_id)
    all_inv = list(m.Invite.objects.filter(circle=circle))
    family_link = next((i for i in all_inv if not i.email), None)
    if family_link is None and services.is_admin(request.user, circle.id):
        family_link = services.invite_member(circle, request.user, "", m.CircleRole.CAREGIVER)
        all_inv.append(family_link)
    invites = [i for i in all_inv if i.email]  # specific-person invites
    for inv in all_inv:
        inv.join_link = request.build_absolute_uri(reverse("join", args=[inv.token]))
        inv.share_subject = f"Join {circle.name} on Willow Village"
        inv.share_body = (
            f"Come join our family's circle for {circle.name} on Willow Village — it's where "
            "we keep track of her care together. Tap the link, make a quick account, and you're "
            f"in: {inv.join_link}")
    meetings = list(m.Meeting.objects.filter(circle=circle).order_by("scheduled_at").prefetch_related("attendees__user"))
    for mtg in meetings:
        mtg.my_att = next((att for att in mtg.attendees.all() if att.user_id == request.user.pk), None)
    ctx = {
        "circle": circle, "active": "team",
        "members": m.CircleMember.objects.filter(circle=circle).select_related("user"),
        "invites": invites,
        "family_link": family_link,
        "meetings": meetings,
        "is_admin": services.is_admin(request.user, circle.id),
        "roles": m.CircleRole.choices,
        "providers": m.Provider.objects.filter(circle=circle),
        "provider_kinds": m.Provider.Kind.choices,
    }
    return render(request, "circle_team.html", ctx)


# ── Add actions (all member-scoped; RLS enforces the writes) ─────────────────
@login_required
@require_cap("edit_care")
def add_recipient(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        if name:
            m.CareRecipient.objects.create(
                circle=circle, name=name,
                relationship=(request.POST.get("relationship") or "").strip(),
                care_type=(request.POST.get("care_type") or "").strip(),
                created_by=request.user)
    return redirect("circle_detail", circle_id=circle.id)


_TASK_BULLET_RE = re.compile(r"^\s*(?:[-*•·▪◦‣o]|\d{1,3}[.)]|\(\d{1,3}\)|\[[ xX]?\]|☐|□|✓|✔)\s+")


def _split_task_list(raw):
    """Turn a pasted list into separate task titles.

    Splits on new lines (and semicolons), strips common bullet/number/checkbox
    markers, and drops blank lines. A single line with no list markers just
    comes back as one task, so normal single-task adds are unaffected.
    """
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    parts = []
    for line in text.split("\n"):
        for chunk in line.split(";"):
            chunk = _TASK_BULLET_RE.sub("", chunk).strip()
            if chunk:
                parts.append(chunk)
    return parts


@login_required
@require_cap("edit_care")
def add_task(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        titles = _split_task_list(request.POST.get("title"))
        if titles:
            due = parse_datetime(request.POST.get("due_at") or "")
            if due and timezone.is_naive(due):
                due = timezone.make_aware(due)
            recipient_id = request.POST.get("care_recipient") or None
            assigned_id = request.POST.get("assigned_to") or None
            for title in titles[:100]:
                m.Task.objects.create(
                    circle=circle, title=title,
                    care_recipient_id=recipient_id,
                    assigned_to_id=assigned_id,
                    due_at=due, created_by=request.user)
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def toggle_task(request, circle_id, task_id):
    circle = _member_circle(request, circle_id)
    t = m.Task.objects.filter(pk=task_id, circle=circle).first()
    if t:
        if t.status == "done":
            t.status, t.completed_by, t.completed_at = "open", None, None
            t.save()
        else:
            t.status, t.completed_by, t.completed_at = "done", request.user, timezone.now()
            t.save()
            who = request.user.full_name or request.user.email
            pushmod.notify_stream(circle, "tasks", request.user, "Task done",
                                  f"{who} completed “{t.title}”", reverse("circle_detail", args=[circle.id]))
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def add_medication(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        rid = request.POST.get("care_recipient") or None
        if name and rid:
            times = _parse_times(request.POST.get("times"))
            m.Medication.objects.create(
                circle=circle, name=name, care_recipient_id=rid,
                purpose=(request.POST.get("purpose") or "").strip(),
                schedule={"times": times} if times else None,
                created_by=request.user)
    return redirect("circle_medication", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def log_dose(request, circle_id, med_id):
    circle = _member_circle(request, circle_id)
    med = m.Medication.objects.filter(pk=med_id, circle=circle).first()
    if med:
        m.MedicationEvent.objects.create(
            circle=circle, medication=med,
            event_type=m.MedEventType.ADMINISTERED, performed_by=request.user)
        who = request.user.full_name or request.user.email
        pushmod.notify_stream(circle, "med_doses", request.user, "Medication",
                              f"{who} logged {med.name}", reverse("circle_medication", args=[circle.id]))
    return redirect("circle_medication", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def add_journal(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        rid = request.POST.get("care_recipient") or None
        body = (request.POST.get("body") or "").strip()
        if rid and body:
            obs = {}
            for key in ("bp", "pain", "appetite"):
                v = (request.POST.get(key) or "").strip()
                if v:
                    obs[key] = v
            symptoms = [s for s in request.POST.getlist("symptoms") if s]
            mood = request.POST.get("mood") or ""
            photo = request.POST.get("photo") or ""
            if not (photo.startswith("data:image/") and len(photo) < 3_000_000):
                photo = ""
            insights = journal_advisor.analyze(body, symptoms, mood, obs)
            # Dog recovery fields
            walk_raw = (request.POST.get("walk_minutes") or "").strip()
            walk_minutes = int(walk_raw) if walk_raw.isdigit() else None
            incision_raw = request.POST.get("incision_ok")
            incision_ok = True if incision_raw == "yes" else (False if incision_raw == "no" else None)
            cone_raw = request.POST.get("cone_on")
            cone_on = True if cone_raw == "yes" else (False if cone_raw == "no" else None)
            m.JournalEntry.objects.create(
                circle=circle, care_recipient_id=rid, author=request.user,
                entry_date=timezone.localdate(), mood=mood, body=body,
                observations=obs or None, symptoms=symptoms or None,
                photo=photo, insights=insights,
                walk_minutes=walk_minutes, incision_ok=incision_ok, cone_on=cone_on)
            who = request.user.full_name or request.user.email
            pushmod.notify_stream(circle, "journal", request.user, "Journal",
                                  f"{who} added a journal note", reverse("circle_journal", args=[circle.id]))
    return redirect("circle_journal", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def add_appointment(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        rid = request.POST.get("care_recipient") or None
        title = (request.POST.get("title") or "").strip()
        when = parse_datetime(request.POST.get("starts_at") or "")
        if when and timezone.is_naive(when):
            when = timezone.make_aware(when)
        if rid and title and when:
            m.Appointment.objects.create(
                circle=circle, care_recipient_id=rid, title=title, starts_at=when,
                location=(request.POST.get("location") or "").strip(),
                created_by=request.user)
    return redirect("circle_calendar", circle_id=circle.id)


_EVENT_LINE = re.compile(r"^\s*(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})\s*([ap])m?\.?\s+(.+?)\s*$", re.I)

EVENT_CATS = [
    ("faith", "Faith", ["church", "mass", "communion", "rosary", "bible", "shabbat", "rabbi", "chapel", "saint", "prayer", "fellowship", "catholic", "christian", "faith"]),
    ("fitness", "Fitness", ["training", "workout", "aerobic", "zumba", "yoga", "fitness", "walking", "balance", "sit & be", "crunch", "movement", "dance", "clogger", "tai chi", "volleyball"]),
    ("games", "Games", ["game", "bingo", "bridge", "poker", "quiddler", "scrabble", "rummy", "jongg", "canasta", "trivia", "jeopardy", "dice", "tile", "cranium", "telestration", "mexican train", "rummikub", "sequence", "quiz", "domino", "bowling"]),
    ("music", "Music", ["concert", "sing", "piano", "vocal", "guitar", "music", "drumming", "karaoke", "soiree", "soirée", "harp"]),
    ("arts", "Arts & crafts", ["art", "paint", "craft", "quilt", "flower arrang", "knit", "crochet", "greeting card", "drawing", "studio", "creative writing", "coloring", "butterfly"]),
    ("dining", "Food & dining", ["cafe", "café", "dinner", "lunch", "brunch", "picnic", "happy hour", "supper", "dessert", "food truck", "coffee", "champagne", "latte", "byob", "brewed", "tea &"]),
    ("outing", "Outings & trips", ["trip", "shopping", "tour", "farmer", "bookmobile", "market", "drop off"]),
    ("learning", "Learning", ["presentation", "lecture", "learn", "documentary", "history", "workshop", "tech support", "discussion", "civilization", "seminar"]),
    ("movie", "Movies", ["movie", "film", "cinema"]),
    ("social", "Social", ["social", "club", "meeting", "chit-chat", "party", "gathering", "mingle"]),
    ("wellness", "Wellness", ["meditation", "mindful", "blood pressure", "biometric", "health", "wellness"]),
]


def categorize_event(title):
    t = title.lower()
    for key, label, kws in EVENT_CATS:
        if any(k in t for k in kws):
            return key, label
    return "other", "Other"


def _render_event_picker(request, circle, rid, pairs):
    """pairs = list of (datetime, title). Renders the pick-what-she-likes chooser."""
    cands = []
    for when, title in pairs:
        title = (title or "").strip()
        if not title:
            continue
        key, label = categorize_event(title)
        cands.append({"iso": when.strftime("%Y-%m-%dT%H:%M"),
                      "day": when.strftime("%a, %b ") + str(when.day),
                      "time": when.strftime("%I:%M %p").lstrip("0").lower(),
                      "title": title, "cat": key, "cat_label": label,
                      "value": when.strftime("%Y-%m-%dT%H:%M") + "|" + title})
    cands.sort(key=lambda c: c["iso"])
    groups, cur = [], None
    for c in cands:
        if cur is None or cur["day"] != c["day"]:
            cur = {"day": c["day"], "items": []}
            groups.append(cur)
        cur["items"].append(c)
    seen, cats = set(), []
    for c in cands:
        if c["cat"] not in seen:
            seen.add(c["cat"])
            cats.append((c["cat"], c["cat_label"]))
    return render(request, "events_pick.html", {
        "circle": circle, "active": "calendar", "recipient_id": rid or "",
        "groups": groups, "cats": cats, "count": len(cands)})


def _save_community(request, circle, pairs):
    """Save every parsed event to the community (facility) calendar, deduped."""
    rid = m.CareRecipient.objects.filter(circle=circle).values_list("id", flat=True).first()
    if not rid:
        return redirect(f"{reverse('circle_calendar', args=[circle.id])}?calendar=community")
    added = 0
    for when, title in pairs:
        title = (title or "").strip()
        if not title:
            continue
        aware = timezone.make_aware(when) if timezone.is_naive(when) else when
        if m.Appointment.objects.filter(circle=circle, is_community=True, title=title, starts_at=aware).exists():
            continue
        m.Appointment.objects.create(circle=circle, care_recipient_id=rid, title=title,
                                     starts_at=aware, is_community=True, created_by=request.user)
        added += 1
    return redirect(f"{reverse('circle_calendar', args=[circle.id])}?calendar=community&added={added}")


@login_required
@require_cap("edit_care")
def events_browse(request, circle_id):
    """Parse a pasted text schedule → chooser (Grandma's) or save all (Community)."""
    circle = _member_circle(request, circle_id)
    if request.method != "POST":
        return redirect("circle_calendar", circle_id=circle.id)
    try:
        year = int(request.POST.get("year") or timezone.localdate().year)
    except (ValueError, TypeError):
        year = timezone.localdate().year
    pairs = []
    for raw in (request.POST.get("events") or "").splitlines():
        mo = _EVENT_LINE.match(raw)
        if not mo:
            continue
        mm, dd, hh, mi, ap, title = mo.groups()
        hour = int(hh) % 12 + (12 if ap.lower() == "p" else 0)
        try:
            pairs.append((datetime.datetime(year, int(mm), int(dd), hour, int(mi)), title))
        except ValueError:
            continue
    if request.POST.get("community"):
        return _save_community(request, circle, pairs)
    return _render_event_picker(request, circle, request.POST.get("care_recipient") or "", pairs)


_MONTHS = {mn.lower(): i for i, mn in enumerate(_calendar.month_name) if mn}
_MONTHS.update({mn.lower(): i for i, mn in enumerate(_calendar.month_abbr) if mn})


def _parse_scan_date(text, year):
    """Handle whatever the vision model returns: 7/22, 7-22, July 22, Jul 22,
    22 July, 2026-07-25, July 22 2026."""
    t = str(text or "").strip()
    mo = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)  # ISO
    if mo:
        y, m2, d = int(mo.group(1)), int(mo.group(2)), int(mo.group(3))
    else:
        mo = re.match(r"(\d{1,2})[/\-.](\d{1,2})", t)  # 7/22 7-22
        if mo:
            y, m2, d = year, int(mo.group(1)), int(mo.group(2))
        else:
            mo = re.match(r"([A-Za-z]+)\.?\s+(\d{1,2})", t)  # July 22 / Jul 22
            if mo and mo.group(1).lower() in _MONTHS:
                y, m2, d = year, _MONTHS[mo.group(1).lower()], int(mo.group(2))
            else:
                mo = re.match(r"(\d{1,2})\s+([A-Za-z]+)", t)  # 22 July
                if mo and mo.group(2).lower() in _MONTHS:
                    y, m2, d = year, _MONTHS[mo.group(2).lower()], int(mo.group(1))
                else:
                    return None
    try:
        return datetime.date(y, m2, d)
    except ValueError:
        return None


def _parse_scan_time(text):
    """11:00am, 1:30 PM, 2 pm, 2pm, 11am, 14:00, or bare hour → (hour, minute)."""
    t = str(text or "").strip().lower().replace(".", "")
    mo = re.match(r"(\d{1,2})(?::(\d{2}))?\s*([ap])m", t)
    if mo:
        return int(mo.group(1)) % 12 + (12 if mo.group(3) == "p" else 0), int(mo.group(2) or 0)
    mo = re.match(r"(\d{1,2}):(\d{2})", t)
    if mo:
        return int(mo.group(1)), int(mo.group(2))
    mo = re.match(r"(\d{1,2})$", t)
    if mo:
        return int(mo.group(1)), 0
    return None


@login_required
@require_cap("edit_care")
def events_scan(request, circle_id):
    """Read events off uploaded/photographed calendar images, then show the chooser."""
    circle = _member_circle(request, circle_id)
    if request.method != "POST":
        return redirect("circle_calendar", circle_id=circle.id)
    try:
        year = int(request.POST.get("year") or timezone.localdate().year)
    except (ValueError, TypeError):
        year = timezone.localdate().year
    events, reason = vision.extract_events(request.POST.getlist("images"), year)
    cal_url = reverse("circle_calendar", args=[circle.id])
    if events is None:
        return redirect(f"{cal_url}?scanerr={reason}")   # no_key / no_images / error
    pairs = []
    for ev in events:
        dt = _parse_scan_date(ev.get("date", ""), year)
        title = str(ev.get("title", "")).strip()
        if not (dt and title):
            continue
        hh, mn = _parse_scan_time(ev.get("time", "")) or (9, 0)  # default 9:00 so it still loads
        pairs.append((datetime.datetime(dt.year, dt.month, dt.day, hh, mn), title))
    if not pairs:
        return redirect(f"{cal_url}?scanerr=empty")      # read the photo, but found no events
    if request.POST.get("community"):
        return _save_community(request, circle, pairs)
    return _render_event_picker(request, circle, request.POST.get("care_recipient") or "", pairs)


@login_required
@require_cap("edit_care")
def import_events(request, circle_id):
    """Bulk-add calendar events from a pasted schedule.

    One per line: `M/D H:MMam Title`  e.g. `7/22 11:00am Cousins Maine Lobster Truck`
    Year defaults to the given year. Skips lines that don't parse and duplicates.
    """
    circle = _member_circle(request, circle_id)
    added = skipped = 0
    if request.method == "POST":
        rid = request.POST.get("care_recipient") or None
        try:
            year = int(request.POST.get("year") or timezone.localdate().year)
        except (ValueError, TypeError):
            year = timezone.localdate().year
        picks = request.POST.getlist("pick")
        if rid and picks:
            # From the chooser: each value is "YYYY-MM-DDTHH:MM|Title"
            for val in picks:
                iso, _, title = val.partition("|")
                title = title.strip()
                try:
                    when = timezone.make_aware(datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M"))
                except ValueError:
                    skipped += 1
                    continue
                if not title or m.Appointment.objects.filter(
                        circle=circle, care_recipient_id=rid, title=title, starts_at=when).exists():
                    continue
                m.Appointment.objects.create(circle=circle, care_recipient_id=rid, kind="activity",
                                             title=title, starts_at=when, created_by=request.user)
                added += 1
        elif rid:
            for raw in (request.POST.get("events") or "").splitlines():
                if not raw.strip():
                    continue
                mo = _EVENT_LINE.match(raw)
                if not mo:
                    skipped += 1
                    continue
                mm, dd, hh, mi, ap, title = mo.groups()
                hour = int(hh) % 12 + (12 if ap.lower() == "p" else 0)
                try:
                    when = timezone.make_aware(datetime.datetime(year, int(mm), int(dd), hour, int(mi)))
                except ValueError:
                    skipped += 1
                    continue
                title = title.strip()
                if m.Appointment.objects.filter(circle=circle, care_recipient_id=rid,
                                                title=title, starts_at=when).exists():
                    continue
                m.Appointment.objects.create(circle=circle, care_recipient_id=rid, kind="activity",
                                             title=title, starts_at=when, created_by=request.user)
                added += 1
    return redirect(f"{reverse('circle_calendar', args=[circle.id])}?added={added}&skipped={skipped}")


@login_required
@require_cap("edit_care")
def edit_appointment(request, circle_id, appt_id):
    """Edit or delete a calendar entry (CARE-4)."""
    circle = _member_circle(request, circle_id)
    ap = m.Appointment.objects.filter(pk=appt_id, circle=circle).first()
    if ap and request.method == "POST":
        if request.POST.get("delete"):
            ap.delete()
        else:
            title = (request.POST.get("title") or "").strip()
            when = parse_datetime(request.POST.get("starts_at") or "")
            if when and timezone.is_naive(when):
                when = timezone.make_aware(when)
            if title:
                ap.title = title
            if when:
                ap.starts_at = when
            ap.location = (request.POST.get("location") or "").strip()
            ap.save()
    return redirect("circle_calendar", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def copy_to_grandmas(request, circle_id, appt_id):
    """Mark a community event as one she's going to — copies it onto her calendar."""
    circle = _member_circle(request, circle_id)
    src = m.Appointment.objects.filter(pk=appt_id, circle=circle, is_community=True).first()
    if src and request.method == "POST":
        exists = m.Appointment.objects.filter(circle=circle, is_community=False,
                                              title=src.title, starts_at=src.starts_at).exists()
        if not exists:
            m.Appointment.objects.create(circle=circle, care_recipient=src.care_recipient,
                                         title=src.title, starts_at=src.starts_at, kind="activity",
                                         location=src.location, created_by=request.user)
    return redirect(f"{reverse('circle_calendar', args=[circle.id])}?calendar=community")


@login_required
def edit_greeting(request, circle_id, greeting_id):
    """Edit or delete your own village message (CARE-6)."""
    circle = _member_circle(request, circle_id)
    g = m.Greeting.objects.filter(pk=greeting_id, circle=circle, author=request.user).first()
    if g and request.method == "POST":
        if request.POST.get("delete"):
            g.delete()
        else:
            body = (request.POST.get("body") or "").strip()
            if body:
                g.body = body
                g.save(update_fields=["body"])
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def edit_journal(request, circle_id, entry_id):
    """Edit or delete your own journal entry (CARE-10)."""
    circle = _member_circle(request, circle_id)
    j = m.JournalEntry.objects.filter(pk=entry_id, circle=circle, author=request.user).first()
    if j and request.method == "POST":
        if request.POST.get("delete"):
            j.delete()
        else:
            body = (request.POST.get("body") or "").strip()
            mood = request.POST.get("mood") or ""
            if body:
                j.body, j.mood = body, mood
                j.insights = journal_advisor.analyze(body, j.symptoms or [], mood, j.observations or {})
                j.save(update_fields=["body", "mood", "insights"])
    return redirect("circle_journal", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def edit_task(request, circle_id, task_id):
    """Edit or delete a to-do."""
    circle = _member_circle(request, circle_id)
    t = m.Task.objects.filter(pk=task_id, circle=circle).first()
    if t and request.method == "POST":
        if request.POST.get("delete"):
            t.delete()
        else:
            title = (request.POST.get("title") or "").strip()
            if title:
                t.title = title
            due = parse_datetime(request.POST.get("due_at") or "")
            if due and timezone.is_naive(due):
                due = timezone.make_aware(due)
            t.due_at = due
            t.assigned_to_id = request.POST.get("assigned_to") or None
            t.save()
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def edit_medication(request, circle_id, med_id):
    """Edit a medication, or archive it (delete = set inactive so dose history is kept)."""
    circle = _member_circle(request, circle_id)
    med = m.Medication.objects.filter(pk=med_id, circle=circle).first()
    if med and request.method == "POST":
        if request.POST.get("delete"):
            med.active = False
            med.save(update_fields=["active"])
        else:
            name = (request.POST.get("name") or "").strip()
            if name:
                med.name = name
            med.purpose = (request.POST.get("purpose") or "").strip()
            times = _parse_times(request.POST.get("times"))
            med.schedule = {"times": times} if times else None
            med.save()
    return redirect("circle_medication", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def edit_date(request, circle_id, date_id):
    """Edit or delete an important date."""
    circle = _member_circle(request, circle_id)
    d = m.ImportantDate.objects.filter(pk=date_id, circle=circle).first()
    if d and request.method == "POST":
        if request.POST.get("delete"):
            d.delete()
        else:
            title = (request.POST.get("title") or "").strip()
            on = parse_date(request.POST.get("on_date") or "")
            if title:
                d.title = title
            if on:
                d.on_date = on
            d.recurring = bool(request.POST.get("recurring"))
            d.save()
    return redirect("circle_calendar", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def edit_recipient(request, circle_id, recipient_id):
    """Edit a loved one's details."""
    circle = _member_circle(request, circle_id)
    r = m.CareRecipient.objects.filter(pk=recipient_id, circle=circle).first()
    if r and request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        if name:
            r.name = name
        r.relationship = (request.POST.get("relationship") or "").strip()
        r.care_type = (request.POST.get("care_type") or "").strip()
        r.save()
    return redirect("circle_detail", circle_id=circle.id)


@login_required
@require_cap("edit_care")
def delete_events(request, circle_id):
    """Bulk-delete calendar events, or clear them all (reset)."""
    circle = _member_circle(request, circle_id)
    deleted = 0
    if request.method == "POST":
        qs = m.Appointment.objects.filter(circle=circle)
        if request.POST.get("all"):
            deleted = qs.count()
            qs.delete()
        else:
            ids = request.POST.getlist("pick")
            if ids:
                deleted, _ = qs.filter(pk__in=ids).delete()
    return redirect(f"{reverse('circle_calendar', args=[circle.id])}?cleared={deleted}")


@login_required
@require_cap("edit_care")
def add_date(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        on = parse_date(request.POST.get("on_date") or "")
        if title and on:
            m.ImportantDate.objects.create(
                circle=circle, title=title, on_date=on,
                recurring=bool(request.POST.get("recurring")), created_by=request.user)
    return redirect("circle_calendar", circle_id=circle.id)


@login_required
@require_cap("manage_money")
def add_expense(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        try:
            cents = int(round(float(request.POST.get("amount") or 0) * 100))
        except ValueError:
            cents = 0
        when = parse_date(request.POST.get("incurred_on") or "") or timezone.localdate()
        if cents > 0:
            m.Expense.objects.create(
                circle=circle, amount_cents=cents, out_of_pocket_cents=cents,
                category=(request.POST.get("category") or m.ExpenseCategory.OTHER),
                incurred_on=when,
                care_recipient_id=(request.POST.get("care_recipient") or None),
                note=(request.POST.get("note") or "").strip(), created_by=request.user)
    return redirect("circle_money", circle_id=circle.id)


@login_required
@require_cap("manage_money")
def set_budget(request, circle_id):
    circle = _member_circle(request, circle_id)
    # only the creator can edit the circle row (RLS WITH CHECK is created_by-only)
    if request.method == "POST" and circle.created_by_id == request.user.pk:
        try:
            circle.monthly_budget_cents = int(round(float(request.POST.get("budget") or 0) * 100))
            circle.save(update_fields=["monthly_budget_cents"])
        except ValueError:
            pass
    return redirect("circle_money", circle_id=circle.id)


@login_required
def add_greeting(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        body = (request.POST.get("body") or "").strip()
        media = request.POST.get("media") or ""
        kind = request.POST.get("media_kind") or ""
        if kind not in ("image", "video"):
            media, kind = "", ""
        if body or media:  # a note, a photo/video, or both
            m.Greeting.objects.create(
                circle=circle, author=request.user, body=body, media=media, media_kind=kind)
            who = request.user.full_name or request.user.email
            preview = body[:100] if body else "sent a photo/video"
            pushmod.notify_stream(circle, "messages", request.user, "New family message",
                                  f"{who}: {preview}", reverse("circle_detail", args=[circle.id]))
    return redirect("circle_detail", circle_id=circle.id)


@login_required
def favorite_greeting(request, circle_id, greeting_id):
    """Toggle favorite on a village post."""
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        g = m.Greeting.objects.filter(pk=greeting_id, circle=circle).select_related("author").first()
        if g:
            fav = m.GreetingFavorite.objects.filter(greeting=g, user=request.user).first()
            if fav:
                fav.delete()
            else:
                m.GreetingFavorite.objects.create(circle=circle, greeting=g, user=request.user)
                if g.author_id != request.user.pk:
                    who = request.user.full_name or request.user.email
                    _notify_member_channels(
                        circle,
                        g.author,
                        "reactions",
                        "Your village post got a favorite",
                        f"{who} favorited your post.",
                        reverse("circle_detail", args=[circle.id]),
                    )
    return redirect(f"{reverse('circle_detail', args=[circle.id])}#greet-{greeting_id}")


@login_required
def comment_greeting(request, circle_id, greeting_id):
    """Add a comment to a village post."""
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        g = m.Greeting.objects.filter(pk=greeting_id, circle=circle).select_related("author").first()
        body = (request.POST.get("body") or "").strip()
        if g and body:
            m.GreetingComment.objects.create(
                circle=circle, greeting=g, author=request.user, body=body[:500])
            if g.author_id != request.user.pk:
                who = request.user.full_name or request.user.email
                _notify_member_channels(
                    circle,
                    g.author,
                    "reactions",
                    "New comment on your village post",
                    f"{who}: {body[:120]}",
                    reverse("circle_detail", args=[circle.id]),
                )
    return redirect(f"{reverse('circle_detail', args=[circle.id])}#greet-{greeting_id}")


@login_required
@require_cap("manage_money")
def add_provider(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        if name:
            try:
                cost = int(round(float(request.POST.get("monthly_cost") or 0) * 100))
            except ValueError:
                cost = 0
            m.Provider.objects.create(
                circle=circle, name=name,
                kind=(request.POST.get("kind") or m.Provider.Kind.OTHER),
                specialty=(request.POST.get("specialty") or "").strip(),
                org=(request.POST.get("org") or "").strip(),
                phone=(request.POST.get("phone") or "").strip(),
                monthly_cost_cents=cost,
                pay_method=(request.POST.get("pay_method") or ""),
                pay_handle=(request.POST.get("pay_handle") or "").strip(),
                created_by=request.user)
    return redirect("circle_team", circle_id=circle.id)


@login_required
@require_cap("manage_money")
def set_provider_pay(request, circle_id, provider_id):
    circle = _member_circle(request, circle_id)
    p = m.Provider.objects.filter(pk=provider_id, circle=circle).first()
    if p and request.method == "POST":
        p.pay_method = request.POST.get("pay_method") or ""
        p.pay_handle = (request.POST.get("pay_handle") or "").strip()
        p.save(update_fields=["pay_method", "pay_handle"])
    return redirect("circle_money", circle_id=circle.id)


@login_required
@require_cap("manage_money")
def record_payment(request, circle_id, provider_id):
    """Bookkeeping only — records that a provider was paid (as an expense).
    Willow Village does not move money; that's the deferred payments work."""
    circle = _member_circle(request, circle_id)
    p = m.Provider.objects.filter(pk=provider_id, circle=circle).first()
    if p and p.monthly_cost_cents:
        m.Expense.objects.create(
            circle=circle, amount_cents=p.monthly_cost_cents,
            out_of_pocket_cents=p.monthly_cost_cents,
            category=PROVIDER_CAT.get(p.kind, m.ExpenseCategory.OTHER),
            incurred_on=timezone.localdate(), payee_id=p.id,
            note=f"Paid {p.name}", created_by=request.user)
    return redirect("circle_money", circle_id=circle.id)


# ── Reimbursements ("pay me back") ───────────────────────────────────────────
# Caregivers + organizers can see and file these; the loved one can't. Only the
# money manager (organizer) settles. Willow never moves money — settling opens
# Venmo/PayPal/etc. and marks the request paid.
@login_required
def circle_reimbursements(request, circle_id):
    circle = _member_circle(request, circle_id)
    role = services.effective_role(request, circle.id)
    if role is None:
        raise Http404("No such circle")
    if role == m.CircleRole.LOVED_ONE:
        return redirect("circle_detail", circle_id=circle.id)
    reimbs = list(m.Reimbursement.objects.filter(circle=circle).select_related("requester", "settled_by"))
    open_r = [r for r in reimbs if r.status == "open"]
    return render(request, "circle_reimbursements.html", {
        "circle": circle, "active": "money",
        "open_reimbs": open_r,
        "settled_reimbs": [r for r in reimbs if r.status == "settled"][:20],
        "open_total": sum(r.amount_cents for r in open_r) / 100,
        "can_settle": services.request_can(request, circle.id, "manage_money"),
        "pay_methods": [("venmo", "Venmo"), ("paypal", "PayPal"), ("cashapp", "Cash App"), ("zelle", "Zelle")],
    })


@login_required
def add_reimbursement(request, circle_id):
    circle = _member_circle(request, circle_id)
    role = services.effective_role(request, circle.id)
    if role in (None, m.CircleRole.LOVED_ONE):
        return HttpResponseForbidden("You can't file a reimbursement in this village.")
    if request.method == "POST":
        try:
            cents = int(round(float(request.POST.get("amount") or 0) * 100))
        except ValueError:
            cents = 0
        if cents > 0:
            m.Reimbursement.objects.create(
                circle=circle, requester=request.user, amount_cents=cents,
                note=(request.POST.get("note") or "").strip(),
                pay_method=(request.POST.get("pay_method") or "").strip(),
                pay_handle=(request.POST.get("pay_handle") or "").strip())
    return redirect("circle_reimbursements", circle_id=circle.id)


@login_required
def settle_reimbursement(request, circle_id, reimb_id):
    circle = _member_circle(request, circle_id)
    r = m.Reimbursement.objects.filter(pk=reimb_id, circle=circle).first()
    if r and request.method == "POST":
        action = request.POST.get("action")
        is_money = services.request_can(request, circle.id, "manage_money")
        if action == "cancel" and (r.requester_id == request.user.pk or is_money):
            r.delete()
        elif action == "settle" and is_money:
            r.status, r.settled_by, r.settled_at = "settled", request.user, timezone.now()
            r.save(update_fields=["status", "settled_by", "settled_at"])
        elif action == "reopen" and is_money:
            r.status, r.settled_by, r.settled_at = "open", None, None
            r.save(update_fields=["status", "settled_by", "settled_at"])
    return redirect("circle_reimbursements", circle_id=circle.id)


@login_required
def circle_more(request, circle_id):
    circle = _member_circle(request, circle_id)
    plan = m.CarePlan.objects.filter(circle=circle).first()
    labels = dict(CARE_TOPICS)
    return render(request, "circle_more.html", {
        "circle": circle, "active": "settings",
        "is_creator": circle.created_by_id == request.user.pk,
        "member_count": m.CircleMember.objects.filter(circle=circle).count(),
        "plan": plan,
        "plan_topics": [labels.get(t, t) for t in (plan.topics if plan else [])],
        "suggested": request.GET.get("suggested") == "1",
    })


# Suggestion board statuses — label + badge color + which bucket it sits in.
SUGGESTION_STATUSES = [
    ("new", "To review", "#185FA5", "review"),
    ("in_progress", "In progress", "#B8690E", "progress"),
    ("implemented", "Implemented", "#1D9E75", "resolved"),
    ("planned", "Planned for later", "#7F77DD", "resolved"),
    ("declined", "Not right now", "#988a7b", "resolved"),
]
_SUG_LABEL = {k: lbl for k, lbl, _, _ in SUGGESTION_STATUSES}
_SUG_COLOR = {k: c for k, _, c, _ in SUGGESTION_STATUSES}


@login_required
def submit_suggestion(request, circle_id):
    """Anyone in the village (including the loved one) can drop an idea. It's
    saved to the board and, if Jira is configured, filed as a ticket flagged for
    Mariah to review. Signing is optional — leave it off to stay anonymous."""
    circle = _member_circle(request, circle_id)
    if not services.suggestions_enabled(circle):
        raise Http404("Suggestions aren't enabled for this village")
    if request.method == "POST":
        body = (request.POST.get("body") or "").strip()
        if body:
            signed = request.POST.get("sign") == "1"
            author = request.user if signed else None
            suggestion = m.Suggestion.objects.create(circle=circle, author=author, body=body)
            name = (request.user.full_name or request.user.email) if signed else None
            key = jira.create_suggestion_issue(body, name)
            if key:
                suggestion.jira_key = key
                suggestion.save(update_fields=["jira_key"])
        return redirect(f"{reverse('circle_suggestions', args=[circle.id])}?suggested=1#suggest")
    return redirect("circle_suggestions", circle_id=circle.id)


@login_required
def circle_suggestions(request, circle_id):
    """The suggestion board — everyone in the village can see what's been
    suggested and where it stands (to review / in progress / resolved)."""
    circle = _member_circle(request, circle_id)
    if not services.suggestions_enabled(circle):
        raise Http404("Suggestions aren't enabled for this village")
    sugs = list(m.Suggestion.objects.filter(circle=circle)
                .select_related("author").prefetch_related("loves"))
    for s in sugs:
        s.status_label = _SUG_LABEL.get(s.status, "To review")
        s.status_color = _SUG_COLOR.get(s.status, "#185FA5")
        loves = list(s.loves.all())
        s.love_count = len(loves)
        s.i_love = any(l.user_id == request.user.pk for l in loves)
    # Within a bucket, most-loved first (then newest, preserved from the query).
    sugs.sort(key=lambda s: s.love_count, reverse=True)
    buckets = {
        "review": [s for s in sugs if s.status == "new"],
        "progress": [s for s in sugs if s.status == "in_progress"],
        "resolved": [s for s in sugs if s.status in ("implemented", "planned", "declined")],
    }
    return render(request, "circle_suggestions.html", {
        "circle": circle, "active": "home", "buckets": buckets,
        "statuses": SUGGESTION_STATUSES,
        "can_triage": services.request_can(request, circle.id, "manage_members"),
        "suggested": request.GET.get("suggested") == "1",
    })


@login_required
@require_cap("manage_members")
def set_suggestion_status(request, circle_id, suggestion_id):
    """Organizer (the 'developer', for now Mariah) moves a suggestion along."""
    circle = _member_circle(request, circle_id)
    s = m.Suggestion.objects.filter(pk=suggestion_id, circle=circle).first()
    if s and request.method == "POST":
        new = request.POST.get("status")
        if new in _SUG_LABEL:
            s.status = new
            s.save(update_fields=["status"])
    return redirect(f"{reverse('circle_suggestions', args=[circle.id])}#sug-{suggestion_id}")


@login_required
def love_suggestion(request, circle_id, suggestion_id):
    """Any member can show love for a suggestion (toggle)."""
    circle = _member_circle(request, circle_id)
    if not services.suggestions_enabled(circle):
        raise Http404("Suggestions aren't enabled for this village")
    if request.method == "POST":
        s = m.Suggestion.objects.filter(pk=suggestion_id, circle=circle).first()
        if s:
            love = m.SuggestionLove.objects.filter(suggestion=s, user=request.user).first()
            if love:
                love.delete()                            # tapping again removes it
            else:
                m.SuggestionLove.objects.create(circle=circle, suggestion=s, user=request.user)
    return redirect(f"{reverse('circle_suggestions', args=[circle.id])}#sug-{suggestion_id}")


@login_required
def circle_alerts(request, circle_id):
    circle = _member_circle(request, circle_id)
    return render(request, "circle_alerts.html", {
        "circle": circle, "active": "home",
        "alerts": reminders.due_reminders(circle, request.user),
    })


@login_required
def circle_activity(request, circle_id):
    circle = _member_circle(request, circle_id)
    events = activity.recent_activity(circle, 60)
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).first()
    followed = activity.followed_kinds(cm)  # None = follows all
    following = request.GET.get("following") == "1"
    if following and followed is not None:
        events = [e for e in events if e.get("kind") in followed]
    return render(request, "circle_activity.html", {
        "circle": circle, "active": "home",
        "events": events[:50],
        "following": following,
        "can_filter": followed is not None,  # they've customized their subscriptions
    })


@login_required
def push_key(request):
    return HttpResponse(json.dumps({"key": pushmod.public_key()}), content_type="application/json")


@login_required
def push_subscribe(request):
    ok = False
    if request.method == "POST":
        try:
            sub = json.loads(request.body.decode() or "{}")
        except ValueError:
            sub = {}
        ok = bool(pushmod.save_subscription(request.user, sub))
    return HttpResponse(json.dumps({"ok": ok}), content_type="application/json")


@login_required
def push_unsubscribe(request):
    if request.method == "POST":
        try:
            endpoint = json.loads(request.body.decode() or "{}").get("endpoint", "")
        except ValueError:
            endpoint = ""
        if endpoint:
            m.PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
    return HttpResponse(json.dumps({"ok": True}), content_type="application/json")


@csrf_exempt
def cron_run(request):
    """Machine-triggered by an external scheduler. Guarded by CRON_TOKEN — runs
    reminder / digest sending. Not tied to a user; the commands handle RLS."""
    token = settings.CRON_TOKEN
    given = request.GET.get("token") or request.headers.get("X-Cron-Token", "")
    if not token or not hmac.compare_digest(given, token):
        raise Http404()
    from django.core.management import call_command
    from io import StringIO
    out = StringIO()
    job = "digests" if request.GET.get("job") == "digests" else "reminders"
    call_command("send_digests" if job == "digests" else "send_reminders", stdout=out)
    return HttpResponse(out.getvalue() or "ok", content_type="text/plain")


PUSH_SAMPLES = {
    "test": ("Willow Village 🌿", "🔔 Test notification — you're all set!"),
    "message": ("New family message 💛", "Dana: Thinking of you all — give Grandma a hug from me!"),
    "dose": ("Medication", "Marcus logged Aspirin for Grandma"),
    "journal": ("Journal", "Dana added a journal note about today"),
    "task": ("Task done ✓", "Marcus completed “Blood-pressure check”"),
    "reminder": ("Reminder ⏰", "Aspirin is due at 8:00 PM"),
}


@login_required
def push_test(request):
    """Send yourself a sample push — the notification test console. `kind`
    picks which sample; proves the whole path end to end."""
    sent = 0
    if request.method == "POST":
        title, body = PUSH_SAMPLES.get(request.POST.get("kind"), PUSH_SAMPLES["test"])
        sent = pushmod.send_to_user(request.user, title, body, "/app/")
    return HttpResponse(json.dumps({"sent": sent}), content_type="application/json")


@login_required
def newsletter_preview(request, circle_id):
    """Email yourself this circle's weekly digest right now (for testing)."""
    circle = _member_circle(request, circle_id)
    ok, reason = False, ""
    if request.method == "POST":
        from . import newsletter, email as emailmod
        html = newsletter.weekly_html(circle, request.user.full_name)
        ok, reason = emailmod.send_email(request.user.email, f"This week in {circle.name}", html, detail=True)
    return HttpResponse(json.dumps({"ok": ok, "email": request.user.email, "reason": reason}),
                        content_type="application/json")


@login_required
def sms_preview(request, circle_id):
    """Text yourself a sample right now (to check texts are wired up)."""
    circle = _member_circle(request, circle_id)
    ok, reason = False, ""
    if request.method == "POST":
        from . import sms as smsmod
        link = settings.SITE_URL.rstrip("/") + reverse("circle_detail", args=[circle.id])
        body = f"Willow Village 💛 Texts are on — you'll get reminders here. {link}"
        ok, reason = smsmod.send_sms(request.user.phone, body, detail=True)
    return HttpResponse(json.dumps({"ok": ok, "phone": request.user.phone or "", "reason": reason}),
                        content_type="application/json")


@login_required
def circle_notifications(request, circle_id):
    """The member's in-app notification inbox — subscribed updates from others,
    unread flagged. Opening it marks everything seen (clears the bell)."""
    circle = _member_circle(request, circle_id)
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).first()
    unread, events = activity.inbox_for(circle, cm)      # compute unread vs old seen-time
    if cm:                                                # then mark seen so the bell clears
        cm.notifications_seen_at = timezone.now()
        cm.save(update_fields=["notifications_seen_at"])
    return render(request, "circle_notifications.html", {
        "circle": circle, "active": "home", "events": events, "unread": unread,
    })


# ── In-app chat ──────────────────────────────────────────────────────────────
def _chat_display(chat, user, member_users=None):
    """The name to show for a chat: village label, group name, or — for a
    private chat — the other person's name."""
    if chat.kind == "village":
        return chat.name or "Village-Wide Messages"
    if chat.kind == "private":
        others = [u for u in (member_users or []) if u.pk != user.pk]
        if others:
            return others[0].full_name or others[0].email
        return "Private chat"
    return chat.name or "Group chat"


@login_required
def circle_chats(request, circle_id):
    circle = _member_circle(request, circle_id)
    tab = "archived" if request.GET.get("tab") == "archived" else "active"
    rows = []
    if tab == "active":
        village = services.village_chat(circle)
        rows.append(village)
    mships = (m.ChatMember.objects.filter(chat__circle=circle, user=request.user, archived=(tab == "archived"))
              .select_related("chat"))
    rows += [ms.chat for ms in mships]
    # members (for private-chat names) + last message per chat
    chat_ids = [c.id for c in rows]
    mem_users = defaultdict(list)
    for cm in m.ChatMember.objects.filter(chat_id__in=chat_ids).select_related("user"):
        mem_users[cm.chat_id].append(cm.user)
    last_msgs = {}
    for msg in (m.ChatMessage.objects.filter(chat_id__in=chat_ids).select_related("sender").order_by("-created_at")):
        last_msgs.setdefault(msg.chat_id, msg)
    items = []
    for ch in rows:
        last = last_msgs.get(ch.id)
        items.append({
            "chat": ch, "name": _chat_display(ch, request.user, mem_users.get(ch.id)),
            "last": last, "when": last.created_at if last else None, "kind": ch.kind,
        })
    items.sort(key=lambda x: x["when"] or timezone.make_aware(datetime.datetime.min), reverse=True)
    return render(request, "circle_chats.html", {
        "circle": circle, "active": "home", "items": items, "tab": tab,
    })


@login_required
def chat_thread(request, circle_id, chat_id):
    circle = _member_circle(request, circle_id)
    chat = m.Chat.objects.filter(pk=chat_id, circle=circle).first()
    if chat is None or not services.chat_visible(chat, request.user):
        raise Http404("No such chat")
    if request.method == "POST":
        body = (request.POST.get("body") or "").strip()
        if body:
            services.post_chat_message(chat, request.user, body)
            who = request.user.full_name or request.user.email
            if chat.kind == "village":
                recips = [cm.user for cm in m.CircleMember.objects.filter(circle=circle).exclude(user=request.user).select_related("user")]
            else:
                recips = [cm.user for cm in m.ChatMember.objects.filter(chat=chat).exclude(user=request.user).select_related("user")]
            title = who if chat.kind == "private" else (_chat_display(chat, request.user, recips) or "Willow Village")
            pushmod.notify_circle_users(circle, recips, title, f"{who}: {body[:120]}",
                                        reverse("chat_thread", args=[circle.id, chat.id]), tag=f"chat-{chat.id}")
        return redirect("chat_thread", circle_id=circle.id, chat_id=chat.id)
    messages = list(m.ChatMessage.objects.filter(chat=chat).select_related("sender")[:300])
    member_users = [cm.user for cm in m.ChatMember.objects.filter(chat=chat).select_related("user")]
    m.ChatMember.objects.filter(chat=chat, user=request.user).update(last_read_at=timezone.now())
    return render(request, "chat_thread.html", {
        "circle": circle, "active": "home", "chat": chat, "chat_messages": messages,
        "title": _chat_display(chat, request.user, member_users),
        "member_users": member_users, "can_leave": chat.kind != "village",
    })


@login_required
def chat_create(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        kind = "private" if request.POST.get("kind") == "private" else "group"
        ids = set(request.POST.getlist("members"))
        users = [cm.user for cm in m.CircleMember.objects.filter(circle=circle, user_id__in=ids).select_related("user")]
        if users:
            name = "" if kind == "private" else (request.POST.get("name") or "Group chat").strip()
            chat = services.create_chat(circle, request.user, name, kind, users)
            return redirect("chat_thread", circle_id=circle.id, chat_id=chat.id)
    kind = "private" if request.GET.get("kind") == "private" else "group"
    members = m.CircleMember.objects.filter(circle=circle).exclude(user=request.user).select_related("user")
    return render(request, "chat_create.html", {
        "circle": circle, "active": "home", "members": members, "kind": kind,
    })


@login_required
def chat_leave(request, circle_id, chat_id):
    circle = _member_circle(request, circle_id)
    chat = m.Chat.objects.filter(pk=chat_id, circle=circle).first()
    if chat and request.method == "POST":
        action = request.POST.get("action")
        if action == "archive":
            m.ChatMember.objects.filter(chat=chat, user=request.user).update(archived=True)
        elif action == "unarchive":
            m.ChatMember.objects.filter(chat=chat, user=request.user).update(archived=False)
        else:
            services.leave_chat(chat, request.user)
    return redirect("circle_chats", circle_id=circle.id)


CAL_COLORS = {"appointment": "#8a2f30", "meeting": "#1D9E75", "task": "#8a5411", "date": "#72243E"}
CAL_FEED_SALT = "habba-cal-feed"


def _ics_esc(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_utc(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def calendar_feed(request, token):
    """Public, read-only iCalendar feed for one circle. The signed token both
    authorizes access and names a member to read as (no login/session needed),
    so it can be subscribed to from Google/Apple Calendar."""
    try:
        data = signing.loads(token, salt=CAL_FEED_SALT)
    except signing.BadSignature:
        raise Http404
    cid, uid = data.get("c"), data.get("u")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Willow Village//Care Calendar//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH"]

    def ev(uid_, summary, start_dt=None, minutes=60, all_day=None, rrule=None, desc=""):
        b = ["BEGIN:VEVENT", f"UID:{uid_}@willowvillage", f"DTSTAMP:{stamp}"]
        if all_day is not None:
            b.append("DTSTART;VALUE=DATE:" + all_day.strftime("%Y%m%d"))
            b.append("DTEND;VALUE=DATE:" + (all_day + datetime.timedelta(days=1)).strftime("%Y%m%d"))
        else:
            b.append("DTSTART:" + _ics_utc(start_dt))
            b.append("DTEND:" + _ics_utc(start_dt + datetime.timedelta(minutes=minutes)))
        if rrule:
            b.append("RRULE:" + rrule)
        b.append("SUMMARY:" + _ics_esc(summary))
        if desc:
            b.append("DESCRIPTION:" + _ics_esc(desc))
        b.append("END:VEVENT")
        return b

    with acting_as(uid):
        circle = m.Circle.objects.filter(id=cid).first()
        if circle is None:
            raise Http404
        lines.append("X-WR-CALNAME:" + _ics_esc(circle.name + " · Willow Village"))
        for ap in m.Appointment.objects.filter(circle=circle).select_related("care_recipient"):
            lines += ev(f"appt-{ap.id}", ap.title, ap.starts_at,
                        desc=(ap.care_recipient.name if ap.care_recipient else "") + (" · " + ap.location if ap.location else ""))
        for mt in m.Meeting.objects.filter(circle=circle):
            lines += ev(f"meet-{mt.id}", mt.title, mt.scheduled_at)
        for t in m.Task.objects.filter(circle=circle).exclude(status="done").exclude(due_at__isnull=True):
            lines += ev(f"task-{t.id}", "Task: " + t.title, t.due_at, minutes=30)
        for idt in m.ImportantDate.objects.filter(circle=circle):
            lines += ev(f"date-{idt.id}", idt.title, all_day=idt.on_date,
                        rrule="FREQ=YEARLY" if idt.recurring else None)

    lines.append("END:VCALENDAR")
    resp = HttpResponse("\r\n".join(lines) + "\r\n", content_type="text/calendar; charset=utf-8")
    resp["Content-Disposition"] = "inline; filename=willowvillage.ics"
    return resp


CAL_TYPES = [
    ("appointment", "Appointments", "#8a2f30"),
    ("activity", "Activities", "#B8690E"),
    ("medication", "Meds", "#7F77DD"),
    ("task", "Tasks", "#8a5411"),
    ("meeting", "Family visits", "#1D9E75"),
    ("date", "Dates", "#72243E"),
]
_CAL_COL = {k: c for k, _, c in CAL_TYPES}


def _ini(name):
    parts = str(name or "").split()
    if len(parts) >= 2:
        return (parts[0][:1] + parts[-1][:1]).upper()
    return (parts[0][:2].upper() if parts else "")


def _short_time(dt):
    return dt.strftime("%-I:%M%p").lower().replace(":00", "")  # 10am, 1:30pm


def _collect_cal(circle, start, end, enabled, with_meds, scope="grandma"):
    by_day = defaultdict(list)
    cal_url = reverse("circle_calendar", args=[circle.id])
    team_url = reverse("circle_team", args=[circle.id])
    plan_url = reverse("circle_detail", args=[circle.id])
    med_url = reverse("circle_medication", args=[circle.id])

    def add(d, key, title, time, who, sort_dt, link):
        by_day[d].append({"color": _CAL_COL[key], "type": key, "title": title,
                          "time": time, "who": who, "sort": sort_dt, "link": link})

    # In the community calendar everything is one bucket; on her own calendar we
    # split medical "appointments" from social "activities" by kind.
    appt_q = m.Appointment.objects.filter(circle=circle, is_community=(scope == "community"),
                                          starts_at__date__gte=start, starts_at__date__lte=end).select_related("care_recipient")
    for ap in appt_q:
        kind = "appointment" if (scope == "community" or ap.kind != "activity") else "activity"
        if kind not in enabled:
            continue
        lt = timezone.localtime(ap.starts_at)
        add(lt.date(), kind, ap.title, _short_time(lt),
            _ini(ap.care_recipient.name) if ap.care_recipient else "", lt, f"{cal_url}#appt-{ap.id}")
    if "meeting" in enabled:
        for mt in m.Meeting.objects.filter(circle=circle, scheduled_at__date__gte=start, scheduled_at__date__lte=end):
            lt = timezone.localtime(mt.scheduled_at)
            add(lt.date(), "meeting", mt.title, _short_time(lt), "", lt, f"{team_url}#meeting-{mt.id}")
    if "task" in enabled:
        for t in m.Task.objects.filter(circle=circle, due_at__date__gte=start, due_at__date__lte=end).exclude(status="done"):
            lt = timezone.localtime(t.due_at)
            add(lt.date(), "task", t.title, _short_time(lt), "", lt, f"{plan_url}#task-{t.id}")
    if "date" in enabled:
        for idt in m.ImportantDate.objects.filter(circle=circle):
            days = []
            if idt.recurring:
                for yr in range(start.year, end.year + 1):
                    try:
                        days.append(idt.on_date.replace(year=yr))
                    except ValueError:
                        pass
            else:
                days = [idt.on_date]
            for dd in days:
                if start <= dd <= end:
                    add(dd, "date", idt.title, "", "", timezone.make_aware(datetime.datetime(dd.year, dd.month, dd.day)), f"{cal_url}#date-{idt.id}")
    if with_meds and "medication" in enabled:
        meds = [(md.id, md.name, (md.schedule or {}).get("times", [])) for md in m.Medication.objects.filter(circle=circle, active=True)]
        d = start
        while d <= end:
            for mid, name, times in meds:
                for tm in times:
                    try:
                        hh, mn = tm.split(":")
                        sd = timezone.make_aware(datetime.datetime(d.year, d.month, d.day, int(hh), int(mn)))
                        add(d, "medication", name, _short_time(sd), "", sd, f"{med_url}#med-{mid}")
                    except (ValueError, AttributeError):
                        pass
            d += datetime.timedelta(days=1)
    return by_day


def _cal_days(by_day, start, end, only_nonempty, today):
    out, d = [], start
    while d <= end:
        evs = sorted(by_day.get(d, []), key=lambda x: x["sort"])
        if evs or not only_nonempty:
            out.append({"date": d, "label": d.strftime("%a, %b ") + str(d.day),
                        "today": d == today, "events": evs})
        d += datetime.timedelta(days=1)
    return out


# ── Daylio-style wellbeing layer (journal mood/pain/appetite + med timing) ────
MOOD_TINT = {"good": "#E4EBD6", "okay": "#F6EBCF", "hard": "#F5E2DA"}
MOOD_DOT = {"good": "#7C9A46", "okay": "#C9922E", "hard": "#C0552F"}
APPETITE_DOT = {"Good": "#7C9A46", "Okay": "#C9922E", "Poor": "#C0552F"}
MED_DOT = {"on_time": "#7C9A46", "early": "#5B84C4", "late": "#C9922E", "missed": "#b0523a"}
WELLBEING_LEGEND = [
    ("Great day", "#7C9A46"), ("Okay day", "#C9922E"), ("Hard day", "#C0552F"),
    ("Meds early", "#5B84C4"), ("Meds late", "#C9922E"), ("Missed a dose", "#b0523a"),
]


def _pain_dot(p):
    """Continuous green → white → red scale for pain 0..10."""
    try:
        p = max(0, min(10, int(p)))
    except (TypeError, ValueError):
        return None
    green, white, red = (124, 154, 70), (245, 245, 240), (192, 85, 47)
    a, b, t = (green, white, p / 5) if p <= 5 else (white, red, (p - 5) / 5)
    r, g, bl = (round(x + (y - x) * t) for x, y in zip(a, b))
    return f"#{r:02x}{g:02x}{bl:02x}"


def _hm(t):
    """A schedule time string → (hour, minute), or None. Accepts 24h ('08:00')
    and 12h ('8:00 AM', '8 PM')."""
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            dt = datetime.datetime.strptime((t or "").strip().upper(), fmt)
            return (dt.hour, dt.minute)
        except ValueError:
            continue
    return None


def _med_day_status(sched, takens, scheduled_count):
    if scheduled_count == 0:
        return None
    if len(takens) < scheduled_count:
        return "missed" if not takens else "late"  # some doses not logged
    order = {"on_time": 0, "early": 1, "late": 2}
    worst = "on_time"
    for med_id, mins in takens:
        times = sched.get(med_id, [])
        if not times:
            continue
        best = min((mins - (h * 60 + mm) for (h, mm) in times), key=abs)
        cls = "late" if best > 30 else ("early" if best < -30 else "on_time")
        if order[cls] > order[worst]:
            worst = cls
    return worst


def _wellbeing_by_day(circle, start, end):
    """date -> {mood, pain, appetite, med} — colors summarising how each day went."""
    out = {}
    for j in (m.JournalEntry.objects.filter(circle=circle, entry_date__gte=start, entry_date__lte=end)
              .order_by("entry_date", "-created_at")):
        e = out.setdefault(j.entry_date, {})
        if "mood" in e:
            continue  # first seen per day is the latest entry
        obs = j.observations or {}
        e["mood"] = j.mood or ""
        e["pain"] = _pain_dot(obs.get("pain"))
        e["appetite"] = APPETITE_DOT.get(obs.get("appetite"))
    meds = list(m.Medication.objects.filter(circle=circle, active=True))
    sched = {}
    for md in meds:
        times = (md.schedule or {}).get("times", []) if md.schedule else []
        # times may be stored 24h ("08:00") or 12h ("8:00 AM") — parse both, skip junk
        sched[md.id] = [hm for t in times if (hm := _hm(t)) is not None]
    scheduled_count = sum(len(v) for v in sched.values())
    if scheduled_count:
        taken = defaultdict(list)
        for ev in m.MedicationEvent.objects.filter(
                circle=circle, event_type=m.MedEventType.ADMINISTERED,
                occurred_at__date__gte=start, occurred_at__date__lte=end):
            lt = timezone.localtime(ev.occurred_at)
            taken[lt.date()].append((ev.medication_id, lt.hour * 60 + lt.minute))
        today = timezone.localdate()
        d = start
        while d <= end:
            if d <= today:
                st = _med_day_status(sched, taken.get(d, []), scheduled_count)
                if st:
                    out.setdefault(d, {})["med"] = MED_DOT[st]
            d += datetime.timedelta(days=1)
    return out


def _calendar_view(request, circle):
    """Day / week / month calendar with show-hide type toggles ('calendars')."""
    today = timezone.localdate()
    view = request.GET.get("view", "month")
    if view not in ("month", "week", "day"):
        view = "month"
    try:
        anchor = datetime.date.fromisoformat(request.GET["d"]) if request.GET.get("d") else today
    except (ValueError, KeyError):
        anchor = today
    calendar = "community" if request.GET.get("calendar") == "community" else "grandma"
    keys = [k for k, _, _ in CAL_TYPES]
    if calendar == "community":
        enabled = {"appointment"}  # the community calendar is just the facility's events
    elif request.GET.get("tset"):
        enabled = {k for k in request.GET.getlist("types") if k in keys}
    else:
        enabled = set(keys) - {"medication"}  # meds are daily → off by default (noisy)

    if view == "month":
        last = _calendar.monthrange(anchor.year, anchor.month)[1]
        start, end = datetime.date(anchor.year, anchor.month, 1), datetime.date(anchor.year, anchor.month, last)
        prev, nxt = start - datetime.timedelta(days=1), end + datetime.timedelta(days=1)
        label = start.strftime("%B %Y")
    elif view == "week":
        start = anchor - datetime.timedelta(days=(anchor.weekday() + 1) % 7)  # back to Sunday
        end = start + datetime.timedelta(days=6)
        prev, nxt = start - datetime.timedelta(days=7), start + datetime.timedelta(days=7)
        label = f"{start.strftime('%b ')}{start.day} – {end.strftime('%b ')}{end.day}"
    else:
        start = end = anchor
        prev, nxt = anchor - datetime.timedelta(days=1), anchor + datetime.timedelta(days=1)
        label = anchor.strftime("%A, %B ") + str(anchor.day)

    # "days" mode = the Daylio-style wellbeing overlay (grandma's calendar only)
    mode = "days" if (request.GET.get("mode") == "days" and calendar == "grandma") else "events"
    by_day = _collect_cal(circle, start, end, enabled, with_meds=(view != "month"), scope=calendar)
    type_qs = ("&tset=1" + "".join(f"&types={k}" for k in sorted(enabled))) if calendar == "grandma" else ""
    mode_qs = "&mode=days" if mode == "days" else ""
    ctx = {
        "view": view, "label": label, "anchor": anchor.isoformat(), "calendar": calendar,
        "prev_d": prev.isoformat(), "next_d": nxt.isoformat(), "mode": mode, "mode_qs": mode_qs,
        "types": [{"key": k, "label": lbl, "color": c, "on": k in enabled} for k, lbl, c in CAL_TYPES],
        "types_qs": f"&calendar={calendar}" + type_qs,
        "wb_legend": WELLBEING_LEGEND,
    }
    wb = _wellbeing_by_day(circle, start, end) if (mode == "days" and view in ("month", "week")) else {}

    def _cell(d, in_month=True):
        c = {"day": d.day, "iso": d.isoformat(), "out": not in_month,
             "today": d == today, "dots": [e["color"] for e in by_day.get(d, [])][:4]}
        if mode == "days":
            w = wb.get(d, {})
            c["moodbg"] = MOOD_TINT.get(w.get("mood"))
            c["wb"] = [x for x in (w.get("pain"), w.get("appetite"), w.get("med")) if x]
        return c

    ctx["weekdays"] = ["S", "M", "T", "W", "T", "F", "S"]
    if view == "month":
        ctx["grid"] = [[_cell(d, d.month == anchor.month) for d in wk]
                       for wk in _calendar.Calendar(firstweekday=6).monthdatescalendar(anchor.year, anchor.month)]
        ctx["days"] = _cal_days(by_day, start, end, True, today)
    elif view == "week":
        ctx["grid"] = [[_cell(start + datetime.timedelta(days=i)) for i in range(7)]]
        ctx["days"] = _cal_days(by_day, start, end, False, today)
    else:  # day — a single focused day, no grid
        ctx["days"] = _cal_days(by_day, start, end, False, today)
    return ctx


@login_required
def my_notifications(request, circle_id):
    circle = _member_circle(request, circle_id)
    cm = m.CircleMember.objects.filter(circle=circle, user=request.user).first()
    plan = m.CarePlan.objects.filter(circle=circle).first()
    if request.method == "POST":
        prefs = {k: (request.POST.get("notify_" + k) or "off") for k, _, _ in CARE_NOTIFS}
        # subscriptions: checkbox present → following that stream
        subs = {k: bool(request.POST.get("sub_" + k)) for k, _, _ in activity.SUBSCRIPTIONS}
        channels = {"email": bool(request.POST.get("ch_email")), "sms": bool(request.POST.get("ch_sms")),
                    "quiet_from": (request.POST.get("quiet_from") or "").strip(),
                    "quiet_to": (request.POST.get("quiet_to") or "").strip()}
        if cm:
            cm.notifications = prefs
            cm.subscriptions = subs
            cm.notif_channels = channels
            cm.save(update_fields=["notifications", "subscriptions", "notif_channels"])
        return redirect("circle_more", circle_id=circle.id)
    current = dict(plan.notifications) if plan else {}
    if cm and cm.notifications:
        current.update(cm.notifications)
    # default: a brand-new member follows everything until they customize
    sub_vals = {k: True for k, _, _ in activity.SUBSCRIPTIONS}
    if cm and cm.subscriptions:
        sub_vals.update(cm.subscriptions)
    return render(request, "my_notifications.html", {
        "circle": circle, "notifs_all": CARE_NOTIFS, "notif_vals": current,
        "subs_all": activity.SUBSCRIPTIONS, "sub_vals": sub_vals,
        "channels": (cm.notif_channels if cm else None) or {},
        "has_phone": bool(request.user.phone),
        "has_sms_service": bool(settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN and settings.TWILIO_FROM),
    })


@login_required
def rename_village(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST" and circle.created_by_id == request.user.pk:
        name = (request.POST.get("name") or "").strip()
        if name:
            circle.name = name
            circle.save(update_fields=["name"])
    return redirect("circle_more", circle_id=circle.id)


# ── Invites & meetings (live on the Team tab) ────────────────────────────────
@login_required
def invite_create(request, circle_id):
    circle = _member_circle(request, circle_id)
    if not services.is_admin(request.user, circle.id):
        raise Http404("Only an organizer can invite")
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip()
        role = request.POST.get("role") or m.CircleRole.CAREGIVER
        services.invite_member(circle, request.user, email, role)  # email optional
    return redirect("circle_team", circle_id=circle.id)


@login_required
@require_cap("manage_members")
def send_welcome(request, circle_id):
    """Organizer (re)sends the welcome email to a member — for family who joined
    before the welcome email existed."""
    circle = _member_circle(request, circle_id)
    ok = False
    if request.method == "POST":
        member = m.CircleMember.objects.filter(circle=circle, pk=request.POST.get("member_id")).select_related("user").first()
        if member and member.user.email and services.owner_family_circle(circle):
            from . import welcome, email as emailmod
            base = request.build_absolute_uri("/")
            ok = emailmod.send_email(member.user.email,
                                     f"Welcome to {circle.name} on Willow Village 🌿",
                                     welcome.welcome_html(circle, member.user, base))
    return redirect(f"{reverse('circle_team', args=[circle.id])}?welcomed={'1' if ok else '0'}")


@login_required
@require_cap("manage_members")
def set_role(request, circle_id):
    """Organizer assigns a member's role — what they can see and do in the village."""
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        member = m.CircleMember.objects.filter(
            circle=circle, pk=request.POST.get("member_id")).first()
        if member:
            services.set_member_role(circle, member, request.POST.get("role") or "")
    return redirect("circle_team", circle_id=circle.id)


@login_required
@require_cap("manage_members")
def set_facetime_link(request, circle_id):
    """Organizer sets the reusable family FaceTime link (made once in FaceTime)."""
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        circle.facetime_link = (request.POST.get("facetime_link") or "").strip()[:500]
        circle.save(update_fields=["facetime_link"])
    return redirect("circle_team", circle_id=circle.id)


@login_required
def start_group_call(request, circle_id):
    """Ping the selected people to hop on a call link, and open it for the
    caller. Apple can't ring a preset group from a third-party app, so each
    selected person gets a tap-to-join push instead. The link is either the
    reusable family FaceTime link or a scheduled meeting's own call link."""
    circle = _member_circle(request, circle_id)
    if request.method != "POST":
        return redirect("circle_team", circle_id=circle.id)
    # only allow links that already live in this circle (no open redirect)
    allowed = {(circle.facetime_link or "").strip()}
    allowed |= {(u or "").strip() for u in m.Meeting.objects.filter(circle=circle)
                .exclude(video_url="").values_list("video_url", flat=True)}
    allowed.discard("")
    link = (request.POST.get("link") or circle.facetime_link or "").strip()
    if link not in allowed:
        return redirect("circle_team", circle_id=circle.id)
    target = link if "://" in link else "https://" + link
    picked = set(request.POST.getlist("members"))
    caller = _first_name(request.user)
    for cm in m.CircleMember.objects.filter(circle=circle).select_related("user"):
        if str(cm.user_id) in picked and cm.user_id != request.user.pk:
            pushmod.send_to_user(cm.user, "\U0001F4F9 Family call starting",
                                 f"{caller} is starting a video call — tap to join.", target, tag="call")
    return redirect(target)  # the caller's own device opens the call


def join(request, token):
    invite = m.Invite.objects.filter(token=token).first()
    if invite is None:
        return render(request, "join_invalid.html", status=404)
    if not request.user.is_authenticated:
        return render(request, "join.html", {"invite": invite, "token": token})
    already = m.CircleMember.objects.filter(circle_id=invite.circle_id, user=request.user).exists()
    circle_id = services.accept_invite(request.user, token)
    if circle_id is None:
        return render(request, "join_invalid.html", status=404)
    if not already and request.user.email:  # welcome them once, on first join
        circle = m.Circle.objects.filter(pk=circle_id).first()
        if circle and services.owner_family_circle(circle):  # only the Harris/Orr family
            from . import welcome, email as emailmod
            base = request.build_absolute_uri("/")
            emailmod.send_email(request.user.email,
                                f"Welcome to {circle.name} on Willow Village 🌿",
                                welcome.welcome_html(circle, request.user, base))
    return redirect("circle_detail", circle_id=circle_id)


@login_required
@require_cap("edit_care")
def meeting_create(request, circle_id):
    circle = _member_circle(request, circle_id)
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        when = parse_datetime(request.POST.get("scheduled_at") or "")
        if when and timezone.is_naive(when):
            when = timezone.make_aware(when)
        if title and when:
            members = {str(cm.user_id): cm.user
                       for cm in m.CircleMember.objects.filter(circle=circle).select_related("user")}
            required_ids = set(request.POST.getlist("required"))
            attendees = [(members[uid], uid in required_ids)
                         for uid in request.POST.getlist("attendees") if uid in members]
            services.create_meeting(
                circle, request.user, title, when,
                video_url=(request.POST.get("video_url") or "").strip(),
                location=(request.POST.get("location") or "").strip(),
                attendees=attendees)
    if request.POST.get("return") == "calendar":
        return redirect("circle_calendar", circle_id=circle.id)
    return redirect("circle_team", circle_id=circle.id)


@login_required
def meeting_respond(request, circle_id, meeting_id):
    circle = _member_circle(request, circle_id)
    resp = request.POST.get("response")
    valid = {c[0] for c in m.AttendeeResponse.choices}
    if request.method == "POST" and resp in valid:
        att = m.MeetingAttendee.objects.filter(
            meeting_id=meeting_id, meeting__circle=circle, user=request.user).first()
        if att:
            att.response = resp
            att.responded_at = timezone.now()
            att.save(update_fields=["response", "responded_at"])
    return redirect("circle_team", circle_id=circle.id)


@login_required
def meeting_ics(request, meeting_id):
    meeting = m.Meeting.objects.filter(pk=meeting_id).first()  # RLS scoped
    if meeting is None:
        raise Http404("No such meeting")
    start = meeting.scheduled_at.astimezone(datetime.timezone.utc)
    end = start + datetime.timedelta(minutes=30)
    fmt = "%Y%m%dT%H%M%SZ"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Willow Village//EN", "BEGIN:VEVENT",
        f"UID:{meeting.id}@willowvillage",
        f"DTSTART:{start.strftime(fmt)}", f"DTEND:{end.strftime(fmt)}",
        f"SUMMARY:{meeting.title}", f"DESCRIPTION:{meeting.video_url or meeting.location or ''}",
    ]
    if meeting.video_url:
        lines.append(f"URL:{meeting.video_url}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    resp = HttpResponse("\r\n".join(lines), content_type="text/calendar")
    resp["Content-Disposition"] = 'attachment; filename="care-meeting.ics"'
    return resp


# ── PWA (installable to the home screen) ─────────────────────────────────────
def manifest(request):
    return render(request, "manifest.webmanifest", content_type="application/manifest+json")


def service_worker(request):
    return render(request, "sw.js", content_type="application/javascript")


def install(request):
    return render(request, "install.html")
