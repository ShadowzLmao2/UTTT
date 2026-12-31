# Double-click to open the game window, with no terminal. Shortcuts can point here.
# Anything the game prints goes to UTTT.log, next to this file.

import os
import sys
import traceback

ROOT: str = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "run"))
sys.path.insert(1, os.path.join(ROOT, "core"))

if __name__ == "__main__":      # the solver processes load this file too
    if sys.stdout is None:      # started without a terminal
        sys.stdout = sys.stderr = open(os.path.join(ROOT, "UTTT.log"), "w", encoding="utf-8", buffering=1)
    try:
        import gui
        gui.main()
    except Exception:
        error: str = traceback.format_exc()
        print(error)
        if os.name == "nt":     # otherwise nothing would show at all
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, error[-1500:], "UTTT could not start", 0x10)
