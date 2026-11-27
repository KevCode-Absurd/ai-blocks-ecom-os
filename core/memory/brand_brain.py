"""Brand Brain: the typed, validated profile every agent reads.

DRAFT v0.1 (Milestone 0). Mirrors core/memory/brand_brain.schema.json; the
contract test in core/test/test_brand_brain.py keeps the two in step.
"""

from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_PATH = Path(__file__).with_name("brand_brain.schema.json")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class Market(str, Enum):
    INDIA_COD_HEAVY = "india_cod_heavy"
    INDIA_PREPAID = "india_prepaid"
    GLOBAL_PREPAID = "global_prepaid"


class SpendTier(str, Enum):
    """Monthly Meta spend in INR (l = lakh, cr = crore)."""
    UNDER_2L = "under_2l"
    T2L_TO_10L = "2l_to_10l"
    T10L_TO_50L = "10l_to_50l"
    T50L_TO_2CR = "50l_to_2cr"
    OVER_2CR = "over_2cr"


class ConversionVolume(str, Enum):
    UNDER_50 = "under_50"
    T50_TO_200 = "50_to_200"
    T200_TO_1000 = "200_to_1000"
    OVER_1000 = "over_1000"


class AovTier(str, Enum):
    """Average order value in INR."""
    UNDER_1K = "under_1k"
    T1K_TO_3K = "1k_to_3k"
    T3K_TO_10K = "3k_to_10k"
    OVER_10K = "over_10k"


class StorePlatform(str, Enum):
    SHOPIFY = "shopify"
    WOOCOMMERCE = "woocommerce"
    CUSTOM = "custom"


class OrderSourceKind(str, Enum):
    SHOPIFY_GRAPHQL = "shopify_graphql"
    WOOCOMMERCE_REST = "woocommerce_rest"
    METABASE_SQL = "metabase_sql"
    CSV_EXPORT = "csv_export"


class MarginMode(str, Enum):
    POAS_EXACT = "POAS_EXACT"
    POAS_ESTIMATED = "POAS_ESTIMATED"
    ROAS_MER_FALLBACK = "ROAS_MER_FALLBACK"


class CogsSourceKind(str, Enum):
    GOOGLE_SHEET = "google_sheet"
    SHOPIFY_UNIT_COST = "shopify_unit_cost"
    ORDER_LINE_COST = "order_line_cost"
    DATABASE = "database"
    CSV_FILE = "csv_file"


class OrderSource(_Strict):
    """Where order rows come from. Any store platform maps into orders_enriched."""
    kind: OrderSourceKind
    base_url: Optional[str] = None
    database_id: Optional[int] = None
    connection_ref: Optional[str] = None


class Identity(_Strict):
    name: str = Field(min_length=1)
    store_domain: Optional[str] = None
    store_platform: StorePlatform
    order_source: Optional[OrderSource] = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    timezone: Optional[str] = None
    market: Market
    category: Optional[str] = None
    spend_tier: SpendTier
    conversion_volume: ConversionVolume
    aov_tier: AovTier
    cash_position: Optional[str] = Field(default=None, pattern=r"^(tight|normal|strong)$")
    team_capacity: Optional[str] = Field(default=None, pattern=r"^(solo|small|full)$")


class CogsSource(_Strict):
    kind: CogsSourceKind
    google_sheet_id: Optional[str] = None
    sheet_range: Optional[str] = None
    connection_ref: Optional[str] = None
    path: Optional[str] = None  # csv_file: the cost file inside the brand folder


class Economics(_Strict):
    margin_mode: MarginMode
    cogs_source: Optional[CogsSource] = None
    avg_gross_margin_pct: Optional[float] = Field(default=None, gt=0, lt=100)
    category_margins_pct: Optional[dict[str, Annotated[float, Field(gt=0, lt=100)]]] = None
    category_margins_basis: Optional[str] = None
    flat_fulfillment_cost: Optional[float] = Field(default=None, ge=0)
    payment_gateway_fee_pct: Optional[float] = Field(default=None, ge=0, le=20)
    cod_rto_pct: Optional[float] = Field(default=None, ge=0, le=100)
    target_cm3_pct: Optional[float] = Field(default=None, ge=-100, le=100)
    target_roas: Optional[float] = Field(default=None, gt=0)
    target_mer: Optional[float] = Field(default=None, gt=0)
    target_cpa: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _cascade_inputs_present(self) -> "Economics":
        mode = self.margin_mode
        if mode == MarginMode.POAS_EXACT.value and self.cogs_source is None:
            raise ValueError("POAS_EXACT needs cogs_source")
        if mode == MarginMode.POAS_ESTIMATED.value and self.avg_gross_margin_pct is None and not self.category_margins_pct:
            raise ValueError("POAS_ESTIMATED needs avg_gross_margin_pct or category_margins_pct")
        if mode == MarginMode.ROAS_MER_FALLBACK.value and self.target_roas is None and self.target_mer is None:
            raise ValueError("ROAS_MER_FALLBACK needs target_roas or target_mer")
        return self


class Catalog(_Strict):
    hero_skus: list[str]
    gateway_skus: list[str] = Field(default_factory=list)
    excluded_skus: list[str] = Field(default_factory=list)
    notes: Optional[str] = None


class Persona(_Strict):
    name: str
    description: str


class Creative(_Strict):
    voice: str = Field(min_length=1)
    personas: list[Persona] = Field(default_factory=list)
    banned_claims: list[str] = Field(default_factory=list)
    must_use: list[str] = Field(default_factory=list)


class Guardrails(_Strict):
    autonomy_level: Literal[1, 2]
    max_daily_spend: float = Field(gt=0)
    max_scale_pct_48h: float = Field(default=20, gt=0, le=20)
    kill_floor_cpa_multiple: float = Field(default=1.5, ge=1.5)
    owner_rules: list[str] = Field(default_factory=list)


class BrandBrain(_Strict):
    schema_version: Literal["0.1"]
    brand_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    updated_at: Optional[datetime] = None
    identity: Identity
    economics: Economics
    catalog: Catalog
    creative: Creative
    guardrails: Guardrails

    def card_filter(self) -> dict[str, str]:
        """Metadata used to hard-filter Playbook Cards before any ranking."""
        return {
            "spend_tier": self.identity.spend_tier,
            "conversion_volume": self.identity.conversion_volume,
            "aov_tier": self.identity.aov_tier,
            "market_nuance": self.identity.market,
        }


def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def load_brand_brain(path: str | Path) -> BrandBrain:
    """Validate against the JSON Schema first, then parse into the typed model."""
    import jsonschema

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(load_schema()).validate(data)
    return BrandBrain.model_validate(data)
