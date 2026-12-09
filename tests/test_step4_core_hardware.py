"""
CabangKiosk - Automated Unit & Integration Test Suite for Step 4
Menguji:
1. core/database.py: Offline-first SQLite, Zero auto-seeding, WIB timezone, metadata persistence, order & customer CRUD.
2. core/sync.py: Status sinkronisasi, penanganan mode offline/lokal tanpa cloud.
3. core/order_service.py: Siklus hidup order (pending -> settlement/cancel), integrasi PricingEngine, penomoran dinamis.
4. core/receipt_builder.py: Generator struk thermal 58mm/80mm dinamis, arsip file digital, ESC/POS bytes.
5. hardware/scale_reader.py: Persistensi scale_multiplier, Virtual Mock Scale, tare, parser serial.
6. hardware/printer.py: Virtual Mock Spooler, fail-soft printing, arsip digital.
7. hardware/payment.py: Virtual Mock Midtrans QRIS, simulasi bayar lunas instan, integrasi DB.
8. Larangan Mutlak GUI: Memastikan folder core/ dan hardware/ bersih dari import tkinter/customtkinter.
9. Integritas Database Lama: Memastikan database BigKlin lama tidak disentuh/dimodifikasi.
"""

from __future__ import annotations

import os
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from config.template_manager import save_active_config, load_blank_template
from core.database import DatabaseManager, now_wib, now_wib_iso
from core.sync import SyncManager
from core.order_service import OrderService
from core.receipt_builder import ReceiptBuilder
from hardware.scale_reader import ScaleReader
from hardware.printer import ThermalPrinter
from hardware.payment import PaymentGateway

LEGACY_DB_ENV_KEY = "LEGACY_DB_PATH"


class TestStep4DatabaseAndSync(unittest.TestCase):
    """Pengujian modul database offline-first dan sinkronisasi."""

    def setUp(self):
        self.test_db = DatabaseManager(":memory:")
        self.sync_mgr = SyncManager(self.test_db)

    def tearDown(self):
        self.test_db.close()

    def test_01_zero_auto_seeding_guarantee(self):
        """Memastikan database baru bersih tanpa data bawaan atau preset domain laundry."""
        cur = self.test_db.sqlite_conn.cursor()
        cur.execute("SELECT COUNT(*) AS cnt FROM customers;")
        self.assertEqual(cur.fetchone()["cnt"], 0, "Tabel customers harus kosong saat inisialisasi awal.")

        cur.execute("SELECT COUNT(*) AS cnt FROM catalog_items;")
        self.assertEqual(cur.fetchone()["cnt"], 0, "Tabel catalog_items harus kosong (DILARANG auto-seeding).")

        cur.execute("SELECT COUNT(*) AS cnt FROM addons;")
        self.assertEqual(cur.fetchone()["cnt"], 0, "Tabel addons harus kosong (DILARANG auto-seeding).")

        cur.execute("SELECT COUNT(*) AS cnt FROM orders;")
        self.assertEqual(cur.fetchone()["cnt"], 0, "Tabel orders harus kosong saat inisialisasi awal.")
        cur.close()

    def test_02_timezone_wib_consistency(self):
        """Memastikan fungsi waktu menggunakan WIB (+7) secara konsisten."""
        t_wib = now_wib()
        self.assertIsInstance(t_wib, datetime)
        iso_str = now_wib_iso()
        self.assertEqual(len(iso_str), 19, "Format waktu ISO WIB harus 'YYYY-MM-DD HH:MM:SS'")

    def test_03_customer_crud(self):
        """Menguji simpan dan cari pelanggan secara offline."""
        ok, cust_id = self.test_db.save_customer("081234567890", "Budi Santoso", "Jl. Merdeka No. 10")
        self.assertTrue(ok)
        self.assertGreater(cust_id, 0)

        cust = self.test_db.get_customer_by_phone("081234567890")
        self.assertIsNotNone(cust)
        self.assertEqual(cust["name"], "Budi Santoso")

        # Update pelanggan yang sama
        ok_upd, _ = self.test_db.save_customer("081234567890", "Budi S. Updated")
        self.assertTrue(ok_upd)
        cust_upd = self.test_db.get_customer_by_phone("081234567890")
        self.assertEqual(cust_upd["name"], "Budi S. Updated")

    def test_04_metadata_persistence(self):
        """Menguji penyimpanan pasangan key-value metadata sistem."""
        self.test_db.set_metadata("test_key", "test_val_123")
        val = self.test_db.get_metadata("test_key")
        self.assertEqual(val, "test_val_123")

        # Update metadata yang sama
        self.test_db.set_metadata("test_key", "test_val_updated")
        self.assertEqual(self.test_db.get_metadata("test_key"), "test_val_updated")

    def test_05_admin_user_auth(self):
        """Menguji pembuatan dan otentikasi admin default."""
        self.test_db.ensure_default_admin("admin", "admin123")
        ok_login, user_info = self.test_db.verify_admin_login("admin", "admin123")
        self.assertTrue(ok_login)
        self.assertEqual(user_info["username"], "admin")

        # Password salah
        fail_login, _ = self.test_db.verify_admin_login("admin", "wrong_password")
        self.assertFalse(fail_login)

    def test_06_sync_status_local_only(self):
        """Memastikan modul sync melaporkan status LOCAL_ONLY dengan aman saat cloud kosong."""
        res = self.sync_mgr.sync_all()
        self.assertTrue(res["success"])
        self.assertEqual(res["mode"], "LOCAL_ONLY")


class TestStep4OrderAndReceipt(unittest.TestCase):
    """Pengujian layanan order netral dan pembangun struk thermal."""

    def setUp(self):
        self.test_db = DatabaseManager(":memory:")
        self.order_svc = OrderService(self.test_db)

        self.orig_active_cfg = None
        if settings.ACTIVE_CONFIG_PATH.exists():
            self.orig_active_cfg = settings.ACTIVE_CONFIG_PATH.read_text(encoding="utf-8")

        mock_config = load_blank_template()
        mock_config["business"] = {
            "name": "Kios Segar Mandiri",
            "tagline": "Pusat Buah & Sayur Berkualitas",
            "address": "Jl. Segar Selalu No. 45",
            "phone": "081987654321",
            "footer_note": "Segar Setiap Hari",
        }
        mock_config["unit_settings"] = {
            "primary_unit": "kg",
            "unit_label": "Kg",
            "requires_scale": True,
            "min_measurement": 0.5,
            "step_measurement": 0.1,
            "precision": 2,
        }
        mock_config["catalog"] = [
            {
                "id": "ITEM-APEL",
                "name": "Apel Fuji Super",
                "pricing_type": "weight",
                "price_per_unit": 35000.0,
                "min_order_price": 0.0,
                "min_measurement": 0.5,
                "is_active": True,
            }
        ]
        mock_config["addons"] = [
            {
                "id": "ADD-KARDUS",
                "name": "Kotak Kardus Premium",
                "extra_price": 5000.0,
                "price_type": "flat",
                "is_active": True,
            }
        ]
        save_active_config(mock_config, force=True)
        self.receipt_bld = ReceiptBuilder(paper_width_mm=58, config_data=mock_config)

    def tearDown(self):
        self.test_db.close()
        if self.orig_active_cfg:
            settings.ACTIVE_CONFIG_PATH.write_text(self.orig_active_cfg, encoding="utf-8")
        elif settings.ACTIVE_CONFIG_PATH.exists():
            settings.ACTIVE_CONFIG_PATH.unlink()

    def test_01_create_pending_order_and_pricing(self):
        """Membuat order PENDING dengan perhitungan harga dinamis via PricingEngine."""
        ok, order, msg = self.order_svc.create_pending_order(
            customer_phone="085512345678",
            customer_name="Siti Aminah",
            item_id="ITEM-APEL",
            measurement=2.0,  # 2.0 kg x Rp 35.000 = Rp 70.000
            selected_addon_ids=["ADD-KARDUS"],  # + Rp 5.000
            payment_method="QRIS",
        )
        self.assertTrue(ok, f"Gagal membuat order: {msg}")
        self.assertIsNotNone(order)
        self.assertEqual(order["payment_status"], "PENDING")
        self.assertEqual(order["total_price"], 75000.0)
        self.assertEqual(order["unit_label"], "Kg")
        self.assertTrue(order["order_no"].startswith("KSM-") or order["order_no"].startswith("KIO-") or "ORD-" in order["order_no"])

    def test_02_order_lifecycle_complete_and_cancel(self):
        """Menguji transisi status order: PENDING -> SETTLEMENT dan PENDING -> CANCELLED."""
        # 1. Order lunas
        ok, order, _ = self.order_svc.create_pending_order(
            customer_phone="085500000001",
            customer_name="Pembeli 1",
            item_id="ITEM-APEL",
            measurement=1.0,
        )
        ord_no = order["order_no"]
        comp_ok, comp_msg = self.order_svc.complete_order(ord_no, payment_ref_id="REF-12345")
        self.assertTrue(comp_ok)
        updated = self.order_svc.get_order_details(ord_no)
        self.assertEqual(updated["payment_status"], "SETTLEMENT")
        self.assertEqual(updated["payment_ref_id"], "REF-12345")

        # 2. Order batal
        ok2, order2, _ = self.order_svc.create_pending_order(
            customer_phone="085500000002",
            customer_name="Pembeli 2",
            item_id="ITEM-APEL",
            measurement=1.5,
        )
        ord_no2 = order2["order_no"]
        canc_ok, _ = self.order_svc.cancel_order(ord_no2, reason="Batal atas permintaan pelanggan")
        self.assertTrue(canc_ok)
        updated2 = self.order_svc.get_order_details(ord_no2)
        self.assertEqual(updated2["payment_status"], "CANCELLED")

    def test_03_receipt_builder_formatting_and_digital_archive(self):
        """Menguji pembuatan teks struk 58mm dinamis dan penyimpanan file digital."""
        sample_order = {
            "order_no": "KSM-20261130-1001",
            "customer_name": "Siti Aminah",
            "customer_phone": "085512345678",
            "item_name": "Apel Fuji Super",
            "measurement": 2.0,
            "unit_label": "Kg",
            "base_price": 70000.0,
            "addons_details": [{"name": "Kotak Kardus Premium", "calculated_price": 5000.0}],
            "subtotal": 75000.0,
            "total_price": 75000.0,
            "payment_method": "QRIS",
            "payment_status": "SETTLEMENT",
            "payment_ref_id": "MID-998877",
            "created_at": "2026-11-30 11:30:00",
        }
        text_receipt = self.receipt_bld.build_text_receipt(sample_order)
        self.assertIn("KIOS SEGAR MANDIRI", text_receipt)
        self.assertIn("Apel Fuji Super", text_receipt)
        self.assertIn("2 Kg", text_receipt)
        self.assertIn("Kotak Kardus Premium", text_receipt)
        self.assertIn("Rp 75.000", text_receipt)
        self.assertIn("LUNAS", text_receipt)

        # Periksa ESC/POS byte generator
        escpos_bytes = self.receipt_bld.build_escpos_bytes(sample_order)
        self.assertIsInstance(escpos_bytes, bytes)
        self.assertGreater(len(escpos_bytes), 50)

        # Periksa penyimpanan arsip file digital
        save_ok, file_path = self.receipt_bld.save_digital_receipt(sample_order)
        self.assertTrue(save_ok)
        self.assertTrue(file_path.exists())
        file_content = file_path.read_text(encoding="utf-8")
        self.assertIn("KSM-20261130-1001", file_content)


class TestStep4HardwareLayer(unittest.TestCase):
    """Pengujian lapisan kontrol hardware dengan dukungan Virtual Mock Mode."""

    def setUp(self):
        self.test_db = DatabaseManager(":memory:")
        self.scale = ScaleReader(self.test_db)
        self.printer = ThermalPrinter()
        self.payment = PaymentGateway()

    def tearDown(self):
        self.test_db.close()
        self.scale.stop()

    def test_01_scale_multiplier_persistence(self):
        """Memastikan faktor pengali kalibrasi timbangan tersimpan persisten ke metadata database."""
        self.scale.last_gross_raw = 6.68
        self.scale.tare_offset = 0.0
        ok, mult, msg = self.scale.calibrate_with_reference(0.60)
        self.assertTrue(ok)
        self.assertAlmostEqual(mult, 0.08982, places=3)

        scale_inst2 = ScaleReader(self.test_db)
        self.assertAlmostEqual(scale_inst2.scale_multiplier, mult, places=4)
        self.assertEqual(scale_inst2.multiplier_source, "CALIBRATED")

    def test_02_virtual_mock_scale_and_tare(self):
        """Menguji Virtual Mock Scale untuk simulasi penimbangan dan tara."""
        received_weights = []

        def on_weight(w, stable):
            received_weights.append((w, stable))

        self.scale.add_weight_listener(on_weight)
        self.scale.set_simulated_weight(4.75, is_stable=True)

        self.assertEqual(self.scale.get_weight(), 4.75)
        self.assertTrue(self.scale.is_stable)
        self.assertGreater(len(received_weights), 0)

        self.scale.tare()
        self.assertEqual(self.scale.get_weight(), 0.0)

    def test_03_scale_serial_parser_multi_formats(self):
        """Menguji fleksibilitas ekstraksi pembacaan mikrokontroler dari berbagai format string."""
        cases = [
            ("KG:3.25|RAW:9876|PIN:18,19", 3.25),
            ('{"weight": 5.50, "unit": "kg"}', 5.50),
            ('{"weight": 750, "unit": "g"}', 0.75),
            ("BERAT: 1.80 kg", 1.80),
            ("2.45", 2.45),
            ("ets Jan  8 2013,rst cause:2, boot mode:(3,7)", None),
        ]
        for raw_str, expected in cases:
            res = self.scale.parse_weight_string(raw_str)
            if expected is None:
                self.assertIsNone(res, f"Boot log '{raw_str}' harus diabaikan.")
            else:
                self.assertIsNotNone(res, f"Gagal mengekstrak '{raw_str}'")
                self.assertAlmostEqual(res, expected, places=2)

    def test_04_virtual_mock_printer_spooler(self):
        """Memastikan Virtual Mock Printer menangkap pekerjaan cetak ke antrean memori tanpa error."""
        self.printer.clear_mock_queue()
        order_dict = {
            "order_no": "TEST-PRT-001",
            "customer_name": "Anto",
            "item_name": "Paket Percobaan",
            "measurement": 1.0,
            "unit_label": "Item",
            "total_price": 25000.0,
            "payment_status": "SETTLEMENT",
        }
        ok, msg = self.printer.print_receipt(order_dict)
        self.assertTrue(ok)
        queue = self.printer.get_mock_queue()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["order_no"], "TEST-PRT-001")
        self.assertIn("TEST-PRT-001", self.printer.get_last_printed_receipt())

    def test_05_virtual_mock_payment_qris_and_simulation(self):
        """Menguji Virtual Mock Payment Midtrans: QRIS generation, polling, dan instant settlement."""
        order_id = "TEST-PAY-999"
        gross_amount = 50000.0

        # 1. Charge QRIS Mock
        charge_res = self.payment.charge_qris(
            order_id=order_id,
            gross_amount=gross_amount,
            customer_name="Bambang",
            customer_phone="081299998888",
        )
        self.assertTrue(charge_res["success"])
        self.assertTrue(charge_res["is_mock"])
        self.assertIn("MOCK", charge_res["qr_string"])
        self.assertEqual(charge_res["transaction_status"], "pending")

        # 2. Check Status
        status_res = self.payment.check_status(order_id)
        self.assertTrue(status_res["success"])
        self.assertEqual(status_res["transaction_status"], "pending")
        self.assertFalse(status_res["is_settled"])

        # 3. Instant Settlement Simulation
        sim_ok, sim_msg = self.payment.simulate_payment_success(order_id)
        self.assertTrue(sim_ok)

        # 4. Check Status setelah settlement
        status_settled = self.payment.check_status(order_id)
        self.assertTrue(status_settled["is_settled"])
        self.assertEqual(status_settled["transaction_status"], "settlement")


class TestStep4HygieneAndGuarantees(unittest.TestCase):
    """Pengujian kepatuhan aturan AGENTS.md."""

    def test_01_no_gui_imports_in_core_and_hardware(self):
        """Memastikan tidak ada import tkinter / customtkinter di folder core/ dan hardware/."""
        gui_keywords = ["customtkinter", "tkinter", "ttk"]
        checked_dirs = [PROJECT_ROOT / "core", PROJECT_ROOT / "hardware"]

        violations = []
        for d in checked_dirs:
            for py_file in d.glob("*.py"):
                content = py_file.read_text(encoding="utf-8")
                for line_no, line in enumerate(content.splitlines(), start=1):
                    clean_line = line.strip()
                    if clean_line.startswith("#"):
                        continue
                    if clean_line.startswith("import ") or clean_line.startswith("from "):
                        for kw in gui_keywords:
                            if re.search(r"\b" + re.escape(kw) + r"\b", clean_line):
                                violations.append(f"{py_file.name}:{line_no} -> '{line}'")

        self.assertEqual(len(violations), 0, f"Ditemukan import GUI terlarang:\n" + "\n".join(violations))

    def test_02_old_database_remains_unmodified(self):
        """Memastikan database lama (opsional via LEGACY_DB_PATH) tidak diubah atau berkurang."""
        legacy_env = os.getenv(LEGACY_DB_ENV_KEY, "").strip()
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
            self.assertEqual(count, 123, "Integritas database lama terganggu!")


if __name__ == "__main__":
    unittest.main()
