"""
CabangKiosk - Comprehensive Security Double-Check & Regression Suite (Step 6)
Memverifikasi secara menyeluruh seluruh gerbang keamanan dan stabilitas sebelum Step 7:
1. Zero-Leak Policy di seluruh repositori (kode, config, docs, tests, .env.example, .gitignore).
2. Bebas dari hardcoded absolute path (drive Windows) di seluruh kode, konfigurasi, docs, dan test.
3. Kepatuhan penuh batas tanggung jawab 4 lapisan (config/, core/, hardware/, ui/).
4. Bebas auto-seeding dummy / QA generator dan bebas penguncian domain bisnis.
5. Pertahanan SQL Injection pada autentikasi admin.
6. Regresi integrasi lintas lapisan:
   - Render harga opsi tambahan (addons) di ReceiptBuilder dari hasil PricingEngine/OrderService.
   - Pembacaan variabel lingkungan SCALE_PORT, SCALE_BAUDRATE, dan PRINTER_NAME pada modul hardware.
   - Persistensi kalibrasi timbangan (scale_multiplier) antar instans.
   - Integritas read-only database lama (opsional via LEGACY_DB_PATH).
"""

from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from config.template_manager import load_blank_template, save_active_config
from core.database import DatabaseManager
from core.order_service import OrderService
from core.receipt_builder import ReceiptBuilder
from hardware.printer import ThermalPrinter
from hardware.scale_reader import ScaleReader


class TestStep6ZeroLeakAndConfigSecurity(unittest.TestCase):
    """Double-check keamanan Zero-Leak, .gitignore, .env.example, dan bebas path absolut."""

    def _iter_repo_files(self):
        skip_dirs = {".git", "__pycache__", "data", "build", "dist", ".venv", "venv", ".pytest_cache"}
        binary_exts = {".pyd", ".dll", ".exe", ".pyc", ".png", ".jpg", ".jpeg", ".ico", ".zip", ".db"}
        for root, dirs, files in os.walk(PROJECT_ROOT):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for fn in sorted(files):
                if Path(fn).suffix.lower() in binary_exts:
                    continue
                yield Path(root) / fn

    def test_01_zero_literal_secrets_across_entire_repository(self):
        """Memastikan tidak ada kunci Midtrans live/sandbox atau kredensial hosting bocor di file mana pun."""
        secret_patterns = [
            ("midtrans_key", re.compile(r"(?:SB-)?Mid-(?:server|client)-[A-Za-z0-9_\-]{8,}")),
            ("legacy_hosting", re.compile(r"jagoanhosting\.id|filess\.io", re.I)),
            ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
        ]
        violations = []
        for fp in self._iter_repo_files():
            rel = str(fp.relative_to(PROJECT_ROOT))
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                for label, pat in secret_patterns:
                    if pat.search(line):
                        # Izinkan hanya definisi regex detektor di dalam file ini sendiri
                        if fp.name == "test_step6_security_regression.py" and "re.compile" in line:
                            continue
                        violations.append(f"[{label}] {rel}:{lineno}")

        self.assertEqual(len(violations), 0, "Ditemukan potensi kebocoran rahasia:\n" + "\n".join(violations))

    def test_02_zero_hardcoded_absolute_windows_paths(self):
        """Memastikan tidak ada hardcoded absolute path drive Windows di repositori."""
        abs_path_re = re.compile(r"(?<![A-Za-z])[A-Za-z]:\\[A-Za-z0-9_.\-]")
        skip_files = {"AGENTS.md"}
        violations = []

        for fp in self._iter_repo_files():
            if fp.name in skip_files:
                continue
            rel = str(fp.relative_to(PROJECT_ROOT))
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                if fp.name in ("test_step2_hygiene.py", "test_step6_security_regression.py"):
                    # Abaikan komentar docstring & definisi pola regex di skrip scanner sendiri
                    stripped = line.strip()
                    if stripped.startswith(("#", "r\"", "2.")) or "re.compile" in stripped:
                        continue
                if abs_path_re.search(line):
                    violations.append(f"{rel}:{lineno} -> {line.strip()[:100]}")

        self.assertEqual(len(violations), 0, "Ditemukan hardcoded absolute path:\n" + "\n".join(violations))

    def test_03_gitignore_integrity_and_secret_protection(self):
        """Memastikan .gitignore bebas korupsi sintaks dan memblokir seluruh file sensitif/runtime."""
        gi_path = PROJECT_ROOT / ".gitignore"
        self.assertTrue(gi_path.exists())
        lines = [ln.strip() for ln in gi_path.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(lines[0].startswith("#"), "Baris pertama .gitignore harus komentar bersih (bukan '.gitignore#').")

        required_entries = {
            ".env",
            "config/active_config.json",
            "data/",
            "*.db",
            "*.key",
            "*_api_key*.txt",
        }
        missing = required_entries - set(lines)
        self.assertEqual(len(missing), 0, f"Aturan .gitignore yang hilang: {missing}")

    def test_04_env_example_safe_defaults(self):
        """Memastikan .env.example memakai default aman (mock, non-produksi, dan semua rahasia kosong)."""
        env_path = PROJECT_ROOT / ".env.example"
        self.assertTrue(env_path.exists())
        pairs = {}
        for line in env_path.read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if not clean or clean.startswith("#") or "=" not in clean:
                continue
            k, v = clean.split("=", 1)
            pairs[k.strip()] = v.strip()

        self.assertEqual(pairs.get("APP_MODE"), "mock")
        self.assertEqual(pairs.get("PAYMENT_IS_PRODUCTION"), "false")
        for secret_key in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD", "PAYMENT_SERVER_KEY", "PAYMENT_CLIENT_KEY"):
            self.assertEqual(pairs.get(secret_key, ""), "", f"Nilai {secret_key} di .env.example harus kosong!")


class TestStep6LayerBoundariesAndNeutrality(unittest.TestCase):
    """Memverifikasi batas tanggung jawab seluruh folder sesuai AGENTS.md Bagian 5."""

    def _check_forbidden_imports(self, folder_name: str, forbidden: list[str]):
        folder = PROJECT_ROOT / folder_name
        violations = []
        for py_file in sorted(folder.rglob("*.py")):
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), start=1):
                clean = line.strip()
                if clean.startswith("#"):
                    continue
                if clean.startswith("import ") or clean.startswith("from "):
                    for kw in forbidden:
                        if re.search(r"\b" + re.escape(kw) + r"\b", clean):
                            violations.append(f"{py_file.relative_to(PROJECT_ROOT)}:{lineno} -> {clean}")
        self.assertEqual(len(violations), 0, f"Pelanggaran batas import di {folder_name}/:\n" + "\n".join(violations))

    def test_01_config_layer_isolation(self):
        """config/ tidak boleh berisi logika UI, SQL driver, maupun serial driver."""
        self._check_forbidden_imports("config", ["tkinter", "customtkinter", "sqlite3", "pymysql", "serial", "win32print"])

    def test_02_core_layer_isolation(self):
        """core/ tidak boleh mengimpor modul GUI atau driver hardware serial/spooler."""
        self._check_forbidden_imports("core", ["tkinter", "customtkinter", "serial", "win32print"])

    def test_03_hardware_layer_isolation(self):
        """hardware/ tidak boleh mengimpor modul GUI."""
        self._check_forbidden_imports("hardware", ["tkinter", "customtkinter"])

    def test_04_ui_layer_isolation(self):
        """ui/ tidak boleh mengimpor driver database SQL atau driver hardware langsung."""
        self._check_forbidden_imports("ui", ["sqlite3", "pymysql", "mysql", "serial", "win32print"])

    def test_05_no_auto_seeding_or_qa_dummy_generators_in_runtime_code(self):
        """Tidak boleh ada fungsi auto-seeding atau injeksi transaksi dummy QA pada paket aplikasi."""
        forbidden_tokens = [
            "_seed_default_data",
            "BK-QA-",
            "BK-CANCEL-",
            "Customer Laporan",
            "Customer Cancel",
            "BK-AUTO-TEST-",
        ]
        violations = []
        for folder_name in ("config", "core", "hardware", "ui"):
            for py_file in sorted((PROJECT_ROOT / folder_name).rglob("*.py")):
                txt = py_file.read_text(encoding="utf-8")
                for tok in forbidden_tokens:
                    if tok in txt:
                        violations.append(f"{py_file.relative_to(PROJECT_ROOT)} mengandung '{tok}'")
        self.assertEqual(len(violations), 0, "Ditemukan jejak seeding/QA dummy:\n" + "\n".join(violations))


class TestStep6RegressionAndSecurityBehavior(unittest.TestCase):
    """Pengujian regresi lintas modul dan keamanan runtime (terisolasi di :memory:)."""

    def setUp(self):
        self.orig_active_cfg = None
        if settings.ACTIVE_CONFIG_PATH.exists():
            self.orig_active_cfg = settings.ACTIVE_CONFIG_PATH.read_text(encoding="utf-8")
        self.test_db = DatabaseManager(":memory:")

    def tearDown(self):
        self.test_db.close()
        if self.orig_active_cfg is not None:
            settings.ACTIVE_CONFIG_PATH.write_text(self.orig_active_cfg, encoding="utf-8")
        elif settings.ACTIVE_CONFIG_PATH.exists():
            settings.ACTIVE_CONFIG_PATH.unlink()

    def test_01_sql_injection_defense_on_admin_login(self):
        """Verifikasi login admin kebal terhadap serangan SQL Injection umum."""
        self.test_db.ensure_default_admin("admin", "admin123")
        payloads = [
            ("' OR '1'='1", "' OR '1'='1"),
            ("admin' --", ""),
            ("admin'/*", ""),
            ("' UNION SELECT 1,'admin','hash','x','admin' --", "any"),
        ]
        for user, pwd in payloads:
            ok, info = self.test_db.verify_admin_login(user, pwd)
            self.assertFalse(ok, f"Login rentan terhadap payload SQLi: {user}")
            self.assertIsNone(info)

    def test_02_regression_receipt_addon_price_matches_order_service(self):
        """Regresi: biaya opsi tambahan (total_cost dari PricingEngine) tampil akurat di struk thermal."""
        cfg = load_blank_template()
        cfg["business"]["name"] = "Kios Uji Regresi"
        cfg["unit_settings"].update({"primary_unit": "pack", "unit_label": "Pack", "requires_scale": False})
        cfg["catalog"] = [
            {
                "id": "PACK-A",
                "name": "Paket Reguler",
                "pricing_type": "quantity",
                "price_per_unit": 15000.0,
                "is_active": True,
            }
        ]
        cfg["addons"] = [
            {
                "id": "ADD-ICE",
                "name": "Pendingin Ekstra",
                "extra_price": 4000.0,
                "price_type": "flat",
                "is_active": True,
            }
        ]
        save_active_config(cfg, force=True)

        svc = OrderService(self.test_db)
        ok, order, msg = svc.create_pending_order(
            customer_phone="080011223344",
            customer_name="Pelanggan Uji",
            item_id="PACK-A",
            measurement=2,
            selected_addon_ids=["ADD-ICE"],
        )
        self.assertTrue(ok, msg)
        self.assertEqual(order["total_price"], 34000.0)

        receipt = ReceiptBuilder(paper_width_mm=58, config_data=cfg).build_text_receipt(order)
        self.assertIn("KIOS UJI REGRESI", receipt)
        self.assertIn("Pendingin Ekstra", receipt)
        self.assertIn("Rp 4.000", receipt)
        self.assertIn("Rp 34.000", receipt)

    def test_03_regression_hardware_env_settings_binding(self):
        """Regresi: ScaleReader & ThermalPrinter membaca settings.scale_port, scale_baudrate, printer_name dari env."""
        with patch.dict(
            os.environ,
            {
                "SCALE_PORT": "COM9",
                "SCALE_BAUDRATE": "9600",
                "PRINTER_NAME": "POS-58-UJI",
            },
            clear=False,
        ):
            sr = ScaleReader(self.test_db)
            pr = ThermalPrinter()
            self.assertEqual(sr.port, "COM9")
            self.assertEqual(sr.baudrate, 9600)
            self.assertEqual(pr.printer_name, "POS-58-UJI")

        with patch.dict(os.environ, {"PRINTER_NAME": "auto"}, clear=False):
            pr_auto = ThermalPrinter()
            self.assertIsNone(pr_auto.printer_name)

    def test_04_legacy_database_readonly_integrity_check(self):
        """Opsional: jika LEGACY_DB_PATH diset, pastikan database lama terbuka read-only dan tetap utuh."""
        legacy_env = os.getenv("LEGACY_DB_PATH", "").strip()
        if not legacy_env:
            return
        old_db = Path(legacy_env)
        if old_db.exists():
            import sqlite3
            conn = sqlite3.connect(f"file:{old_db}?mode=ro", uri=True)
            tx_count = conn.execute("SELECT COUNT(*) FROM transactions;").fetchone()[0]
            cust_count = conn.execute("SELECT COUNT(*) FROM customers;").fetchone()[0]
            conn.close()
            self.assertEqual(tx_count, 123)
            self.assertEqual(cust_count, 8)


if __name__ == "__main__":
    unittest.main()
