"""The welcome email new members get when they join a village.

Laid out like a short newsletter/article: a masthead, a lede, a hero image, then
two-column sections (a small phone-framed screenshot beside the text, alternating
sides) divided by hairline rules.
"""
import html as _html

from django.urls import reverse

from . import models as m
from . import services

A = "#68785A"          # Soft Sage accent
INK = "#2E322B"
BODY = "#3a3f36"
RULE = "#e6e3d7"
SERIF = "Georgia, 'Times New Roman', serif"
SANS = "-apple-system, 'Segoe UI', Inter, Arial, sans-serif"


def _esc(s):
    return _html.escape(str(s or ""))


def welcome_html(circle, user, base):
    base = base.rstrip("/")

    def link(name, *args):
        return base + reverse(name, args=list(args))

    home = link("circle_detail", circle.id)
    name = _esc(circle.name)
    first = _esc((user.full_name or "").split()[0]) if user.full_name else "there"

    # App snapshots the owner uploaded — served as real image URLs (email-safe).
    have = set((m.AppConfig.get().welcome_images or {}).keys())

    def phone(slot, margin="0 auto", width="130px"):
        """A screenshot in a small, stylistic phone frame (email-safe: nested
        divs + rounded corners; degrades to a dark rectangle in old clients)."""
        if slot not in have:
            return ""
        src = link("welcome_image", slot)
        return f"""
      <div style="width:{width};margin:{margin};background:#26291f;border-radius:26px;padding:9px 8px 11px;box-shadow:0 8px 20px rgba(38,41,31,.20)">
        <div style="width:30px;height:4px;background:#565b4c;border-radius:3px;margin:0 auto 7px"></div>
        <img src="{src}" alt="" style="width:100%;display:block;border-radius:16px;border:0">
        <div style="width:54px;height:4px;background:#565b4c;border-radius:3px;margin:7px auto 0"></div>
      </div>"""

    def text_block(title, text, cta, href):
        return (f'<h2 style="font-family:{SERIF};font-size:22px;font-weight:700;color:{INK};margin:0 0 7px">{title}</h2>'
                f'<p style="font-family:{SERIF};font-size:18px;line-height:1.5;color:{BODY};margin:0">{text}</p>'
                f'<p style="margin:9px 0 0"><a href="{href}" style="font-family:{SANS};font-weight:700;color:{A};text-decoration:none;font-size:16px">{cta} &rarr;</a></p>')

    specs = [
        ("Questions? Start here",
         "Plain-language answers to the things families usually wonder about, from adding an appointment to turning on alerts.",
         "Read the Q&A", link("faq"), "learn"),
        ("Lend a hand",
         "Helping Hands is where anyone can ask for a ride, an errand, or some company — and anyone can sign up to help.",
         "Open Helping Hands", link("circle_outings", circle.id), "hands"),
        ("Choose what you hear about",
         "Follow only what matters to you — her medications, journal notes, messages — and turn on phone alerts or texts if you'd like.",
         "Set up notifications", link("my_notifications", circle.id), "notif"),
        ("Add your details",
         "Add your cell number so the family can FaceTime you right from the app, and get texts if you turn them on.",
         "Go to my profile", link("profile"), "profile"),
    ]
    if services.suggestions_enabled(circle):
        specs.append((
            "Share an idea",
            "Have a thought on how to make this better? Post it to the suggestion board — signed or anonymous — and love the ideas you like.",
            "Open the board", link("circle_suggestions", circle.id), "suggest"))
    specs.append((
        "Bring in the rest of the family",
        "Know someone who should be here? Grab the invite link and pass it along — one link, and anyone can join.",
        "Share with others", link("circle_team", circle.id), None))

    rows = ""
    for i, (title, text, cta, href, slot) in enumerate(specs):
        tb = text_block(title, text, cta, href)
        if slot in have:
            pic = phone(slot)
            if i % 2 == 0:  # phone left, text right
                img_td = f'<td width="35%" valign="middle" style="padding:18px 6px 8px 0">{pic}</td>'
                txt_td = f'<td valign="middle" style="padding:18px 0 8px 14px">{tb}</td>'
                cells = img_td + txt_td
            else:           # text left, phone right
                txt_td = f'<td valign="middle" style="padding:18px 14px 8px 0">{tb}</td>'
                img_td = f'<td width="35%" valign="middle" style="padding:18px 0 8px 6px">{pic}</td>'
                cells = txt_td + img_td
            rows += (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                     f'style="border-top:1px solid {RULE};margin-top:16px"><tr>{cells}</tr></table>')
        else:
            rows += f'<div style="border-top:1px solid {RULE};padding-top:18px;margin-top:16px">{tb}</div>'

    return f"""\
<div style="max-width:600px;margin:0 auto;background:#ffffff">
  <div style="background:#EFEDE3;padding:26px 30px 22px;border-bottom:3px solid {A}">
    <div style="font-family:{SANS};font-size:13px;letter-spacing:.2em;text-transform:uppercase;color:{A};font-weight:700">Willow Village</div>
    <div style="font-family:{SERIF};font-size:33px;font-weight:700;color:{INK};line-height:1.15;margin-top:6px">Welcome to {name}</div>
    <div style="font-family:{SERIF};font-size:17px;font-style:italic;color:{BODY};margin-top:5px">Your quick guide to getting started</div>
  </div>
  <div style="padding:26px 30px">
    <p style="font-family:{SERIF};font-size:19px;line-height:1.6;color:{INK};margin:0 0 4px">Hi {first} — welcome in. This is our family's shared home for looking after each other: messages, the calendar, medications, a journal, and a few things that make it easier to show up. However you like to help is welcome.</p>
    {phone("hero", margin="18px auto 6px", width="190px")}
    <div style="text-align:center;margin:16px 0 2px">
      <a href="{home}" style="display:inline-block;background:{A};color:#ffffff;text-decoration:none;font-family:{SANS};font-weight:700;font-size:18px;padding:15px 28px;border-radius:12px">Open {name}</a>
    </div>
    {rows}
    <p style="font-family:{SERIF};font-size:18px;line-height:1.6;color:{BODY};border-top:1px solid {RULE};padding-top:20px;margin-top:22px">That's the tour. Have a look around, and if anything's unclear the Q&amp;A has you covered. So glad you're here. &#128153;</p>
  </div>
  <div style="background:#EFEDE3;padding:18px 30px;font-family:{SANS};font-size:13px;color:#8C9082">
    You're getting this because you were added to {name} on Willow Village.
  </div>
</div>"""
