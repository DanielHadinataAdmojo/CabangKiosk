"""
CabangKiosk - Offline-First Database Synchronization Manager
Mengelola sinkronisasi dua arah dan replikasi data transaksi/pelanggan dari SQLite lokal ke MySQL Cloud.
- Menjamin sistem tetap melayani pelanggan secara offline jika jaringan terputus.
- Membaca kredensial hanya melalui variabel lingkungan (.env) tanpa hardcode.
- Murni backend tanpa dependensi antarmuka GUI.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from config.settings import settings
from core.database import db, now_wib_iso

logger = logging.getLogger("CabangKiosk.Sync")


class SyncManager:
    """
    Manajer sinkronisasi database offline-first.
    Memantau antrean transaksi yang belum terkirim (is_synced = 0) dan mendorongnya
    ke MySQL Cloud saat koneksi tersedia.
    """

    def __init__(self, db_manager=None):
        self.db = db_manager or db
        self.lock = threading.RLock()
        self.last_sync_time: Optional[str] = None
        self.last_sync_status: str = "INITIALIZED"
        self.last_sync_error: Optional[str] = None

    def check_cloud_connection(self) -> Tuple[bool, str]:
        """Memeriksa apakah database MySQL Cloud dapat dihubungi."""
        if not settings.has_cloud_database:
            return False, "Database cloud tidak dikonfigurasi di .env."

        # Coba konek jika belum aktif
        if not self.db.is_mysql_active or not self.db.mysql_conn:
            ok, msg = self.db.connect_cloud_mysql()
            if not ok:
                return False, msg

        # Verifikasi ping koneksi
        try:
            if hasattr(self.db.mysql_conn, "ping"):
                self.db.mysql_conn.ping(reconnect=True)
            cur = self.db.mysql_conn.cursor()
            cur.execute("SELECT 1;")
            cur.fetchone()
            cur.close()
            return True, f"Koneksi Cloud MySQL Aktif ({settings.db_host}:{settings.db_port})"
        except Exception as e:
            self.db.is_mysql_active = False
            return False, f"Gagal menghubungi MySQL Cloud: {e}"

    def get_sync_status(self) -> Dict[str, Any]:
        """Mengembalikan status sinkronisasi terkini."""
        pending_count = 0
        with self.db.lock:
            try:
                cur = self.db.sqlite_conn.cursor()
                cur.execute("SELECT COUNT(*) AS cnt FROM orders WHERE is_synced = 0;")
                pending_count = cur.fetchone()["cnt"]
                cur.close()
            except Exception:
                pass

        return {
            "has_cloud_database": settings.has_cloud_database,
            "cloud_active": self.db.is_mysql_active,
            "cloud_host": settings.db_host if settings.has_cloud_database else "-",
            "pending_orders_count": pending_count,
            "last_sync_time": self.last_sync_time or "-",
            "last_sync_status": self.last_sync_status,
            "last_sync_error": self.last_sync_error,
        }

    def sync_orders_to_cloud(self) -> Tuple[int, Optional[str]]:
        """Mendorong seluruh order yang belum tersinkronkan (is_synced = 0) ke MySQL Cloud."""
        with self.lock:
            is_connected, msg = self.check_cloud_connection()
            if not is_connected:
                return 0, msg

            try:
                # Ambil pesanan yang belum disinkronkan dari SQLite
                with self.db.lock:
                    cur_local = self.db.sqlite_conn.cursor()
                    cur_local.execute("SELECT * FROM orders WHERE is_synced = 0 ORDER BY id ASC;")
                    unsynced_orders = [dict(r) for r in cur_local.fetchall()]
                    cur_local.close()

                if not unsynced_orders:
                    return 0, None

                cur_cloud = self.db.mysql_conn.cursor()
                synced_order_nos: List[str] = []

                for order in unsynced_orders:
                    # Upsert ke MySQL Cloud
                    cur_cloud.execute("""
                        INSERT INTO `orders` (
                            `order_no`, `customer_id`, `customer_name`, `customer_phone`,
                            `item_id`, `item_name`, `pricing_type`, `measurement`, `unit_label`,
                            `base_price`, `addons_details`, `addons_total`, `subtotal`,
                            `discount_amount`, `tax_amount`, `service_fee`, `rounding_adjustment`,
                            `total_price`, `payment_method`, `payment_status`, `payment_ref_id`,
                            `paid_at`, `created_at`, `notes`
                        ) VALUES (
                            %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s
                        ) ON DUPLICATE KEY UPDATE
                            `payment_status` = VALUES(`payment_status`),
                            `payment_ref_id` = VALUES(`payment_ref_id`),
                            `paid_at` = VALUES(`paid_at`),
                            `notes` = VALUES(`notes`);
                    """, (
                        order["order_no"],
                        order.get("customer_id"),
                        order["customer_name"],
                        order["customer_phone"],
                        order["item_id"],
                        order["item_name"],
                        order.get("pricing_type", "weight"),
                        float(order.get("measurement", 0.0)),
                        order.get("unit_label", "Item"),
                        float(order.get("base_price", 0.0)),
                        order.get("addons_details") if isinstance(order.get("addons_details"), str) else json.dumps(order.get("addons_details", [])),
                        float(order.get("addons_total", 0.0)),
                        float(order.get("subtotal", 0.0)),
                        float(order.get("discount_amount", 0.0)),
                        float(order.get("tax_amount", 0.0)),
                        float(order.get("service_fee", 0.0)),
                        float(order.get("rounding_adjustment", 0.0)),
                        float(order.get("total_price", 0.0)),
                        order.get("payment_method", "QRIS"),
                        order.get("payment_status", "PENDING"),
                        order.get("payment_ref_id"),
                        order.get("paid_at"),
                        order.get("created_at"),
                        order.get("notes"),
                    ))
                    synced_order_nos.append(order["order_no"])

                if hasattr(self.db.mysql_conn, "commit"):
                    self.db.mysql_conn.commit()
                cur_cloud.close()

                # Tandai is_synced = 1 di SQLite lokal
                with self.db.lock:
                    cur_update = self.db.sqlite_conn.cursor()
                    for o_no in synced_order_nos:
                        cur_update.execute("UPDATE orders SET is_synced = 1 WHERE order_no = ?;", (o_no,))
                    self.db.sqlite_conn.commit()
                    cur_update.close()

                return len(synced_order_nos), None

            except Exception as e:
                logger.error("Gagal melakukan sinkronisasi order ke cloud: %s", e)
                return 0, str(e)

    def sync_customers_to_cloud(self) -> Tuple[int, Optional[str]]:
        """Mendorong seluruh pelanggan lokal ke MySQL Cloud."""
        with self.lock:
            is_connected, msg = self.check_cloud_connection()
            if not is_connected:
                return 0, msg

            try:
                with self.db.lock:
                    cur_local = self.db.sqlite_conn.cursor()
                    cur_local.execute("SELECT * FROM customers;")
                    customers = [dict(r) for r in cur_local.fetchall()]
                    cur_local.close()

                if not customers:
                    return 0, None

                cur_cloud = self.db.mysql_conn.cursor()
                for c in customers:
                    cur_cloud.execute("""
                        INSERT INTO `customers` (`phone`, `name`, `address`, `created_at`, `updated_at`)
                        VALUES (%s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                            `name` = VALUES(`name`),
                            `address` = VALUES(`address`),
                            `updated_at` = VALUES(`updated_at`);
                    """, (
                        c["phone"],
                        c["name"],
                        c.get("address"),
                        c.get("created_at"),
                        c.get("updated_at"),
                    ))

                if hasattr(self.db.mysql_conn, "commit"):
                    self.db.mysql_conn.commit()
                cur_cloud.close()
                return len(customers), None

            except Exception as e:
                logger.error("Gagal melakukan sinkronisasi pelanggan ke cloud: %s", e)
                return 0, str(e)

    def sync_all(self) -> Dict[str, Any]:
        """Menjalankan sinkronisasi penuh (Order + Pelanggan) ke cloud."""
        with self.lock:
            if not settings.has_cloud_database:
                self.last_sync_status = "LOCAL_ONLY"
                return {
                    "success": True,
                    "mode": "LOCAL_ONLY",
                    "message": "Aplikasi beroperasi dalam mode SQLite lokal penuh (tanpa cloud).",
                    "synced_orders": 0,
                    "synced_customers": 0,
                }

            is_connected, conn_msg = self.check_cloud_connection()
            if not is_connected:
                self.last_sync_status = "OFFLINE"
                self.last_sync_error = conn_msg
                return {
                    "success": False,
                    "mode": "OFFLINE",
                    "message": f"Koneksi cloud terputus: {conn_msg}. Transaksi tersimpan aman di SQLite lokal.",
                    "synced_orders": 0,
                    "synced_customers": 0,
                }

            orders_synced, ord_err = self.sync_orders_to_cloud()
            cust_synced, cust_err = self.sync_customers_to_cloud()

            if ord_err or cust_err:
                self.last_sync_status = "PARTIAL_ERROR"
                self.last_sync_error = ord_err or cust_err
                return {
                    "success": False,
                    "mode": "PARTIAL_ERROR",
                    "message": f"Sinkronisasi sebagian gagal: {self.last_sync_error}",
                    "synced_orders": orders_synced,
                    "synced_customers": cust_synced,
                }

            self.last_sync_time = now_wib_iso()
            self.last_sync_status = "SYNCHRONIZED"
            self.last_sync_error = None

            return {
                "success": True,
                "mode": "SYNCHRONIZED",
                "message": f"Sinkronisasi berhasil ({orders_synced} pesanan, {cust_synced} pelanggan).",
                "synced_orders": orders_synced,
                "synced_customers": cust_synced,
                "sync_time": self.last_sync_time,
            }


# Instans global sync manager
sync_manager = SyncManager()
