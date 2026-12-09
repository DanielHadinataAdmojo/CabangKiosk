"""
CabangKiosk - Unit & Integration Test Suite for Step 3
Menguji:
1. Template kosongan (blank_template.json) netral & terstruktur.
2. Pengelola & validator konfigurasi ramah awam (template_manager.py & settings.py).
3. Mesin kalkulasi harga modular bebas GUI (core/pricing_engine.py).
4. Verifikasi bahwa tidak ada modul GUI (tkinter/customtkinter) yang diimpor ke core.
5. Verifikasi bahwa database lama tidak tersentuh.
"""

import copy
import json
import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from config.template_manager import (
    load_blank_template,
    load_active_config,
    save_active_config,
    reset_to_blank,
    validate_template_config,
    is_business_configured,
)
from core.pricing_engine import (
    PricingEngine,
    format_currency,
)


class TestStep3TemplateManager(unittest.TestCase):
    """Pengujian modul konfigurasi dan template kosongan."""

    def setUp(self):
        # Simpan cadangan active_config.json jika sudah ada sebelum pengujian
        self.active_cfg_path = settings.ACTIVE_CONFIG_PATH
        self.backup_cfg = None
        if self.active_cfg_path.exists():
            self.backup_cfg = self.active_cfg_path.read_text(encoding="utf-8")

    def tearDown(self):
        # Kembalikan file active_config.json seperti semula setelah pengujian
        if self.backup_cfg is not None:
            self.active_cfg_path.write_text(self.backup_cfg, encoding="utf-8")
        elif self.active_cfg_path.exists():
            self.active_cfg_path.unlink()

    def test_01_blank_template_is_neutral_and_empty(self):
        """Memastikan blank_template.json bersih dari penguncian domain bisnis tertentu."""
        blank = load_blank_template()
        self.assertIsInstance(blank, dict)
        self.assertEqual(blank["business"]["name"], "", "Nama usaha di blank template harus kosong.")
        self.assertEqual(len(blank["catalog"]), 0, "Katalog di blank template harus kosong.")
        self.assertEqual(len(blank["addons"]), 0, "Addons di blank template harus kosong.")

        # Tidak boleh memuat preset kata kunci bisnis lama
        content_str = json.dumps(blank)
        self.assertNotIn("cucian", content_str.lower())
        self.assertNotIn("laundry", content_str.lower())
        self.assertNotIn("setrika", content_str.lower())
        self.assertNotIn("aroma", content_str.lower())

    def test_02_validation_gaptek_friendly_messages(self):
        """Memastikan validasi memberikan pesan error dalam Bahasa Indonesia yang ramah pengguna awam."""
        # 1. Template kosong tidak boleh lolos jika require_configured=True
        blank = load_blank_template()
        is_valid, errors = validate_template_config(blank, require_configured=True)
        self.assertFalse(is_valid)
        self.assertTrue(any("Nama usaha wajib diisi" in e for e in errors))
        self.assertTrue(any("Katalog produk/layanan masih kosong" in e for e in errors))

        # 2. Harga negatif
        bad_cfg = copy.deepcopy(blank)
        bad_cfg["business"]["name"] = "Toko Sukses"
        bad_cfg["catalog"] = [{
            "id": "PROD-01",
            "name": "Barang A",
            "pricing_type": "quantity",
            "price_per_unit": -5000,
        }]
        is_valid, errors = validate_template_config(bad_cfg, require_configured=True)
        self.assertFalse(is_valid)
        self.assertTrue(any("tidak boleh bernilai negatif" in e for e in errors))

        # 3. ID produk duplikat
        bad_cfg["catalog"].append({
            "id": "PROD-01",
            "name": "Barang B",
            "pricing_type": "quantity",
            "price_per_unit": 10000,
        })
        is_valid, errors = validate_template_config(bad_cfg)
        self.assertFalse(is_valid)
        self.assertTrue(any("duplikat" in e for e in errors))

    def test_03_save_and_reset_to_blank(self):
        """Memastikan alur penyimpanan konfigurasi aktif dan fungsi reset ke template kosong berjalan mulus."""
        custom_cfg = copy.deepcopy(load_blank_template())
        custom_cfg["business"]["name"] = "Kios Kopi Modern"
        custom_cfg["catalog"] = [{
            "id": "KOP-01",
            "name": "Kopi Susu Gula Aren",
            "pricing_type": "quantity",
            "price_per_unit": 18000,
            "is_active": True,
        }]

        # Simpan konfigurasi
        success, messages = save_active_config(custom_cfg)
        self.assertTrue(success, f"Gagal menyimpan active_config: {messages}")
        self.assertTrue(self.active_cfg_path.exists())

        # Muat kembali
        loaded = load_active_config()
        self.assertEqual(loaded["business"]["name"], "Kios Kopi Modern")
        self.assertTrue(is_business_configured(loaded))

        # Reset ke template kosong
        reset_ok, reset_msg = reset_to_blank()
        self.assertTrue(reset_ok)
        reloaded = load_active_config()
        self.assertEqual(reloaded["business"]["name"], "")
        self.assertEqual(len(reloaded["catalog"]), 0)
        self.assertFalse(is_business_configured(reloaded))


class TestStep3PricingEngine(unittest.TestCase):
    """Pengujian logika bisnis mesin kalkulasi tarif (core/pricing_engine.py)."""

    def test_01_no_gui_dependencies_in_core(self):
        """Memastikan core/pricing_engine.py dan modul core tidak mengimpor modul GUI."""
        import core.pricing_engine as pe_mod
        mod_vars = dir(pe_mod)
        self.assertNotIn("tkinter", mod_vars)
        self.assertNotIn("customtkinter", mod_vars)

        # Periksa tidak ada statement import GUI di dalam kode sumber
        pe_path = PROJECT_ROOT / "core" / "pricing_engine.py"
        source_code = pe_path.read_text(encoding="utf-8")
        self.assertNotIn("import tkinter", source_code)
        self.assertNotIn("import customtkinter", source_code)
        self.assertNotIn("from tkinter", source_code)
        self.assertNotIn("from customtkinter", source_code)

    def test_02_weight_based_pricing(self):
        """Uji perhitungan berbasis berat (weight/kg/gram) termasuk batas minimum order."""
        engine = PricingEngine({
            "unit_settings": {"primary_unit": "kg", "unit_label": "Kg"},
            "catalog": [
                {
                    "id": "BUAH-01",
                    "name": "Apel Fuji",
                    "pricing_type": "weight",
                    "price_per_unit": 30000,  # Rp 30.000 / kg
                    "min_order_price": 15000,  # Min order Rp 15.000
                }
            ],
            "pricing_rules": {"rounding_method": "none"},
        })

        # Kasus normal: 2.5 kg x 30.000 = Rp 75.000
        res = engine.calculate("BUAH-01", measurement=2.5)
        self.assertEqual(res.base_price, 75000)
        self.assertEqual(res.final_total, 75000)
        self.assertFalse(res.applied_min_price)

        # Kasus di bawah minimum order: 0.2 kg x 30.000 = Rp 6.000 -> harus disesuaikan ke min_order_price Rp 15.000
        res_min = engine.calculate("BUAH-01", measurement=0.2)
        self.assertEqual(res_min.base_price, 15000)
        self.assertTrue(res_min.applied_min_price)
        self.assertEqual(res_min.final_total, 15000)

    def test_03_quantity_and_flat_pricing(self):
        """Uji perhitungan berbasis kuantitas (item/pcs) dan tarif flat."""
        engine = PricingEngine({
            "unit_settings": {"primary_unit": "pcs", "unit_label": "Pcs"},
            "catalog": [
                {
                    "id": "FOOD-01",
                    "name": "Nasi Kotak Spesial",
                    "pricing_type": "quantity",
                    "price_per_unit": 25000,
                },
                {
                    "id": "SERV-FLAT",
                    "name": "Biaya Parkir Kunjungan",
                    "pricing_type": "flat",
                    "price_per_unit": 5000,
                },
            ],
            "pricing_rules": {"rounding_method": "none"},
        })

        # Kuantitas: 4 pcs x 25.000 = 100.000
        res_qty = engine.calculate("FOOD-01", measurement=4)
        self.assertEqual(res_qty.final_total, 100000)

        # Flat: berapapun kuantitasnya, tarif tetap 5.000
        res_flat = engine.calculate("SERV-FLAT", measurement=10)
        self.assertEqual(res_flat.final_total, 5000)

    def test_04_tiered_pricing(self):
        """Uji perhitungan tarif bertingkat (tiered pricing)."""
        # Skema: s.d 3 kg tarif flat Rp 20.000, setiap kg berikutnya Rp 6.000/kg
        engine = PricingEngine({
            "unit_settings": {"primary_unit": "kg", "unit_label": "Kg"},
            "catalog": [
                {
                    "id": "TIER-01",
                    "name": "Paket Grosir Sayur",
                    "pricing_type": "tiered",
                    "price_per_unit": 6000,
                    "tiers": [
                        {"up_to": 3.0, "flat_rate": 20000},
                        {"up_to": None, "rate_per_unit": 6000},
                    ],
                }
            ],
            "pricing_rules": {"rounding_method": "none"},
        })

        # 2 kg (masuk tier 1 flat) -> Rp 20.000
        res_t1 = engine.calculate("TIER-01", measurement=2.0)
        self.assertEqual(res_t1.final_total, 20000)

        # 5 kg (tier 1 Rp 20.000 + 2 kg x Rp 6.000 = Rp 32.000)
        res_t2 = engine.calculate("TIER-01", measurement=5.0)
        self.assertEqual(res_t2.final_total, 32000)

    def test_05_addons_discounts_tax_and_rounding(self):
        """Uji opsi tambahan (addons), diskon komposit, pajak, dan pembulatan."""
        engine = PricingEngine({
            "unit_settings": {"primary_unit": "porsi", "unit_label": "Porsi"},
            "catalog": [
                {
                    "id": "FOOD-02",
                    "name": "Bakso Super",
                    "pricing_type": "quantity",
                    "price_per_unit": 20000,
                }
            ],
            "addons": [
                {"id": "TOP-01", "name": "Pangsit Goreng", "extra_price": 3000, "price_type": "flat"},
                {"id": "TOP-02", "name": "Ekstra Daging", "extra_price": 5000, "price_type": "per_unit"},
            ],
            "pricing_rules": {
                "tax_percentage": 10.0,  # 10%
                "service_fee": 1500,     # Rp 1.500
                "rounding_method": "round_up_100",
            },
        })

        # 2 Porsi x 20.000 = 40.000
        # Addon 1 (flat): 3.000
        # Addon 2 (per_unit): 5.000 x 2 = 10.000
        # Subtotal: 40.000 + 3.000 + 10.000 = 53.000
        # Diskon 10%: 5.300 -> Taxable: 47.700
        # Pajak 10%: 4.770
        # Service fee: 1.500
        # Total sebelum pembulatan: 47.700 + 4.770 + 1.500 = 53.970
        # Pembulatan round_up_100: 54.000
        res = engine.calculate(
            "FOOD-02",
            measurement=2,
            selected_addon_ids=["TOP-01", "TOP-02"],
            discount_percent=10.0,
        )

        self.assertEqual(res.base_price, 40000)
        self.assertEqual(res.addons_total, 13000)
        self.assertEqual(res.subtotal, 53000)
        self.assertEqual(res.discount_amount, 5300)
        self.assertEqual(res.tax_amount, 4770)
        self.assertEqual(res.service_fee, 1500)
        self.assertEqual(res.final_total, 54000)
        self.assertEqual(res.formatted_final_total, "Rp 54.000")
        self.assertGreater(len(res.breakdown_lines), 3)

    def test_06_format_currency_helper(self):
        """Memastikan fungsi format_currency bekerja akurat."""
        self.assertEqual(format_currency(0), "Rp 0")
        self.assertEqual(format_currency(15000), "Rp 15.000")
        self.assertEqual(format_currency(1250500), "Rp 1.250.500")


class TestDatabaseSafetyStep3(unittest.TestCase):
    """Memastikan tidak ada mutasi pada database lama selama eksekusi Step 3 (opsional via LEGACY_DB_PATH)."""

    def test_old_database_remains_untouched(self):
        legacy_env = os.getenv("LEGACY_DB_PATH", "").strip()
        if not legacy_env:
            return
        old_db = Path(legacy_env)
        if old_db.exists():
            import sqlite3
            conn = sqlite3.connect(f"file:{old_db}?mode=ro", uri=True)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM transactions;")
            count = cur.fetchone()[0]
            conn.close()
            self.assertEqual(count, 123, "Database lama termodifikasi oleh pengujian Step 3!")


if __name__ == "__main__":
    unittest.main()
