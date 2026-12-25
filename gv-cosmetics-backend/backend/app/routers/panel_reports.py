"""Admin reports and inventory operations. All money is Philippine pesos."""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, load_only
from .. import auth, models as m, stock
from ..database import get_db

router = APIRouter(
    prefix="/panel-reports",
    tags=["Inventory and sales"],
    dependencies=[Depends(auth.get_current_admin)],
)
legacy = APIRouter(
    tags=["Customer reports"], dependencies=[Depends(auth.get_current_admin)]
)


def money(x):
    return Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def segment(n):
    if n >= 5:
        return "Loyal"
    if n >= 2:
        return "Occasional"
    return "New" if n else "No Purchase Yet"


def eligible(db):
    return db.query(m.Order).filter(
        m.Order.status == m.OrderStatus.Delivered, m.Order.payment_status == "paid"
    )


def purchases(db, query):
    orders = (
        query.options(selectinload(m.Order.items)).order_by(m.Order.id.desc()).all()
    )
    refunds = defaultdict(list)
    if orders:
        rows = (
            db.query(m.RefundRequest)
            .options(
                load_only(
                    m.RefundRequest.amount,
                    m.RefundRequest.items_json,
                    m.RefundRequest.order_id,
                )
            )
            .filter(
                m.RefundRequest.order_id.in_(query.with_entities(m.Order.id).statement),
                m.RefundRequest.status == "Completed",
            )
        )
        for r in rows:
            refunds[r.order_id].append(r)
    for order in orders:
        ret = Counter()
        for r in refunds[order.id]:
            for item in r.items:
                if (
                    isinstance(item, dict)
                    and type(item.get("item_id")) == int
                    and type(item.get("qty")) == int
                ):
                    ret[item["item_id"]] += max(item["qty"], 0)
        yield order, sum((money(r.amount) for r in refunds[order.id]), Decimal(0)), ret


@router.get("/segments")
@legacy.get("/customer-analysis")
def segments(db: Session = Depends(get_db)):
    stats = defaultdict(lambda: dict(orders=0, items=0, total=Decimal(0)))
    for o, refund, returned in purchases(db, eligible(db)):
        s = stats[o.user_id]
        s["orders"] += 1
        s["items"] += sum(max(0, i.quantity - returned[i.id]) for i in o.items)
        s["total"] += max(Decimal(0), money(o.total) - refund)
    rows = []
    for u in (
        db.query(m.User.id, m.User.email, m.User.name)
        .filter(m.User.role == m.Role.customer)
        .order_by(m.User.id)
    ):
        s = stats[u.id]
        rows.append(
            dict(id=u.id, name=u.name, email=u.email, seg=segment(s["orders"]), **s)
        )
    return dict(
        customers=rows,
        rules=dict(
            loyal_min_orders=5, occasional_min_orders=2, new_orders=1, no_purchase=0
        ),
    )


@router.get("/sales")
def sales(start: date, end: date, db: Session = Depends(get_db)):
    if end < start or (end - start).days > 365 or start.year < 1900 or end.year > 9998:
        raise HTTPException(400, "Choose a valid range of at most 366 days.")
    ph = timedelta(hours=8)
    a = datetime.combine(start, time.min) - ph
    b = datetime.combine(end + timedelta(days=1), time.min) - ph
    products = {}
    rows = []
    total = refunds = Decimal(0)
    buyers = Counter()
    for o, refund, returned in purchases(
        db, eligible(db).filter(m.Order.created_at >= a, m.Order.created_at < b)
    ):
        gross = Decimal(0)
        for i in o.items:
            key = (
                ("id", i.product_id)
                if i.product_id is not None
                else ("name", i.product_name)
            )
            p = products.setdefault(
                key,
                dict(
                    product_id=i.product_id,
                    product=i.product_name,
                    gross_units=0,
                    net_units=0,
                    gross_sales=Decimal(0),
                ),
            )
            amount = money(i.unit_price) * i.quantity
            p["gross_sales"] += amount
            p["gross_units"] += i.quantity
            p["net_units"] += max(0, i.quantity - returned[i.id])
            gross += amount
        rows.append(
            dict(
                order_number=o.order_number,
                placed=(o.created_at + ph).date(),
                gross_product_sales=gross,
                completed_refunds=refund,
                net_product_sales=gross - refund,
            )
        )
        total += gross
        refunds += refund
        buyers[o.user_id] += 1
    qry = (
        db.query(
            m.Product.id,
            m.Product.name,
            func.count(m.Rating.id),
            func.avg(m.Rating.stars),
        )
        .join(m.Rating, m.Rating.product_id == m.Product.id)
        .filter(
            m.Rating.created_at >= a,
            m.Rating.created_at < b,
            m.Rating.stars.between(1, 5),
        )
        .group_by(m.Product.id, m.Product.name)
    )
    ratings = [
        dict(
            product_id=pid,
            product=name,
            review_count=n,
            average_stars=round(float(avg), 2),
        )
        for pid, name, n, avg in qry
    ]
    return dict(
        sales=rows,
        gross=total,
        refunds=refunds,
        net=total - refunds,
        top_units=sorted(
            products.values(), key=lambda p: (-p["net_units"], p["product"])
        ),
        top_reviewed=sorted(
            ratings,
            key=lambda p: (-p["review_count"], -p["average_stars"], p["product"]),
        ),
        buyers=len(buyers),
        repeat_buyers=sum(n >= 2 for n in buyers.values()),
    )


class Movement(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )
    request_id: UUID
    product_id: int = Field(gt=0)
    kind: Literal[
        "supplier_receipt",
        "bad_stock",
        "price_adjustment",
        "date_correction",
        "verify_return",
        "count_adjustment",
    ]
    reference: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=250)
    supplier: str | None = Field(default=None, min_length=1, max_length=160)
    lot: str | None = Field(default=None, min_length=1, max_length=100)
    batch_id: int | None = Field(default=None, gt=0)
    hold_id: int | None = Field(default=None, gt=0)
    quantity: int | None = Field(default=None, ge=0, le=1000000)
    expected_qty: int | None = Field(default=None, ge=0)
    new_price: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    made: date | None = None
    expiry: date | None = None


def require(condition, msg):
    if not condition:
        raise HTTPException(400, msg)


def rows(db, sql, **params):
    return [dict(row) for row in db.execute(text(sql), params).mappings()]


@router.get("/inventory")
def inventory(
    before: int | None = Query(default=None, gt=0), db: Session = Depends(get_db)
):
    log = rows(
        db,
        """SELECT m.*,b.lot FROM gv_movements m LEFT JOIN gv_batches b ON b.id=m.batch_id
         WHERE m.id<:cursor ORDER BY m.id DESC LIMIT 101""",
        cursor=before or 2**63 - 1,
    )
    result = dict(
        ledger=log[:100], next_before=log[99]["id"] if len(log) > 100 else None
    )
    if before:
        return result
    result["products"] = rows(
        db, "SELECT id,name,stock,price FROM products ORDER BY name,id"
    )
    lots = rows(
        db,
        """SELECT b.*,p.name AS product FROM gv_batches b JOIN products p ON p.id=b.product_id
        WHERE b.quantity>0 ORDER BY b.expiry NULLS LAST,p.name,b.id""",
    )
    now = stock.today()
    for r in lots:
        e = r["expiry"]
        r["state"] = (
            "No date"
            if not e
            else "Expired"
            if e < now
            else "Near expiry"
            if e <= now + timedelta(days=30)
            else "Fresh"
        )
    result.update(
        batches=lots,
        holds=rows(
            db,
            """SELECT h.*,p.name AS product FROM gv_holds h JOIN products p
              ON p.id=h.product_id WHERE h.resolved_at IS NULL ORDER BY h.id""",
        ),
    )
    return result


@router.post("/inventory")
def movement(
    x: Movement, db: Session = Depends(get_db), admin=Depends(auth.get_current_admin)
):
    conn = db.connection()
    data = x.model_dump_json(exclude={"request_id"})
    key = str(x.request_id)
    inserted = stock.execute(
        conn,
        """INSERT INTO gv_commands VALUES(CAST(:key AS uuid),:actor,:payload,now())
        ON CONFLICT DO NOTHING RETURNING request_id""",
        key=key,
        actor=admin.id,
        payload=data,
    ).first()
    if not inserted:
        prior = stock.execute(
            conn,
            "SELECT actor_id,payload FROM gv_commands WHERE request_id=CAST(:k AS uuid)",
            k=key,
        ).first()
        if not prior or prior.actor_id != admin.id or prior.payload != data:
            stock.fail("Request ID already used for another movement.")
        return dict(ok=True, replayed=True)
    p = (
        db.query(m.Product)
        .filter(m.Product.id == x.product_id)
        .with_for_update()
        .first()
    )
    if not p:
        raise HTTPException(404, "Product no longer exists.")
    db.info.setdefault("gv_handled", set()).add(p.id)

    def log(bid, n, kind=None, ref=None, refund=None):
        stock.record(
            conn,
            p,
            bid,
            n,
            kind or x.kind,
            admin.id,
            ref or x.reference,
            x.reason,
            x.supplier,
            refund,
        )

    if x.kind in ["supplier_receipt", "date_correction", "verify_return"]:
        require(x.expiry, "Enter the expiry date.")
        require(
            not x.made or (x.made < x.expiry and x.made <= stock.today()),
            "Check the manufacturing and expiry dates.",
        )
        if x.kind != "date_correction":
            require(
                x.expiry >= stock.today(),
                "Expired units cannot be received as available stock.",
            )
    if x.kind in ["supplier_receipt", "verify_return"]:
        require(x.lot, "Enter a batch number.")
        if x.kind == "supplier_receipt":
            require(
                x.quantity and x.supplier,
                "A positive quantity and supplier are required.",
            )
        try:
            bid = stock.new_lot(
                conn, p, x.lot, x.made, x.expiry, x.supplier, x.reference
            )
        except IntegrityError:
            stock.fail(
                "That supplier, reference, product and batch were already received."
            )
        if x.kind == "supplier_receipt":
            log(bid, x.quantity)
        else:
            h = stock.execute(
                conn,
                """UPDATE gv_holds SET resolved_at=now(),resolution=:r
             WHERE id=:id AND product_id=:p AND resolved_at IS NULL RETURNING *""",
                id=x.hold_id,
                p=p.id,
                r=x.reference,
            ).first()
            if not h:
                stock.fail("No open inspection for this product.")
            log(
                bid,
                h.quantity,
                "return_restock" if h.refund_id else "cancellation",
                h.reference,
                h.refund_id,
            )
    elif x.kind == "price_adjustment":
        require(
            x.new_price and x.new_price != money(p.price),
            "Enter a different price above zero.",
        )
        require(
            not p.sale_price or x.new_price > money(p.sale_price),
            "Change the active sale price first.",
        )
        stock.set_local(conn, "ref", x.reference)
        stock.set_local(conn, "reason", x.reason)
        p.price = float(x.new_price)
    else:
        batch = next((b for b in stock.batches(conn, p.id) if b.id == x.batch_id), None)
        require(batch, "Select an available batch.")
        if x.kind == "bad_stock":
            require(
                x.quantity and x.quantity <= batch.quantity,
                "Enter a positive quantity within the available balance.",
            )
            log(batch.id, -x.quantity)
        elif x.kind == "count_adjustment":
            if x.expected_qty != batch.quantity:
                stock.fail(
                    "Batch count changed. Reload the form and recount before saving."
                )
            require(
                x.quantity is not None and x.quantity != batch.quantity,
                "Enter the new physical count for this batch.",
            )
            log(batch.id, x.quantity - batch.quantity)
        else:
            reason = f"{x.reason} | Mfg {batch.made} → {x.made}, expiry {batch.expiry} → {x.expiry}"
            stock.execute(
                conn,
                "UPDATE gv_batches SET made=:m,expiry=:e WHERE id=:id",
                m=x.made,
                e=x.expiry,
                id=batch.id,
            )
            stock.record(conn, p, batch.id, 0, x.kind, admin.id, x.reference, reason)
    stock.reconcile(conn, p)
    db.commit()
    return dict(ok=True, replayed=False)


@router.get("/fulfillment")
def fulfillment(db: Session = Depends(get_db)):
    return dict(
        releases=rows(
            db,
            """SELECT r.*,d.status,d.rider_id,d.tracking_number,d.delivered_at FROM gv_releases r
             LEFT JOIN orders o ON o.order_number=r.order_number LEFT JOIN deliveries d ON d.order_id=o.id
             ORDER BY r.released_at DESC NULLS LAST,r.item_id DESC""",
        ),
        returns=rows(
            db,
            """SELECT s.order_number,s.product_name,s.qty,CASE WHEN EXISTS (
              SELECT 1 FROM gv_holds h WHERE h.refund_id=s.refund_id AND h.product_id=s.product_id AND h.resolved_at IS NULL
             ) THEN 'Awaiting inspection' ELSE s.kind END AS kind,s.reason,s.created_at,s.refund_id
             FROM stock_adjustments s ORDER BY s.id DESC""",
        ),
        deliveries=rows(
            db,
            """SELECT d.id,o.order_number,d.status,d.rider_id,r.name AS rider,d.tracking_number,d.delivered_at
             FROM deliveries d JOIN orders o ON o.id=d.order_id LEFT JOIN riders r ON r.id=d.rider_id ORDER BY d.id DESC""",
        ),
    )
