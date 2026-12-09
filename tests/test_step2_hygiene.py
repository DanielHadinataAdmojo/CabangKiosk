"""
CabangKiosk - Automated Hygiene & Zero-Leak Verification Test (Step 2, Hardened Step 6)
Memastikan kepatuhan mutlak terhadap aturan AGENTS.md:
1. Zero-Leak Policy (menggunakan detektor pola regex generik — tanpa menaruh rahasia asli secara literal).
2. Bebas dari hardcoded absolute path direktori lokal Windows.
3. Bebas dari skrip dummy QA / seeding otomatis.
4. Verifikasi read-only opsional terhadap database lama (via env LEGACY_DB_PATH) tanpa hardcode path.
"""

import os
import re
import unittest
from pathlib import Path

CABANG_KIOSK_ROOT = Path(__file__).resolve().parent.parent

# Detektor pola generik (tanpa mengekspos nilai kredensial asli secara literal)
FORBIDDEN_PATTERNS = [
    r"(?:SB-)?Mid-(?:server|client)-[A-Za-z0-9_\-]{8,}",
    r"jagoanhosting\.id",
    r"filess\.io",
    r"(?<![A-Za-z])[A-Za-z]:\\Users\\",
    r"BK-QA-",
    r"BK-CANCEL-",
    r"Customer Laporan",
    r"Customer Cancel",
]

# File aturan/dokumentasi yang dikecualikan dari scanning token deskriptif
EXCLUDED_SCAN_FILES = {"AGENTS.md", "AUDIT_AND_MAPPING_STEP2.md", "test_step2_hygiene.py", "test_step6_security_regression.py"}


class TestStep2Hygiene(unittest.TestCase):
    """Test suite untuk verifikasi kebersihan dan sanitasi kode Step 2."""

    def test_01_no_forbidden_patterns_in_code_and_configs(self):
        """Memastikan tidak ada pola kredensial sensitif, path absolut, atau dummy seeding di kode & konfigurasi."""
        violations = []
        skip_dirs = {".git", "__pycache__", "data", "build", "dist", ".venv", "venv", ".pytest_cache"}
        binary_exts = {".pyd", ".dll", ".exe", ".pyc", ".png", ".jpg", ".jpeg", ".ico", ".zip", ".db"}
        for root, dirs, files in os.walk(CABANG_KIOSK_ROOT):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for file in files:
                if file in EXCLUDED_SCAN_FILES or Path(file).suffix.lower() in binary_exts:
                    continue
                file_path = Path(root) / file
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    for pattern in FORBIDDEN_PATTERNS:
                        if re.search(pattern, content, re.IGNORECASE):
                            violations.append(f"{file_path.relative_to(CABANG_KIOSK_ROOT)}: pola '{pattern}' terdeteksi!")
                except Exception as e:
                    violations.append(f"Gagal membaca {file_path}: {e}")

        self.assertEqual(len(violations), 0, "Ditemukan pelanggaran sanitasi:\n" + "\n".join(violations))

    def test_02_env_example_is_sanitized(self):
        """Memastikan .env.example tidak memuat nilai rahasia nyata."""
        env_example = CABANG_KIOSK_ROOT / ".env.example"
        self.assertTrue(env_example.exists(), ".env.example harus tersedia di root proyek.")
        content = env_example.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^DB_PASSWORD[ \t]*=[ \t]*\S+", content, re.MULTILINE))
        self.assertIsNone(re.search(r"^PAYMENT_SERVER_KEY[ \t]*=[ \t]*\S+", content, re.MULTILINE))
        self.assertIsNone(re.search(r"^PAYMENT_CLIENT_KEY[ \t]*=[ \t]*\S+", content, re.MULTILINE))
        self.assertNotIn("Mid-server-", content)
        self.assertNotIn("jagoanhosting", content.lower())

    def test_03_old_database_integrity_unmodified(self):
        """Memverifikasi (opsional via LEGACY_DB_PATH) bahwa database lama tetap utuh tanpa modifikasi."""
        legacy_env = os.getenv("LEGACY_DB_PATH", "").strip()
        if not legacy_env:
            return
        old_db_path = Path(legacy_env)
        if old_db_path.exists():
            import sqlite3
            conn = sqlite3.connect(f"file:{old_db_path}?mode=ro", uri=True)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM transactions;")
            tx_count = cur.fetchone()[0]
            conn.close()
            self.assertEqual(tx_count, 123, "Integritas database lama terganggu atau berkurang!")


if __name__ == "__main__":
    unittest.main()
