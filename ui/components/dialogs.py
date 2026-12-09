"""
CabangKiosk - Shared UI Dialogs & Interactive Hardware Widgets
Menyediakan:
- AdminLoginDialog: Dialog autentikasi administrator (via core.database).
- ReceiptPreviewDialog: Pratinjau struk thermal virtual + cetak ulang.
- QRDisplayWidget: Penampil kode QR dinamis (menggunakan qrcode+PIL bila tersedia,
  atau visualisasi matriks Canvas deterministik sebagai fallback aman).
- MockScaleBar: Bilah simulasi timbangan virtual yang terhubung ke hardware.scale_reader.
"""

from __future__ import annotations

import hashlib
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from core.database import db
from hardware.scale_reader import ScaleReader, scale_reader
from ui.components.theme import (
    COLORS,
    FONTS,
    create_toplevel,
    fit_dialog_to_content,
    make_button,
    make_card,
    make_entry,
    make_frame,
    make_label,
)

try:
    import qrcode
    from PIL import ImageTk
    QR_IMAGE_AVAILABLE = True
except ImportError:
    qrcode = None
    ImageTk = None
    QR_IMAGE_AVAILABLE = False


class AdminLoginDialog:
    """
    Dialog login administrator yang aman.
    Seluruh verifikasi akun didelegasikan ke core.database (tanpa SQL langsung di UI).
    """

    def __init__(self, parent: tk.Misc, db_manager=None):
        self.parent = parent
        self.db = db_manager or db
        self.authenticated_user: Optional[dict] = None

        # Pastikan minimal ada 1 akun admin default jika database baru
        self.db.ensure_default_admin()

    def show(self) -> Optional[dict]:
        """Menampilkan dialog login secara modal tanpa mengekspos kredensial default di UI."""
        win = create_toplevel(self.parent, "CabangKiosk — Login Panel Admin", "480x420")
        win.transient(self.parent)
        win.grab_set()
        win.resizable(False, False)

        # Baris aksen atas bergaya pelat tinta signage
        top_strip = make_frame(win, bg=COLORS["bg_dark"], padx=20, pady=12)
        top_strip.pack(side="top", fill="x")
        make_label(
            top_strip,
            "Masuk Panel Administrator",
            "title",
            COLORS["text_inverse"],
            bg=COLORS["bg_dark"],
        ).pack(anchor="w")

        container = make_card(win, padx=24, pady=18, emphasized=True)
        container.pack(fill="both", expand=True, padx=18, pady=16)

        user_var = tk.StringVar(value="")
        pass_var = tk.StringVar(value="")
        err_var = tk.StringVar(value="")

        def do_login(_event=None):
            ok, user_info = self.db.verify_admin_login(user_var.get(), pass_var.get())
            if ok and user_info:
                self.authenticated_user = user_info
                win.destroy()
            else:
                err_var.set("Username atau password tidak sesuai. Periksa kembali akun admin Anda.")

        # WAJIB pack tombol aksi (side="bottom") SEBELUM form di atasnya agar tidak pernah terpotong!
        btn_row = make_frame(container, bg=COLORS["bg_surface"])
        btn_row.pack(side="bottom", fill="x", pady=(12, 0))
        make_button(btn_row, "Batal", command=win.destroy, variant="secondary", padx=20, pady=10).pack(side="left")
        make_button(btn_row, "Masuk", command=do_login, variant="primary", padx=24, pady=10).pack(side="right")

        make_label(
            container,
            "Masukkan username dan password administrator untuk mengelola pengaturan kios, database, dan perangkat.",
            "small",
            COLORS["text_secondary"],
            wraplength=390,
        ).pack(side="top", anchor="w", pady=(0, 14))

        make_label(container, "Username", "small_bold").pack(side="top", anchor="w")
        ent_user = make_entry(container, textvariable=user_var, width=32)
        ent_user.pack(side="top", fill="x", pady=(4, 10), ipady=6)
        ent_user.focus_set()

        make_label(container, "Password", "small_bold").pack(side="top", anchor="w")
        ent_pass = make_entry(container, textvariable=pass_var, width=32, show="*")
        ent_pass.pack(side="top", fill="x", pady=(4, 8), ipady=6)

        make_label(
            container, "", "small", COLORS["danger"], textvariable=err_var, wraplength=390
        ).pack(side="top", anchor="w", pady=(2, 4))

        ent_user.bind("<Return>", lambda _e: ent_pass.focus_set())
        ent_pass.bind("<Return>", do_login)

        # Auto-fit tinggi dialog terhadap ukuran widget aktual (aman di DPI 100%-150%)
        fit_dialog_to_content(win, min_w=470, min_h=400)

        win.wait_window()
        return self.authenticated_user


class ReceiptPreviewDialog:
    """Jendela pratinjau struk thermal virtual bergaya kertas struk."""

    def __init__(
        self,
        parent: tk.Misc,
        receipt_text: str,
        title: str = "Pratinjau Struk Virtual",
        on_reprint: Optional[Callable[[], None]] = None,
    ):
        self.parent = parent
        self.receipt_text = receipt_text
        self.title = title
        self.on_reprint = on_reprint

    def show(self) -> None:
        win = create_toplevel(self.parent, self.title, "480x600")
        win.minsize(420, 440)
        win.transient(self.parent)
        win.grab_set()

        card = make_card(win, padx=18, pady=16, emphasized=True)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        make_label(card, self.title, "subtitle").pack(side="top", anchor="w", pady=(0, 8))

        # Pack tombol bawah SEBELUM paper_frame agar tombol Tutup/Cetak Ulang selalu terlihat
        btn_row = make_frame(card, bg=COLORS["bg_surface"])
        btn_row.pack(side="bottom", fill="x", pady=(12, 0))

        if self.on_reprint:
            make_button(
                btn_row,
                "Cetak Ulang",
                command=self._handle_reprint,
                variant="primary",
                pady=9,
            ).pack(side="left")

        make_button(btn_row, "Tutup", command=win.destroy, variant="secondary", pady=9).pack(side="right")

        paper_frame = make_frame(
            card,
            bg="#FFFDF7",
            border_color=COLORS["border_ink"],
            border_width=2,
            padx=6,
            pady=6,
        )
        paper_frame.pack(side="top", fill="both", expand=True)

        vbar = ttk.Scrollbar(paper_frame, orient="vertical")
        vbar.pack(side="right", fill="y")

        text_widget = tk.Text(
            paper_frame,
            font=FONTS["mono"],
            bg="#FFFDF7",
            fg="#171B26",
            relief="flat",
            wrap="none",
            width=44,
            height=22,
            padx=14,
            pady=14,
            yscrollcommand=vbar.set,
        )
        vbar.configure(command=text_widget.yview)
        text_widget.insert("1.0", self.receipt_text)
        text_widget.mark_set("insert", "1.0")
        text_widget.see("1.0")
        text_widget.yview_moveto(0.0)
        text_widget.configure(state="disabled")
        text_widget.pack(side="left", fill="both", expand=True)
        text_widget.after_idle(lambda tw=text_widget: (tw.see("1.0"), tw.yview_moveto(0.0)) if tw.winfo_exists() else None)

        # Pastikan dimensi dialog struk dinamis dan terpusat tanpa memotong tombol bawah
        fit_dialog_to_content(win, min_w=460, min_h=520)

    def _handle_reprint(self):
        if self.on_reprint:
            self.on_reprint()


class QRDisplayWidget(tk.Frame):
    """
    Widget penampil kode QR untuk pembayaran QRIS.
    - Jika paket 'qrcode' dan 'Pillow' terpasang: merender gambar QRIS nyata siap pindai.
    - Jika belum terpasang: menggambar pola matriks QR deterministik pada tk.Canvas
      sehingga layar pembayaran tetap rapi dan dapat diuji di Virtual Mock Mode.
    """

    def __init__(self, parent: tk.Misc, size: int = 210, **kwargs):
        super().__init__(parent, bg=COLORS["bg_surface"], **kwargs)
        self.size = size
        self._photo_ref = None
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._canvas = tk.Canvas(
            self,
            width=size,
            height=size,
            bg="#FFFFFF",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self._canvas.pack()
        self._caption_var = tk.StringVar(value="Menyiapkan QRIS...")
        make_label(
            self,
            "",
            font_key="small",
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_surface"],
            anchor="center",
            textvariable=self._caption_var,
        ).pack(pady=(6, 0))

    def render_qr(self, qr_payload: str, is_mock: bool = False) -> None:
        """Menampilkan QR code berdasarkan string payload."""
        self._canvas.delete("all")
        if not qr_payload:
            self._caption_var.set("Payload QR tidak tersedia")
            return

        if QR_IMAGE_AVAILABLE:
            try:
                qr = qrcode.QRCode(border=2, box_size=6)
                qr.add_data(qr_payload)
                qr.make(fit=True)
                img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
                img = img.resize((self.size - 8, self.size - 8))
                self._photo_ref = ImageTk.PhotoImage(img)
                self._canvas.create_image(self.size // 2, self.size // 2, image=self._photo_ref)
                self._caption_var.set("QRIS Virtual Mock" if is_mock else "Pindai QRIS dengan e-Wallet / m-Banking")
                return
            except Exception:
                pass

        # Fallback Canvas Matrix deterministik jika qrcode/PIL belum diinstal
        grid = 21
        pad = 12
        cell = (self.size - 2 * pad) / grid
        digest = hashlib.sha256(qr_payload.encode("utf-8")).digest()

        def draw_finder(gx: int, gy: int):
            x0, y0 = pad + gx * cell, pad + gy * cell
            self._canvas.create_rectangle(x0, y0, x0 + 7 * cell, y0 + 7 * cell, fill="#111111", outline="")
            self._canvas.create_rectangle(x0 + cell, y0 + cell, x0 + 6 * cell, y0 + 6 * cell, fill="#FFFFFF", outline="")
            self._canvas.create_rectangle(x0 + 2 * cell, y0 + 2 * cell, x0 + 5 * cell, y0 + 5 * cell, fill="#111111", outline="")

        draw_finder(0, 0)
        draw_finder(grid - 7, 0)
        draw_finder(0, grid - 7)

        bit_idx = 0
        for row in range(grid):
            for col in range(grid):
                in_tl = row < 8 and col < 8
                in_tr = row < 8 and col >= grid - 8
                in_bl = row >= grid - 8 and col < 8
                if in_tl or in_tr or in_bl:
                    continue
                byte_val = digest[(bit_idx // 8) % len(digest)]
                if (byte_val >> (bit_idx % 8)) & 1:
                    x0 = pad + col * cell
                    y0 = pad + row * cell
                    self._canvas.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill="#111111", outline="")
                bit_idx += 1

        self._caption_var.set(
            "QRIS Virtual Mock (Pratinjau Simulasi)" if is_mock else "QRIS Siap Dipindai"
        )

    def _on_destroy(self, _event=None) -> None:
        """Melepaskan referensi PhotoImage sebelum interpreter Tcl ditutup."""
        self._photo_ref = None


class MockScaleBar(tk.Frame):
    """
    Kontrol simulasi timbangan virtual (Virtual Mock Scale) yang terhubung ke hardware.scale_reader.
    Menyesuaikan presisi & preset cepat secara konsisten (bilangan bulat vs pecahan berat).
    """

    def __init__(
        self,
        parent: tk.Misc,
        reader: Optional[ScaleReader] = None,
        unit_label: str = "Kg",
        precision: int = 2,
        on_weight_changed: Optional[Callable[[float], None]] = None,
        **kwargs,
    ):
        super().__init__(
            parent,
            bg=COLORS["mock_banner_bg"],
            highlightbackground=COLORS["mock_banner_border"],
            highlightthickness=2,
            padx=12,
            pady=10,
            **kwargs,
        )
        self.reader = reader or scale_reader
        self.unit_label = unit_label or "Kg"
        self.precision = max(0, int(precision))
        self.on_weight_changed = on_weight_changed

        self.weight_var = tk.DoubleVar(value=self.reader.get_weight())
        self.stable_var = tk.BooleanVar(value=True)
        self.title_var = tk.StringVar()

        header = make_frame(self, bg=COLORS["mock_banner_bg"])
        header.pack(fill="x")
        make_label(
            header,
            "",
            "small_bold",
            COLORS["mock_banner_fg"],
            bg=COLORS["mock_banner_bg"],
            textvariable=self.title_var,
        ).pack(side="left")

        tk.Checkbutton(
            header,
            text="Bacaan Stabil",
            variable=self.stable_var,
            command=self._apply_slider,
            bg=COLORS["mock_banner_bg"],
            fg=COLORS["mock_banner_fg"],
            activebackground=COLORS["mock_banner_bg"],
            font=FONTS["small"],
        ).pack(side="right")

        slider_row = make_frame(self, bg=COLORS["mock_banner_bg"])
        slider_row.pack(fill="x", pady=(6, 4))

        self.slider = tk.Scale(
            slider_row,
            from_=0.0,
            to=20.0,
            resolution=0.1 if self.precision > 0 else 1.0,
            orient="horizontal",
            variable=self.weight_var,
            command=lambda _v: self._apply_slider(),
            bg=COLORS["mock_banner_bg"],
            fg=COLORS["mock_banner_fg"],
            troughcolor="#F2DF9F",
            highlightthickness=0,
            length=240,
        )
        self.slider.pack(side="left", fill="x", expand=True)

        self.presets_row = make_frame(self, bg=COLORS["mock_banner_bg"])
        self.presets_row.pack(fill="x", pady=(4, 0))
        self.set_unit_config(self.unit_label, self.precision)

    def set_unit_config(self, unit_label: str, precision: int = 2) -> None:
        """Memperbarui label satuan, resolusi slider, dan tombol preset cepat agar selalu konsisten."""
        self.unit_label = unit_label or "Kg"
        self.precision = max(0, int(precision))
        self.title_var.set(f"Simulasi Timbangan Virtual (Mock Mode - {self.unit_label})")
        self.slider.configure(resolution=0.1 if self.precision > 0 else 1.0)

        for child in self.presets_row.winfo_children():
            child.destroy()

        make_label(
            self.presets_row,
            "Preset:",
            "small",
            COLORS["mock_banner_fg"],
            bg=COLORS["mock_banner_bg"],
        ).pack(side="left", padx=(0, 4))

        if self.precision > 0:
            presets = (0.0, 0.5, 1.0, 2.5, 5.0)
            fmt = lambda v: f"{v:.1f} {self.unit_label}"
            tare_lbl = "Tara (0.0)"
        else:
            presets = (0, 1, 2, 3, 5)
            fmt = lambda v: f"{int(v)} {self.unit_label}"
            tare_lbl = "Nolkan (0)"

        for val in presets:
            make_button(
                self.presets_row,
                fmt(val),
                command=lambda v=val: self.set_mock_weight(v),
                variant="secondary",
                font_key="small_bold",
                padx=6,
                pady=4,
            ).pack(side="left", padx=2)

        make_button(
            self.presets_row,
            tare_lbl,
            command=self._do_tare,
            variant="warning",
            font_key="small_bold",
            padx=8,
            pady=4,
        ).pack(side="right")

    def set_mock_weight(self, value: float) -> None:
        """Mengatur berat simulasi ke nilai tertentu dan menyinkronkannya ke reader."""
        val = round(float(value), 2) if self.precision > 0 else float(int(round(value)))
        self.weight_var.set(val)
        self.reader.reset_tare()
        self.reader.set_simulated_weight(val, is_stable=self.stable_var.get())
        if self.on_weight_changed:
            self.on_weight_changed(self.reader.get_weight())

    def _apply_slider(self) -> None:
        raw = float(self.weight_var.get())
        val = round(raw, 2) if self.precision > 0 else float(int(round(raw)))
        self.reader.reset_tare()
        self.reader.set_simulated_weight(val, is_stable=self.stable_var.get())
        if self.on_weight_changed:
            self.on_weight_changed(self.reader.get_weight())

    def _do_tare(self) -> None:
        self.reader.tare()
        self.weight_var.set(0.0)
        if self.on_weight_changed:
            self.on_weight_changed(self.reader.get_weight())
