# Compiles uttt.c into the library the Python files use.
#
#     python build.py
#
# Run it again after changing uttt.c.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import glob
import os
import shutil
import subprocess

import fast_solve


def find_gcc() -> bool:
    # True if gcc can be run, adding its folder to PATH if that is what it takes.
    if shutil.which("gcc"):
        return True
    if os.name != "nt":
        return False
    local: str = os.environ.get("LOCALAPPDATA", "")
    program_files: str = os.environ.get("ProgramFiles", r"C:\Program Files")
    for pattern in (os.path.join(local, r"Microsoft\WinGet\Packages\*WinLibs*\mingw64\bin\gcc.exe"),
                    os.path.join(program_files, r"WinGet\Packages\*WinLibs*\mingw64\bin\gcc.exe"),
                    r"C:\msys64\ucrt64\bin\gcc.exe"):
        for found in glob.glob(pattern):
            os.environ["PATH"] = os.path.dirname(found) + os.pathsep + os.environ["PATH"]
            return True
    return False


def main() -> None:
    if not find_gcc():
        sys.exit("gcc was not found. On Windows: winget install BrechtSanders.WinLibs.POSIX.UCRT")
    try:
        fast_solve.build()
    except (OSError, subprocess.CalledProcessError) as problem:
        sys.exit(f"Could not build: {problem}\nClose any running solver windows and try again.")


if __name__ == "__main__":
    main()
