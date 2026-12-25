"""Batch allocation in the same transaction as the existing order and refund writers."""

from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy import event, inspect, text
from sqlalchemy.orm import Session
from . import models as m


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def fail(message):
    raise HTTPException(409, message)


def execute(conn, stmt, **kw):
    return conn.execute(text(stmt), kw)


def batches(conn, pid):
    return (
        execute(
            conn,
            """SELECT * FROM gv_batches WHERE product_id=:p AND quantity>0
        ORDER BY expiry NULLS LAST,id FOR UPDATE""",
            p=pid,
        )
        .mappings()
        .all()
    )


def reconcile(conn, p):
    rows = batches(conn, p.id)
    if sum(r.quantity for r in rows) != (p.stock or 0):
        fail("Stock differs from the batch count. Reconcile before continuing.")
    # Keep the legacy product expiry conservative. An expired lot must be removed before checkout.
    p.expiry_date = rows[0].expiry if rows else None
    p.manufacture_date = rows[0].made if rows else None


def record(
    conn, p, bid, delta, kind, actor, ref, reason, supplier=None, refund_id=None
):
    before = p.stock or 0
    if delta:
        row = execute(
            conn,
            """UPDATE gv_batches SET quantity=quantity+:n WHERE id=:b AND product_id=:p
                         AND quantity+:n>=0 RETURNING id""",
            b=bid,
            p=p.id,
            n=delta,
        ).first()
        if not row:
            fail("Insufficient quantity in this batch. Refresh and check the balance.")
    p.stock = before + delta
    execute(
        conn,
        """INSERT INTO gv_movements(product_id,product_name,batch_id,kind,before_qty,delta,after_qty,
               actor_id,reference,reason,supplier,refund_id)
               VALUES(:p,:name,:bid,:kind,:before,:delta,:after,:actor,:ref,:reason,:supplier,:refund)""",
        p=p.id,
        name=p.name,
        bid=bid,
        kind=kind,
        before=before,
        delta=delta,
        after=p.stock,
        actor=actor,
        ref=ref,
        reason=reason,
        supplier=supplier,
        refund=refund_id,
    )


def new_lot(conn, p, lot, made, expiry, supplier=None, reference=None):
    return execute(
        conn,
        """INSERT INTO gv_batches(product_id,lot,made,expiry,quantity,supplier,reference)
        VALUES(:p,:lot,:m,:e,0,:s,:r) RETURNING id""",
        p=p.id,
        lot=lot,
        m=made,
        e=expiry,
        s=supplier,
        r=reference,
    ).scalar_one()


def reserve(conn, p, n, ref, actor):
    for row in batches(conn, p.id):
        if row.expiry and row.expiry < today():
            continue
        take = min(n, row.quantity)
        record(conn, p, row.id, -take, "checkout", actor, ref, "Allocated at checkout")
        n -= take
        if not n:
            return
    fail("Not enough unexpired stock for " + p.name + ".")


def restore(conn, p, n, ref, actor, kind, refund=None):
    # Original checkouts have one or more lot allocation rows. Preserve their dates.
    rows = (
        execute(
            conn,
            """SELECT batch_id, -sum(delta) AS available FROM gv_movements
     WHERE product_id=:p AND reference=:ref AND kind IN ('checkout','cancellation','return_restock','return_reversal')
     GROUP BY batch_id HAVING sum(delta)<0 ORDER BY min(id)""",
            p=p.id,
            ref=ref,
        )
        .mappings()
        .all()
    )
    for row in rows:
        take = min(n, row.available)
        record(
            conn,
            p,
            row.batch_id,
            take,
            kind,
            actor,
            ref,
            "Restored to original batch",
            refund_id=refund,
        )
        n -= take
        if not n:
            return
    # Do not invent the expiry or sell an unverified legacy return.
    fail(
        "Original batch unavailable for this older order. Verify the lot and use the legacy return form."
    )


def reverse(conn, p, n, ref, actor, refund):
    rows = (
        execute(
            conn,
            """SELECT batch_id,sum(delta) AS qty FROM gv_movements WHERE product_id=:p
        AND refund_id=:r AND kind IN ('return_restock','return_reversal')
        GROUP BY batch_id HAVING sum(delta)>0 ORDER BY batch_id""",
            p=p.id,
            r=refund,
        )
        .mappings()
        .all()
    )
    for row in rows:
        take = min(n, row.qty)
        record(
            conn,
            p,
            row.batch_id,
            -take,
            "return_reversal",
            actor,
            ref,
            "Restock decision reversed",
            refund_id=refund,
        )
        n -= take
        if not n:
            return
    fail(
        "This older restock has no verified batch allocation. Reconcile it before changing the decision."
    )


def set_local(conn, key, value):
    execute(conn, "SELECT set_config(:k,:v,true)", k="gv." + key, v=str(value or ""))


def capture(db, flush_context, instances):
    changed = [
        o
        for o in db.dirty
        if isinstance(o, m.Order) and inspect(o).attrs.status.history.has_changes()
    ]
    cancelled = []
    for order in sorted(changed, key=lambda o: o.id):
        previous = execute(
            db.connection(),
            "SELECT status::text FROM orders WHERE id=:i FOR UPDATE",
            i=order.id,
        ).scalar_one()
        if previous == "Cancelled":
            fail("This order is already cancelled. Refresh the order list.")
        if order.status != m.OrderStatus.Cancelled:
            continue
        if previous in {"Shipped", "Delivered"}:
            fail("Use the return workflow for an order that has already shipped.")
        cancelled.append(order)
        amounts = {}
        for item in order.items:
            if item.product_id is not None:
                amounts[item.product_id] = (
                    amounts.get(item.product_id, 0) + item.quantity
                )
        for pid, qty in sorted(amounts.items()):
            product = db.get(m.Product, pid)
            # The customer cancel route already restores stock. A status-only admin
            # cancellation also needs to release the reservation, exactly once.
            if product and not inspect(product).attrs.stock.history.has_changes():
                product.stock = (product.stock or 0) + qty
    if len(cancelled) > 1:
        fail("Cancel one order at a time to preserve its batch allocations.")
    products = sorted(
        [p for p in db.dirty if isinstance(p, m.Product)], key=lambda p: p.id
    )
    actor = db.info.get("gv_actor")
    if not products and not any(
        isinstance(p, m.Product) for p in list(db.new) + list(db.deleted)
    ):
        return
    conn = db.connection()
    set_local(conn, "actor", actor)
    for p in db.new:
        if isinstance(p, m.Product) and p.stock:
            if p.stock < 0 or not p.expiry_date or p.expiry_date < today():
                fail(
                    "Opening stock requires a valid expiry date and a positive quantity."
                )
            if p.manufacture_date and (
                p.manufacture_date > today() or p.manufacture_date >= p.expiry_date
            ):
                fail("Check the manufacturing date for this batch.")
    for p in db.deleted:
        if isinstance(p, m.Product) and p.stock:
            fail("Write off or release all stock before deleting this product.")
    orders = [o for o in db.new if isinstance(o, m.Order)]
    for p in products:
        history = inspect(p).attrs
        if p.id in db.info.get("gv_handled", set()):
            reconcile(conn, p)
            continue
        if history.stock.history.has_changes():
            original = history.stock.history.deleted
            locked = execute(
                conn, "SELECT stock FROM products WHERE id=:p FOR UPDATE", p=p.id
            ).first()
            if not locked or not original or locked.stock != original[0]:
                fail("Stock changed since this operation began. Refresh and retry.")
            delta = (p.stock or 0) - (locked.stock or 0)
            p.stock = locked.stock or 0
            if len(orders) == 1 and delta < 0:
                order = orders[0]
                if (
                    sum(i.quantity for i in order.items if i.product_id == p.id)
                    != -delta
                ):
                    fail("Order quantity mismatch.")
                reserve(conn, p, -delta, order.order_number, actor or order.user_id)
            elif len(cancelled) == 1 and delta > 0:
                order = cancelled[0]
                if (
                    sum(i.quantity for i in order.items if i.product_id == p.id)
                    != delta
                ):
                    fail("Cancellation quantity mismatch.")
                if execute(
                    conn,
                    "SELECT 1 FROM gv_movements WHERE product_id=:p AND reference=:r AND kind='checkout'",
                    p=p.id,
                    r=order.order_number,
                ).first():
                    restore(conn, p, delta, order.order_number, actor, "cancellation")
                else:
                    # A pre-migration reservation has no batch allocation. Hold for inspection.
                    hold(conn, p, delta, order.order_number, actor, None)
            else:
                fail(
                    "Use Inventory & Sales → Record movement to change a stock balance."
                )
            reconcile(conn, p)
        elif (
            history.expiry_date.history.has_changes()
            or history.manufacture_date.history.has_changes()
        ):
            fail("Correct dates on the individual batch in Inventory & Sales.")
    db.info.pop("gv_handled", None)


def hold(conn, p, n, ref, actor, refund):
    execute(
        conn,
        """INSERT INTO gv_holds(product_id,quantity,reference,refund_id,actor_id)
        VALUES(:p,:n,:ref,:refund,:actor)""",
        p=p.id,
        n=n,
        ref=ref,
        refund=refund,
        actor=actor,
    )
    record(
        conn,
        p,
        None,
        0,
        "awaiting_inspection",
        actor,
        ref,
        f"{n} units awaiting batch verification",
        refund_id=refund,
    )


def clear_flags(session, txn):
    if txn.parent is None:
        session.info.pop("gv_handled", None)


def install():
    if not event.contains(Session, "after_transaction_end", clear_flags):
        event.listen(Session, "after_transaction_end", clear_flags)
    if not event.contains(Session, "before_flush", capture):
        event.listen(Session, "before_flush", capture)
