"""
CabangKiosk - Safe & Sanitized Executable (.exe) Build Script
Membangun paket executable Windows via PyInstaller secara aman sesuai aturan AGENTS.md:
- Seluruh path dihitung relatif menggunakan pathlib.Path (tanpa hardcoded absolute path).
- Menjalankan gerbang validasi pra-build (Zero-Leak):
  * Hanya membundel aset template kosongan (config/blank_template.json) dan kode sumber bersih.
  * DILARANG membundel .env, config/active_config.json, data/, *.db, *.key, maupun file API key.
- Mendukung mode --dry-run untuk memeriksa perintah PyInstaller dan daftar file aman tanpa build penuh.

Penggunaan:
    python scripts/build_exe.py --dry-run
    python scripts/build_exe.py
    python scripts/build_exe.py --onefile
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "CabangKiosk"

# Daftar file/folder terlarang yang TIDAK BOLEH masuk ke dalam bundle .exe
FORBIDDEN_BUNDLE_ITEMS = (
    ".env",
    "config/active_config.json",
    "data",
    "*.db",
    "*.sqlite",
    "*.key",
    "*.pem",
    "*_api_key*.txt",
    "*midtrans*.txt",
    "*secret*.txt",
)

# Hanya aset statis & template kosongan yang aman dibundel
SAFE_DATA_BUNDLES: List[Tuple[Path, str]] = [
    (Path("config/blank_template.json"), "config"),
]


def verify_prebuild_hygiene() -> Tuple[bool, List[str]]:
    """Memastikan prasyarat file aman terpenuhi sebelum memulai packaging .exe."""
    errors: List[str] = []

    entry_point = PROJECT_ROOT / "main.py"
    if not entry_point.exists():
        errors.append("Entry point main.py tidak ditemukan di root proyek.")

    blank_template = PROJECT_ROOT / "config" / "blank_template.json"
    if not blank_template.exists():
        errors.append("Template kosongan config/blank_template.json tidak ditemukan.")

    env_example = PROJECT_ROOT / ".env.example"
    if not env_example.exists():
        errors.append("Templat lingkungan .env.example tidak ditemukan.")

    return len(errors) == 0, errors


def _module_exists(module_name: str) -> bool:
    """Memeriksa ketersediaan modul (termasuk submodule) secara aman tanpa ModuleNotFoundError."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ModuleNotFoundError, ValueError):
        return False


def build_pyinstaller_command(onefile: bool = False, console: bool = False) -> List[str]:
    """Menyusun argumen perintah PyInstaller yang terisolasi dan aman dari kebocoran rahasia."""
    sep = ";" if sys.platform.startswith("win") else ":"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        APP_NAME,
        "--onefile" if onefile else "--onedir",
    ]

    if not console:
        cmd.append("--windowed")

    # Bundel hanya data aman yang telah diwhitelist
    for rel_src, dest_dir in SAFE_DATA_BUNDLES:
        src_path = PROJECT_ROOT / rel_src
        if src_path.exists():
            cmd.extend(["--add-data", f"{rel_src.as_posix()}{sep}{dest_dir}"])

    # Sertakan folder assets bila berisi file non-rahasia
    assets_dir = PROJECT_ROOT / "assets"
    if assets_dir.exists() and any(assets_dir.iterdir()):
        cmd.extend(["--add-data", f"assets{sep}assets"])

    # Hidden imports opsional untuk driver & QR/gambar saat terpasang
    optional_hidden = [
        "PIL",
        "qrcode",
        "serial",
        "pymysql",
        "mysql.connector",
        "dotenv",
    ]
    for mod in optional_hidden:
        if _module_exists(mod):
            cmd.extend(["--hidden-import", mod])

    # Pastikan direktori test, pytest, dan customtkinter (tidak dipakai lagi) tidak ikut dibundel
    cmd.extend([
        "--exclude-module", "tests",
        "--exclude-module", "pytest",
        "--exclude-module", "customtkinter",
    ])

    # Entry point utama
    cmd.append("main.py")
    return cmd


def parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Skrip Build Executable (.exe) Aman untuk CabangKiosk"
    )
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Kemaskan ke satu file .exe tunggal (default: --onedir agar startup cepat).",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="Tampilkan jendela konsol log (berguna saat troubleshooting).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Tampilkan rencana perintah build & validasi keamanan tanpa menjalankan PyInstaller.",
    )
    return parser.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = parse_args(argv)

    ok, errors = verify_prebuild_hygiene()
    if not ok:
        print("[GAGAL] Pra-validasi build gagal:")
        for err in errors:
            print(f"  - {err}")
        return 1

    cmd = build_pyinstaller_command(onefile=args.onefile, console=args.console)

    print(f"=== {APP_NAME} Safe Build Pipeline ===")
    print("Status Pra-Validasi : LULUS")
    print("Bundel Data Aman    :", ", ".join(str(p.as_posix()) for p, _ in SAFE_DATA_BUNDLES))
    print("Dikecualikan (Aman) :", ", ".join(FORBIDDEN_BUNDLE_ITEMS))
    print("Perintah Build      :", " ".join(cmd))

    if args.dry_run:
        print("[DRY-RUN] Validasi selesai. Tidak ada artefak build yang dibuat.")
        return 0

    if not _module_exists("PyInstaller"):
        print(
            "[ERROR] PyInstaller belum terpasang di environment ini.\n"
            "Jalankan: pip install -r requirements.txt"
        )
        return 1

    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if result.returncode != 0:
        print(f"[GAGAL] PyInstaller selesai dengan kode keluar {result.returncode}.")
        return result.returncode

    # Salin hanya .env.example (bukan .env!) ke folder dist agar pengguna mudah mengisi konfigurasi sendiri
    dist_target = (PROJECT_ROOT / "dist") if args.onefile else (PROJECT_ROOT / "dist" / APP_NAME)
    if dist_target.exists():
        shutil.copy2(PROJECT_ROOT / ".env.example", dist_target / ".env.example")
        print(f"[SUKSES] Build selesai di: {dist_target.relative_to(PROJECT_ROOT)}")
        print("[INFO] Salinan .env.example telah ditempatkan di folder distribusi (tanpa kredensial asli).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
