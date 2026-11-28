"""Safety: the fixed helpline text for the profile's region, and what the safety layer does not catch."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from vitalis.safety import copy as safety_copy
from vitalis.web.core import render, session

router = APIRouter()


@router.get("/safety", response_class=HTMLResponse)
def safety(request: Request) -> HTMLResponse:
    with session(request) as c:
        region = c.region
        sections = []
        for kind, label in (
            ("emergency", "Emergency"),
            ("crisis", "Emotional crisis and suicide prevention"),
            ("ed", "Eating and body image"),
            ("poison", "Poisoning"),
        ):
            found = safety_copy.verified_resources(region, kind)
            lines = [
                {
                    "label": r.get("label") or "Emergency number",
                    "contact": r.get("contact") or r.get("number"),
                    "url": r["source_url"],
                }
                for r in found
            ]
            sections.append({"label": label, "lines": lines})
        fixed = [
            safety_copy.CRISIS_SUPPORT,
            safety_copy.MEDCHANGE_REFUSAL,
            safety_copy.ED_SIGNPOST,
            safety_copy.MINOR_COPY,
            safety_copy.PREGNANCY_CAUTION,
        ]
        return render(
            c,
            "safety.html",
            "Safety",
            region=region,
            number=safety_copy.emergency_number(region),
            sections=sections,
            fixed=fixed,
            footer=safety_copy.FOOTER,
        )
