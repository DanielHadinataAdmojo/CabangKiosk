"""
CabangKiosk - UI Geometry & Isolated Workspace Smoke Tests

Suite smoke test (@pytest.mark.smoke) yang memverifikasi secara matematis:
1. Dialog 'Login Panel Admin' (tombol Batal & Masuk) serta 'ReceiptPreviewDialog'
   memiliki tinggi dinamis dan tidak memotong tombol/input secara vertikal.
2. Skenario first-run menggunakan salinan config/blank_template.json di dalam tmp_path
   serta verifikasi geometri jendela utama CustomerKioskApp dan seluruh 6 tab AdminPanelWindow.
3. Kebersihan direktori proyek: tidak ada file sisa (.db, .log, .tmp, config, struk)
   yang ditulis ke root proyek, config/, maupun data/ asli.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from typing import Dict, List, Tuple
from unittest.mock import patch

import pytest

from config.settings import settings
from config.template_manager import is_business_configured, load_active_config
from core.database import DatabaseManager
from core.order_service import OrderService
from core.sync import SyncManager
from hardware.payment import PaymentGateway
from hardware.printer import ThermalPrinter
from hardware.scale_reader import ScaleReader
from ui.admin_panel import PRICING_CODE_TO_LABEL
from ui.components.dialogs import AdminLoginDialog, ReceiptPreviewDialog
from ui.components.theme import USE_CTK, ScrollableFrame, create_root_window
from ui.customer_kiosk import CustomerKioskApp

pytestmark = pytest.mark.smoke

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _is_inside_scrollable(widget: tk.Misc) -> bool:
    """Mengecek apakah widget berada di dalam ScrollableFrame (konten dapat digulir vertikal)."""
    cur = widget.master
    while cur is not None:
        if isinstance(cur, ScrollableFrame):
            return True
        cur = getattr(cur, "master", None)
    return False


def _assert_no_clipped_widgets(window: tk.Misc, label: str) -> List[str]:
    """
    Memeriksa secara matematis seluruh tk.Button dan tk.Entry yang ter-map:
    1. Tinggi aktual (winfo_height) tidak tertekan di bawah tinggi permintaan (winfo_reqheight).
    2. Koordinat bawah (winfo_y + winfo_height) berada di dalam tinggi container induknya.
    3. Untuk widget non-scrollable (dialog/footer/panel tetap), koordinat layar bawah
       (winfo_rooty + winfo_height) wajib berada di dalam batas bawah jendela.
    """
    issues: List[str] = []
    win_bottom = window.winfo_rooty() + window.winfo_height()

    def walk(widget: tk.Misc) -> None:
        if isinstance(widget, (tk.Button, tk.Entry)) and widget.winfo_ismapped():
            h = widget.winfo_height()
            req_h = widget.winfo_reqheight()
            y = widget.winfo_y()
            parent_h = widget.master.winfo_height()
            widget_bottom = widget.winfo_rooty() + h
            name = (
                str(widget.cget("text")).replace("\n", " ").strip()
                if isinstance(widget, tk.Button)
                else widget.winfo_name()
            )
            if h < max(22, req_h - 2):
                issues.append(f'{label}: {widget.__class__.__name__} "{name}" terjepit (h={h} < req_h={req_h})')
            if parent_h > 1 and (y + h) > (parent_h + 2):
                issues.append(
                    f'{label}: {widget.__class__.__name__} "{name}" melewati container (y+h={y+h} > parent_h={parent_h})'
                )
            if not _is_inside_scrollable(widget) and window.winfo_height() > 1 and widget_bottom > (win_bottom + 2):
                issues.append(
                    f'{label}: {widget.__class__.__name__} "{name}" terpotong batas jendela '
                    f"(bottom={widget_bottom} > win_bottom={win_bottom})"
                )
        for child in widget.winfo_children():
            walk(child)

    walk(window)
    return issues


def _collect_button_texts(window: tk.Misc) -> List[str]:
    found: List[str] = []

    def walk(widget: tk.Misc) -> None:
        if isinstance(widget, tk.Button):
            found.append(str(widget.cget("text")).strip())
        for child in widget.winfo_children():
            walk(child)

    walk(window)
    return found


@pytest.fixture
def smoke_root():
    """Menyediakan root Tk yang bersih dan tahan terhadap jeda inisialisasi Tcl Windows."""
    last_err = None
    root = None
    for _ in range(3):
        try:
            root = create_root_window("CabangKiosk Smoke", "1080x700")
            root.update()
            break
        except tk.TclError as exc:
            last_err = exc
    if root is None:
        raise last_err
    yield root
    try:
        if root.winfo_exists():
            root.destroy()
    except tk.TclError:
        pass


def test_admin_login_dialog_geometry_no_vertical_clipping(
    isolated_env: Dict[str, Path], smoke_root: tk.Tk
) -> None:
    """
    Verifikasi dialog 'CabangKiosk — Login Panel Admin':
    - Tombol 'Batal' dan 'Masuk' tampil utuh di dalam batas container dan jendela dialog.
    - Tinggi dialog dihitung dinamis dengan margin aman >= 24px di atas winfo_reqheight().
    """
    assert USE_CTK is False, "Windowing harus memakai tk/ttk murni agar skala DPI konsisten."

    db = DatabaseManager(isolated_env["local_db"])
    inspected: Dict[str, object] = {}

    def inspect_and_close(win: tk.Toplevel) -> None:
        win.update()
        inspected["buttons"] = _collect_button_texts(win)
        inspected["issues"] = _assert_no_clipped_widgets(win, "AdminLoginDialog")
        inspected["width"] = win.winfo_width()
        inspected["height"] = win.winfo_height()
        inspected["req_height"] = win.winfo_reqheight()
        win.destroy()

    try:
        with patch.object(tk.Toplevel, "wait_window", inspect_and_close):
            AdminLoginDialog(smoke_root, db).show()
    finally:
        db.close()

    assert "Batal" in inspected["buttons"]
    assert "Masuk" in inspected["buttons"]
    assert inspected["height"] >= inspected["req_height"] + 20, (
        f"Tinggi AdminLoginDialog ({inspected['height']}) terlalu sempit untuk konten ({inspected['req_height']})"
    )
    assert inspected["issues"] == [], "\n".join(inspected["issues"])


def test_receipt_preview_dialog_geometry_no_vertical_clipping(
    isolated_env: Dict[str, Path], smoke_root: tk.Tk
) -> None:
    """Verifikasi ReceiptPreviewDialog (tombol Cetak Ulang & Tutup) tampil utuh tanpa terpotong."""
    inspected: Dict[str, object] = {}

    def inspect_and_close(win: tk.Toplevel) -> None:
        win.update()
        inspected["buttons"] = _collect_button_texts(win)
        inspected["issues"] = _assert_no_clipped_widgets(win, "ReceiptPreviewDialog")
        win.destroy()

    before = set(smoke_root.winfo_children())
    ReceiptPreviewDialog(
        smoke_root,
        "=== STRUK UJI SMOKE ===\nItem: Produk A\nTotal: Rp 15.000",
        title="Pratinjau Struk Smoke",
        on_reprint=lambda: None,
    ).show()
    after = [w for w in smoke_root.winfo_children() if w not in before and isinstance(w, tk.Toplevel)]
    assert len(after) == 1
    inspect_and_close(after[0])

    assert "Cetak Ulang" in inspected["buttons"]
    assert "Tutup" in inspected["buttons"]
    assert inspected["issues"] == [], "\n".join(inspected["issues"])


def test_first_run_blank_template_and_kiosk_admin_geometry(
    isolated_env: Dict[str, Path], smoke_root: tk.Tk
) -> None:
    """
    Verifikasi skenario first-run dari salinan config/blank_template.json di tmp_path:
    - Kios awal belum terkonfigurasi.
    - Semua 6 tab AdminPanelWindow dan 5 langkah CustomerKioskApp bebas tombol terpotong.
    - Konfigurasi aktif dan arsip struk hanya ditulis di dalam tmp_path.
    """
    assert settings.ACTIVE_CONFIG_PATH == isolated_env["active_config"]
    assert settings.LOCAL_DB_PATH == isolated_env["local_db"]
    assert isolated_env["blank_template"].exists()
    assert not is_business_configured(load_active_config())

    db = DatabaseManager(isolated_env["local_db"])
    order_svc = OrderService(db)
    sync_mgr = SyncManager(db)
    scale = ScaleReader(db)
    printer = ThermalPrinter()
    payment = PaymentGateway()

    root = smoke_root
    app = CustomerKioskApp(
        root=root,
        db_manager=db,
        order_svc=order_svc,
        sync_mgr=sync_mgr,
        scale=scale,
        printer=printer,
        payment=payment,
        auto_start_scale=False,
    )

    issues: List[str] = []
    try:
        root.update()
        issues.extend(_assert_no_clipped_widgets(root, "Kiosk-FirstRun-1080x700"))

        admin = app.open_admin_panel()
        for geom in ("1020x680", "780x520"):
            admin.window.geometry(geom)
            admin.window.update()
            for idx in range(6):
                admin.notebook.select(idx)
                admin.window.update()
                issues.extend(_assert_no_clipped_widgets(admin.window, f"Admin-Tab{idx + 1}-{geom}"))

        # Simpan konfigurasi uji ke active_config di dalam tmp_path
        admin.biz_vars["name"].set("Kios Uji Smoke")
        admin.cat_vars["id"].set("SMK-01")
        admin.cat_vars["name"].set("Produk Smoke")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        admin.cat_vars["price_per_unit"].set("10000")
        ok_save, save_msgs = admin.handle_save_config(show_dialogs=False)
        assert ok_save, f"Gagal menyimpan konfigurasi uji: {save_msgs}"
        assert isolated_env["active_config"].exists()
        admin.close()

        # Uji geometri seluruh 5 langkah pada ukuran standar & minimum
        for geom in ("1080x700", "920x640"):
            root.geometry(geom)
            app.reset_transaction_flow()
            root.update()
            issues.extend(_assert_no_clipped_widgets(root, f"Kiosk-Step1-{geom}"))

            app.select_catalog_item("SMK-01")
            app.go_to_measurement_step()
            root.update()
            issues.extend(_assert_no_clipped_widgets(root, f"Kiosk-Step2-{geom}"))

            app.go_to_confirm_step()
            root.update()
            issues.extend(_assert_no_clipped_widgets(root, f"Kiosk-Step3-{geom}"))

            app.customer_phone_var.set("08123456789")
            app.customer_name_var.set("Pelanggan Smoke")
            ok_ord, _ = app.submit_order_and_go_to_payment(show_dialogs=False)
            assert ok_ord
            root.update()
            issues.extend(_assert_no_clipped_widgets(root, f"Kiosk-Step4-{geom}"))

            sim_ok, _ = app.simulate_mock_payment()
            assert sim_ok
            root.update()
            issues.extend(_assert_no_clipped_widgets(root, f"Kiosk-Step5-{geom}"))

        # Pastikan seluruh arsip struk digital mock berada di dalam tmp_path
        for rec in printer.get_mock_queue():
            fp = rec.get("digital_file")
            if fp:
                assert Path(fp).resolve().is_relative_to(isolated_env["root"].resolve())
    finally:
        app.on_closing()
        db.close()

    assert issues == [], "\n".join(issues)


def test_workspace_cleanliness_isolated_from_project_root(isolated_env: Dict[str, Path]) -> None:
    """
    Memastikan operasi DB, konfigurasi, dan cetak struk di dalam sesi tes
    tidak membuat atau mengubah file apa pun di root proyek, config/, maupun data/ asli.
    """
    real_config_dir = PROJECT_ROOT / "config"
    real_data_dir = PROJECT_ROOT / "data"

    def snapshot(directory: Path) -> Dict[str, Tuple[int, float]]:
        if not directory.exists():
            return {}
        return {
            str(p.relative_to(directory)): (p.stat().st_size, p.stat().st_mtime)
            for p in directory.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }

    root_before = {p.name for p in PROJECT_ROOT.iterdir() if p.is_file()}
    config_before = snapshot(real_config_dir)
    data_before = snapshot(real_data_dir)

    # Jalankan operasi tulis DB + printer mock
    db = DatabaseManager()
    db.ensure_default_admin()
    db.save_customer("081111222233", "Pelanggan Terisolasi")
    printer = ThermalPrinter()
    printer.print_receipt(
        {
            "order_no": "ISO-001",
            "customer_name": "Pelanggan Terisolasi",
            "item_name": "Produk Isolasi",
            "measurement": 1,
            "unit_label": "pcs",
            "base_price": 10000,
            "subtotal": 10000,
            "total_price": 10000,
            "payment_method": "QRIS",
            "payment_status": "SETTLEMENT",
        }
    )
    db.close()

    root_after = {p.name for p in PROJECT_ROOT.iterdir() if p.is_file()}
    config_after = snapshot(real_config_dir)
    data_after = snapshot(real_data_dir)

    assert root_after == root_before, f"Ada file baru di root proyek: {root_after - root_before}"
    assert config_after == config_before, "Folder config/ asli tersentuh saat pengujian!"
    assert data_after == data_before, "Folder data/ asli tersentuh saat pengujian!"
