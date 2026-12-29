"""Build a deterministic manual installation archive; HACS uses the tagged source."""

from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "ir_pro"


def build(output: Path) -> dict:
    """Package only IR Pro runtime files, even in a developer checkout."""
    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    output.mkdir(exist_ok=True)
    archive_path = output / f"{COMPONENT.name}.zip"
    patterns = ("LICENSE", "manifest.json", "*.py", "frontend/*.js", "translations/*.json", "brand/*.png")
    files = [
        path for pattern in patterns for path in COMPONENT.glob(pattern)
        if path.is_file() and not path.is_symlink() and not path.name.startswith(".")
        and "Name clash" not in path.name and "sync-conflict" not in path.name
    ]
    # Windows sorts Path objects case-insensitively. Use the same archive
    # order there and on the Linux runners.
    files.sort(key=lambda path: path.relative_to(COMPONENT).as_posix())
    required = {"LICENSE", "__init__.py", "config_flow.py", "manifest.json", "frontend/ir-pro-panel.js",
                "ir_native.py", "ir_signals.py", "ir_codecs.py", "ir_remotes.py", "ir_tasmota.py",
                "translations/en.json", "translations/es.json", "brand/icon.png", "brand/icon@2x.png"}
    missing = required.difference(path.relative_to(COMPONENT).as_posix() for path in files)
    if missing:
        raise ValueError(f"Missing integration files: {sorted(missing)}")
    with ZipFile(archive_path, "w", compression=ZIP_DEFLATED) as archive:
        for path in files:
            info = ZipInfo(path.relative_to(COMPONENT.parent).as_posix())
            info.date_time = (1980, 1, 1, 0, 0, 0)
            info.create_system = 3
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    digest = sha256(archive_path.read_bytes()).hexdigest()
    receipt = {"version": manifest["version"], "file": archive_path.name, "sha256": digest, "files": len(files)}
    (output / "package.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


if __name__ == "__main__":
    print(json.dumps(build(ROOT / "dist")))
