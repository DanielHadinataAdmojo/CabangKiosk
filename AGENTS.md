# AGENTS.md — Aturan Kerja Wajib Proyek CabangKiosk

File ini adalah pedoman mutlak bagi AI coding agent (Antigravity) selama membangun dan melakukan refactoring proyek **CabangKiosk**. Agen WAJIB membaca dan mematuhi seluruh aturan di bawah ini sebelum mengubah atau membuat file apa pun.

## 1. Filosofi Utama Produk (Template Kosongan & Ramah Awam)
- **Netral & Tanpa Preset Bisnis Terkunci:** CabangKiosk dibangun dari **template kosongan** (`config/blank_template.json`) yang diisi sendiri oleh pengguna (nama usaha, satuan berat/item, katalog layanan/produk, tarif, dan teks layar). DILARANG mengunci istilah, kategori, atau harga ke satu jenis bisnis tertentu (seperti laundry atau frozen food) di dalam kode.
- **Ramah Pengguna Awam ("Gaptek-Friendly"):** Semua pengaturan usaha harus bisa diubah melalui antarmuka form/wizard di Panel Admin dengan validasi yang jelas dan tombol reset ke template kosong, tanpa mengharuskan pengguna mengedit kode Python atau file JSON secara manual.

## 2. Aturan Data Eksisting & Database
- **DILARANG** menghapus, memodifikasi, atau menjalankan skrip pembersihan terhadap data transaksi, pelanggan, maupun konfigurasi runtime yang sudah tersimpan di database atau folder aktif tanpa instruksi eksplisit dari pengguna.
- Pisahkan secara tegas antara data/konfigurasi lokal saat pengembangan (`config/active_config.json`, `data/`) dan file bawaan/template repositori.

## 3. Scope Lock Per Langkah (Anti Perubahan Liar)
- Kerjakan **HANYA** bagian yang diminta pada instruksi step yang sedang aktif.
- **DILARANG** merombak, menghapus, atau menambahkan fitur di luar cakupan step aktif tanpa izin eksplisit pengguna.
- **DILARANG** menambahkan dependensi/library berat baru jika fungsi standar Python atau paket yang sudah ada di `requirements.txt` sudah mencukupi.

## 4. Keamanan & Sanitasi Data (Zero-Leak Policy)
- **DILARANG KERAS** menyalin atau menuliskan password database, API Key / Server Key payment gateway, nomor HP asli, maupun kredensial produksi dari proyek lama (`BigKlin_Kiosk_Desktop`) ke dalam kode, file konfigurasi default, maupun riwayat Git.
- Semua rahasia sistem wajib dibaca dari variabel lingkungan (`.env`) dan disertai templat aman di `.env.example`.
- **DILARANG** menggunakan *hardcoded absolute path* (seperti `C:\Users\pc\...` atau `E:\...`). Selalu gunakan path relatif berbasis root proyek (`pathlib.Path`).
- **DILARANG** menyertakan skrip *auto-seeding* atau *automated QA dummy generator* yang berjalan otomatis saat aplikasi dibuka.

## 5. Arsitektur & Batasan Tanggung Jawab Folder
- `config/` : Manajemen pembacaan/penyimpanan konfigurasi, `blank_template.json`, dan validasi input. Tidak boleh berisi logika UI.
- `core/`   : Logika bisnis murni (skema domain, mesin hitung harga fleksibel, layanan order, sinkronisasi database offline-first). Tidak boleh mengimpor modul GUI (`customtkinter` / `tkinter`).
- `hardware/`: Kontrol perangkat keras (timbangan serial + persistensi `multiplier`, printer thermal, payment gateway) beserta **Virtual Mock Mode** agar aplikasi bisa diuji tanpa perangkat fisik.
- `ui/`     : Tampilan layar sentuh pelanggan dan panel admin. Tidak boleh berisi query SQL langsung atau pemanggilan serial port langsung.

## 6. Perlindungan Fitur Inti yang Sudah Teruji
- Pertahankan mekanisme **Offline-First** (SQLite lokal tetap berjalan lancar saat koneksi database cloud offline, lalu sinkron saat online).
- Pertahankan persistensi kalibrasi timbangan (`scale_multiplier`) agar tidak ter-reset ke `1.0` saat aplikasi restart maupun setelah flash firmware, serta lindungi akses port serial dari konflik proses ganda.
- Pertahankan **Virtual Mock Mode** (simulasi timbangan, cetak struk, dan pembayaran uji coba) agar portofolio dapat dijalankan siapa saja tanpa perangkat fisik.

## 7. Format Laporan Wajib Setelah Setiap Step
Setiap kali menyelesaikan satu step, agen WAJIB melaporkan:
1. Daftar file yang dibuat atau diubah.
2. Ringkasan perubahan teknis secara singkat dan jelas.
3. Cara pengujian/verifikasi langkah tersebut sebelum pengguna memberi izin lanjut ke step berikutnya.