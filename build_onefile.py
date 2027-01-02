#!/usr/bin/env python3
"""Compile the modular fcss package into a versioned release bundle under releases/<tag>/.

Usage:
    python build_onefile.py
    python build_onefile.py --version v1.1
    python build_onefile.py --version v1.1 --exe
"""

import argparse
import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile
import zlib


ROOT = Path(__file__).resolve().parent
PKG_DIR = ROOT / "fcss"
RELEASES_DIR = ROOT / "releases"
REQUIREMENTS_FILE = ROOT / "requirements.txt"

README_TXT = """FortniteSettingsCopier {tag}

Setup & Launch:
- Run: pip install -r requirements.txt
- Double-click FortniteSettingsCopier.pyw to launch

Note: accounts.json (and any backups) are created locally in the same folder — don't share them.
"""

LOADER_TEMPLATE = r'''#!/usr/bin/env python3
"""
FortniteSettingsCopier - Single-File Compiled Bundle ({tag})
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
    # Keep config/ (accounts.json, backups/, settings.json) next to this .pyw/exe
    set_app_base_dir(_bundle_base_dir())


if __name__ == "__main__":
    bootstrap()
    from fcss.app import main
    main()
'''


def read_default_version() -> str:
    const_path = PKG_DIR / "constants.py"
    text = const_path.read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*:\s*str\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "v1.0"


def collect_modules(version_tag: str) -> dict:
    modules = {}
    for py_file in sorted(PKG_DIR.glob("*.py")):
        mod_name = "fcss" if py_file.name == "__init__.py" else f"fcss.{py_file.stem}"
        source = py_file.read_text(encoding="utf-8")
        if mod_name == "fcss.constants":
            source = re.sub(
                r'(APP_VERSION\s*:\s*str\s*=\s*)"[^"]+"',
                rf'\1"{version_tag}"',
                source,
                count=1,
            )
        modules[mod_name] = source
    return modules


def build_release(version_tag: str) -> tuple[Path, Path]:
    tag = version_tag.strip()
    if not tag:
        raise ValueError("Version tag cannot be empty.")

    release_dir = RELEASES_DIR / tag
    release_dir.mkdir(parents=True, exist_ok=True)
    output_pyw = release_dir / "FortniteSettingsCopier.pyw"
    output_zip = release_dir / f"FortniteSettingsCopier-{tag}.zip"

    modules = collect_modules(tag)
    if "fcss" not in modules or "fcss.app" not in modules:
        raise RuntimeError(f"Expected fcss/__init__.py and fcss/app.py under {PKG_DIR}")

    payload_bytes = json.dumps(modules, ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(payload_bytes, level=9)
    b64 = base64.b64encode(compressed).decode("ascii")
    chunks = [b64[i:i + 100] for i in range(0, len(b64), 100)]
    blob_literal = "(\n" + "\n".join(f'    "{c}"' for c in chunks) + "\n)"

    output_source = (
        LOADER_TEMPLATE
        .replace("{tag}", tag)
        .replace("{modules_blob}", blob_literal)
    )
    output_pyw.write_text(output_source, encoding="utf-8")

    # Remove stale root-level FortniteSettingsCopier.pyw if present
    stale_root = ROOT / "FortniteSettingsCopier.pyw"
    if stale_root.is_file():
        try:
            stale_root.unlink()
        except OSError:
            pass

    readme_bytes = README_TXT.format(tag=tag).encode("utf-8")
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(output_pyw, arcname="FortniteSettingsCopier.pyw")
        if REQUIREMENTS_FILE.is_file():
            zf.write(REQUIREMENTS_FILE, arcname="requirements.txt")
        zf.writestr("README.txt", readme_bytes)

    print(f"Bundled {len(modules)} modules -> {output_pyw} ({output_pyw.stat().st_size:,} bytes)")
    print(f"Created release archive  -> {output_zip} ({output_zip.stat().st_size:,} bytes)")
    return output_pyw, output_zip


def build_exe() -> int:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--name",
        "FortniteSettingsCopier",
        str(ROOT / "main.py"),
    ]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd, cwd=str(ROOT))


def main() -> None:
    default_tag = read_default_version()
    parser = argparse.ArgumentParser(description="Build a versioned FortniteSettingsCopier release.")
    parser.add_argument("--version", "-v", dest="version", default=None, help=f"Release version tag (e.g. {default_tag})")
    parser.add_argument("--exe", action="store_true", help="Also build a standalone .exe via PyInstaller")
    args = parser.parse_args()

    tag = args.version
    if not tag:
        if sys.stdin.isatty():
            entered = input(f"Release version tag [{default_tag}]: ").strip()
            tag = entered or default_tag
        else:
            tag = default_tag

    build_release(tag)
    if args.exe:
        raise SystemExit(build_exe())


if __name__ == "__main__":
    main()
