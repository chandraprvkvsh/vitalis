"""Fixed page copy for the web UI. Calm, plain, no judgement. Linted by tests/web/test_web_copy.py.

The safety copy (emergency, crisis, medicine, minor, pregnancy, coverage) lives in `vitalis.safety.copy`;
plan copy in `vitalis.plans`; search copy in `vitalis.search.copy`. This module only holds the page wording.
"""

from __future__ import annotations

__all__ = ["COPY", "REASON_LABELS"]

COPY: dict[str, str] = {
    "brand": "Vitalis",
    "tagline": "A private health logbook on this computer.",
    "not_advice": (
        "Vitalis is a personal record and information tool. It is not medical advice and does not replace your "
        "clinician or pharmacist."
    ),
    "skip": "Skip to the main content",
    "safety_link": "Safety and emergency numbers",
    "today_intro": "Today at a glance. Everything here is optional.",
    "log_today_heading": "Log today",
    "log_today_intro": "Add what you want to remember. A line or two is plenty.",
    "next_reminders_heading": "Next reminders",
    "no_reminders": "No reminders yet. You set them yourself on the Reminders page.",
    "quiet_hours": "Quiet hours",
    "quiet_hours_note": "Reminders you set yourself still arrive. Optional nudges stay quiet during these hours.",
    "daily_heading": "Today's actions (at most three)",
    "daily_none": "No actions for today. Plans are optional: you can look at them on the Plans page.",
    "capture_heading": "Write it down",
    "capture_intro": (
        "Write in your own words. The assistant only suggests entries. Nothing is saved until you accept it."
    ),
    "capture_nothing_saved": "Nothing is saved until you accept it.",
    "capture_failed": (
        "The assistant could not read that this time. Your words are kept. You can use the quick-log forms below."
    ),
    "capture_nothing": "No entries were suggested. You can use the quick-log forms below.",
    "no_assistant": "No assistant is set up, so free text is not read. The quick-log forms below work without one.",
    "quick_heading": "Quick log",
    "recent_heading": "Recent entries",
    "labs_heading": "Lab results as printed",
    "labs_note": "Shown exactly as printed on the report: the same words, units and printed range.",
    "as_stated": "as stated",
    "as_typed": "Shown as you typed it.",
    "accept_all_off": "Accept all is off for this batch. Each item needs your own check.",
    "profile_heading": "Your profile",
    "profile_intro": "Everything here is in your own words and stays on this computer.",
    "age_band_note": (
        "Plan pages are for adults. Confirm your age band to see them. Under 18, or not confirmed: they stay off."
    ),
    "plans_off_heading": "Plan suggestions are off",
    "plans_off_unconfirmed": (
        "Plan suggestions are for adults. Confirm in your profile that you are an adult and choose an age band to "
        "see them."
    ),
    "plans_off_minor": (
        "Plan suggestions are off because the notes suggested you may be under 18. This app is for adults. Please "
        "talk with a trusted adult, a school nurse or your doctor about your health."
    ),
    "plans_intro": (
        "General guidance from public health sources, shown with its source. It is information, not a prescription."
    ),
    "plan_proposal_note": "This is not part of your plan until you accept it. Nothing is saved until you accept.",
    "plan_accepted": "Accepted",
    "topics_heading": "Topics to discuss with your clinician",
    "topics_note": "These are for you to read. They are not suggestions to act on.",
    "step_offer_heading": "A small next step is on offer",
    "step_offer_note": "Nothing changes unless you accept.",
    "trends_intro": "Counts and the values you entered, as tables. No targets and no judgement.",
    "ask_heading": "Ask a question",
    "ask_intro": (
        "Your question is shortened first so that no personal detail is sent. You see the exact words that would be "
        "searched, and nothing is sent until you press Send."
    ),
    "ask_preview_heading": "This is exactly what would be searched",
    "ask_cancelled": "Nothing was sent.",
    "ask_blocked": (
        "Nothing was sent. Web search is switched off for this question as a safety measure. "
        "Your clinician or pharmacist can help with it."
    ),
    "ask_expired": "That preview is no longer available. Nothing was sent. Ask again if you like.",
    "ask_no_assistant": "No assistant is set up, so answers cannot be phrased. Nothing was sent.",
    "reminders_intro": "Only reminders you set yourself. Nothing is added for you.",
    "appointments_intro": "Appointments and the questions you want to ask your clinician.",
    "summaries_intro": "Counts for the week, from your own entries.",
    "settings_intro": "Settings stay on this computer.",
    "forget_heading": "Forget everything",
    "forget_note": (
        "This deletes every entry, plan and setting from this computer. It cannot be undone. Type the phrase below to "
        "confirm."
    ),
    "doctor_intro": "Plain status of the parts of Vitalis. No health text is shown here.",
    "safety_heading": "Safety",
    "safety_intro": "What to do if you or someone near you may be in danger, and what this app does not catch.",
    "error_404": "That page does not exist.",
    "saved": "Saved.",
    "nothing_to_show": "Nothing to show yet.",
}

REASON_LABELS: dict[str, str] = {
    "flagged": "Some items are flagged, so each needs your own check.",
    "paste": "This was a pasted note, so each item needs your own check.",
    "plan": "Plan suggestions are accepted one at a time.",
    "unanswered": "Some items still need an answer from you.",
    "empty": "Nothing is waiting in this batch.",
}
