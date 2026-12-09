"""
CabangKiosk - Gaptek-Friendly Admin Panel & Guided Business Setup Wizard
Antarmuka pengaturan lengkap bagi pemilik usaha tanpa perlu mengedit file JSON atau kode Python:
- Identitas usaha & seluruh label teks layar sentuh (100% dinamis & netral domain).
- Satuan pengukuran (item, kg, pcs, pack, dll.), saklar timbangan digital, pajak, biaya, pembulatan.
- Manajemen katalog produk/layanan & opsi tambahan (addons) dengan validasi bahasa Indonesia jelas.
- Kalibrasi timbangan persisten (scale_multiplier) + kontrol Virtual Mock Scale & Printer.
- Riwayat transaksi, laporan omset, dan sinkronisasi database offline-first.
- Tombol Reset ke Template Kosong (blank_template.json) satu klik.

Catatan Arsitektur (AGENTS.md):
- DILARANG menulis query SQL langsung atau memanggil port serial/spooler langsung di file ini.
- Seluruh operasi data & perangkat melewati modul config/, core/, dan hardware/.
"""

from __future__ import annotations

import copy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from config.byok_manager import (
    PAYMENT_MODE_PRODUCTION,
    PAYMENT_MODE_SANDBOX,
    get_effective_payment_config,
    import_byok_from_txt_file,
    reset_byok_to_mock,
    save_byok_credentials,
)
from config.settings import settings
from config.template_manager import (
    is_business_configured,
    load_active_config,
    reset_to_blank,
    save_active_config,
    validate_template_config,
)
from core.database import DatabaseManager, db, now_wib_iso
from core.order_service import OrderService, order_service
from core.pricing_engine import format_currency, format_measurement
from core.receipt_builder import ReceiptBuilder, receipt_builder
from core.sync import SyncManager, sync_manager
from hardware.payment import PaymentGateway, payment_gateway
from hardware.printer import ThermalPrinter, printer_controller
from hardware.scale_reader import ScaleReader, scale_reader
from ui.components.dialogs import MockScaleBar, ReceiptPreviewDialog
from ui.components.theme import (
    COLORS,
    FONTS,
    ScrollableFrame,
    create_toplevel,
    make_button,
    make_card,
    make_entry,
    make_frame,
    make_label,
)


ROUNDING_OPTIONS = [
    ("none", "Tanpa Pembulatan"),
    ("round_up_100", "Bulatkan ke Atas (Kelipatan Rp 100)"),
    ("round_nearest_500", "Bulatkan Terdekat (Kelipatan Rp 500)"),
    ("round_nearest_1000", "Bulatkan Terdekat (Kelipatan Rp 1.000)"),
]
ROUNDING_LABEL_TO_CODE = {label: code for code, label in ROUNDING_OPTIONS}
ROUNDING_CODE_TO_LABEL = {code: label for code, label in ROUNDING_OPTIONS}

PRICING_TYPE_OPTIONS = [
    ("quantity", "Per Jumlah / Satuan (quantity)"),
    ("weight", "Per Berat Timbangan (weight)"),
    ("flat", "Tarif Tetap Sekali Pesan (flat)"),
    ("tiered", "Tarif Bertingkat / Grosir (tiered)"),
]
PRICING_LABEL_TO_CODE = {label: code for code, label in PRICING_TYPE_OPTIONS}
PRICING_CODE_TO_LABEL = {code: label for code, label in PRICING_TYPE_OPTIONS}


def parse_tiers_text(raw_text: str) -> List[Dict[str, Any]]:
    """
    Mengubah input teks tarif bertingkat yang ramah awam menjadi daftar dict tiers.
    Format per baris:
      - batas:flat:nominal     (contoh: 3:flat:20000 -> s.d. 3 unit tarif tetap 20.000)
      - batas:rate:nominal     (contoh: 10:rate:6000 -> s.d. 10 unit Rp 6.000/unit)
      - *:rate:nominal         (contoh: *:rate:5000  -> selebihnya Rp 5.000/unit)
    """
    tiers: List[Dict[str, Any]] = []
    for line in raw_text.strip().splitlines():
        clean = line.strip()
        if not clean:
            continue
        parts = [p.strip() for p in clean.split(":")]
        if len(parts) != 3:
            raise ValueError(
                f"Format baris bertingkat '{clean}' tidak sesuai. Gunakan format 'batas:flat:harga' atau '*:rate:harga'."
            )
        limit_str, mode_str, amount_str = parts
        up_to = None if limit_str in ("*", "null", "inf", "-") else float(limit_str)
        amount = float(amount_str)
        if mode_str.lower() == "flat":
            tiers.append({"up_to": up_to, "flat_rate": amount})
        elif mode_str.lower() == "rate":
            tiers.append({"up_to": up_to, "rate_per_unit": amount})
        else:
            raise ValueError(f"Mode tier '{mode_str}' harus 'flat' atau 'rate'.")
    return tiers


def format_tiers_text(tiers: List[Dict[str, Any]]) -> str:
    """Mengubah daftar dict tiers menjadi teks baris sederhana untuk form admin."""
    lines: List[str] = []
    for t in tiers or []:
        up_to = "*" if t.get("up_to") is None else str(t.get("up_to"))
        if t.get("flat_rate") is not None:
            lines.append(f"{up_to}:flat:{t['flat_rate']}")
        elif t.get("rate_per_unit") is not None:
            lines.append(f"{up_to}:rate:{t['rate_per_unit']}")
    return "\n".join(lines)


class AdminPanelWindow:
    """
    Jendela Panel Admin & Wizard Pengaturan CabangKiosk.
    Membaca dan menulis konfigurasi melalui config.template_manager,
    serta berinteraksi dengan core/ dan hardware/ secara terisolasi.
    """

    def __init__(
        self,
        parent: tk.Misc,
        on_config_saved: Optional[Callable[[Dict[str, Any]], None]] = None,
        db_manager: Optional[DatabaseManager] = None,
        order_svc: Optional[OrderService] = None,
        sync_mgr: Optional[SyncManager] = None,
        scale: Optional[ScaleReader] = None,
        printer: Optional[ThermalPrinter] = None,
        payment: Optional[PaymentGateway] = None,
    ):
        self.parent = parent
        self.on_config_saved = on_config_saved
        self.db = db_manager or db
        self.order_svc = order_svc or order_service
        self.sync_mgr = sync_mgr or sync_manager
        self.scale = scale or scale_reader
        self.printer = printer or printer_controller
        self.payment = payment or payment_gateway

        self.working_config: Dict[str, Any] = copy.deepcopy(load_active_config())
        self.window = create_toplevel(parent, "CabangKiosk — Panel Admin & Pengaturan", "1100x680")
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        # Variabel formulir Tab 1 (Identitas & Teks Layar)
        self.biz_vars: Dict[str, tk.StringVar] = {}
        self.label_vars: Dict[str, tk.StringVar] = {}

        # Variabel formulir Tab 2 (Satuan, Aturan Harga & Sistem)
        self.unit_vars: Dict[str, tk.Variable] = {}
        self.rule_vars: Dict[str, tk.Variable] = {}
        self.sys_vars: Dict[str, tk.Variable] = {}

        # Variabel formulir Tab 3 (Katalog & Addons)
        self.cat_vars: Dict[str, tk.Variable] = {}
        self.addon_vars: Dict[str, tk.Variable] = {}

        # Variabel formulir Tab 6 (Konfigurasi Akun Admin)
        self.admin_acc_vars: Dict[str, tk.StringVar] = {}

        # Status, Database & Hardware
        self.status_badge_var = tk.StringVar()
        self.db_status_headline_var = tk.StringVar(value="-")
        self.db_status_detail_var = tk.StringVar(value="-")
        self.scale_weight_var = tk.StringVar(value="0.00 Kg")
        self.scale_info_var = tk.StringVar(value="-")
        self.scale_mode_notice_var = tk.StringVar(value="")
        self.cal_ref_var = tk.StringVar(value="1.0")
        self.sync_info_var = tk.StringVar(value="-")

        self._scale_listener_ref = self._on_scale_update

        self._build_layout()
        self._load_config_into_forms(self.working_config)
        self._refresh_scale_info()
        self._refresh_database_panel()
        self._refresh_admin_accounts()

        # Daftarkan listener timbangan (update UI via window.after agar thread-safe)
        self.scale.add_weight_listener(self._scale_listener_ref)

    # =========================================================================
    # Tata Letak Utama Panel Admin
    # =========================================================================
    def _build_layout(self) -> None:
        # 1. Header Bar (dipack di atas)
        header = make_frame(self.window, bg=COLORS["bg_dark"], padx=18, pady=12)
        header.pack(side="top", fill="x")

        title_box = make_frame(header, bg=COLORS["bg_dark"])
        title_box.pack(side="left", fill="x", expand=True)
        make_label(
            title_box,
            "Panel Admin & Wizard Pengaturan Kios",
            "title",
            COLORS["text_inverse"],
            bg=COLORS["bg_dark"],
        ).pack(anchor="w")
        make_label(
            title_box,
            "Atur identitas usaha, satuan, katalog produk, timbangan, dan laporan tanpa mengedit kode atau JSON.",
            "small",
            "#C8D6EA",
            bg=COLORS["bg_dark"],
            wraplength=560,
        ).pack(anchor="w", pady=(2, 0))

        header_actions = make_frame(header, bg=COLORS["bg_dark"])
        header_actions.pack(side="right", padx=(10, 0))

        self.badge_lbl = tk.Label(
            header_actions,
            textvariable=self.status_badge_var,
            font=FONTS["small_bold"],
            padx=10,
            pady=6,
            relief="flat",
        )
        self.badge_lbl.pack(side="left", padx=(0, 8))

        make_button(
            header_actions,
            "Simpan Konfigurasi",
            command=self.handle_save_config,
            variant="success",
            font_key="small_bold",
            padx=12,
            pady=6,
        ).pack(side="right")

        # 2. Footer Bar Global (WAJIB dipack side="bottom" SEBELUM notebook agar tidak pernah terpotong!)
        footer = make_frame(
            self.window,
            bg=COLORS["bg_surface"],
            border_color=COLORS["border"],
            border_width=1,
            padx=16,
            pady=10,
        )
        footer.pack(side="bottom", fill="x")

        make_button(
            footer,
            "Reset ke Template Kosong",
            command=self.handle_reset_to_blank,
            variant="danger",
            padx=12,
            pady=8,
        ).pack(side="left")

        make_button(
            footer,
            "Cek Validasi",
            command=self.handle_validate_only,
            variant="secondary",
            padx=12,
            pady=8,
        ).pack(side="left", padx=(8, 0))

        make_button(
            footer,
            "Tutup Panel",
            command=self.close,
            variant="secondary",
            padx=12,
            pady=8,
        ).pack(side="right")

        make_button(
            footer,
            "Validasi & Simpan Konfigurasi",
            command=self.handle_save_config,
            variant="success",
            padx=16,
            pady=8,
        ).pack(side="right", padx=(0, 8))

        # 3. Notebook Tab Utama (6 tab ringkas, dipack terakhir mengisi ruang tengah)
        self.notebook = ttk.Notebook(self.window)
        self.notebook.pack(side="top", fill="both", expand=True, padx=12, pady=(10, 6))

        self.tab_identity = make_frame(self.notebook, bg=COLORS["bg_app"])
        self.tab_units = make_frame(self.notebook, bg=COLORS["bg_app"])
        self.tab_catalog = make_frame(self.notebook, bg=COLORS["bg_app"])
        self.tab_database = make_frame(self.notebook, bg=COLORS["bg_app"])
        self.tab_hardware = make_frame(self.notebook, bg=COLORS["bg_app"])
        self.tab_admin_cfg = make_frame(self.notebook, bg=COLORS["bg_app"])
        # Alias kompatibilitas untuk referensi lama
        self.tab_reports = self.tab_database

        self.notebook.add(self.tab_identity, text="1. Identitas & Teks")
        self.notebook.add(self.tab_units, text="2. Satuan & Tarif")
        self.notebook.add(self.tab_catalog, text="3. Katalog & Opsi")
        self.notebook.add(self.tab_database, text="4. Database & Data")
        self.notebook.add(self.tab_hardware, text="5. Timbangan & Printer")
        self.notebook.add(self.tab_admin_cfg, text="6. Konfigurasi Admin")
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._build_tab_identity()
        self._build_tab_units()
        self._build_tab_catalog()
        self._build_tab_database()
        self._build_tab_hardware()
        self._build_tab_admin_config()

    # =========================================================================
    # Tab 1: Identitas Usaha & Label Teks Layar Sentuh
    # =========================================================================
    def _build_tab_identity(self) -> None:
        scroll = ScrollableFrame(self.tab_identity, bg=COLORS["bg_app"])
        scroll.pack(fill="both", expand=True, padx=6, pady=6)
        body = scroll.inner

        # Panduan langkah 1
        tip = make_frame(
            body,
            bg=COLORS["primary_soft"],
            border_color="#B8D2FB",
            border_width=1,
            padx=14,
            pady=10,
        )
        tip.pack(fill="x", padx=8, pady=(6, 10))
        make_label(
            tip,
            "Langkah 1 dari 3 (Wizard Setup): Isi nama dan profil usaha Anda. Teks layar di bawah otomatis dipakai di layar pelanggan dan struk.",
            "small_bold",
            COLORS["primary"],
            bg=COLORS["primary_soft"],
            wraplength=980,
        ).pack(anchor="w")

        grid_wrap = make_frame(body, bg=COLORS["bg_app"])
        grid_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 24))
        grid_wrap.columnconfigure(0, weight=1, uniform="id_cols")
        grid_wrap.columnconfigure(1, weight=1, uniform="id_cols")

        # Kartu Identitas Usaha
        card_biz = make_card(grid_wrap, padx=16, pady=14)
        card_biz.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        make_label(card_biz, "Profil & Identitas Usaha", "subtitle").pack(anchor="w", pady=(0, 10))

        biz_fields = [
            ("name", "Nama Usaha (Wajib untuk Operasional)", "Contoh: Toko Serba Ada / Kios Mandiri"),
            ("tagline", "Slogan / Tagline Singkat", "Contoh: Cepat, Mudah, dan Transparan"),
            ("address", "Alamat Usaha", "Contoh: Jl. Raya Utama No. 10"),
            ("phone", "Nomor Telepon / WhatsApp", "Contoh: 0812-0000-0000"),
            ("footer_note", "Catatan Penutup di Struk", "Contoh: Terima kasih atas kunjungan Anda"),
        ]
        for key, label, hint in biz_fields:
            var = tk.StringVar()
            if key == "name":
                var.trace_add("write", lambda *_a: self._update_status_badge())
            self.biz_vars[key] = var
            make_label(card_biz, label, "small_bold").pack(anchor="w", pady=(6, 2))
            ent = make_entry(card_biz, textvariable=var, width=42)
            ent.pack(fill="x", ipady=4)
            make_label(card_biz, hint, "small", COLORS["text_secondary"]).pack(anchor="w", pady=(1, 2))

        # Kartu Kustomisasi Label Teks Layar
        card_lbl = make_card(grid_wrap, padx=16, pady=14)
        card_lbl.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        make_label(card_lbl, "Teks Antarmuka Layar Pelanggan & Struk", "subtitle").pack(anchor="w", pady=(0, 10))

        label_fields = [
            ("welcome_title", "Judul Layar Sambutan"),
            ("welcome_subtitle", "Subjudul Layar Sambutan"),
            ("item_select_prompt", "Judul Pilih Produk / Layanan"),
            ("measurement_prompt", "Judul Langkah Jumlah / Berat"),
            ("confirmation_prompt", "Judul Langkah Konfirmasi"),
            ("payment_prompt", "Instruksi Layar Pembayaran"),
            ("success_title", "Judul Pembayaran Berhasil"),
            ("receipt_header", "Judul Bagian Atas Struk"),
            ("receipt_footer", "Catatan Bawah Struk"),
        ]
        for key, caption in label_fields:
            var = tk.StringVar()
            self.label_vars[key] = var
            make_label(card_lbl, caption, "small_bold").pack(anchor="w", pady=(5, 2))
            make_entry(card_lbl, textvariable=var, width=42).pack(fill="x", ipady=3, pady=(0, 2))

        # Spacer bawah agar field terakhir ('Catatan Bawah Struk') selalu nyaman saat discroll
        make_frame(card_lbl, bg=COLORS["bg_surface"], pady=6).pack(fill="x")

    # =========================================================================
    # Tab 2: Satuan Pengukuran, Aturan Harga & Pengaturan Sistem
    # =========================================================================
    def _build_tab_units(self) -> None:
        scroll = ScrollableFrame(self.tab_units, bg=COLORS["bg_app"])
        scroll.pack(fill="both", expand=True, padx=6, pady=6)
        body = scroll.inner

        tip = make_frame(
            body,
            bg=COLORS["primary_soft"],
            border_color="#B8D2FB",
            border_width=1,
            padx=14,
            pady=10,
        )
        tip.pack(fill="x", padx=8, pady=(6, 10))
        make_label(
            tip,
            "Langkah 2 dari 3 (Wizard Setup): Tentukan satuan usaha Anda (misal: item, pcs, pack, porsi, kg, liter) dan apakah transaksi memerlukan timbangan digital.",
            "small_bold",
            COLORS["primary"],
            bg=COLORS["primary_soft"],
            wraplength=980,
        ).pack(anchor="w")

        grid_wrap = make_frame(body, bg=COLORS["bg_app"])
        grid_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 24))
        grid_wrap.columnconfigure(0, weight=1, uniform="id_cols")
        grid_wrap.columnconfigure(1, weight=1, uniform="id_cols")

        # Kartu Satuan Pengukuran
        card_unit = make_card(grid_wrap, padx=16, pady=14)
        card_unit.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        make_label(card_unit, "Pengaturan Satuan & Timbangan", "subtitle").pack(anchor="w", pady=(0, 10))

        self.unit_vars["primary_unit"] = tk.StringVar()
        self.unit_vars["unit_label"] = tk.StringVar()
        self.unit_vars["requires_scale"] = tk.BooleanVar()
        self.unit_vars["min_measurement"] = tk.StringVar()
        self.unit_vars["step_measurement"] = tk.StringVar()
        self.unit_vars["precision"] = tk.StringVar()

        unit_inputs = [
            ("primary_unit", "Kode Satuan Utama", "Contoh: item, pcs, pack, kg, gram, porsi"),
            ("unit_label", "Label Satuan yang Ditampilkan", "Contoh: Item, Pcs, Pack, Kg, Porsi"),
            ("min_measurement", "Nilai Pengukuran Minimum (> 0)", "Contoh: 1 atau 0.5"),
            ("step_measurement", "Kelipatan Tombol +/- (> 0)", "Contoh: 1 atau 0.1"),
            ("precision", "Jumlah Angka Desimal (0, 1, atau 2)", "0 untuk bilangan bulat (Item/Pcs), 2 untuk Kg"),
        ]
        for key, label, hint in unit_inputs:
            make_label(card_unit, label, "small_bold").pack(anchor="w", pady=(6, 2))
            make_entry(card_unit, textvariable=self.unit_vars[key], width=36).pack(fill="x", ipady=4)
            make_label(card_unit, hint, "small", COLORS["text_secondary"]).pack(anchor="w")

        tk.Checkbutton(
            card_unit,
            text="Gunakan Timbangan Digital / IoT pada Layar Pelanggan",
            variable=self.unit_vars["requires_scale"],
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["bg_surface"],
            font=FONTS["body_bold"],
        ).pack(anchor="w", pady=(12, 4))

        # Kartu Aturan Harga & Sistem
        card_right = make_frame(grid_wrap, bg=COLORS["bg_app"])
        card_right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        card_rules = make_card(card_right, padx=16, pady=14)
        card_rules.pack(fill="x", pady=(0, 12))
        make_label(card_rules, "Aturan Tarif, Pajak & Pembulatan", "subtitle").pack(anchor="w", pady=(0, 10))

        self.rule_vars["tax_percentage"] = tk.StringVar()
        self.rule_vars["service_fee"] = tk.StringVar()
        self.rule_vars["min_transaction_amount"] = tk.StringVar()
        self.rule_vars["rounding_method"] = tk.StringVar()

        for key, label in [
            ("tax_percentage", "Persentase Pajak (%, 0 - 100)"),
            ("service_fee", "Biaya Layanan Tetap per Transaksi (Rp)"),
            ("min_transaction_amount", "Nominal Minimum Transaksi (Rp, 0 = tanpa batas)"),
        ]:
            make_label(card_rules, label, "small_bold").pack(anchor="w", pady=(5, 2))
            make_entry(card_rules, textvariable=self.rule_vars[key], width=32).pack(fill="x", ipady=4)

        make_label(card_rules, "Metode Pembulatan Total Akhir", "small_bold").pack(anchor="w", pady=(8, 2))
        ttk.Combobox(
            card_rules,
            textvariable=self.rule_vars["rounding_method"],
            values=[label for _, label in ROUNDING_OPTIONS],
            state="readonly",
            font=FONTS["body"],
        ).pack(fill="x", ipady=3)

        card_sys = make_card(card_right, padx=16, pady=14)
        card_sys.pack(fill="x")
        make_label(card_sys, "Pengaturan Perilaku Kios & Mode Simulasi", "subtitle").pack(anchor="w", pady=(0, 8))

        self.sys_vars["kiosk_idle_timeout_seconds"] = tk.StringVar()
        self.sys_vars["auto_print_receipt"] = tk.BooleanVar()
        self.sys_vars["enable_mock_hardware"] = tk.BooleanVar()

        make_label(card_sys, "Waktu Reset Otomatis Layar Diam (detik)", "small_bold").pack(anchor="w", pady=(4, 2))
        make_entry(card_sys, textvariable=self.sys_vars["kiosk_idle_timeout_seconds"], width=20).pack(
            fill="x", ipady=4
        )

        tk.Checkbutton(
            card_sys,
            text="Cetak Struk Otomatis Setelah Pembayaran Lunas",
            variable=self.sys_vars["auto_print_receipt"],
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["bg_surface"],
            font=FONTS["body"],
        ).pack(anchor="w", pady=(10, 4))

        tk.Checkbutton(
            card_sys,
            text="Tampilkan Panel Kontrol Simulasi / Virtual Mock di Layar Kios",
            variable=self.sys_vars["enable_mock_hardware"],
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["bg_surface"],
            font=FONTS["body"],
        ).pack(anchor="w", pady=(4, 2))

    # =========================================================================
    # Tab 3: Katalog Produk / Layanan & Opsi Tambahan (Addons)
    # =========================================================================
    def _build_tab_catalog(self) -> None:
        # Bungkus Tab 3 di ScrollableFrame agar form nyaman digulir dan dropdown tidak pernah menutupi footer
        scroll = ScrollableFrame(self.tab_catalog, bg=COLORS["bg_app"])
        scroll.pack(fill="both", expand=True, padx=6, pady=6)
        body = scroll.inner

        tip = make_frame(
            body,
            bg=COLORS["primary_soft"],
            border_color="#B8D2FB",
            border_width=1,
            padx=14,
            pady=8,
        )
        tip.pack(fill="x", padx=8, pady=(6, 8))
        make_label(
            tip,
            "Langkah 3 dari 3 (Wizard Setup): Tambahkan minimal 1 produk/layanan aktif ke katalog, lalu klik 'Validasi & Simpan Konfigurasi' di bawah.",
            "small_bold",
            COLORS["primary"],
            bg=COLORS["primary_soft"],
            wraplength=960,
        ).pack(anchor="w")

        split = make_frame(body, bg=COLORS["bg_app"])
        split.pack(fill="both", expand=True, padx=8, pady=(0, 24))
        split.columnconfigure(0, weight=3)
        split.columnconfigure(1, weight=2)
        split.rowconfigure(0, weight=1)

        # ---- KIRI: Katalog Produk/Layanan ----
        left_card = make_card(split, padx=14, pady=12)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        make_label(left_card, "Daftar Katalog Produk / Layanan", "subtitle").pack(anchor="w", pady=(0, 6))

        cat_cols = ("id", "name", "type", "price", "min_order", "status")
        cat_tree_wrap = make_frame(left_card, bg=COLORS["bg_surface"])
        cat_tree_wrap.pack(fill="x", pady=(0, 8))
        self.cat_tree = ttk.Treeview(cat_tree_wrap, columns=cat_cols, show="headings", height=4)
        cat_sb = ttk.Scrollbar(cat_tree_wrap, orient="vertical", command=self.cat_tree.yview)
        self.cat_tree.configure(yscrollcommand=cat_sb.set)
        for col, heading, w in [
            ("id", "Kode ID", 80),
            ("name", "Nama Produk / Layanan", 165),
            ("type", "Tipe", 68),
            ("price", "Tarif", 90),
            ("min_order", "Min Order", 80),
            ("status", "Status", 62),
        ]:
            self.cat_tree.heading(col, text=heading)
            self.cat_tree.column(col, width=w, anchor="w")
        self.cat_tree.pack(side="left", fill="x", expand=True)
        cat_sb.pack(side="right", fill="y")
        self.cat_tree.bind("<<TreeviewSelect>>", self._on_select_catalog_item)

        # Form editor katalog (posisikan Tipe Perhitungan Harga di baris atas agar dropdown terbuka di dalam area kartu)
        form_cat = make_frame(left_card, bg=COLORS["bg_surface"])
        form_cat.pack(fill="both", expand=True)
        form_cat.columnconfigure(0, weight=1)
        form_cat.columnconfigure(1, weight=1)

        self.cat_vars["id"] = tk.StringVar()
        self.cat_vars["name"] = tk.StringVar()
        self.cat_vars["pricing_type"] = tk.StringVar(value=PRICING_CODE_TO_LABEL["quantity"])
        self.cat_vars["price_per_unit"] = tk.StringVar(value="0")
        self.cat_vars["min_order_price"] = tk.StringVar(value="0")
        self.cat_vars["min_measurement"] = tk.StringVar(value="0")
        self.cat_vars["is_active"] = tk.BooleanVar(value=True)

        make_label(form_cat, "Kode / ID Unik", "small_bold").grid(row=0, column=0, sticky="w", padx=(0, 6))
        make_label(form_cat, "Nama Produk / Layanan", "small_bold").grid(row=0, column=1, sticky="w", padx=(6, 0))
        make_entry(form_cat, textvariable=self.cat_vars["id"], width=20).grid(
            row=1, column=0, sticky="ew", padx=(0, 6), pady=(2, 6), ipady=3
        )
        make_entry(form_cat, textvariable=self.cat_vars["name"], width=24).grid(
            row=1, column=1, sticky="ew", padx=(6, 0), pady=(2, 6), ipady=3
        )

        make_label(form_cat, "Tipe Perhitungan Harga", "small_bold").grid(row=2, column=0, sticky="w", padx=(0, 6))
        make_label(form_cat, "Harga per Satuan (Rp)", "small_bold").grid(row=2, column=1, sticky="w", padx=(6, 0))
        self.cat_pricing_cb = ttk.Combobox(
            form_cat,
            textvariable=self.cat_vars["pricing_type"],
            values=[lbl for _, lbl in PRICING_TYPE_OPTIONS],
            state="readonly",
            height=4,
            font=FONTS["small"],
        )
        self.cat_pricing_cb.grid(row=3, column=0, sticky="ew", padx=(0, 6), pady=(2, 6), ipady=2)
        make_entry(form_cat, textvariable=self.cat_vars["price_per_unit"], width=20).grid(
            row=3, column=1, sticky="ew", padx=(6, 0), pady=(2, 6), ipady=3
        )

        make_label(form_cat, "Tarif Minimum Order (Rp)", "small_bold").grid(row=4, column=0, sticky="w", padx=(0, 6))
        make_label(form_cat, "Pengukuran Minimum", "small_bold").grid(row=4, column=1, sticky="w", padx=(6, 0))
        make_entry(form_cat, textvariable=self.cat_vars["min_order_price"], width=20).grid(
            row=5, column=0, sticky="ew", padx=(0, 6), pady=(2, 6), ipady=3
        )
        make_entry(form_cat, textvariable=self.cat_vars["min_measurement"], width=20).grid(
            row=5, column=1, sticky="ew", padx=(6, 0), pady=(2, 6), ipady=3
        )

        make_label(
            form_cat,
            "Aturan Bertingkat (khusus tipe 'tiered', opsional: 1 baris/tingkat, misal 3:flat:20000 lalu *:rate:6000)",
            "small",
            COLORS["text_secondary"],
            wraplength=500,
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 2))
        self.cat_tiers_text = tk.Text(
            form_cat,
            height=2,
            font=FONTS["mono_sm"],
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            relief="solid",
            bd=1,
        )
        self.cat_tiers_text.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        tk.Checkbutton(
            form_cat,
            text="Produk / Layanan Aktif Ditampilkan di Kios",
            variable=self.cat_vars["is_active"],
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["bg_surface"],
            font=FONTS["small_bold"],
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(0, 6))

        cat_btns = make_frame(form_cat, bg=COLORS["bg_surface"])
        cat_btns.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(2, 4))
        make_button(
            cat_btns, "Tambah / Perbarui Item", command=self.add_or_update_catalog_item, variant="primary", pady=6
        ).pack(side="left")
        make_button(
            cat_btns, "Hapus Terpilih", command=self.delete_selected_catalog_item, variant="danger", pady=6
        ).pack(side="left", padx=6)
        make_button(
            cat_btns, "Bersihkan", command=self._clear_catalog_form, variant="secondary", pady=6
        ).pack(side="right")

        # ---- KANAN: Opsi Tambahan / Addons ----
        right_card = make_card(split, padx=14, pady=12)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        make_label(right_card, "Opsi Tambahan / Varian (Opsional)", "subtitle").pack(anchor="w", pady=(0, 6))

        addon_cols = ("id", "name", "price", "type", "status")
        addon_tree_wrap = make_frame(right_card, bg=COLORS["bg_surface"])
        addon_tree_wrap.pack(fill="x", pady=(0, 8))
        self.addon_tree = ttk.Treeview(addon_tree_wrap, columns=addon_cols, show="headings", height=4)
        addon_sb = ttk.Scrollbar(addon_tree_wrap, orient="vertical", command=self.addon_tree.yview)
        self.addon_tree.configure(yscrollcommand=addon_sb.set)
        for col, heading, w in [
            ("id", "ID", 64),
            ("name", "Nama Opsi", 120),
            ("price", "Biaya", 76),
            ("type", "Tipe", 58),
            ("status", "Status", 54),
        ]:
            self.addon_tree.heading(col, text=heading)
            self.addon_tree.column(col, width=w, anchor="w")
        self.addon_tree.pack(side="left", fill="x", expand=True)
        addon_sb.pack(side="right", fill="y")
        self.addon_tree.bind("<<TreeviewSelect>>", self._on_select_addon_item)

        self.addon_vars["id"] = tk.StringVar()
        self.addon_vars["name"] = tk.StringVar()
        self.addon_vars["extra_price"] = tk.StringVar(value="0")
        self.addon_vars["price_type"] = tk.StringVar(value="flat")
        self.addon_vars["is_active"] = tk.BooleanVar(value=True)

        make_label(right_card, "Kode / ID Opsi", "small_bold").pack(anchor="w")
        make_entry(right_card, textvariable=self.addon_vars["id"], width=28).pack(fill="x", pady=(2, 6), ipady=3)

        make_label(right_card, "Nama Opsi Tambahan", "small_bold").pack(anchor="w")
        make_entry(right_card, textvariable=self.addon_vars["name"], width=28).pack(fill="x", pady=(2, 6), ipady=3)

        make_label(right_card, "Biaya Tambahan (Rp)", "small_bold").pack(anchor="w")
        make_entry(right_card, textvariable=self.addon_vars["extra_price"], width=28).pack(
            fill="x", pady=(2, 6), ipady=3
        )

        make_label(right_card, "Cara Hitung Biaya Tambahan", "small_bold").pack(anchor="w")
        ttk.Combobox(
            right_card,
            textvariable=self.addon_vars["price_type"],
            values=["flat", "per_unit"],
            state="readonly",
            height=2,
            font=FONTS["small"],
        ).pack(fill="x", pady=(2, 6), ipady=2)

        tk.Checkbutton(
            right_card,
            text="Opsi Aktif",
            variable=self.addon_vars["is_active"],
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["bg_surface"],
            font=FONTS["small_bold"],
        ).pack(anchor="w", pady=(2, 8))

        addon_btns = make_frame(right_card, bg=COLORS["bg_surface"])
        addon_btns.pack(fill="x", pady=(2, 4))
        make_button(
            addon_btns, "Simpan Opsi", command=self.add_or_update_addon_item, variant="primary", pady=6
        ).pack(side="left")
        make_button(
            addon_btns, "Hapus", command=self.delete_selected_addon_item, variant="danger", pady=6
        ).pack(side="left", padx=6)

    # =========================================================================
    # Tab 4: Kalibrasi Timbangan Persisten & Virtual Mock Hardware
    # =========================================================================
    def _build_tab_hardware(self) -> None:
        scroll = ScrollableFrame(self.tab_hardware, bg=COLORS["bg_app"])
        scroll.pack(fill="both", expand=True, padx=6, pady=6)
        body = scroll.inner

        grid_wrap = make_frame(body, bg=COLORS["bg_app"])
        grid_wrap.pack(fill="both", expand=True, padx=8, pady=8)
        grid_wrap.columnconfigure(0, weight=1, uniform="hw_cols")
        grid_wrap.columnconfigure(1, weight=1, uniform="hw_cols")

        # Kartu Timbangan & Kalibrasi Persisten
        card_scale = make_card(grid_wrap, padx=16, pady=14)
        card_scale.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        make_label(card_scale, "Timbangan Digital & Kalibrasi Persisten", "subtitle").pack(anchor="w")
        make_label(
            card_scale,
            "Nilai faktor kalibrasi (scale_multiplier) tersimpan permanen di database & file cadangan agar tidak kembali ke 1.0 saat restart.",
            "small",
            COLORS["text_secondary"],
            wraplength=430,
        ).pack(anchor="w", pady=(2, 8))

        # Banner info dinamis saat mode timbangan nonaktif di Tab 2
        self.scale_notice_banner = make_frame(
            card_scale,
            bg=COLORS["warning_soft"],
            border_color="#E8C96D",
            border_width=1,
            padx=10,
            pady=6,
        )
        make_label(
            self.scale_notice_banner,
            "",
            "small",
            COLORS["mock_banner_fg"],
            bg=COLORS["warning_soft"],
            wraplength=420,
            justify="left",
            textvariable=self.scale_mode_notice_var,
        ).pack(anchor="w", fill="x")

        readout = make_frame(
            card_scale,
            bg=COLORS["bg_dark"],
            border_color=COLORS["border_ink"],
            border_width=2,
            padx=14,
            pady=12,
        )
        readout.pack(fill="x", pady=(6, 10))
        make_label(
            readout,
            "",
            "weight_lg",
            COLORS["amber_figure"],
            bg=COLORS["bg_dark"],
            anchor="center",
            textvariable=self.scale_weight_var,
        ).pack(fill="x")
        make_label(
            readout,
            "",
            "small",
            "#C8D6EA",
            bg=COLORS["bg_dark"],
            anchor="center",
            justify="center",
            wraplength=420,
            textvariable=self.scale_info_var,
        ).pack(fill="x", pady=(4, 0))

        tare_row = make_frame(card_scale, bg=COLORS["bg_surface"])
        tare_row.pack(fill="x", pady=(0, 10))
        make_button(tare_row, "Tara (Nolkan Timbangan)", command=self._handle_tare, variant="warning", pady=7).pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        make_button(tare_row, "Reset Tara", command=self._handle_reset_tare, variant="secondary", pady=7).pack(
            side="right", fill="x", expand=True, padx=(4, 0)
        )

        # Wizard Kalibrasi 2-Titik
        cal_box = make_frame(
            card_scale,
            bg=COLORS["bg_app"],
            border_color=COLORS["border"],
            border_width=1,
            padx=12,
            pady=10,
        )
        cal_box.pack(fill="x", pady=(0, 10))
        make_label(cal_box, "Wizard Kalibrasi 2-Titik (Benda Referensi)", "small_bold", bg=COLORS["bg_app"]).pack(
            anchor="w"
        )
        make_label(
            cal_box,
            "Letakkan benda dengan berat pasti di atas timbangan, ketik berat aslinya (Kg), lalu klik Kalibrasi.",
            "small",
            COLORS["text_secondary"],
            bg=COLORS["bg_app"],
            wraplength=410,
        ).pack(anchor="w", pady=(2, 6))

        cal_row = make_frame(cal_box, bg=COLORS["bg_app"])
        cal_row.pack(fill="x")
        make_label(cal_row, "Berat Referensi (Kg):", "small_bold", bg=COLORS["bg_app"]).pack(side="left")
        make_entry(cal_row, textvariable=self.cal_ref_var, width=10).pack(side="left", padx=8, ipady=3)
        make_button(
            cal_row,
            "Kalibrasi & Simpan Permanen",
            command=self._handle_calibrate,
            variant="primary",
            font_key="small_bold",
            pady=6,
        ).pack(side="right")

        # Virtual Mock Scale Bar (selalu gunakan satuan berat sensor timbangan, bukan 'Item')
        scale_unit, scale_prec = self._get_scale_display_unit()
        self.admin_mock_scale_bar = MockScaleBar(
            card_scale,
            reader=self.scale,
            unit_label=scale_unit,
            precision=scale_prec,
            on_weight_changed=lambda _w: self._refresh_scale_info(),
        )
        self.admin_mock_scale_bar.pack(fill="x", pady=(4, 0))

        # Kartu Printer Thermal & Virtual Mock Spooler
        card_printer = make_card(grid_wrap, padx=16, pady=14)
        card_printer.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        make_label(card_printer, "Printer Thermal & Virtual Mock Spooler", "subtitle").pack(anchor="w")
        make_label(
            card_printer,
            "Uji tata letak struk sesuai konfigurasi usaha yang sudah disimpan tanpa perlu kertas fisik (arsip digital tersimpan otomatis di data/receipts/).",
            "small",
            COLORS["text_secondary"],
            wraplength=430,
        ).pack(anchor="w", pady=(2, 10))

        self.printer_status_var = tk.StringVar()
        make_label(
            card_printer,
            "",
            "body_bold",
            COLORS["primary"],
            wraplength=420,
            justify="left",
            textvariable=self.printer_status_var,
        ).pack(anchor="w", fill="x", pady=(0, 8))

        self.printer_list_box = tk.Listbox(
            card_printer,
            height=6,
            font=FONTS["body"],
            bg=COLORS["bg_app"],
            fg=COLORS["text_primary"],
            relief="solid",
            bd=1,
        )
        self.printer_list_box.pack(fill="x", pady=(0, 10))
        self._refresh_printer_info()

        p_btns = make_frame(card_printer, bg=COLORS["bg_surface"])
        p_btns.pack(fill="x", pady=(0, 10))
        make_button(
            p_btns,
            "Uji Cetak Struk Simulasi",
            command=self._handle_test_print,
            variant="success",
            pady=8,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        make_button(
            p_btns,
            "Lihat Struk Terakhir",
            command=self._handle_view_last_receipt,
            variant="secondary",
            pady=8,
        ).pack(side="right", fill="x", expand=True, padx=(4, 0))

        make_button(
            card_printer,
            "Muat Ulang Daftar Printer Sistem",
            command=self._refresh_printer_info,
            variant="ghost",
            pady=6,
        ).pack(fill="x")

    # =========================================================================
    # Tab 4: Panel Cek Database (Status DB, Data Pelanggan, Transaksi & Omset)
    # =========================================================================
    def _build_tab_database(self) -> None:
        container = make_frame(self.tab_database, bg=COLORS["bg_app"], padx=10, pady=8)
        container.pack(fill="both", expand=True)

        # 1. Banner Status Database & Konfigurasi Aktif (jelas & informatif)
        self.db_status_card = make_frame(
            container,
            bg=COLORS["bg_dark"],
            border_color=COLORS["border_ink"],
            border_width=2,
            padx=14,
            pady=10,
        )
        self.db_status_card.pack(fill="x", pady=(0, 8))

        db_left = make_frame(self.db_status_card, bg=COLORS["bg_dark"])
        db_left.pack(side="left", fill="x", expand=True)
        make_label(
            db_left,
            "",
            "subtitle",
            COLORS["amber_figure"],
            bg=COLORS["bg_dark"],
            textvariable=self.db_status_headline_var,
        ).pack(anchor="w")
        make_label(
            db_left,
            "",
            "small",
            "#D7DEEC",
            bg=COLORS["bg_dark"],
            wraplength=760,
            justify="left",
            textvariable=self.db_status_detail_var,
        ).pack(anchor="w", pady=(2, 0))

        db_right = make_frame(self.db_status_card, bg=COLORS["bg_dark"])
        db_right.pack(side="right", padx=(10, 0))
        make_button(
            db_right,
            "Cek Ulang Database",
            command=self._refresh_database_panel,
            variant="secondary",
            font_key="small_bold",
            padx=12,
            pady=6,
        ).pack(side="left", padx=(0, 6))
        make_button(
            db_right,
            "Sinkronkan Cloud",
            command=self._handle_sync_now,
            variant="primary",
            font_key="small_bold",
            padx=12,
            pady=6,
        ).pack(side="right")

        # 2. Sub-Notebook khusus Data Pelanggan & Transaksi/Omset
        self.db_sub_notebook = ttk.Notebook(container)
        self.db_sub_notebook.pack(fill="both", expand=True)

        sub_customers = make_frame(self.db_sub_notebook, bg=COLORS["bg_app"], padx=6, pady=6)
        sub_transactions = make_frame(self.db_sub_notebook, bg=COLORS["bg_app"], padx=6, pady=6)
        self.db_sub_notebook.add(sub_customers, text="Data Pelanggan")
        self.db_sub_notebook.add(sub_transactions, text="Riwayat Transaksi & Laporan Omset")

        # ---- Sub-Tab A: Data Pelanggan ----
        card_cust = make_card(sub_customers, padx=14, pady=10, emphasized=True)
        card_cust.pack(fill="both", expand=True)

        cust_hdr = make_frame(card_cust, bg=COLORS["bg_surface"])
        cust_hdr.pack(fill="x", pady=(0, 8))
        make_label(cust_hdr, "Daftar Pelanggan Terdaftar di Database Lokal", "subtitle").pack(side="left")

        self.cust_search_var = tk.StringVar(value="")
        make_button(
            cust_hdr,
            "Cari / Muat Ulang",
            command=self._refresh_customers_table,
            variant="secondary",
            font_key="small_bold",
            padx=10,
            pady=4,
        ).pack(side="right")
        ent_cust_search = make_entry(cust_hdr, textvariable=self.cust_search_var, width=24)
        ent_cust_search.pack(side="right", padx=(0, 6), ipady=2)
        ent_cust_search.bind("<Return>", lambda _e: self._refresh_customers_table())
        make_label(cust_hdr, "Cari nama / nomor HP:", "small", COLORS["text_secondary"]).pack(side="right", padx=(0, 6))

        self.cust_empty_hint_var = tk.StringVar(value="")
        make_label(
            card_cust,
            "",
            "small",
            COLORS["text_muted"],
            textvariable=self.cust_empty_hint_var,
        ).pack(side="bottom", anchor="w", pady=(6, 0))

        cust_cols = ("id", "name", "phone", "orders", "spent", "created_at")
        cust_wrap = make_frame(card_cust, bg=COLORS["bg_surface"])
        cust_wrap.pack(side="top", fill="both", expand=True)
        self.cust_tree = ttk.Treeview(cust_wrap, columns=cust_cols, show="headings", height=10)
        cust_sb = ttk.Scrollbar(cust_wrap, orient="vertical", command=self.cust_tree.yview)
        self.cust_tree.configure(yscrollcommand=cust_sb.set)
        for col, title, w in [
            ("id", "ID", 50),
            ("name", "Nama Pelanggan", 190),
            ("phone", "Nomor HP / Kontak", 145),
            ("orders", "Total Order", 90),
            ("spent", "Total Belanja (Lunas)", 145),
            ("created_at", "Terdaftar Pada", 150),
        ]:
            self.cust_tree.heading(col, text=title)
            self.cust_tree.column(col, width=w, anchor="w")
        self.cust_tree.pack(side="left", fill="both", expand=True)
        cust_sb.pack(side="right", fill="y")

        # ---- Sub-Tab B: Riwayat Transaksi, Laporan Omset & Status Sync ----
        sync_strip = make_frame(
            sub_transactions,
            bg=COLORS["bg_surface"],
            border_color=COLORS["border"],
            border_width=1,
            padx=12,
            pady=6,
        )
        sync_strip.pack(fill="x", pady=(0, 6))
        make_label(
            sync_strip,
            "",
            "small",
            COLORS["text_secondary"],
            wraplength=920,
            justify="left",
            textvariable=self.sync_info_var,
        ).pack(anchor="w")

        mid = make_frame(sub_transactions, bg=COLORS["bg_app"])
        mid.pack(fill="both", expand=True)
        mid.columnconfigure(0, weight=3)
        mid.columnconfigure(1, weight=2)
        mid.rowconfigure(0, weight=1)

        # Kartu Riwayat Transaksi
        card_tx = make_card(mid, padx=14, pady=10)
        card_tx.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        tx_hdr = make_frame(card_tx, bg=COLORS["bg_surface"])
        tx_hdr.pack(fill="x", pady=(0, 6))
        make_label(tx_hdr, "Riwayat Transaksi Lokal", "subtitle").pack(side="left")

        self.tx_filter_var = tk.StringVar(value="ALL")
        self.tx_search_var = tk.StringVar(value="")

        make_button(
            tx_hdr, "Muat Ulang", command=self._refresh_transactions_and_reports, variant="secondary", font_key="small_bold", padx=10, pady=4
        ).pack(side="right")
        ttk.Combobox(
            tx_hdr,
            textvariable=self.tx_filter_var,
            values=["ALL", "SETTLEMENT", "PENDING", "CANCELLED"],
            state="readonly",
            width=12,
        ).pack(side="right", padx=6)
        make_entry(tx_hdr, textvariable=self.tx_search_var, width=16).pack(side="right", ipady=2)

        # Pack tombol aksi transaksi (side="bottom") SEBELUM tx_tree agar selalu terlihat
        tx_actions = make_frame(card_tx, bg=COLORS["bg_surface"])
        tx_actions.pack(side="bottom", fill="x", pady=(8, 0))
        make_button(
            tx_actions, "Lihat / Cetak Struk", command=self._handle_preview_selected_tx, variant="primary", font_key="small_bold", pady=6
        ).pack(side="left")
        make_button(
            tx_actions, "Batalkan Order Pending", command=self._handle_cancel_selected_tx, variant="danger", font_key="small_bold", pady=6
        ).pack(side="left", padx=8)

        tx_cols = ("order_no", "customer", "item", "total", "status")
        self.tx_tree = ttk.Treeview(card_tx, columns=tx_cols, show="headings", height=8)
        for col, title, w in [
            ("order_no", "No Order", 135),
            ("customer", "Pelanggan", 115),
            ("item", "Produk / Layanan", 125),
            ("total", "Total", 90),
            ("status", "Status", 90),
        ]:
            self.tx_tree.heading(col, text=title)
            self.tx_tree.column(col, width=w, anchor="w")
        self.tx_tree.pack(side="top", fill="both", expand=True)

        # Kartu Rekap Laporan Omset
        card_rep = make_card(mid, padx=14, pady=10)
        card_rep.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        rep_hdr = make_frame(card_rep, bg=COLORS["bg_surface"])
        rep_hdr.pack(fill="x", pady=(0, 6))
        make_label(rep_hdr, "Laporan Omset (Lunas)", "subtitle").pack(side="left")

        self.report_period_var = tk.StringVar(value="daily")
        period_cb = ttk.Combobox(
            rep_hdr,
            textvariable=self.report_period_var,
            values=["daily", "monthly", "yearly"],
            state="readonly",
            width=10,
        )
        period_cb.pack(side="right")
        period_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_transactions_and_reports())

        rep_cols = ("period", "orders", "measurement", "revenue")
        self.rep_tree = ttk.Treeview(card_rep, columns=rep_cols, show="headings", height=10)
        for col, title, w in [
            ("period", "Periode", 95),
            ("orders", "Order", 55),
            ("measurement", "Total Unit", 75),
            ("revenue", "Omset", 105),
        ]:
            self.rep_tree.heading(col, text=title)
            self.rep_tree.column(col, width=w, anchor="w")
        self.rep_tree.pack(fill="both", expand=True)

    # =========================================================================
    # Tab 6: Konfigurasi Admin (Akun Administrator, Printer & Perangkat)
    # =========================================================================
    def _build_tab_admin_config(self) -> None:
        scroll = ScrollableFrame(self.tab_admin_cfg, bg=COLORS["bg_app"])
        scroll.pack(fill="both", expand=True, padx=6, pady=6)
        body = scroll.inner

        tip = make_frame(
            body,
            bg=COLORS["primary_soft"],
            border_color=COLORS["primary"],
            border_width=1,
            padx=14,
            pady=8,
        )
        tip.pack(fill="x", padx=8, pady=(6, 8))
        make_label(
            tip,
            "Kelola akun login administrator serta konfigurasi koneksi printer thermal, port timbangan serial, dan perilaku operasional kios.",
            "small_bold",
            COLORS["primary"],
            bg=COLORS["primary_soft"],
            wraplength=960,
        ).pack(anchor="w")

        grid_wrap = make_frame(body, bg=COLORS["bg_app"])
        grid_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 24))
        grid_wrap.columnconfigure(0, weight=1, uniform="adm_cols")
        grid_wrap.columnconfigure(1, weight=1, uniform="adm_cols")

        # ---- KIRI: Manajemen Akun Administrator ----
        card_acc = make_card(grid_wrap, padx=16, pady=14, emphasized=True)
        card_acc.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        make_label(card_acc, "Akun Administrator", "subtitle").pack(anchor="w", pady=(0, 6))
        make_label(
            card_acc,
            "Daftar akun aktif tersimpan aman (password di-hash SHA-256). Disarankan segera mengganti password awal sebelum operasional.",
            "small",
            COLORS["text_secondary"],
            wraplength=430,
        ).pack(anchor="w", pady=(0, 8))

        adm_cols = ("id", "username", "full_name", "role")
        self.admin_tree = ttk.Treeview(card_acc, columns=adm_cols, show="headings", height=3)
        for col, title, w in [
            ("id", "ID", 42),
            ("username", "Username", 110),
            ("full_name", "Nama Lengkap", 160),
            ("role", "Peran", 70),
        ]:
            self.admin_tree.heading(col, text=title)
            self.admin_tree.column(col, width=w, anchor="w")
        self.admin_tree.pack(fill="x", pady=(0, 10))

        self.admin_acc_vars["current_username"] = tk.StringVar(value="")
        self.admin_acc_vars["current_password"] = tk.StringVar(value="")
        self.admin_acc_vars["new_username"] = tk.StringVar(value="")
        self.admin_acc_vars["new_full_name"] = tk.StringVar(value="")
        self.admin_acc_vars["new_password"] = tk.StringVar(value="")
        self.admin_acc_vars["confirm_password"] = tk.StringVar(value="")

        acc_fields = [
            ("current_username", "Username Saat Ini (Wajib)", ""),
            ("current_password", "Password Saat Ini (Wajib Verifikasi)", "*"),
            ("new_username", "Username Baru (Kosongkan jika tetap)", ""),
            ("new_full_name", "Nama Lengkap Admin", ""),
            ("new_password", "Password Baru (Min. 6 karakter, kosongkan jika tetap)", "*"),
            ("confirm_password", "Ulangi Password Baru", "*"),
        ]
        for key, lbl, show_ch in acc_fields:
            make_label(card_acc, lbl, "small_bold").pack(anchor="w", pady=(4, 1))
            make_entry(card_acc, textvariable=self.admin_acc_vars[key], width=36, show=show_ch).pack(
                fill="x", ipady=3, pady=(0, 2)
            )

        make_button(
            card_acc,
            "Perbarui Akun Admin",
            command=self.handle_update_admin_account,
            variant="primary",
            pady=8,
        ).pack(fill="x", pady=(10, 0))

        # ---- KANAN: Koneksi Printer Thermal & Port Timbangan ----
        card_dev = make_card(grid_wrap, padx=16, pady=14, emphasized=True)
        card_dev.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        make_label(card_dev, "Koneksi Printer & Perangkat Operasional", "subtitle").pack(anchor="w", pady=(0, 6))
        make_label(
            card_dev,
            "Pengaturan ini disimpan ke config/active_config.json dan diterapkan melalui lapisan hardware/ tanpa menyentuh driver langsung.",
            "small",
            COLORS["text_secondary"],
            wraplength=430,
        ).pack(anchor="w", pady=(0, 10))

        self.sys_vars["printer_name"] = tk.StringVar(value="auto")
        self.sys_vars["paper_width_mm"] = tk.StringVar(value="58")
        self.sys_vars["scale_port"] = tk.StringVar(value=settings.scale_port)
        self.sys_vars["scale_baudrate"] = tk.StringVar(value=str(settings.scale_baudrate))

        make_label(card_dev, "Target Printer Thermal Windows", "small_bold").pack(anchor="w", pady=(4, 2))
        prt_row = make_frame(card_dev, bg=COLORS["bg_surface"])
        prt_row.pack(fill="x", pady=(0, 8))
        self.printer_target_cb = ttk.Combobox(
            prt_row,
            textvariable=self.sys_vars["printer_name"],
            values=self._get_printer_choices(),
            state="normal",
            font=FONTS["body"],
        )
        self.printer_target_cb.pack(side="left", fill="x", expand=True, ipady=2)
        make_button(
            prt_row,
            "Deteksi Ulang",
            command=self._refresh_printer_choices,
            variant="secondary",
            font_key="small_bold",
            padx=10,
            pady=4,
        ).pack(side="right", padx=(6, 0))

        make_label(card_dev, "Lebar Kertas Thermal (mm)", "small_bold").pack(anchor="w", pady=(4, 2))
        ttk.Combobox(
            card_dev,
            textvariable=self.sys_vars["paper_width_mm"],
            values=["58", "80"],
            state="readonly",
            height=2,
            font=FONTS["body"],
        ).pack(fill="x", pady=(0, 8), ipady=2)

        make_label(card_dev, "Port Serial Timbangan (contoh: COM3)", "small_bold").pack(anchor="w", pady=(4, 2))
        make_entry(card_dev, textvariable=self.sys_vars["scale_port"], width=28).pack(fill="x", pady=(0, 8), ipady=3)

        make_label(card_dev, "Baudrate Serial Timbangan", "small_bold").pack(anchor="w", pady=(4, 2))
        ttk.Combobox(
            card_dev,
            textvariable=self.sys_vars["scale_baudrate"],
            values=["9600", "57600", "115200"],
            state="normal",
            height=3,
            font=FONTS["body"],
        ).pack(fill="x", pady=(0, 10), ipady=2)

        make_label(
            card_dev,
            "Catatan: Pengaturan perangkat disimpan ke config/active_config.json lokal (dilindungi .gitignore).",
            "small",
            COLORS["text_muted"],
            wraplength=420,
        ).pack(anchor="w", pady=(4, 12))

        make_button(
            card_dev,
            "Terapkan & Simpan Pengaturan Perangkat",
            command=self.handle_save_config,
            variant="success",
            pady=9,
        ).pack(fill="x")

        # ---- BAWAH (2 KOLOM PENUH): Pembayaran Dual-Mode (Virtual Mock Default + BYOK Midtrans) ----
        card_pay = make_card(grid_wrap, padx=16, pady=14, emphasized=True)
        card_pay.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(14, 0))

        pay_hdr = make_frame(card_pay, bg=COLORS["bg_surface"])
        pay_hdr.pack(fill="x", pady=(0, 6))
        make_label(
            pay_hdr,
            "Pembayaran QRIS Dual-Mode (Virtual Mock Default & BYOK Midtrans)",
            "subtitle",
        ).pack(side="left")

        self.byok_mode_badge_var = tk.StringVar(value="Mode Aktif: Virtual Mock Mode")
        self.byok_mode_badge_lbl = tk.Label(
            pay_hdr,
            textvariable=self.byok_mode_badge_var,
            font=FONTS["small_bold"],
            bg=COLORS["mock_banner_bg"],
            fg=COLORS["mock_banner_fg"],
            padx=12,
            pady=4,
            highlightthickness=1,
            highlightbackground=COLORS["border_ink"],
        )
        self.byok_mode_badge_lbl.pack(side="right")

        make_label(
            card_pay,
            "Tanpa kunci API, kios otomatis berjalan pada Virtual Mock Mode (ideal untuk demo portofolio). "
            "Untuk transaksi Sandbox/Production nyata, masukkan Server Key Midtrans atau impor satu kali dari berkas .txt "
            "(berkas .txt tidak disalin ke proyek; kunci disimpan terisolasi di config/active_config.json lokal).",
            "small",
            COLORS["text_secondary"],
            wraplength=920,
        ).pack(anchor="w", pady=(0, 10))

        status_strip = make_frame(
            card_pay,
            bg=COLORS["bg_app"],
            border_color=COLORS["border"],
            border_width=1,
            padx=12,
            pady=8,
        )
        status_strip.pack(fill="x", pady=(0, 10))
        self.byok_masked_key_var = tk.StringVar(value="Kunci Tersimpan: Belum diatur (Virtual Mock Mode aktif)")
        make_label(
            status_strip,
            "",
            "body_bold",
            COLORS["text_primary"],
            bg=COLORS["bg_app"],
            textvariable=self.byok_masked_key_var,
        ).pack(anchor="w")

        byok_form = make_frame(card_pay, bg=COLORS["bg_surface"])
        byok_form.pack(fill="x", pady=(0, 10))
        byok_form.columnconfigure(0, weight=2)
        byok_form.columnconfigure(1, weight=1)

        make_label(
            byok_form,
            "Input Manual Server Key Midtrans (otomatis mendeteksi Sandbox / Production)",
            "small_bold",
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))
        make_label(
            byok_form,
            "Client Key (Opsional)",
            "small_bold",
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))

        self.byok_server_input_var = tk.StringVar(value="")
        self.byok_client_input_var = tk.StringVar(value="")
        make_entry(byok_form, textvariable=self.byok_server_input_var, width=44, show="*").grid(
            row=1, column=0, sticky="ew", padx=(0, 8), pady=(2, 0), ipady=4
        )
        make_entry(byok_form, textvariable=self.byok_client_input_var, width=24, show="*").grid(
            row=1, column=1, sticky="ew", padx=(8, 0), pady=(2, 0), ipady=4
        )

        byok_btns = make_frame(card_pay, bg=COLORS["bg_surface"])
        byok_btns.pack(fill="x", pady=(2, 0))
        make_button(
            byok_btns,
            "Simpan Kunci Manual",
            command=self.handle_save_byok_manual,
            variant="primary",
            pady=8,
        ).pack(side="left")
        make_button(
            byok_btns,
            "Impor Kunci API (.txt)",
            command=self.handle_import_byok_txt,
            variant="ink",
            pady=8,
        ).pack(side="left", padx=10)
        make_button(
            byok_btns,
            "Reset ke Virtual Mock Mode",
            command=self.handle_reset_byok_to_mock,
            variant="warning",
            pady=8,
        ).pack(side="right")

        self._refresh_byok_status_ui()

    # =========================================================================
    # Sinkronisasi Data Form <-> Config Dict
    # =========================================================================
    def _load_config_into_forms(self, cfg: Dict[str, Any]) -> None:
        self.working_config = copy.deepcopy(cfg)

        biz = cfg.get("business", {})
        for key, var in self.biz_vars.items():
            var.set(str(biz.get(key, "")))

        labels = cfg.get("ui_labels", {})
        for key, var in self.label_vars.items():
            var.set(str(labels.get(key, "")))

        unit = cfg.get("unit_settings", {})
        self.unit_vars["primary_unit"].set(str(unit.get("primary_unit", "item")))
        self.unit_vars["unit_label"].set(str(unit.get("unit_label", "Item")))
        self.unit_vars["requires_scale"].set(bool(unit.get("requires_scale", False)))
        self.unit_vars["min_measurement"].set(str(unit.get("min_measurement", 1.0)))
        self.unit_vars["step_measurement"].set(str(unit.get("step_measurement", 1.0)))
        self.unit_vars["precision"].set(str(unit.get("precision", 0)))

        rules = cfg.get("pricing_rules", {})
        self.rule_vars["tax_percentage"].set(str(rules.get("tax_percentage", 0.0)))
        self.rule_vars["service_fee"].set(str(rules.get("service_fee", 0.0)))
        self.rule_vars["min_transaction_amount"].set(str(rules.get("min_transaction_amount", 0.0)))
        r_code = str(rules.get("rounding_method", "none"))
        self.rule_vars["rounding_method"].set(ROUNDING_CODE_TO_LABEL.get(r_code, ROUNDING_CODE_TO_LABEL["none"]))

        sys_cfg = cfg.get("system_settings", {})
        self.sys_vars["kiosk_idle_timeout_seconds"].set(str(sys_cfg.get("kiosk_idle_timeout_seconds", 60)))
        self.sys_vars["auto_print_receipt"].set(bool(sys_cfg.get("auto_print_receipt", True)))
        self.sys_vars["enable_mock_hardware"].set(bool(sys_cfg.get("enable_mock_hardware", True)))
        if "printer_name" in self.sys_vars:
            self.sys_vars["printer_name"].set(str(sys_cfg.get("printer_name", "auto")))
        if "paper_width_mm" in self.sys_vars:
            self.sys_vars["paper_width_mm"].set(str(sys_cfg.get("paper_width_mm", 58)))
        if "scale_port" in self.sys_vars:
            self.sys_vars["scale_port"].set(str(sys_cfg.get("scale_port", settings.scale_port)))
        if "scale_baudrate" in self.sys_vars:
            self.sys_vars["scale_baudrate"].set(str(sys_cfg.get("scale_baudrate", settings.scale_baudrate)))

        self._refresh_catalog_tree()
        self._refresh_addon_tree()
        self._update_status_badge()
        self._refresh_byok_status_ui()

    def collect_config_from_form(self) -> Tuple[Optional[Dict[str, Any]], List[str]]:
        """Membaca seluruh input form admin menjadi dictionary konfigurasi siap validasi."""
        parse_errors: List[str] = []

        def parse_float(val: str, field_name: str, default: float = 0.0) -> float:
            try:
                return float(str(val).replace(",", ".").strip() or default)
            except ValueError:
                parse_errors.append(f"Kolom '{field_name}' harus berupa angka valid.")
                return default

        def parse_int(val: str, field_name: str, default: int = 0) -> int:
            try:
                return int(float(str(val).strip() or default))
            except ValueError:
                parse_errors.append(f"Kolom '{field_name}' harus berupa angka bulat valid.")
                return default

        cfg = copy.deepcopy(self.working_config)
        cfg["business"] = {k: v.get().strip() for k, v in self.biz_vars.items()}
        cfg["ui_labels"] = {k: v.get().strip() for k, v in self.label_vars.items()}
        cfg["unit_settings"] = {
            "primary_unit": self.unit_vars["primary_unit"].get().strip(),
            "unit_label": self.unit_vars["unit_label"].get().strip() or "Item",
            "requires_scale": bool(self.unit_vars["requires_scale"].get()),
            "min_measurement": parse_float(self.unit_vars["min_measurement"].get(), "Nilai Pengukuran Minimum", 1.0),
            "step_measurement": parse_float(self.unit_vars["step_measurement"].get(), "Kelipatan Tombol +/-", 1.0),
            "precision": max(0, min(3, parse_int(self.unit_vars["precision"].get(), "Jumlah Desimal", 0))),
        }

        rounding_lbl = self.rule_vars["rounding_method"].get()
        cfg["pricing_rules"] = {
            "tax_percentage": parse_float(self.rule_vars["tax_percentage"].get(), "Persentase Pajak", 0.0),
            "service_fee": parse_float(self.rule_vars["service_fee"].get(), "Biaya Layanan", 0.0),
            "min_transaction_amount": parse_float(
                self.rule_vars["min_transaction_amount"].get(), "Nominal Minimum Transaksi", 0.0
            ),
            "rounding_method": ROUNDING_LABEL_TO_CODE.get(rounding_lbl, "none"),
        }
        cfg["system_settings"] = {
            "kiosk_idle_timeout_seconds": max(
                10, parse_int(self.sys_vars["kiosk_idle_timeout_seconds"].get(), "Waktu Reset Layar", 60)
            ),
            "auto_print_receipt": bool(self.sys_vars["auto_print_receipt"].get()),
            "enable_mock_hardware": bool(self.sys_vars["enable_mock_hardware"].get()),
            "printer_name": str(self.sys_vars["printer_name"].get()).strip() if "printer_name" in self.sys_vars else "auto",
            "paper_width_mm": parse_int(
                self.sys_vars["paper_width_mm"].get() if "paper_width_mm" in self.sys_vars else "58",
                "Lebar Kertas Thermal",
                58,
            ),
            "scale_port": str(self.sys_vars["scale_port"].get()).strip() if "scale_port" in self.sys_vars else settings.scale_port,
            "scale_baudrate": parse_int(
                self.sys_vars["scale_baudrate"].get() if "scale_baudrate" in self.sys_vars else str(settings.scale_baudrate),
                "Baudrate Serial Timbangan",
                115200,
            ),
        }

        if parse_errors:
            return None, parse_errors
        return cfg, []

    def _on_tab_changed(self, _event=None) -> None:
        """Menyegarkan tampilan tab dinamis saat admin berpindah tab."""
        try:
            idx = self.notebook.index(self.notebook.select())
        except Exception:
            return
        if idx == 3:
            self._refresh_database_panel()
        elif idx == 4:
            self._refresh_scale_info()
            self._refresh_printer_info()
        elif idx == 5:
            self._refresh_admin_accounts()
            self._refresh_printer_choices()
            self._refresh_byok_status_ui()

    def _get_scale_display_unit(self) -> Tuple[str, int]:
        """
        Menentukan satuan sensor timbangan yang konsisten pada Tab 4.
        Sensor load cell mengukur berat (Kg/gram), sehingga tidak pernah menampilkan
        pecahan tidak wajar seperti '0.5 Item' ketika satuan usaha bukan berat.
        """
        unit_cfg = self.working_config.get("unit_settings", {})
        primary = str(
            self.unit_vars["primary_unit"].get()
            if "primary_unit" in self.unit_vars
            else unit_cfg.get("primary_unit", "item")
        ).strip().lower()
        unit_lbl = str(
            self.unit_vars["unit_label"].get()
            if "unit_label" in self.unit_vars
            else unit_cfg.get("unit_label", "Item")
        ).strip()
        req_scale = bool(
            self.unit_vars["requires_scale"].get()
            if "requires_scale" in self.unit_vars
            else unit_cfg.get("requires_scale", False)
        )
        weight_units = {"kg", "kilogram", "g", "gr", "gram", "ons", "oz", "lb"}
        if req_scale and primary in weight_units and unit_lbl:
            return unit_lbl, 2
        return "Kg", 2

    def _update_status_badge(self) -> None:
        saved_cfg = load_active_config()
        draft_cfg, _ = self.collect_config_from_form()

        if is_business_configured(saved_cfg):
            biz_name = saved_cfg.get("business", {}).get("name", "")
            self.status_badge_var.set(f"SIAP OPERASIONAL: {biz_name}")
            self.badge_lbl.configure(bg=COLORS["success_soft"], fg=COLORS["success"])
        elif draft_cfg is not None and is_business_configured(draft_cfg):
            self.status_badge_var.set("DRAF SIAP — KLIK SIMPAN")
            self.badge_lbl.configure(bg=COLORS["primary_soft"], fg=COLORS["primary"])
        else:
            self.status_badge_var.set("TEMPLATE KOSONG (BELUM DIATUR)")
            self.badge_lbl.configure(bg=COLORS["warning_soft"], fg=COLORS["warning"])

    # =========================================================================
    # Manajemen Item Katalog & Addons
    # =========================================================================
    def _refresh_catalog_tree(self) -> None:
        for row in self.cat_tree.get_children():
            self.cat_tree.delete(row)
        for item in self.working_config.get("catalog", []):
            self.cat_tree.insert(
                "",
                "end",
                iid=item["id"],
                values=(
                    item["id"],
                    item.get("name", ""),
                    item.get("pricing_type", "quantity"),
                    format_currency(float(item.get("price_per_unit", 0))),
                    format_currency(float(item.get("min_order_price", 0))),
                    "Aktif" if item.get("is_active", True) else "Nonaktif",
                ),
            )

    def _on_select_catalog_item(self, _event=None) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            return
        item_id = sel[0]
        for item in self.working_config.get("catalog", []):
            if item["id"] == item_id:
                self.cat_vars["id"].set(item["id"])
                self.cat_vars["name"].set(item.get("name", ""))
                ptype = item.get("pricing_type", "quantity")
                self.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL.get(ptype, PRICING_CODE_TO_LABEL["quantity"]))
                self.cat_vars["price_per_unit"].set(str(item.get("price_per_unit", 0)))
                self.cat_vars["min_order_price"].set(str(item.get("min_order_price", 0)))
                self.cat_vars["min_measurement"].set(str(item.get("min_measurement", 0)))
                self.cat_vars["is_active"].set(bool(item.get("is_active", True)))
                self.cat_tiers_text.delete("1.0", "end")
                self.cat_tiers_text.insert("1.0", format_tiers_text(item.get("tiers", [])))
                break

    def _clear_catalog_form(self) -> None:
        self.cat_vars["id"].set("")
        self.cat_vars["name"].set("")
        self.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        self.cat_vars["price_per_unit"].set("0")
        self.cat_vars["min_order_price"].set("0")
        self.cat_vars["min_measurement"].set("0")
        self.cat_vars["is_active"].set(True)
        self.cat_tiers_text.delete("1.0", "end")

    def add_or_update_catalog_item(self, show_dialogs: bool = True) -> Tuple[bool, str]:
        """Menambahkan atau memperbarui item katalog ke draf konfigurasi kerja."""
        item_id = self.cat_vars["id"].get().strip()
        item_name = self.cat_vars["name"].get().strip()
        ptype = PRICING_LABEL_TO_CODE.get(self.cat_vars["pricing_type"].get(), "quantity")

        if not item_id or not item_name:
            msg = "Kode ID dan Nama Produk/Layanan wajib diisi."
            if show_dialogs:
                messagebox.showwarning("Input Belum Lengkap", msg, parent=self.window)
            return False, msg

        try:
            price = float(self.cat_vars["price_per_unit"].get().replace(",", ".").strip() or 0)
            min_price = float(self.cat_vars["min_order_price"].get().replace(",", ".").strip() or 0)
            min_meas = float(self.cat_vars["min_measurement"].get().replace(",", ".").strip() or 0)
            if price < 0 or min_price < 0 or min_meas < 0:
                raise ValueError("Nilai tarif dan pengukuran tidak boleh negatif.")
            tiers = parse_tiers_text(self.cat_tiers_text.get("1.0", "end"))
            if ptype == "tiered" and not tiers:
                raise ValueError("Tipe harga bertingkat (tiered) wajib mengisi minimal 1 baris aturan tingkat.")
        except ValueError as e:
            if show_dialogs:
                messagebox.showerror("Format Tidak Valid", str(e), parent=self.window)
            return False, str(e)

        new_item: Dict[str, Any] = {
            "id": item_id,
            "name": item_name,
            "pricing_type": ptype,
            "price_per_unit": price,
            "min_order_price": min_price,
            "min_measurement": min_meas,
            "is_active": bool(self.cat_vars["is_active"].get()),
        }
        if tiers:
            new_item["tiers"] = tiers

        catalog = self.working_config.setdefault("catalog", [])
        for idx, existing in enumerate(catalog):
            if existing.get("id") == item_id:
                catalog[idx] = new_item
                break
        else:
            catalog.append(new_item)

        self._refresh_catalog_tree()
        self._clear_catalog_form()
        self._update_status_badge()
        return True, f"Item '{item_name}' berhasil dimasukkan ke daftar katalog."

    def delete_selected_catalog_item(self) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            return
        target_id = sel[0]
        self.working_config["catalog"] = [
            i for i in self.working_config.get("catalog", []) if i.get("id") != target_id
        ]
        self._refresh_catalog_tree()
        self._clear_catalog_form()
        self._update_status_badge()

    def _refresh_addon_tree(self) -> None:
        for row in self.addon_tree.get_children():
            self.addon_tree.delete(row)
        for ad in self.working_config.get("addons", []):
            self.addon_tree.insert(
                "",
                "end",
                iid=ad["id"],
                values=(
                    ad["id"],
                    ad.get("name", ""),
                    format_currency(float(ad.get("extra_price", 0))),
                    ad.get("price_type", "flat"),
                    "Aktif" if ad.get("is_active", True) else "Nonaktif",
                ),
            )

    def _on_select_addon_item(self, _event=None) -> None:
        sel = self.addon_tree.selection()
        if not sel:
            return
        target_id = sel[0]
        for ad in self.working_config.get("addons", []):
            if ad["id"] == target_id:
                self.addon_vars["id"].set(ad["id"])
                self.addon_vars["name"].set(ad.get("name", ""))
                self.addon_vars["extra_price"].set(str(ad.get("extra_price", 0)))
                self.addon_vars["price_type"].set(ad.get("price_type", "flat"))
                self.addon_vars["is_active"].set(bool(ad.get("is_active", True)))
                break

    def add_or_update_addon_item(self, show_dialogs: bool = True) -> Tuple[bool, str]:
        ad_id = self.addon_vars["id"].get().strip()
        ad_name = self.addon_vars["name"].get().strip()
        if not ad_id or not ad_name:
            msg = "Kode ID dan Nama Opsi Tambahan wajib diisi."
            if show_dialogs:
                messagebox.showwarning("Input Belum Lengkap", msg, parent=self.window)
            return False, msg
        try:
            extra_price = float(self.addon_vars["extra_price"].get().replace(",", ".").strip() or 0)
            if extra_price < 0:
                raise ValueError("Biaya tambahan tidak boleh negatif.")
        except ValueError as e:
            if show_dialogs:
                messagebox.showerror("Format Tidak Valid", str(e), parent=self.window)
            return False, str(e)

        new_addon = {
            "id": ad_id,
            "name": ad_name,
            "extra_price": extra_price,
            "price_type": self.addon_vars["price_type"].get() or "flat",
            "is_active": bool(self.addon_vars["is_active"].get()),
        }
        addons = self.working_config.setdefault("addons", [])
        for idx, existing in enumerate(addons):
            if existing.get("id") == ad_id:
                addons[idx] = new_addon
                break
        else:
            addons.append(new_addon)

        self._refresh_addon_tree()
        self.addon_vars["id"].set("")
        self.addon_vars["name"].set("")
        self.addon_vars["extra_price"].set("0")
        return True, f"Opsi tambahan '{ad_name}' disimpan ke draf."

    def delete_selected_addon_item(self) -> None:
        sel = self.addon_tree.selection()
        if not sel:
            return
        target_id = sel[0]
        self.working_config["addons"] = [
            a for a in self.working_config.get("addons", []) if a.get("id") != target_id
        ]
        self._refresh_addon_tree()

    # =========================================================================
    # Aksi Simpan, Validasi, dan Reset ke Template Kosong
    # =========================================================================
    def handle_validate_only(self) -> None:
        cfg, parse_errs = self.collect_config_from_form()
        if parse_errs or cfg is None:
            messagebox.showerror("Format Input Tidak Valid", "\n".join(parse_errs), parent=self.window)
            return

        ok_struct, struct_errs = validate_template_config(cfg, require_configured=False)
        ok_ops, ops_errs = validate_template_config(cfg, require_configured=True)

        if ok_ops:
            messagebox.showinfo(
                "Validasi Lolos",
                "Seluruh pengaturan valid dan kios siap digunakan pelanggan!",
                parent=self.window,
            )
        elif ok_struct:
            messagebox.showwarning(
                "Draf Valid (Belum Siap Operasional)",
                "Struktur file sudah benar, tetapi belum siap melayani pelanggan karena:\n- "
                + "\n- ".join(ops_errs),
                parent=self.window,
            )
        else:
            messagebox.showerror(
                "Ditemukan Kesalahan Pengaturan",
                "Mohon perbaiki hal berikut:\n- " + "\n- ".join(struct_errs),
                parent=self.window,
            )

    def handle_save_config(self, show_dialogs: bool = True) -> Tuple[bool, List[str]]:
        """Memvalidasi dan menyimpan konfigurasi dari form ke active_config.json."""
        # Jika pengguna mengetik item katalog / opsi tambahan di form Tab 3 namun lupa klik tombol Tambah,
        # otomatis masukkan ke draf sebelum menyimpan agar tidak hilang.
        if self.cat_vars.get("id") and self.cat_vars.get("name"):
            if self.cat_vars["id"].get().strip() and self.cat_vars["name"].get().strip():
                ok_item, msg_item = self.add_or_update_catalog_item(show_dialogs=False)
                if not ok_item:
                    if show_dialogs:
                        messagebox.showerror("Format Item Katalog Tidak Valid", msg_item, parent=self.window)
                    return False, [msg_item]

        if self.addon_vars.get("id") and self.addon_vars.get("name"):
            if self.addon_vars["id"].get().strip() and self.addon_vars["name"].get().strip():
                ok_ad, msg_ad = self.add_or_update_addon_item(show_dialogs=False)
                if not ok_ad:
                    if show_dialogs:
                        messagebox.showerror("Format Opsi Tambahan Tidak Valid", msg_ad, parent=self.window)
                    return False, [msg_ad]

        cfg, parse_errs = self.collect_config_from_form()
        if parse_errs or cfg is None:
            if show_dialogs:
                messagebox.showerror("Gagal Menyimpan", "\n".join(parse_errs), parent=self.window)
            return False, parse_errs

        ok, messages = save_active_config(cfg, force=False)
        if not ok:
            if show_dialogs:
                messagebox.showerror(
                    "Validasi Konfigurasi Gagal",
                    "Pengaturan belum dapat disimpan:\n- " + "\n- ".join(messages),
                    parent=self.window,
                )
            return False, messages

        self.working_config = copy.deepcopy(cfg)
        receipt_builder.config = copy.deepcopy(cfg)
        sys_cfg = cfg.get("system_settings", {})
        self.printer.configure_printer(
            printer_name=str(sys_cfg.get("printer_name", "auto")),
            paper_width_mm=int(sys_cfg.get("paper_width_mm", 58)),
        )
        self.scale.configure_serial(
            port=str(sys_cfg.get("scale_port", settings.scale_port)),
            baudrate=int(sys_cfg.get("scale_baudrate", settings.scale_baudrate)),
        )
        self.payment.configure_from_config(cfg)
        self._update_status_badge()
        self._refresh_byok_status_ui()
        self._refresh_scale_info()
        self._refresh_printer_info()
        self._refresh_database_panel()

        if self.on_config_saved:
            self.on_config_saved(copy.deepcopy(cfg))

        if show_dialogs:
            if is_business_configured(cfg):
                messagebox.showinfo(
                    "Berhasil Disimpan",
                    "Konfigurasi usaha berhasil disimpan dan langsung aktif di layar kios pelanggan!\n"
                    "Silakan tutup Panel Admin untuk menguji alur transaksi (termasuk 2. Jumlah / Berat).",
                    parent=self.window,
                )
            else:
                _, ops_errs = validate_template_config(cfg, require_configured=True)
                messagebox.showinfo(
                    "Draf Tersimpan (Belum Aktif di Layar Pelanggan)",
                    "Perubahan sudah tersimpan sebagai draf, namun layar pelanggan masih menunggu:\n- "
                    + "\n- ".join(ops_errs),
                    parent=self.window,
                )
        return True, messages

    def handle_reset_to_blank(self, confirm: bool = True, show_dialogs: bool = True) -> Tuple[bool, str]:
        """Mengembalikan seluruh konfigurasi aktif ke template kosongan (blank_template.json)."""
        if confirm:
            proceed = messagebox.askyesno(
                "Konfirmasi Reset ke Template Kosong",
                "Apakah Anda yakin ingin mengosongkan seluruh profil usaha, satuan, dan katalog kembali ke template kosong?\n\n"
                "Catatan: Data transaksi di database tidak akan dihapus.",
                parent=self.window,
            )
            if not proceed:
                return False, "Reset dibatalkan."

        ok, msg = reset_to_blank()
        if ok:
            fresh_blank = load_active_config()
            self.payment.configure_from_config(fresh_blank)
            self._load_config_into_forms(fresh_blank)
            receipt_builder.config = copy.deepcopy(fresh_blank)
            if self.on_config_saved:
                self.on_config_saved(copy.deepcopy(fresh_blank))
            if show_dialogs:
                messagebox.showinfo("Reset Berhasil", msg, parent=self.window)
        elif show_dialogs:
            messagebox.showerror("Reset Gagal", msg, parent=self.window)
        return ok, msg

    # =========================================================================
    # Handler Hardware (Timbangan & Printer)
    # =========================================================================
    def _on_scale_update(self, _weight: float, _stable: bool) -> None:
        try:
            if self.window.winfo_exists():
                self.window.after(0, self._refresh_scale_info)
        except Exception:
            pass

    def _refresh_scale_info(self) -> None:
        unit_lbl, scale_prec = self._get_scale_display_unit()
        req_scale = bool(
            self.unit_vars["requires_scale"].get()
            if "requires_scale" in self.unit_vars
            else self.working_config.get("unit_settings", {}).get("requires_scale", False)
        )
        active_unit_lbl = str(
            self.unit_vars["unit_label"].get()
            if "unit_label" in self.unit_vars
            else self.working_config.get("unit_settings", {}).get("unit_label", "Item")
        ).strip() or "Item"

        # Tampilkan / sembunyikan banner informasi ketika mode timbangan sedang nonaktif
        if hasattr(self, "scale_notice_banner"):
            if not req_scale:
                self.scale_mode_notice_var.set(
                    f"Info: Mode Timbangan Digital sedang NONAKTIF di Tab 2 (satuan aktif: {active_unit_lbl}). "
                    f"Panel di bawah khusus untuk uji & kalibrasi sensor berat ({unit_lbl})."
                )
                if not self.scale_notice_banner.winfo_manager():
                    self.scale_notice_banner.pack(fill="x", pady=(0, 6))
            else:
                self.scale_mode_notice_var.set("")
                if self.scale_notice_banner.winfo_manager():
                    self.scale_notice_banner.pack_forget()

        if hasattr(self, "admin_mock_scale_bar"):
            if self.admin_mock_scale_bar.unit_label != unit_lbl or self.admin_mock_scale_bar.precision != scale_prec:
                self.admin_mock_scale_bar.set_unit_config(unit_lbl, scale_prec)

        w = self.scale.get_weight()
        stable_txt = "STABIL" if self.scale.is_stable else "MENIMBANG..."
        self.scale_weight_var.set(f"{w:.2f} {unit_lbl}")
        self.scale_info_var.set(
            f"Mode: {self.scale.mode.upper()} | Status: {stable_txt}\n"
            f"Multiplier: {self.scale.scale_multiplier:.6f} ({self.scale.multiplier_source})\n"
            f"Waktu Kalibrasi: {self.scale.calibrated_at}"
        )

    def _handle_tare(self) -> None:
        self.scale.tare()
        self._refresh_scale_info()

    def _handle_reset_tare(self) -> None:
        self.scale.reset_tare()
        self._refresh_scale_info()

    def _handle_calibrate(self) -> None:
        try:
            ref_kg = float(self.cal_ref_var.get().replace(",", ".").strip())
        except ValueError:
            messagebox.showerror("Input Tidak Valid", "Berat referensi harus berupa angka (contoh: 0.60 atau 1.0).", parent=self.window)
            return

        ok, _mult, msg = self.scale.calibrate_with_reference(ref_kg)
        self._refresh_scale_info()
        if ok:
            messagebox.showinfo("Kalibrasi Berhasil", msg, parent=self.window)
        else:
            messagebox.showwarning("Kalibrasi Belum Berhasil", msg, parent=self.window)

    def _refresh_printer_info(self) -> None:
        self.printer_list_box.delete(0, "end")
        printers = self.printer.get_installed_printers()
        for p in printers:
            self.printer_list_box.insert("end", p)
        if not printers:
            self.printer_list_box.insert("end", "(Tidak ada printer fisik terdeteksi - Virtual Mock aktif)")

        queue_len = len(self.printer.get_mock_queue())
        mode_lbl = "VIRTUAL MOCK SPOOLER" if settings.is_mock_mode else "HARDWARE (Fail-Soft Mock)"
        self.printer_status_var.set(f"Mode Printer: {mode_lbl}\nAntrean Cetak Virtual: {queue_len} dokumen")

    def _handle_test_print(self) -> None:
        """
        Uji cetak struk simulasi memakai konfigurasi yang BENAR-BENAR TERSIMPAN (load_active_config),
        sehingga input form yang belum disimpan tidak pernah bocor ke pratinjau struk.
        """
        saved_cfg = load_active_config()
        receipt_builder.config = copy.deepcopy(saved_cfg)

        unit_lbl = saved_cfg.get("unit_settings", {}).get("unit_label", "Item")
        sample_order = {
            "order_no": "UJI-CETAK-001",
            "customer_name": "Pengujian Admin",
            "customer_phone": "-",
            "item_name": "Contoh Item Uji Cetak",
            "measurement": 1.0,
            "unit_label": unit_lbl,
            "base_price": 10000.0,
            "addons_details": [],
            "subtotal": 10000.0,
            "total_price": 10000.0,
            "payment_method": "QRIS",
            "payment_status": "SETTLEMENT",
            "created_at": now_wib_iso(),
        }
        ok, msg = self.printer.print_receipt(sample_order)
        self._refresh_printer_info()
        text = self.printer.get_last_printed_receipt() or ReceiptBuilder(config_data=saved_cfg).build_text_receipt(sample_order)
        if ok:
            status_tag = (
                "Konfigurasi Tersimpan"
                if is_business_configured(saved_cfg)
                else "Template Kosong - Profil Belum Disimpan"
            )
            ReceiptPreviewDialog(self.window, text, title=f"Hasil Uji Cetak ({status_tag})").show()
        else:
            messagebox.showerror("Uji Cetak Gagal", msg, parent=self.window)

    def _handle_view_last_receipt(self) -> None:
        last_txt = self.printer.get_last_printed_receipt()
        if not last_txt:
            messagebox.showinfo("Belum Ada Struk", "Belum ada struk yang dicetak pada sesi ini.", parent=self.window)
            return
        ReceiptPreviewDialog(self.window, last_txt, title="Struk Terakhir di Virtual Spooler").show()

    # =========================================================================
    # Handler Transaksi, Laporan & Sinkronisasi
    # =========================================================================
    def _refresh_transactions_and_reports(self) -> None:
        for row in self.tx_tree.get_children():
            self.tx_tree.delete(row)

        tx_list = self.db.get_recent_transactions(
            limit=100,
            status_filter=self.tx_filter_var.get(),
            search_query=self.tx_search_var.get(),
        )
        for tx in tx_list:
            self.tx_tree.insert(
                "",
                "end",
                iid=tx["order_no"],
                values=(
                    tx["order_no"],
                    tx.get("customer_name", "-"),
                    tx.get("item_name", "-"),
                    format_currency(float(tx.get("total_price", 0))),
                    tx.get("payment_status", "-"),
                ),
            )

        for row in self.rep_tree.get_children():
            self.rep_tree.delete(row)

        reports = self.db.get_revenue_report(period=self.report_period_var.get())
        unit_prec = int(self.working_config.get("unit_settings", {}).get("precision", 0))
        for rep in reports:
            self.rep_tree.insert(
                "",
                "end",
                values=(
                    rep.get("period_date", "-"),
                    rep.get("total_orders", 0),
                    format_measurement(float(rep.get("total_measurement", 0)), unit_prec),
                    format_currency(float(rep.get("total_revenue", 0))),
                ),
            )

    def _handle_preview_selected_tx(self) -> None:
        sel = self.tx_tree.selection()
        if not sel:
            messagebox.showinfo("Pilih Transaksi", "Pilih salah satu baris transaksi terlebih dahulu.", parent=self.window)
            return
        order = self.order_svc.get_order_details(sel[0])
        if not order:
            return
        builder = ReceiptBuilder(config_data=load_active_config())
        text = builder.build_text_receipt(order)

        def reprint():
            receipt_builder.config = load_active_config()
            ok, msg = self.printer.print_receipt(order)
            self._refresh_printer_info()
            messagebox.showinfo("Status Cetak Ulang", msg if ok else f"Gagal: {msg}", parent=self.window)

        ReceiptPreviewDialog(
            self.window,
            text,
            title=f"Struk Order {order['order_no']}",
            on_reprint=reprint,
        ).show()

    def _handle_cancel_selected_tx(self) -> None:
        sel = self.tx_tree.selection()
        if not sel:
            return
        order_no = sel[0]
        order = self.order_svc.get_order_details(order_no)
        if not order:
            return
        if order.get("payment_status") != "PENDING":
            messagebox.showwarning(
                "Tidak Dapat Dibatalkan",
                f"Order {order_no} berstatus {order.get('payment_status')}. Hanya order PENDING yang dapat dibatalkan.",
                parent=self.window,
            )
            return

        if messagebox.askyesno("Konfirmasi Pembatalan", f"Batalkan order {order_no}?", parent=self.window):
            ok, msg = self.order_svc.cancel_order(order_no, reason="Dibatalkan melalui Panel Admin")
            self._refresh_transactions_and_reports()
            self._refresh_sync_status()
            messagebox.showinfo("Hasil Pembatalan", msg if ok else f"Gagal: {msg}", parent=self.window)

    # =========================================================================
    # Handler Panel Database (Status DB, Pelanggan) & Konfigurasi Admin
    # =========================================================================
    def _refresh_database_panel(self) -> None:
        """Memperbarui status kesehatan database, tabel pelanggan, transaksi, laporan, dan sync."""
        diag = self.db.get_database_diagnostics()
        counts = diag["counts"]
        cfg_txt = (
            "config/active_config.json (Tersimpan)"
            if diag["active_config_exists"]
            else "config/blank_template.json (Belum ada active_config.json)"
        )
        size_txt = f"{diag['db_size_kb']} KB" if diag["db_exists"] else "In-Memory / Baru"
        self.db_status_headline_var.set(f"Status Database: {diag['state']} — {diag['db_relative_path']} ({size_txt})")
        self.db_status_detail_var.set(
            f"{diag['summary']}\n"
            f"Konfigurasi Aktif: {cfg_txt} | "
            f"Data: {counts['customers']} pelanggan, {counts['orders']} transaksi, {counts['admin_users']} admin | "
            f"Zona Waktu: {diag['timezone']}"
        )
        self._refresh_customers_table()
        self._refresh_transactions_and_reports()
        self._refresh_sync_status()

    def _refresh_customers_table(self) -> None:
        if not hasattr(self, "cust_tree"):
            return
        for row in self.cust_tree.get_children():
            self.cust_tree.delete(row)

        query = self.cust_search_var.get() if hasattr(self, "cust_search_var") else ""
        customers = self.db.search_customers(search_query=query, limit=200)
        for c in customers:
            self.cust_tree.insert(
                "",
                "end",
                iid=f"cust-{c['id']}",
                values=(
                    c["id"],
                    c.get("name", "-"),
                    c.get("phone", "-"),
                    c.get("total_orders", 0),
                    format_currency(float(c.get("total_spent", 0.0))),
                    str(c.get("created_at", "-"))[:19],
                ),
            )

        if hasattr(self, "cust_empty_hint_var"):
            if not customers:
                if query.strip():
                    self.cust_empty_hint_var.set(f"Tidak ditemukan pelanggan yang cocok dengan kata kunci '{query.strip()}'.")
                else:
                    self.cust_empty_hint_var.set(
                        "Belum ada data pelanggan di database lokal. Pelanggan akan tercatat otomatis saat transaksi pertama dibuat."
                    )
            else:
                self.cust_empty_hint_var.set(f"Menampilkan {len(customers)} data pelanggan dari database lokal.")

    def _refresh_admin_accounts(self) -> None:
        if not hasattr(self, "admin_tree"):
            return
        self.db.ensure_default_admin()
        for row in self.admin_tree.get_children():
            self.admin_tree.delete(row)
        admins = self.db.get_all_admins()
        for a in admins:
            self.admin_tree.insert(
                "",
                "end",
                iid=f"adm-{a['id']}",
                values=(a["id"], a.get("username", "-"), a.get("full_name", "-"), a.get("role", "admin")),
            )
        if admins and not self.admin_acc_vars["current_username"].get().strip():
            self.admin_acc_vars["current_username"].set(str(admins[0].get("username", "")))

    def handle_update_admin_account(self, show_dialogs: bool = True) -> Tuple[bool, str]:
        """Memperbarui akun administrator melalui core.database tanpa query SQL langsung di UI."""
        cur_user = self.admin_acc_vars["current_username"].get().strip()
        cur_pass = self.admin_acc_vars["current_password"].get()
        new_user = self.admin_acc_vars["new_username"].get().strip() or None
        new_name = self.admin_acc_vars["new_full_name"].get().strip() or None
        new_pass = self.admin_acc_vars["new_password"].get()
        confirm_pass = self.admin_acc_vars["confirm_password"].get()

        if new_pass and new_pass != confirm_pass:
            msg = "Konfirmasi password baru tidak sama dengan password baru."
            if show_dialogs:
                messagebox.showwarning("Password Tidak Cocok", msg, parent=self.window)
            return False, msg

        ok, msg = self.db.update_admin_credentials(
            current_username=cur_user,
            current_password=cur_pass,
            new_username=new_user,
            new_password=new_pass if new_pass else None,
            new_full_name=new_name,
        )
        if ok:
            self.admin_acc_vars["current_password"].set("")
            self.admin_acc_vars["new_password"].set("")
            self.admin_acc_vars["confirm_password"].set("")
            self.admin_acc_vars["new_username"].set("")
            if new_user:
                self.admin_acc_vars["current_username"].set(new_user)
            self._refresh_admin_accounts()
            self._refresh_database_panel()
            if show_dialogs:
                messagebox.showinfo("Akun Admin Diperbarui", msg, parent=self.window)
        elif show_dialogs:
            messagebox.showerror("Gagal Memperbarui Akun", msg, parent=self.window)
        return ok, msg

    def _get_printer_choices(self) -> List[str]:
        choices = ["auto"]
        for p in self.printer.get_installed_printers():
            if p not in choices:
                choices.append(p)
        return choices

    def _refresh_printer_choices(self) -> None:
        if hasattr(self, "printer_target_cb"):
            self.printer_target_cb.configure(values=self._get_printer_choices())
        self._refresh_printer_info()

    # =========================================================================
    # Handler BYOK (Bring Your Own Key) & Dual-Mode Payment
    # =========================================================================
    def _refresh_byok_status_ui(self) -> None:
        """Memperbarui badge mode pembayaran & tampilan kunci tersamar di Tab 6."""
        if not hasattr(self, "byok_mode_badge_var"):
            return
        eff = get_effective_payment_config(self.working_config)
        mode = eff["mode"]
        mode_lbl = eff["mode_label"]
        masked = eff["masked_server_key"]

        self.byok_mode_badge_var.set(f"Mode Aktif: {mode_lbl}")
        if mode == PAYMENT_MODE_PRODUCTION:
            self.byok_mode_badge_lbl.configure(
                bg=COLORS["success_soft"],
                fg=COLORS["success"],
                highlightbackground=COLORS["success"],
            )
            self.byok_masked_key_var.set(
                f"Kunci Tersimpan: {masked}  |  Mode: {mode_lbl} (lokal terisolasi)"
            )
        elif mode == PAYMENT_MODE_SANDBOX:
            self.byok_mode_badge_lbl.configure(
                bg=COLORS["primary_soft"],
                fg=COLORS["primary"],
                highlightbackground=COLORS["primary"],
            )
            self.byok_masked_key_var.set(
                f"Kunci Tersimpan: {masked}  |  Mode: {mode_lbl} (lokal terisolasi)"
            )
        else:
            self.byok_mode_badge_lbl.configure(
                bg=COLORS["mock_banner_bg"],
                fg=COLORS["mock_banner_fg"],
                highlightbackground=COLORS["border_ink"],
            )
            self.byok_masked_key_var.set(
                "Kunci Tersimpan: Belum diatur (Virtual Mock Mode aktif secara otomatis)"
            )

    def _sync_byok_to_runtime(self) -> None:
        """Menyinkronkan perubahan BYOK di active_config.json ke working_config, payment gateway, & layar kios."""
        latest_saved = load_active_config()
        if "payment_byok" in latest_saved:
            self.working_config["payment_byok"] = copy.deepcopy(latest_saved["payment_byok"])
        else:
            self.working_config.pop("payment_byok", None)
        self.payment.configure_from_config(self.working_config)
        self._refresh_byok_status_ui()
        if self.on_config_saved:
            self.on_config_saved(copy.deepcopy(latest_saved))

    def handle_save_byok_manual(self, show_dialogs: bool = True) -> Tuple[bool, str]:
        """Menyimpan Server Key BYOK dari input manual dan menyamarkan kembali kolom input."""
        raw_server = self.byok_server_input_var.get().strip()
        raw_client = self.byok_client_input_var.get().strip()
        ok, eff, msg = save_byok_credentials(
            raw_input_or_key=raw_server,
            client_key_override=raw_client,
            base_config=load_active_config(),
        )
        if ok:
            self.byok_server_input_var.set("")
            self.byok_client_input_var.set("")
            self._sync_byok_to_runtime()
            if show_dialogs:
                messagebox.showinfo(
                    "Kunci BYOK Tersimpan",
                    f"{msg}\nKunci hanya disimpan di konfigurasi lokal dan tidak dibagikan ke repositori.",
                    parent=self.window,
                )
        elif show_dialogs:
            messagebox.showwarning("Kunci API Tidak Valid", msg, parent=self.window)
        return ok, msg

    def handle_import_byok_txt(
        self,
        file_path: Optional[Union[str, Path]] = None,
        show_dialogs: bool = True,
    ) -> Tuple[bool, str]:
        """
        Membaca satu kali kunci API Midtrans dari berkas .txt pilihan pengguna
        tanpa menyalin berkas .txt ke dalam folder proyek maupun dist/.
        """
        chosen_path = file_path
        if chosen_path is None:
            selected = filedialog.askopenfilename(
                parent=self.window,
                title="Pilih Berkas Kunci API Midtrans (.txt)",
                filetypes=[("Berkas Teks Kunci API", "*.txt"), ("Semua Berkas", "*.*")],
            )
            if not selected:
                return False, "Impor berkas dibatalkan."
            chosen_path = selected

        ok, eff, msg = import_byok_from_txt_file(
            file_path=chosen_path,
            base_config=load_active_config(),
        )
        if ok:
            self.byok_server_input_var.set("")
            self.byok_client_input_var.set("")
            self._sync_byok_to_runtime()
            if show_dialogs:
                messagebox.showinfo(
                    "Impor Kunci API Berhasil",
                    f"{msg}\nBerkas .txt sumber tidak disalin ke proyek (Zero-Leak aman).",
                    parent=self.window,
                )
        elif show_dialogs:
            messagebox.showerror("Gagal Mengimpor Kunci API", msg, parent=self.window)
        return ok, msg

    def handle_reset_byok_to_mock(
        self,
        confirm: bool = True,
        show_dialogs: bool = True,
    ) -> Tuple[bool, str]:
        """Menghapus kredensial BYOK lokal dan mengembalikan kios ke Virtual Mock Mode."""
        if confirm and show_dialogs:
            proceed = messagebox.askyesno(
                "Reset ke Virtual Mock Mode",
                "Hapus kunci Midtrans lokal dan kembalikan pembayaran ke Virtual Mock Mode?",
                parent=self.window,
            )
            if not proceed:
                return False, "Reset dibatalkan."

        ok, _eff, msg = reset_byok_to_mock(base_config=load_active_config())
        if ok:
            self.byok_server_input_var.set("")
            self.byok_client_input_var.set("")
            self._sync_byok_to_runtime()
            if show_dialogs:
                messagebox.showinfo("Virtual Mock Mode Aktif", msg, parent=self.window)
        elif show_dialogs:
            messagebox.showerror("Gagal Mereset Mode Pembayaran", msg, parent=self.window)
        return ok, msg

    def _refresh_sync_status(self) -> None:
        st = self.sync_mgr.get_sync_status()
        mode = "Cloud Aktif" if st["cloud_active"] else ("Lokal Penuh (Offline-First)" if not st["has_cloud_database"] else "Cloud Offline")
        self.sync_info_var.set(
            f"Mode Sinkronisasi: {mode} | Antrean Belum Sinkron: {st['pending_orders_count']} order | "
            f"Sinkron Terakhir: {st['last_sync_time']} ({st['last_sync_status']})"
        )

    def _handle_sync_now(self) -> None:
        res = self.sync_mgr.sync_all()
        self._refresh_database_panel()
        if res.get("success"):
            messagebox.showinfo("Sinkronisasi", res.get("message", "Selesai."), parent=self.window)
        else:
            messagebox.showwarning("Sinkronisasi Tertunda", res.get("message", "Koneksi cloud offline."), parent=self.window)

    def close(self) -> None:
        """Menutup jendela Panel Admin secara rapi."""
        try:
            if self._scale_listener_ref in self.scale._weight_listeners:
                self.scale._weight_listeners.remove(self._scale_listener_ref)
        except Exception:
            pass
        try:
            self.window.destroy()
        except Exception:
            pass
