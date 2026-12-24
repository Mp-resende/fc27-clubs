"""Página de planos. Só é registrada com ``BILLING_ENABLED=true``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_optional_user
from app.config import settings
from app.dashboard.common import render
from app.db.models import PaymentOrder, User

router = APIRouter()


@router.get("/planos")
def plans(request: Request, db: Session = Depends(get_db), user: User | None = Depends(get_optional_user)):
    order = None
    if user:
        order = (db.query(PaymentOrder)
                 .filter(PaymentOrder.user_id == user.id, PaymentOrder.status == "pending")
                 .order_by(PaymentOrder.created_at.desc()).first())
    return render(request, "plans.html", {
        "club_name": "Upzin Scouts", "current_user": user, "is_pro": bool(user and user.plan_tier == "pro"),
        "user_plan": user.plan_tier if user else "anonymous", "pro_price": "39,90",
        "active_order": order, "is_debug": settings.DEBUG})
