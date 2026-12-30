"""Report startup errors even when launched by pythonw.exe."""
import ctypes
import traceback

try:
    from app import main

    exit_code = main()
except Exception:
    ctypes.windll.user32.MessageBoxW(
        None, traceback.format_exc(), "Kantin's Catalogue", 0x10,
    )
    exit_code = 1

raise SystemExit(exit_code)
