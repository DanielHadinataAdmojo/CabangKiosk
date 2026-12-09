"""
CabangKiosk - Pytest Global Isolation Fixtures (conftest.py)

Menjamin seluruh pengujian otomatis (unittest & pytest) berjalan 100% terisolasi
di dalam direktori temporer (tmp_path):
- Tidak pernah membaca/menulis ke bigklin_local.db maupun data/kiosk.db asli.
- Tidak pernah mengubah config/blank_template.json maupun config/active_config.json asli.
- Tidak pernah meninggalkan file sisa (.db, .log, .tmp, arsip struk) di direktori proyek.
"""

from __future__ import annotations

import gc
import shutil
import sys
from pathlib import Path
from typing import Dict

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from core.receipt_builder import receipt_builder
from hardware.printer import printer_controller

REAL_BLANK_TEMPLATE_PATH = PROJECT_ROOT / "config" / "blank_template.json"


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    """
    Fixture isolasi otomatis (autouse=True) yang mengarahkan seluruh path runtime
    (SQLite DB, active_config.json, salinan blank_template.json, arsip struk, dan log)
    ke dalam tmp_path untuk setiap sesi pengujian.
    """
    tmp_config_dir = tmp_path / "config"
    tmp_data_dir = tmp_path / "data"
    tmp_receipts_dir = tmp_data_dir / "receipts"
    tmp_logs_dir = tmp_path / "logs"

    tmp_config_dir.mkdir(parents=True, exist_ok=True)
    tmp_data_dir.mkdir(parents=True, exist_ok=True)
    tmp_receipts_dir.mkdir(parents=True, exist_ok=True)
    tmp_logs_dir.mkdir(parents=True, exist_ok=True)

    # Salin template kosong asli ke tmp_path agar berkas repositori tidak pernah dimodifikasi
    tmp_blank_template = tmp_config_dir / "blank_template.json"
    if REAL_BLANK_TEMPLATE_PATH.exists():
        shutil.copy2(REAL_BLANK_TEMPLATE_PATH, tmp_blank_template)

    tmp_active_config = tmp_config_dir / "active_config.json"
    tmp_local_db = tmp_data_dir / "kiosk.db"

    # Arahkan seluruh atribut path runtime pada singleton settings ke tmp_path
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_config_dir, raising=False)
    monkeypatch.setattr(settings, "DATA_DIR", tmp_data_dir, raising=False)
    monkeypatch.setattr(settings, "BLANK_TEMPLATE_PATH", tmp_blank_template, raising=False)
    monkeypatch.setattr(settings, "ACTIVE_CONFIG_PATH", tmp_active_config, raising=False)
    monkeypatch.setattr(settings, "LOCAL_DB_PATH", tmp_local_db, raising=False)

    # Arahkan direktori arsip struk Virtual Mock Printer & ReceiptBuilder ke tmp_path
    monkeypatch.setattr(printer_controller, "receipts_dir", tmp_receipts_dir, raising=False)
    monkeypatch.setattr(receipt_builder, "receipts_dir", tmp_receipts_dir, raising=False)
    printer_controller.clear_mock_queue()
    gc.collect()

    # Paksa Virtual Mock Mode & kosongkan variabel kredensial eksternal agar terisolasi total
    monkeypatch.setenv("APP_MODE", "mock")
    for env_key in (
        "DB_HOST",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
        "PAYMENT_SERVER_KEY",
        "PAYMENT_CLIENT_KEY",
    ):
        monkeypatch.delenv(env_key, raising=False)

    yield {
        "root": tmp_path,
        "config_dir": tmp_config_dir,
        "data_dir": tmp_data_dir,
        "receipts_dir": tmp_receipts_dir,
        "logs_dir": tmp_logs_dir,
        "blank_template": tmp_blank_template,
        "active_config": tmp_active_config,
        "local_db": tmp_local_db,
    }

    printer_controller.clear_mock_queue()
    gc.collect()
