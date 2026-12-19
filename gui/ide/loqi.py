"""LoQi offer inside .RAV IDE: workspace plans and HermiTech support.

LoQi is HermiTech's encrypted workspace: Tulpa and SephOS sandboxes, Dev Hub
bounties and support engagements. The IDE only links to it; plans are bought
in LoQi (Settings › Plan) and support on the website. Prices here are for
display and must match LoQi's ``backend/src/payments/plans.ts``.
"""
from __future__ import annotations

from html import escape

DEFAULT_LOQI_URL = "https://loqi-production-4ca3fdb4.up.railway.app"
SUPPORT_URL = "https://hermi-tech-web.vercel.app/pages/loqi/#plans"

PLANS = (
    ("Community", "Free", "10 sandbox hours a month, 1 sandbox at a time"),
    ("Pro", "$15/mo", "40 sandbox hours a month, 2 at a time, 4-hour sessions"),
    ("Team", "$24/member/mo", "60 hours per member, 4 at a time, shared encrypted workspace"),
)
SUPPORT = (
    ("Priority", "$149/mo", "first response within 2 business days, 2 engineering hours a month"),
    ("Premium", "$499/mo", "first response within 1 business day, 6 engineering hours a month, a named engineer"),
)


def loqi_url(setting: str | None, path: str = "") -> str:
    """The LoQi web app address (the ``loqi/url`` setting overrides it) with ``path``."""
    base = (setting or "").strip().rstrip("/") or DEFAULT_LOQI_URL
    if not base.startswith("https://") and not base.startswith("http://localhost"):
        base = DEFAULT_LOQI_URL
    return base + ("/" + path.lstrip("/") if path else "")


def plans_url(setting: str | None) -> str:
    """Where a signed-in user picks a LoQi plan."""
    return loqi_url(setting, "settings")


def offer_html() -> str:
    """The dialog text: what LoQi adds to the IDE, its plans, and support."""
    rows = "".join(f"<li><b>{escape(n)}</b> {escape(p)}: {escape(d)}</li>" for n, p, d in PLANS)
    sup = "".join(f"<li><b>{escape(n)}</b> {escape(p)}: {escape(d)}</li>" for n, p, d in SUPPORT)
    return (
        "<h3>LoQi workspace</h3>"
        "<p>Run Tulpa and SephOS in cloud sandboxes, share a project with an end-to-end encrypted "
        "team space, and take Dev Hub bounties. Same account on the web, Windows and Android.</p>"
        f"<ul>{rows}</ul>"
        "<p>Yearly plans are two months free.</p>"
        "<h3>HermiTech support</h3>"
        f"<ul>{sup}</ul>"
        "<p>Extra engineering hours are $95 each; yearly support is eleven months' price.</p>"
    )
