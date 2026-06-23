"""
app/utils/plan_gate.py

Plan enforcement utility.

Free plan limits:
  - Upload max 2 documents
  - Flashcards are fully available on free plan
  - All other AI features require Pro

Usage in route handlers:
    from app.utils.plan_gate import require_feature, require_doc_slot

    require_feature(user, "summary")      # raises HTTP 403 if not allowed
    require_doc_slot(user, doc_count)     # raises HTTP 403 if at limit
"""
from __future__ import annotations

from fastapi import HTTPException

# Features that are available on the free plan
FREE_FEATURES: frozenset[str] = frozenset({"flashcards"})

# Document limit for free plan
FREE_DOC_LIMIT = 2


def is_pro(user) -> bool:
    """Return True if the user has a Pro (or higher) plan."""
    plan = getattr(user, "plan", "free") or "free"
    return plan.lower() in ("pro", "admin", "team")


def check_plan_feature(user, feature: str) -> bool:
    """
    Return True if the user may access this feature.
    Pro users: always True.
    Free users: True only for features in FREE_FEATURES.
    """
    if is_pro(user):
        return True
    return feature in FREE_FEATURES


def require_feature(user, feature: str) -> None:
    """
    Raise HTTP 403 with a structured JSON body if the user cannot
    access this feature.  The frontend reads `error: "pro_required"`
    and opens the UpgradeModal automatically.
    """
    if not check_plan_feature(user, feature):
        raise HTTPException(
            status_code=403,
            detail={
                "error":   "pro_required",
                "feature": feature,
                "message": "This feature requires a Pro plan.",
            },
        )


def require_doc_slot(user, current_doc_count: int) -> None:
    """
    Raise HTTP 403 if a free user has reached the 2-document limit.
    """
    if is_pro(user):
        return
    if current_doc_count >= FREE_DOC_LIMIT:
        raise HTTPException(
            status_code=403,
            detail={
                "error":   "pro_required",
                "feature": "doc_limit",
                "message": (
                    f"Free plan is limited to {FREE_DOC_LIMIT} documents. "
                    "Upgrade to Pro for unlimited uploads."
                ),
            },
        )
