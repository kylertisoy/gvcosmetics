"""
Refunds: the customer received the wrong item, or a damaged one.

  Customer
    POST /refunds                    ask for a refund on a Delivered order (items, reason, photos)
    GET  /refunds/mine               my refund requests and where each one stands
    POST /refunds/{id}/cancel        withdraw a request that has not been decided yet
  Admin
    GET  /refunds                    every request, with photos, customer and rider info
    GET  /refunds/pending            how many are waiting (drives the badge and the pop-up)
    POST /refunds/{id}/decide        approve (and pick a rider) or reject (with a reason)
    POST /refunds/{id}/assign        pick or change the rider for an approved request
    POST /refunds/{id}/stock         choose what happens to the returned items' stock
    GET  /refunds/completed          completed refunds (the Dashboard and Analytics subtract these)
    GET  /refunds/stock-log          units put back / written off, for the Inventory page
  Rider (no login: the secret link token identifies them)
    POST /refunds/rider-list         the refund pickups assigned to this rider
    POST /refunds/rider-complete     the rider collected the item and handed over the refund

Flow: Requested -> Approved (rider sent to the customer) -> Completed. Or Rejected / Cancelled.

Stock (what happens to the shelf when the rider brings the item back):
  * Wrong item  -> the product the customer ORDERED never really left the shelf, so it is put back
                   (+quantity). The wrong product that was sent returns to its own shelf, where the
                   system already counts it, so nothing else changes.
  * Damaged     -> the unit left the shelf when it was sold and comes back unsellable, so stock is
                   NOT increased. It is recorded as written off, so you can see the damaged units.
  * Other       -> unknown, so the admin chooses on the Refunds screen.
  The admin can change the choice at any time ("put back in stock" / "write off"); the stock and
  the record are corrected. Completed refunds also reduce sales on the Dashboard and Analytics.

Everyone is told at each step, in the app and by email: the admin hears about a new request, the
rider is told about a pickup (email, and it appears on their page), and the customer hears every
decision. A refund can only be asked for within REFUND_WINDOW_DAYS (default 7) of delivery, once
per order, and with at least one photo when the item is wrong or damaged.
A paid-in-cash (COD) order is refunded in cash by the rider; for orders paid online the rider only
collects the item, and the shop sends the money back to the customer's payment method.
"""

import json
import os
import re
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models, auth, notify, stock
from ..database import get_db
from .delivery import _rider_by_token, _customer_phone, _is_fresh, RiderToken

router = APIRouter(prefix="/refunds", tags=["refunds"])

REASONS = {
    "wrong_item": "Wrong item received",
    "damaged": "Item is damaged",
    "other": "Other problem",
}
PHOTO_REQUIRED = ("wrong_item", "damaged")
MAX_IMAGES = 3
MAX_IMAGE_CHARS = 1_500_000
MAX_COMMENT = 1000
# Only genuine image data URLs (letters, digits, + / = after the comma): nothing that could smuggle code into the admin page
IMAGE_RE = re.compile(r"data:image/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+")


def window_days() -> int:
    try:
        return min(60, max(1, int(os.getenv("REFUND_WINDOW_DAYS", "7"))))
    except ValueError:
        return 7


class RefundCreate(BaseModel):
    order_id: int
    reason: str
    comment: str = ""
    item_ids: List[int] = []
    images: List[str] = []


class RefundDecision(BaseModel):
    approve: bool
    note: str = ""
    rider_id: Optional[int] = None


class RefundAssign(BaseModel):
    rider_id: int


class StockActionIn(BaseModel):
    action: str


class RiderRefundDone(BaseModel):
    token: str
    refund_id: int


AUTO_STOCK_ACTION = {"wrong_item": "restocked", "damaged": "written_off"}
STOCK_NOTES = {
    "restocked": "the return was logged. Check Inventory & Sales for any batches awaiting inspection",
    "written_off": "the returned item(s) were written off as damaged and NOT put back into stock",
    None: "the stock needs your decision on the Refunds screen",
}


def _get_product(db, product_id):
    return (
        db.query(models.Product).filter(models.Product.id == product_id).first()
        if product_id
        else None
    )


def apply_stock_action(db, r, action, order_number=None):
    """Keep original decisions in the movement ledger. The old summary shows the latest choice."""
    if action not in ("restocked", "written_off"):
        raise HTTPException(400, "Unknown stock action.")
    if action == r.stock_action:
        return
    actor = db.info.get("gv_actor")
    conn = db.connection()
    with db.no_autoflush:
        for line in sorted(r.items, key=lambda x: x.get("product_id") or 0):
            p = (
                db.query(models.Product)
                .filter(models.Product.id == line.get("product_id"))
                .with_for_update()
                .first()
            )
            n = line["qty"]
            if not p and action == "restocked":
                stock.fail("This product was removed. Reconcile it before restocking.")
            if p:
                db.info.setdefault("gv_handled", set()).add(p.id)
                if r.stock_action == "restocked":
                    held = stock.execute(
                        conn,
                        """UPDATE gv_holds SET resolved_at=now(),resolution='written off'
                         WHERE refund_id=:r AND product_id=:p AND resolved_at IS NULL RETURNING id""",
                        r=r.id,
                        p=p.id,
                    ).first()
                    if not held:
                        stock.reverse(conn, p, n, order_number, actor, r.id)
                if action == "restocked":
                    if stock.execute(
                        conn,
                        "SELECT 1 FROM gv_movements WHERE product_id=:p AND reference=:o AND kind='checkout'",
                        p=p.id,
                        o=order_number,
                    ).first():
                        stock.restore(
                            conn, p, n, order_number, actor, "return_restock", r.id
                        )
                    else:
                        stock.hold(conn, p, n, order_number, actor, r.id)
                else:
                    stock.record(
                        conn,
                        p,
                        None,
                        0,
                        "return_damaged",
                        actor,
                        order_number,
                        f"{n} units written off. {r.reason}",
                        refund_id=r.id,
                    )
                stock.reconcile(conn, p)
        db.query(models.StockAdjustment).filter_by(refund_id=r.id).delete(
            synchronize_session=False
        )
        for line in r.items:
            db.add(
                models.StockAdjustment(
                    product_id=line.get("product_id"),
                    product_name=line["name"],
                    qty=line["qty"],
                    kind="restock" if action == "restocked" else "damaged",
                    refund_id=r.id,
                    order_number=order_number,
                    reason=r.reason,
                )
            )
    r.stock_action = action


def _peso(n) -> str:
    return f"₱{float(n or 0):,.2f}"


def _iso(dt):
    return dt.isoformat() if dt else None


def _get_order(db, order_id):
    return db.query(models.Order).filter(models.Order.id == order_id).first()


def _get_rider(db, rider_id):
    return (
        db.query(models.Rider).filter(models.Rider.id == rider_id).first()
        if rider_id
        else None
    )


def _items_text(r) -> str:
    return ", ".join(f"{i['qty']} × {i['name']}" for i in r.items)


def _inapp(db, user_id, title, message) -> None:
    db.add(
        models.Notification(user_id=user_id, title=title, message=message, type="info")
    )


def _admins(db):
    return db.query(models.User).filter(models.User.role == models.Role.admin).all()


def _tell_admins(db, title, message) -> None:
    for a in _admins(db):
        _inapp(db, a.id, title, message)
        notify.email_user(
            a,
            f"[GV Cosmetics] {title}",
            f"{message}\n\nOpen Refunds in the admin panel to see the details.\n\nGV Cosmetics",
        )


def _tell_customer(db, order, title, message) -> None:
    _inapp(db, order.user_id, title, message)
    notify.email_user(
        getattr(order, "user", None),
        title,
        f"Hi {((order.user.name if order.user else '') or 'there').split()[0]},\n\n{message}\n\nGV Cosmetics",
    )


def _tell_rider(db, rider, r, order) -> None:
    """Emails the rider the refund pickup (if they have an email), with their page link."""
    site = notify.site_url(db)
    link = f"{site}/rider.html?t={rider.token}" if site else ""
    cash = (
        f"Hand the customer {_peso(r.amount)} in cash after you collect the item."
        if order.payment_method == "cod"
        else "Collect the item only. The shop will send the refund to the customer's payment method."
    )
    body = (
        f"Hi {(rider.name or 'there').split()[0]},\n\nYou have a REFUND PICKUP.\n\n"
        f"Order: {order.order_number}\nCustomer: {order.shipping_name or ''}\nAddress: {order.shipping_address or ''}\n"
        f"Phone: {_customer_phone(order) or 'not on file'}\nProblem: {REASONS.get(r.reason, r.reason)}"
        f"{(' – ' + r.comment) if r.comment else ''}\nItems: {_items_text(r)}\nRefund amount: {_peso(r.amount)}\n\n{cash}\n\n"
        + (
            f"Open your rider page (directions, call button and the Refund done button):\n{link}\n\n"
            if link
            else "Open your rider page from the link the shop gave you.\n\n"
        )
        + "This is your personal link. Please keep it private.\n\nGV Cosmetics"
    )
    if rider.email:
        notify.send_async(
            rider.email, rider.name, f"Refund pickup: {order.order_number}", body
        )


def _out(r, order, rider, admin=False) -> dict:
    d = {
        "id": r.id,
        "order_id": r.order_id,
        "order_number": order.order_number if order else None,
        "reason": r.reason,
        "reason_label": REASONS.get(r.reason, r.reason),
        "comment": r.comment or "",
        "items": r.items,
        "amount": r.amount,
        "image_count": len(r.images),
        "status": r.status,
        "admin_note": r.admin_note or "",
        "created_at": _iso(r.created_at),
        "decided_at": _iso(r.decided_at),
        "completed_at": _iso(r.completed_at),
        "rider": {"name": rider.name, "phone": rider.phone}
        if rider and r.status in ("Approved", "Completed")
        else None,
    }
    if admin:
        user = getattr(order, "user", None) if order else None
        d.update(
            {
                "images": r.images,
                "rider_id": r.rider_id,
                "customer": (order.shipping_name or (user.name if user else None))
                if order
                else None,
                "customer_email": user.email if user else None,
                "customer_phone": _customer_phone(order) if order else None,
                "address": order.shipping_address if order else None,
                "payment_method": order.payment_method if order else None,
                "original_rider_id": order.rider_id if order else None,
                "stock_action": r.stock_action,
            }
        )
    return d


# ───────────── customer ─────────────
@router.post("")
def create_refund(
    payload: RefundCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(auth.get_current_user),
):
    order = _get_order(db, payload.order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    if order.user_id != user.id:
        raise HTTPException(403, "You can only ask for a refund on your own orders")
    if order.status != models.OrderStatus.Delivered:
        raise HTTPException(
            400, "You can ask for a refund once your order has been delivered."
        )
    days = window_days()
    if order.delivered_at and datetime.utcnow() - order.delivered_at > timedelta(
        days=days
    ):
        raise HTTPException(
            400,
            f"The refund period ({days} days after delivery) has ended for this order.",
        )
    if any(
        r.status != "Cancelled"
        for r in db.query(models.RefundRequest)
        .filter(models.RefundRequest.order_id == order.id)
        .all()
    ):
        raise HTTPException(409, "A refund request already exists for this order.")
    if payload.reason not in REASONS:
        raise HTTPException(400, "Please choose what the problem is.")
    comment = (payload.comment or "").strip()
    if len(comment) > MAX_COMMENT:
        raise HTTPException(
            400, f"Please keep the description under {MAX_COMMENT} characters."
        )
    if payload.reason == "other" and len(comment) < 5:
        raise HTTPException(400, "Please describe the problem.")

    lines = {i.id: i for i in order.items}
    chosen = []
    for iid in dict.fromkeys(payload.item_ids):
        if iid not in lines:
            raise HTTPException(400, "One of the chosen items is not in this order.")
        chosen.append(lines[iid])
    if not chosen:
        raise HTTPException(400, "Choose which item(s) have a problem.")

    if len(payload.images) > MAX_IMAGES:
        raise HTTPException(400, f"You can attach up to {MAX_IMAGES} photos.")
    for img in payload.images:
        if len(img) > MAX_IMAGE_CHARS or not IMAGE_RE.fullmatch(img):
            raise HTTPException(400, "Photos must be images, and not too large.")
    if payload.reason in PHOTO_REQUIRED and not payload.images:
        raise HTTPException(
            400, "Please add at least one photo that shows the problem."
        )

    snapshot = [
        {
            "item_id": i.id,
            "product_id": i.product_id,
            "name": i.product_name,
            "qty": i.quantity,
            "unit_price": i.unit_price,
        }
        for i in chosen
    ]
    r = models.RefundRequest(
        order_id=order.id,
        user_id=user.id,
        reason=payload.reason,
        comment=comment,
        items_json=json.dumps(snapshot),
        amount=round(sum(i.unit_price * i.quantity for i in chosen), 2),
        images_json=json.dumps(payload.images),
        status="Requested",
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    _tell_customer(
        db,
        order,
        "Refund request received",
        f"We received your refund request for order {order.order_number} ({_items_text(r)}, {_peso(r.amount)}). "
        f"We'll review it and let you know soon.",
    )
    _tell_admins(
        db,
        "New refund request",
        f"{order.shipping_name or user.name} asked for a refund on {order.order_number}: {REASONS[r.reason]}. "
        f"Items: {_items_text(r)}. Amount: {_peso(r.amount)}.",
    )
    db.commit()
    return _out(r, order, None)


@router.get("/mine")
def my_refunds(
    db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user)
):
    out = []
    for r in (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.user_id == user.id)
        .all()
    ):
        out.append(_out(r, _get_order(db, r.order_id), _get_rider(db, r.rider_id)))
    return out


@router.post("/{refund_id}/cancel")
def cancel_refund(
    refund_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(auth.get_current_user),
):
    r = (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.id == refund_id)
        .with_for_update()
        .first()
    )
    if not r or r.user_id != user.id:
        raise HTTPException(404, "Refund request not found")
    if r.status != "Requested":
        raise HTTPException(
            400, "This request has already been handled, so it can't be cancelled."
        )
    r.status = "Cancelled"
    db.commit()
    return _out(r, _get_order(db, r.order_id), None)


# ───────────── admin ─────────────
@router.get("/completed")
def completed_refunds(
    db: Session = Depends(get_db), admin: models.User = Depends(auth.get_current_admin)
):
    """Light list (no photos) of completed refunds: the Dashboard and Analytics subtract these from sales."""
    out = []
    for r in (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.status == "Completed")
        .all()
    ):
        o = _get_order(db, r.order_id)
        out.append(
            {
                "id": r.id,
                "order_id": r.order_id,
                "order_number": o.order_number if o else None,
                "completed_at": _iso(r.completed_at),
                "amount": r.amount,
                "items": r.items,
                "reason": r.reason,
                "stock_action": r.stock_action,
            }
        )
    return out


@router.get("/stock-log")
def stock_log(
    db: Session = Depends(get_db), admin: models.User = Depends(auth.get_current_admin)
):
    """Units put back in stock and units written off as damaged, for the Inventory page."""
    rows = db.query(models.StockAdjustment).all()
    rows.sort(key=lambda a: -(a.id or 0))
    cutoff = datetime.utcnow() - timedelta(days=30)
    pending = set(
        stock.execute(
            db.connection(),
            "SELECT refund_id,product_id FROM gv_holds WHERE refund_id IS NOT NULL AND resolved_at IS NULL",
        ).all()
    )

    def label(a):
        return "inspection" if (a.refund_id, a.product_id) in pending else a.kind

    def units(kind, recent=False):
        return sum(
            a.qty
            for a in rows
            if label(a) == kind
            and (not recent or (a.created_at and a.created_at >= cutoff))
        )

    return {
        "totals": {
            "restocked_30d": units("restock", True),
            "damaged_30d": units("damaged", True),
            "restocked_all": units("restock"),
            "damaged_all": units("damaged"),
        },
        "adjustments": [
            {
                "id": a.id,
                "product_id": a.product_id,
                "product_name": a.product_name,
                "qty": a.qty,
                "kind": label(a),
                "order_number": a.order_number,
                "reason_label": REASONS.get(a.reason, a.reason or ""),
                "created_at": _iso(a.created_at),
            }
            for a in rows[:100]
        ],
    }


@router.post("/{refund_id}/stock")
def set_refund_stock(
    refund_id: int,
    payload: StockActionIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(auth.get_current_admin),
):
    r = (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.id == refund_id)
        .with_for_update()
        .first()
    )
    if not r:
        raise HTTPException(404, "Refund request not found")
    if r.status != "Completed":
        raise HTTPException(
            400,
            "Stock can be updated once the item has been collected (refund completed).",
        )
    order = _get_order(db, r.order_id)
    apply_stock_action(db, r, payload.action, order.order_number if order else None)
    db.commit()
    return _out(r, order, _get_rider(db, r.rider_id), admin=True)


@router.get("/pending")
def pending_refunds(
    db: Session = Depends(get_db), admin: models.User = Depends(auth.get_current_admin)
):
    waiting = [
        r
        for r in db.query(models.RefundRequest)
        .filter(models.RefundRequest.status == "Requested")
        .all()
    ]
    items = []
    for r in waiting:
        o = _get_order(db, r.order_id)
        items.append({"id": r.id, "order_number": o.order_number if o else None})
    return {"pending": len(waiting), "items": items}


@router.get("")
def list_refunds(
    db: Session = Depends(get_db), admin: models.User = Depends(auth.get_current_admin)
):
    now = datetime.utcnow()
    rows = db.query(models.RefundRequest).all()
    rows.sort(
        key=lambda r: (r.status != "Requested", -(r.id or 0))
    )  # waiting ones first, newest first
    return {
        "refunds": [
            _out(r, _get_order(db, r.order_id), _get_rider(db, r.rider_id), admin=True)
            for r in rows
        ],
        "riders": [
            {"id": x.id, "name": x.name, "phone": x.phone, "live": _is_fresh(x, now)}
            for x in db.query(models.Rider).all()
        ],
        "window_days": window_days(),
    }


@router.post("/{refund_id}/decide")
def decide_refund(
    refund_id: int,
    payload: RefundDecision,
    db: Session = Depends(get_db),
    admin: models.User = Depends(auth.get_current_admin),
):
    r = (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.id == refund_id)
        .with_for_update()
        .first()
    )
    if not r:
        raise HTTPException(404, "Refund request not found")
    if r.status != "Requested":
        raise HTTPException(400, "This request was already decided.")
    order = _get_order(db, r.order_id)
    note = (payload.note or "").strip()
    if not payload.approve:
        if len(note) < 3:
            raise HTTPException(
                400, "Please tell the customer why the refund was not approved."
            )
        r.status, r.admin_note, r.decided_at = "Rejected", note, datetime.utcnow()
        _tell_customer(
            db,
            order,
            "Refund not approved",
            f"Your refund request for order {order.order_number} was not approved. Reason: {note}",
        )
    else:
        rider = None
        if payload.rider_id is not None:
            rider = _get_rider(db, payload.rider_id)
            if not rider:
                raise HTTPException(404, "Rider not found")
        r.status, r.admin_note, r.decided_at = "Approved", note, datetime.utcnow()
        r.rider_id = rider.id if rider else None
        visit = (
            (
                f"Rider {rider.name} will visit you to collect the item"
                + (f" (call {rider.phone})" if rider.phone else "")
                + (
                    f" and hand over your refund of {_peso(r.amount)}."
                    if order.payment_method == "cod"
                    else ". Your refund will be sent to your payment method."
                )
            )
            if rider
            else "A rider will be assigned shortly to collect the item."
        )
        _tell_customer(
            db,
            order,
            "Refund approved",
            f"Good news! Your refund request for order {order.order_number} was approved. {visit}",
        )
        if rider:
            _tell_rider(db, rider, r, order)
    db.commit()
    return _out(r, order, _get_rider(db, r.rider_id), admin=True)


@router.post("/{refund_id}/assign")
def assign_refund_rider(
    refund_id: int,
    payload: RefundAssign,
    db: Session = Depends(get_db),
    admin: models.User = Depends(auth.get_current_admin),
):
    r = (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.id == refund_id)
        .with_for_update()
        .first()
    )
    if not r:
        raise HTTPException(404, "Refund request not found")
    if r.status != "Approved":
        raise HTTPException(400, "Only an approved refund can be given to a rider.")
    rider = _get_rider(db, payload.rider_id)
    if not rider:
        raise HTTPException(404, "Rider not found")
    order = _get_order(db, r.order_id)
    changed = r.rider_id != rider.id
    r.rider_id = rider.id
    if changed:
        _tell_customer(
            db,
            order,
            "Rider coming for your refund",
            f"Rider {rider.name}{' (' + rider.phone + ')' if rider.phone else ''} will visit you to collect the item for order {order.order_number}.",
        )
        _tell_rider(db, rider, r, order)
    db.commit()
    return _out(r, order, rider, admin=True)


# ───────────── rider ─────────────
@router.post("/rider-list")
def rider_refunds(payload: RiderToken, db: Session = Depends(get_db)):
    rider = _rider_by_token(db, payload.token)
    out = []
    for r in (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.status == "Approved")
        .all()
    ):
        if r.rider_id != rider.id:
            continue
        o = _get_order(db, r.order_id)
        out.append(
            {
                "id": r.id,
                "order_number": o.order_number,
                "customer": o.shipping_name or (o.user.name if o.user else ""),
                "address": o.shipping_address,
                "lat": o.dest_lat,
                "lng": o.dest_lng,
                "phone": _customer_phone(o),
                "reason_label": REASONS.get(r.reason, r.reason),
                "comment": r.comment or "",
                "items": r.items,
                "amount": r.amount,
                "cash": o.payment_method == "cod",
                "note": r.admin_note or "",
            }
        )
    return {"refunds": out}


@router.post("/rider-complete")
def rider_complete_refund(payload: RiderRefundDone, db: Session = Depends(get_db)):
    rider = _rider_by_token(db, payload.token)
    r = (
        db.query(models.RefundRequest)
        .filter(models.RefundRequest.id == payload.refund_id)
        .with_for_update()
        .first()
    )
    if not r or r.rider_id != rider.id:
        raise HTTPException(404, "That refund is not on your list.")
    if r.status != "Approved":
        raise HTTPException(400, "This refund is not waiting for pickup.")
    order = _get_order(db, r.order_id)
    r.status, r.completed_at = "Completed", datetime.utcnow()
    done = (
        f"Your refund of {_peso(r.amount)} for order {order.order_number} is complete. Thank you for your patience."
        if order.payment_method == "cod"
        else f"The item for order {order.order_number} was collected. The shop will send your refund of {_peso(r.amount)} to your payment method."
    )
    _tell_customer(db, order, "Refund completed", done)
    action = AUTO_STOCK_ACTION.get(r.reason)
    if action:
        apply_stock_action(db, r, action, order.order_number)
    _tell_admins(
        db,
        "Refund completed",
        f"Rider {rider.name} finished the refund pickup for {order.order_number} ({_peso(r.amount)}). "
        f"Stock: {STOCK_NOTES.get(action)}.",
    )
    db.commit()
    return {"ok": True, "order_number": order.order_number}
