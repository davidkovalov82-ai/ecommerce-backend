"""Pydantic схеми за вътрешното HTTP API на Payments."""

import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class CheckoutLineItemPayload(BaseModel):
    """Позиция за Stripe Checkout, изчислена от Commerce от запазената поръчка."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    unit_amount: StrictInt = Field(ge=0)
    quantity: StrictInt = Field(ge=1)
    currency: Literal["EUR", "eur"] = "eur"


class InternalCheckoutSessionRequest(BaseModel):
    """Заявка от Commerce към Payments за създаване/извличане на Checkout Session."""

    model_config = ConfigDict(extra="forbid")

    order_id: StrictInt = Field(gt=0)
    attempt_key: str = Field(min_length=1, max_length=100)
    amount_minor: StrictInt = Field(ge=0)
    currency: Literal["EUR"]
    line_items: list[CheckoutLineItemPayload] = Field(min_length=1)
    order_expires_at: datetime.datetime | None = None


class InternalCheckoutSessionResponse(BaseModel):
    """Отговор към Commerce с актуалната Stripe Checkout сесия за текущата попытка."""

    payment_attempt_id: int
    session_id: str
    checkout_url: str
    status: str


class InternalCancelPaymentRequest(BaseModel):
    """Заявка от Commerce за проверка/прекратяване на активна сесия при отказ или изтичане."""

    model_config = ConfigDict(extra="forbid")

    reason: Literal["cancel", "reserve_expired"] = "cancel"
    order_expires_at: datetime.datetime | None = None


class InternalCancelPaymentResponse(BaseModel):
    """Резултат от проверката и прекратяването на сесия в Stripe."""

    status: Literal["can_cancel", "already_expired"]
    action: str


class InternalRefundRequest(BaseModel):
    """Заявка от Orders за пълно възстановяване на сума за платена поръчка."""

    model_config = ConfigDict(extra="forbid")

    amount_minor: StrictInt = Field(ge=0)
    currency: Literal["EUR"]
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=100)


class InternalRefundResponse(BaseModel):
    """Отговор към Orders след регистриране/проверка на заявка за възстановяване."""

    refund_id: int
    order_id: int
    payment_attempt_id: int
    status: str
    amount_minor: int
    currency: str
    stripe_refund_id: str | None = None


class AdminRefundDiscrepancyItem(BaseModel):
    """Запис за расхождение при възстановяване."""

    id: int
    reason: str
    expected_amount_minor: int | None = None
    actual_amount_minor: int | None = None
    expected_currency: str | None = None
    actual_currency: str | None = None
    details: dict | None = None
    created_at: str


class AdminRefundItem(BaseModel):
    """Схема за възстановяване, изискващо внимание от администратора."""

    refund_id: int
    order_id: int
    payment_attempt_id: int
    status: str
    amount_minor: int
    currency: str
    retry_count: int
    age_seconds: int
    idempotency_key: str
    stripe_payment_intent_id: str | None = None
    stripe_refund_id: str | None = None
    next_retry_at: str | None = None
    last_error: str | None = None
    discrepancies: list[AdminRefundDiscrepancyItem]


class AdminRefundListResponse(BaseModel):
    """Списък с възстановявания за администраторския панел."""

    items: list[AdminRefundItem]
    count: int


class AdminRefundRetryRequest(BaseModel):
    """Заявка за ръчен повтор на възстановяване; actor се извлича само от токена."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def validate_reason(cls, v: object) -> object:
        if isinstance(v, str):
            trimmed = v.strip()
            if not trimmed:
                raise ValueError("reason must not be empty")
            return trimmed
        return v


class AdminRefundRetryResponse(BaseModel):
    """Резултат от ръчен повтор на възстановяване."""

    order_id: int
    refund_id: int | None = None
    outcome: str
    status: str | None = None
    stripe_refund_id: str | None = None
    created_new_refund: bool = False
