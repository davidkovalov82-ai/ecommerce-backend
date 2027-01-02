"""Pydantic схеми за заявки и отговори в Catalog."""

import datetime
import re
from typing import Any, Literal, Self
from urllib.parse import unquote, urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

ProductSort = Literal["newest", "price_asc", "price_desc"]
ArchivedFilter = Literal["false", "true", "all"]
MEDIA_IMAGE_URL_RE = re.compile(r"^/media/[0-9a-f]{32}\.webp$")


def _normalize_description(v: object) -> object:
    """Нормализира описанието на продукта: отхвърля null байтове, trim и празен низ -> None."""
    if v is None:
        return None
    if isinstance(v, str):
        if "\x00" in v:
            raise ValueError("Null bytes are not allowed")
        trimmed = v.strip()
        return trimmed or None
    return v


def _validate_image_url(v: object) -> object:
    """Валидира image_url: допуска само https://, /images/... или /media/<32hex>.webp."""
    if v is None:
        return None
    if not isinstance(v, str):
        return v
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in v):
        raise ValueError("image_url must not contain control characters")
    trimmed = v.strip()
    if not trimmed:
        raise ValueError("image_url must not be empty")
    if len(trimmed) > 2048:
        raise ValueError("image_url must be at most 2048 characters")
    if any(ch.isspace() for ch in trimmed):
        raise ValueError("image_url must not contain whitespace")

    decoded = unquote(trimmed)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in decoded):
        raise ValueError("image_url must not contain control characters")
    if "\\" in trimmed or "\\" in decoded:
        raise ValueError("image_url must not contain backslashes")
    if ".." in trimmed or ".." in decoded:
        raise ValueError("image_url must not contain path traversal segments")

    if trimmed.startswith("/media/"):
        if not MEDIA_IMAGE_URL_RE.fullmatch(trimmed):
            raise ValueError("Relative media image_url must match /media/<id>.webp")
        return trimmed

    if trimmed.startswith("/images/"):
        if len(trimmed) <= len("/images/"):
            raise ValueError("Relative image_url must point to a file under /images/")
        parsed = urlsplit(trimmed)
        if (
            parsed.scheme
            or parsed.netloc
            or not parsed.path.startswith("/images/")
            or "//" in parsed.path
        ):
            raise ValueError("Invalid relative image_url path")
        return trimmed

    if trimmed.lower().startswith("https://"):
        parsed = urlsplit(trimmed)
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid port in image_url") from exc
        if (
            parsed.scheme.lower() != "https"
            or parsed.username is not None
            or parsed.password is not None
            or "@" in parsed.netloc
            or not parsed.hostname
        ):
            raise ValueError(
                "https image_url must have a valid host and no embedded credentials"
            )
        return trimmed

    raise ValueError("image_url must be an https:// URL or a relative /images/ path")


class CategoryCreateRequest(BaseModel):
    """Схема за входните данни при създаване на категория от администратор."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)

    @field_validator("name", mode="before")
    @classmethod
    def strip_and_validate_name(cls, v: object) -> object:
        """Премахва празни интервали и проверява за непразно име."""
        if isinstance(v, str):
            v = v.strip()
            if not v:
                raise ValueError("Category name cannot be empty")
            return v
        return v


class CategoryUpdateRequest(BaseModel):
    """Схема за входните данни при обновяване (преименуване) на категория от администратор."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)

    @field_validator("name", mode="before")
    @classmethod
    def strip_and_validate_name(cls, v: object) -> object:
        """Премахва празни интервали и проверява за непразно име."""
        if isinstance(v, str):
            v = v.strip()
            if not v:
                raise ValueError("Category name cannot be empty")
            return v
        return v


class CategoryResponse(BaseModel):
    """Схема за публичен отговор с данни за категория."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class ProductCreateRequest(BaseModel):
    """Схема за входните данни при създаване на продукт от автентикиран потребител."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    image_url: str | None = Field(default=None, max_length=2048)
    price_minor: StrictInt = Field(ge=0, le=2_147_483_647)
    currency: Literal["EUR"]
    stock: StrictInt = Field(ge=0, le=2_147_483_647)
    active: bool = True
    category_id: StrictInt | None = Field(default=None, ge=1)

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, v: object) -> object:
        """Премахва външните празни интервали от заглавието на продукта."""
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("description", mode="before")
    @classmethod
    def normalize_description(cls, v: object) -> object:
        """Нормализира незадължителното описание."""
        return _normalize_description(v)

    @field_validator("image_url", mode="before")
    @classmethod
    def validate_image_url(cls, v: object) -> object:
        """Валидира незадължителния URL на картинката."""
        return _validate_image_url(v)


class ProductUpdateRequest(BaseModel):
    """Схема за частично обновяване на продукт от собственика му (PATCH)."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    image_url: str | None = Field(default=None, max_length=2048)
    price_minor: StrictInt | None = Field(default=None, ge=0, le=2_147_483_647)
    currency: Literal["EUR"] | None = None
    stock: StrictInt | None = Field(default=None, ge=0, le=2_147_483_647)
    active: StrictBool | None = None
    category_id: StrictInt | None = Field(default=None, ge=1)

    @model_validator(mode="before")
    @classmethod
    def validate_payload(cls, data: Any) -> Any:
        """Отхвърля празен JSON обект и изрично подадени null стойности за задължителните полета."""
        if not isinstance(data, dict):
            return data
        if not data:
            raise ValueError("Payload must contain at least one field to update")
        for key, value in data.items():
            if key not in ("category_id", "description", "image_url") and value is None:
                raise ValueError(f"Field '{key}' cannot be null")
        return data

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, v: object) -> object:
        """Премахва външните празни интервали от заглавието на продукта."""
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("description", mode="before")
    @classmethod
    def normalize_description(cls, v: object) -> object:
        """Нормализира незадължителното описание."""
        return _normalize_description(v)

    @field_validator("image_url", mode="before")
    @classmethod
    def validate_image_url(cls, v: object) -> object:
        """Валидира незадължителния URL на картинката."""
        return _validate_image_url(v)


class ProductResponse(BaseModel):
    """Схема за публичен отговор с данни за продукт."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    seller_id: int
    category_id: int | None = None
    title: str
    description: str | None = None
    image_url: str | None = None
    price_minor: int
    currency: str
    stock: int
    active: bool
    created_at: datetime.datetime
    is_archived: bool = False
    archived_at: datetime.datetime | None = None
    favorites_count: int = 0
    reviews_count: int = 0
    rating_average: float | None = None


class ProductListResponse(BaseModel):
    """Схема за списък с продукти с пагинация."""

    items: list[ProductResponse]
    limit: int
    offset: int


# --- Избрани продукти и отзиви ---


class FavoriteToggleResponse(BaseModel):
    """Отговор при добавяне или премахване на продукт от любими."""

    product_id: int
    is_favorite: bool
    favorites_count: int


class FavoriteIdsResponse(BaseModel):
    """Отговор със списък от ID на любимите активни продукти на потребителя."""

    product_ids: list[int]
    total: int


class FavoriteListResponse(BaseModel):
    """Отговор със списък любими продукти с пагинация."""

    items: list[ProductResponse]
    limit: int
    offset: int
    total: int


def _normalize_review_comment(v: object) -> object:
    """Нормализира текста на отзив: отхвърля null байтове, trim, запазва емоджи и HTML като текст."""
    if v is None:
        return None
    if isinstance(v, str):
        if "\x00" in v:
            raise ValueError("Null bytes are not allowed")
        if len(v) > 1000:
            raise ValueError("Comment must be at most 1000 characters")
        trimmed = v.strip()
        if len(trimmed) > 1000:
            raise ValueError("Comment must be at most 1000 characters")
        return trimmed or None
    return v


class ReviewCreateRequest(BaseModel):
    """Схема за създаване на отзив за продукт."""

    model_config = ConfigDict(extra="forbid")

    rating: StrictInt = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment", mode="before")
    @classmethod
    def normalize_comment(cls, v: object) -> object:
        return _normalize_review_comment(v)


class ReviewUpdateRequest(BaseModel):
    """Схема за редакция на собствен отзив."""

    model_config = ConfigDict(extra="forbid")

    rating: StrictInt = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment", mode="before")
    @classmethod
    def normalize_comment(cls, v: object) -> object:
        return _normalize_review_comment(v)


class ReviewResponse(BaseModel):
    """Публична схема за отзив за продукт (без email)."""

    id: int
    product_id: int
    author_id: int
    rating: int
    comment: str | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime


class MyReviewResponse(BaseModel):
    """Отговор с текущия отзив на потребителя за продукт."""

    review: ReviewResponse | None = None


class ProductReviewListResponse(BaseModel):
    """Отговор със списък отзиви и обобщение по оценки за продукт."""

    items: list[ReviewResponse]
    limit: int
    offset: int
    total: int
    rating_average: float | None = None
    rating_counts: dict[str, int]


# --- Вътрешни схеми за междусервизен договор (Cart, Orders) ---


class ProductBatchRequest(BaseModel):
    """Заявка за извличане на група продукти по ID."""

    product_ids: list[int]


class ProductInternalDetails(BaseModel):
    """Пълни вътрешни данни за продукт и статус на продавача му."""

    id: int
    seller_id: int
    category_id: int | None = None
    title: str
    price_minor: int
    currency: str
    stock: int
    active: bool
    is_archived: bool = False
    seller_active: bool


class StockReserveItem(BaseModel):
    """Позиция за резервация на складова наличност."""

    product_id: int
    quantity: int = Field(gt=0)


class StockReserveRequest(BaseModel):
    """Заявка от Orders за резервиране на наличност за дадена поръчка."""

    order_id: int = Field(gt=0)
    items: list[StockReserveItem]

    @model_validator(mode="after")
    def validate_items(self) -> Self:
        if not self.items:
            raise ValueError("Reservation items cannot be empty")
        pids = [item.product_id for item in self.items]
        if len(pids) != len(set(pids)):
            raise ValueError("Duplicate product_id in reservation items")
        return self


class StockReserveResponse(BaseModel):
    """Отговор при успешна резервация."""

    status: str
    order_id: int


class StockReleaseRequest(BaseModel):
    """Заявка от Orders за освобождаване на резервирана наличност за поръчка."""

    order_id: int


class StockReleaseResponse(BaseModel):
    """Отговор при успешно освобождаване на наличност."""

    status: str
    order_id: int
