"""
CabangKiosk - Neutral Order Management Service
Mengelola pembuatan order, validasi bisnis, perhitungan tarif dinamis (via PricingEngine),
pendaftaran otomatis pelanggan, serta transisi status pembayaran.
- 100% netral bisnis, bebas dari istilah khusus domain tertentu (laundry/cucian/aroma).
- Bebas dari modul GUI desktop (tkinter/customtkinter).
"""

from __future__ import annotations

import logging
import random
from typing import Any, Dict, List, Optional, Tuple

from config.template_manager import load_active_config
from core.database import db, now_wib
from core.pricing_engine import PricingEngine, CalculationResult

logger = logging.getLogger("CabangKiosk.OrderService")


class OrderService:
    """
    Layanan transaksi dan pesanan mandiri.
    Menghubungkan konfigurasi aktif, mesin hitung harga (PricingEngine),
    dan repositori database offline-first.
    """

    def __init__(self, db_manager=None):
        self.db = db_manager or db

    def generate_order_no(self, prefix: Optional[str] = None) -> str:
        """
        Menghasilkan nomor order unik berbasis tanggal WIB.
        Format: {PREFIX}-YYYYMMDD-XXXX (contoh: ORD-20261130-8492)
        """
        config_data = load_active_config()
        if not prefix:
            biz_name = config_data.get("business", {}).get("name", "").strip()
            if biz_name:
                words = biz_name.split()
                if len(words) >= 2:
                    clean_prefix = "".join(w[0] for w in words[:3]).upper()
                else:
                    clean_prefix = biz_name[:3].upper()
            else:
                clean_prefix = "ORD"
        else:
            clean_prefix = prefix.strip().upper()

        date_str = now_wib().strftime("%Y%m%d")

        # Buat nomor acak 4 digit dan pastikan unik di database
        for _ in range(50):
            rand_suffix = f"{random.randint(1000, 9999)}"
            candidate = f"{clean_prefix}-{date_str}-{rand_suffix}"
            if not self.db.get_order_by_order_no(candidate):
                return candidate

        # Fallback timestamp jika loop padat
        time_suffix = now_wib().strftime("%H%M%S")
        return f"{clean_prefix}-{date_str}-{time_suffix}"

    def calculate_order_price(
        self,
        item_id: str,
        measurement: float,
        selected_addon_ids: Optional[List[str]] = None,
        discount_amount: float = 0.0,
    ) -> Tuple[bool, Optional[CalculationResult], str]:
        """
        Menghitung rincian harga order menggunakan PricingEngine berdasarkan active_config.json.
        Mengembalikan (sukses, CalculationResult, pesan_error).
        """
        active_config = load_active_config()
        pricing_engine = PricingEngine(active_config)

        try:
            result = pricing_engine.calculate(
                item_id=item_id,
                measurement=measurement,
                selected_addon_ids=selected_addon_ids or [],
                discount_flat=discount_amount,
            )
            return True, result, "Kalkulasi harga berhasil."
        except Exception as e:
            return False, None, str(e)

    def create_pending_order(
        self,
        customer_phone: str,
        customer_name: str,
        item_id: str,
        measurement: float,
        selected_addon_ids: Optional[List[str]] = None,
        payment_method: str = "QRIS",
        notes: Optional[str] = None,
        discount_amount: float = 0.0,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """
        Membuat order baru dengan status PENDING:
        1. Mendaftarkan / memperbarui pelanggan di database.
        2. Menghitung tarif secara dinamis melalui PricingEngine.
        3. Menyimpan rincian pesanan ke database lokal.
        """
        clean_phone = customer_phone.strip()
        clean_name = customer_name.strip()

        if not clean_phone or len(clean_phone) < 4:
            return False, None, "Nomor kontak/telepon pelanggan wajib diisi dengan benar."

        if not clean_name:
            clean_name = f"Pelanggan {clean_phone[-4:]}"

        # 1. Simpan atau perbarui pelanggan
        save_ok, cust_id = self.db.save_customer(phone=clean_phone, name=clean_name)
        if not save_ok:
            return False, None, "Gagal mendaftarkan data pelanggan ke basis data."

        # 2. Hitung harga pesanan
        calc_ok, calc_res, calc_msg = self.calculate_order_price(
            item_id=item_id,
            measurement=measurement,
            selected_addon_ids=selected_addon_ids,
            discount_amount=discount_amount,
        )
        if not calc_ok or not calc_res:
            return False, None, calc_msg

        # 3. Bentuk data pesanan
        order_no = self.generate_order_no()
        order_data = {
            "order_no": order_no,
            "customer_id": cust_id,
            "customer_name": clean_name,
            "customer_phone": clean_phone,
            "item_id": calc_res.item_id,
            "item_name": calc_res.item_name,
            "pricing_type": calc_res.pricing_type,
            "measurement": calc_res.measurement,
            "unit_label": calc_res.unit_label,
            "base_price": calc_res.base_price,
            "addons_details": calc_res.addons_details,
            "addons_total": calc_res.addons_total,
            "subtotal": calc_res.subtotal,
            "discount_amount": calc_res.discount_amount,
            "tax_amount": calc_res.tax_amount,
            "service_fee": calc_res.service_fee,
            "rounding_adjustment": calc_res.rounding_adjustment,
            "total_price": calc_res.final_total,
            "payment_method": payment_method.upper(),
            "payment_status": "PENDING",
            "payment_ref_id": None,
            "paid_at": None,
            "notes": notes,
        }

        # 4. Simpan ke database
        db_ok, db_msg = self.db.create_order(order_data)
        if not db_ok:
            return False, None, f"Gagal menyimpan transaksi ke database: {db_msg}"

        saved_order = self.db.get_order_by_order_no(order_no)
        return True, saved_order, "Order berhasil dibuat dengan status PENDING."

    def complete_order(
        self,
        order_no: str,
        payment_method: Optional[str] = None,
        payment_ref_id: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Menyelesaikan order menjadi SETTLEMENT (Lunas)."""
        order = self.db.get_order_by_order_no(order_no)
        if not order:
            return False, f"Order {order_no} tidak ditemukan."

        if order["payment_status"] == "SETTLEMENT":
            return True, f"Order {order_no} sudah dalam status lunas."

        ok = self.db.update_order_payment_status(
            order_no=order_no,
            status="SETTLEMENT",
            payment_ref_id=payment_ref_id,
        )
        if ok:
            logger.info("Order %s berhasil dilunasi (Ref: %s)", order_no, payment_ref_id)
            return True, f"Order {order_no} berhasil diselesaikan dan lunas."
        return False, f"Gagal memperbarui status order {order_no}."

    def cancel_order(self, order_no: str, reason: Optional[str] = None) -> Tuple[bool, str]:
        """Membatalkan order menjadi CANCELLED."""
        order = self.db.get_order_by_order_no(order_no)
        if not order:
            return False, f"Order {order_no} tidak ditemukan."

        ok = self.db.cancel_order(order_no=order_no, reason=reason)
        if ok:
            logger.info("Order %s dibatalkan. Alasan: %s", order_no, reason)
            return True, f"Order {order_no} berhasil dibatalkan."
        return False, f"Gagal membatalkan order {order_no}."

    def get_order_details(self, order_no: str) -> Optional[Dict[str, Any]]:
        """Mendapatkan rincian lengkap pesanan."""
        return self.db.get_order_by_order_no(order_no)


# Instans global order service
order_service = OrderService()
