"""
CabangKiosk - Settings & Environment Configuration Module
Membaca variabel lingkungan (.env) dengan fallback yang aman, tanpa kredensial hardcode.
Semua path berbasis pathlib.Path relatif terhadap root proyek.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
    DOTENV_AVAILABLE = True
except ImportError:
    DOTENV_AVAILABLE = False


class Settings:
    """Manajer pengaturan global aplikasi CabangKiosk."""

    def __init__(self):
        # Resolusi path relatif (mendukung mode Python langsung maupun bundle PyInstaller .exe)
        is_frozen = getattr(sys, "frozen", False)
        if is_frozen:
            self.PROJECT_ROOT = Path(sys.executable).resolve().parent
            self.RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", self.PROJECT_ROOT))
        else:
            self.PROJECT_ROOT = Path(__file__).resolve().parent.parent
            self.RESOURCE_ROOT = self.PROJECT_ROOT

        self.CONFIG_DIR = self.PROJECT_ROOT / "config"
        self.DATA_DIR = self.PROJECT_ROOT / "data"
        self.ASSETS_DIR = self.RESOURCE_ROOT / "assets"
        self.DOCS_DIR = self.PROJECT_ROOT / "docs"

        # Pastikan direktori runtime esensial selalu ada
        self.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self.DATA_DIR.mkdir(parents=True, exist_ok=True)

        # File konfigurasi (template read-only dari RESOURCE_ROOT, runtime aktif di PROJECT_ROOT)
        bundled_template = self.RESOURCE_ROOT / "config" / "blank_template.json"
        self.BLANK_TEMPLATE_PATH = (
            bundled_template if bundled_template.exists() else (self.CONFIG_DIR / "blank_template.json")
        )
        self.ACTIVE_CONFIG_PATH = self.CONFIG_DIR / "active_config.json"
        self.LOCAL_DB_PATH = self.DATA_DIR / "kiosk.db"

        # Muat variabel lingkungan dari .env jika ada
        env_file = self.PROJECT_ROOT / ".env"
        if env_file.exists() and DOTENV_AVAILABLE:
            load_dotenv(dotenv_path=env_file, override=False)

    # -------------------------------------------------------------------------
    # Mode Aplikasi & Perilaku Hardware
    # -------------------------------------------------------------------------
    @property
    def app_mode(self) -> str:
        """Mode aplikasi: 'mock' (default tanpa perangkat fisik) atau 'production'."""
        return os.getenv("APP_MODE", "mock").lower().strip()

    @property
    def is_mock_mode(self) -> bool:
        """Apakah aplikasi berjalan dalam mode simulasi/mock tanpa perangkat fisik."""
        return self.app_mode != "production"

    # -------------------------------------------------------------------------
    # Database Lingkungan
    # -------------------------------------------------------------------------
    @property
    def db_host(self) -> str:
        return os.getenv("DB_HOST", "").strip()

    @property
    def db_port(self) -> int:
        try:
            return int(os.getenv("DB_PORT", "3306"))
        except ValueError:
            return 3306

    @property
    def db_name(self) -> str:
        return os.getenv("DB_NAME", "").strip()

    @property
    def db_user(self) -> str:
        return os.getenv("DB_USER", "").strip()

    @property
    def db_password(self) -> str:
        return os.getenv("DB_PASSWORD", "").strip()

    @property
    def has_cloud_database(self) -> bool:
        """Mengecek apakah konfigurasi database online terisi lengkap."""
        return bool(self.db_host and self.db_name and self.db_user)

    # -------------------------------------------------------------------------
    # Payment Gateway (Midtrans)
    # -------------------------------------------------------------------------
    @property
    def payment_server_key(self) -> str:
        return os.getenv("PAYMENT_SERVER_KEY", "").strip()

    @property
    def payment_client_key(self) -> str:
        return os.getenv("PAYMENT_CLIENT_KEY", "").strip()

    @property
    def payment_is_production(self) -> bool:
        val = os.getenv("PAYMENT_IS_PRODUCTION", "false").lower().strip()
        return val in ("true", "1", "yes")

    # -------------------------------------------------------------------------
    # Hardware Serial & Printer
    # -------------------------------------------------------------------------
    @property
    def scale_port(self) -> str:
        return os.getenv("SCALE_PORT", "COM3").strip()

    @property
    def scale_baudrate(self) -> int:
        try:
            return int(os.getenv("SCALE_BAUDRATE", "115200"))
        except ValueError:
            return 115200

    @property
    def printer_name(self) -> str:
        return os.getenv("PRINTER_NAME", "auto").strip()


# Instance singleton pengaturan
settings = Settings()
