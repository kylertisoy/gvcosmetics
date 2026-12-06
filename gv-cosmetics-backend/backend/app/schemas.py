from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, EmailStr, ConfigDict


# ─────────── AUTH / USERS ───────────
class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: str


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    name: str
    initials: Optional[str] = None
    role: str
    loyalty_points: int
    approval_status: str = "approved"
    email_verified: bool = True
    created_at: Optional[datetime] = None


class RegisterOut(BaseModel):
    detail: str
    approval_status: str


class VerifyEmailIn(BaseModel):
    email: EmailStr
    code: str


class ResendCodeIn(BaseModel):
    email: EmailStr


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


# ─────────── PRODUCTS ───────────
class ProductBase(BaseModel):
    name: str
    category: str
    price: float
    stock: int = 0
    emoji: str = "💄"
    description: str = ""
    badge: str = ""
    image_url: Optional[str] = None
    manufacture_date: Optional[date] = None
    expiry_date: Optional[date] = None
    sale_price: Optional[float] = None


class ProductCreate(ProductBase):
    pass


class ProductUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    price: Optional[float] = None
    stock: Optional[int] = None
    emoji: Optional[str] = None
    description: Optional[str] = None
    badge: Optional[str] = None
    image_url: Optional[str] = None
    manufacture_date: Optional[date] = None
    expiry_date: Optional[date] = None
    sale_price: Optional[float] = None


class ProductOut(ProductBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    avg_rating: float = 0.0
    rating_count: int = 0


