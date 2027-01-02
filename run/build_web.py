# Builds the browser version: docs/index.html, one file with the solver inside.
# Needs clang with WebAssembly support (clang and wasm-ld, from LLVM).
#
#     python run/build_web.py
import base64, hashlib, os, shutil, subprocess, sys, tempfile

import build_solver

ROOT = build_solver.ROOT
WEB = os.path.join(ROOT, "web")
PAGE = os.path.join(ROOT, "docs", "index.html")
VERSION = os.path.join(ROOT, "docs", "version.txt")     # the page asks whether it is the newest
EXPORTS = ("uttt_init", "uttt_set_weights", "uttt_new_solve", "uttt_search", "uttt_lookwindow", "calloc")


def build() -> None:
    if not shutil.which("clang"):
        sys.exit("clang is needed (install LLVM). docs/index.html was not changed.")
    # your switches from core/config.py, with smaller tables for phones
    switches = [flag for flag in build_solver.speedup_flags()
                if not flag.startswith(("-DSMALL_BITS", "-DALONE_BITS", "-DOPT_HIDE_TLS",
                                        "-DOPT_OWN_SMALL", "-DOPT_TEAM"))]     # one thread here
    with tempfile.TemporaryDirectory() as folder:
        wasm = os.path.join(folder, "uttt.wasm")
        subprocess.run(["clang", "--target=wasm32", "-O3", "-nostdlib", "-msimd128", "-mbulk-memory",
                        "-I", os.path.join(WEB, "include"), "-DUTTT_LIB", *switches,
                        "-DSMALL_BITS=15", "-DALONE_BITS=15", "-DAHEAD=(1<<18)", "-DOPT_HIDE_TLS=0",
                        "-Wl,--no-entry", "-Wl,--strip-all", "-Wl,-z,stack-size=1048576",
                        *[f"-Wl,--export={name}" for name in EXPORTS],
                        "-o", wasm, os.path.join(ROOT, "core", "uttt.c"), os.path.join(WEB, "libc.c")],
                       check=True)
        with open(wasm, "rb") as file:
            code = base64.b64encode(file.read()).decode()
    weights = ""
    if build_solver.load_weights() is not None:
        with open(build_solver.WEIGHTS_FILE, "rb") as file:
            weights = base64.b64encode(file.read()).decode()
    with open(os.path.join(WEB, "page.html"), encoding="utf-8") as file:
        page = file.read().replace("__WASM__", code).replace("__WEIGHTS__", weights)
    version = hashlib.sha256(page.encode()).hexdigest()[:10]
    page = page.replace("__VERSION__", version)
    os.makedirs(os.path.dirname(PAGE), exist_ok=True)
    with open(PAGE, "w", encoding="utf-8", newline="\n") as file:
        file.write(page)
    with open(VERSION, "w", encoding="utf-8", newline="\n") as file:
        file.write(version + "\n")
    print(f"Built {PAGE} ({len(page) // 1000} KB)")


if __name__ == "__main__":
    build()
