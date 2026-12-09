"""
CabangKiosk - Automated UI Architecture, Dynamic Config & Virtual Mock Tests (Step 5)
Memverifikasi kepatuhan penuh terhadap AGENTS.md:
1. Pemisahan Lapisan Arsitektur: DILARANG ada import SQL (sqlite3/pymysql/mysql),
   query SQL mentah, atau import driver hardware (serial/win32print) di folder ui/.
2. Netralitas Domain: DILARANG mengunci istilah bisnis tunggal (laundry/frozen food/bigklin) di ui/.
3. Alur End-to-End UI + Virtual Mock Mode secara terisolasi (SQLite :memory:):
   - Tampilan onboarding saat konfigurasi masih berupa template kosong.
   - Pengaturan usaha, satuan, katalog, & opsi tambahan lewat AdminPanelWindow (tanpa edit JSON).
   - Pembaruan dinamis layar CustomerKioskApp sesuai konfigurasi aktif.
   - Simulasi timbangan virtual (MockScaleBar / ScaleReader), estimasi harga real-time,
     pembuatan order, simulasi pembayaran QRIS lunas instan, dan pratinjau struk virtual.
   - Fungsi Reset ke Template Kosong dari AdminPanelWindow.
4. Integritas Database Lama: memastikan bigklin_local.db lama tetap utuh tanpa perubahan.
"""

from __future__ import annotations

import gc
import os
import re
import sys
import tkinter as tk
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from config.template_manager import is_business_configured, load_active_config, reset_to_blank
from core.database import DatabaseManager
from core.order_service import OrderService
from core.sync import SyncManager
from hardware.payment import PaymentGateway
from hardware.printer import ThermalPrinter
from hardware.scale_reader import ScaleReader
from ui.admin_panel import (
    PRICING_CODE_TO_LABEL,
    format_tiers_text,
    parse_tiers_text,
)
from ui.customer_kiosk import CustomerKioskApp

LEGACY_DB_ENV_KEY = "LEGACY_DB_PATH"


class TestStep5ArchitectureRules(unittest.TestCase):
    """Memastikan folder ui/ mematuhi batasan arsitektur & netralitas bisnis di AGENTS.md."""

    def _iter_ui_files(self):
        ui_dir = PROJECT_ROOT / "ui"
        return sorted(ui_dir.rglob("*.py"))

    def test_01_no_direct_sql_or_hardware_driver_imports_in_ui(self):
        """Folder ui/ dilarang mengimpor sqlite3, pymysql, mysql, serial, atau win32print."""
        forbidden_imports = ["sqlite3", "pymysql", "mysql", "serial", "win32print"]
        violations = []

        for py_file in self._iter_ui_files():
            content = py_file.read_text(encoding="utf-8")
            for line_no, line in enumerate(content.splitlines(), start=1):
                clean = line.strip()
                if clean.startswith("#"):
                    continue
                if clean.startswith("import ") or clean.startswith("from "):
                    for mod in forbidden_imports:
                        if re.search(r"\b" + re.escape(mod) + r"\b", clean):
                            violations.append(f"{py_file.relative_to(PROJECT_ROOT)}:{line_no} -> {clean}")

        self.assertEqual(len(violations), 0, "Ditemukan import terlarang di folder ui/:\n" + "\n".join(violations))

    def test_02_no_raw_sql_queries_in_ui(self):
        """Folder ui/ dilarang memuat query SQL langsung."""
        sql_patterns = [
            r"\bSELECT\s+.+\s+FROM\b",
            r"\bINSERT\s+INTO\b",
            r"\bUPDATE\s+\w+\s+SET\b",
            r"\bDELETE\s+FROM\b",
            r"\bCREATE\s+TABLE\b",
        ]
        violations = []

        for py_file in self._iter_ui_files():
            content = py_file.read_text(encoding="utf-8")
            for pat in sql_patterns:
                if re.search(pat, content, re.IGNORECASE):
                    violations.append(f"{py_file.relative_to(PROJECT_ROOT)} cocok pola SQL '{pat}'")

        self.assertEqual(len(violations), 0, "Ditemukan query SQL langsung di ui/:\n" + "\n".join(violations))

    def test_03_domain_neutrality_in_ui(self):
        """Folder ui/ dilarang mengunci istilah domain bisnis tertentu."""
        locked_terms = ["laundry", "cucian", "setrika", "pewangi", "frozen food", "bigklin"]
        violations = []

        for py_file in self._iter_ui_files():
            content = py_file.read_text(encoding="utf-8").lower()
            for term in locked_terms:
                if term in content:
                    violations.append(f"{py_file.relative_to(PROJECT_ROOT)} mengandung istilah terkunci '{term}'")

        self.assertEqual(len(violations), 0, "Ditemukan istilah domain terkunci di ui/:\n" + "\n".join(violations))

    def test_04_tiered_pricing_text_helper(self):
        """Memastikan konversi teks aturan bertingkat ramah awam berjalan bolak-balik."""
        raw = "3:flat:20000\n*:rate:6000"
        tiers = parse_tiers_text(raw)
        self.assertEqual(len(tiers), 2)
        self.assertEqual(tiers[0], {"up_to": 3.0, "flat_rate": 20000.0})
        self.assertEqual(tiers[1], {"up_to": None, "rate_per_unit": 6000.0})
        formatted = format_tiers_text(tiers)
        self.assertIn("3.0:flat:20000.0", formatted)
        self.assertIn("*:rate:6000.0", formatted)


class TestStep5InteractiveUIFlow(unittest.TestCase):
    """Pengujian integrasi UI pelanggan, panel admin, dan Virtual Mock Mode tanpa menyentuh DB live."""

    @classmethod
    def setUpClass(cls):
        last_tcl_err = None
        cls._shared_root = None
        for _ in range(3):
            try:
                cls._shared_root = tk.Tk()
                break
            except tk.TclError as exc:
                last_tcl_err = exc
        if cls._shared_root is None:
            raise last_tcl_err
        cls._shared_root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            if cls._shared_root and cls._shared_root.winfo_exists():
                for ch in list(cls._shared_root.winfo_children()):
                    ch.destroy()
                cls._shared_root.destroy()
        except Exception:
            pass
        tk._default_root = None
        gc.collect()

    def setUp(self):
        self.orig_active_cfg = None
        if settings.ACTIVE_CONFIG_PATH.exists():
            self.orig_active_cfg = settings.ACTIVE_CONFIG_PATH.read_text(encoding="utf-8")

        # Mulai dari template kosong bersih
        reset_to_blank()

        # Dependensi terisolasi (:memory: SQLite)
        self.test_db = DatabaseManager(":memory:")
        self.test_order_svc = OrderService(self.test_db)
        self.test_sync_mgr = SyncManager(self.test_db)
        self.test_scale = ScaleReader(self.test_db)
        self.test_printer = ThermalPrinter()
        self.test_printer.clear_mock_queue()
        self.test_payment = PaymentGateway()

        # Gunakan ulang 1 interpreter Tk tersembunyi untuk menghindari bug Win32 HWND multi-Tk
        self.root = self._shared_root
        tk._default_root = self.root
        self.root.withdraw()
        for ch in list(self.root.winfo_children()):
            ch.destroy()

        self.app = CustomerKioskApp(
            root=self.root,
            db_manager=self.test_db,
            order_svc=self.test_order_svc,
            sync_mgr=self.test_sync_mgr,
            scale=self.test_scale,
            printer=self.test_printer,
            payment=self.test_payment,
            auto_start_scale=False,
        )
        self.root.update_idletasks()

    def tearDown(self):
        # Hapus arsip struk digital sementara yang hanya dibuat oleh pengujian ini
        for rec in self.test_printer.get_mock_queue():
            fp = rec.get("digital_file")
            if fp and Path(fp).exists():
                try:
                    Path(fp).unlink()
                except Exception:
                    pass
        try:
            if self.app._admin_window:
                self.app._admin_window.close()
        except Exception:
            pass
        try:
            self.app._cancel_timers()
            if self.app._scale_listener_ref in self.test_scale._weight_listeners:
                self.test_scale._weight_listeners.remove(self.app._scale_listener_ref)
            self.test_scale.stop()
            for ch in list(self.root.winfo_children()):
                ch.destroy()
            self.root.withdraw()
        except Exception:
            pass
        gc.collect()
        self.test_db.close()

        # Pulihkan active_config.json seperti sebelum tes
        if self.orig_active_cfg is not None:
            settings.ACTIVE_CONFIG_PATH.write_text(self.orig_active_cfg, encoding="utf-8")
        elif settings.ACTIVE_CONFIG_PATH.exists():
            settings.ACTIVE_CONFIG_PATH.unlink()

    def test_01_blank_template_onboarding_then_admin_wizard_and_full_mock_transaction(self):
        """
        Uji alur lengkap:
        1. Kios berawal dari template kosongan (belum dikonfigurasi).
        2. Admin mengisi usaha, satuan (Kg + timbangan), katalog, dan opsi tambahan lewat AdminPanelWindow.
        3. Layar pelanggan otomatis memuat profil usaha & katalog baru.
        4. Transaksi lengkap dengan Virtual Mock Scale, Virtual Mock QRIS, & Virtual Mock Printer.
        5. Admin menekan Reset ke Template Kosong dan kios kembali ke layar template kosong.
        """
        # 1. Verifikasi kondisi awal template kosongan
        self.assertFalse(is_business_configured(self.app.active_config))
        self.assertEqual(self.app.biz_title_var.get(), "CabangKiosk")

        # 2. Buka Panel Admin dan isi Wizard Setup tanpa menyentuh JSON manual
        admin = self.app.open_admin_panel()
        admin.window.withdraw()

        admin.biz_vars["name"].set("Kios Serba Mandiri")
        admin.biz_vars["tagline"].set("Belanja Mandiri Cepat & Akurat")
        admin.unit_vars["primary_unit"].set("kg")
        admin.unit_vars["unit_label"].set("Kg")
        admin.unit_vars["requires_scale"].set(True)
        admin.unit_vars["min_measurement"].set("0.5")
        admin.unit_vars["step_measurement"].set("0.5")
        admin.unit_vars["precision"].set("2")

        # Tambah item katalog via form admin
        admin.cat_vars["id"].set("PROD-01")
        admin.cat_vars["name"].set("Produk Timbang A")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["weight"])
        admin.cat_vars["price_per_unit"].set("20000")
        admin.cat_vars["is_active"].set(True)
        ok_cat, _ = admin.add_or_update_catalog_item(show_dialogs=False)
        self.assertTrue(ok_cat)

        # Tambah opsi tambahan (addon) via form admin
        admin.addon_vars["id"].set("OPT-BOX")
        admin.addon_vars["name"].set("Kemasan Khusus")
        admin.addon_vars["extra_price"].set("3000")
        admin.addon_vars["price_type"].set("flat")
        admin.addon_vars["is_active"].set(True)
        ok_ad, _ = admin.add_or_update_addon_item(show_dialogs=False)
        self.assertTrue(ok_ad)

        # Simpan konfigurasi -> harus menyegarkan CustomerKioskApp
        ok_save, save_msgs = admin.handle_save_config(show_dialogs=False)
        self.assertTrue(ok_save, f"Gagal simpan dari admin panel: {save_msgs}")
        self.root.update_idletasks()

        self.assertTrue(is_business_configured(self.app.active_config))
        self.assertEqual(self.app.biz_title_var.get(), "Kios Serba Mandiri")

        # 3. Alur Pelanggan: Pilih produk + addon -> Langkah 2 (Timbangan Virtual Mock)
        self.app.select_catalog_item("PROD-01")
        self.app.selected_addon_ids = ["OPT-BOX"]
        self.app.go_to_measurement_step()
        self.assertEqual(self.app.current_step, self.app.STEP_MEASUREMENT)

        # Gunakan kontrol Virtual Mock Scale untuk menyetel berat 2.5 Kg
        self.app.kiosk_mock_scale_bar.set_mock_weight(2.5)
        self.root.update_idletasks()

        # 2.5 Kg x Rp 20.000 + Rp 3.000 = Rp 53.000
        self.assertIsNotNone(self.app.last_calc)
        self.assertEqual(self.app.last_calc.final_total, 53000.0)
        self.assertEqual(self.app.price_total_var.get(), "Rp 53.000")

        # 4. Lanjut ke Konfirmasi -> Isi data pelanggan -> Submit ke Pembayaran QRIS Mock
        self.app.go_to_confirm_step()
        self.assertEqual(self.app.current_step, self.app.STEP_CONFIRM)
        self.app.customer_phone_var.set("081234567890")
        self.app.customer_name_var.set("Dewi Lestari")
        self.app.payment_method_var.set("QRIS")

        ok_ord, ord_no = self.app.submit_order_and_go_to_payment(show_dialogs=False)
        self.assertTrue(ok_ord, f"Gagal membuat order dari UI: {ord_no}")
        self.assertEqual(self.app.current_step, self.app.STEP_PAYMENT)
        self.assertIsNotNone(self.app.active_charge)
        self.assertTrue(self.app.active_charge["is_mock"])

        # 5. Simulasi Bayar Lunas Instan (Virtual Mock Payment) -> Langkah 5 (Struk Selesai)
        sim_ok, _ = self.app.simulate_mock_payment()
        self.assertTrue(sim_ok)
        self.assertEqual(self.app.current_step, self.app.STEP_SUCCESS)

        # Verifikasi status order SETTLEMENT di database terisolasi
        saved_order = self.test_order_svc.get_order_details(ord_no)
        self.assertIsNotNone(saved_order)
        self.assertEqual(saved_order["payment_status"], "SETTLEMENT")
        self.assertEqual(saved_order["total_price"], 53000.0)

        # Verifikasi Virtual Mock Printer mencetak struk dinamis
        mock_queue = self.test_printer.get_mock_queue()
        self.assertEqual(len(mock_queue), 1)
        self.assertEqual(mock_queue[0]["order_no"], ord_no)
        receipt_txt = self.test_printer.get_last_printed_receipt()
        self.assertIn("KIOS SERBA MANDIRI", receipt_txt)
        self.assertIn("Produk Timbang A", receipt_txt)
        self.assertIn("Rp 53.000", receipt_txt)

        # 6. Reset ke Template Kosong dari Panel Admin -> Kios kembali ke mode kosong
        reset_ok, _ = admin.handle_reset_to_blank(confirm=False, show_dialogs=False)
        self.assertTrue(reset_ok)
        self.root.update_idletasks()
        self.assertFalse(is_business_configured(self.app.active_config))
        self.assertEqual(self.app.biz_title_var.get(), "CabangKiosk")

    def test_02_bugfix_admin_save_auto_commit_tabs_units_and_receipt_isolation(self):
        """
        Regresi perbaikan bug temuan fresh install (prev1_2..prev6):
        1. Layar sambutan awal tidak memajang password plaintext 'admin123'.
        2. Tab Panel Admin ringkas, status timbangan/printer multi-baris rapi, dan Tab 4
           tidak menampilkan '0.5 Item' saat satuan usaha adalah 'Item' / timbangan nonaktif.
        3. Mengetik teks belum disimpan pada Tab 1 tidak bocor ke pratinjau uji cetak struk.
        4. Mengisi nama usaha + item katalog (meski lupa klik Tambah Item) lalu klik Simpan
           langsung menyimpan active_config.json, mengubah badge menjadi SIAP OPERASIONAL,
           dan membuka akses ke Langkah 2 (2. Jumlah / Berat).
        """
        # 1. Verifikasi layar awal bebas password plaintext
        def collect_label_texts(widget):
            texts = []
            try:
                t = widget.cget("text")
                if t:
                    texts.append(str(t))
            except Exception:
                pass
            for ch in widget.winfo_children():
                texts.extend(collect_label_texts(ch))
            return texts

        onboarding_texts = " ".join(collect_label_texts(self.app.content_area))
        self.assertNotIn("admin123", onboarding_texts)

        # 2. Buka Panel Admin pada kondisi fresh blank template (satuan: Item, requires_scale: False)
        admin = self.app.open_admin_panel()
        admin.window.withdraw()
        self.root.update_idletasks()

        # Pastikan semua 6 label tab ringkas (<= 24 karakter) agar tidak terpotong
        tab_texts = [admin.notebook.tab(i, "text") for i in range(6)]
        self.assertEqual(len(tab_texts), 6)
        for tt in tab_texts:
            self.assertLessEqual(len(tt), 24, f"Label tab terlalu panjang: '{tt}'")

        # Pastikan status timbangan & printer terpecah rapi multi-baris (tidak 1 baris panjang terpotong)
        self.assertIn("\n", admin.scale_info_var.get())
        self.assertIn("\n", admin.printer_status_var.get())

        # Pastikan kontrol simulasi Tab 4 memakai Kg (bukan '0.5 Item') & menampilkan info nonaktif
        self.assertEqual(admin.admin_mock_scale_bar.unit_label, "Kg")
        self.assertIn("NONAKTIF", admin.scale_mode_notice_var.get())
        preset_texts = " ".join(collect_label_texts(admin.admin_mock_scale_bar.presets_row))
        self.assertNotIn("0.5 Item", preset_texts)

        # Pastikan MockScaleBar dengan precision=0 menghasilkan preset bulat (tanpa 0.5)
        admin.admin_mock_scale_bar.set_unit_config("Item", precision=0)
        int_preset_texts = " ".join(collect_label_texts(admin.admin_mock_scale_bar.presets_row))
        self.assertNotIn("0.5 Item", int_preset_texts)
        self.assertIn("1 Item", int_preset_texts)

        # 3. Ketik input BELUM DISIMPAN di Tab 1 -> tidak boleh bocor ke struk dari load_active_config()
        admin.biz_vars["name"].set("DRAF BELUM DISIMPAN")
        admin.biz_vars["phone"].set("080000000000")
        saved_cfg = load_active_config()
        from core.receipt_builder import ReceiptBuilder
        preview_txt = ReceiptBuilder(config_data=saved_cfg).build_text_receipt({
            "order_no": "CHK-001",
            "customer_name": "Pengujian Admin",
            "item_name": "Contoh Item",
            "measurement": 1,
            "unit_label": "Item",
            "base_price": 10000,
            "subtotal": 10000,
            "total_price": 10000,
            "payment_method": "QRIS",
            "payment_status": "SETTLEMENT",
        })
        self.assertNotIn("DRAF BELUM DISIMPAN", preview_txt)
        self.assertNotIn("080000000000", preview_txt)

        # 4. Isi Nama Usaha + isi form item katalog (tanpa klik Tambah Item terlebih dahulu) -> klik Simpan
        admin.biz_vars["name"].set("Kios Mandiri Baru")
        admin.cat_vars["id"].set("ITEM-01")
        admin.cat_vars["name"].set("Layanan Standar")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        admin.cat_vars["price_per_unit"].set("12000")
        admin.cat_vars["is_active"].set(True)

        ok_save, msgs = admin.handle_save_config(show_dialogs=False)
        self.assertTrue(ok_save, f"Simpan konfigurasi gagal: {msgs}")
        self.root.update_idletasks()

        # Status badge berubah dari TEMPLATE KOSONG menjadi SIAP OPERASIONAL
        self.assertIn("SIAP OPERASIONAL", admin.status_badge_var.get())
        self.assertTrue(is_business_configured(self.app.active_config))

        # Pelanggan langsung bisa masuk ke Langkah 2 (2. Jumlah / Berat) bahkan untuk 1 item tunggal
        self.app.go_to_measurement_step()
        self.assertEqual(self.app.current_step, self.app.STEP_MEASUREMENT)
        self.assertIsNotNone(self.app.last_calc)
        self.assertEqual(self.app.last_calc.final_total, 12000.0)

    def test_03_bugfix_round2_decimal_format_payment_indicator_scroll_and_titles(self):
        """
        Regresi perbaikan bug putaran 2 (prev.png & prev1_3..prev6_2):
        1. Tab 3 memakai ScrollableFrame dan dropdown Tipe Perhitungan Harga ringkas (height=4).
        2. Format jumlah untuk satuan precision=0 menampilkan '3 pcs' (bukan '3.0 pcs') pada
           breakdown_lines, ringkasan Langkah 5, dan struk thermal.
        3. Indikator visual metode pembayaran pada Langkah 3 membedakan opsi terpilih dan tidak terpilih.
        4. Kotak Pratinjau Struk Virtual Langkah 5 memiliki padding rapi dan berada di posisi scroll atas (0.0).
        5. Judul jendela selalu diawali 'CabangKiosk' meski nama usaha singkat (misal 'tes').
        """
        from ui.components.theme import COLORS, ScrollableFrame

        admin = self.app.open_admin_panel()
        admin.window.withdraw()
        self.root.update_idletasks()

        # 1. Verifikasi judul jendela Admin & Tab 3 memakai ScrollableFrame + dropdown ringkas
        self.assertTrue(admin.window.title().startswith("CabangKiosk"))
        self.assertTrue(any(isinstance(ch, ScrollableFrame) for ch in admin.tab_catalog.winfo_children()))
        self.assertEqual(int(admin.cat_pricing_cb.cget("height")), 4)

        # 2. Setup usaha singkat ('tes') dengan satuan 'pcs' & precision=0
        admin.biz_vars["name"].set("tes")
        admin.unit_vars["primary_unit"].set("pcs")
        admin.unit_vars["unit_label"].set("pcs")
        admin.unit_vars["requires_scale"].set(False)
        admin.unit_vars["min_measurement"].set("1")
        admin.unit_vars["step_measurement"].set("1")
        admin.unit_vars["precision"].set("0")

        admin.cat_vars["id"].set("ITEM-PCS")
        admin.cat_vars["name"].set("Produk Satuan")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        admin.cat_vars["price_per_unit"].set("5000")
        admin.cat_vars["is_active"].set(True)

        ok_save, _ = admin.handle_save_config(show_dialogs=False)
        self.assertTrue(ok_save)
        self.root.update_idletasks()

        # 5. Judul jendela tetap diawali 'CabangKiosk', bukan 'tes - CabangKiosk'
        win_title = self.root.title()
        self.assertTrue(win_title.startswith("CabangKiosk"), f"Judul jendela tidak konsisten: {win_title}")
        self.assertFalse(win_title.lower().startswith("tes -"))

        # Pilih item, setel jumlah 3 pcs -> cek breakdown_lines tidak memuat '3.0 pcs'
        self.app.select_catalog_item("ITEM-PCS")
        self.app.go_to_measurement_step()
        self.app.adjust_measurement(2)  # 1 + 2 = 3 pcs
        self.assertIsNotNone(self.app.last_calc)
        breakdown_str = "\n".join(self.app.last_calc.breakdown_lines)
        self.assertIn("3 pcs", breakdown_str)
        self.assertNotIn("3.0 pcs", breakdown_str)

        # 3. Masuk Langkah 3 -> verifikasi pembeda visual tombol metode pembayaran
        self.app.go_to_confirm_step()
        self.root.update_idletasks()
        qris_btn = self.app._payment_option_buttons["QRIS"]
        cash_btn = self.app._payment_option_buttons["CASH"]
        self.assertEqual(qris_btn.cget("bg"), COLORS["primary"])
        self.assertIn("[Terpilih]", qris_btn.cget("text"))
        self.assertEqual(cash_btn.cget("bg"), COLORS["bg_surface"])
        self.assertNotIn("[Terpilih]", cash_btn.cget("text"))

        # Pindah ke CASH -> sorotan berpindah jelas
        self.app._select_payment_method("CASH")
        self.assertEqual(cash_btn.cget("bg"), COLORS["primary"])
        self.assertIn("[Terpilih]", cash_btn.cget("text"))
        self.assertEqual(qris_btn.cget("bg"), COLORS["bg_surface"])

        # Kembali ke QRIS, proses sampai Langkah 5 -> verifikasi format struk & scroll top pratinjau
        self.app._select_payment_method("QRIS")
        self.app.customer_phone_var.set("081200001111")
        self.app.customer_name_var.set("Pembeli Uji")
        ok_ord, _ = self.app.submit_order_and_go_to_payment(show_dialogs=False)
        self.assertTrue(ok_ord)
        self.app.simulate_mock_payment()
        self.root.update_idletasks()

        self.assertEqual(self.app.current_step, self.app.STEP_SUCCESS)
        self.assertIn("3 pcs", self.app._current_receipt_text)
        self.assertNotIn("3.0 pcs", self.app._current_receipt_text)

        # 4. Verifikasi padding & posisi scroll teratas Pratinjau Struk Virtual
        paper = self.app._receipt_preview_widget
        self.assertGreaterEqual(int(str(paper.cget("pady"))), 10)
        self.assertEqual(paper.yview()[0], 0.0)

    def test_04_hallmark_rework_database_panel_admin_config_cash_title_and_no_login_help(self):
        """
        Verifikasi menyeluruh pembaruan terbaru:
        1. Dialog login UI tidak memuat teks/tombol 'Bantuan Login Awal' maupun password default 'admin123'.
        2. Panel Tab 4 (Database & Data) menampilkan status database jelas, data pelanggan, & transaksi.
        3. Panel Tab 6 (Konfigurasi Admin) mampu memperbarui akun admin & konfigurasi printer/serial.
        4. Judul halaman pembayaran saat memilih CASH menampilkan judul Tunai (bukan QRIS).
        """
        # 1. Pastikan ui/components/dialogs.py bebas tombol/teks bantuan login default
        dialogs_src = (PROJECT_ROOT / "ui" / "components" / "dialogs.py").read_text(encoding="utf-8")
        self.assertNotIn("Bantuan Login Awal", dialogs_src)
        self.assertNotIn("admin123", dialogs_src)

        admin = self.app.open_admin_panel()
        admin.window.withdraw()
        self.root.update_idletasks()

        # 2. Cek diagnostik database jelas pada kondisi baru (0 pelanggan, 0 transaksi)
        self.assertIn("Status Database:", admin.db_status_headline_var.get())
        self.assertIn("0 pelanggan", admin.db_status_detail_var.get())
        self.assertIn("Belum ada data pelanggan", admin.cust_empty_hint_var.get())

        # 3. Uji update akun admin lewat Tab 6 (Konfigurasi Admin)
        self.test_db.ensure_default_admin("admin", "admin123")
        admin._refresh_admin_accounts()
        admin.admin_acc_vars["current_username"].set("admin")
        admin.admin_acc_vars["current_password"].set("admin123")
        admin.admin_acc_vars["new_username"].set("owner_kios")
        admin.admin_acc_vars["new_full_name"].set("Pemilik Kios")
        admin.admin_acc_vars["new_password"].set("rahasia99")
        admin.admin_acc_vars["confirm_password"].set("rahasia99")

        ok_upd, msg_upd = admin.handle_update_admin_account(show_dialogs=False)
        self.assertTrue(ok_upd, f"Update akun admin gagal: {msg_upd}")
        ok_new_login, user_info = self.test_db.verify_admin_login("owner_kios", "rahasia99")
        self.assertTrue(ok_new_login)
        self.assertEqual(user_info["full_name"], "Pemilik Kios")

        # Uji konfigurasi printer & serial tersimpan dari Tab 6 dan diterapkan ke hardware/
        admin.biz_vars["name"].set("Kios Mandiri Rework")
        admin.cat_vars["id"].set("ITEM-CASH")
        admin.cat_vars["name"].set("Paket Tunai")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        admin.cat_vars["price_per_unit"].set("10000")
        admin.sys_vars["printer_name"].set("POS-80-UJI")
        admin.sys_vars["paper_width_mm"].set("80")
        admin.sys_vars["scale_port"].set("COM7")
        admin.sys_vars["scale_baudrate"].set("9600")
        ok_save, _ = admin.handle_save_config(show_dialogs=False)
        self.assertTrue(ok_save)
        self.assertEqual(self.test_printer.printer_name, "POS-80-UJI")
        self.assertEqual(self.test_printer.paper_width_mm, 80)
        self.assertEqual(self.test_scale.port, "COM7")
        self.assertEqual(self.test_scale.baudrate, 9600)

        # 4. Uji transaksi Tunai (CASH) -> judul langkah 4 wajib judul Tunai, BUKAN QRIS!
        self.app.select_catalog_item("ITEM-CASH")
        self.app.go_to_measurement_step()
        self.app.go_to_confirm_step()
        self.app.customer_phone_var.set("081900002222")
        self.app.customer_name_var.set("Surya Pratama")
        self.app._select_payment_method("CASH")

        ok_ord, _ = self.app.submit_order_and_go_to_payment(show_dialogs=False)
        self.assertTrue(ok_ord)
        self.assertIn("Tunai", self.app._active_payment_heading)
        self.assertNotIn("QRIS", self.app._active_payment_heading)

        # Selesaikan pembayaran tunai -> cek pelanggan muncul di Tab 4 Data Pelanggan!
        self.app.simulate_mock_payment()
        self.root.update_idletasks()
        admin._refresh_database_panel()
        self.assertGreaterEqual(len(admin.cust_tree.get_children()), 1)
        self.assertIn("1 pelanggan", admin.db_status_detail_var.get())

    def test_05_all_ui_dialogs_and_screens_no_clipped_buttons(self):
        """
        Regresi layout & DPI:
        Memastikan AdminLoginDialog, ReceiptPreviewDialog, 6 tab AdminPanelWindow,
        dan 5 langkah CustomerKioskApp memakai tk/ttk murni (USE_CTK=False) dan
        merender seluruh tombol/entry dengan tinggi penuh tanpa terpotong.
        """
        from unittest.mock import patch
        from ui.components.dialogs import AdminLoginDialog, ReceiptPreviewDialog
        from ui.components.theme import USE_CTK

        self.assertFalse(USE_CTK, "Windowing harus memakai tk/ttk murni agar DPI konsisten.")

        def collect_layout_issues(container, label):
            issues = []

            def walk(w):
                if isinstance(w, (tk.Button, tk.Entry)) and w.winfo_ismapped():
                    h = w.winfo_height()
                    req_h = w.winfo_reqheight()
                    y = w.winfo_y()
                    ph = w.master.winfo_height()
                    txt = str(w.cget("text")).replace("\n", " ") if isinstance(w, tk.Button) else w.winfo_name()
                    if h < max(22, req_h - 2):
                        issues.append(f'{label}: {w.__class__.__name__} "{txt}" h={h} < req_h={req_h}')
                    if ph > 1 and (y + h) > (ph + 2):
                        issues.append(f'{label}: {w.__class__.__name__} "{txt}" bottom={y+h} > parent_h={ph}')
                for ch in w.winfo_children():
                    walk(ch)

            walk(container)
            return issues

        issues = []
        self.root.geometry("1080x700")
        self.root.deiconify()
        self.root.update_idletasks()

        # 1. Uji AdminLoginDialog via fit_dialog_to_content
        def inspect_login_dialog(win):
            win.update()
            issues.extend(collect_layout_issues(win, "AdminLoginDialog"))
            win.destroy()

        with patch.object(tk.Toplevel, "wait_window", inspect_login_dialog):
            AdminLoginDialog(self.root, self.test_db).show()

        # 2. Uji ReceiptPreviewDialog
        def inspect_receipt_dialog(win):
            win.update()
            issues.extend(collect_layout_issues(win, "ReceiptPreviewDialog"))
            win.destroy()

        with patch.object(tk.Toplevel, "wait_window", inspect_receipt_dialog):
            ReceiptPreviewDialog(self.root, "=== STRUK UJI ===\nTotal: Rp 10.000", title="Uji").show()

        # 3. Uji seluruh 6 tab AdminPanelWindow pada ukuran standar & minimum
        admin = self.app.open_admin_panel()
        for geom in ("1020x680", "780x520"):
            admin.window.geometry(geom)
            admin.window.update()
            for idx in range(6):
                admin.notebook.select(idx)
                admin.window.update()
                issues.extend(collect_layout_issues(admin.window, f"Admin-Tab{idx+1}-{geom}"))

        # Setup singkat agar bisa menguji Langkah 1-5 CustomerKioskApp
        admin.biz_vars["name"].set("Kios Uji Geometri")
        admin.cat_vars["id"].set("GEO-1")
        admin.cat_vars["name"].set("Produk Geometri")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        admin.cat_vars["price_per_unit"].set("10000")
        ok_save, _ = admin.handle_save_config(show_dialogs=False)
        self.assertTrue(ok_save)
        admin.close()

        # 4. Uji seluruh 5 langkah CustomerKioskApp pada ukuran standar & minimum (920x640)
        for geom in ("1080x700", "920x640"):
            self.root.geometry(geom)
            self.app.reset_transaction_flow()
            self.root.update()
            issues.extend(collect_layout_issues(self.root, f"Kiosk-Step1-{geom}"))

            self.app.select_catalog_item("GEO-1")
            self.app.go_to_measurement_step()
            self.root.update()
            issues.extend(collect_layout_issues(self.root, f"Kiosk-Step2-{geom}"))

            self.app.go_to_confirm_step()
            self.root.update()
            issues.extend(collect_layout_issues(self.root, f"Kiosk-Step3-{geom}"))

            self.app.customer_phone_var.set("08123456789")
            self.app.customer_name_var.set("Uji Geometri")
            self.app.submit_order_and_go_to_payment(show_dialogs=False)
            self.root.update()
            issues.extend(collect_layout_issues(self.root, f"Kiosk-Step4-{geom}"))

            self.app.simulate_mock_payment()
            self.root.update()
            issues.extend(collect_layout_issues(self.root, f"Kiosk-Step5-{geom}"))

        self.root.withdraw()
        self.assertEqual(len(issues), 0, "Ditemukan tombol/input terjepit:\n" + "\n".join(issues))


class TestStep5OldDatabaseSafety(unittest.TestCase):
    """Memastikan database lama tidak tersentuh oleh seluruh proses Step 5 (opsional via LEGACY_DB_PATH)."""

    def test_old_database_remains_untouched(self):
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
            self.assertEqual(count, 123, "Integritas database lama terganggu oleh Step 5!")


if __name__ == "__main__":
    unittest.main()
