"""
CabangKiosk - IoT Scale Reader Module (Load Cell HX711 & ESP32/NodeMCU)
Membaca beban secara real-time dari mikrokontroler timbangan melalui port serial USB (pyserial).
- Dilengkapi isolasi port & proteksi konflik proses ganda.
- PERSISTENSI SKALA KALIBRASI (scale_multiplier): tersimpan permanen di database/metadata
  agar tidak kembali ke 1.0 saat aplikasi di-restart maupun setelah firmware mikrokontroler di-flash.
- VIRTUAL MOCK SCALE: Aktif otomatis saat APP_MODE=mock atau ketika hardware fisik tidak terhubung.
- Murni backend tanpa dependensi GUI.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from config.settings import settings
from core.database import db

logger = logging.getLogger("CabangKiosk.ScaleReader")

try:
    import serial
    import serial.tools.list_ports
    SERIAL_AVAILABLE = True
except ImportError:
    serial = None
    SERIAL_AVAILABLE = False
    logger.info("pyserial tidak terpasang. Mode serial fisik dinonaktifkan.")

# Format data yang dikirim firmware mikrokontroler (ESP32/ESP8266 + HX711)
_KV_PATTERN = re.compile(
    r"(?<![A-Za-z])(KG|WEIGHT|BERAT|LOADCELL|NET|W)\s*[:=]\s*([-+]?\d+(?:[.,]\d+)?)\s*(kg|gr|gram|g)?",
    re.IGNORECASE,
)
_BARE_PATTERN = re.compile(r"^\s*([-+]?\d+(?:[.,]\d+)?)\s*(kg|gr|gram|g)?\s*$", re.IGNORECASE)

# Filter baris bootloader ESP yang harus diabaikan
_BOOT_PREFIXES = (
    "ets ", "rst:", "configsip", "clk_drv", "mode:", "load:", "ho ", "entry",
    "boot:", "csum", "chksum", "wdt", "guru", "backtrace", "flash will be",
)


class ScaleReader:
    """
    Manajer timbangan IoT dengan dukungan hardware serial dan Virtual Mock.
    Menjamin persistensi kalibrasi software dan stabilitas pembacaan.
    """

    MODE_MOCK = "mock"
    MODE_SERIAL = "serial"
    MODE_DISCONNECTED = "disconnected"

    def __init__(self, db_manager=None):
        self.db = db_manager or db
        self.lock = threading.RLock()
        self.running = False
        self.thread: Optional[threading.Thread] = None

        # State Pembacaan
        self.current_weight: float = 0.0      # Berat bersih (net) terkalibrasi
        self.gross_weight: float = 0.0        # Berat kotor setelah smoothing
        self.last_gross_raw: float = 0.0      # Berat kotor mentah sebelum dikali multiplier
        self.tare_offset: float = 0.0         # Nilai tara
        self.is_connected: bool = False
        self.is_stable: bool = False
        self.mode: str = self.MODE_MOCK if settings.is_mock_mode else self.MODE_DISCONNECTED

        # Buffer smoothing
        self._samples: deque = deque(maxlen=8)
        self._stable_window: deque = deque(maxlen=4)
        self.stable_tolerance: float = 0.05   # Toleransi stabil (kg)

        # Multiplier Kalibrasi Persisten
        self.scale_multiplier: float = 1.0
        self.multiplier_source: str = "DEFAULT"
        self.calibrated_at: str = "-"
        self.reference_kg: float = 0.0
        self._load_persisted_multiplier()

        # Koneksi Serial Fisik
        self.ser = None
        self.port: str = settings.scale_port
        self.baudrate: int = settings.scale_baudrate

        # Callbacks / Listeners
        self._weight_listeners: List[Callable[[float, bool], None]] = []
        self._status_listeners: List[Callable[[str, bool], None]] = []

    def configure_serial(self, port: str, baudrate: int = 115200) -> None:
        """Memperbarui konfigurasi port serial & baudrate timbangan secara aman."""
        with self.lock:
            clean_port = (port or "").strip()
            if clean_port:
                self.port = clean_port
            try:
                br = int(baudrate)
                if br > 0:
                    self.baudrate = br
            except (ValueError, TypeError):
                pass

    # -------------------------------------------------------------------------
    # Persistensi Kalibrasi (scale_multiplier)
    # -------------------------------------------------------------------------
    def _get_fallback_calibration_file(self) -> Path:
        """File cadangan lokal untuk menyimpan kalibrasi jika database sqlite belum tersedia."""
        return settings.DATA_DIR / "scale_calibration.json"

    def _load_persisted_multiplier(self):
        """Memuat faktor pengali kalibrasi tersimpan dari database metadata atau file lokal."""
        with self.lock:
            # 1. Coba dari tabel kiosk_metadata
            try:
                raw_mult = self.db.get_metadata("scale_multiplier")
                if raw_mult:
                    self.scale_multiplier = float(raw_mult)
                    self.multiplier_source = self.db.get_metadata("scale_multiplier_source", "PERSISTED")
                    self.calibrated_at = self.db.get_metadata("scale_calibrated_at", "-")
                    self.reference_kg = float(self.db.get_metadata("scale_reference_kg", "0.0"))
                    logger.info("Faktor kalibrasi timbangan dimuat dari DB: %.6f (%s)", self.scale_multiplier, self.multiplier_source)
                    return
            except Exception as e:
                logger.warning("Gagal memuat kalibrasi dari metadata DB: %s", e)

            # 2. Coba dari file cadangan scale_calibration.json
            cal_file = self._get_fallback_calibration_file()
            if cal_file.exists():
                try:
                    data = json.loads(cal_file.read_text(encoding="utf-8"))
                    self.scale_multiplier = float(data.get("scale_multiplier", 1.0))
                    self.multiplier_source = data.get("multiplier_source", "FILE_PERSISTED")
                    self.calibrated_at = data.get("calibrated_at", "-")
                    self.reference_kg = float(data.get("reference_kg", 0.0))
                    logger.info("Faktor kalibrasi dimuat dari file cadangan: %.6f", self.scale_multiplier)
                    return
                except Exception as e:
                    logger.warning("Gagal memuat kalibrasi dari file cadangan: %s", e)

            self.scale_multiplier = 1.0
            self.multiplier_source = "DEFAULT"

    def persist_multiplier(self, multiplier: float, source: str = "CALIBRATED", reference_kg: float = 0.0):
        """Menyimpan faktor pengali kalibrasi secara permanen ke database dan file cadangan."""
        with self.lock:
            self.scale_multiplier = float(multiplier)
            self.multiplier_source = source
            from core.database import now_wib_iso
            self.calibrated_at = now_wib_iso()
            self.reference_kg = float(reference_kg)

            # 1. Simpan ke Database Metadata
            try:
                self.db.set_metadata("scale_multiplier", str(self.scale_multiplier))
                self.db.set_metadata("scale_multiplier_source", self.multiplier_source)
                self.db.set_metadata("scale_calibrated_at", self.calibrated_at)
                self.db.set_metadata("scale_reference_kg", str(self.reference_kg))
            except Exception as e:
                logger.error("Gagal menyimpan metadata kalibrasi ke DB: %s", e)

            # 2. Simpan ke File Cadangan
            try:
                cal_file = self._get_fallback_calibration_file()
                payload = {
                    "scale_multiplier": self.scale_multiplier,
                    "multiplier_source": self.multiplier_source,
                    "calibrated_at": self.calibrated_at,
                    "reference_kg": self.reference_kg,
                }
                cal_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                logger.info("Kalibrasi timbangan berhasil dipermanenkan: %.6f (Ref: %.2f Kg)", self.scale_multiplier, self.reference_kg)
            except Exception as e:
                logger.error("Gagal menyimpan kalibrasi ke file cadangan: %s", e)

    def calibrate_with_reference(self, reference_kg: float) -> Tuple[bool, float, str]:
        """
        Wizard kalibrasi software 2-titik:
        Menyesuaikan multiplier berdasarkan objek referensi nyata (misal: botol air 0.60 kg).
        Multiplier baru = reference_kg / raw_reading.
        """
        with self.lock:
            if reference_kg <= 0.05:
                return False, self.scale_multiplier, "Beban referensi kalibrasi minimal 0.05 Kg."

            # Gunakan bacaan kotor mentah sebelum multiplier
            current_raw = self.last_gross_raw if self.last_gross_raw > 0 else (self.gross_weight / (self.scale_multiplier or 1.0))
            if current_raw <= 0.01:
                return False, self.scale_multiplier, "Tidak ada beban terdeteksi pada sensor untuk kalibrasi."

            new_multiplier = round(reference_kg / current_raw, 6)
            self.persist_multiplier(new_multiplier, source="CALIBRATED", reference_kg=reference_kg)

            # Perbarui pembacaan saat ini
            self.gross_weight = current_raw * new_multiplier
            self.current_weight = max(0.0, self.gross_weight - self.tare_offset)
            self._notify_weight()

            return True, new_multiplier, f"Kalibrasi berhasil. Multiplier baru: {new_multiplier:.6f}"

    # -------------------------------------------------------------------------
    # Operasi Penimbangan & Tare
    # -------------------------------------------------------------------------
    def tare(self):
        """Mereset titik nol timbangan (Tara)."""
        with self.lock:
            self.tare_offset = self.gross_weight
            self.current_weight = 0.0
            self._notify_weight()
            logger.info("Timbangan di-tara (Offset: %.3f Kg)", self.tare_offset)

    def reset_tare(self):
        """Menghapus nilai tara."""
        with self.lock:
            self.tare_offset = 0.0
            self.current_weight = max(0.0, self.gross_weight)
            self._notify_weight()

    def get_weight(self) -> float:
        """Mengambil berat bersih terkini dalam satuan Kg (dibulatkan 2 desimal)."""
        with self.lock:
            return round(self.current_weight, 2)

    # -------------------------------------------------------------------------
    # Virtual Mock Scale Mode
    # -------------------------------------------------------------------------
    def set_simulated_weight(self, weight_kg: float, is_stable: bool = True):
        """
        Mengatur nilai berat simulasi untuk pengujian otomatis tanpa hardware fisik.
        Tersedia saat mode mock aktif.
        """
        with self.lock:
            w = max(0.0, float(weight_kg))
            self.last_gross_raw = w / (self.scale_multiplier or 1.0)
            self.gross_weight = w
            self.current_weight = max(0.0, w - self.tare_offset)
            self.is_stable = is_stable
            self.is_connected = True
            self.mode = self.MODE_MOCK
            self._notify_weight()
            self._notify_status("Virtual Mock Scale Aktif", True)

    # -------------------------------------------------------------------------
    # Parser Data Mentah Mikrokontroler
    # -------------------------------------------------------------------------
    def parse_weight_string(self, raw_str: str) -> Optional[float]:
        """
        Mengekstrak angka desimal dari berbagai format data serial mikrokontroler:
        - "KG:2.51|RAW:7397|PIN:18,19" -> 2.51
        - '{"weight": 3.45, "unit": "kg"}' -> 3.45
        - "WEIGHT: 4.20 kg" -> 4.20
        - "1.85" -> 1.85
        """
        if not raw_str or not raw_str.strip():
            return None

        line = raw_str.strip()
        lower = line.lower()

        # Abaikan log bootloader
        for pfx in _BOOT_PREFIXES:
            if lower.startswith(pfx):
                return None

        # Coba format JSON
        if "{" in line and "}" in line:
            try:
                start = line.find("{")
                end = line.rfind("}") + 1
                data = json.loads(line[start:end])
                for key in ("weight", "kg", "berat", "w"):
                    if key in data:
                        val = float(data[key])
                        unit = str(data.get("unit", "kg")).lower()
                        if unit in ("g", "gr", "gram"):
                            val /= 1000.0
                        return val
            except Exception:
                pass

        # Coba format Key-Value regex
        kv_match = _KV_PATTERN.search(line)
        if kv_match:
            try:
                num_str = kv_match.group(2).replace(",", ".")
                val = float(num_str)
                unit = (kv_match.group(3) or "").lower()
                if unit in ("g", "gr", "gram"):
                    val /= 1000.0
                return val
            except Exception:
                pass

        # Coba format angka polos
        bare_match = _BARE_PATTERN.match(line)
        if bare_match:
            try:
                num_str = bare_match.group(1).replace(",", ".")
                val = float(num_str)
                unit = (bare_match.group(2) or "").lower()
                if unit in ("g", "gr", "gram"):
                    val /= 1000.0
                return val
            except Exception:
                pass

        return None

    def _ingest_sample(self, raw_kg: float):
        """Memproses sampel berat mentah dengan smoothing dan pengali kalibrasi."""
        with self.lock:
            self.last_gross_raw = raw_kg
            scaled_kg = raw_kg * self.scale_multiplier

            # Filter outlier & smoothing
            self._samples.append(scaled_kg)
            sorted_samples = sorted(self._samples)
            if len(sorted_samples) >= 4:
                # Trimmed mean
                trim_cut = 1
                mid = sorted_samples[trim_cut:-trim_cut]
                smoothed = sum(mid) / len(mid)
            else:
                smoothed = sum(sorted_samples) / len(sorted_samples)

            self.gross_weight = smoothed
            self.current_weight = max(0.0, smoothed - self.tare_offset)

            # Deteksi stabil
            self._stable_window.append(self.current_weight)
            if len(self._stable_window) >= 3:
                spread = max(self._stable_window) - min(self._stable_window)
                self.is_stable = spread <= self.stable_tolerance
            else:
                self.is_stable = False

            self._notify_weight()

    # -------------------------------------------------------------------------
    # Proteksi Konflik Port Serial
    # -------------------------------------------------------------------------
    @staticmethod
    def detect_duplicate_processes() -> List[int]:
        """Mendeteksi ID proses (PID) lain yang mungkin mengunci port serial."""
        duplicate_pids = []
        if sys.platform != "win32":
            return duplicate_pids

        try:
            import os
            import subprocess
            current_pid = os.getpid()
            cmd = 'tasklist /FI "IMAGENAME eq CabangKiosk.exe" /FO CSV /NH'
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=3)
            for line in res.stdout.strip().splitlines():
                parts = line.replace('"', '').split(",")
                if len(parts) >= 2:
                    try:
                        pid = int(parts[1])
                        if pid != current_pid and pid > 0:
                            duplicate_pids.append(pid)
                    except ValueError:
                        pass
        except Exception:
            pass
        return duplicate_pids

    # -------------------------------------------------------------------------
    # Siklus Hidup Worker Background
    # -------------------------------------------------------------------------
    def add_weight_listener(self, callback: Callable[[float, bool], None]):
        """Menambahkan pendengar pembaruan berat (berat, is_stable)."""
        with self.lock:
            if callback not in self._weight_listeners:
                self._weight_listeners.append(callback)

    def add_status_listener(self, callback: Callable[[str, bool], None]):
        """Menambahkan pendengar status koneksi hardware."""
        with self.lock:
            if callback not in self._status_listeners:
                self._status_listeners.append(callback)

    def _notify_weight(self):
        for cb in list(self._weight_listeners):
            try:
                cb(round(self.current_weight, 2), self.is_stable)
            except Exception as e:
                logger.error("Error pada callback weight listener: %s", e)

    def _notify_status(self, msg: str, is_connected: bool):
        for cb in list(self._status_listeners):
            try:
                cb(msg, is_connected)
            except Exception as e:
                logger.error("Error pada callback status listener: %s", e)

    def start(self):
        """Memulai pemantauan timbangan di latar belakang."""
        with self.lock:
            if self.running:
                return
            self.running = True

            if settings.is_mock_mode:
                self.mode = self.MODE_MOCK
                self.is_connected = True
                self._notify_status("Virtual Mock Scale Aktif", True)
                return

            self.thread = threading.Thread(target=self._serial_worker_loop, daemon=True)
            self.thread.start()
            logger.info("IoT Scale Worker loop dimulai.")

    def stop(self):
        """Menghentikan thread pembacaan timbangan."""
        with self.lock:
            self.running = False
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
            self.is_connected = False

    def _serial_worker_loop(self):
        """Loop worker background untuk membaca serial port mikrokontroler."""
        while self.running:
            if not SERIAL_AVAILABLE:
                time.sleep(2)
                continue

            try:
                if not self.ser or not self.ser.is_open:
                    self.ser = serial.Serial(
                        port=self.port,
                        baudrate=self.baudrate,
                        timeout=0.5,
                    )
                    # Nonaktifkan DTR/RTS agar ESP32 tidak tertahan di bootloader
                    self.ser.dtr = False
                    self.ser.rts = False
                    self.is_connected = True
                    self.mode = self.MODE_SERIAL
                    self._notify_status(f"Terhubung ke Timbangan ({self.port})", True)

                line_bytes = self.ser.readline()
                if line_bytes:
                    line_str = line_bytes.decode("utf-8", errors="ignore").strip()
                    parsed = self.parse_weight_string(line_str)
                    if parsed is not None:
                        self._ingest_sample(parsed)

            except Exception as e:
                self.is_connected = False
                self.mode = self.MODE_DISCONNECTED
                if self.ser:
                    try:
                        self.ser.close()
                    except Exception:
                        pass
                    self.ser = None
                time.sleep(1.5)


# Instans global scale reader
scale_reader = ScaleReader()
