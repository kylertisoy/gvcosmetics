from sqlalchemy import func
import enum
import json
from datetime import datetime

from sqlalchemy import (
    Column, Integer, String, Float, Boolean, DateTime, Date, ForeignKey, Text, Enum, UniqueConstraint
)
from sqlalchemy.orm import relationship

from .database import Base


class Role(str, enum.Enum):
    customer = "customer"
    admin = "admin"


class OrderStatus(str, enum.Enum):
    Pending = "Pending"
    Processing = "Processing"
    Shipped = "Shipped"
    Delivered = "Delivered"
    Cancelled = "Cancelled"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    name = Column(String, nullable=False)
    initials = Column(String, nullable=True)
    role = Column(Enum(Role), default=Role.customer, nullable=False)
    approval_status = Column(String, default="pending", nullable=False)  # 'pending' | 'approved' | 'rejected' — only enforced for customers, see auth.login()
    email_verified = Column(Boolean, default=False, nullable=False)  # only enforced for customers, see auth.login()
    verification_code = Column(String, nullable=True)
    verification_code_expires = Column(DateTime, nullable=True)
    reset_code_hash = Column(String, nullable=True)        # forgot-password: hash of the emailed 6-digit code
    reset_code_expires = Column(DateTime, nullable=True)
    reset_attempts = Column(Integer, default=0)
    loyalty_points = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

    addresses = relationship("Address", back_populates="user", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="user")
    wishlist_items = relationship("WishlistItem", back_populates="user", cascade="all, delete-orphan")
    ratings = relationship("Rating", back_populates="user", cascade="all, delete-orphan")
    notifications = relationship("Notification", back_populates="user", cascade="all, delete-orphan")


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    category = Column(String, nullable=False, index=True)
    price = Column(Float, nullable=False)
    stock = Column(Integer, default=0)
    emoji = Column(String, default="💄")
    description = Column(Text, default="")
    badge = Column(String, default="")  # 'hot', 'new', or ''
    image_url = Column(Text, nullable=True)  # data URL (base64 JPEG) or hosted image URL
    manufacture_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=True)
    sale_price = Column(Float, nullable=True)   # on sale when 0 < sale_price < price (set from the admin Products page)
    created_at = Column(DateTime, default=datetime.utcnow)

    order_items = relationship("OrderItem", back_populates="product")
    wishlist_items = relationship("WishlistItem", back_populates="product", cascade="all, delete-orphan")
    ratings = relationship("Rating", back_populates="product", cascade="all, delete-orphan")


class Address(Base):
    __tablename__ = "addresses"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    phone = Column(String, nullable=False)
    street = Column(String, nullable=False)
    barangay = Column(String, nullable=True)   # added later - older rows are NULL
    city = Column(String, nullable=False)
    province = Column(String, nullable=False)
    zip = Column(String, nullable=False)
    label = Column(String, default="Home")
    is_default = Column(Boolean, default=False)

    user = relationship("User", back_populates="addresses")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    order_number = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    total = Column(Float, nullable=False)
    status = Column(Enum(OrderStatus), default=OrderStatus.Pending, nullable=False)
    shipping_name = Column(String, nullable=True)
    shipping_address = Column(String, nullable=True)
    tracking_number = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # --- Payment (PayMongo) ---
    payment_method = Column(String, default="cod", nullable=False)       # 'cod' | 'gcash' | 'card' | 'maya'
    payment_status = Column(String, default="unpaid", nullable=False)    # 'unpaid' | 'pending' | 'paid' | 'failed'
    paymongo_session_id = Column(String, nullable=True, index=True)

    # Set only when a customer cancels their own still-Pending order (see
    # routers/orders.py cancel_order); explains why, for the admin's benefit.
    cancel_reason = Column(String, nullable=True)

    # Set by staff on the Packing screen when the items are packed and the order is ready
    # for delivery (the order itself stays in Processing until the admin sets "For Delivery").
    packed_at = Column(DateTime, nullable=True)

    # Delivery tracking (see routers/delivery.py)
    rider_id = Column(Integer, nullable=True, index=True)   # plain number, no foreign key
    dest_lat = Column(Float, nullable=True)                 # delivery address as a map point
    dest_lng = Column(Float, nullable=True)
    is_rush = Column(Boolean, default=False)
    delivered_at = Column(DateTime, nullable=True)
    shipping_phone = Column(String, nullable=True)         # customer's mobile number, shown to the rider

    user = relationship("User", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    review = relationship("OrderReview", back_populates="order", uselist=False, cascade="all, delete-orphan")

    @property
    def customer_name(self):
        return self.user.name if self.user else None


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=True)
    product_name = Column(String, nullable=False)  # snapshot at time of order
    unit_price = Column(Float, nullable=False)      # snapshot at time of order
    quantity = Column(Integer, nullable=False)

    order = relationship("Order", back_populates="items")
    product = relationship("Product", back_populates="order_items")


class WishlistItem(Base):
    __tablename__ = "wishlist_items"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)

    user = relationship("User", back_populates="wishlist_items")
    product = relationship("Product", back_populates="wishlist_items")


class Rating(Base):
    __tablename__ = "ratings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    stars = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="ratings")
    product = relationship("Product", back_populates="ratings")


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String, nullable=False)
    message = Column(String, nullable=False)
    type = Column(String, default="info")  # processing, shipped, delivered, info
    read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="notifications")


class OrderReview(Base):
    """One customer review per order: stars + comment + up to 3 photos.
    Photos are stored as a JSON list of base64 data URLs (same approach as
    Product.image_url). New table, so Base.metadata.create_all() creates it
    automatically on next startup - no migration needed."""
    __tablename__ = "order_reviews"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    stars = Column(Integer, nullable=False)
    comment = Column(Text, default="")
    images_json = Column(Text, default="[]")
    created_at = Column(DateTime, default=datetime.utcnow)

    order = relationship("Order", back_populates="review")
    user = relationship("User")

    @property
    def images(self):
        try:
            return json.loads(self.images_json or "[]")
        except ValueError:
            return []

    @property
    def customer_name(self):
        return self.user.name if self.user else None


class AppSetting(Base):
    """Small key/value settings store (for example the expiry-alert recipient emails)."""
    __tablename__ = "app_settings"

    key = Column(String, primary_key=True)
    value = Column(Text, nullable=True)


class ExpiryAlertLog(Base):
    """Which expiry alerts have already been emailed, so the same product isn't reported
    twice for the same state and expiry date. product_id is a plain number (no foreign
    key) so deleting a product is never blocked by its alert history."""
    __tablename__ = "expiry_alert_log"
    __table_args__ = (UniqueConstraint("product_id", "state", "expiry_date", name="uq_expiry_alert"),)

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, nullable=False, index=True)
    state = Column(String, nullable=False)          # 'near' | 'expired'
    expiry_date = Column(Date, nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow)


class Rider(Base):
    """A delivery rider. They have no login: the secret token in their personal link
    (frontend/rider.html?t=TOKEN) identifies them when their phone sends its location."""
    __tablename__ = "riders"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    token = Column(String, unique=True, nullable=False, index=True)
    phone = Column(String, nullable=True)             # shown to customers whose order this rider is carrying
    email = Column(String, nullable=True)             # the rider's page link is emailed here when they get a delivery
    lat = Column(Float, nullable=True)
    lng = Column(Float, nullable=True)
    updated_at = Column(DateTime, nullable=True)       # when the last position arrived (UTC)
    created_at = Column(DateTime, default=datetime.utcnow)


class RefundRequest(Base):
    """A customer's request for a refund because the item they received was wrong or damaged.
    Flow: Requested -> Approved (a rider is sent to collect the item and hand over the refund)
    -> Completed, or Rejected / Cancelled. Photos and the chosen items are stored as JSON text.
    order_id / user_id / rider_id are plain numbers (no foreign keys) so history is never blocked."""
    __tablename__ = "refund_requests"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, nullable=False, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    reason = Column(String, nullable=False)              # 'wrong_item' | 'damaged' | 'other'
    comment = Column(Text, default="")
    items_json = Column(Text, default="[]")              # [{item_id, product_id, name, qty, unit_price}]
    amount = Column(Float, nullable=False, default=0.0)
    images_json = Column(Text, default="[]")
    status = Column(String, nullable=False, default="Requested", index=True)
    admin_note = Column(Text, default="")
    rider_id = Column(Integer, nullable=True)            # the rider sent to collect the item
    created_at = Column(DateTime, default=datetime.utcnow)
    decided_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    stock_action = Column(String, nullable=True)         # what happened to the returned items: 'restocked' | 'written_off'

    @property
    def items(self):
        try:
            return json.loads(self.items_json or "[]")
        except ValueError:
            return []

    @property
    def images(self):
        try:
            return json.loads(self.images_json or "[]")
        except ValueError:
            return []


class SignupRequest(Base):
    """A sign-up waiting for its emailed code. The account is only created once the customer types
    the right code, so a typo'd or someone else's email address can never occupy an account.
    Only a hash of the password and of the code are stored."""
    __tablename__ = "signup_requests"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, nullable=False, index=True)
    name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    code_hash = Column(String, nullable=False)
    code_expires = Column(DateTime, nullable=False)
    attempts = Column(Integer, default=0)
    last_sent = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class StockAdjustment(Base):
    """What happened to the stock of items that came back with a refund: put back on the shelf
    ('restock') or thrown away as damaged ('damaged'). Kept as a record, so the Inventory page can
    show how many units were lost. product_id is a plain number so deleting a product never fails."""
    __tablename__ = "stock_adjustments"

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, nullable=True, index=True)
    product_name = Column(String, nullable=False)
    qty = Column(Integer, nullable=False)
    kind = Column(String, nullable=False)                # 'restock' | 'damaged'
    refund_id = Column(Integer, nullable=True, index=True)
    order_number = Column(String, nullable=True)
    reason = Column(String, nullable=True)               # the refund reason: 'wrong_item' | 'damaged' | 'other'
    created_at = Column(DateTime, default=datetime.utcnow)


class Delivery(Base):
    """Read through the ORM. PostgreSQL projects changes from Order into this table."""
    __tablename__ = "deliveries"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), unique=True, nullable=False)
    rider_id = Column(Integer, ForeignKey("riders.id", ondelete="SET NULL"))
    shipping_name = Column(Text)
    shipping_address = Column(Text)
    shipping_phone = Column(Text)
    tracking_number = Column(Text)
    dest_lat = Column(Float)
    dest_lng = Column(Float)
    is_rush = Column(Boolean, nullable=False)
    status = Column(Text, nullable=False)
    delivered_at = Column(DateTime)
    gv_synced_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    order = relationship("Order", viewonly=True)
    rider = relationship("Rider", viewonly=True)
