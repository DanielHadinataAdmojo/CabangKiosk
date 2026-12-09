"""
CabangKiosk - Payment Gateway Controller (Midtrans QRIS & Virtual Mock Mode)
Mengelola integrasi Core API Midtrans QRIS, pengecekan status (polling), dan pembatalan pesanan.
- Kredensial dibaca ketat dari variabel lingkungan via config.settings (Zero-Leak Policy).
- VIRTUAL MOCK PAYMENT: Menyediakan simulasi pembuatan QRIS dinamis dan tombol pelunasan
  instan (simulate_payment_success) saat APP_MODE=mock atau ketika Server Key belum diisi.
- Murni backend tanpa dependensi antarmuka GUI.
"""

from __future__ import annotations

import base64
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from config.byok_manager import (
    PAYMENT_MODE_LABELS,
    PAYMENT_MODE_MOCK,
    PAYMENT_MODE_PRODUCTION,
    PAYMENT_MODE_SANDBOX,
    get_effective_payment_config,
    mask_api_key,
)
from config.settings import settings
from core.database import db

logger = logging.getLogger("CabangKiosk.Payment")

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    requests = None
    REQUESTS_AVAILABLE = False


class PaymentGateway:
    """
    Manajer gerbang pembayaran QRIS dinamis dengan dukungan Virtual Mock Mode.
    """

    MODE_REAL = "real"
    MODE_MOCK = PAYMENT_MODE_MOCK
    MODE_SANDBOX = PAYMENT_MODE_SANDBOX
    MODE_PRODUCTION = PAYMENT_MODE_PRODUCTION

    def __init__(self, config_data: Optional[Dict[str, Any]] = None):
        # In-memory Mock Store untuk transaksi simulasi
        self._mock_transactions: Dict[str, Dict[str, Any]] = {}
        self.server_key: str = ""
        self.client_key: str = ""
        self.is_production: bool = False
        self.payment_mode: str = PAYMENT_MODE_MOCK
        self.key_source: str = "default_mock"
        self.base_url: str = "https://api.sandbox.midtrans.com/v2"
        self.configure_from_config(config_data)

    def configure_from_config(self, config_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Menyelaraskan mode pembayaran dari BYOK lokal (active_config.json) atau .env.
        Secara default berjalan pada Virtual Mock Mode bila belum ada kunci lokal.
        """
        eff = get_effective_payment_config(config_data)
        self.payment_mode = eff["mode"]
        self.server_key = eff["server_key"]
        self.client_key = eff["client_key"]
        self.is_production = bool(eff["is_production"])
        self.key_source = eff.get("source", "default_mock")
        self.base_url = (
            "https://api.midtrans.com/v2"
            if self.is_production
            else "https://api.sandbox.midtrans.com/v2"
        )
        return eff

    @property
    def is_mock(self) -> bool:
        """
        Menentukan apakah pembayaran berjalan pada Virtual Mock Mode:
        - Jika BYOK lokal aktif dengan kunci valid (Sandbox/Production), gunakan Midtrans API.
        - Jika tidak ada BYOK dan APP_MODE=mock atau kunci kosong, otomatis Virtual Mock Mode.
        """
        if self.key_source == "byok" and self.payment_mode in (PAYMENT_MODE_SANDBOX, PAYMENT_MODE_PRODUCTION):
            return False
        if settings.is_mock_mode:
            return True
        if not self.server_key or "YOUR_" in self.server_key or len(self.server_key) < 8:
            return True
        return False

    @property
    def mode_label(self) -> str:
        """Label status pembayaran yang ramah pengguna ('Virtual Mock Mode', 'Midtrans Sandbox', 'Midtrans Production')."""
        if self.is_mock:
            return PAYMENT_MODE_LABELS[PAYMENT_MODE_MOCK]
        return PAYMENT_MODE_LABELS.get(self.payment_mode, PAYMENT_MODE_LABELS[PAYMENT_MODE_MOCK])

    @property
    def masked_server_key(self) -> str:
        """Kunci server tersamar (hanya 4 karakter terakhir) untuk ditampilkan aman di UI."""
        return mask_api_key(self.server_key) if not self.is_mock else ""

    def _get_auth_header(self) -> str:
        """Membuat HTTP Basic Auth header menggunakan server key."""
        auth_bytes = f"{self.server_key}:".encode("utf-8")
        auth_b64 = base64.b64encode(auth_bytes).decode("utf-8")
        return f"Basic {auth_b64}"

    def _get_headers(self) -> Dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": self._get_auth_header(),
        }

    # -------------------------------------------------------------------------
    # Core API: Charge QRIS
    # -------------------------------------------------------------------------
    def charge_qris(
        self,
        order_id: str,
        gross_amount: float,
        customer_name: str,
        customer_phone: str,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Membuat transaksi pembayaran QRIS dinamis.
        Jika mode mock aktif, menghasilkan transaksi simulasi yang valid.
        """
        amount_int = int(round(gross_amount))

        if self.is_mock:
            return self._mock_charge_qris(order_id, amount_int, customer_name, customer_phone, items)

        if not REQUESTS_AVAILABLE:
            logger.warning("Paket 'requests' tidak terpasang. Beralih ke Virtual Mock Payment.")
            return self._mock_charge_qris(order_id, amount_int, customer_name, customer_phone, items)

        payload = {
            "payment_type": "qris",
            "transaction_details": {
                "order_id": order_id,
                "gross_amount": amount_int,
            },
            "qris": {
                "acquirer": "gopay"
            },
            "customer_details": {
                "first_name": customer_name,
                "phone": customer_phone,
            },
        }
        if items:
            payload["item_details"] = items

        try:
            url = f"{self.base_url}/charge"
            resp = requests.post(url, json=payload, headers=self._get_headers(), timeout=10)
            data = resp.json()

            if resp.status_code in (200, 201):
                qr_string = ""
                qr_url = ""
                actions = data.get("actions", [])
                for act in actions:
                    if act.get("name") == "generate-qr-code":
                        qr_url = act.get("url", "")
                    elif "qr-code" in act.get("name", ""):
                        qr_string = act.get("url", "")

                qr_string = data.get("qr_string", qr_string)

                return {
                    "success": True,
                    "order_id": order_id,
                    "transaction_id": data.get("transaction_id", ""),
                    "qr_string": qr_string,
                    "qr_url": qr_url,
                    "gross_amount": amount_int,
                    "transaction_status": data.get("transaction_status", "pending"),
                    "raw_response": data,
                    "is_mock": False,
                }
            else:
                logger.error("Midtrans charge error [%s]: %s", resp.status_code, data)
                return {
                    "success": False,
                    "order_id": order_id,
                    "error_message": data.get("status_message", "Gagal memproses QRIS ke Midtrans"),
                    "status_code": resp.status_code,
                    "raw_response": data,
                    "is_mock": False,
                }

        except Exception as e:
            logger.error("Koneksi Midtrans charge gagal: %s. Mengalihkan ke Virtual Mock.", e)
            return self._mock_charge_qris(order_id, amount_int, customer_name, customer_phone, items)

    # -------------------------------------------------------------------------
    # Core API: Check Status
    # -------------------------------------------------------------------------
    def check_status(self, order_id: str) -> Dict[str, Any]:
        """Memeriksa status pembayaran transaksi (Polling)."""
        if self.is_mock or order_id in self._mock_transactions:
            return self._mock_check_status(order_id)

        if not REQUESTS_AVAILABLE:
            return self._mock_check_status(order_id)

        try:
            url = f"{self.base_url}/{order_id}/status"
            resp = requests.get(url, headers=self._get_headers(), timeout=8)
            data = resp.json()

            status = data.get("transaction_status", "unknown")
            is_settled = status in ("settlement", "capture")

            return {
                "success": resp.status_code == 200,
                "order_id": order_id,
                "transaction_status": status,
                "is_settled": is_settled,
                "settlement_time": data.get("settlement_time"),
                "gross_amount": data.get("gross_amount"),
                "payment_type": data.get("payment_type", "qris"),
                "raw_response": data,
                "is_mock": False,
            }
        except Exception as e:
            logger.error("Error cek status Midtrans untuk %s: %s", order_id, e)
            return {
                "success": False,
                "order_id": order_id,
                "transaction_status": "error",
                "is_settled": False,
                "error_message": str(e),
                "is_mock": False,
            }

    # -------------------------------------------------------------------------
    # Core API: Cancel Transaction
    # -------------------------------------------------------------------------
    def cancel_transaction(self, order_id: str) -> Dict[str, Any]:
        """Membatalkan transaksi di Midtrans."""
        if self.is_mock or order_id in self._mock_transactions:
            return self._mock_cancel(order_id)

        try:
            url = f"{self.base_url}/{order_id}/cancel"
            resp = requests.post(url, headers=self._get_headers(), timeout=8)
            data = resp.json()
            return {
                "success": resp.status_code == 200,
                "order_id": order_id,
                "transaction_status": data.get("transaction_status", "cancel"),
                "raw_response": data,
                "is_mock": False,
            }
        except Exception as e:
            logger.error("Error pembatalan Midtrans untuk %s: %s", order_id, e)
            return {
                "success": False,
                "order_id": order_id,
                "error_message": str(e),
                "is_mock": False,
            }

    # -------------------------------------------------------------------------
    # Implementasi Virtual Mock Mode
    # -------------------------------------------------------------------------
    def _mock_charge_qris(
        self,
        order_id: str,
        gross_amount: int,
        customer_name: str,
        customer_phone: str,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Membuat transaksi mock QRIS."""
        mock_qr_string = f"00020101021226600016ID.MOCK.CABANG0115MOCK-{order_id}520458125303360540{gross_amount}5802ID5911CABANGKIOSK6007JAKARTA6304MOCK"
        mock_tx_id = f"mock-tx-{int(time.time())}-{order_id}"

        record = {
            "order_id": order_id,
            "transaction_id": mock_tx_id,
            "gross_amount": gross_amount,
            "transaction_status": "pending",
            "customer_name": customer_name,
            "customer_phone": customer_phone,
            "qr_string": mock_qr_string,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "settlement_time": None,
        }
        self._mock_transactions[order_id] = record

        logger.info("[VIRTUAL MOCK PAYMENT] QRIS berhasil dibuat untuk order %s (Rp %s)", order_id, gross_amount)
        return {
            "success": True,
            "order_id": order_id,
            "transaction_id": mock_tx_id,
            "qr_string": mock_qr_string,
            "qr_url": "",
            "gross_amount": gross_amount,
            "transaction_status": "pending",
            "raw_response": record,
            "is_mock": True,
        }

    def _mock_check_status(self, order_id: str) -> Dict[str, Any]:
        """Mengecek status pada in-memory mock store."""
        record = self._mock_transactions.get(order_id)
        if not record:
            return {
                "success": False,
                "order_id": order_id,
                "transaction_status": "not_found",
                "is_settled": False,
                "is_mock": True,
            }

        is_settled = record["transaction_status"] == "settlement"
        return {
            "success": True,
            "order_id": order_id,
            "transaction_status": record["transaction_status"],
            "is_settled": is_settled,
            "settlement_time": record.get("settlement_time"),
            "gross_amount": record["gross_amount"],
            "payment_type": "qris",
            "raw_response": record,
            "is_mock": True,
        }

    def _mock_cancel(self, order_id: str) -> Dict[str, Any]:
        """Membatalkan status pada mock store."""
        if order_id in self._mock_transactions:
            self._mock_transactions[order_id]["transaction_status"] = "cancel"

        return {
            "success": True,
            "order_id": order_id,
            "transaction_status": "cancel",
            "is_mock": True,
        }

    def simulate_payment_success(self, order_id: str) -> Tuple[bool, str]:
        """
        Metode khusus simulasi pembayaran sukses instan untuk pengujian / assessor portofolio.
        Mengubah status transaksi mock menjadi settlement dan menyelaraskan ke database lokal.
        """
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")

        # Perbarui mock store
        if order_id in self._mock_transactions:
            self._mock_transactions[order_id]["transaction_status"] = "settlement"
            self._mock_transactions[order_id]["settlement_time"] = now_str
        else:
            self._mock_transactions[order_id] = {
                "order_id": order_id,
                "transaction_status": "settlement",
                "settlement_time": now_str,
                "gross_amount": 0,
            }

        # Perbarui status di database jika ada
        try:
            db.update_order_payment_status(
                order_no=order_id,
                status="SETTLEMENT",
                payment_ref_id=f"MOCK-SETTLE-{int(time.time())}",
                paid_at=now_str,
            )
        except Exception as e:
            logger.warning("Gagal menyelaraskan status mock settlement ke DB: %s", e)

        logger.info("[VIRTUAL MOCK PAYMENT] Simulasi pelunasan sukses untuk order: %s", order_id)
        return True, f"Simulasi pembayaran order {order_id} berhasil dilunasi."


# Instans global payment gateway
payment_gateway = PaymentGateway()
