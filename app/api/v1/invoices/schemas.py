"""Invoice API request/response schemas."""

import re
from decimal import Decimal
from typing import Literal, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from app.api.v1.date_bounds import BusinessDate
from app.api.v1.numeric_bounds import MAX_LINE_QUANTITY, MAX_LINE_TOTAL, MAX_LINE_UNIT_PRICE
from app.api.v1.projects.schemas import ErrorResponse  # reuse shared error schema

InvoiceTypeLiteral = Literal["released_funds", "labor", "materials_services", "others", "return"]
SettledViaLiteral = Literal["cash", "avoir"]
HighlightColorLiteral = Literal["red", "orange", "yellow", "green", "blue", "purple"]


def normalize_invoice_type_value(value: object) -> object:
    """Map the pre-rename wire value 'refund' to its canonical 'return'.

    External clients (e.g. the folio MCP plugin) may still send 'refund';
    responses always emit 'return'.
    """
    return "return" if value == "refund" else value


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class InvoiceItemSchema(BaseModel):
    """A single line item on an invoice.

    unit_price carries no ge=0 bound — sign validation is type-dependent and
    enforced in the use-case (mixed-sign allowed for materials_services + return).
    quantity must be > 0; vat_rate is 0–100. Both are capped like billing lines,
    and inf/NaN are refused.

    Precision matches what the web and mobile forms can show and re-save: quantity and
    unit_price at most 4 decimals, vat_rate at most 2 (a stored 33.333 % blocked every
    later web edit). The line's TTC amount is capped too: quantity and price were capped
    separately, so their product could reach ~10^16 and lose cents in float maths.
    """

    model_config = ConfigDict(allow_inf_nan=False)

    description: str = Field(..., min_length=1, max_length=500)
    quantity: float = Field(..., gt=0, le=float(MAX_LINE_QUANTITY))
    # sign enforcement is in the use-case, not here
    unit_price: float = Field(..., ge=-float(MAX_LINE_UNIT_PRICE), le=float(MAX_LINE_UNIT_PRICE))
    vat_rate: float = Field(default=0.0, ge=0, le=100)

    @field_validator("quantity", "unit_price")
    @classmethod
    def _at_most_four_decimals(cls, v: float) -> float:
        if _decimal_places(v) > 4:
            raise ValueError("at most 4 decimals")
        return v

    @field_validator("vat_rate")
    @classmethod
    def _at_most_two_decimals(cls, v: float) -> float:
        if _decimal_places(v) > 2:
            raise ValueError("VAT rate allows at most 2 decimals")
        return v

    @model_validator(mode="after")
    def _line_total_capped(self) -> "InvoiceItemSchema":
        ht = Decimal(str(self.quantity)) * Decimal(str(self.unit_price))
        if abs(ht * (1 + Decimal(str(self.vat_rate)) / 100)) > MAX_LINE_TOTAL:
            raise ValueError(f"Line amount exceeds the maximum of {MAX_LINE_TOTAL}")
        return self


def _items_capped(items: Optional[List[InvoiceItemSchema]]) -> Optional[List[InvoiceItemSchema]]:
    """An expense's TTC total stays under the same ceiling as each of its lines."""
    if items:
        total = sum(
            (
                Decimal(str(i.quantity)) * Decimal(str(i.unit_price)) * (1 + Decimal(str(i.vat_rate)) / 100)
                for i in items
            ),
            Decimal("0"),
        )
        if abs(total) > MAX_LINE_TOTAL:
            raise ValueError(f"Expense total exceeds the maximum of {MAX_LINE_TOTAL}")
    return items


def _decimal_places(value: float) -> int:
    """Decimals of a JSON number as the client wrote it (5.5 → 1, 33.333 → 3, 1e-05 → 5)."""
    exponent = Decimal(str(value)).normalize().as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


class CreateInvoiceSchema(BaseModel):
    """Request body for creating an invoice.

    refunds_invoice_id is optional; only valid when type='return'. When provided,
    the use-case validates that the target is a same-project materials_services invoice
    and enforces the cap (cumulative returns may not exceed the source total).
    Mixed-sign unit_price is allowed for materials_services and return types.
    service_month is optional; only valid when type='labor'. The use-case normalizes
    any day-of-month to day=1.
    settled_via/applied_to_invoice_id are optional; only valid when type='return'.
    applied_to_invoice_id additionally requires settled_via='avoir' — the use-case
    validates the target and enforces the applied-amount cap, then auto-aligns the
    return's payment_method_id to the target's.
    worker_id is optional; only valid when type='labor'. The use-case validates the
    worker belongs to this project and overrides recipient_name with a server-side
    snapshot of the worker's display name.
    """

    type: InvoiceTypeLiteral

    @field_validator("type", mode="before")
    @classmethod
    def _legacy_type_alias(cls, v: object) -> object:
        return normalize_invoice_type_value(v)

    issue_date: BusinessDate  # ISO date string (YYYY-MM-DD), 2000–2100
    recipient_name: str = Field(..., min_length=1, max_length=255)
    recipient_address: Optional[str] = Field(None, max_length=2000)
    notes: Optional[str] = Field(None, max_length=20000)
    items: List[InvoiceItemSchema] = Field(..., min_length=1, max_length=500)
    _items_total_capped = field_validator("items")(_items_capped)
    payment_method_id: Optional[UUID] = None
    refunds_invoice_id: Optional[UUID] = None
    service_month: Optional[BusinessDate] = None
    settled_via: Optional[SettledViaLiteral] = None
    applied_to_invoice_id: Optional[UUID] = None
    worker_id: Optional[UUID] = None
    highlight_color: Optional[HighlightColorLiteral] = None
    # Company cash advance — only valid when type='released_funds' (use-case enforced).
    is_cash_advance: bool = False
    # Flag "Không phải tiền NH" (S3-BE-10) — only valid on a manual release: type
    # 'released_funds', not a cash advance (use-case enforced). A JSON boolean ("true",
    # 1, "yes" are refused: a money switch never flips on a loose value); null = false.
    not_bank_money: Optional[StrictBool] = False


class UpdateInvoiceSchema(BaseModel):
    """Request body for partially updating an invoice.

    payment_method_id, refunds_invoice_id, service_month, settled_via,
    applied_to_invoice_id, and worker_id use exclude_unset semantics:
      - field absent  → do not touch that field
      - field = null  → clear the field
      - field = value → set to that value
    Mixed-sign unit_price is allowed for materials_services and return types.
    """

    type: Optional[InvoiceTypeLiteral] = None
    issue_date: Optional[BusinessDate] = None  # ISO date string, 2000–2100

    @field_validator("type", mode="before")
    @classmethod
    def _legacy_type_alias(cls, v: object) -> object:
        return normalize_invoice_type_value(v)

    recipient_name: Optional[str] = Field(None, min_length=1, max_length=255)
    recipient_address: Optional[str] = Field(None, max_length=2000)
    notes: Optional[str] = Field(None, max_length=20000)
    items: Optional[List[InvoiceItemSchema]] = Field(None, max_length=500)
    _items_total_capped = field_validator("items")(_items_capped)
    payment_method_id: Optional[UUID] = None
    refunds_invoice_id: Optional[UUID] = None
    service_month: Optional[BusinessDate] = None
    settled_via: Optional[SettledViaLiteral] = None
    applied_to_invoice_id: Optional[UUID] = None
    worker_id: Optional[UUID] = None
    highlight_color: Optional[HighlightColorLiteral] = None
    # exclude_unset semantics: absent → keep; true → set (released_funds only);
    # false or null → clear (null is accepted for clients that send nulls uniformly).
    is_cash_advance: Optional[bool] = None
    # Flag "Không phải tiền NH" (S3-BE-10): absent or null → keep (null never clears: a
    # client that did not load the value must not move "Chưa giải ngân"); true → set
    # (manual releases only); false → clear. A JSON boolean: "true", 1, "yes" are refused.
    not_bank_money: Optional[StrictBool] = None


_YYYY_MM = re.compile(r"^(19|20|21)\d{2}-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?$")
_YYYY_MM_PATTERN = _YYYY_MM.pattern


class ListInvoicesFilterQuery(BaseModel):
    """Optional drill-down query filters for GET /projects/<id>/invoices.

    ``type`` keeps its pre-existing manual-parse/400 error path unchanged;
    these two are new (Labor Payments Hub) and are validated here, returning
    422 on malformed input — mirrors ExportLaborQuery's month-format pattern.
    Both compose with the existing ``type`` filter.
    """

    service_month: Optional[str] = Field(
        None,
        pattern=_YYYY_MM_PATTERN,
        description=(
            "Exact service_month match (labor invoices only). Format: YYYY-MM or "
            "YYYY-MM-DD — a day suffix is tolerated and normalized to the month, "
            "matching the YYYY-MM-01 convention the FE uses for the entity field."
        ),
    )
    worker_id: Optional[UUID] = None


class LaborPaymentsWorkerSchema(BaseModel):
    """One worker's paid total within a labor-payments month bucket."""

    worker_id: str
    worker_name: str
    paid: float
    invoice_count: int


class LaborPaymentsMonthSchema(BaseModel):
    """One (service_month) bucket of the labor-payments summary response.

    year/month are both null for the no-service_month bucket, always last.
    """

    year: Optional[int] = None
    month: Optional[int] = None
    total_paid: float
    workers: List[LaborPaymentsWorkerSchema]
    unassigned_paid: float
    unassigned_count: int
    # Flagged-method split of the bucket's paid total. Invoices with no
    # method or an unflagged one count in neither, so these may sum to less
    # than total_paid.
    company_paid: float = 0.0
    personal_paid: float = 0.0


class LaborPaymentsSummarySchema(BaseModel):
    """Response body for GET /projects/<id>/labor-payments-summary."""

    months: List[LaborPaymentsMonthSchema]


class ExportInvoicesQuery(BaseModel):
    """Pydantic v2 model for GET /invoices-export query params."""

    from_month: str = Field(alias="from")
    to_month: str = Field(alias="to")
    format: Literal["xlsx", "pdf"]
    type: Optional[InvoiceTypeLiteral] = None
    # Label language of the file; English when omitted.
    locale: Literal["en", "fr", "vi"] = "en"

    model_config = {"populate_by_name": True}

    @field_validator("type", mode="before")
    @classmethod
    def _legacy_type_alias(cls, v: object) -> object:
        return normalize_invoice_type_value(v)

    @field_validator("from_month", "to_month")
    @classmethod
    def _yyyy_mm(cls, v: str) -> str:
        if not _YYYY_MM.fullmatch(v):  # unlike "$", rejects a trailing "\n"
            raise ValueError("must be YYYY-MM")
        return v

    @model_validator(mode="after")
    def _range(self):
        if self.from_month > self.to_month:
            raise ValueError("from must be <= to")
        fy, fm = int(self.from_month[:4]), int(self.from_month[5:7])
        ty, tm = int(self.to_month[:4]), int(self.to_month[5:7])
        span = (ty - fy) * 12 + (tm - fm) + 1
        if span > 24:
            raise ValueError("range may not exceed 24 months")
        return self


# Re-export for convenience
__all__ = [
    "InvoiceItemSchema",
    "CreateInvoiceSchema",
    "UpdateInvoiceSchema",
    "ExportInvoicesQuery",
    "ListInvoicesFilterQuery",
    "LaborPaymentsWorkerSchema",
    "LaborPaymentsMonthSchema",
    "LaborPaymentsSummarySchema",
    "ErrorResponse",
]


# ---------------------------------------------------------------------------
# GET /projects/<id>/invoices — the list answer (S3-BE-11, wave 2)
# ---------------------------------------------------------------------------


class SpendCellSchema(BaseModel):
    """An amount (euros, on the cent) and how many invoices make it."""

    total: float
    count: int


class SpendByTypeSchema(BaseModel):
    """Spend of one purse by kind. ``materials_services`` is net of the credit notes (avoir)."""

    labor: SpendCellSchema
    materials_services: SpendCellSchema
    others: SpendCellSchema


class PurseSpendSchema(BaseModel):
    """Spend through one purse: ``total`` floored at 0 like the purse totals of the meta;
    ``count`` = expenses (credit notes not counted); ``credit_notes`` = the credit notes of the
    purse (signed total, count), each already netted into ``by_type`` under the kind of the
    invoice it refunds or is applied to, and into ``materials_services`` when it names none."""

    total: float
    count: int
    by_type: SpendByTypeSchema
    credit_notes: SpendCellSchema


class SpentByPurseAndTypeSchema(BaseModel):
    """The site's spend ("Đã chi") by purse and by kind. ``company.total`` = ``company_spent_total``,
    ``personal.total`` = ``personal_spent_total``, ``unassigned.total`` = ``spent_unassigned`` of
    ``GET /projects/<id>``; the three add up to its ``spent_invoiced``. Zeros for a restricted member."""

    company: PurseSpendSchema
    personal: PurseSpendSchema
    unassigned: PurseSpendSchema


class MoneyFlowInflowSchema(BaseModel):
    """One row of "Tiền vào quỹ": a source into a purse. ``source``, with the bank card's names
    (sprint-4 po.md §11.5 W3-5, W3-6): ``client_payments`` ("Khách trả"), ``releases`` ("Giải
    ngân", typed by a user), ``releases_not_bank_money`` (a "Giải ngân" flagged "Không phải tiền
    NH": in "Tiền vào quỹ" and in_total, never printed under "Giải ngân"; working words "Giải ngân
    · không phải tiền NH"), ``bank_refunds`` ("Ngân hàng hoàn chi phí") or ``personal_added``
    ("Tiền cá nhân bỏ thêm": the part of the personal purse below zero, no count). A release row
    is listed when the cell has at least one invoice; personal_added only when above 0.00. A
    client that does not know a ``source`` shows the block's error state, never drops the row."""

    source: str
    purse: str
    total: str
    count: Optional[int]


class MoneyFlowPursesSchema(BaseModel):
    """Signed balance of each purse, the company overview's ``sites[].purses``."""

    company: str
    personal: str


class MoneyFlowPurseInSchema(BaseModel):
    """ "vào" of each purse, added by the server (the diagram's middle nodes): the ``inflows`` rows
    of that purse, ``personal_added`` included. ``company`` + ``personal`` = ``in_total``."""

    company: str
    personal: str


class MoneyFlowCellSchema(BaseModel):
    """A total (string with two decimals) and the count of rows behind it."""

    total: str
    count: int


class MoneyFlowSpentByTypeSchema(BaseModel):
    """Each type of ``spent_by_purse_and_type`` with its three purse cells added (the diagram's
    right-hand nodes): ``total`` = the three cells as served, signed, net of the credit notes;
    ``count`` = their counts. The three totals add up to ``spent`` whenever no purse is floored
    (a purse whose cells add up to less than zero counts 0.00 in ``spent``)."""

    labor: MoneyFlowCellSchema
    materials_services: MoneyFlowCellSchema
    others: MoneyFlowCellSchema


class MoneyFlowSchema(BaseModel):
    """Block 3 and the money-flow diagram (gate C6); amounts are strings with two decimals.

    Identity line: ``in_total`` vào quỹ + ``unassigned`` chi không thuộc quỹ nào +
    ``company_below_zero`` quỹ công ty đang âm = ``spent`` đã chi + ``cash_advanced`` tiền mặt
    ứng trước + ``company_left`` còn trong quỹ công ty + ``personal_left`` còn trong quỹ cá
    nhân (a term of 0.00 is not printed). ``in_total`` = the sum of ``inflows``; ``spent`` = the
    three purse totals of ``spent_by_purse_and_type``. ``balanced`` is true when both sides are
    equal to the cent as printed: print the line only then, else the block's error state.
    Null when the caller does not see the budget.

    The diagram's node labels, served so no client adds terms: ``purse_in`` ("vào" of each
    purse), ``spent_by_type`` (each type across the three purses), ``credit_notes`` (the notes of
    the three purses, same sign as their cells, already netted inside ``spent_by_type``: never
    taken off twice) and ``cash_advanced_count`` (the cash advances behind ``cash_advanced``; 0
    when there is none)."""

    inflows: List[MoneyFlowInflowSchema]
    in_total: str
    unassigned: str
    company_below_zero: str
    spent: str
    cash_advanced: str
    company_left: str
    personal_left: str
    purses: MoneyFlowPursesSchema
    balanced: bool
    purse_in: MoneyFlowPurseInSchema
    spent_by_type: MoneyFlowSpentByTypeSchema
    credit_notes: MoneyFlowCellSchema
    cash_advanced_count: int
    company_spent_with_cash: str = Field(
        ...,
        description=(
            "The company purse's spending plus cash_advanced, each part to the cent first: "
            '"Quỹ công ty 88 578,50 € (gồm 900,00 € tiền mặt ứng trước)" (block 3). Equals '
            "company_spent_total + cash_advanced as served."
        ),
    )
    as_of: Optional[str] = Field(
        ...,
        description=(
            "YYYY-MM-DD: the Paris business day this answer was read on (one read per request), "
            "the same day as the billing documents' summary.as_of and the overview's as_of."
        ),
    )


def _invoice_list_response_model():
    from pydantic import create_model

    from app.api.v1.invoices.bank_credit_fields import BANK_CREDIT_META_FIELDS

    bank_fields: dict = {}
    for name in BANK_CREDIT_META_FIELDS:
        bank_fields[f"bank_credit_{name}_total"] = (float, ...)
        bank_fields[f"bank_credit_{name}_count"] = (int, ...)
    return create_model(
        "InvoiceListResponse",
        __doc__="The invoice list of a site and its money meta (amounts in euros on the cent).",
        invoices=(List[dict], ...),
        total=(int, ...),
        funds_released_total=(float, ...),
        company_spent_total=(float, ...),
        funds_released_company_total=(float, ...),
        funds_released_personal_total=(float, ...),
        personal_spent_total=(float, ...),
        company_cash_advanced_total=(float, ...),
        spent_by_purse_and_type=(SpentByPurseAndTypeSchema, ...),
        money_flow=(Optional[MoneyFlowSchema], ...),
        company_name=(Optional[str], ...),
        restricted=(bool, ...),
        **bank_fields,
    )


InvoiceListResponse = _invoice_list_response_model()
