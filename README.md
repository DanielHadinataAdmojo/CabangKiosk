# CabangKiosk

**CabangKiosk** adalah aplikasi desktop *self-service kiosk* layar sentuh berbasis Python yang dirancang **netral terhadap jenis usaha (berbasis template kosongan)**, **ramah pengguna awam (*gaptek-friendly*)**, **offline-first**, serta memakai arsitektur pembayaran **Dual-Mode** (**Virtual Mock Mode** sebagai bawaan portofolio + **BYOK / Bring Your Own Key** lokal opsional untuk Midtrans QRIS Sandbox maupun Production).

---

## 1. Latar Belakang & Solusi Transformasi

Proyek ini merupakan hasil arsitektur ulang (*refactoring*) menyeluruh dari prototipe kios desktop generasi sebelumnya agar bersih, modular, aman dipublikasikan ke GitHub, dan langsung siap didemonstrasikan tanpa perangkat keras fisik.

| Tantangan pada Prototipe Lama | Solusi pada CabangKiosk |
| :--- | :--- |
| Istilah, kategori, dan daftar produk/tarif terkunci pada satu jenis bisnis tertentu di dalam kode. | **Template Kosongan Netral** (`config/blank_template.json`): pemilik usaha mengisi sendiri nama usaha, satuan (`item`, `pcs`, `pack`, `porsi`, `kg`, dll.), katalog, opsi tambahan, tarif, dan teks layar. |
| Pengaturan memerlukan edit file JSON/INI atau kode secara manual. | **Panel Admin 6 Tab & Wizard Setup** ramah pengguna awam lengkap dengan validasi berbahasa Indonesia dan tombol **Reset ke Template Kosong**. |
| Kredensial database, kunci payment gateway, dan path lokal tersebar di file konfigurasi. | **Zero-Leak Policy & BYOK Lokal**: tidak ada rahasia di repositori maupun `.exe`; kunci Midtrans opsional disimpan hanya di konfigurasi lokal yang diblokir `.gitignore`. |
| Skrip pengujian otomatis menginjeksi data dummy ke database aktif atau meninggalkan file sisa. | **Isolasi Penuh `pytest` + `tmp_path`**: seluruh pengujian berjalan di direktori temporer tanpa menyentuh database aktif maupun meninggalkan file sisa di workspace. |
| Demo & pengujian bergantung pada timbangan serial, printer thermal, dan akun gateway asli. | **Virtual Mock Mode Bawaan**: simulasi timbangan virtual, pembayaran QRIS lunas instan, serta printer & pratinjau struk virtual langsung aktif tanpa kredensial. |

---

## 2. Arsitektur Modular 4 Lapisan

CabangKiosk memisahkan tanggung jawab secara ketat ke dalam 4 lapisan agar mudah dirawat, diuji, dan dikembangkan:

```text
CabangKiosk/
├── main.py                         # Entry point utama aplikasi (GUI, --mock, --production, --check, DPI awareness)
├── .env.example                    # Templat variabel lingkungan aman (tanpa kredensial)
├── .gitignore                      # Melindungi .env, active_config.json, data/, build/, dist/, *.spec, *.db, *.txt kunci
├── pytest.ini                      # Konfigurasi pytest (marker smoke & tanpa .pytest_cache di root)
├── requirements.txt                # Daftar dependensi Python
├── config/                         # Lapisan Konfigurasi (tanpa logika UI/SQL/serial)
│   ├── blank_template.json         # Template kosongan netral bawaan repositori (bersih tanpa rahasia)
│   ├── settings.py                 # Pembaca .env & resolusi path relatif (mode Python & frozen PyInstaller)
│   ├── template_manager.py         # Muat, validasi ramah awam, simpan atomik, & reset ke template kosong
│   └── byok_manager.py             # Parser BYOK (.txt/manual), deteksi Sandbox/Production, masking, & reset ke Mock
├── core/                           # Lapisan Logika Bisnis & Data Murni (bebas GUI & driver hardware)
│   ├── pricing_engine.py           # Mesin tarif fleksibel (quantity, weight, flat, tiered, addons, pajak, pembulatan)
│   ├── database.py                 # SQLite lokal offline-first (WIB UTC+7) + opsi sinkronisasi MySQL Cloud
│   ├── sync.py                     # Sinkronisasi antrean offline-first SQLite <-> MySQL Cloud
│   ├── order_service.py            # Manajemen siklus hidup pesanan (PENDING -> SETTLEMENT / CANCELLED)
│   └── receipt_builder.py          # Generator teks struk 58mm/80mm dinamis, ESC/POS, & arsip digital
├── hardware/                       # Lapisan Adaptor Perangkat Keras + Virtual Mock Mode (bebas GUI)
│   ├── scale_reader.py             # Timbangan opsional ESP32 + HX711, persistensi scale_multiplier, & Virtual Mock Scale
│   ├── printer.py                  # Printer thermal EPPOS EPX588 (Windows Spooler RAW fail-safe) + Virtual Mock Spooler
│   └── payment.py                  # Dual-Mode Midtrans QRIS Core API (Virtual Mock default + Sandbox/Production)
├── ui/                             # Lapisan Antarmuka Layar Sentuh (bebas SQL & serial langsung)
│   ├── customer_kiosk.py           # Layar sentuh pelanggan 5 langkah + indikator mode pembayaran real-time
│   ├── admin_panel.py              # Panel Admin 6 tab (Setup Usaha, Database/Pelanggan, Hardware, & BYOK Midtrans)
│   └── components/                 # Token tema signage (tkinter/ttk murni), dialog auto-fit, QRDisplayWidget, MockScaleBar
├── scripts/
│   └── build_exe.py                # Skrip build .exe aman (pra-validasi Zero-Leak, eksklusi rahasia/test, --dry-run)
├── docs/
│   └── AUDIT_AND_MAPPING_STEP2.md  # Catatan audit kebersihan kode & pemetaan arsitektur
└── tests/                          # Suite pengujian otomatis terisolasi tmp_path (conftest.py, Step 2-7, smoke, BYOK)
```

---

## 3. Fitur Utama & Modul Perangkat Keras Opsional

1. **Template Kosongan & Panel Admin 6 Tab Ramah Awam**
   - Saat pertama kali dijalankan (*first-run*), kios tampil dalam *Mode Template Kosong* dengan panduan 3 langkah.
   - Melalui **Panel Admin**, pengguna mengatur identitas & teks layar (Tab 1), satuan & aturan tarif (Tab 2), katalog & opsi tambahan (Tab 3), cek status database/pelanggan/transaksi (Tab 4), kalibrasi timbangan & uji printer (Tab 5), serta akun admin, perangkat, dan BYOK pembayaran (Tab 6).
   - Tersedia tombol **Reset ke Template Kosong** satu klik tanpa menghapus riwayat transaksi database.
2. **Pembayaran Dual-Mode (Virtual Mock Default + BYOK Midtrans)**
   - **Virtual Mock Mode (Default):** Aktif otomatis saat belum ada kunci Midtrans lokal, sehingga pengunjung GitHub atau penguji portofolio dapat menyelesaikan transaksi QRIS dari awal hingga struk tanpa akun gateway.
   - **BYOK Lokal Opsional:** Admin dapat memasukkan Server Key secara manual atau mengimpor satu kali dari berkas `.txt` di Tab 6; aplikasi otomatis mendeteksi **Midtrans Sandbox** maupun **Midtrans Production**, menyamarkan tampilan kunci (hanya 4 karakter terakhir, misal `••••••••X9IV`), dan menyediakan tombol **Reset ke Virtual Mock Mode**.
3. **Mesin Hitung Harga Fleksibel (`core/pricing_engine.py`)**
   - Mendukung 4 skema tarif: `quantity`, `weight`, `flat`, dan `tiered` (bertingkat/grosir), ditambah opsi tambahan (`flat`/`per_unit`), tarif minimum, pajak, biaya layanan, dan pembulatan.
4. **Database Offline-First & Sinkronisasi Cloud (`core/database.py`, `core/sync.py`)**
   - Seluruh transaksi dan data pelanggan tersimpan di SQLite lokal (`data/kiosk.db`, zona waktu WIB UTC+7) dan dapat disinkronkan secara opsional ke MySQL Cloud.
5. **Modul Perangkat Keras Opsional (*Fail-Safe*):**
   - **Timbangan Digital ESP32 + HX711 (`hardware/scale_reader.py`):** Bersifat opsional (aktif bila satuan usaha memerlukan timbangan), mendukung kalibrasi 2-titik dengan persistensi `scale_multiplier` agar tidak kembali ke `1.0` saat restart, proteksi konflik port serial ganda, serta *fallback* mulus ke *Virtual Mock Scale* saat perangkat tidak terhubung.
   - **Printer Thermal EPPOS EPX588 (`hardware/printer.py`):** Mendukung cetak ESC/POS 58mm/80mm melalui Windows Print Spooler (RAW) dengan mekanisme *fail-safe* — bila printer fisik offline atau belum terpasang, pencetakan otomatis dialihkan ke *Virtual Mock Spooler* dan arsip struk digital (`data/receipts/`) tanpa crash.

---

## 4. Quick Start — Menjalankan Demo di Virtual Mock Mode (Bawaan)

Tanpa perlu mengisi `.env` atau kunci API apa pun, CabangKiosk langsung berjalan dalam **Virtual Mock Mode**.

### Langkah 1: Siapkan Environment Python
Gunakan Python 3.11+ di dalam *virtual environment*:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> **Catatan UI:** CabangKiosk memakai `tkinter`/`ttk` murni (bawaan Python) dengan *Windows DPI awareness* yang konsisten antara mode terminal dan `.exe`, sehingga dimensi dialog dan tombol tampil seragam tanpa distorsi skala.

### Langkah 2: Cek Diagnostik Awal (Opsional)
```powershell
python main.py --check
```

### Langkah 3: Jalankan Aplikasi Kios
```powershell
python main.py --mock
```
*(Atau cukup `python main.py` maupun jalankan langsung `dist\CabangKiosk\CabangKiosk.exe`.)*

### Akses Awal Panel Admin & Penggantian Password
Demi keamanan layar kios publik, informasi akun bawaan **tidak ditampilkan pada dialog login antarmuka**. Untuk instalasi baru (*fresh install*), sistem membuat satu akun setup awal secara otomatis:

- **Username awal:** `admin`
- **Password awal:** `admin123`

> **Anjuran Keamanan:** Sebelum penggunaan operasional nyata, segera buka **Panel Admin -> Tab 6 (Konfigurasi Admin)** untuk mengganti username/password administrator (minimal 6 karakter, disimpan sebagai hash SHA-256).

---

## 5. Panduan BYOK Lokal Midtrans QRIS (Sandbox / Production)

Jika Anda ingin menguji transaksi QRIS Midtrans nyata (misalnya di Midtrans Sandbox Simulator) atau mengoperasikan kios di produksi:

1. Buka **Panel Admin -> Tab 6 (Konfigurasi Admin)** -> gulir ke kartu **Pembayaran QRIS Dual-Mode**.
2. Pilih salah satu metode input:
   - **Impor Kunci API (.txt):** Klik tombol **Impor Kunci API (.txt)** lalu pilih berkas `.txt` eksternal Anda (mendukung format multi-baris `Key Name: ...` / `API Key: ...` maupun kunci mentah). Berkas `.txt` dibaca sekali di memori dan **tidak pernah disalin** ke folder proyek maupun `dist/`.
   - **Input Manual:** Ketik atau tempel Server Key (dan Client Key opsional) pada kolom input bertopeng lalu klik **Simpan Kunci Manual**.
3. Aplikasi otomatis mendeteksi mode berdasarkan awalan kunci:
   - Awalan Sandbox -> indikator berubah ke **`Midtrans Sandbox`** (`api.sandbox.midtrans.com/v2`).
   - Awalan Production -> indikator berubah ke **`Midtrans Production`** (`api.midtrans.com/v2`).
4. Kunci yang tersimpan hanya tampil tersamar di UI (`••••••••XXXX`, 4 karakter terakhir) dan disimpan secara lokal di `config/active_config.json`.
5. Untuk kembali ke mode demo portofolio kapan saja, klik **Reset ke Virtual Mock Mode**.

*(Alternatif: kredensial database cloud dan pengaturan hardware produksi juga dapat diatur melalui `.env` dengan menyalin `.env.example` menjadi `.env`, lalu menjalankan `python main.py --production`.)*

---

## 6. Keamanan *Zero-Leak* & Packaging Executable (`.exe`)

CabangKiosk menerapkan kebijakan **Zero-Leak** secara ketat:
- `config/blank_template.json` dan `.env.example` tidak pernah berisi kredensial, kunci API, nomor telepon nyata, maupun data transaksi.
- `.gitignore` memblokir `.env`, `config/active_config.json`, `data/`, `*.db`, `*.key`, `*.pem`, `*_api_key*.txt`, `*midtrans*.txt`, `*secret*.txt`, `build/`, `dist/`, dan `*.spec`.
- Skrip `scripts/build_exe.py` hanya membundel kode sumber bersih dan `config/blank_template.json`, serta menyalin `.env.example` (bukan `.env`) ke folder distribusi.

### Validasi & Build `.exe`
```powershell
# 1. Validasi rencana build tanpa membuat artefak
python scripts/build_exe.py --dry-run

# 2. Bangun executable Windows (hasil di dist/CabangKiosk/CabangKiosk.exe)
python scripts/build_exe.py

# Opsional: mode satu file tunggal
python scripts/build_exe.py --onefile
```

---

## 7. Menjalankan Pengujian Otomatis (`pytest` Terisolasi)

Seluruh pengujian otomatis terisolasi penuh di dalam `tmp_path` melalui `tests/conftest.py` dan `pytest.ini`, sehingga **tidak pernah menyentuh database aktif, tidak mengubah `config/blank_template.json`, dan tidak meninggalkan file sisa** di direktori proyek.

```powershell
# Jalankan seluruh suite regresi (Step 2-7 + UI Smoke + BYOK Dual-Mode)
python -m pytest -v

# Jalankan smoke test cepat (geometri dialog/UI, first-run, & kebersihan workspace)
python -m pytest -m smoke -v

# Atau jalankan suite unittest Step 2-7 secara langsung
python -m unittest discover -s tests -p "test_step*.py" -v
```

Ringkasan cakupan suite pengujian:
- `tests/conftest.py` — Fixture isolasi otomatis `tmp_path` untuk seluruh path DB, konfigurasi, dan arsip struk.
- `tests/test_byok_dual_mode.py` — Uji default *Virtual Mock Mode*, parser impor `.txt` BYOK, deteksi Sandbox/Production, masking 4 karakter terakhir, reset ke Mock Mode, dan alur checkout lengkap.
- `tests/test_ui_smoke.py` — Smoke test geometri matematis dialog `Login Panel Admin`, `ReceiptPreviewDialog`, 6 tab Panel Admin, 5 langkah Kios, *first-run*, dan kebersihan workspace.
- `tests/test_step2_hygiene.py` & `tests/test_step6_security_regression.py` — Audit *Zero-Leak* menyeluruh, bebas *hardcoded absolute path*, integritas `.gitignore`, batas 4 lapisan, dan pertahanan SQL Injection.
- `tests/test_step3_config_pricing.py` — Validasi `blank_template.json`, pesan validasi ramah awam, simpan/reset konfigurasi, serta seluruh skema `PricingEngine`.
- `tests/test_step4_core_hardware.py` — Validasi database offline-first (WIB), siklus order, struk thermal, persistensi `scale_multiplier`, dan modul *Virtual Mock Hardware*.
- `tests/test_step5_ui.py` — Validasi batas arsitektur `ui/`, netralitas domain, alur Admin Wizard, dan regresi tata letak.
- `tests/test_step7_release_packaging.py` — Verifikasi `main.py --check`, `scripts/build_exe.py --dry-run`, resolusi path PyInstaller, serta kelengkapan `README.md`.
