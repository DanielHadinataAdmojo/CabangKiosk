"""
CabangKiosk - Thermal Printer Controller & Virtual Spooler
Mengelola pencetakan struk thermal fisik (58mm/80mm) via Windows Print Spooler (RAW),
serta menyediakan Virtual Mock Printer saat berjalan tanpa perangkat fisik.
- Fail-soft execution: tidak pernah melempar exception fatal yang menghentikan aplikasi.
- VIRTUAL MOCK PRINTER: Mencatat seluruh antrean cetak ke memori (mock spooler)
  dan menyimpan arsip digital di data/receipts/ saat APP_MODE=mock atau printer fisik offline.
- Murni backend tanpa dependensi antarmuka GUI.
"""

from __future__ import annotations

import logging
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config.settings import settings
from core.receipt_builder import receipt_builder

logger = logging.getLogger("CabangKiosk.Printer")

# Dukungan Windows Spooler API
try:
    import win32print
    WIN32PRINT_AVAILABLE = True
except ImportError:
    win32print = None
    WIN32PRINT_AVAILABLE = False


class ThermalPrinter:
    """
    Pengendali printer thermal dengan deteksi otomatis dan Virtual Mock Mode.
    """

    MODE_HARDWARE = "hardware"
    MODE_MOCK = "mock"

    def __init__(self):
        self.lock = threading.RLock()
        env_printer = settings.printer_name
        self.printer_name: Optional[str] = None if (not env_printer or env_printer.lower() == "auto") else env_printer
        self.mode: str = self.MODE_MOCK if settings.is_mock_mode else self.MODE_HARDWARE

        # Virtual Spooler (Antrean Cetak Mock)
        self.mock_spooler_queue: List[Dict[str, Any]] = []
        self.last_printed_receipt: Optional[str] = None
        self.paper_width_mm: int = 58
        self.receipts_dir = settings.DATA_DIR / "receipts"
        self.receipts_dir.mkdir(parents=True, exist_ok=True)

    def configure_printer(self, printer_name: Optional[str] = None, paper_width_mm: int = 58) -> None:
        """Memperbarui nama printer target dan lebar kertas thermal secara dinamis dari konfigurasi."""
        with self.lock:
            clean = (printer_name or "").strip()
            self.printer_name = None if (not clean or clean.lower() == "auto") else clean
            self.paper_width_mm = 80 if int(paper_width_mm) >= 80 else 58
            receipt_builder.paper_width_mm = self.paper_width_mm
            receipt_builder.line_width = 32 if self.paper_width_mm <= 58 else 42

    # -------------------------------------------------------------------------
    # Deteksi Printer Windows
    # -------------------------------------------------------------------------
    def get_installed_printers(self) -> List[str]:
        """Mengambil daftar seluruh nama printer yang terpasang di sistem operasi Windows."""
        printers: List[str] = []
        if WIN32PRINT_AVAILABLE:
            try:
                flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
                enum_result = win32print.EnumPrinters(flags)
                for p in enum_result:
                    printers.append(p[2])
                return printers
            except Exception as e:
                logger.warning("win32print.EnumPrinters error: %s", e)

        # Fallback via PowerShell jika win32print tidak tersedia
        if sys.platform == "win32":
            try:
                import subprocess
                cmd = "Get-Printer | Select-Object -ExpandProperty Name"
                res = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=3)
                if res.returncode == 0:
                    for line in res.stdout.strip().splitlines():
                        name = line.strip()
                        if name and name not in printers:
                            printers.append(name)
            except Exception:
                pass

        return printers

    def find_thermal_printer(self) -> Optional[str]:
        """Mencari nama printer thermal terpasang berdasarkan kata kunci umum."""
        keywords = ("pos-58", "pos58", "pos 58", "eppos", "thermal", "struk", "receipt", "58mm", "80mm", "xprinter")
        installed = self.get_installed_printers()
        for p in installed:
            p_lower = p.lower()
            if any(k in p_lower for k in keywords):
                return p
        return installed[0] if installed else None

    # -------------------------------------------------------------------------
    # Pencetakan Fisik Windows Spooler (RAW)
    # -------------------------------------------------------------------------
    def _print_raw_spooler(self, printer_name: str, raw_bytes: bytes, doc_name: str = "Struk Kiosk") -> Tuple[bool, str]:
        """Mengirim byte stream mentah ke printer spooler Windows menggunakan format RAW."""
        if not WIN32PRINT_AVAILABLE:
            return False, "Modul win32print tidak tersedia untuk pencetakan spooler fisik."

        hprinter = None
        try:
            hprinter = win32print.OpenPrinter(printer_name)
            # Level 1 job info: (docName, outputFile, dataType)
            job_id = win32print.StartDocPrinter(hprinter, 1, (doc_name, None, "RAW"))
            win32print.StartPagePrinter(hprinter)
            win32print.WritePrinter(hprinter, raw_bytes)
            win32print.EndPagePrinter(hprinter)
            win32print.EndDocPrinter(hprinter)
            logger.info("Berhasil mengirim data cetak ke spooler printer '%s' (Job: %s)", printer_name, job_id)
            return True, f"Cetak struk berhasil dikirim ke printer '{printer_name}'."
        except Exception as e:
            logger.error("Gagal mencetak ke printer spooler '%s': %s", printer_name, e)
            return False, f"Gagal mencetak: {e}"
        finally:
            if hprinter:
                try:
                    win32print.ClosePrinter(hprinter)
                except Exception:
                    pass

    # -------------------------------------------------------------------------
    # Alur Pencetakan Utama (Fail-Soft & Mock Handling)
    # -------------------------------------------------------------------------
    def print_receipt(self, order_data: Dict[str, Any]) -> Tuple[bool, str]:
        """
        Mencetak struk transaksi.
        Jika dalam mode mock atau printer fisik tidak ditemukan/gagal,
        otomatis beralih ke Virtual Mock Printer secara halus tanpa menimbulkan crash.
        """
        with self.lock:
            # 1. Selalu buat teks struk dan simpan arsip digital
            receipt_text = receipt_builder.build_text_receipt(order_data)
            save_ok, file_path = receipt_builder.save_digital_receipt(order_data)
            self.last_printed_receipt = receipt_text

            order_no = order_data.get("order_no", "ORD-UNKNOWN")

            # 2. Jika mode mock aktif, gunakan Virtual Spooler
            if settings.is_mock_mode:
                return self._simulate_mock_print(order_no, receipt_text, file_path)

            # 3. Mode Hardware Fisik
            target_printer = self.printer_name or self.find_thermal_printer()
            if not target_printer:
                logger.warning("Tidak ditemukan printer thermal fisik. Mengalihkan ke Virtual Mock Spooler.")
                return self._simulate_mock_print(order_no, receipt_text, file_path, note="Fallback (No hardware printer)")

            escpos_bytes = receipt_builder.build_escpos_bytes(order_data)
            ok, msg = self._print_raw_spooler(target_printer, escpos_bytes, doc_name=f"Struk-{order_no}")

            if ok:
                return True, msg
            else:
                logger.warning("Pencetakan fisik gagal (%s). Mengalihkan ke Virtual Mock Spooler.", msg)
                return self._simulate_mock_print(order_no, receipt_text, file_path, note=f"Fallback (Spooler error: {msg})")

    def _simulate_mock_print(
        self,
        order_no: str,
        receipt_text: str,
        file_path: Optional[Path] = None,
        note: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Mencatat pekerjaan cetak ke Virtual Mock Spooler."""
        record = {
            "order_no": order_no,
            "printed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "receipt_text": receipt_text,
            "digital_file": str(file_path) if file_path else None,
            "is_virtual_mock": True,
            "note": note or "Virtual Mock Print Selesai",
        }
        self.mock_spooler_queue.append(record)
        logger.info("[VIRTUAL MOCK PRINTER] Struk %s berhasil diproses virtual (Queue size: %d)", order_no, len(self.mock_spooler_queue))
        return True, f"[Virtual Mock] Struk {order_no} berhasil dicetak ke memori & arsip digital."

    # -------------------------------------------------------------------------
    # Metode Pemeriksaan Virtual Spooler (Untuk Pengujian & Portofolio)
    # -------------------------------------------------------------------------
    def get_last_printed_receipt(self) -> Optional[str]:
        """Mengambil teks struk terakhir yang dicetak."""
        with self.lock:
            return self.last_printed_receipt

    def get_mock_queue(self) -> List[Dict[str, Any]]:
        """Mengambil seluruh riwayat antrean Virtual Spooler."""
        with self.lock:
            return list(self.mock_spooler_queue)

    def clear_mock_queue(self):
        """Membersihkan antrean Virtual Spooler."""
        with self.lock:
            self.mock_spooler_queue.clear()


# Instans global thermal printer
printer_controller = ThermalPrinter()
