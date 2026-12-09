"""
CabangKiosk - BYOK (Bring Your Own Key) Payment Credential Manager
Mengelola konfigurasi pembayaran Dual-Mode sesuai aturan Zero-Leak AGENTS.md:
1. Default Portofolio: Virtual Mock Mode aktif otomatis saat belum ada kunci lokal.
2. BYOK Opsional: Mendukung input manual maupun pembacaan satu kali dari berkas .txt
   eksternal (tanpa menyalin berkas .txt ke dalam folder proyek atau dist/).
3. Deteksi Otomatis: Mengenali mode Midtrans Sandbox vs Midtrans Production dari awalan kunci.
4. Masking Aman: Hanya menampilkan 4 karakter terakhir di antarmuka (contoh: ••••••••X9IV).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from config.settings import settings
from config.template_manager import load_active_config, save_active_config

logger = logging.getLogger("CabangKiosk.BYOK")

PAYMENT_MODE_MOCK = "mock"
PAYMENT_MODE_SANDBOX = "sandbox"
PAYMENT_MODE_PRODUCTION = "production"

PAYMENT_MODE_LABELS = {
    PAYMENT_MODE_MOCK: "Virtual Mock Mode",
    PAYMENT_MODE_SANDBOX: "Midtrans Sandbox",
    PAYMENT_MODE_PRODUCTION: "Midtrans Production",
}

SANDBOX_SERVER_PREFIX = "SB-Mid-server-"
PROD_SERVER_PREFIX = "Mid-server-"
SANDBOX_CLIENT_PREFIX = "SB-Mid-client-"
PROD_CLIENT_PREFIX = "Mid-client-"

_VALID_KEY_CHARS_RE = re.compile(r"^[A-Za-z0-9_\-]+$")


def mask_api_key(key: str) -> str:
    """
    Menyamarkan kunci API agar aman ditampilkan di Panel Admin.
    Hanya memperlihatkan maksimal 4 karakter terakhir (misal: ••••••••X9IV).
    """
    clean = (key or "").strip()
    if not clean:
        return ""
    if len(clean) <= 4:
        return "••••"
    return f"••••••••{clean[-4:]}"


def detect_midtrans_key_mode(server_key: str) -> Optional[str]:
    """
    Mendeteksi mode Midtrans dari awalan Server Key:
    - Awalan Sandbox -> 'sandbox'
    - Awalan Production -> 'production'
    - Tidak sesuai / placeholder -> None
    """
    clean = (server_key or "").strip()
    if not clean or "YOUR_" in clean.upper():
        return None

    if clean.startswith(SANDBOX_SERVER_PREFIX):
        suffix = clean[len(SANDBOX_SERVER_PREFIX):]
        if len(suffix) >= 6 and _VALID_KEY_CHARS_RE.match(suffix):
            return PAYMENT_MODE_SANDBOX
        return None

    if clean.startswith(PROD_SERVER_PREFIX):
        suffix = clean[len(PROD_SERVER_PREFIX):]
        if len(suffix) >= 6 and _VALID_KEY_CHARS_RE.match(suffix):
            return PAYMENT_MODE_PRODUCTION
        return None

    return None


def parse_midtrans_key_text(raw_text: str) -> Tuple[bool, Dict[str, Any], str]:
    """
    Mengekstrak dan memvalidasi Server Key (serta opsional Client Key & Key Name)
    dari teks input manual maupun isi berkas .txt (format 'API Key: ...' atau kunci langsung).
    """
    text = (raw_text or "").strip()
    if not text:
        return False, {}, "Teks atau berkas kunci API kosong."

    server_key = ""
    client_key = ""
    key_name = ""

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        # Pisahkan pasangan Label: Nilai atau ENV_KEY=Nilai bila ada
        sep = ":" if ":" in line else ("=" if "=" in line else None)
        if sep is not None:
            left, right = line.split(sep, 1)
            label_low = left.strip().lower()
            val = right.strip().strip("\"'")

            if label_low in ("key name", "name", "nama kunci", "label"):
                key_name = val
                continue

            if label_low in (
                "api key",
                "server key",
                "payment_server_key",
                "midtrans_server_key",
                "server_key",
            ):
                server_key = val
                continue

            if label_low in (
                "client key",
                "payment_client_key",
                "midtrans_client_key",
                "client_key",
            ):
                client_key = val
                continue

        # Fallback: cari token langsung yang memiliki awalan kunci Midtrans
        for token in re.split(r"[\s,;\"']+", line):
            tok = token.strip()
            if not server_key and (
                tok.startswith(SANDBOX_SERVER_PREFIX) or tok.startswith(PROD_SERVER_PREFIX)
            ):
                server_key = tok
            elif not client_key and (
                tok.startswith(SANDBOX_CLIENT_PREFIX) or tok.startswith(PROD_CLIENT_PREFIX)
            ):
                client_key = tok

    if not server_key:
        return (
            False,
            {},
            "Format Server Key Midtrans tidak ditemukan. Pastikan diawali "
            f"'{SANDBOX_SERVER_PREFIX}' (Sandbox) atau '{PROD_SERVER_PREFIX}' (Production).",
        )

    detected_mode = detect_midtrans_key_mode(server_key)
    if detected_mode is None:
        return (
            False,
            {},
            "Server Key Midtrans tidak valid atau terlalu pendek. Periksa kembali isi kunci Anda.",
        )

    is_prod = detected_mode == PAYMENT_MODE_PRODUCTION
    mode_lbl = PAYMENT_MODE_LABELS[detected_mode]
    parsed = {
        "server_key": server_key,
        "client_key": client_key,
        "key_name": key_name,
        "mode": detected_mode,
        "mode_label": mode_lbl,
        "is_production": is_prod,
        "masked_server_key": mask_api_key(server_key),
    }
    return True, parsed, f"Kunci berhasil divalidasi sebagai {mode_lbl} ({parsed['masked_server_key']})."


def parse_midtrans_key_file(file_path: Union[str, Path]) -> Tuple[bool, Dict[str, Any], str]:
    """
    Membaca berkas .txt eksternal secara read-only satu kali di memori tanpa pernah
    menyalin berkas .txt tersebut ke dalam direktori proyek maupun folder distribusi.
    """
    src = Path(file_path)
    if not src.exists() or not src.is_file():
        return False, {}, "Berkas .txt yang dipilih tidak ditemukan."
    if src.suffix.lower() not in (".txt", ".env", ".cfg", ".conf"):
        return False, {}, "Pilih berkas teks (.txt) yang berisi kunci API Midtrans."
    try:
        if src.stat().st_size > 64 * 1024:
            return False, {}, "Ukuran berkas terlalu besar untuk berkas kunci API (maksimal 64 KB)."
        raw_content = src.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return False, {}, f"Gagal membaca berkas kunci: {exc}"

    return parse_midtrans_key_text(raw_content)


def get_effective_payment_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Menentukan konfigurasi pembayaran efektif dengan prioritas:
    1. BYOK lokal di active_config.json ('payment_byok') bila berisi Server Key valid.
    2. Variabel lingkungan (.env) bila APP_MODE=production dan PAYMENT_SERVER_KEY valid.
    3. Default aman: Virtual Mock Mode (tanpa error kredensial kosong, siap demo portofolio).
    """
    active = cfg if isinstance(cfg, dict) else load_active_config()
    byok = active.get("payment_byok", {}) if isinstance(active, dict) else {}

    if isinstance(byok, dict):
        byok_key = str(byok.get("server_key", "")).strip()
        detected = detect_midtrans_key_mode(byok_key)
        if detected in (PAYMENT_MODE_SANDBOX, PAYMENT_MODE_PRODUCTION):
            client_key = str(byok.get("client_key", "")).strip()
            return {
                "mode": detected,
                "mode_label": PAYMENT_MODE_LABELS[detected],
                "is_mock": False,
                "is_production": detected == PAYMENT_MODE_PRODUCTION,
                "server_key": byok_key,
                "client_key": client_key,
                "masked_server_key": mask_api_key(byok_key),
                "source": "byok",
                "key_name": str(byok.get("key_name", "")).strip(),
            }

    # Cek fallback .env bila pengguna menyetel mode produksi lewat environment
    env_key = settings.payment_server_key
    env_detected = detect_midtrans_key_mode(env_key)
    if not settings.is_mock_mode and env_detected in (PAYMENT_MODE_SANDBOX, PAYMENT_MODE_PRODUCTION):
        return {
            "mode": env_detected,
            "mode_label": PAYMENT_MODE_LABELS[env_detected],
            "is_mock": False,
            "is_production": env_detected == PAYMENT_MODE_PRODUCTION,
            "server_key": env_key,
            "client_key": settings.payment_client_key,
            "masked_server_key": mask_api_key(env_key),
            "source": "env",
            "key_name": "",
        }

    # Default Portofolio: Virtual Mock Mode
    return {
        "mode": PAYMENT_MODE_MOCK,
        "mode_label": PAYMENT_MODE_LABELS[PAYMENT_MODE_MOCK],
        "is_mock": True,
        "is_production": False,
        "server_key": "",
        "client_key": "",
        "masked_server_key": "",
        "source": "default_mock",
        "key_name": "",
    }


def save_byok_credentials(
    raw_input_or_key: str,
    client_key_override: str = "",
    base_config: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Memvalidasi dan menyimpan kredensial BYOK hanya ke active_config.json lokal
    (yang dilindungi .gitignore dan dikecualikan dari bundle PyInstaller).
    """
    ok, parsed, msg = parse_midtrans_key_text(raw_input_or_key)
    if not ok:
        return False, {}, msg

    final_client = (client_key_override or parsed.get("client_key", "")).strip()
    cfg = load_active_config() if base_config is None else dict(base_config)
    cfg["payment_byok"] = {
        "mode": parsed["mode"],
        "is_production": parsed["is_production"],
        "server_key": parsed["server_key"],
        "client_key": final_client,
        "key_name": parsed.get("key_name", ""),
    }

    saved_ok, save_msgs = save_active_config(cfg, force=True)
    if not saved_ok:
        err = save_msgs[0] if save_msgs else "Gagal menyimpan active_config.json"
        return False, {}, err

    effective = get_effective_payment_config(cfg)
    logger.info("BYOK Midtrans diperbarui ke mode %s (%s)", effective["mode_label"], effective["masked_server_key"])
    return True, effective, msg


def import_byok_from_txt_file(
    file_path: Union[str, Path],
    base_config: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Mengimpor kunci API Midtrans satu kali dari berkas .txt ke active_config.json lokal
    tanpa menyalin berkas .txt ke dalam proyek.
    """
    ok, parsed, msg = parse_midtrans_key_file(file_path)
    if not ok:
        return False, {}, msg

    cfg = load_active_config() if base_config is None else dict(base_config)
    cfg["payment_byok"] = {
        "mode": parsed["mode"],
        "is_production": parsed["is_production"],
        "server_key": parsed["server_key"],
        "client_key": parsed.get("client_key", ""),
        "key_name": parsed.get("key_name", ""),
    }

    saved_ok, save_msgs = save_active_config(cfg, force=True)
    if not saved_ok:
        err = save_msgs[0] if save_msgs else "Gagal menyimpan active_config.json"
        return False, {}, err

    effective = get_effective_payment_config(cfg)
    logger.info("Impor .txt BYOK berhasil -> %s (%s)", effective["mode_label"], effective["masked_server_key"])
    return True, effective, msg


def reset_byok_to_mock(base_config: Optional[Dict[str, Any]] = None) -> Tuple[bool, Dict[str, Any], str]:
    """
    Menghapus kredensial BYOK lokal dari active_config.json dan mengembalikan
    pembayaran ke Virtual Mock Mode (mode default aman).
    """
    cfg = load_active_config() if base_config is None else dict(base_config)
    cfg.pop("payment_byok", None)

    saved_ok, save_msgs = save_active_config(cfg, force=True)
    if not saved_ok:
        err = save_msgs[0] if save_msgs else "Gagal mereset konfigurasi pembayaran"
        return False, {}, err

    effective = get_effective_payment_config(cfg)
    logger.info("Kredensial BYOK dihapus; kembali ke Virtual Mock Mode.")
    return True, effective, "Pembayaran berhasil dikembalikan ke Virtual Mock Mode."
