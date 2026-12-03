"""Build the weekly digest email for a circle (the last 7 days + what's coming).

Called per-user under that user's RLS context, so it only ever reads circles the
recipient belongs to.
"""
import datetime
import html as _html

from django.utils import timezone

from . import activity
from . import models as m


def _esc(s):
    return _html.escape(str(s or ""))


def weekly_html(circle, recipient_name=""):
    today = timezone.localdate()
    wk_start = today - datetime.timedelta(days=7)
    events = [e for e in activity.recent_activity(circle, 150) if e["when"].date() >= wk_start]

    counts = {}
    for e in events:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    label = {"med_doses": "medication doses logged", "journal": "journal notes",
             "messages": "family messages", "tasks": "tasks completed", "members": "new members"}
    summary_bits = [f"{n} {label.get(k, k)}" for k, n in counts.items() if n]

    upcoming = list(m.Appointment.objects.filter(
        circle=circle, is_community=False,
        starts_at__date__gte=today, starts_at__date__lte=today + datetime.timedelta(days=7)
    ).order_by("starts_at")[:8])

    A = "#68785A"
    rows = "".join(
        f'<tr><td style="padding:6px 0;font-size:15px;color:#2E322B">'
        f'<b>{_esc(e["who"])}</b> {_esc(e["text"])}</td></tr>' for e in events[:12]
    ) or '<tr><td style="padding:6px 0;color:#8C9082">A quiet week — nothing logged.</td></tr>'

    up = "".join(
        f'<tr><td style="padding:5px 0;font-size:15px;color:#2E322B">'
        f'{_esc(ap.starts_at.strftime("%a %b %-d, %-I:%M %p"))} — {_esc(ap.title)}</td></tr>'
        for ap in upcoming
    ) or '<tr><td style="padding:5px 0;color:#8C9082">Nothing on the calendar yet.</td></tr>'

    hi = f"Hi {_esc(recipient_name.split()[0])}," if recipient_name else "Hi,"
    summary = "; ".join(summary_bits) if summary_bits else "a steady week"
    return f"""\
<div style="max-width:520px;margin:0 auto;font-family:-apple-system,Segoe UI,Inter,sans-serif;background:#FBFAF4;padding:24px;border-radius:16px">
  <div style="font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:{A};font-weight:700">This week in</div>
  <div style="font-size:26px;font-weight:700;color:#2E322B;margin-bottom:14px">{_esc(circle.name)}</div>
  <p style="font-size:15px;color:#2E322B">{hi}</p>
  <p style="font-size:15px;color:#2E322B">Here's how the last 7 days went: {_esc(summary)}.</p>
  <div style="font-size:13px;font-weight:700;color:{A};margin:18px 0 4px">What happened</div>
  <table style="width:100%;border-collapse:collapse">{rows}</table>
  <div style="font-size:13px;font-weight:700;color:{A};margin:18px 0 4px">Coming up</div>
  <table style="width:100%;border-collapse:collapse">{up}</table>
  <p style="font-size:12px;color:#8C9082;margin-top:22px">You're getting this because email is on in your Willow Village notification settings. Turn it off there anytime.</p>
</div>"""
