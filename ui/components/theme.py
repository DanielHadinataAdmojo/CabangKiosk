"""
CabangKiosk - UI Theme Tokens & Widget Compatibility Layer
Adaptasi sistem visual bergaya public signage (Wayfind: kertas abu-abu sejuk, tinta biru-gelap,
garis bingkai tegas 2px, kobalt untuk aksi/status aktif, serta kuning amber khusus angka pada
pelat gelap atau latar berteks gelap).

Menggunakan tkinter/ttk murni agar skala DPI Windows konsisten antara jendela utama,
dialog modal, dan seluruh widget layar sentuh tanpa konflik ukuran.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

# Semua widget inti CabangKiosk memakai tkinter/ttk murni agar skala DPI Windows
# konsisten antara jendela luar dan seluruh komponen isi (tanpa distorsi geometry
# maupun peringatan font_shapes dari campuran CustomTkinter + tk native).
ctk = None
USE_CTK = False


# =============================================================================
# Token Desain Visual CabangKiosk (Adaptasi Pola Signage Wayfind)
# =============================================================================
COLORS = {
    "bg_app": "#EFF1F5",           # Kertas signage abu-abu sejuk (daylight)
    "bg_surface": "#FDFEFF",       # Permukaan pelat/input bersih
    "bg_subtle": "#E1E4EB",        # Latar baris/step nonaktif
    "bg_dark": "#171B26",          # Pelat tinta biru-gelap
    "border": "#C2C8D4",           # Garis pemisah tipis (hairline)
    "border_ink": "#171B26",       # Garis bingkai tegas 2px bergaya signage
    "text_primary": "#171B26",     # Tinta utama kontras tinggi
    "text_secondary": "#3B4254",   # Tinta sekunder
    "text_muted": "#626B80",       # Keterangan ringan
    "text_inverse": "#FDFEFF",     # Teks putih di atas pelat gelap/kobalt
    "primary": "#1D54D8",          # Kobalt aktif (live / langkah berjalan / aksi utama)
    "primary_hover": "#1642AD",
    "primary_soft": "#E5ECFC",
    "amber_figure": "#F2C14E",     # Angka penunjuk di atas pelat gelap (ink plate)
    "success": "#117A4B",
    "success_hover": "#0D613B",
    "success_soft": "#E3F4EC",
    "warning": "#9A5B00",
    "warning_soft": "#FBF0D1",
    "danger": "#C42B2B",
    "danger_hover": "#9B2020",
    "danger_soft": "#FCEAEA",
    "mock_banner_bg": "#F6D265",   # Latar amber dengan teks tinta gelap (bukan teks amber di kertas)
    "mock_banner_fg": "#171B26",
    "mock_banner_border": "#171B26",
}

FONTS = {
    "hero": ("Segoe UI", 22, "bold"),
    "title": ("Segoe UI", 16, "bold"),
    "subtitle": ("Segoe UI", 12, "bold"),
    "body": ("Segoe UI", 10),
    "body_bold": ("Segoe UI", 10, "bold"),
    "small": ("Segoe UI", 9),
    "small_bold": ("Segoe UI", 9, "bold"),
    "price_lg": ("Consolas", 24, "bold"),
    "weight_lg": ("Consolas", 32, "bold"),
    "mono": ("Consolas", 10),
    "mono_sm": ("Consolas", 9),
}


def init_ui_appearance() -> None:
    """Inisialisasi tema global CustomTkinter jika tersedia."""
    if USE_CTK:
        try:
            ctk.set_appearance_mode("light")
            ctk.set_default_color_theme("blue")
        except Exception:
            pass


def configure_ttk_styles(root: tk.Misc) -> None:
    """Menyetel gaya signage datar dan tegas untuk widget ttk (Notebook, Treeview, Scrollbar)."""
    style = ttk.Style(root)
    try:
        if "clam" in style.theme_names():
            style.theme_use("clam")
    except Exception:
        pass

    style.configure(
        "TNotebook",
        background=COLORS["bg_app"],
        borderwidth=0,
    )
    style.configure(
        "TNotebook.Tab",
        background=COLORS["bg_subtle"],
        foreground=COLORS["text_primary"],
        padding=(9, 6),
        font=("Segoe UI", 9, "bold"),
        borderwidth=1,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", COLORS["bg_dark"])],
        foreground=[("selected", COLORS["text_inverse"])],
    )
    style.configure(
        "Treeview",
        background=COLORS["bg_surface"],
        foreground=COLORS["text_primary"],
        fieldbackground=COLORS["bg_surface"],
        rowheight=28,
        font=FONTS["body"],
        borderwidth=1,
    )
    style.configure(
        "Treeview.Heading",
        background=COLORS["bg_subtle"],
        foreground=COLORS["text_primary"],
        font=FONTS["small_bold"],
        padding=(8, 6),
        relief="flat",
    )
    style.map(
        "Treeview",
        background=[("selected", COLORS["primary_soft"])],
        foreground=[("selected", COLORS["primary"])],
    )


def _fit_geometry_to_screen(win: tk.Misc, geometry: str) -> str:
    """Menyesuaikan ukuran awal jendela agar tidak melampaui tinggi/lebar layar (termasuk DPI scaling)."""
    try:
        w_str, h_str = geometry.lower().split("x", 1)
        req_w, req_h = int(w_str), int(h_str)
        scr_w = max(800, int(win.winfo_screenwidth()))
        scr_h = max(600, int(win.winfo_screenheight()))
        fit_w = min(req_w, max(820, scr_w - 48))
        fit_h = min(req_h, max(560, scr_h - 84))
        pos_x = max(0, (scr_w - fit_w) // 2)
        pos_y = max(0, (scr_h - fit_h) // 2 - 16)
        return f"{fit_w}x{fit_h}+{pos_x}+{pos_y}"
    except Exception:
        return geometry


def fit_dialog_to_content(win: tk.Misc, min_w: int = 440, min_h: int = 340) -> None:
    """
    Menyesuaikan ukuran jendela dialog secara dinamis berdasarkan tinggi konten aktual
    (winfo_reqheight) agar tombol aksi tidak pernah terpotong pada DPI 100%-150%.
    """
    try:
        win.update_idletasks()
        scr_w = max(800, int(win.winfo_screenwidth()))
        scr_h = max(600, int(win.winfo_screenheight()))
        req_w = max(min_w, int(win.winfo_reqwidth()) + 24)
        req_h = max(min_h, int(win.winfo_reqheight()) + 28)
        fit_w = min(req_w, scr_w - 60)
        fit_h = min(req_h, scr_h - 84)
        pos_x = max(0, (scr_w - fit_w) // 2)
        pos_y = max(0, (scr_h - fit_h) // 2 - 16)
        win.minsize(min(min_w, fit_w), min(min_h, fit_h))
        win.geometry(f"{fit_w}x{fit_h}+{pos_x}+{pos_y}")
    except Exception:
        pass


def create_root_window(title: str = "CabangKiosk", geometry: str = "1160x720") -> tk.Tk:
    """
    Membuat jendela utama aplikasi memakai tk.Tk() murni agar sistem koordinat & DPI
    100% konsisten dengan seluruh widget tk/ttk di dalamnya (tanpa distorsi tinggi tombol).
    """
    win = tk.Tk()
    win.configure(bg=COLORS["bg_app"])
    win.title(title)
    win.geometry(_fit_geometry_to_screen(win, geometry))
    win.minsize(920, 640)
    configure_ttk_styles(win)
    return win


def create_toplevel(parent: tk.Misc, title: str, geometry: str = "1080x680") -> tk.Toplevel:
    """Membuat jendela sekunder memakai tk.Toplevel() murni agar konsisten dengan DPI widget."""
    win = tk.Toplevel(parent)
    win.configure(bg=COLORS["bg_app"])
    win.title(title)
    win.geometry(_fit_geometry_to_screen(win, geometry))
    win.minsize(780, 520)
    configure_ttk_styles(win)
    return win


def make_frame(
    parent: tk.Misc,
    bg: str = COLORS["bg_app"],
    border_color: Optional[str] = None,
    border_width: int = 0,
    padx: int = 0,
    pady: int = 0,
) -> tk.Frame:
    """Membuat kontainer frame konsisten yang mendukung garis bingkai signage."""
    if border_color and border_width > 0:
        frame = tk.Frame(
            parent,
            bg=bg,
            highlightbackground=border_color,
            highlightcolor=border_color,
            highlightthickness=border_width,
            padx=padx,
            pady=pady,
        )
    else:
        frame = tk.Frame(parent, bg=bg, padx=padx, pady=pady)
    return frame


def make_card(parent: tk.Misc, padx: int = 16, pady: int = 14, emphasized: bool = False) -> tk.Frame:
    """Membuat pelat permukaan putih datar berbingkai tegas (2px tinta atau 1px halus)."""
    return make_frame(
        parent,
        bg=COLORS["bg_surface"],
        border_color=COLORS["border_ink"] if emphasized else COLORS["border"],
        border_width=2 if emphasized else 1,
        padx=padx,
        pady=pady,
    )


def make_label(
    parent: tk.Misc,
    text: str = "",
    font_key: str = "body",
    fg: str = COLORS["text_primary"],
    bg: Optional[str] = None,
    anchor: str = "w",
    justify: str = "left",
    wraplength: int = 0,
    textvariable: Optional[tk.Variable] = None,
) -> tk.Label:
    """Membuat label teks dengan token tipografi seragam (sentence case)."""
    resolved_bg = bg if bg is not None else parent.cget("bg")
    kwargs: dict[str, Any] = {
        "font": FONTS.get(font_key, FONTS["body"]),
        "fg": fg,
        "bg": resolved_bg,
        "anchor": anchor,
        "justify": justify,
    }
    if wraplength > 0:
        kwargs["wraplength"] = wraplength
    if textvariable is not None:
        kwargs["textvariable"] = textvariable
    else:
        kwargs["text"] = text
    return tk.Label(parent, **kwargs)


def make_button(
    parent: tk.Misc,
    text: str,
    command: Optional[Callable[[], None]] = None,
    variant: str = "primary",
    font_key: str = "body_bold",
    padx: int = 16,
    pady: int = 9,
    width: Optional[int] = None,
    state: str = "normal",
) -> tk.Button:
    """
    Membuat tombol layar sentuh persegi berbingkai tegas bergaya signage:
    primary (kobalt), ink (gelap), success, warning (amber berteks gelap), danger, secondary, ghost.
    """
    palette = {
        "primary": (COLORS["primary"], COLORS["text_inverse"], COLORS["primary_hover"], COLORS["primary"]),
        "ink": (COLORS["bg_dark"], COLORS["text_inverse"], "#272D3F", COLORS["bg_dark"]),
        "success": (COLORS["success"], COLORS["text_inverse"], COLORS["success_hover"], COLORS["success"]),
        "warning": (COLORS["mock_banner_bg"], COLORS["mock_banner_fg"], "#E5BF4D", COLORS["border_ink"]),
        "danger": (COLORS["danger"], COLORS["text_inverse"], COLORS["danger_hover"], COLORS["danger"]),
        "secondary": (COLORS["bg_subtle"], COLORS["text_primary"], "#D1D6E0", COLORS["border_ink"]),
        "ghost": (COLORS["bg_surface"], COLORS["primary"], COLORS["primary_soft"], COLORS["primary"]),
    }
    bg, fg, active_bg, border_c = palette.get(variant, palette["primary"])

    kwargs: dict[str, Any] = {
        "text": text,
        "command": command,
        "font": FONTS.get(font_key, FONTS["body_bold"]),
        "bg": bg,
        "fg": fg,
        "activebackground": active_bg,
        "activeforeground": fg,
        "relief": "flat",
        "bd": 0,
        "cursor": "hand2",
        "padx": padx,
        "pady": pady,
        "state": state,
        "highlightthickness": 2 if variant in ("secondary", "ghost", "warning") else 1,
        "highlightbackground": border_c,
        "highlightcolor": COLORS["primary"],
    }
    if width is not None:
        kwargs["width"] = width
    return tk.Button(parent, **kwargs)


def make_entry(
    parent: tk.Misc,
    textvariable: Optional[tk.Variable] = None,
    width: int = 28,
    show: str = "",
    font_key: str = "body",
) -> tk.Entry:
    """Membuat kotak input persegi berbingkai tinta tegas pada permukaan terang."""
    kwargs: dict[str, Any] = {
        "font": FONTS.get(font_key, FONTS["body"]),
        "bg": COLORS["bg_surface"],
        "fg": COLORS["text_primary"],
        "insertbackground": COLORS["text_primary"],
        "relief": "flat",
        "bd": 0,
        "highlightthickness": 2,
        "highlightcolor": COLORS["primary"],
        "highlightbackground": COLORS["border_ink"],
        "width": width,
    }
    if textvariable is not None:
        kwargs["textvariable"] = textvariable
    if show:
        kwargs["show"] = show
    return tk.Entry(parent, **kwargs)


class ScrollableFrame(tk.Frame):
    """Kontainer gulir vertikal mulus berbasis Canvas untuk daftar katalog atau form panjang."""

    def __init__(self, parent: tk.Misc, bg: str = COLORS["bg_app"], **kwargs):
        super().__init__(parent, bg=bg, **kwargs)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)

        self._window_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.bind("<Enter>", self._bind_mousewheel)
        self.bind("<Leave>", self._unbind_mousewheel)

    def _on_inner_configure(self, _event=None):
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=(bbox[0], bbox[1], bbox[2], bbox[3] + 20))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._window_id, width=event.width)

    def _on_mousewheel(self, event):
        try:
            bbox = self.canvas.bbox("all")
            if not bbox:
                return
            content_h = bbox[3] - bbox[1]
            view_h = self.canvas.winfo_height()
            if content_h <= view_h:
                return
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass

    def _bind_mousewheel(self, _event=None):
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_mousewheel(self, _event=None):
        self.canvas.unbind_all("<MouseWheel>")
