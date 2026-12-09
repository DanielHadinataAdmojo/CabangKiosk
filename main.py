"""
CabangKiosk - Main Application Entry Point
Titik masuk tunggal untuk menjalankan aplikasi layar sentuh CabangKiosk.

Penggunaan:
    python main.py               # Jalankan antarmuka kios (mode mengikuti .env, default: mock)
    python main.py --mock        # Paksa jalankan dalam Virtual Mock Mode tanpa hardware fisik
    python main.py --production  # Jalankan dalam mode produksi (fallback aman bila hardware offline)
    python main.py --check       # Diagnostik awal non-GUI (cek konfigurasi, DB, dan hardware)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

APP_NAME = "CabangKiosk"
APP_VERSION = "1.0.0"

# Pastikan root proyek selalu berada di sys.path
PROJECT_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def enable_windows_dpi_awareness() -> None:
    """
    Menyamakan perilaku DPI awareness Windows antara mode skrip Python (terminal)
    dan mode frozen PyInstaller (.exe) agar skala font & tinggi dialog 100% konsisten.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def setup_logging(log_dir: Path) -> logging.Logger:
    """Menginisialisasi logging standar ke konsol dan file runtime data/kiosk.log."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "kiosk.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    if not root_logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(fmt)
        root_logger.addHandler(stream_handler)

        try:
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setFormatter(fmt)
            root_logger.addHandler(file_handler)
        except Exception:
            pass

    return logging.getLogger(APP_NAME)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Membaca argumen baris perintah untuk memudahkan pengujian maupun demo portofolio."""
    parser = argparse.ArgumentParser(
        prog="CabangKiosk",
        description="CabangKiosk - Aplikasi Kios Layar Sentuh Modular & Netral Bisnis",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--mock",
        action="store_true",
        help="Jalankan aplikasi dalam Virtual Mock Mode (tanpa perangkat keras fisik).",
    )
    mode_group.add_argument(
        "--production",
        action="store_true",
        help="Jalankan aplikasi dalam mode produksi.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Jalankan pemeriksaan kesiapan sistem non-GUI lalu keluar.",
    )
    return parser.parse_args(argv)


def run_startup_check() -> int:
    """Menjalankan diagnostik awal tanpa membuka jendela GUI dan tanpa menyisipkan data dummy."""
    from config.settings import settings
    from config.template_manager import is_business_configured, load_active_config
    from core.database import db
    from hardware.payment import payment_gateway
    from hardware.printer import printer_controller
    from hardware.scale_reader import ScaleReader, scale_reader

    cfg = load_active_config()
    configured = is_business_configured(cfg)
    db_status = db.get_connection_status()
    dup_pids = [] if settings.is_mock_mode else ScaleReader.detect_duplicate_processes()

    print(f"=== {APP_NAME} v{APP_VERSION} - Startup Diagnostics ===")
    print(f"Mode Aplikasi    : {settings.app_mode.upper()} (Mock={settings.is_mock_mode})")
    print(f"Status Template  : {'TERKONFIGURASI' if configured else 'TEMPLATE KOSONG (Siap Setup Admin)'}")
    print(f"Nama Usaha Aktif : {cfg.get('business', {}).get('name') or '(Belum diisi)'}")
    print(f"Database Lokal   : {'AKTIF' if db_status['local_active'] else 'OFFLINE'} ({db_status['local_db']})")
    print(f"Database Cloud   : {'AKTIF' if db_status['cloud_active'] else 'OFFLINE / LOKAL PENUH'}")
    print(f"Timbangan        : mode={scale_reader.mode}, multiplier={scale_reader.scale_multiplier:.6f} ({scale_reader.multiplier_source})")
    print(f"Printer          : mode={printer_controller.mode}")
    print(f"Payment Gateway  : mode={'mock' if payment_gateway.is_mock else 'real'}")
    if dup_pids:
        print(f"Peringatan Port  : Terdeteksi proses ganda PID={dup_pids}")
    print("Status           : READY")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Siklus hidup utama aplikasi CabangKiosk."""
    args = parse_args(argv)

    # Override APP_MODE sebelum modul konfigurasi & hardware diimpor
    if args.mock:
        os.environ["APP_MODE"] = "mock"
    elif args.production:
        os.environ["APP_MODE"] = "production"

    from config.settings import settings

    logger = setup_logging(settings.DATA_DIR)

    if args.check:
        return run_startup_check()

    enable_windows_dpi_awareness()

    from core.database import db
    from hardware.scale_reader import ScaleReader, scale_reader
    from ui.customer_kiosk import CustomerKioskApp

    logger.info("=" * 60)
    logger.info("Memulai %s v%s (mode=%s)...", APP_NAME, APP_VERSION, settings.app_mode)
    logger.info("Project Root: %s", settings.PROJECT_ROOT)

    # Pastikan akun admin awal tersedia tanpa menyuntikkan data bisnis atau transaksi dummy
    db.ensure_default_admin()

    # Deteksi potensi konflik port serial dari proses ganda (hanya saat mode hardware produksi)
    if not settings.is_mock_mode:
        dup_pids = ScaleReader.detect_duplicate_processes()
        if dup_pids:
            logger.warning(
                "Terdeteksi proses %s lain yang sedang berjalan (PID: %s). Tutup instans lama jika port serial terkunci.",
                APP_NAME,
                dup_pids,
            )

    logger.info(
        "Kalibrasi timbangan aktif: multiplier=%.6f (%s)",
        scale_reader.scale_multiplier,
        scale_reader.multiplier_source,
    )
    logger.info("=" * 60)

    try:
        app = CustomerKioskApp()
        app.run()
        return 0
    except KeyboardInterrupt:
        logger.info("Aplikasi dihentikan oleh pengguna.")
        return 0
    except Exception as exc:
        logger.critical("Kesalahan fatal saat menjalankan %s: %s", APP_NAME, exc, exc_info=True)
        return 1
    finally:
        try:
            scale_reader.stop()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
