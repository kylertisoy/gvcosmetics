import os

from dotenv import load_dotenv
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware

from sqlalchemy import inspect, text

from .database import Base, engine
from .routers import (
    auth,
    products,
    orders,
    addresses,
    wishlist,
    notifications,
    customers,
    analytics,
    payments,
    admin_email,
    password_reset,
    inventory_alerts,
    delivery,
    bestsellers,
    refunds,
    signup_verification,
    google_login,
    historical_analytics,
)

from .routers import customer_insights, panel_reports
from . import auth as sessions, stock

load_dotenv()

# The inventory migration must run before accepting writes.
with engine.connect() as connection:
    if (
        engine.dialect.name != "postgresql"
        or not connection.scalar(text("SELECT to_regclass('public.gv_migrations')"))
        or not connection.scalar(
            text("SELECT count(*) FROM gv_migrations WHERE version='gv_panel_2'")
        )
    ):
        raise RuntimeError(
            "Run backend/upgrade.sql on the intended PostgreSQL database first."
        )
stock.install()
Base.metadata.create_all(bind=engine)


# Columns added after a table was first created. create_all() only creates NEW
# tables - it never adds columns to a table that already exists - so these are
# added here (safe to run on every start; works on SQLite, PostgreSQL and MySQL).
_NEW_COLUMNS = {
    "products": [
        ("manufacture_date", "DATE"),
        ("expiry_date", "DATE"),
        ("sale_price", "FLOAT"),
    ],
    "riders": [("phone", "VARCHAR(30)"), ("email", "VARCHAR(120)")],
    "refund_requests": [("stock_action", "VARCHAR(20)")],
    "orders": [
        ("packed_at", "TIMESTAMP"),
        ("rider_id", "INTEGER"),
        ("dest_lat", "FLOAT"),
        ("dest_lng", "FLOAT"),
        ("is_rush", "BOOLEAN DEFAULT FALSE"),
        ("delivered_at", "TIMESTAMP"),
        ("shipping_phone", "VARCHAR(30)"),
    ],
    "addresses": [("barangay", "VARCHAR(255)")],
    "users": [
        ("reset_code_hash", "VARCHAR(255)"),
        ("reset_code_expires", "TIMESTAMP"),
        ("reset_attempts", "INTEGER DEFAULT 0"),
    ],
}


def _add_missing_columns():
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, columns in _NEW_COLUMNS.items():
            existing = {c["name"] for c in inspector.get_columns(table)}
            for col, col_type in columns:
                if col not in existing:
                    conn.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                    )


_add_missing_columns()

app = FastAPI(title="GV Cosmetics API", version="1.0.0")

origins = os.getenv("CORS_ORIGINS", "*")
allow_origins = ["*"] if origins == "*" else [o.strip() for o in origins.split(",")]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, dependencies=[Depends(sessions.guard)])
app.include_router(products.router)
app.include_router(orders.router)
app.include_router(addresses.router)
app.include_router(wishlist.router)
app.include_router(notifications.router)
app.include_router(customers.router)
app.include_router(analytics.router)
app.include_router(payments.router)
app.include_router(admin_email.router)
app.include_router(password_reset.router, dependencies=[Depends(sessions.guard)])
app.include_router(inventory_alerts.router)
app.include_router(delivery.router)
app.include_router(bestsellers.router)
app.include_router(panel_reports.legacy)
app.include_router(panel_reports.router)
app.include_router(sessions.router)
app.include_router(refunds.router)
app.include_router(signup_verification.router, dependencies=[Depends(sessions.guard)])
app.include_router(google_login.router)
app.include_router(historical_analytics.router)
app.include_router(customer_insights.router)

# Expiry alerts run by themselves: a check shortly after startup, then every few hours
inventory_alerts.start_scheduler()


@app.get("/")
def root():
    return {"status": "ok", "service": "GV Cosmetics API"}


@app.get("/health")
def health():
    return {"status": "healthy"}
