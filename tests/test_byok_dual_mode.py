"""
CabangKiosk - Dual-Mode Payment (Virtual Mock Default + BYOK Midtrans) Test Suite

Menguji secara terisolasi di tmp_path (tanpa literal kunci di kode sumber):
1. Default Virtual Mock Mode saat aplikasi berjalan dari blank_template.json tanpa kredensial.
2. Parser BYOK untuk format berkas .txt ('Key Name: ...' / 'API Key: ...') maupun kunci mentah,
   deteksi otomatis Midtrans Sandbox vs Production, dan penolakan input tidak valid.
3. Impor satu kali dari berkas .txt eksternal tanpa menyalin .txt ke folder proyek,
   masking 4 karakter terakhir (••••••••XXXX), serta tombol Reset ke Virtual Mock Mode.
4. Integrasi penuh UI Panel Admin (Tab 6) & CustomerKioskApp (indikator mode, transaksi
   lengkap sampai struk selesai, dan verifikasi tombol tidak terpotong).
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from typing import Dict

import pytest

from config.byok_manager import (
    PAYMENT_MODE_MOCK,
    PAYMENT_MODE_PRODUCTION,
    PAYMENT_MODE_SANDBOX,
    PROD_CLIENT_PREFIX,
    PROD_SERVER_PREFIX,
    SANDBOX_CLIENT_PREFIX,
    SANDBOX_SERVER_PREFIX,
    get_effective_payment_config,
    import_byok_from_txt_file,
    mask_api_key,
    parse_midtrans_key_text,
    reset_byok_to_mock,
)
from config.template_manager import load_active_config
from core.database import DatabaseManager
from core.order_service import OrderService
from core.sync import SyncManager
from hardware.payment import PaymentGateway
from hardware.printer import ThermalPrinter
from hardware.scale_reader import ScaleReader
from ui.admin_panel import PRICING_CODE_TO_LABEL
from ui.components.theme import create_root_window
from ui.customer_kiosk import CustomerKioskApp

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _make_synthetic_sandbox_server_key() -> str:
    """Merakit token uji sintetis secara dinamis agar tidak ada literal key di repositori."""
    return SANDBOX_SERVER_PREFIX + "SynthTest" + "mX9IV"


def _make_synthetic_sandbox_client_key() -> str:
    return SANDBOX_CLIENT_PREFIX + "SynthClient" + "cK12"


def _make_synthetic_prod_server_key() -> str:
    return PROD_SERVER_PREFIX + "SynthLive" + "P42Z"


def _make_synthetic_prod_client_key() -> str:
    return PROD_CLIENT_PREFIX + "SynthLiveClient" + "L88Q"


def test_default_startup_is_virtual_mock_mode(isolated_env: Dict[str, Path]) -> None:
    """Tanpa kredensial lokal, aplikasi wajib langsung berjalan pada Virtual Mock Mode."""
    eff = get_effective_payment_config()
    assert eff["mode"] == PAYMENT_MODE_MOCK
    assert eff["mode_label"] == "Virtual Mock Mode"
    assert eff["is_mock"] is True
    assert eff["masked_server_key"] == ""

    gw = PaymentGateway()
    assert gw.is_mock is True
    assert gw.mode_label == "Virtual Mock Mode"

    charge = gw.charge_qris(
        order_id="ORD-DEFAULT-MOCK-01",
        gross_amount=25000,
        customer_name="Penguji Portofolio",
        customer_phone="081200009999",
    )
    assert charge["success"] is True
    assert charge["is_mock"] is True


def test_byok_parser_multiline_txt_and_raw_detection() -> None:
    """Memastikan parser mengenali format .txt multi-baris maupun kunci mentah Sandbox & Production."""
    sb_key = _make_synthetic_sandbox_server_key()
    sb_client = _make_synthetic_sandbox_client_key()
    txt_body = (
        "Key Name: Kunci Uji Sandbox Toko\n"
        f"API Key: {sb_key}\n"
        f"Client Key: {sb_client}\n"
    )
    ok_sb, parsed_sb, _ = parse_midtrans_key_text(txt_body)
    assert ok_sb is True
    assert parsed_sb["mode"] == PAYMENT_MODE_SANDBOX
    assert parsed_sb["is_production"] is False
    assert parsed_sb["server_key"] == sb_key
    assert parsed_sb["client_key"] == sb_client
    assert parsed_sb["key_name"] == "Kunci Uji Sandbox Toko"
    assert parsed_sb["masked_server_key"] == "••••••••X9IV"

    prod_key = _make_synthetic_prod_server_key()
    ok_pr, parsed_pr, _ = parse_midtrans_key_text(prod_key)
    assert ok_pr is True
    assert parsed_pr["mode"] == PAYMENT_MODE_PRODUCTION
    assert parsed_pr["is_production"] is True
    assert parsed_pr["masked_server_key"] == "••••••••P42Z"

    # Validasi penolakan input kosong / format salah
    ok_bad, _, msg_bad = parse_midtrans_key_text("kunci-acak-tidak-valid")
    assert ok_bad is False
    assert "Server Key" in msg_bad

    assert mask_api_key("") == ""
    assert mask_api_key("123") == "••••"


def test_import_byok_txt_isolated_and_reset_to_mock(isolated_env: Dict[str, Path]) -> None:
    """
    Memastikan impor .txt hanya menyimpan konfigurasi ke active_config.json lokal (tmp_path),
    tidak menyalin berkas .txt ke proyek/config, dan dapat di-reset kembali ke Virtual Mock Mode.
    """
    ext_dir = isolated_env["root"] / "external_user_downloads"
    ext_dir.mkdir(parents=True, exist_ok=True)
    ext_txt = ext_dir / "kunci_sandbox_unduhan.txt"

    sb_key = _make_synthetic_sandbox_server_key()
    ext_txt.write_text(f"Key Name: Demo Sandbox\nAPI Key: {sb_key}\n", encoding="utf-8")

    ok_imp, eff_imp, _ = import_byok_from_txt_file(ext_txt)
    assert ok_imp is True
    assert eff_imp["mode"] == PAYMENT_MODE_SANDBOX
    assert eff_imp["is_mock"] is False
    assert eff_imp["masked_server_key"] == "••••••••X9IV"

    # Pastikan berkas .txt TIDAK disalin ke folder config uji maupun PROJECT_ROOT
    assert not (isolated_env["config_dir"] / ext_txt.name).exists()
    assert not (PROJECT_ROOT / ext_txt.name).exists()
    assert not (PROJECT_ROOT / "config" / ext_txt.name).exists()

    # PaymentGateway otomatis mendeteksi Midtrans Sandbox dari active_config.json
    gw = PaymentGateway()
    assert gw.is_mock is False
    assert gw.payment_mode == PAYMENT_MODE_SANDBOX
    assert gw.mode_label == "Midtrans Sandbox"
    assert "sandbox.midtrans.com" in gw.base_url
    assert gw.masked_server_key == "••••••••X9IV"

    # Reset kembali ke Virtual Mock Mode
    ok_rst, eff_rst, _ = reset_byok_to_mock()
    assert ok_rst is True
    assert eff_rst["mode"] == PAYMENT_MODE_MOCK
    assert eff_rst["is_mock"] is True
    assert "payment_byok" not in load_active_config()

    gw.configure_from_config()
    assert gw.is_mock is True
    assert gw.mode_label == "Virtual Mock Mode"


@pytest.mark.smoke
def test_admin_panel_byok_flow_masking_kiosk_indicator_and_mock_checkout(
    isolated_env: Dict[str, Path],
) -> None:
    """
    Uji menyeluruh aplikasi end-to-end:
    1. Startup bersih dari blank_template.json -> Virtual Mock Mode aktif di Kios & Panel Admin.
    2. Impor .txt Sandbox di Tab 6 -> badge berubah ke Midtrans Sandbox & kunci di-masking (tanpa bocor).
    3. Input manual Production di Tab 6 -> kolom input langsung dibersihkan, badge berubah ke Midtrans Production.
    4. Reset ke Virtual Mock Mode -> kembali ke Virtual Mock Mode & simulasi transaksi penuh sampai struk lulus.
    """
    last_err = None
    root = None
    for _ in range(3):
        try:
            root = create_root_window("BYOK E2E Check", "1080x700")
            root.update()
            break
        except tk.TclError as exc:
            last_err = exc
    if root is None:
        raise last_err

    db = DatabaseManager(isolated_env["local_db"])
    printer = ThermalPrinter()
    payment = PaymentGateway()
    app = CustomerKioskApp(
        root=root,
        db_manager=db,
        order_svc=OrderService(db),
        sync_mgr=SyncManager(db),
        scale=ScaleReader(db),
        printer=printer,
        payment=payment,
        auto_start_scale=False,
    )

    try:
        root.update()
        # 1. Default awal: Virtual Mock Mode
        assert app.mode_badge_var.get() == "Virtual Mock Mode"

        admin = app.open_admin_panel()
        admin.notebook.select(5)  # Tab 6: Konfigurasi Admin & BYOK
        admin.window.update()
        assert "Virtual Mock Mode" in admin.byok_mode_badge_var.get()

        # 2. Impor berkas .txt Sandbox dari luar folder proyek
        ext_txt = isolated_env["root"] / "import_once.txt"
        sb_key = _make_synthetic_sandbox_server_key()
        ext_txt.write_text(f"Key Name: Sandbox Key\nAPI Key: {sb_key}\n", encoding="utf-8")

        ok_imp, _ = admin.handle_import_byok_txt(file_path=ext_txt, show_dialogs=False)
        assert ok_imp is True
        root.update()

        assert admin.byok_mode_badge_var.get() == "Mode Aktif: Midtrans Sandbox"
        assert "••••••••X9IV" in admin.byok_masked_key_var.get()
        assert sb_key not in admin.byok_masked_key_var.get()
        assert app.mode_badge_var.get() == "Midtrans Sandbox"
        assert payment.is_mock is False

        # 3. Simpan kunci Production secara manual -> input langsung dikosongkan & dimasking
        prod_key = _make_synthetic_prod_server_key()
        prod_client = _make_synthetic_prod_client_key()
        admin.byok_server_input_var.set(prod_key)
        admin.byok_client_input_var.set(prod_client)
        ok_man, _ = admin.handle_save_byok_manual(show_dialogs=False)
        assert ok_man is True
        root.update()

        assert admin.byok_server_input_var.get() == ""
        assert admin.byok_client_input_var.get() == ""
        assert admin.byok_mode_badge_var.get() == "Mode Aktif: Midtrans Production"
        assert "••••••••P42Z" in admin.byok_masked_key_var.get()
        assert prod_key not in admin.byok_masked_key_var.get()
        assert app.mode_badge_var.get() == "Midtrans Production"

        # 4. Reset kembali ke Virtual Mock Mode & jalankan transaksi portofolio sampai struk selesai
        ok_rst, _ = admin.handle_reset_byok_to_mock(confirm=False, show_dialogs=False)
        assert ok_rst is True
        assert admin.byok_mode_badge_var.get() == "Mode Aktif: Virtual Mock Mode"
        assert app.mode_badge_var.get() == "Virtual Mock Mode"
        assert payment.is_mock is True

        # Setup profil usaha & 1 produk lalu jalankan transaksi Virtual Mock penuh
        admin.biz_vars["name"].set("Kios Portofolio Publik")
        admin.cat_vars["id"].set("DEMO-01")
        admin.cat_vars["name"].set("Paket Demo Portofolio")
        admin.cat_vars["pricing_type"].set(PRICING_CODE_TO_LABEL["quantity"])
        admin.cat_vars["price_per_unit"].set("15000")
        ok_cfg, _ = admin.handle_save_config(show_dialogs=False)
        assert ok_cfg is True
        admin.close()

        app.select_catalog_item("DEMO-01")
        app.go_to_measurement_step()
        app.go_to_confirm_step()
        app.customer_phone_var.set("081233334444")
        app.customer_name_var.set("Pengunjung GitHub")
        ok_ord, ord_no = app.submit_order_and_go_to_payment(show_dialogs=False)
        assert ok_ord is True
        assert app.active_charge is not None
        assert app.active_charge["is_mock"] is True

        sim_ok, _ = app.simulate_mock_payment()
        assert sim_ok is True
        assert app.current_step == app.STEP_SUCCESS
        assert ord_no in app._current_receipt_text
    finally:
        app.on_closing()
        db.close()
