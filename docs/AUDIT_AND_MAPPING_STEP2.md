# LAPORAN AUDIT HIGIENITAS KODE & PEMETAAN KOMPONEN INTI (STEP 2)
Proyek: **CabangKiosk**  
Tanggal Audit: 2026-11-29 (Disanitasi Ulang pada Step 6: 2026-12-01)  
Status: **SELESAI & TERVERIFIKASI**

---

## 1. Ringkasan Audit Kode Sumber Lama (`<LEGACY_PROJECT_DIR>`)

Audit menyeluruh telah dilakukan terhadap seluruh file Python, JSON, INI, dan teks pada direktori sumber lama. Ditemukan sejumlah kerentanan keamanan, data dummy seeding, serta penguncian domain (*hardcoded business logic*).

### 1.1 Kredensial Sensitif & Rahasia Sistem (Zero-Leak Policy)
| File Sumber Lama | Jenis Temuan Sensitif | Tindakan di CabangKiosk |
| :--- | :--- | :--- |
| `.env` | Password hosting MySQL (`[REDACTED_DB_PASSWORD]`), Live Midtrans Server Key (`[REDACTED_PAYMENT_PROD_KEY]`) | **Disingkirkan total.** Hanya gunakan `.env.example` bersanitasi. |
| `config.ini` | Host MySQL (`[REDACTED_HOSTING_DOMAIN]`), user & password plaintext, Server Key Midtrans | **Ditiadakan.** Sistem konfigurasi baru menggunakan `.env` + `blank_template.json`. |
| `kiosk_config.json` | Password DB hosting, path file kunci absolut, Server Key produksi | **Ditiadakan.** Diganti arsitektur template konfigurasi mandiri. |
| `bigklin_kiosk_api_key.txt` | Midtrans Sandbox Server Key (`[REDACTED_PAYMENT_SANDBOX_KEY]`) | **Disingkirkan total.** Tidak boleh ada file teks berisi API key. |
| `bigklin_kiosk_api_key_final.txt` | Midtrans Production Server Key (`[REDACTED_PAYMENT_PROD_KEY]`) | **Disingkirkan total.** Tidak boleh ada file teks berisi API key. |
| `sync_manager.py` | Hardcoded dict konfigurasi hosting dengan host & password | **Dihapus total.** Koneksi cloud dibaca via variabel lingkungan runtime. |
| `sync_all_databases.py` | Hardcoded dict koneksi database lokal & cloud | **Dihapus total.** Seluruh kredensial wajib dibaca dari `.env`. |

### 1.2 Hardcoded Absolute Path
| File Sumber Lama | Path Ditemukan | Tindakan di CabangKiosk |
| :--- | :--- | :--- |
| `kiosk_config.json` | Path absolut folder unduhan lokal (`<USER_HOME>/Downloads/...`) | **Dihapus.** Diganti path dinamis berbasis root proyek (`pathlib.Path`). |
| `config.ini` | Path absolut folder unduhan lokal (`<USER_HOME>/Downloads/...`) | **Dihapus.** |
| `.env` | Path absolut folder unduhan lokal (`<USER_HOME>/Downloads/...`) | **Dihapus.** |
| `admin_ui.py` & `cek_db.py` | Hardcoded string direktori user / instruksi absolut | **Dibersihkan.** Menggunakan path relatif dinamis. |

### 1.3 Skrip Dummy Seeding & Automated QA Residu
| File Sumber Lama | Masalah / Temuan | Dampak Residu | Tindakan di CabangKiosk |
| :--- | :--- | :--- | :--- |
| `test_suite.py` | Injeksi transaksi order dummy (pola QA/Cancel/Auto-Test) | Meninggalkan 123 transaksi pada database lokal lama dan ratusan file struk uji | **Karantina / Isolasi.** Seluruh pengujian di CabangKiosk wajib menggunakan mock in-memory (`:memory:`) dan dilarang mengotori database aktif. |
| `test_customer_trial.py` | Menginjeksi transaksi uji coba Rp 1 ke transaksi | Mengotori log transaksi jika saklar trial aktif | **Dihapus dari alur transaksi inti.** Digantikan oleh Virtual Mock Mode yang terisolasi penuh. |
| `database.py` (fungsi seed bawaan) | Menjalankan seeding otomatis layanan & varian domain tunggal saat tabel dibuat | Mengunci database ke satu domain usaha secara paksa | **Dihapus total.** CabangKiosk dibangun dari template kosongan tanpa preset bisnis terkunci. |

---

## 2. Jaminan Integritas Database Eksisting
Sesuai **AGENTS.md** Bagian 2:
- Database lokal lama (`<LEGACY_PROJECT_DIR>/bigklin_local.db`) dan database MySQL Online di hosting **TIDAK DISENTUH, TIDAK DIMODIFIKASI, DAN TIDAK DIJALANKAN OPERASI PEMBERSIHAN / DELETE**.
- CabangKiosk mengelola database lokalnya sendiri di direktori `data/` yang sepenuhnya independen.

---

## 3. Pemetaan Modul Inti ke Arsitektur CabangKiosk

| Modul Lama | Lokasi Target Baru (`CabangKiosk`) | Fitur Unggulan yang Dipertahankan & Ditingkatkan |
| :--- | :--- | :--- |
| `config.py`, `kiosk_config.json` | `config/settings.py`<br>`config/blank_template.json`<br>`config/template_manager.py` | Konfigurasi dinamis netral bisnis, sanitasi `.env`, template kosongan ramah awam. |
| `database.py`, `db_connection.py` | `core/database.py` | Koneksi SQLite lokal + MySQL Online, multi-driver fallback (PyMySQL/mysql-connector), zero auto-seeding. |
| `sync_manager.py`, `sync_all_databases.py` | `core/sync.py` | Mesin sinkronisasi offline-first, pencegahan duplikasi data, zero hardcoded credentials. |
| Logika hitung di UI lama | `core/pricing_engine.py` | Mesin kalkulasi fleksibel (berat kg/gram, per item/pcs, kuantitas, flat, tiered, diskon) netral bisnis. |
| `receipt.py` | `core/receipt_builder.py` | Generator struk thermal fleksibel (58mm/80mm) yang merender teks dinamis sesuai template usaha aktif. |
| `iot_scale.py` | `hardware/scale_reader.py` | Filter baudrate, deteksi auto-reset ESP32, isolasi port dari proses ganda, persistensi kalibrasi `scale_multiplier`, **Virtual Mock Scale**. |
| `printer_manager.py` | `hardware/printer.py` | Smart Windows Spooler RAW printing, auto-detect port USB/COM, health-check fail-soft, **Virtual Mock Printer**. |
| `midtrans_api.py` | `hardware/payment.py` | Integrasi QRIS Midtrans API dinamis dari `.env`, **Virtual Mock Payment Mode** (simulasi bayar sukses instan). |
| `ui_kiosk.py` | `ui/customer_kiosk.py` | Layar sentuh pelanggan responsif, ramah layar kios, render dinamis sesuai `active_config.json`. |
| `admin_ui.py` | `ui/admin_panel.py` | Panel admin gaptek-friendly untuk wizard setup usaha, katalog harga, dan kalibrasi timbangan tanpa edit file manual. |
| `test_*.py` | `tests/` | Unit & integration tests yang terisolasi penuh (mocking / in-memory SQLite). |
