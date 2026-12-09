"""
CabangKiosk - Dynamic Touchscreen Customer Kiosk Application
Antarmuka layar sentuh pelanggan yang 100% digerakkan oleh konfigurasi aktif
(config/active_config.json / config/blank_template.json):
- Netral domain bisnis: seluruh teks, satuan, katalog, opsi tambahan, dan tarif dimuat dinamis.
- Mode Onboarding Ramah Awam bila konfigurasi masih berupa template kosong.
- Mendukung Virtual Mock Mode langsung dari layar (Simulasi Timbangan, Simulasi Bayar Lunas Instan,
  dan Pratinjau Struk Virtual) agar dapat didemonstrasikan tanpa perangkat fisik.
- Bersih dari query SQL langsung maupun pemanggilan serial port/spooler langsung (AGENTS.md).
"""

from __future__ import annotations

import copy
import logging
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from config.settings import settings
from config.template_manager import is_business_configured, load_active_config
from core.database import DatabaseManager, db
from core.order_service import OrderService, order_service
from core.pricing_engine import CalculationResult, format_currency, format_measurement
from core.receipt_builder import ReceiptBuilder, receipt_builder
from core.sync import SyncManager, sync_manager
from hardware.payment import PaymentGateway, payment_gateway
from hardware.printer import ThermalPrinter, printer_controller
from hardware.scale_reader import ScaleReader, scale_reader
from ui.admin_panel import AdminPanelWindow
from ui.components.dialogs import (
    AdminLoginDialog,
    MockScaleBar,
    QRDisplayWidget,
    ReceiptPreviewDialog,
)
from ui.components.theme import (
    COLORS,
    FONTS,
    ScrollableFrame,
    create_root_window,
    make_button,
    make_card,
    make_entry,
    make_frame,
    make_label,
)

logger = logging.getLogger("CabangKiosk.CustomerUI")


class CustomerKioskApp:
    """
    Aplikasi Utama Layar Sentuh Pelanggan CabangKiosk.
    Mengorkestrasi alur: Pilih Produk -> Ukur/Jumlah -> Konfirmasi -> Bayar -> Struk Selesai,
    terhubung sepenuhnya ke config/, core/, dan hardware/.
    """

    STEP_CATALOG = 1
    STEP_MEASUREMENT = 2
    STEP_CONFIRM = 3
    STEP_PAYMENT = 4
    STEP_SUCCESS = 5

    def __init__(
        self,
        root: Optional[tk.Tk] = None,
        db_manager: Optional[DatabaseManager] = None,
        order_svc: Optional[OrderService] = None,
        sync_mgr: Optional[SyncManager] = None,
        scale: Optional[ScaleReader] = None,
        printer: Optional[ThermalPrinter] = None,
        payment: Optional[PaymentGateway] = None,
        auto_start_scale: bool = True,
    ):
        self.db = db_manager or db
        self.order_svc = order_svc or order_service
        self.sync_mgr = sync_mgr or sync_manager
        self.scale = scale or scale_reader
        self.printer = printer or printer_controller
        self.payment = payment or payment_gateway

        self.active_config: Dict[str, Any] = load_active_config()
        receipt_builder.config = copy.deepcopy(self.active_config)
        self._apply_hardware_config(self.active_config)

        self.root = root or create_root_window(title=self._get_window_title(), geometry="1160x720")
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        # State Transaksi Aktif
        self.current_step: int = self.STEP_CATALOG
        self.selected_item_id: Optional[str] = None
        self.selected_addon_ids: List[str] = []
        self.measurement_value: float = self._get_default_measurement()
        self.last_calc: Optional[CalculationResult] = None
        self.customer_phone_var = tk.StringVar(value="")
        self.customer_name_var = tk.StringVar(value="")
        self.customer_notes_var = tk.StringVar(value="")
        self.payment_method_var = tk.StringVar(value="QRIS")

        self.active_order: Optional[Dict[str, Any]] = None
        self.active_charge: Optional[Dict[str, Any]] = None
        self.last_print_status_msg: str = ""

        # State Timer & Listener
        self._poll_job: Optional[str] = None
        self._countdown_job: Optional[str] = None
        self._countdown_seconds: int = 0
        self._admin_window: Optional[AdminPanelWindow] = None
        self._scale_listener_ref = self._on_scale_weight_update

        # Variabel Tampilan Header & Langkah
        self.biz_title_var = tk.StringVar()
        self.biz_tagline_var = tk.StringVar()
        self.mode_badge_var = tk.StringVar()
        self.scale_display_var = tk.StringVar(value="0.00")
        self.scale_status_var = tk.StringVar(value="-")
        self.price_total_var = tk.StringVar(value="Rp 0")
        self.price_breakdown_var = tk.StringVar(value="")
        self.payment_status_var = tk.StringVar(value="Menunggu pembayaran...")
        self.countdown_var = tk.StringVar(value="")

        self._build_shell()
        self._update_header()
        self.render_current_step()

        # Mulai pembaca timbangan di latar belakang
        self.scale.add_weight_listener(self._scale_listener_ref)
        if auto_start_scale:
            self.scale.start()

    # =========================================================================
    # Helper Konfigurasi Dinamis
    # =========================================================================
    def _apply_hardware_config(self, cfg: Dict[str, Any]) -> None:
        """Menerapkan pengaturan printer & serial dari konfigurasi aktif melalui lapisan hardware/."""
        sys_cfg = cfg.get("system_settings", {})
        try:
            self.printer.configure_printer(
                printer_name=str(sys_cfg.get("printer_name", "auto")),
                paper_width_mm=int(sys_cfg.get("paper_width_mm", 58)),
            )
        except Exception:
            pass
        try:
            self.scale.configure_serial(
                port=str(sys_cfg.get("scale_port", settings.scale_port)),
                baudrate=int(sys_cfg.get("scale_baudrate", settings.scale_baudrate)),
            )
        except Exception:
            pass
        try:
            self.payment.configure_from_config(cfg)
        except Exception:
            pass

    def _get_window_title(self) -> str:
        biz_name = self.active_config.get("business", {}).get("name", "").strip()
        if biz_name and is_business_configured(self.active_config):
            return f"CabangKiosk — Kios Mandiri (Usaha: {biz_name})"
        return "CabangKiosk — Kios Mandiri (Template Kosong)"

    def _get_unit_settings(self) -> Dict[str, Any]:
        return self.active_config.get("unit_settings", {})

    def _get_ui_labels(self) -> Dict[str, Any]:
        return self.active_config.get("ui_labels", {})

    def _get_system_settings(self) -> Dict[str, Any]:
        return self.active_config.get("system_settings", {})

    def _get_default_measurement(self) -> float:
        unit = self._get_unit_settings()
        return max(0.01, float(unit.get("min_measurement", 1.0)))

    def _is_mock_ui_enabled(self) -> bool:
        return bool(settings.is_mock_mode or self._get_system_settings().get("enable_mock_hardware", True))

    def _format_measurement(self, value: float) -> str:
        unit = self._get_unit_settings()
        prec = int(unit.get("precision", 0))
        lbl = unit.get("unit_label", "Item")
        if prec <= 0:
            return f"{int(round(value))} {lbl}"
        return f"{value:.{prec}f} {lbl}"

    def _get_active_catalog(self) -> List[Dict[str, Any]]:
        return [
            item
            for item in self.active_config.get("catalog", [])
            if isinstance(item, dict) and item.get("is_active", True)
        ]

    def _get_active_addons(self) -> List[Dict[str, Any]]:
        return [
            ad
            for ad in self.active_config.get("addons", [])
            if isinstance(ad, dict) and ad.get("is_active", True)
        ]

    def _get_selected_item(self) -> Optional[Dict[str, Any]]:
        for item in self._get_active_catalog():
            if item.get("id") == self.selected_item_id:
                return item
        return None

    def _uses_scale_for_current_item(self) -> bool:
        unit_req = bool(self._get_unit_settings().get("requires_scale", False))
        item = self._get_selected_item()
        item_weight = bool(item and str(item.get("pricing_type", "")).lower() == "weight")
        return unit_req or item_weight

    # =========================================================================
    # Kerangka Layout Utama (Top Bar, Stepper, Konten Dinamis)
    # =========================================================================
    def _build_shell(self) -> None:
        # 1. Top Navigation Bar
        self.top_bar = make_frame(self.root, bg=COLORS["bg_dark"], padx=22, pady=14)
        self.top_bar.pack(fill="x")

        brand_box = make_frame(self.top_bar, bg=COLORS["bg_dark"])
        brand_box.pack(side="left", fill="x", expand=True)
        make_label(
            brand_box,
            "",
            "title",
            COLORS["text_inverse"],
            bg=COLORS["bg_dark"],
            textvariable=self.biz_title_var,
        ).pack(anchor="w")
        make_label(
            brand_box,
            "",
            "small",
            "#C8D6EA",
            bg=COLORS["bg_dark"],
            textvariable=self.biz_tagline_var,
        ).pack(anchor="w", pady=(2, 0))

        right_actions = make_frame(self.top_bar, bg=COLORS["bg_dark"])
        right_actions.pack(side="right")

        self.mode_badge_lbl = tk.Label(
            right_actions,
            textvariable=self.mode_badge_var,
            font=FONTS["small_bold"],
            padx=12,
            pady=6,
            relief="flat",
            highlightthickness=2,
            highlightbackground=COLORS["border_ink"],
        )
        self.mode_badge_lbl.pack(side="left", padx=(0, 12))

        make_button(
            right_actions,
            "Panel Admin",
            command=self.open_admin_panel_with_auth,
            variant="secondary",
            font_key="small_bold",
            padx=14,
            pady=7,
        ).pack(side="right")

        # 2. Stepper Bar (Pola Route Steps Wayfind: sel persegi berbingkai 2px)
        self.stepper_bar = make_frame(
            self.root,
            bg=COLORS["bg_surface"],
            border_color=COLORS["border_ink"],
            border_width=2,
            padx=18,
            pady=10,
        )
        self.stepper_bar.pack(fill="x")

        self.step_labels: Dict[int, tk.Label] = {}
        step_titles = [
            (self.STEP_CATALOG, "1. Pilih Item"),
            (self.STEP_MEASUREMENT, "2. Jumlah / Berat"),
            (self.STEP_CONFIRM, "3. Konfirmasi"),
            (self.STEP_PAYMENT, "4. Pembayaran"),
            (self.STEP_SUCCESS, "5. Struk Selesai"),
        ]
        for idx, (step_num, text) in enumerate(step_titles):
            lbl = tk.Label(
                self.stepper_bar,
                text=text,
                font=FONTS["small_bold"],
                padx=12,
                pady=6,
                relief="flat",
                highlightthickness=2,
                highlightbackground=COLORS["border"],
            )
            lbl.pack(side="left", padx=(0 if idx == 0 else 8, 0))
            self.step_labels[step_num] = lbl

        # 3. Area Konten Utama
        self.content_area = make_frame(self.root, bg=COLORS["bg_app"])
        self.content_area.pack(fill="both", expand=True, padx=18, pady=14)

    def _update_header(self) -> None:
        biz = self.active_config.get("business", {})
        name = biz.get("name", "").strip()
        tagline = biz.get("tagline", "").strip()

        self.root.title(self._get_window_title())
        self.biz_title_var.set(name if name else "CabangKiosk")
        self.biz_tagline_var.set(tagline if tagline else "Kios Layanan Mandiri Netral & Fleksibel")

        if not self.payment.is_mock and self.payment.payment_mode == "production":
            self.mode_badge_var.set("Midtrans Production")
            self.mode_badge_lbl.configure(
                bg=COLORS["success_soft"],
                fg=COLORS["success"],
                highlightbackground=COLORS["success"],
            )
        elif not self.payment.is_mock and self.payment.payment_mode == "sandbox":
            self.mode_badge_var.set("Midtrans Sandbox")
            self.mode_badge_lbl.configure(
                bg=COLORS["primary_soft"],
                fg=COLORS["primary"],
                highlightbackground=COLORS["primary"],
            )
        elif self._is_mock_ui_enabled() or self.payment.is_mock:
            self.mode_badge_var.set("Virtual Mock Mode")
            self.mode_badge_lbl.configure(
                bg=COLORS["mock_banner_bg"],
                fg=COLORS["mock_banner_fg"],
                highlightbackground=COLORS["amber_figure"],
            )
        else:
            self.mode_badge_var.set("Mode Produksi")
            self.mode_badge_lbl.configure(
                bg=COLORS["success_soft"],
                fg=COLORS["success"],
                highlightbackground=COLORS["success"],
            )

    def _update_stepper_highlight(self) -> None:
        configured = is_business_configured(self.active_config)
        for step_num, lbl in self.step_labels.items():
            if not configured:
                lbl.configure(
                    bg=COLORS["bg_subtle"],
                    fg=COLORS["text_muted"],
                    highlightbackground=COLORS["border"],
                )
            elif step_num == self.current_step:
                lbl.configure(
                    bg=COLORS["primary"],
                    fg=COLORS["text_inverse"],
                    highlightbackground=COLORS["border_ink"],
                )
            elif step_num < self.current_step:
                lbl.configure(
                    bg=COLORS["success_soft"],
                    fg=COLORS["success"],
                    highlightbackground=COLORS["success"],
                )
            else:
                lbl.configure(
                    bg=COLORS["bg_subtle"],
                    fg=COLORS["text_secondary"],
                    highlightbackground=COLORS["border"],
                )

    def _clear_content_area(self) -> None:
        for child in self.content_area.winfo_children():
            child.destroy()

    # =========================================================================
    # Navigasi & Render Layar Berdasarkan Langkah
    # =========================================================================
    def reload_config(self, new_config: Optional[Dict[str, Any]] = None) -> None:
        """Memuat ulang konfigurasi aktif secara langsung (dipanggil saat Admin menyimpan/reset)."""
        self.active_config = copy.deepcopy(new_config) if new_config is not None else load_active_config()
        receipt_builder.config = copy.deepcopy(self.active_config)
        self._apply_hardware_config(self.active_config)
        self._update_header()
        self.reset_transaction_flow()

    def reset_transaction_flow(self) -> None:
        """Mereset sesi transaksi pelanggan kembali ke awal secara aman."""
        self._cancel_timers()
        self.current_step = self.STEP_CATALOG
        self.selected_item_id = None
        self.selected_addon_ids = []
        self.measurement_value = self._get_default_measurement()
        self.last_calc = None
        self.customer_phone_var.set("")
        self.customer_name_var.set("")
        self.customer_notes_var.set("")
        self.payment_method_var.set("QRIS")
        self.active_order = None
        self.active_charge = None
        self.last_print_status_msg = ""
        self.render_current_step()

    def render_current_step(self) -> None:
        """Merender layar aktif sesuai status konfigurasi dan langkah transaksi."""
        self._clear_content_area()
        self._update_stepper_highlight()

        if not is_business_configured(self.active_config):
            self._render_unconfigured_onboarding()
            return

        if self.current_step == self.STEP_CATALOG:
            self._render_step_catalog()
        elif self.current_step == self.STEP_MEASUREMENT:
            self._render_step_measurement()
        elif self.current_step == self.STEP_CONFIRM:
            self._render_step_confirm()
        elif self.current_step == self.STEP_PAYMENT:
            self._render_step_payment()
        elif self.current_step == self.STEP_SUCCESS:
            self._render_step_success()

    # =========================================================================
    # Layar Onboarding Template Kosong (Ramah Pengguna Awam)
    # =========================================================================
    def _render_unconfigured_onboarding(self) -> None:
        card = make_card(self.content_area, padx=32, pady=30)
        card.pack(expand=True, fill="both", padx=80, pady=30)

        make_label(
            card,
            "Selamat Datang di CabangKiosk",
            "hero",
            COLORS["primary"],
            anchor="center",
        ).pack(pady=(18, 6))

        make_label(
            card,
            "Kios sedang berada dalam Mode Template Kosong dan siap disesuaikan untuk jenis usaha apa pun.",
            "subtitle",
            COLORS["text_primary"],
            anchor="center",
            wraplength=760,
            justify="center",
        ).pack(pady=(0, 18))

        guide_box = make_frame(
            card,
            bg=COLORS["bg_app"],
            border_color=COLORS["border"],
            border_width=1,
            padx=22,
            pady=16,
        )
        guide_box.pack(fill="x", padx=40, pady=(0, 24))

        steps_text = [
            "1. Isi Nama Usaha & label teks layar pada Tab 1 (Identitas & Teks Layar).",
            "2. Tentukan satuan usaha Anda (misal: Item, Pcs, Pack, Porsi, Kg) dan opsi timbangan pada Tab 2.",
            "3. Tambahkan minimal 1 produk atau layanan beserta tarifnya pada Tab 3, lalu klik Simpan.",
        ]
        make_label(guide_box, "Panduan Cepat 3 Langkah (Tanpa Edit Kode / JSON):", "body_bold", bg=COLORS["bg_app"]).pack(
            anchor="w", pady=(0, 8)
        )
        for line in steps_text:
            make_label(guide_box, line, "body", COLORS["text_secondary"], bg=COLORS["bg_app"]).pack(anchor="w", pady=3)

        make_button(
            card,
            "Buka Wizard Setup Usaha (Panel Admin)",
            command=self.open_admin_panel_with_auth,
            variant="primary",
            font_key="subtitle",
            padx=26,
            pady=14,
        ).pack(pady=(4, 8))

        make_label(
            card,
            "Khusus pemilik / operator: tekan tombol di atas untuk masuk ke Panel Admin.",
            "small",
            COLORS["text_secondary"],
            anchor="center",
        ).pack(pady=(6, 0))

    # =========================================================================
    # Langkah 1: Pilih Produk / Layanan & Opsi Tambahan
    # =========================================================================
    def _render_step_catalog(self) -> None:
        labels = self._get_ui_labels()
        unit_lbl = self._get_unit_settings().get("unit_label", "Item")
        catalog = self._get_active_catalog()
        addons = self._get_active_addons()

        # Banner sambutan dinamis
        hero = make_frame(self.content_area, bg=COLORS["bg_app"])
        hero.pack(side="top", fill="x", pady=(0, 12))
        make_label(hero, labels.get("welcome_title", "Selamat Datang"), "hero", COLORS["text_primary"]).pack(anchor="w")
        make_label(
            hero,
            labels.get("welcome_subtitle", "Silakan pilih layanan atau produk Anda"),
            "body",
            COLORS["text_secondary"],
        ).pack(anchor="w", pady=(2, 0))

        # Footer Langkah 1 (dipack side="bottom" SEBELUM body agar tombol Lanjut selalu terlihat!)
        footer = make_frame(self.content_area, bg=COLORS["bg_app"])
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        make_button(
            footer,
            "Lanjut ke Pengukuran / Jumlah  ->",
            command=self.go_to_measurement_step,
            variant="primary",
            font_key="subtitle",
            padx=24,
            pady=12,
        ).pack(side="right")

        body = make_frame(self.content_area, bg=COLORS["bg_app"])
        body.pack(side="top", fill="both", expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2 if addons else 0)
        body.rowconfigure(0, weight=1)

        # Panel Kiri: Grid Kartu Katalog
        cat_panel = make_card(body, padx=16, pady=14)
        cat_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 10 if addons else 0))

        make_label(cat_panel, labels.get("item_select_prompt", "Pilih Produk / Layanan"), "subtitle").pack(
            anchor="w", pady=(0, 10)
        )

        scroll = ScrollableFrame(cat_panel, bg=COLORS["bg_surface"])
        scroll.pack(fill="both", expand=True)
        grid_container = scroll.inner
        grid_container.columnconfigure(0, weight=1)
        grid_container.columnconfigure(1, weight=1)

        self._item_cards: Dict[str, tk.Frame] = {}
        for idx, item in enumerate(catalog):
            r, c = divmod(idx, 2)
            item_id = item["id"]
            is_sel = item_id == self.selected_item_id

            card = make_frame(
                grid_container,
                bg=COLORS["primary_soft"] if is_sel else COLORS["bg_app"],
                border_color=COLORS["primary"] if is_sel else COLORS["border"],
                border_width=2 if is_sel else 1,
                padx=14,
                pady=12,
            )
            card.grid(row=r, column=c, sticky="nsew", padx=6, pady=6)
            self._item_cards[item_id] = card

            ptype = str(item.get("pricing_type", "quantity")).lower()
            price_val = float(item.get("price_per_unit", 0))
            if ptype == "flat":
                price_caption = f"{format_currency(price_val)} (Tarif Tetap)"
            elif ptype == "tiered":
                price_caption = "Tarif Bertingkat"
            else:
                price_caption = f"{format_currency(price_val)} / {unit_lbl}"

            make_label(card, item.get("name", item_id), "subtitle", COLORS["text_primary"], bg=card.cget("bg")).pack(
                anchor="w"
            )
            make_label(card, price_caption, "body_bold", COLORS["primary"], bg=card.cget("bg")).pack(
                anchor="w", pady=(4, 2)
            )
            min_p = float(item.get("min_order_price", 0))
            if min_p > 0:
                make_label(
                    card,
                    f"Minimal order: {format_currency(min_p)}",
                    "small",
                    COLORS["text_secondary"],
                    bg=card.cget("bg"),
                ).pack(anchor="w")

            btn_txt = "Terpilih" if is_sel else "Pilih Item Ini"
            btn_var = "primary" if is_sel else "secondary"
            make_button(
                card,
                btn_txt,
                command=lambda iid=item_id: self.select_catalog_item(iid),
                variant=btn_var,
                font_key="small_bold",
                pady=6,
            ).pack(fill="x", pady=(10, 0))

            # Buat seluruh kartu ikut dapat diklik agar nyaman di layar sentuh
            card.bind("<Button-1>", lambda _e, iid=item_id: self.select_catalog_item(iid))
            for child in card.winfo_children():
                if not isinstance(child, tk.Button):
                    child.bind("<Button-1>", lambda _e, iid=item_id: self.select_catalog_item(iid))

        # Panel Kanan: Opsi Tambahan (Addons) jika ada
        if addons:
            addon_panel = make_card(body, padx=16, pady=14)
            addon_panel.grid(row=0, column=1, sticky="nsew")
            make_label(addon_panel, "Opsi Tambahan (Opsional)", "subtitle").pack(anchor="w", pady=(0, 8))
            make_label(
                addon_panel,
                "Sentuh opsi di bawah bila ingin menambahkan pilihan ekstra pada pesanan Anda.",
                "small",
                COLORS["text_secondary"],
                wraplength=300,
            ).pack(anchor="w", pady=(0, 10))

            self._addon_check_vars: Dict[str, tk.BooleanVar] = {}
            for ad in addons:
                ad_id = ad["id"]
                var = tk.BooleanVar(value=(ad_id in self.selected_addon_ids))
                self._addon_check_vars[ad_id] = var
                extra_txt = format_currency(float(ad.get("extra_price", 0)))
                suffix = f"/ {unit_lbl}" if ad.get("price_type") == "per_unit" else "tetap"

                row = make_frame(
                    addon_panel,
                    bg=COLORS["bg_app"],
                    border_color=COLORS["border"],
                    border_width=1,
                    padx=10,
                    pady=8,
                )
                row.pack(fill="x", pady=4)
                tk.Checkbutton(
                    row,
                    text=f"{ad.get('name', ad_id)}  (+{extra_txt} {suffix})",
                    variable=var,
                    command=self._sync_selected_addons,
                    bg=COLORS["bg_app"],
                    fg=COLORS["text_primary"],
                    activebackground=COLORS["bg_app"],
                    font=FONTS["body"],
                    anchor="w",
                ).pack(fill="x")

    def select_catalog_item(self, item_id: str) -> None:
        """Memilih item katalog dan menyegarkan tampilan kartu pilihan."""
        self.selected_item_id = item_id
        self.render_current_step()

    def _sync_selected_addons(self) -> None:
        if hasattr(self, "_addon_check_vars"):
            self.selected_addon_ids = [ad_id for ad_id, var in self._addon_check_vars.items() if var.get()]

    def go_to_measurement_step(self) -> None:
        if not self.selected_item_id:
            catalog = self._get_active_catalog()
            if len(catalog) == 1:
                self.selected_item_id = catalog[0]["id"]
            elif catalog:
                messagebox.showinfo("Pilih Item", "Silakan pilih salah satu produk/layanan terlebih dahulu.", parent=self.root)
                return
            else:
                return

        # Sesuaikan nilai pengukuran awal sesuai minimum item/satuan
        item = self._get_selected_item() or {}
        min_item_meas = float(item.get("min_measurement", 0.0))
        min_unit_meas = self._get_default_measurement()
        if self._uses_scale_for_current_item():
            current_w = self.scale.get_weight()
            self.measurement_value = current_w if current_w > 0 else max(min_item_meas, min_unit_meas)
        else:
            self.measurement_value = max(min_item_meas, min_unit_meas)

        self.current_step = self.STEP_MEASUREMENT
        self.render_current_step()

    # =========================================================================
    # Langkah 2: Pengukuran / Jumlah + Simulasi Timbangan + Estimasi Harga
    # =========================================================================
    def _render_step_measurement(self) -> None:
        labels = self._get_ui_labels()
        unit = self._get_unit_settings()
        unit_lbl = unit.get("unit_label", "Item")
        step_val = max(0.01, float(unit.get("step_measurement", 1.0)))
        item = self._get_selected_item() or {}
        uses_scale = self._uses_scale_for_current_item()

        make_label(
            self.content_area,
            labels.get("measurement_prompt", "Tentukan Jumlah / Berat"),
            "hero",
            COLORS["text_primary"],
        ).pack(side="top", anchor="w", pady=(0, 10))

        # Footer Navigasi Langkah 2 (dipack side="bottom" sebelum split agar selalu terlihat!)
        footer = make_frame(self.content_area, bg=COLORS["bg_app"])
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        make_button(
            footer,
            "<-  Kembali Pilih Item",
            command=self._back_to_catalog,
            variant="secondary",
            font_key="body_bold",
            padx=18,
            pady=12,
        ).pack(side="left")
        make_button(
            footer,
            "Lanjut ke Konfirmasi  ->",
            command=self.go_to_confirm_step,
            variant="primary",
            font_key="subtitle",
            padx=24,
            pady=12,
        ).pack(side="right")

        split = make_frame(self.content_area, bg=COLORS["bg_app"])
        split.pack(side="top", fill="both", expand=True)
        split.columnconfigure(0, weight=3)
        split.columnconfigure(1, weight=2)
        split.rowconfigure(0, weight=1)

        # ---- KIRI: Panel Input Berat (Timbangan) atau Stepper Kuantitas ----
        left_card = make_card(split, padx=20, pady=18)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        make_label(left_card, f"Item Terpilih: {item.get('name', '-')}", "subtitle", COLORS["primary"]).pack(
            anchor="w", pady=(0, 10)
        )

        if uses_scale:
            # Tampilan Timbangan Digital bergaya Wayfind Ink Plate (angka amber di atas tinta gelap)
            screen = make_frame(
                left_card,
                bg=COLORS["bg_dark"],
                border_color=COLORS["border_ink"],
                border_width=2,
                padx=20,
                pady=18,
            )
            screen.pack(fill="x", pady=(0, 12))
            make_label(
                screen,
                "",
                "weight_lg",
                COLORS["amber_figure"],
                bg=COLORS["bg_dark"],
                anchor="center",
                textvariable=self.scale_display_var,
            ).pack(fill="x")
            make_label(
                screen,
                "",
                "small_bold",
                "#C8D6EA",
                bg=COLORS["bg_dark"],
                anchor="center",
                justify="center",
                wraplength=460,
                textvariable=self.scale_status_var,
            ).pack(fill="x", pady=(4, 0))

            ctrl_row = make_frame(left_card, bg=COLORS["bg_surface"])
            ctrl_row.pack(fill="x", pady=(0, 10))
            make_button(
                ctrl_row,
                f"- {step_val}",
                command=lambda: self.adjust_measurement(-step_val),
                variant="secondary",
                font_key="subtitle",
                pady=10,
            ).pack(side="left", fill="x", expand=True, padx=(0, 4))
            make_button(
                ctrl_row,
                "Tara (Nolkan)",
                command=self._handle_kiosk_tare,
                variant="warning",
                font_key="body_bold",
                pady=10,
            ).pack(side="left", fill="x", expand=True, padx=4)
            make_button(
                ctrl_row,
                f"+ {step_val}",
                command=lambda: self.adjust_measurement(step_val),
                variant="secondary",
                font_key="subtitle",
                pady=10,
            ).pack(side="right", fill="x", expand=True, padx=(4, 0))

            if self._is_mock_ui_enabled():
                is_weight_item = str(item.get("pricing_type", "")).lower() == "weight"
                unit_prec = int(unit.get("precision", 0))
                mock_prec = max(2, unit_prec) if is_weight_item else unit_prec
                mock_unit_lbl = unit_lbl if (mock_prec > 0 or not is_weight_item) else "Kg"
                self.kiosk_mock_scale_bar = MockScaleBar(
                    left_card,
                    reader=self.scale,
                    unit_label=mock_unit_lbl,
                    precision=mock_prec,
                    on_weight_changed=self._on_mock_scale_adjusted,
                )
                self.kiosk_mock_scale_bar.pack(fill="x", pady=(8, 0))
        else:
            # Tampilan Stepper Kuantitas / Satuan Layar Sentuh Besar
            screen = make_frame(
                left_card,
                bg=COLORS["bg_app"],
                border_color=COLORS["border"],
                border_width=1,
                padx=20,
                pady=14,
            )
            screen.pack(fill="x", pady=(6, 12))
            make_label(
                screen,
                "",
                "weight_lg",
                COLORS["primary"],
                bg=COLORS["bg_app"],
                anchor="center",
                textvariable=self.scale_display_var,
            ).pack(fill="x")

            stepper_row = make_frame(left_card, bg=COLORS["bg_surface"])
            stepper_row.pack(fill="x", pady=(0, 10))
            make_button(
                stepper_row,
                f"  - {step_val:g}  ",
                command=lambda: self.adjust_measurement(-step_val),
                variant="secondary",
                font_key="title",
                pady=10,
            ).pack(side="left", fill="x", expand=True, padx=(0, 8))
            make_button(
                stepper_row,
                f"  + {step_val:g}  ",
                command=lambda: self.adjust_measurement(step_val),
                variant="primary",
                font_key="title",
                pady=10,
            ).pack(side="right", fill="x", expand=True, padx=(8, 0))

            quick_row = make_frame(left_card, bg=COLORS["bg_surface"])
            quick_row.pack(fill="x")
            make_label(quick_row, "Tambah Cepat:", "small_bold", COLORS["text_secondary"]).pack(side="left", padx=(0, 8))
            for mult in (1, 2, 5):
                delta = step_val * mult
                make_button(
                    quick_row,
                    f"+{delta:g}",
                    command=lambda d=delta: self.adjust_measurement(d),
                    variant="ghost",
                    font_key="body_bold",
                    padx=12,
                    pady=6,
                ).pack(side="left", padx=4)

        # ---- KANAN: Kartu Estimasi Harga Real-Time (PricingEngine) ----
        right_card = make_card(split, padx=20, pady=18)
        right_card.grid(row=0, column=1, sticky="nsew")

        make_label(right_card, "Rincian Estimasi Biaya", "subtitle").pack(side="top", anchor="w", pady=(0, 10))

        # Pack total_box (side="bottom") SEBELUM breakdown agar tidak pernah terjepit
        total_box = make_frame(
            right_card,
            bg=COLORS["bg_dark"],
            border_color=COLORS["border_ink"],
            border_width=2,
            padx=16,
            pady=14,
        )
        total_box.pack(side="bottom", fill="x", pady=(12, 0))
        make_label(total_box, "Estimasi total akhir", "small_bold", "#C8D6EA", bg=COLORS["bg_dark"]).pack(
            anchor="w"
        )
        make_label(
            total_box,
            "",
            "price_lg",
            COLORS["amber_figure"],
            bg=COLORS["bg_dark"],
            textvariable=self.price_total_var,
        ).pack(anchor="w", pady=(2, 0))

        make_label(
            right_card,
            "",
            "body",
            COLORS["text_secondary"],
            justify="left",
            wraplength=360,
            textvariable=self.price_breakdown_var,
        ).pack(side="top", anchor="w", fill="x", pady=(0, 8))

        self.refresh_price_estimate()

    def _back_to_catalog(self) -> None:
        self.current_step = self.STEP_CATALOG
        self.render_current_step()

    def adjust_measurement(self, delta: float) -> None:
        """Menyesuaikan nilai pengukuran secara manual / tombol +/-."""
        min_meas = self._get_default_measurement()
        new_val = max(min_meas, round(self.measurement_value + float(delta), 3))
        self.measurement_value = new_val
        if self._uses_scale_for_current_item() and self._is_mock_ui_enabled():
            self.scale.reset_tare()
            self.scale.set_simulated_weight(new_val, is_stable=True)
        self.refresh_price_estimate()

    def _handle_kiosk_tare(self) -> None:
        self.scale.tare()
        self.measurement_value = 0.0
        self.refresh_price_estimate()

    def _on_mock_scale_adjusted(self, weight: float) -> None:
        self.measurement_value = max(0.0, float(weight))
        self.refresh_price_estimate()

    def _on_scale_weight_update(self, weight: float, _stable: bool) -> None:
        """Callback thread-safe dari hardware.scale_reader."""
        try:
            if self.root.winfo_exists():
                self.root.after(0, lambda w=weight: self._apply_live_scale_weight(w))
        except Exception:
            pass

    def _apply_live_scale_weight(self, weight: float) -> None:
        if self.current_step == self.STEP_MEASUREMENT and self._uses_scale_for_current_item():
            self.measurement_value = max(0.0, float(weight))
            self.refresh_price_estimate()

    def refresh_price_estimate(self) -> None:
        """Menghitung ulang harga via core.order_service (PricingEngine) dan memperbarui tampilan."""
        self.scale_display_var.set(self._format_measurement(self.measurement_value))
        if self._uses_scale_for_current_item():
            stable_str = "STABIL" if self.scale.is_stable else "MENIMBANG..."
            self.scale_status_var.set(
                f"Mode Timbangan: {self.scale.mode.upper()} | Status: {stable_str} | Kalibrasi: x{self.scale.scale_multiplier:.4f}"
            )

        if not self.selected_item_id:
            return

        ok, calc_res, msg = self.order_svc.calculate_order_price(
            item_id=self.selected_item_id,
            measurement=self.measurement_value,
            selected_addon_ids=self.selected_addon_ids,
        )
        if ok and calc_res:
            self.last_calc = calc_res
            self.price_total_var.set(calc_res.formatted_final_total)
            self.price_breakdown_var.set("\n".join(calc_res.breakdown_lines))
        else:
            self.last_calc = None
            self.price_total_var.set("Rp 0")
            self.price_breakdown_var.set(msg)

    def go_to_confirm_step(self) -> None:
        min_meas = self._get_default_measurement()
        if self.measurement_value < min_meas:
            messagebox.showwarning(
                "Pengukuran Belum Mencukupi",
                f"Nilai minimum pengukuran adalah {self._format_measurement(min_meas)}.",
                parent=self.root,
            )
            return
        self.refresh_price_estimate()
        if not self.last_calc:
            messagebox.showerror("Gagal Menghitung Harga", "Pastikan item dan pengukuran valid.", parent=self.root)
            return
        self.current_step = self.STEP_CONFIRM
        self.render_current_step()

    # =========================================================================
    # Langkah 3: Data Pelanggan & Konfirmasi Pesanan
    # =========================================================================
    def _render_step_confirm(self) -> None:
        labels = self._get_ui_labels()
        make_label(
            self.content_area,
            labels.get("confirmation_prompt", "Periksa Rincian Pesanan Anda"),
            "hero",
            COLORS["text_primary"],
        ).pack(side="top", anchor="w", pady=(0, 10))

        footer = make_frame(self.content_area, bg=COLORS["bg_app"])
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        make_button(
            footer,
            "<-  Ubah Jumlah / Berat",
            command=self._back_to_measurement,
            variant="secondary",
            font_key="body_bold",
            padx=18,
            pady=12,
        ).pack(side="left")
        make_button(
            footer,
            "Proses Pesanan & Lanjut Bayar  ->",
            command=self.submit_order_and_go_to_payment,
            variant="success",
            font_key="subtitle",
            padx=24,
            pady=12,
        ).pack(side="right")

        split = make_frame(self.content_area, bg=COLORS["bg_app"])
        split.pack(side="top", fill="both", expand=True)
        split.columnconfigure(0, weight=1)
        split.columnconfigure(1, weight=1)
        split.rowconfigure(0, weight=1)

        # ---- KIRI: Form Identitas Pelanggan & Metode Bayar ----
        left_card = make_card(split, padx=18, pady=14)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        make_label(left_card, "Identitas Pelanggan", "subtitle").pack(anchor="w", pady=(0, 6))

        make_label(left_card, "Nomor HP / WhatsApp (Wajib)", "small_bold").pack(anchor="w")
        phone_row = make_frame(left_card, bg=COLORS["bg_surface"])
        phone_row.pack(fill="x", pady=(2, 8))
        ent_phone = make_entry(phone_row, textvariable=self.customer_phone_var, width=24)
        ent_phone.pack(side="left", fill="x", expand=True, ipady=5)
        ent_phone.bind("<FocusOut>", lambda _e: self._lookup_existing_customer())
        make_button(
            phone_row,
            "Cari Pelanggan",
            command=self._lookup_existing_customer,
            variant="secondary",
            font_key="small_bold",
            padx=12,
            pady=5,
        ).pack(side="right", padx=(8, 0))

        make_label(left_card, "Nama Pelanggan", "small_bold").pack(anchor="w")
        make_entry(left_card, textvariable=self.customer_name_var, width=32).pack(fill="x", pady=(2, 8), ipady=5)

        make_label(left_card, "Catatan Pesanan (Opsional)", "small_bold").pack(anchor="w")
        make_entry(left_card, textvariable=self.customer_notes_var, width=32).pack(fill="x", pady=(2, 10), ipady=5)

        make_label(left_card, "Pilih Metode Pembayaran", "subtitle").pack(anchor="w", pady=(2, 6))
        pay_row = make_frame(left_card, bg=COLORS["bg_surface"])
        pay_row.pack(fill="x")
        self._payment_option_buttons: Dict[str, tk.Button] = {}
        self._payment_option_labels = {
            "QRIS": "QRIS (Scan Digital / Mock)",
            "CASH": "Tunai di Kasir",
        }
        for method_code, method_lbl in self._payment_option_labels.items():
            btn = tk.Button(
                pay_row,
                text=method_lbl,
                command=lambda mc=method_code: self._select_payment_method(mc),
                font=FONTS["body_bold"],
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=12,
                pady=10,
            )
            btn.pack(side="left", fill="x", expand=True, padx=4)
            self._payment_option_buttons[method_code] = btn
        self._refresh_payment_method_buttons()

        # ---- KANAN: Ringkasan Pesanan ----
        right_card = make_card(split, padx=20, pady=18)
        right_card.grid(row=0, column=1, sticky="nsew")

        make_label(right_card, "Ringkasan Pesanan", "subtitle").pack(side="top", anchor="w", pady=(0, 10))
        calc = self.last_calc
        if calc:
            # Pack total_box (side="bottom") SEBELUM breakdown agar selalu utuh
            total_box = make_frame(
                right_card,
                bg=COLORS["success_soft"],
                border_color=COLORS["success"],
                border_width=2,
                padx=16,
                pady=14,
            )
            total_box.pack(side="bottom", fill="x", pady=(12, 0))
            make_label(total_box, "Total yang Harus Dibayar", "small_bold", COLORS["success"], bg=COLORS["success_soft"]).pack(
                anchor="w"
            )
            make_label(
                total_box,
                calc.formatted_final_total,
                "price_lg",
                COLORS["success"],
                bg=COLORS["success_soft"],
            ).pack(anchor="w", pady=(2, 0))

            for line in calc.breakdown_lines:
                make_label(right_card, line, "body", COLORS["text_primary"], wraplength=440).pack(
                    side="top", anchor="w", pady=3
                )

    def _select_payment_method(self, method_code: str) -> None:
        """Memilih metode pembayaran dan memperbarui sorotan visual kontras tinggi."""
        self.payment_method_var.set(method_code)
        self._refresh_payment_method_buttons()

    def _refresh_payment_method_buttons(self) -> None:
        if not hasattr(self, "_payment_option_buttons"):
            return
        current = self.payment_method_var.get()
        for code, btn in self._payment_option_buttons.items():
            base_lbl = self._payment_option_labels.get(code, code)
            if code == current:
                btn.configure(
                    text=f"[Terpilih] {base_lbl}",
                    bg=COLORS["primary"],
                    fg=COLORS["text_inverse"],
                    activebackground=COLORS["primary_hover"],
                    activeforeground=COLORS["text_inverse"],
                    highlightthickness=2,
                    highlightbackground=COLORS["primary_hover"],
                )
            else:
                btn.configure(
                    text=base_lbl,
                    bg=COLORS["bg_surface"],
                    fg=COLORS["text_secondary"],
                    activebackground=COLORS["bg_subtle"],
                    activeforeground=COLORS["text_primary"],
                    highlightthickness=1,
                    highlightbackground=COLORS["border"],
                )

    def _lookup_existing_customer(self) -> None:
        phone = self.customer_phone_var.get().strip()
        if len(phone) < 4:
            return
        existing = self.db.get_customer_by_phone(phone)
        if existing and not self.customer_name_var.get().strip():
            self.customer_name_var.set(existing.get("name", ""))

    def _back_to_measurement(self) -> None:
        self.current_step = self.STEP_MEASUREMENT
        self.render_current_step()

    def submit_order_and_go_to_payment(self, show_dialogs: bool = True) -> Tuple[bool, str]:
        """Membuat order PENDING lewat core.order_service dan memproses pembayaran."""
        if not self.selected_item_id:
            return False, "Item belum dipilih."

        ok, order, msg = self.order_svc.create_pending_order(
            customer_phone=self.customer_phone_var.get(),
            customer_name=self.customer_name_var.get(),
            item_id=self.selected_item_id,
            measurement=self.measurement_value,
            selected_addon_ids=self.selected_addon_ids,
            payment_method=self.payment_method_var.get(),
            notes=self.customer_notes_var.get().strip() or None,
        )
        if not ok or not order:
            if show_dialogs:
                messagebox.showwarning("Data Belum Lengkap", msg, parent=self.root)
            return False, msg

        self.active_order = order
        self.active_charge = None

        if order["payment_method"] == "QRIS":
            self.active_charge = self.payment.charge_qris(
                order_id=order["order_no"],
                gross_amount=float(order["total_price"]),
                customer_name=order["customer_name"],
                customer_phone=order["customer_phone"],
            )

        self.current_step = self.STEP_PAYMENT
        self.render_current_step()
        return True, order["order_no"]

    # =========================================================================
    # Langkah 4: Pembayaran (QRIS / Tunai + Simulasi Bayar Instan Mock)
    # =========================================================================
    def _render_step_payment(self) -> None:
        labels = self._get_ui_labels()
        order = self.active_order or {}
        order_no = order.get("order_no", "-")
        total_str = format_currency(float(order.get("total_price", 0)))
        pay_method = order.get("payment_method", "QRIS")

        if pay_method == "CASH":
            payment_heading = "Selesaikan Pembayaran Tunai di Kasir"
        else:
            payment_heading = labels.get("payment_prompt", "Pindai QRIS untuk Menyelesaikan Pembayaran")
        self._active_payment_heading = payment_heading

        make_label(
            self.content_area,
            payment_heading,
            "hero",
            COLORS["text_primary"],
        ).pack(anchor="w", pady=(0, 10))

        card = make_card(self.content_area, padx=24, pady=20)
        card.pack(fill="both", expand=True)

        split = make_frame(card, bg=COLORS["bg_surface"])
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=1)
        split.columnconfigure(1, weight=1)

        # ---- KIRI: QR Code atau Instruksi Tunai ----
        left_box = make_frame(split, bg=COLORS["bg_surface"])
        left_box.grid(row=0, column=0, sticky="nsew", padx=(0, 16))

        if pay_method == "QRIS":
            qr_widget = QRDisplayWidget(left_box, size=220)
            qr_widget.pack(pady=(6, 10))
            charge = self.active_charge or {}
            qr_widget.render_qr(
                qr_payload=charge.get("qr_string", f"ORDER:{order_no}"),
                is_mock=bool(charge.get("is_mock", self.payment.is_mock)),
            )
            self.payment_status_var.set("Menunggu pembayaran QRIS... (mengecek status otomatis)")
            self._schedule_payment_poll()
        else:
            cash_box = make_frame(
                left_box,
                bg=COLORS["primary_soft"],
                border_color="#B8D2FB",
                border_width=1,
                padx=20,
                pady=26,
            )
            cash_box.pack(fill="both", expand=True, pady=8)
            make_label(
                cash_box,
                "Pembayaran Tunai di Kasir",
                "title",
                COLORS["primary"],
                bg=COLORS["primary_soft"],
                anchor="center",
            ).pack(pady=(12, 8))
            make_label(
                cash_box,
                f"Tunjukkan Nomor Order {order_no} kepada kasir dan lakukan pembayaran sebesar {total_str}.",
                "body",
                COLORS["text_primary"],
                bg=COLORS["primary_soft"],
                wraplength=360,
                justify="center",
            ).pack(pady=6)
            self.payment_status_var.set("Menunggu konfirmasi pembayaran tunai...")

        # ---- KANAN: Detail Tagihan & Tombol Virtual Mock Payment ----
        right_box = make_frame(split, bg=COLORS["bg_surface"])
        right_box.grid(row=0, column=1, sticky="nsew")

        # Pack tombol Batalkan Pesanan (side="bottom") SEBELUM konten atas agar tidak pernah terpotong
        make_button(
            right_box,
            "Batalkan Pesanan",
            command=self.cancel_active_order,
            variant="danger",
            font_key="body_bold",
            pady=10,
        ).pack(side="bottom", fill="x", pady=(10, 0))

        make_label(right_box, f"No Order: {order_no}", "subtitle", COLORS["text_primary"]).pack(side="top", anchor="w")
        make_label(
            right_box,
            f"Pelanggan: {order.get('customer_name', '-')} ({order.get('customer_phone', '-')})",
            "body",
            COLORS["text_secondary"],
        ).pack(side="top", anchor="w", pady=(4, 10))

        make_label(right_box, "Total Tagihan", "small_bold", COLORS["text_secondary"]).pack(side="top", anchor="w")
        make_label(right_box, total_str, "price_lg", COLORS["primary"]).pack(side="top", anchor="w", pady=(2, 10))

        status_box = make_frame(
            right_box,
            bg=COLORS["bg_app"],
            border_color=COLORS["border"],
            border_width=1,
            padx=12,
            pady=10,
        )
        status_box.pack(side="top", fill="x", pady=(0, 12))
        make_label(
            status_box,
            "",
            "body_bold",
            COLORS["warning"],
            bg=COLORS["bg_app"],
            textvariable=self.payment_status_var,
            wraplength=380,
        ).pack(anchor="w")

        # Kontrol Virtual Mock Payment (hanya tampil bila transaksi QRIS berjalan dalam mode mock, atau pembayaran Tunai)
        charge_is_mock = bool((self.active_charge or {}).get("is_mock", self.payment.is_mock))
        if charge_is_mock or pay_method == "CASH":
            mock_box = make_frame(
                right_box,
                bg=COLORS["mock_banner_bg"],
                border_color=COLORS["mock_banner_border"],
                border_width=2,
                padx=14,
                pady=12,
            )
            mock_box.pack(side="top", fill="x", pady=(0, 8))
            make_label(
                mock_box,
                "Kontrol Simulasi / Konfirmasi Pembayaran",
                "small_bold",
                COLORS["mock_banner_fg"],
                bg=COLORS["mock_banner_bg"],
            ).pack(anchor="w", pady=(0, 6))
            btn_label = (
                "Simulasi Bayar Lunas Instan (Virtual Mock)"
                if pay_method == "QRIS"
                else "Konfirmasi Pembayaran Tunai Lunas"
            )
            make_button(
                mock_box,
                btn_label,
                command=self.simulate_mock_payment,
                variant="success",
                font_key="body_bold",
                pady=11,
            ).pack(fill="x")

    def _schedule_payment_poll(self) -> None:
        self._cancel_timers()
        self._poll_job = self.root.after(2000, self._poll_payment_status)

    def _poll_payment_status(self) -> None:
        if self.current_step != self.STEP_PAYMENT or not self.active_order:
            return
        order_no = self.active_order["order_no"]
        res = self.payment.check_status(order_no)
        if res.get("is_settled"):
            self._finalize_paid_order(payment_ref_id=res.get("raw_response", {}).get("transaction_id"))
        else:
            self._poll_job = self.root.after(2000, self._poll_payment_status)

    def simulate_mock_payment(self) -> Tuple[bool, str]:
        """Menjalankan pelunasan simulasi instan melalui hardware.payment & core.order_service."""
        if not self.active_order:
            return False, "Tidak ada order aktif."
        order_no = self.active_order["order_no"]
        if self.active_order.get("payment_method") == "QRIS":
            ok, msg = self.payment.simulate_payment_success(order_no)
            if not ok:
                return False, msg
            ref_id = f"MOCK-QRIS-{order_no}"
        else:
            ref_id = f"CASH-{order_no}"
            msg = f"Pembayaran tunai untuk {order_no} dikonfirmasi."

        self._finalize_paid_order(payment_ref_id=ref_id)
        return True, msg

    def _finalize_paid_order(self, payment_ref_id: Optional[str] = None) -> None:
        self._cancel_timers()
        if not self.active_order:
            return
        order_no = self.active_order["order_no"]
        self.order_svc.complete_order(order_no, payment_ref_id=payment_ref_id)
        updated = self.order_svc.get_order_details(order_no)
        if updated:
            self.active_order = updated

        # Auto-print struk jika aktif di pengaturan sistem
        receipt_builder.config = copy.deepcopy(self.active_config)
        if self._get_system_settings().get("auto_print_receipt", True):
            ok_prt, prt_msg = self.printer.print_receipt(self.active_order)
            self.last_print_status_msg = prt_msg if ok_prt else f"Pencetakan tertunda: {prt_msg}"
        else:
            self.last_print_status_msg = "Cetak otomatis dinonaktifkan. Anda dapat mencetak manual di bawah."

        self.current_step = self.STEP_SUCCESS
        self.render_current_step()

    def cancel_active_order(self, confirm: bool = False) -> None:
        if confirm:
            if not messagebox.askyesno("Konfirmasi", "Batalkan pesanan yang sedang berjalan?", parent=self.root):
                return
        self._cancel_timers()
        if self.active_order:
            order_no = self.active_order["order_no"]
            if self.active_order.get("payment_method") == "QRIS":
                self.payment.cancel_transaction(order_no)
            self.order_svc.cancel_order(order_no, reason="Dibatalkan oleh pelanggan di layar pembayaran")
        self.reset_transaction_flow()

    # =========================================================================
    # Langkah 5: Transaksi Berhasil & Pratinjau Struk Virtual
    # =========================================================================
    def _render_step_success(self) -> None:
        labels = self._get_ui_labels()
        order = self.active_order or {}

        make_label(
            self.content_area,
            labels.get("success_title", "Pembayaran Berhasil!"),
            "hero",
            COLORS["success"],
        ).pack(anchor="w", pady=(0, 10))

        split = make_frame(self.content_area, bg=COLORS["bg_app"])
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=1)
        split.columnconfigure(1, weight=1)
        split.rowconfigure(0, weight=1)

        # ---- KIRI: Ringkasan Sukses & Kontrol ----
        left_card = make_card(split, padx=22, pady=18)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        # Pack tombol Selesai & hitung mundur (side="bottom") SEBELUM konten atas agar tidak pernah terpotong
        make_button(
            left_card,
            "Selesai & Transaksi Baru",
            command=self.reset_transaction_flow,
            variant="primary",
            font_key="subtitle",
            pady=12,
        ).pack(side="bottom", fill="x")

        make_label(
            left_card,
            "",
            "small",
            COLORS["text_secondary"],
            anchor="center",
            textvariable=self.countdown_var,
        ).pack(side="bottom", fill="x", pady=(6, 6))

        unit_prec = int(self._get_unit_settings().get("precision", 0))
        if str(order.get("pricing_type", "")).lower() == "weight":
            unit_prec = max(2, unit_prec)
        meas_txt = format_measurement(float(order.get("measurement", 0)), unit_prec)

        make_label(left_card, f"Order {order.get('order_no', '-')} — LUNAS", "title", COLORS["success"]).pack(
            side="top", anchor="w"
        )
        make_label(
            left_card,
            f"Pelanggan: {order.get('customer_name', '-')}\n"
            f"Item: {order.get('item_name', '-')} ({meas_txt} {order.get('unit_label', '')})\n"
            f"Total Dibayar: {format_currency(float(order.get('total_price', 0)))}",
            "body",
            COLORS["text_primary"],
            justify="left",
        ).pack(side="top", anchor="w", pady=(8, 12))

        prt_box = make_frame(
            left_card,
            bg=COLORS["success_soft"],
            border_color=COLORS["success"],
            border_width=1,
            padx=12,
            pady=9,
        )
        prt_box.pack(side="top", fill="x", pady=(0, 12))
        make_label(
            prt_box,
            self.last_print_status_msg or "Struk siap dicetak.",
            "small_bold",
            COLORS["success"],
            bg=COLORS["success_soft"],
            wraplength=420,
        ).pack(anchor="w")

        receipt_actions = make_frame(left_card, bg=COLORS["bg_surface"])
        receipt_actions.pack(side="top", fill="x", pady=(0, 8))
        make_button(
            receipt_actions,
            "Cetak Ulang Struk",
            command=self._reprint_active_receipt,
            variant="secondary",
            font_key="small_bold",
            padx=10,
            pady=9,
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))

        make_button(
            receipt_actions,
            "Pratinjau Struk Penuh",
            command=self._open_full_receipt_preview,
            variant="ghost",
            font_key="small_bold",
            padx=10,
            pady=9,
        ).pack(side="right", fill="x", expand=True, padx=(6, 0))

        # ---- KANAN: Pratinjau Struk Virtual Monospace ----
        right_card = make_card(split, padx=18, pady=16)
        right_card.grid(row=0, column=1, sticky="nsew")

        make_label(right_card, "Pratinjau Struk Virtual", "subtitle").pack(anchor="w", pady=(0, 8))

        builder = ReceiptBuilder(config_data=self.active_config)
        self._current_receipt_text = builder.build_text_receipt(order)

        paper_wrap = make_frame(
            right_card,
            bg="#FFFDF7",
            border_color=COLORS["border_ink"],
            border_width=2,
            padx=6,
            pady=6,
        )
        paper_wrap.pack(fill="both", expand=True)

        paper_sb = ttk.Scrollbar(paper_wrap, orient="vertical")
        paper_sb.pack(side="right", fill="y")

        paper = tk.Text(
            paper_wrap,
            font=FONTS["mono"],
            bg="#FFFDF7",
            fg="#171B26",
            relief="flat",
            bd=0,
            wrap="none",
            padx=14,
            pady=14,
            yscrollcommand=paper_sb.set,
        )
        paper_sb.configure(command=paper.yview)
        paper.insert("1.0", self._current_receipt_text)
        paper.mark_set("insert", "1.0")
        paper.see("1.0")
        paper.yview_moveto(0.0)
        paper.configure(state="disabled")
        paper.pack(side="left", fill="both", expand=True)
        # Kunci posisi gulir kembali ke paling atas setelah geometry selesai dirender Tkinter
        paper.after_idle(
            lambda p=paper: (p.see("1.0"), p.yview_moveto(0.0)) if p.winfo_exists() else None
        )
        self._receipt_preview_widget = paper

        # Mulai hitung mundur otomatis kembali ke beranda
        timeout_sec = max(10, int(self._get_system_settings().get("kiosk_idle_timeout_seconds", 60)))
        self._start_success_countdown(min(timeout_sec, 30))

    def _reprint_active_receipt(self) -> None:
        if not self.active_order:
            return
        receipt_builder.config = copy.deepcopy(self.active_config)
        ok, msg = self.printer.print_receipt(self.active_order)
        self.last_print_status_msg = msg
        messagebox.showinfo("Cetak Struk", msg if ok else f"Gagal cetak: {msg}", parent=self.root)

    def _open_full_receipt_preview(self) -> None:
        txt = getattr(self, "_current_receipt_text", "")
        if txt:
            ReceiptPreviewDialog(
                self.root,
                txt,
                title=f"Struk Virtual - {self.active_order.get('order_no', '') if self.active_order else ''}",
                on_reprint=self._reprint_active_receipt,
            ).show()

    def _start_success_countdown(self, seconds: int) -> None:
        self._countdown_seconds = seconds
        self._tick_countdown()

    def _tick_countdown(self) -> None:
        if self.current_step != self.STEP_SUCCESS:
            return
        if self._countdown_seconds <= 0:
            self.reset_transaction_flow()
            return
        self.countdown_var.set(f"Kembali otomatis ke beranda dalam {self._countdown_seconds} detik...")
        self._countdown_seconds -= 1
        self._countdown_job = self.root.after(1000, self._tick_countdown)

    # =========================================================================
    # Akses Panel Admin
    # =========================================================================
    def open_admin_panel_with_auth(self) -> None:
        """Membuka dialog autentikasi admin lalu membuka AdminPanelWindow."""
        if self._admin_window and self._admin_window.window.winfo_exists():
            self._admin_window.window.lift()
            return

        dlg = AdminLoginDialog(self.root, db_manager=self.db)
        user = dlg.show()
        if user:
            self.open_admin_panel()

    def open_admin_panel(self) -> AdminPanelWindow:
        """Membuka jendela Panel Admin secara langsung (digunakan setelah login atau pengujian)."""
        if self._admin_window and self._admin_window.window.winfo_exists():
            self._admin_window.window.lift()
            return self._admin_window

        self._admin_window = AdminPanelWindow(
            self.root,
            on_config_saved=self.reload_config,
            db_manager=self.db,
            order_svc=self.order_svc,
            sync_mgr=self.sync_mgr,
            scale=self.scale,
            printer=self.printer,
            payment=self.payment,
        )
        return self._admin_window

    # =========================================================================
    # Siklus Hidup & Penutupan Aman
    # =========================================================================
    def _cancel_timers(self) -> None:
        for attr in ("_poll_job", "_countdown_job"):
            job = getattr(self, attr, None)
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)

    def on_closing(self) -> None:
        """Membersihkan timer, listener hardware, referensi gambar Tk, dan menutup aplikasi secara rapi."""
        import gc

        self._cancel_timers()
        try:
            if self._scale_listener_ref in self.scale._weight_listeners:
                self.scale._weight_listeners.remove(self._scale_listener_ref)
        except Exception:
            pass
        self.scale.stop()
        try:
            if self.root.winfo_exists():
                for child in list(self.root.winfo_children()):
                    child.destroy()
                self.root.update_idletasks()
        except Exception:
            pass
        gc.collect()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        """Menjalankan event loop GUI."""
        self.root.mainloop()


def launch_kiosk() -> None:
    """Titik masuk mudah untuk meluncurkan antarmuka layar sentuh CabangKiosk."""
    app = CustomerKioskApp()
    app.run()


if __name__ == "__main__":
    launch_kiosk()
