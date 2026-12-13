"""Optional customer profiles and descriptive purchase insights for GV Cosmetics.
Import this router BEFORE Base.metadata.create_all() in app/main.py.
No changes to existing users, orders, products or refunds tables are needed.
"""
from collections import Counter, defaultdict
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.orm import Session, selectinload, load_only
import json

from ..database import Base, get_db
from .. import auth, models

router = APIRouter(prefix="/customer-insights", tags=["customer insights"])


class CustomerPreference(Base):
    __tablename__ = "customer_preferences"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    consent = Column(Boolean, nullable=False, default=False)
    gender = Column(String(32), nullable=True)
    height_cm = Column(Float, nullable=True)
    weight_kg = Column(Float, nullable=True)
    categories_json = Column(Text, nullable=False, default="[]")
    favorite_products = Column(String(400), nullable=True)
    product_wants = Column(String(400), nullable=True)
    hair_type = Column(String(32), nullable=True)
    fragrance = Column(String(32), nullable=True)
    budget = Column(String(32), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class PreferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    consent: bool = False
    gender: Optional[Literal["Woman", "Man", "Non-binary", "Self-described / other", "Prefer not to say"]] = None
    height_cm: Optional[float] = Field(default=None, ge=30, le=300)
    weight_kg: Optional[float] = Field(default=None, gt=0, le=500)
    categories: list[str] = Field(default_factory=list, max_length=20)
    favorite_products: Optional[str] = Field(default=None, max_length=400)
    product_wants: Optional[str] = Field(default=None, max_length=400)
    hair_type: Optional[Literal["Straight", "Wavy", "Curly", "Coily", "Other", "Prefer not to say"]] = None
    fragrance: Optional[Literal["Unscented", "Fresh", "Floral", "Fruity", "Woody", "No preference"]] = None
    budget: Optional[Literal["Below ₱100", "₱100–₱299", "₱300–₱499", "₱500 and above", "No preference"]] = None


FIELDS = ("gender", "height_cm", "weight_kg", "favorite_products", "product_wants", "hair_type", "fragrance", "budget")


def _customer(user):
    if user.role != models.Role.customer:
        raise HTTPException(403, "Customer account required")
    return user


def _public(row):
    if not row or not row.consent:
        return {"consent": False, "categories": [], **dict.fromkeys(FIELDS), "updated_at": None}
    return {"consent": True, "categories": json.loads(row.categories_json or "[]"),
            **{k: getattr(row, k) for k in FIELDS},
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def _categories(db):
    return sorted({x[0] for x in db.query(models.Product.category).distinct().all() if x[0]})


@router.get("/me")
def my_preferences(db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user)):
    _customer(user)
    return {"profile": _public(db.get(CustomerPreference, user.id)), "available_categories": _categories(db)}


@router.put("/me")
def save_preferences(payload: PreferenceIn, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user)):
    _customer(user)
    if not payload.consent:
        raise HTTPException(400, "Choose whether to share your optional profile. Use Delete to remove a saved profile.")
    cats = list(dict.fromkeys(c.strip() for c in payload.categories if c.strip()))
    row = db.get(CustomerPreference, user.id)
    previous = set(_public(row)["categories"])
    if any(len(c) > 100 or c not in (set(_categories(db)) | previous) for c in cats):
        raise HTTPException(400, "Choose categories from the product list.")
    if row is None:
        row = CustomerPreference(user_id=user.id)
        db.add(row)
    row.consent = True
    row.categories_json = json.dumps(cats, ensure_ascii=False)
    for k in FIELDS:
        setattr(row, k, getattr(payload, k) if getattr(payload, k) != "" else None)
    row.updated_at = datetime.utcnow()
    db.commit()
    return {"profile": _public(row), "available_categories": _categories(db)}


@router.delete("/me")
def delete_preferences(db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user)):
    _customer(user)
    row = db.get(CustomerPreference, user.id)
    if row is not None:
        db.delete(row)
        db.commit()
    return {"deleted": True}


def _rank(counter, limit=5):
    return [{"name": name, "quantity": qty} for name, qty in sorted(counter.items(), key=lambda x: (-x[1], x[0])) if qty > 0][:limit]


@router.get("/admin")
def admin_insights(db: Session = Depends(get_db), admin: models.User = Depends(auth.get_current_admin)):
    users = db.query(models.User).filter(models.User.role == models.Role.customer).order_by(models.User.id).all()
    preferences = {p.user_id: p for p in db.query(CustomerPreference).filter(CustomerPreference.consent.is_(True)).all()}
    categories = dict(db.query(models.Product.id, models.Product.category).all())
    product_names = dict(db.query(models.Product.id, models.Product.name).all())
    orders = db.query(models.Order).filter(models.Order.status == models.OrderStatus.Delivered,
                                            models.Order.payment_status == "paid").options(selectinload(models.Order.items)).all()
    # Completed refunds only. Load no photo blobs.
    refunds = db.query(models.RefundRequest).options(load_only(models.RefundRequest.order_id, models.RefundRequest.items_json,
                        models.RefundRequest.amount)).filter(models.RefundRequest.status == "Completed").all()
    refunds_by_order = defaultdict(list)
    for r in refunds:
        refunds_by_order[r.order_id].append(r)
    stats = defaultdict(lambda: {"orders": 0, "net_spend": 0.0, "units": 0, "last_purchase": None,
                                 "products": Counter(), "categories": Counter()})
    for o in orders:
        s = stats[o.user_id]
        returned = Counter()
        for r in refunds_by_order[o.id]:
            for line in r.items:
                if isinstance(line, dict) and isinstance(line.get("item_id"), int) and isinstance(line.get("qty"), int):
                    returned[line["item_id"]] += max(0, line["qty"])
        s["orders"] += 1
        s["net_spend"] += max(0, float(o.total or 0) - sum(float(r.amount or 0) for r in refunds_by_order[o.id]))
        if o.created_at and (not s["last_purchase"] or o.created_at > s["last_purchase"]):
            s["last_purchase"] = o.created_at
        for i in o.items:
            qty = max(0, (i.quantity or 0) - returned[i.id])
            s["units"] += qty
            s["products"][i.product_name] += qty
            s["categories"][categories.get(i.product_id, "Unclassified")] += qty
    wishes = defaultdict(set)
    for uid, pid in db.query(models.WishlistItem.user_id, models.WishlistItem.product_id).all():
        if pid in product_names:
            wishes[uid].add(product_names[pid])
    result = []
    for u in users:
        s = stats[u.id]
        profile = _public(preferences.get(u.id))
        result.append({"id": u.id, "name": u.name, "email": u.email, "profile": profile,
                       "paid_delivered_orders": s["orders"], "net_spend": round(s["net_spend"], 2),
                       "net_units": s["units"], "last_purchase": s["last_purchase"].isoformat() if s["last_purchase"] else None,
                       "top_products": _rank(s["products"]), "top_categories": _rank(s["categories"]),
                       "wishlist": sorted(wishes[u.id])})
    return {"customers": result, "metric_basis": "Paid, delivered orders less completed refunds; all recorded time."}
