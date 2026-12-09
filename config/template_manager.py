"""
CabangKiosk - Template & Configuration Manager
Mengelola pembacaan, validasi ramah awam, penyimpanan konfigurasi aktif (active_config.json),
dan pemulihan ke template kosongan (blank_template.json).
"""

from __future__ import annotations

import copy
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from config.settings import settings

logger = logging.getLogger("CabangKiosk.ConfigManager")

VALID_PRICING_TYPES = {"weight", "quantity", "flat", "tiered"}
VALID_ROUNDING_METHODS = {"none", "round_up_100", "round_nearest_500", "round_nearest_1000"}


def load_blank_template() -> Dict[str, Any]:
    """
    Memuat template kosongan netral dari blank_template.json.
    Jika file tidak ditemukan, mengembalikan struktur default memori.
    """
    path = settings.BLANK_TEMPLATE_PATH
    if not path.exists():
        logger.warning("File %s tidak ditemukan. Menggunakan template fallback internal.", path)
        return _get_fallback_blank_template()

    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error("Gagal membaca template kosong dari %s: %s", path, e)
        return _get_fallback_blank_template()


def load_active_config(create_if_missing: bool = False) -> Dict[str, Any]:
    """
    Memuat konfigurasi usaha aktif dari active_config.json.
    Jika belum ada, mengembalikan salinan template kosongan.
    """
    path = settings.ACTIVE_CONFIG_PATH
    if not path.exists():
        blank = load_blank_template()
        if create_if_missing:
            save_active_config(blank, force=True)
        return copy.deepcopy(blank)

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Gabungkan dengan template default jika ada kunci baru
            return _merge_with_defaults(data, load_blank_template())
    except Exception as e:
        logger.error("Gagal membaca active_config.json (%s). Menggunakan template kosong.", e)
        return copy.deepcopy(load_blank_template())


def save_active_config(config_data: Dict[str, Any], force: bool = False) -> Tuple[bool, List[str]]:
    """
    Menyimpan konfigurasi usaha ke active_config.json secara aman dan atomik.
    Mengembalikan (sukses: bool, daftar_pesan_validasi: list).
    """
    if not force:
        is_valid, errors = validate_template_config(config_data, require_configured=False)
        if not is_valid:
            logger.warning("Validasi konfigurasi gagal: %s", errors)
            return False, errors

    path = settings.ACTIVE_CONFIG_PATH
    temp_path = path.with_suffix(".tmp")

    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=2, ensure_ascii=False)
        temp_path.replace(path)
        logger.info("Konfigurasi aktif berhasil disimpan ke %s", path)
        return True, ["Konfigurasi usaha berhasil disimpan."]
    except Exception as e:
        logger.error("Gagal menulis file active_config.json: %s", e)
        if temp_path.exists():
            temp_path.unlink()
        return False, [f"Terjadi kesalahan teknis saat menyimpan konfigurasi: {e}"]


def reset_to_blank() -> Tuple[bool, str]:
    """
    Mereset konfigurasi aktif kembali ke template kosongan asli.
    Sangat ramah pengguna awam untuk memulai ulang pengaturan kios tanpa otak-atik file.
    """
    blank = load_blank_template()
    success, messages = save_active_config(blank, force=True)
    if success:
        return True, "Konfigurasi kios berhasil dikembalikan ke template kosong."
    return False, f"Gagal mereset konfigurasi: {messages[0] if messages else 'Error tidak dikenal'}"


def validate_template_config(
    cfg: Dict[str, Any],
    require_configured: bool = False,
) -> Tuple[bool, List[str]]:
    """
    Validasi konfigurasi dengan pesan bahasa Indonesia yang jelas dan ramah pengguna awam.
    - require_configured=True: mewajibkan nama usaha dan minimal 1 produk aktif (untuk mode operasional).
    - require_configured=False: validasi struktur format (untuk template kosong atau draf).
    """
    errors: List[str] = []

    if not isinstance(cfg, dict):
        return False, ["Format konfigurasi harus berupa objek JSON (dict)."]

    # 1. Validasi Identitas Usaha
    business = cfg.get("business", {})
    if not isinstance(business, dict):
        errors.append("Bagian 'business' harus berupa objek informasi usaha.")
    else:
        biz_name = str(business.get("name", "")).strip()
        if require_configured and not biz_name:
            errors.append("Nama usaha wajib diisi sebelum kios dapat digunakan pelanggan.")

    # 2. Validasi Satuan & Pengukuran
    unit_settings = cfg.get("unit_settings", {})
    if not isinstance(unit_settings, dict):
        errors.append("Bagian 'unit_settings' harus berupa objek pengaturan satuan.")
    else:
        primary_unit = str(unit_settings.get("primary_unit", "")).strip()
        if not primary_unit:
            errors.append("Satuan utama ('primary_unit') tidak boleh kosong (contoh: 'kg', 'item', 'porsi').")

        min_meas = unit_settings.get("min_measurement", 1.0)
        try:
            if float(min_meas) <= 0:
                errors.append("Nilai pengukuran minimum ('min_measurement') harus lebih besar dari 0.")
        except (ValueError, TypeError):
            errors.append("Nilai pengukuran minimum harus berupa angka valid.")

        step_meas = unit_settings.get("step_measurement", 1.0)
        try:
            if float(step_meas) <= 0:
                errors.append("Kelipatan pengukuran ('step_measurement') harus lebih besar dari 0.")
        except (ValueError, TypeError):
            errors.append("Kelipatan pengukuran harus berupa angka valid.")

    # 3. Validasi Katalog Layanan / Produk
    catalog = cfg.get("catalog", [])
    if not isinstance(catalog, list):
        errors.append("Bagian 'catalog' harus berupa daftar (list) produk atau layanan.")
    else:
        if require_configured and len(catalog) == 0:
            errors.append("Katalog produk/layanan masih kosong. Tambahkan minimal 1 item sebelum operasional.")

        active_count = 0
        seen_ids = set()
        for idx, item in enumerate(catalog, start=1):
            if not isinstance(item, dict):
                errors.append(f"Item katalog nomor {idx} harus berupa data objek.")
                continue

            item_id = str(item.get("id", "")).strip()
            item_name = str(item.get("name", "")).strip()
            pricing_type = str(item.get("pricing_type", "quantity")).lower().strip()

            if not item_id:
                errors.append(f"Item nomor {idx}: Kode/ID produk tidak boleh kosong.")
            elif item_id in seen_ids:
                errors.append(f"Item nomor {idx}: ID produk '{item_id}' sudah digunakan (tidak boleh duplikat).")
            else:
                seen_ids.add(item_id)

            if not item_name:
                errors.append(f"Item nomor {idx} ({item_id or 'Tanpa ID'}): Nama produk tidak boleh kosong.")

            if pricing_type not in VALID_PRICING_TYPES:
                errors.append(
                    f"Item '{item_name or idx}': Tipe harga '{pricing_type}' tidak valid. "
                    f"Gunakan salah satu dari: {', '.join(sorted(VALID_PRICING_TYPES))}."
                )

            # Validasi harga per unit
            try:
                price = float(item.get("price_per_unit", 0))
                if price < 0:
                    errors.append(f"Item '{item_name or idx}': Harga per unit tidak boleh bernilai negatif.")
            except (ValueError, TypeError):
                errors.append(f"Item '{item_name or idx}': Harga per unit harus berupa angka valid.")

            # Validasi harga bertingkat jika tipe tiered
            if pricing_type == "tiered":
                tiers = item.get("tiers", [])
                if not isinstance(tiers, list) or len(tiers) == 0:
                    errors.append(f"Item bertingkat '{item_name or idx}': Wajib mendefinisikan daftar 'tiers'.")

            if item.get("is_active", True):
                active_count += 1

        if require_configured and active_count == 0 and len(catalog) > 0:
            errors.append("Semua item di katalog berstatus tidak aktif. Aktifkan minimal 1 item.")

    # 4. Validasi Addons / Varian Tambahan
    addons = cfg.get("addons", [])
    if not isinstance(addons, list):
        errors.append("Bagian 'addons' harus berupa daftar (list) opsi tambahan.")
    else:
        seen_addon_ids = set()
        for idx, addon in enumerate(addons, start=1):
            if not isinstance(addon, dict):
                errors.append(f"Opsi tambahan nomor {idx} harus berupa data objek.")
                continue
            addon_id = str(addon.get("id", "")).strip()
            addon_name = str(addon.get("name", "")).strip()

            if not addon_id:
                errors.append(f"Addon nomor {idx}: ID tidak boleh kosong.")
            elif addon_id in seen_addon_ids:
                errors.append(f"Addon nomor {idx}: ID '{addon_id}' duplikat.")
            else:
                seen_addon_ids.add(addon_id)

            if not addon_name:
                errors.append(f"Addon nomor {idx}: Nama opsi tidak boleh kosong.")

            try:
                extra_price = float(addon.get("extra_price", 0))
                if extra_price < 0:
                    errors.append(f"Addon '{addon_name or idx}': Biaya tambahan tidak boleh negatif.")
            except (ValueError, TypeError):
                errors.append(f"Addon '{addon_name or idx}': Biaya tambahan harus berupa angka.")

    # 5. Validasi Aturan Perhitungan & Pembulatan
    rules = cfg.get("pricing_rules", {})
    if isinstance(rules, dict):
        rounding = str(rules.get("rounding_method", "none")).lower().strip()
        if rounding not in VALID_ROUNDING_METHODS:
            errors.append(
                f"Metode pembulatan '{rounding}' tidak dikenal. "
                f"Pilihan: {', '.join(sorted(VALID_ROUNDING_METHODS))}."
            )
        try:
            tax = float(rules.get("tax_percentage", 0))
            if tax < 0 or tax > 100:
                errors.append("Persentase pajak harus berada di antara 0% dan 100%.")
        except (ValueError, TypeError):
            errors.append("Persentase pajak harus berupa angka valid.")

        try:
            fee = float(rules.get("service_fee", 0))
            if fee < 0:
                errors.append("Biaya layanan (service_fee) tidak boleh negatif.")
        except (ValueError, TypeError):
            errors.append("Biaya layanan harus berupa angka valid.")

    return len(errors) == 0, errors


def is_business_configured(cfg: Optional[Dict[str, Any]] = None) -> bool:
    """
    Mengecek apakah kiosk sudah disetup untuk usaha nyata
    (Nama usaha terisi dan ada minimal 1 produk aktif).
    """
    if cfg is None:
        cfg = load_active_config()
    is_valid, _ = validate_template_config(cfg, require_configured=True)
    return is_valid


def _merge_with_defaults(user_data: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Menggabungkan data pengguna dengan template default agar kunci baru tidak hilang."""
    result = copy.deepcopy(defaults)
    for k, v in user_data.items():
        if isinstance(v, dict) and k in result and isinstance(result[k], dict):
            result[k] = _merge_with_defaults(v, result[k])
        else:
            result[k] = copy.deepcopy(v)
    return result


def _get_fallback_blank_template() -> Dict[str, Any]:
    """Fallback in-memory jika file blank_template.json fisik terhapus."""
    return {
        "version": "1.0.0",
        "business": {
            "name": "",
            "tagline": "",
            "address": "",
            "phone": "",
            "footer_note": "Terima kasih atas kunjungan Anda",
        },
        "unit_settings": {
            "primary_unit": "item",
            "unit_label": "Item",
            "requires_scale": False,
            "min_measurement": 1.0,
            "step_measurement": 1.0,
            "precision": 0,
        },
        "catalog": [],
        "addons": [],
        "pricing_rules": {
            "tax_percentage": 0.0,
            "service_fee": 0.0,
            "rounding_method": "none",
            "min_transaction_amount": 0.0,
        },
        "ui_labels": {
            "welcome_title": "Selamat Datang",
            "welcome_subtitle": "Silakan pilih layanan atau produk Anda",
            "item_select_prompt": "Pilih Produk / Layanan",
            "measurement_prompt": "Tentukan Jumlah / Berat",
            "confirmation_prompt": "Periksa Rincian Pesanan Anda",
            "payment_prompt": "Pindai QRIS untuk Menyelesaikan Pembayaran",
            "success_title": "Pembayaran Berhasil!",
            "receipt_header": "STRUK PEMBELIAN",
            "receipt_footer": "Simpan struk ini sebagai bukti transaksi.",
        },
        "system_settings": {
            "kiosk_idle_timeout_seconds": 60,
            "auto_print_receipt": True,
            "enable_mock_hardware": True,
            "printer_name": "auto",
            "paper_width_mm": 58,
            "scale_port": "COM3",
            "scale_baudrate": 115200,
        },
    }
