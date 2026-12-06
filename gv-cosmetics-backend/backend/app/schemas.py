# ─────────── ADDRESSES ───────────
class AddressBase(BaseModel):
    name: str
    phone: str
    street: str
    barangay: Optional[str] = ""   # Optional so older addresses (NULL in the DB) still load
    city: str
    province: str
    zip: str
    label: str = "Home"
    is_default: bool = False


class AddressCreate(AddressBase):
    pass


class AddressOut(AddressBase):
    model_config = ConfigDict(from_attributes=True)
    id: int


# ─────────── ORDER REVIEWS ───────────
class ReviewCreate(BaseModel):
    stars: int
    comment: str = ""
    images: List[str] = []


class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    order_id: int
    stars: int
    comment: str = ""
    images: List[str] = []
    customer_name: Optional[str] = None
    created_at: datetime


# ─────────── ORDERS ───────────
class OrderItemIn(BaseModel):
    product_id: int
    quantity: int


class OrderCreate(BaseModel):
    items: List[OrderItemIn]
    shipping_name: str
    shipping_address: str
    shipping_phone: Optional[str] = None   # customer's mobile number, so the rider can call
    payment_method: str = "cod"  # 'cod' | 'gcash' | 'card' | 'maya'


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    product_id: Optional[int]
    product_name: str
    unit_price: float
    quantity: int


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    order_number: str
    total: float
    status: str
    shipping_name: Optional[str]
    shipping_address: Optional[str]
    tracking_number: Optional[str]
    customer_name: Optional[str] = None
    created_at: datetime
    items: List[OrderItemOut] = []
    payment_method: str = "cod"
    payment_status: str = "unpaid"
    cancel_reason: Optional[str] = None
    packed_at: Optional[datetime] = None
    review: Optional[ReviewOut] = None


class OrderStatusUpdate(BaseModel):
    status: str


class OrderCancelIn(BaseModel):
    reason: str


# ─────────── WISHLIST ───────────
class WishlistOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: int


# ─────────── RATINGS ───────────
class RatingCreate(BaseModel):
    stars: int


class RatingOut(BaseModel):
    avg: float
    count: int
    user_rating: int = 0


# ─────────── NOTIFICATIONS ───────────
class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    message: str
    type: str
    read: bool
    created_at: datetime


# ─────────── CUSTOMERS / ANALYTICS ───────────
class CustomerOut(BaseModel):
    name: str
    email: str
    orders: int
    total: float
    seg: str


class DashboardStats(BaseModel):
