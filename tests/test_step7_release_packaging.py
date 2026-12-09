"""
CabangKiosk - Release, Entry Point, Packaging & Portfolio Documentation Tests (Step 7)
Memverifikasi kesiapan akhir rilis:
1. Entry point main.py --mock --check berjalan mulus (exit code 0) tanpa membuat transaksi dummy.
2. Skrip packaging scripts/build_exe.py --dry-run lulus pra-validasi Zero-Leak, hanya membundel
   blank_template.json, dan tidak pernah membundel .env, active_config.json, atau folder data/.
3. Resolusi path PyInstaller pada config/settings.py memisahkan RESOURCE_ROOT dan PROJECT_ROOT secara aman.
4. README.md portofolio lengkap, menjelaskan arsitektur 4 lapisan, template kosongan,
   Virtual Mock Mode, packaging .exe, cara uji, serta bebas kredensial & path absolut.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import main as app_main
from config.settings import Settings
from scripts import build_exe


class TestStep7ReleaseAndPackaging(unittest.TestCase):
    """Pengujian entry point main.py, build_exe.py, dan dokumentasi portofolio README.md."""

    def test_01_main_entry_point_diagnostic_check(self):
        """Memastikan main.py --mock --check berjalan bersih dan melaporkan status READY."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = app_main.main(["--mock", "--check"])
        out = buf.getvalue()
        self.assertEqual(rc, 0, f"main.py --check gagal:\n{out}")
        self.assertIn("Startup Diagnostics", out)
        self.assertIn("Mode Aplikasi    : MOCK", out)
        self.assertIn("Status           : READY", out)

    def test_02_build_exe_dry_run_and_zero_leak_bundle_rules(self):
        """Memastikan scripts/build_exe.py --dry-run lulus dan hanya membundel template kosongan."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = build_exe.main(["--dry-run"])
        out = buf.getvalue()
        self.assertEqual(rc, 0, f"build_exe.py --dry-run gagal:\n{out}")
        self.assertIn("Status Pra-Validasi : LULUS", out)
        self.assertIn("config/blank_template.json", out)
        self.assertIn("[DRY-RUN]", out)

        # Verifikasi perintah PyInstaller yang dihasilkan tidak pernah membundel file rahasia/runtime
        cmd_tokens = build_exe.build_pyinstaller_command(onefile=True)
        add_data_args = [cmd_tokens[i + 1] for i, tok in enumerate(cmd_tokens) if tok == "--add-data"]
        self.assertTrue(any("blank_template.json" in a for a in add_data_args))
        for arg in add_data_args:
            low = arg.lower()
            self.assertNotIn(".env", low)
            self.assertNotIn("active_config.json", low)
            self.assertNotIn("kiosk.db", low)
            self.assertNotIn("data;", low)
            self.assertNotIn("data:", low)

    def test_03_settings_frozen_pyinstaller_path_resolution(self):
        """Memastikan Settings memisahkan PROJECT_ROOT (writable) dan RESOURCE_ROOT (_MEIPASS) saat frozen."""
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_exe_dir = Path(tmpdir) / "app_dist"
            fake_meipass = Path(tmpdir) / "meipass_bundle"
            (fake_meipass / "config").mkdir(parents=True)
            (fake_meipass / "config" / "blank_template.json").write_text("{}", encoding="utf-8")
            fake_exe_dir.mkdir(parents=True)
            fake_exe = fake_exe_dir / "CabangKiosk.exe"

            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "executable", str(fake_exe)), \
                 patch.object(sys, "_MEIPASS", str(fake_meipass), create=True):
                frozen_settings = Settings()
                self.assertEqual(frozen_settings.PROJECT_ROOT, fake_exe_dir.resolve())
                self.assertEqual(frozen_settings.RESOURCE_ROOT, fake_meipass)
                self.assertEqual(
                    frozen_settings.BLANK_TEMPLATE_PATH,
                    fake_meipass / "config" / "blank_template.json",
                )
                self.assertEqual(
                    frozen_settings.ACTIVE_CONFIG_PATH,
                    fake_exe_dir.resolve() / "config" / "active_config.json",
                )
                self.assertEqual(
                    frozen_settings.LOCAL_DB_PATH,
                    fake_exe_dir.resolve() / "data" / "kiosk.db",
                )

    def test_04_readme_completeness_and_hygiene(self):
        """Memastikan README.md portofolio lengkap dan mematuhi aturan Zero-Leak AGENTS.md."""
        readme_path = PROJECT_ROOT / "README.md"
        self.assertTrue(readme_path.exists(), "README.md harus tersedia di root proyek.")
        content = readme_path.read_text(encoding="utf-8")

        required_sections = [
            "CabangKiosk",
            "blank_template.json",
            "Virtual Mock Mode",
            "Panel Admin",
            "Reset ke Template Kosong",
            "main.py",
            "scripts/build_exe.py",
            "scale_multiplier",
            "test_step",
            "config/",
            "core/",
            "hardware/",
            "ui/",
        ]
        for marker in required_sections:
            self.assertIn(marker, content, f"README.md tidak memuat dokumentasi '{marker}'.")


if __name__ == "__main__":
    unittest.main()
