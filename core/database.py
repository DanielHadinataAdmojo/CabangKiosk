"""
CabangKiosk - Offline-First Database Module
Arsitektur database tangguh berbasis SQLite lokal di folder data/ dengan opsi sinkronisasi ke MySQL Cloud.
- Menjamin zona waktu lokal konsisten (WIB / Asia/Jakarta, UTC+7).
- DILARANG melakukan auto-seeding domain bisnis tertentu (tidak ada layanan/aroma bawaan).
- Murni backend tanpa dependensi modul GUI (tkinter/customtkinter).
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from config.settings import settings

logger = logging.getLogger("CabangKiosk.Database")

# Zona Waktu Operasional: Asia/Jakarta (WIB, UTC+7)
WIB_TZ = timezone(timedelta(hours=7))


def now_wib() -> datetime:
    """Mengembalikan waktu saat ini dalam zona waktu WIB (UTC+7) sebagai naive datetime lokal."""
    return datetime.now(WIB_TZ).replace(tzinfo=None)


def now_wib_iso() -> str:
    """Mengembalikan waktu WIB dalam format string ISO YYYY-MM-DD HH:MM:SS."""
    return now_wib().strftime("%Y-%m-%d %H:%M:%S")


# Driver MySQL opsional
try:
    import pymysql
    import pymysql.cursors
    PYMYSQL_AVAILABLE = True
except ImportError:
    PYMYSQL_AVAILABLE = False

try:
    import mysql.connector
    MYSQL_CONNECTOR_AVAILABLE = True
except ImportError:
    MYSQL_CONNECTOR_AVAILABLE = False


class DatabaseManager:
    """
    Manajer database offline-first untuk CabangKiosk.
    Operasi utama menggunakan SQLite lokal di data/kiosk.db untuk menjamin ketersediaan 100%,
    dengan kemampuan mirroring dan sinkronisasi ke MySQL Cloud jika dikonfigurasi.
    """

    def __init__(self, db_path: Optional[Union[str, Path]] = None):
        self.lock = threading.RLock()
        self.db_path = Path(db_path) if db_path else settings.LOCAL_DB_PATH
        self.is_memory = str(self.db_path) == ":memory:"
        if not self.is_memory:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self.sqlite_conn: Optional[sqlite3.Connection] = None
        self.mysql_conn = None
        self.is_mysql_active = False
        self.last_cloud_error: Optional[str] = None

        self._init_sqlite()
        if settings.has_cloud_database and not self.is_memory:
            self.connect_cloud_mysql()

    def _hash_password(self, password: str) -> str:
        """Hash password dengan SHA-256."""
        return hashlib.sha256(password.encode("utf-8")).hexdigest()

    # -------------------------------------------------------------------------
    # Inisialisasi Skema SQLite Lokal
    # -------------------------------------------------------------------------
    def _init_sqlite(self):
        """Membuat koneksi SQLite dan memastikan seluruh tabel inti tersedia tanpa auto-seeding domain."""
        with self.lock:
            try:
                conn_path = ":memory:" if self.is_memory else str(self.db_path)
                self.sqlite_conn = sqlite3.connect(conn_path, check_same_thread=False)
                self.sqlite_conn.row_factory = sqlite3.Row
                self._create_sqlite_tables()
                logger.info("SQLite lokal berhasil diinisialisasi di %s", conn_path)
            except Exception as e:
                logger.error("Gagal menginisialisasi SQLite lokal: %s", e)
                raise

    def _create_sqlite_tables(self):
        """Membuat tabel skema netral bisnis di SQLite."""
        cur = self.sqlite_conn.cursor()

        # 1. Tabel Pelanggan
        cur.execute("""
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                address TEXT,
                created_at TEXT DEFAULT (datetime('now', '+7 hours')),
                updated_at TEXT DEFAULT (datetime('now', '+7 hours'))
            );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_customers_phone ON customers(phone);")

        # 2. Tabel Katalog Produk/Layanan Netral
        cur.execute("""
            CREATE TABLE IF NOT EXISTS catalog_items (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                pricing_type TEXT NOT NULL,
                price_per_unit REAL NOT NULL DEFAULT 0.0,
                min_order_price REAL NOT NULL DEFAULT 0.0,
                min_measurement REAL NOT NULL DEFAULT 0.0,
                is_active INTEGER DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now', '+7 hours'))
            );
        """)

        # 3. Tabel Opsi Tambahan / Addons Netral
        cur.execute("""
            CREATE TABLE IF NOT EXISTS addons (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                extra_price REAL NOT NULL DEFAULT 0.0,
                price_type TEXT NOT NULL DEFAULT 'flat',
                is_active INTEGER DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now', '+7 hours'))
            );
        """)

        # 4. Tabel Transaksi / Orders
        cur.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_no TEXT NOT NULL UNIQUE,
                customer_id INTEGER,
                customer_name TEXT NOT NULL,
                customer_phone TEXT NOT NULL,
                item_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                pricing_type TEXT NOT NULL,
                measurement REAL NOT NULL DEFAULT 0.0,
                unit_label TEXT NOT NULL,
                base_price REAL NOT NULL DEFAULT 0.0,
                addons_details TEXT,
                addons_total REAL NOT NULL DEFAULT 0.0,
                subtotal REAL NOT NULL DEFAULT 0.0,
                discount_amount REAL NOT NULL DEFAULT 0.0,
                tax_amount REAL NOT NULL DEFAULT 0.0,
                service_fee REAL NOT NULL DEFAULT 0.0,
                rounding_adjustment REAL NOT NULL DEFAULT 0.0,
                total_price REAL NOT NULL DEFAULT 0.0,
                payment_method TEXT NOT NULL,
                payment_status TEXT NOT NULL DEFAULT 'PENDING',
                payment_ref_id TEXT,
                paid_at TEXT,
                created_at TEXT DEFAULT (datetime('now', '+7 hours')),
                notes TEXT,
                is_synced INTEGER DEFAULT 0
            );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_orders_order_no ON orders(order_no);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(payment_status);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);")

        # 5. Tabel Administrator
        cur.execute("""
            CREATE TABLE IF NOT EXISTS admin_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT DEFAULT 'admin',
                created_at TEXT DEFAULT (datetime('now', '+7 hours'))
            );
        """)

        # 6. Tabel Metadata Sistem (Persistensi Pengaturan Runtime seperti scale_multiplier)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS kiosk_metadata (
                meta_key TEXT PRIMARY KEY,
                meta_value TEXT NOT NULL,
                updated_at TEXT DEFAULT (datetime('now', '+7 hours'))
            );
        """)

        self.sqlite_conn.commit()
        cur.close()

    # -------------------------------------------------------------------------
    # Koneksi Opsional MySQL Cloud
    # -------------------------------------------------------------------------
    def connect_cloud_mysql(self) -> Tuple[bool, str]:
        """Menyambungkan ke database MySQL Cloud berdasarkan variabel lingkungan."""
        with self.lock:
            if not settings.has_cloud_database:
                self.is_mysql_active = False
                return False, "Konfigurasi database cloud tidak diisi."

            db_cfg = {
                "host": settings.db_host,
                "port": settings.db_port,
                "user": settings.db_user,
                "password": settings.db_password,
                "database": settings.db_name,
                "connect_timeout": 5,
                "charset": "utf8mb4",
            }

            # Coba PyMySQL terlebih dahulu
            if PYMYSQL_AVAILABLE:
                try:
                    conn = pymysql.connect(
                        host=db_cfg["host"],
                        port=db_cfg["port"],
                        user=db_cfg["user"],
                        password=db_cfg["password"],
                        database=db_cfg["database"],
                        connect_timeout=db_cfg["connect_timeout"],
                        charset=db_cfg["charset"],
                        cursorclass=pymysql.cursors.DictCursor,
                        autocommit=True,
                    )
                    self.mysql_conn = conn
                    self.is_mysql_active = True
                    self.last_cloud_error = None
                    self._ensure_mysql_schema()
                    logger.info("Berhasil terhubung ke MySQL Cloud (%s) via PyMySQL", db_cfg["host"])
                    return True, f"Terhubung ke MySQL Cloud ({db_cfg['host']})"
                except Exception as e:
                    self.last_cloud_error = f"PyMySQL error: {e}"
                    logger.warning("Gagal konek MySQL via PyMySQL: %s", e)

            # Fallback ke mysql.connector
            if MYSQL_CONNECTOR_AVAILABLE:
                try:
                    conn = mysql.connector.connect(
                        host=db_cfg["host"],
                        port=db_cfg["port"],
                        user=db_cfg["user"],
                        password=db_cfg["password"],
                        database=db_cfg["database"],
                        connect_timeout=db_cfg["connect_timeout"],
                        charset=db_cfg["charset"],
                        autocommit=True,
                    )
                    self.mysql_conn = conn
                    self.is_mysql_active = True
                    self.last_cloud_error = None
                    self._ensure_mysql_schema()
                    logger.info("Berhasil terhubung ke MySQL Cloud (%s) via mysql.connector", db_cfg["host"])
                    return True, f"Terhubung ke MySQL Cloud ({db_cfg['host']})"
                except Exception as e:
                    self.last_cloud_error = f"mysql.connector error: {e}"
                    logger.warning("Gagal konek MySQL via mysql.connector: %s", e)

            self.is_mysql_active = False
            return False, self.last_cloud_error or "Driver MySQL tidak tersedia."

    def _ensure_mysql_schema(self):
        """Membuat tabel skema yang selaras di MySQL Cloud jika belum ada."""
        if not self.mysql_conn:
            return
        try:
            cur = self.mysql_conn.cursor()
            # Zona waktu MySQL disetel ke +07:00 (WIB)
            try:
                cur.execute("SET time_zone = '+07:00';")
            except Exception:
                pass

            cur.execute("""
                CREATE TABLE IF NOT EXISTS `customers` (
                    `id` INT AUTO_INCREMENT PRIMARY KEY,
                    `phone` VARCHAR(25) NOT NULL UNIQUE,
                    `name` VARCHAR(100) NOT NULL,
                    `address` TEXT NULL,
                    `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
                    `updated_at` DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    INDEX `idx_cust_phone` (`phone`)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS `catalog_items` (
                    `id` VARCHAR(50) PRIMARY KEY,
                    `name` VARCHAR(100) NOT NULL,
                    `pricing_type` VARCHAR(30) NOT NULL,
                    `price_per_unit` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `min_order_price` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `min_measurement` DECIMAL(8,2) NOT NULL DEFAULT 0.00,
                    `is_active` TINYINT(1) DEFAULT 1,
                    `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS `addons` (
                    `id` VARCHAR(50) PRIMARY KEY,
                    `name` VARCHAR(100) NOT NULL,
                    `extra_price` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `price_type` VARCHAR(30) NOT NULL DEFAULT 'flat',
                    `is_active` TINYINT(1) DEFAULT 1,
                    `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS `orders` (
                    `id` INT AUTO_INCREMENT PRIMARY KEY,
                    `order_no` VARCHAR(60) NOT NULL UNIQUE,
                    `customer_id` INT NULL,
                    `customer_name` VARCHAR(100) NOT NULL,
                    `customer_phone` VARCHAR(25) NOT NULL,
                    `item_id` VARCHAR(50) NOT NULL,
                    `item_name` VARCHAR(100) NOT NULL,
                    `pricing_type` VARCHAR(30) NOT NULL,
                    `measurement` DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    `unit_label` VARCHAR(30) NOT NULL,
                    `base_price` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `addons_details` TEXT NULL,
                    `addons_total` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `subtotal` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `discount_amount` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `tax_amount` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `service_fee` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `rounding_adjustment` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `total_price` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    `payment_method` VARCHAR(30) NOT NULL,
                    `payment_status` VARCHAR(30) NOT NULL DEFAULT 'PENDING',
                    `payment_ref_id` VARCHAR(100) NULL,
                    `paid_at` DATETIME NULL,
                    `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
                    `notes` TEXT NULL,
                    INDEX `idx_orders_no` (`order_no`),
                    INDEX `idx_orders_status` (`payment_status`),
                    INDEX `idx_orders_created` (`created_at`)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS `admin_users` (
                    `id` INT AUTO_INCREMENT PRIMARY KEY,
                    `username` VARCHAR(50) NOT NULL UNIQUE,
                    `password_hash` VARCHAR(255) NOT NULL,
                    `full_name` VARCHAR(100) NOT NULL,
                    `role` VARCHAR(30) DEFAULT 'admin',
                    `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
            """)

            cur.close()
        except Exception as e:
            logger.warning("Gagal memastikan skema MySQL Cloud: %s", e)

    # -------------------------------------------------------------------------
    # Status Koneksi
    # -------------------------------------------------------------------------
    def get_connection_status(self) -> Dict[str, Any]:
        """Mengembalikan informasi status database lokal dan cloud."""
        with self.lock:
            return {
                "local_db": str(self.db_path),
                "local_active": self.sqlite_conn is not None,
                "cloud_active": self.is_mysql_active,
                "cloud_host": settings.db_host if settings.has_cloud_database else "-",
                "cloud_database": settings.db_name if settings.has_cloud_database else "-",
                "last_cloud_error": self.last_cloud_error,
                "timezone": "Asia/Jakarta (WIB, UTC+7)",
            }

    def get_database_diagnostics(self) -> Dict[str, Any]:
        """
        Mengembalikan ringkasan kesehatan & isi database lokal beserta status konfigurasi aktif.
        Digunakan oleh Panel Admin agar status database selalu transparan bagi pengguna/operator.
        """
        with self.lock:
            db_exists = (not self.is_memory) and self.db_path.exists()
            db_size_bytes = self.db_path.stat().st_size if db_exists else 0
            active_cfg_exists = settings.ACTIVE_CONFIG_PATH.exists()

            counts = {
                "customers": 0,
                "orders": 0,
                "admin_users": 0,
                "kiosk_metadata": 0,
            }
            tables: List[str] = []
            if self.sqlite_conn is not None:
                try:
                    cur = self.sqlite_conn.cursor()
                    cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;")
                    tables = [r["name"] for r in cur.fetchall() if r["name"] != "sqlite_sequence"]
                    for tbl in list(counts.keys()):
                        if tbl in tables:
                            cur.execute(f"SELECT COUNT(*) AS cnt FROM {tbl};")
                            counts[tbl] = int(cur.fetchone()["cnt"])
                    cur.close()
                except Exception as e:
                    logger.error("Gagal membaca diagnostik database lokal: %s", e)

            if self.sqlite_conn is None:
                state = "UNAVAILABLE"
                summary = "Koneksi database lokal belum aktif."
            elif self.is_memory:
                state = "MEMORY"
                summary = f"Database berjalan di memori (mode pengujian: {counts['customers']} pelanggan, {counts['orders']} transaksi)."
            elif not db_exists:
                state = "MISSING"
                summary = "File database lokal belum ditemukan di disk dan perlu diinisialisasi."
            elif counts["customers"] == 0 and counts["orders"] == 0:
                state = "INITIALIZED_EMPTY"
                summary = (
                    "Database lokal aktif dan baru diinisialisasi (0 pelanggan, 0 transaksi). "
                    "Data akan tampil otomatis setelah ada transaksi pertama."
                )
            else:
                state = "READY"
                summary = (
                    f"Database lokal aktif ({counts['customers']} pelanggan, "
                    f"{counts['orders']} transaksi, {counts['admin_users']} akun admin)."
                )

            try:
                rel_db = str(self.db_path.relative_to(settings.PROJECT_ROOT)) if not self.is_memory else ":memory:"
            except ValueError:
                rel_db = str(self.db_path.name)

            return {
                "state": state,
                "summary": summary,
                "db_relative_path": rel_db,
                "db_exists": db_exists,
                "db_size_kb": round(db_size_bytes / 1024.0, 1),
                "active_config_exists": active_cfg_exists,
                "tables": tables,
                "counts": counts,
                "cloud_active": self.is_mysql_active,
                "has_cloud_database": settings.has_cloud_database,
                "timezone": "Asia/Jakarta (WIB, UTC+7)",
            }

    # -------------------------------------------------------------------------
    # Metadata & Persistensi Kalibrasi (scale_multiplier)
    # -------------------------------------------------------------------------
    def get_metadata(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Membaca nilai metadata sistem dari tabel kiosk_metadata."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("SELECT meta_value FROM kiosk_metadata WHERE meta_key = ?;", (key,))
                row = cur.fetchone()
                cur.close()
                if row:
                    return row["meta_value"]
            except Exception as e:
                logger.error("Gagal membaca metadata '%s': %s", key, e)
            return default

    def set_metadata(self, key: str, value: str):
        """Menyimpan atau memperbarui metadata sistem secara atomik."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("""
                    INSERT INTO kiosk_metadata (meta_key, meta_value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(meta_key) DO UPDATE SET
                        meta_value = excluded.meta_value,
                        updated_at = excluded.updated_at;
                """, (key, str(value), now_wib_iso()))
                self.sqlite_conn.commit()
                cur.close()
            except Exception as e:
                logger.error("Gagal menyimpan metadata '%s': %s", key, e)

    # -------------------------------------------------------------------------
    # Operasi Pelanggan (Customers)
    # -------------------------------------------------------------------------
    def get_customer_by_phone(self, phone: str) -> Optional[Dict[str, Any]]:
        """Mencari data pelanggan berdasarkan nomor handphone."""
        clean_phone = phone.strip()
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("SELECT * FROM customers WHERE phone = ? LIMIT 1;", (clean_phone,))
                row = cur.fetchone()
                cur.close()
                return dict(row) if row else None
            except Exception as e:
                logger.error("Gagal mengambil pelanggan phone=%s: %s", clean_phone, e)
                return None

    def save_customer(self, phone: str, name: str, address: Optional[str] = None) -> Tuple[bool, int]:
        """Menyimpan atau memperbarui pelanggan. Mengembalikan (sukses, customer_id)."""
        clean_phone = phone.strip()
        clean_name = name.strip()
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                existing = self.get_customer_by_phone(clean_phone)
                now_str = now_wib_iso()
                if existing:
                    cur.execute("""
                        UPDATE customers SET name = ?, address = ?, updated_at = ?
                        WHERE phone = ?;
                    """, (clean_name, address, now_str, clean_phone))
                    self.sqlite_conn.commit()
                    cust_id = existing["id"]
                else:
                    cur.execute("""
                        INSERT INTO customers (phone, name, address, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?);
                    """, (clean_phone, clean_name, address, now_str, now_str))
                    self.sqlite_conn.commit()
                    cust_id = cur.lastrowid
                cur.close()
                return True, cust_id
            except Exception as e:
                logger.error("Gagal menyimpan pelanggan phone=%s: %s", clean_phone, e)
                return False, -1

    def get_all_customers(self) -> List[Dict[str, Any]]:
        """Mengambil seluruh daftar pelanggan."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("SELECT * FROM customers ORDER BY created_at DESC;")
                rows = cur.fetchall()
                cur.close()
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("Gagal mengambil seluruh pelanggan: %s", e)
                return []

    def search_customers(self, search_query: str = "", limit: int = 200) -> List[Dict[str, Any]]:
        """
        Mencari data pelanggan disertai ringkasan jumlah order & total belanja lunas.
        Digunakan oleh Panel Database di Admin Panel tanpa query SQL langsung di lapisan UI.
        """
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                q_clean = search_query.strip()
                sql = """
                    SELECT
                        c.id,
                        c.phone,
                        c.name,
                        COALESCE(c.address, '-') AS address,
                        c.created_at,
                        COUNT(o.id) AS total_orders,
                        COALESCE(SUM(CASE WHEN o.payment_status = 'SETTLEMENT' THEN o.total_price ELSE 0 END), 0.0) AS total_spent
                    FROM customers c
                    LEFT JOIN orders o ON o.customer_phone = c.phone
                    WHERE 1=1
                """
                params: List[Any] = []
                if q_clean:
                    like_q = f"%{q_clean}%"
                    sql += " AND (c.name LIKE ? OR c.phone LIKE ?)"
                    params.extend([like_q, like_q])
                sql += " GROUP BY c.id ORDER BY c.created_at DESC LIMIT ?;"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
                cur.close()
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("Gagal mencari data pelanggan: %s", e)
                return []

    # -------------------------------------------------------------------------
    # Operasi Transaksi / Orders
    # -------------------------------------------------------------------------
    def create_order(self, order_data: Dict[str, Any]) -> Tuple[bool, str]:
        """
        Menyimpan order baru dengan status PENDING ke SQLite lokal.
        Mengembalikan (sukses: bool, order_no: str).
        """
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                addons_json = json.dumps(order_data.get("addons_details", []))
                now_str = now_wib_iso()

                cur.execute("""
                    INSERT INTO orders (
                        order_no, customer_id, customer_name, customer_phone,
                        item_id, item_name, pricing_type, measurement, unit_label,
                        base_price, addons_details, addons_total, subtotal,
                        discount_amount, tax_amount, service_fee, rounding_adjustment,
                        total_price, payment_method, payment_status, payment_ref_id,
                        paid_at, created_at, notes, is_synced
                    ) VALUES (
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, 0
                    );
                """, (
                    order_data["order_no"],
                    order_data.get("customer_id"),
                    order_data["customer_name"],
                    order_data["customer_phone"],
                    order_data["item_id"],
                    order_data["item_name"],
                    order_data.get("pricing_type", "weight"),
                    float(order_data.get("measurement", 0.0)),
                    order_data.get("unit_label", "Item"),
                    float(order_data.get("base_price", 0.0)),
                    addons_json,
                    float(order_data.get("addons_total", 0.0)),
                    float(order_data.get("subtotal", 0.0)),
                    float(order_data.get("discount_amount", 0.0)),
                    float(order_data.get("tax_amount", 0.0)),
                    float(order_data.get("service_fee", 0.0)),
                    float(order_data.get("rounding_adjustment", 0.0)),
                    float(order_data.get("total_price", 0.0)),
                    order_data.get("payment_method", "QRIS"),
                    order_data.get("payment_status", "PENDING"),
                    order_data.get("payment_ref_id"),
                    order_data.get("paid_at"),
                    now_str,
                    order_data.get("notes"),
                ))
                self.sqlite_conn.commit()
                cur.close()
                return True, order_data["order_no"]
            except Exception as e:
                logger.error("Gagal membuat order %s: %s", order_data.get("order_no"), e)
                return False, str(e)

    def get_order_by_order_no(self, order_no: str) -> Optional[Dict[str, Any]]:
        """Mengambil data order berdasarkan nomor order."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("SELECT * FROM orders WHERE order_no = ? LIMIT 1;", (order_no,))
                row = cur.fetchone()
                cur.close()
                if row:
                    res = dict(row)
                    if res.get("addons_details"):
                        try:
                            res["addons_details"] = json.loads(res["addons_details"])
                        except Exception:
                            pass
                    return res
            except Exception as e:
                logger.error("Gagal mengambil order %s: %s", order_no, e)
            return None

    def update_order_payment_status(
        self,
        order_no: str,
        status: str,
        payment_ref_id: Optional[str] = None,
        paid_at: Optional[str] = None,
    ) -> bool:
        """Memperbarui status pembayaran order (misal: 'SETTLEMENT', 'CANCELLED')."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                if status == "SETTLEMENT" and not paid_at:
                    paid_at = now_wib_iso()

                cur.execute("""
                    UPDATE orders SET
                        payment_status = ?,
                        payment_ref_id = COALESCE(?, payment_ref_id),
                        paid_at = COALESCE(?, paid_at),
                        is_synced = 0
                    WHERE order_no = ?;
                """, (status, payment_ref_id, paid_at, order_no))
                self.sqlite_conn.commit()
                cur.close()
                return True
            except Exception as e:
                logger.error("Gagal mengupdate status order %s ke %s: %s", order_no, status, e)
                return False

    def cancel_order(self, order_no: str, reason: Optional[str] = None) -> bool:
        """Membatalkan order dengan status CANCELLED."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                note = f"Dibatalkan: {reason}" if reason else "Dibatalkan oleh pengguna/admin"
                cur.execute("""
                    UPDATE orders SET
                        payment_status = 'CANCELLED',
                        notes = COALESCE(notes || ' | ' || ?, ?),
                        is_synced = 0
                    WHERE order_no = ?;
                """, (note, note, order_no))
                self.sqlite_conn.commit()
                cur.close()
                return True
            except Exception as e:
                logger.error("Gagal membatalkan order %s: %s", order_no, e)
                return False

    def get_recent_transactions(
        self,
        limit: int = 100,
        status_filter: Optional[str] = None,
        search_query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Mengambil riwayat transaksi terbaru dengan opsi filter status dan pencarian."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                query = "SELECT * FROM orders WHERE 1=1"
                params: List[Any] = []

                if status_filter and status_filter.upper() != "ALL":
                    query += " AND payment_status = ?"
                    params.append(status_filter.upper())

                if search_query:
                    q = f"%{search_query.strip()}%"
                    query += " AND (order_no LIKE ? OR customer_name LIKE ? OR customer_phone LIKE ?)"
                    params.extend([q, q, q])

                query += " ORDER BY created_at DESC LIMIT ?"
                params.append(limit)

                cur.execute(query, tuple(params))
                rows = cur.fetchall()
                cur.close()

                results = []
                for r in rows:
                    d = dict(r)
                    if d.get("addons_details"):
                        try:
                            d["addons_details"] = json.loads(d["addons_details"])
                        except Exception:
                            pass
                    results.append(d)
                return results
            except Exception as e:
                logger.error("Gagal mengambil riwayat transaksi: %s", e)
                return []

    def get_revenue_report(self, period: str = "daily") -> List[Dict[str, Any]]:
        """
        Menghasilkan rekap laporan omset pendapatan (hanya order berstatus SETTLEMENT).
        Period: 'daily' (per tanggal), 'monthly' (per bulan YYYY-MM), 'yearly' (per tahun YYYY).
        """
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                if period == "monthly":
                    group_format = "%Y-%m"
                elif period == "yearly":
                    group_format = "%Y"
                else:
                    group_format = "%Y-%m-%d"

                query = f"""
                    SELECT
                        strftime('{group_format}', created_at) AS period_date,
                        COUNT(id) AS total_orders,
                        COALESCE(SUM(measurement), 0.0) AS total_measurement,
                        COALESCE(SUM(total_price), 0.0) AS total_revenue
                    FROM orders
                    WHERE payment_status = 'SETTLEMENT'
                    GROUP BY strftime('{group_format}', created_at)
                    ORDER BY period_date DESC;
                """
                cur.execute(query)
                rows = cur.fetchall()
                cur.close()
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("Gagal mengambil laporan pendapatan (%s): %s", period, e)
                return []

    # -------------------------------------------------------------------------
    # Otentikasi Admin
    # -------------------------------------------------------------------------
    def ensure_default_admin(self, default_username: str = "admin", default_password: str = "admin123"):
        """Memastikan akun admin minimal ada satu jika tabel admin_users kosong."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("SELECT COUNT(*) AS cnt FROM admin_users;")
                count = cur.fetchone()["cnt"]
                if count == 0:
                    pw_hash = self._hash_password(default_password)
                    cur.execute("""
                        INSERT INTO admin_users (username, password_hash, full_name, role, created_at)
                        VALUES (?, ?, ?, 'admin', ?);
                    """, (default_username, pw_hash, "Administrator Kiosk", now_wib_iso()))
                    self.sqlite_conn.commit()
                    logger.info("Admin default '%s' dibuat otomatis.", default_username)
                cur.close()
            except Exception as e:
                logger.error("Gagal membuat admin default: %s", e)

    def verify_admin_login(self, username: str, password: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Memverifikasi kredensial login admin."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                pw_hash = self._hash_password(password)
                cur.execute("""
                    SELECT id, username, full_name, role FROM admin_users
                    WHERE username = ? AND password_hash = ? LIMIT 1;
                """, (username.strip(), pw_hash))
                row = cur.fetchone()
                cur.close()
                if row:
                    return True, dict(row)
                return False, None
            except Exception as e:
                logger.error("Gagal verifikasi login admin %s: %s", username, e)
                return False, None

    def get_all_admins(self) -> List[Dict[str, Any]]:
        """Mengambil daftar akun admin tanpa mengekspos hash password."""
        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                cur.execute("SELECT id, username, full_name, role, created_at FROM admin_users ORDER BY id ASC;")
                rows = cur.fetchall()
                cur.close()
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("Gagal mengambil daftar akun admin: %s", e)
                return []

    def update_admin_credentials(
        self,
        current_username: str,
        current_password: str,
        new_username: Optional[str] = None,
        new_password: Optional[str] = None,
        new_full_name: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Memperbarui username, nama lengkap, dan/atau password admin secara aman.
        Wajib memverifikasi password saat ini sebelum melakukan perubahan.
        """
        cur_user = current_username.strip()
        if not cur_user or not current_password:
            return False, "Username dan password saat ini wajib diisi untuk verifikasi."

        ok_auth, admin_row = self.verify_admin_login(cur_user, current_password)
        if not ok_auth or not admin_row:
            return False, "Username atau password saat ini tidak sesuai."

        target_username = (new_username or cur_user).strip()
        target_name = (new_full_name or admin_row.get("full_name", "Administrator Kiosk")).strip()

        if len(target_username) < 3 or " " in target_username:
            return False, "Username baru minimal 3 karakter dan tidak boleh mengandung spasi."

        if new_password is not None and new_password != "":
            if len(new_password) < 6:
                return False, "Password baru minimal 6 karakter demi keamanan."
            new_pw_hash = self._hash_password(new_password)
        else:
            new_pw_hash = None

        with self.lock:
            try:
                cur = self.sqlite_conn.cursor()
                if target_username != cur_user:
                    cur.execute(
                        "SELECT id FROM admin_users WHERE username = ? AND id != ? LIMIT 1;",
                        (target_username, admin_row["id"]),
                    )
                    if cur.fetchone():
                        cur.close()
                        return False, f"Username '{target_username}' sudah digunakan akun lain."

                if new_pw_hash:
                    cur.execute(
                        """
                        UPDATE admin_users
                        SET username = ?, password_hash = ?, full_name = ?
                        WHERE id = ?;
                        """,
                        (target_username, new_pw_hash, target_name, admin_row["id"]),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE admin_users
                        SET username = ?, full_name = ?
                        WHERE id = ?;
                        """,
                        (target_username, target_name, admin_row["id"]),
                    )
                self.sqlite_conn.commit()
                cur.close()
                logger.info("Akun admin ID=%s berhasil diperbarui (username=%s).", admin_row["id"], target_username)
                return True, f"Konfigurasi akun admin '{target_username}' berhasil diperbarui."
            except Exception as e:
                logger.error("Gagal memperbarui akun admin: %s", e)
                return False, f"Gagal memperbarui akun admin: {e}"

    # -------------------------------------------------------------------------
    # Manajemen Sumber Daya & Penutupan
    # -------------------------------------------------------------------------
    def close(self):
        """Menutup koneksi database lokal dan cloud secara aman."""
        with self.lock:
            if self.sqlite_conn:
                try:
                    self.sqlite_conn.close()
                except Exception:
                    pass
                self.sqlite_conn = None
            if self.mysql_conn:
                try:
                    self.mysql_conn.close()
                except Exception:
                    pass
                self.mysql_conn = None
            self.is_mysql_active = False


# Instans global default database manager
db = DatabaseManager()
