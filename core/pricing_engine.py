"""
CabangKiosk - Flexible & Neutral Pricing Engine
Logika bisnis murni untuk menghitung tarif transaksi secara dinamis:
- Mendukung berbagai skema: Berat (weight), Jumlah (quantity), Flat, dan Bertingkat (tiered).
- Mendukung opsi tambahan (addons/variants) fleksibel.
- Mendukung diskon, pajak, biaya layanan, dan pembulatan uang tunai/digital.
- Bersih dari dependensi antarmuka grafis UI dan tidak terkunci ke domain bisnis tertentu.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


def format_currency(amount: float) -> str:
    """Format angka nominal ke standar rupiah Indonesia (misal: 'Rp 25.000')."""
    # Bulatkan ke nilai integer terdekat untuk tampilan mata uang IDR
    rounded = int(round(amount))
    formatted = f"{rounded:,}".replace(",", ".")
    return f"Rp {formatted}"


def format_measurement(value: float, precision: int = 0) -> str:
    """
    Memformat angka jumlah/berat sesuai pengaturan desimal (precision):
    - precision <= 0: bilangan bulat bersih (contoh: 3.0 -> '3', bukan '3.0').
    - precision > 0 : bilangan bulat tetap ringkas jika utuh (2.0 -> '2'),
                      atau tampil sesuai presisi untuk pecahan (2.5 -> '2.50' saat precision=2).
    """
    val = float(value)
    prec = max(0, int(precision))
    if prec <= 0:
        return str(int(round(val)))
    if val.is_integer():
        return str(int(val))
    return f"{val:.{prec}f}"


@dataclass
class AddonItem:
    """Representasi opsi tambahan atau variasi produk."""
    id: str
    name: str
    extra_price: float
    price_type: str = "flat"  # "flat" (biaya tetap) atau "per_unit" (dikali kuantitas/berat)
    is_active: bool = True


@dataclass
class PricingItem:
    """Representasi katalog produk atau layanan dalam mesin hitung."""
    id: str
    name: str
    pricing_type: str  # "weight", "quantity", "flat", "tiered"
    price_per_unit: float
    min_order_price: float = 0.0
    min_measurement: float = 0.0
    tiers: List[Dict[str, Any]] = field(default_factory=list)
    is_active: bool = True


@dataclass
class CalculationResult:
    """Hasil kalkulasi harga terperinci yang siap digunakan oleh UI dan pencetakan struk."""
    item_id: str
    item_name: str
    pricing_type: str
    measurement: float
    unit_label: str
    base_price: float
    applied_min_price: bool
    addons_details: List[Dict[str, Any]]
    addons_total: float
    subtotal: float
    discount_amount: float
    tax_amount: float
    service_fee: float
    rounding_adjustment: float
    final_total: float
    formatted_final_total: str
    breakdown_lines: List[str]

    def to_dict(self) -> Dict[str, Any]:
        """Konversi hasil kalkulasi ke dictionary serializable."""
        return {
            "item_id": self.item_id,
            "item_name": self.item_name,
            "pricing_type": self.pricing_type,
            "measurement": self.measurement,
            "unit_label": self.unit_label,
            "base_price": self.base_price,
            "applied_min_price": self.applied_min_price,
            "addons_details": self.addons_details,
            "addons_total": self.addons_total,
            "subtotal": self.subtotal,
            "discount_amount": self.discount_amount,
            "tax_amount": self.tax_amount,
            "service_fee": self.service_fee,
            "rounding_adjustment": self.rounding_adjustment,
            "final_total": self.final_total,
            "formatted_final_total": self.formatted_final_total,
            "breakdown_lines": self.breakdown_lines,
        }


class PricingEngine:
    """
    Mesin kalkulasi harga modular dan independen.
    Menerima konfigurasi usaha aktif dan mengeksekusi perhitungan tarif tanpa asumsi bisnis tunggal.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config: Dict[str, Any] = config or {}
        self._load_from_config()

    def update_config(self, new_config: Dict[str, Any]) -> None:
        """Memperbarui aturan konfigurasi aktif pada mesin hitung."""
        self.config = new_config or {}
        self._load_from_config()

    def _load_from_config(self) -> None:
        """Ekstraksi item katalog, opsi tambahan, dan aturan harga dari konfigurasi."""
        self.items: Dict[str, PricingItem] = {}
        for raw in self.config.get("catalog", []):
            if isinstance(raw, dict) and raw.get("id"):
                item_id = str(raw["id"]).strip()
                self.items[item_id] = PricingItem(
                    id=item_id,
                    name=str(raw.get("name", item_id)),
                    pricing_type=str(raw.get("pricing_type", "quantity")).lower().strip(),
                    price_per_unit=float(raw.get("price_per_unit", 0.0)),
                    min_order_price=float(raw.get("min_order_price", 0.0)),
                    min_measurement=float(raw.get("min_measurement", 0.0)),
                    tiers=raw.get("tiers", []),
                    is_active=bool(raw.get("is_active", True)),
                )

        self.addons: Dict[str, AddonItem] = {}
        for raw_a in self.config.get("addons", []):
            if isinstance(raw_a, dict) and raw_a.get("id"):
                addon_id = str(raw_a["id"]).strip()
                self.addons[addon_id] = AddonItem(
                    id=addon_id,
                    name=str(raw_a.get("name", addon_id)),
                    extra_price=float(raw_a.get("extra_price", 0.0)),
                    price_type=str(raw_a.get("price_type", "flat")).lower().strip(),
                    is_active=bool(raw_a.get("is_active", True)),
                )

        unit_cfg = self.config.get("unit_settings", {})
        self.primary_unit = str(unit_cfg.get("primary_unit", "item")).strip()
        self.unit_label = str(unit_cfg.get("unit_label", "Item")).strip()
        try:
            self.unit_precision = max(0, int(unit_cfg.get("precision", 0)))
        except (ValueError, TypeError):
            self.unit_precision = 0

        rules = self.config.get("pricing_rules", {})
        self.tax_percentage = float(rules.get("tax_percentage", 0.0))
        self.service_fee = float(rules.get("service_fee", 0.0))
        self.rounding_method = str(rules.get("rounding_method", "none")).lower().strip()
        self.min_transaction_amount = float(rules.get("min_transaction_amount", 0.0))

    def register_item(self, item: PricingItem) -> None:
        """Mendaftarkan item produk secara manual untuk kemudahan pengujian unit."""
        self.items[item.id] = item

    def register_addon(self, addon: AddonItem) -> None:
        """Mendaftarkan opsi tambahan secara manual untuk kemudahan pengujian unit."""
        self.addons[addon.id] = addon

    def calculate(
        self,
        item_id: str,
        measurement: float = 1.0,
        selected_addon_ids: Optional[List[str]] = None,
        discount_percent: float = 0.0,
        discount_flat: float = 0.0,
    ) -> CalculationResult:
        """
        Melakukan perhitungan harga menyeluruh.
        - item_id: ID produk/layanan yang dipilih.
        - measurement: Nilai kuantitas atau berat (kg/gram/unit).
        - selected_addon_ids: Daftar ID opsi tambahan yang dipilih pelanggan.
        - discount_percent: Potongan harga dalam persen (0 - 100).
        - discount_flat: Potongan harga dalam nominal tetap (Rp).
        """
        if item_id not in self.items:
            raise ValueError(f"Produk/layanan dengan ID '{item_id}' tidak ditemukan dalam katalog.")

        item = self.items[item_id]
        if not item.is_active:
            raise ValueError(f"Produk/layanan '{item.name}' saat ini tidak aktif.")

        # Sanitasi nilai pengukuran (tidak boleh negatif)
        meas = max(0.0, float(measurement))
        breakdown_lines: List[str] = []

        # 1. Hitung Harga Dasar (Base Price) berdasarkan tipe harga
        base_price, applied_min_price = self._calculate_base_price(item, meas)

        # Baris rincian produk (format jumlah sesuai unit_precision agar tidak muncul '3.0 pcs')
        effective_prec = self.unit_precision if item.pricing_type != "weight" else max(2, self.unit_precision)
        meas_display = format_measurement(meas, effective_prec)
        if item.pricing_type in ("weight", "quantity"):
            breakdown_lines.append(
                f"{item.name} ({meas_display} {self.unit_label} x {format_currency(item.price_per_unit)}): {format_currency(base_price)}"
            )
        elif item.pricing_type == "tiered":
            breakdown_lines.append(
                f"{item.name} ({meas_display} {self.unit_label} - Tarif Bertingkat): {format_currency(base_price)}"
            )
        else:  # flat
            breakdown_lines.append(f"{item.name} (Tarif Tetap): {format_currency(base_price)}")

        if applied_min_price:
            breakdown_lines.append(f"  * Dikenakan batas tarif minimum: {format_currency(item.min_order_price)}")

        # 2. Hitung Addons / Varian Tambahan
        addons_total = 0.0
        addons_details: List[Dict[str, Any]] = []
        if selected_addon_ids:
            for a_id in selected_addon_ids:
                if a_id in self.addons and self.addons[a_id].is_active:
                    addon = self.addons[a_id]
                    if addon.price_type == "per_unit":
                        addon_cost = addon.extra_price * meas
                        desc = f"+ {addon.name} ({meas_display} x {format_currency(addon.extra_price)}): {format_currency(addon_cost)}"
                    else:
                        addon_cost = addon.extra_price
                        desc = f"+ {addon.name}: {format_currency(addon_cost)}"

                    addons_total += addon_cost
                    addons_details.append({
                        "id": addon.id,
                        "name": addon.name,
                        "price_type": addon.price_type,
                        "unit_price": addon.extra_price,
                        "total_cost": addon_cost,
                    })
                    breakdown_lines.append(f"  {desc}")

        subtotal = base_price + addons_total

        # 3. Hitung Diskon
        discount_amount = 0.0
        if discount_percent > 0:
            pct = min(100.0, max(0.0, discount_percent))
            discount_amount += subtotal * (pct / 100.0)
        if discount_flat > 0:
            discount_amount += discount_flat
        discount_amount = min(subtotal, discount_amount)  # Diskon tidak boleh melebihi subtotal

        if discount_amount > 0:
            breakdown_lines.append(f"- Diskon: -{format_currency(discount_amount)}")

        taxable_amount = max(0.0, subtotal - discount_amount)

        # 4. Hitung Pajak
        tax_amount = 0.0
        if self.tax_percentage > 0:
            tax_amount = taxable_amount * (self.tax_percentage / 100.0)
            breakdown_lines.append(f"+ Pajak ({self.tax_percentage}%): {format_currency(tax_amount)}")

        # 5. Biaya Layanan
        service_fee = self.service_fee
        if service_fee > 0:
            breakdown_lines.append(f"+ Biaya Layanan: {format_currency(service_fee)}")

        # 6. Total Sebelum Pembulatan
        raw_total = taxable_amount + tax_amount + service_fee

        # Diberlakukan batas transaksi minimum usaha jika ada
        if self.min_transaction_amount > 0 and raw_total < self.min_transaction_amount:
            raw_total = self.min_transaction_amount
            breakdown_lines.append(f"* Penyesuaian batas transaksi minimum: {format_currency(self.min_transaction_amount)}")

        # 7. Pembulatan Akhir
        final_total, rounding_adjustment = self._apply_rounding(raw_total, self.rounding_method)
        if rounding_adjustment != 0:
            sign = "+" if rounding_adjustment > 0 else "-"
            breakdown_lines.append(
                f"  Penyesuaian Pembulatan ({self.rounding_method}): {sign}{format_currency(abs(rounding_adjustment))}"
            )

        return CalculationResult(
            item_id=item.id,
            item_name=item.name,
            pricing_type=item.pricing_type,
            measurement=meas,
            unit_label=self.unit_label,
            base_price=round(base_price, 2),
            applied_min_price=applied_min_price,
            addons_details=addons_details,
            addons_total=round(addons_total, 2),
            subtotal=round(subtotal, 2),
            discount_amount=round(discount_amount, 2),
            tax_amount=round(tax_amount, 2),
            service_fee=round(service_fee, 2),
            rounding_adjustment=round(rounding_adjustment, 2),
            final_total=round(final_total, 2),
            formatted_final_total=format_currency(final_total),
            breakdown_lines=breakdown_lines,
        )

    def _calculate_base_price(self, item: PricingItem, measurement: float) -> Tuple[float, bool]:
        """Menghitung harga dasar sesuai tipe harga produk."""
        price = 0.0
        applied_min = False

        if item.pricing_type in ("weight", "quantity"):
            # Jika produk memiliki batas pengukuran minimum tersendiri
            effective_meas = max(measurement, item.min_measurement)
            price = effective_meas * item.price_per_unit

        elif item.pricing_type == "flat":
            price = item.price_per_unit

        elif item.pricing_type == "tiered":
            price = self._calculate_tiered_price(item.tiers, measurement, item.price_per_unit)

        else:
            price = measurement * item.price_per_unit

        # Terapkan harga minimum order jika harga terhitung lebih kecil
        if item.min_order_price > 0 and price < item.min_order_price:
            price = item.min_order_price
            applied_min = True

        return price, applied_min

    def _calculate_tiered_price(
        self,
        tiers: List[Dict[str, Any]],
        measurement: float,
        default_rate: float,
    ) -> float:
        """
        Menghitung tarif bertingkat secara fleksibel.
        Contoh skema tiers:
        [
          {"up_to": 3.0, "flat_rate": 20000},
          {"up_to": 10.0, "rate_per_unit": 6000},
          {"up_to": null, "rate_per_unit": 5000}
        ]
        """
        if not tiers:
            return measurement * default_rate

        total = 0.0
        remaining = measurement
        last_threshold = 0.0

        for tier in tiers:
            up_to = tier.get("up_to")
            flat_rate = tier.get("flat_rate")
            rate_per_unit = tier.get("rate_per_unit")

            if up_to is not None:
                tier_span = float(up_to) - last_threshold
                if remaining <= 0:
                    break

                applicable = min(remaining, tier_span)
                if flat_rate is not None and applicable > 0:
                    total += float(flat_rate)
                elif rate_per_unit is not None:
                    total += applicable * float(rate_per_unit)

                remaining -= applicable
                last_threshold = float(up_to)
            else:
                # Tier tertinggi tanpa batas atas (up_to: null / inf)
                if remaining > 0:
                    rate = float(rate_per_unit if rate_per_unit is not None else default_rate)
                    total += remaining * rate
                    remaining = 0.0

        return total

    @staticmethod
    def _apply_rounding(amount: float, method: str) -> Tuple[float, float]:
        """
        Menerapkan metode pembulatan nominal uang tunai / digital.
        Mengembalikan: (total_setelah_pembulatan, nilai_penyesuaian).
        """
        if method == "round_up_100":
            rounded = math.ceil(amount / 100.0) * 100.0
        elif method == "round_nearest_500":
            rounded = round(amount / 500.0) * 500.0
        elif method == "round_nearest_1000":
            rounded = round(amount / 1000.0) * 1000.0
        else:  # "none"
            rounded = round(amount)

        adjustment = rounded - amount
        return float(rounded), float(adjustment)
