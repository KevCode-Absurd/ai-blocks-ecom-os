"""Agency brand list, brand switcher and the brand wall.

One install can run many brands. agency/brands.yaml lists them; exactly one is active at a time
(agency/active_brand). Everything a run reads or writes goes through a BrandScope, which only
resolves paths inside clients/<active brand>/ and refuses anything that leads outside it,
including another brand's folder. A single brand install is just an agency with one brand.

    python -m core.pack brands                 list brands, mark the active one
    python -m core.pack switch <brand>         make <brand> the active brand

agency/brands.yaml names real clients, so git ignores it; agency/brands.example.yaml shows the shape.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
BRAND_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")


class BrandWallError(PermissionError):
    """A path or brand id would cross from one brand into another (or out of clients/)."""


def check_brand_id(brand: str) -> str:
    if not BRAND_ID.match(brand or ""):
        raise BrandWallError(f"bad brand id {brand!r}: use 2-40 lowercase letters, digits or dashes, e.g. brand-01")
    return brand


class Agency:
    def __init__(self, repo: Path = REPO):
        self.repo = Path(repo)
        self.clients = self.repo / "clients"
        self.dir = self.repo / "agency"
        self.file = self.dir / "brands.yaml"
        self.active_file = self.dir / "active_brand"

    # --- the list ----------------------------------------------------------------
    def load(self) -> dict:
        if self.file.exists():
            data = yaml.safe_load(self.file.read_text(encoding="utf-8")) or {}
        else:
            data = {}
        data.setdefault("version", 1)
        data.setdefault("mode", "single_brand")
        data["brands"] = data.get("brands") or []
        return data

    def save(self, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        if len(data["brands"]) > 1 or data.get("mode") == "agency":   # setup marks an agency even before its second brand
            data["mode"] = "agency"
        else:
            data["mode"] = "single_brand"
        header = ("# Brands this install runs. Git ignores this file (it names real clients).\n"
                  "# Each brand's data lives only in clients/<id>/. Switch with: python -m core.pack switch <id>\n")
        self.file.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    def brands(self) -> list[dict]:
        return self.load()["brands"]

    def ids(self) -> list[str]:
        return [b["id"] for b in self.brands()]

    def register(self, brand: str, *, currency: str, store: str, agent: str, label: str | None = None) -> bool:
        """Add a brand to the list. Returns False if it was already there (nothing changes)."""
        check_brand_id(brand)
        data = self.load()
        if brand in [b["id"] for b in data["brands"]]:
            return False
        data["brands"].append({"id": brand, "label": label or brand, "agent": agent, "currency": currency,
                               "store_platform": store, "added": str(date.today())})
        self.save(data)
        if not self.active_file.exists():
            self.switch(brand)
        return True

    # --- the switcher --------------------------------------------------------------
    def active(self) -> str | None:
        if self.active_file.exists():
            b = self.active_file.read_text(encoding="utf-8").strip()
            return b or None
        ids = self.ids()
        return ids[0] if len(ids) == 1 else None

    def switch(self, brand: str) -> str:
        check_brand_id(brand)
        if brand not in self.ids():
            raise BrandWallError(f"{brand} is not in agency/brands.yaml; add it with: python -m core.pack init {brand}")
        if not (self.clients / brand).is_dir():
            raise BrandWallError(f"clients/{brand}/ does not exist; run: python -m core.pack init {brand}")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.active_file.write_text(brand + "\n", encoding="utf-8")
        return brand

    def scope(self, brand: str | None = None) -> "BrandScope":
        brand = brand or self.active()
        if not brand:
            raise BrandWallError("no active brand; run: python -m core.pack switch <brand>")
        return BrandScope(self.clients, brand)


class BrandScope:
    """Every path for one brand. Nothing outside clients/<brand>/ can be reached through it."""

    def __init__(self, clients: Path, brand: str):
        self.brand = check_brand_id(brand)
        self.clients = Path(clients).resolve()
        self.root = (self.clients / brand).resolve()

    def path(self, rel: str | Path = "") -> Path:
        p = Path(rel)
        if p.is_absolute():
            raise BrandWallError(f"absolute paths are not allowed inside a brand scope: {rel}")
        full = (self.root / p).resolve()
        if full != self.root and self.root not in full.parents:
            raise BrandWallError(self._refusal(full, rel))
        return full

    def check(self, path: str | Path) -> Path:
        """Accept an absolute path only if it sits inside this brand's folder."""
        full = Path(path).resolve()
        if full != self.root and self.root not in full.parents:
            raise BrandWallError(self._refusal(full, path))
        return full

    def _refusal(self, full: Path, asked) -> str:
        other = self._other_brand(full)
        where = f"{other}'s data" if other else "outside its folder"
        return f"{self.brand} may not reach {where} ({asked})"

    def _other_brand(self, full: Path) -> str | None:
        if self.clients in full.parents:
            return full.relative_to(self.clients).parts[0]
        return None

    @property
    def warehouse(self) -> Path:
        return self.path("warehouse.duckdb")

    @property
    def env_file(self) -> Path:
        return self.path(".env")


# ------------------------------------------------------------------ CLI

def cmd_brands(a) -> int:
    ag = Agency()
    active = ag.active()
    rows = ag.brands()
    if not rows:
        print("no brands yet; add one: python -m core.pack init <brand> --currency INR --store shopify")
        return 0
    for b in rows:
        mark = "*" if b["id"] == active else " "
        print(f"{mark} {b['id']:<20} {b.get('currency', ''):<4} {b.get('store_platform', ''):<14} {b.get('agent', '')}")
    print(f"\n* = active. {len(rows)} brand(s), mode {ag.load()['mode']}. Switch: python -m core.pack switch <brand>")
    return 0


def cmd_switch(a) -> int:
    try:
        Agency().switch(a.brand)
    except BrandWallError as e:
        print("refused:", e)
        return 1
    print(f"active brand: {a.brand} (every command now reads and writes clients/{a.brand}/ only)")
    return 0
