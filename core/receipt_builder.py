"""
CabangKiosk - Dynamic Thermal Receipt Builder
Menghasilkan tata letak struk thermal (58mm / 80mm) secara dinamis berdasarkan konfigurasi usaha aktif.
- 100% netral bisnis: membaca nama usaha, alamat, catatan footer, dan label satuan dari active_config.json.
- Menghasilkan format plain text rapi dan byte stream perintah ESC/POS untuk printer thermal.
- Menyimpan arsip digital struk (.txt) ke direktori data/receipts/.
- Murni backend tanpa dependensi GUI.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config.settings import settings
from config.template_manager import load_active_config
from core.pricing_engine import format_currency, format_measurement

logger = logging.getLogger("CabangKiosk.ReceiptBuilder")

# Perintah Standar ESC/POS
ESC = b"\x1b"
GS = b"\x1d"

CMD_INIT = ESC + b"@"
CMD_ALIGN_LEFT = ESC + b"a\x00"
CMD_ALIGN_CENTER = ESC + b"a\x01"
CMD_ALIGN_RIGHT = ESC + b"a\x02"
CMD_BOLD_ON = ESC + b"E\x01"
CMD_BOLD_OFF = ESC + b"E\x00"
CMD_DOUBLE_ON = GS + b"!\x11"
CMD_DOUBLE_OFF = GS + b"!\x00"
CMD_PARTIAL_CUT = GS + b"V\x42\x00"


def cmd_feed_lines(n: int = 3) -> bytes:
    """Perintah feed n baris."""
    return ESC + b"d" + bytes([max(1, min(n, 20))])


class ReceiptBuilder:
    """
    Pembangun struk thermal fleksibel.
    Mendukung format lebar 58mm (lebar default 32 karakter) dan 80mm (lebar 42/48 karakter).
    """

    def __init__(self, paper_width_mm: int = 58, config_data: Optional[Dict[str, Any]] = None):
        self.paper_width_mm = paper_width_mm
        self.line_width = 32 if paper_width_mm <= 58 else 42
        self.config = config_data or load_active_config()
        self.receipts_dir = settings.DATA_DIR / "receipts"
        self.receipts_dir.mkdir(parents=True, exist_ok=True)

    def _center(self, text: str) -> str:
        """Memusatkan teks pada lebar kolom."""
        if len(text) >= self.line_width:
            return text
        return text.center(self.line_width)

    def _divider(self, char: str = "-") -> str:
        """Membuat garis pemisah."""
        return char * self.line_width

    def _two_columns(self, left: str, right: str) -> str:
        """
        Memformat dua kolom (kiri rata kiri, kanan rata kanan).
        Jika gabungan panjang melebihi lebar kolom, baris kiri dicetak utuh dan nilai kanan rata kanan di baris berikutnya.
        """
        needed_spaces = self.line_width - len(left) - len(right)
        if needed_spaces >= 1:
            return left + (" " * needed_spaces) + right
        return f"{left}\n{right.rjust(self.line_width)}"

    def build_text_receipt(self, order_data: Dict[str, Any]) -> str:
        """
        Menyusun teks struk thermal terformat.
        Membaca identitas usaha dinamis dari konfigurasi aktif.
        """
        biz = self.config.get("business", {})
        biz_name = (biz.get("name") or "CABANG KIOSK").upper()
        biz_tagline = biz.get("tagline", "")
        biz_address = biz.get("address", "")
        biz_phone = biz.get("phone", "")
        biz_footer = biz.get("footer_note", "Terima kasih atas kunjungan Anda")

        ui_labels = self.config.get("ui_labels", {})
        receipt_header = ui_labels.get("receipt_header", "STRUK PEMBELIAN")
        receipt_footer = ui_labels.get("receipt_footer", "Simpan struk ini sebagai bukti transaksi.")

        lines: List[str] = []

        # 1. Header Usaha
        lines.append(self._center(biz_name))
        if biz_tagline:
            lines.append(self._center(biz_tagline))
        if biz_address:
            lines.append(self._center(biz_address))
        if biz_phone:
            lines.append(self._center(f"Telp: {biz_phone}"))

        lines.append(self._divider("="))
        lines.append(self._center(receipt_header))
        lines.append(self._divider("="))

        # 2. Metadata Transaksi
        order_no = order_data.get("order_no", "-")
        created_at = order_data.get("created_at") or order_data.get("paid_at") or "-"
        lines.append(self._two_columns("No Order :", order_no))
        lines.append(self._two_columns("Waktu    :", str(created_at)[:19]))

        cust_name = order_data.get("customer_name", "-")
        cust_phone = order_data.get("customer_phone", "-")
        lines.append(self._two_columns("Pelanggan:", cust_name))
        if cust_phone and cust_phone != "-":
            lines.append(self._two_columns("No Kontak:", cust_phone))

        lines.append(self._divider("-"))

        # 3. Rincian Item / Produk
        item_name = order_data.get("item_name", "Produk / Layanan")
        measurement = float(order_data.get("measurement", 0.0))
        unit_label = order_data.get("unit_label", "Item")
        base_price = float(order_data.get("base_price", 0.0))

        # Baris Nama Item
        lines.append(item_name)

        # Baris Kuantitas / Berat x Tarif (ikuti precision dari unit_settings)
        unit_cfg = self.config.get("unit_settings", {})
        try:
            unit_prec = max(0, int(unit_cfg.get("precision", 0)))
        except (ValueError, TypeError):
            unit_prec = 0
        if str(order_data.get("pricing_type", "")).lower() == "weight":
            unit_prec = max(2, unit_prec)

        meas_str = f"{format_measurement(measurement, unit_prec)} {unit_label}"
        qty_price_str = f"{meas_str}"
        lines.append(self._two_columns(f"  {qty_price_str}", format_currency(base_price)))

        # Rincian Opsi Tambahan / Addons
        addons = order_data.get("addons_details", [])
        if isinstance(addons, list):
            for ad in addons:
                ad_name = ad.get("name", "Opsi Tambahan")
                ad_price = float(
                    ad.get("total_cost", ad.get("calculated_price", ad.get("extra_price", 0.0)))
                )
                lines.append(self._two_columns(f"  + {ad_name}", format_currency(ad_price)))

        lines.append(self._divider("-"))

        # 4. Ringkasan Total & Pembayaran
        subtotal = float(order_data.get("subtotal", base_price))
        lines.append(self._two_columns("Subtotal", format_currency(subtotal)))

        discount = float(order_data.get("discount_amount", 0.0))
        if discount > 0:
            lines.append(self._two_columns("Diskon", f"-{format_currency(discount)}"))

        tax = float(order_data.get("tax_amount", 0.0))
        if tax > 0:
            lines.append(self._two_columns("Pajak", format_currency(tax)))

        service_fee = float(order_data.get("service_fee", 0.0))
        if service_fee > 0:
            lines.append(self._two_columns("Biaya Layanan", format_currency(service_fee)))

        rounding = float(order_data.get("rounding_adjustment", 0.0))
        if rounding != 0:
            round_sign = "+" if rounding > 0 else "-"
            lines.append(self._two_columns("Pembulatan", f"{round_sign}{format_currency(abs(rounding))}"))

        total_price = float(order_data.get("total_price", subtotal))
        lines.append(self._divider("="))
        lines.append(self._two_columns("TOTAL AKHIR", format_currency(total_price)))
        lines.append(self._divider("="))

        # Status & Metode Pembayaran
        pay_method = order_data.get("payment_method", "QRIS")
        pay_status = order_data.get("payment_status", "PENDING")
        status_label = "LUNAS" if pay_status == "SETTLEMENT" else pay_status

        lines.append(self._two_columns("Metode Pembayaran", pay_method))
        lines.append(self._two_columns("Status Pembayaran", status_label))

        pay_ref = order_data.get("payment_ref_id")
        if pay_ref:
            lines.append(self._two_columns("ID Referensi", str(pay_ref)))

        # 5. Footer Struk
        lines.append(self._divider("-"))
        if biz_footer:
            lines.append(self._center(biz_footer))
        if receipt_footer:
            lines.append(self._center(receipt_footer))
        lines.append("")

        return "\n".join(lines)

    def build_escpos_bytes(self, order_data: Dict[str, Any]) -> bytes:
        """
        Menghasilkan byte stream perintah ESC/POS untuk dicetak ke thermal printer fisik.
        """
        text_receipt = self.build_text_receipt(order_data)
        buffer = bytearray()

        buffer.extend(CMD_INIT)
        buffer.extend(CMD_ALIGN_CENTER)

        # Header bisnis dipertebal
        biz_name = self.config.get("business", {}).get("name", "CABANG KIOSK")
        buffer.extend(CMD_BOLD_ON)
        buffer.extend(biz_name.encode("utf-8", errors="replace") + b"\n")
        buffer.extend(CMD_BOLD_OFF)

        # Teks struk
        buffer.extend(CMD_ALIGN_LEFT)
        for line in text_receipt.splitlines():
            buffer.extend(line.encode("latin-1", errors="replace") + b"\n")

        # Feed dan potong kertas
        buffer.extend(cmd_feed_lines(4))
        buffer.extend(CMD_PARTIAL_CUT)

        return bytes(buffer)

    def save_digital_receipt(self, order_data: Dict[str, Any]) -> Tuple[bool, Path]:
        """
        Menyimpan teks struk ke arsip file digital di data/receipts/{order_no}.txt.
        """
        order_no = order_data.get("order_no", f"ORD-{int(datetime.now().timestamp())}")
        file_path = self.receipts_dir / f"{order_no}.txt"
        receipt_text = self.build_text_receipt(order_data)

        try:
            file_path.write_text(receipt_text, encoding="utf-8")
            logger.info("Struk digital tersimpan di %s", file_path)
            return True, file_path
        except Exception as e:
            logger.error("Gagal menyimpan file struk digital %s: %s", file_path, e)
            return False, file_path


# Instans global receipt builder
receipt_builder = ReceiptBuilder()
