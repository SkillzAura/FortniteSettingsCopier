#!/usr/bin/env python3
"""Compile the modular fcss package into a single standalone .pyw file.

Usage:
    python build_onefile.py
    python build_onefile.py --output CustomName.pyw
    python build_onefile.py --exe    (runs PyInstaller if installed)
"""

import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys
import zlib


ROOT = Path(__file__).resolve().parent
PKG_DIR = ROOT / "fcss"
DEFAULT_OUTPUT = ROOT / "FortniteCloudSettingsSync_v6.pyw"

LOADER_TEMPLATE = r'''#!/usr/bin/env python3
"""
Fortnite Cloud Settings Sync Tool - Single-File Compiled Bundle (v6)
Auto-generated from the modular fcss/ package by build_onefile.py.
Edit modules in fcss/ and re-run build_onefile.py to regenerate.
"""

import base64
import importlib.abc
import importlib.util
import json
from pathlib import Path
import sys
import zlib

_MODULES_BLOB = {modules_blob}
_MODULES_SRC = json.loads(zlib.decompress(base64.b64decode(_MODULES_BLOB)).decode("utf-8"))


class _EmbeddedPackageLoader(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, modules: dict):
        self._modules = modules

    def find_spec(self, fullname, path, target=None):
        if fullname not in self._modules:
            return None
        is_pkg = fullname == "fcss" or any(k.startswith(fullname + ".") for k in self._modules)
        return importlib.util.spec_from_loader(fullname, self, is_package=is_pkg)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        source = self._modules[module.__name__]
        module.__file__ = f"<embedded:{module.__name__}>"
        if module.__spec__ and module.__spec__.submodule_search_locations is not None:
            module.__path__ = []
        exec(compile(source, module.__file__, "exec"), module.__dict__)


def _install_embedded_loader() -> None:
    if not any(isinstance(f, _EmbeddedPackageLoader) for f in sys.meta_path):
        sys.meta_path.insert(0, _EmbeddedPackageLoader(_MODULES_SRC))


def _bundle_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bootstrap() -> None:
    _install_embedded_loader()
    from fcss.utils import set_app_base_dir
    # Keep accounts.json, backups/, settings.json, sync_profiles.json next to this .pyw/exe (never AppData)
    set_app_base_dir(_bundle_base_dir())


if __name__ == "__main__":
    bootstrap()
    from fcss.app import main
    main()
'''


def collect_modules() -> dict:
    modules = {}
    for py_file in sorted(PKG_DIR.glob("*.py")):
        if py_file.name == "__init__.py":
            mod_name = "fcss"
        else:
            mod_name = f"fcss.{py_file.stem}"
        modules[mod_name] = py_file.read_text(encoding="utf-8")
    return modules


def build_single_pyw(output_path: Path) -> None:
    modules = collect_modules()
    if "fcss" not in modules or "fcss.app" not in modules:
        raise RuntimeError(f"Expected fcss/__init__.py and fcss/app.py under {PKG_DIR}")

    payload_bytes = json.dumps(modules, ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(payload_bytes, level=9)
    b64 = base64.b64encode(compressed).decode("ascii")
    # Wrap base64 cleanly for readable file output
    chunks = [b64[i:i + 100] for i in range(0, len(b64), 100)]
    blob_literal = "(\n" + "\n".join(f'    "{c}"' for c in chunks) + "\n)"

    output_source = LOADER_TEMPLATE.replace("{modules_blob}", blob_literal)
    output_path.write_text(output_source, encoding="utf-8")
    print(f"Bundled {len(modules)} modules into {output_path} ({len(output_source):,} bytes)")


def build_exe() -> int:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--name",
        "FortniteCloudSettingsSync_v6",
        str(ROOT / "main.py"),
    ]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd, cwd=str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile fcss package into a single file.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output .pyw path")
    parser.add_argument("--exe", action="store_true", help="Also build a standalone .exe via PyInstaller")
    args = parser.parse_args()

    build_single_pyw(args.output.resolve())
    if args.exe:
        raise SystemExit(build_exe())


if __name__ == "__main__":
    main()
