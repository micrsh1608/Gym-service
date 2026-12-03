"""Package the current GymFlow source into a verified ZIP without local state."""

import argparse
import hashlib
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = {
    ".env.example", ".gitattributes", ".gitignore", "README.md",
    "GymFlow_2.0_Antigravity_Final.md",
    "GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md",
    "compose.yaml", "compose.firebase.yaml", "compose.booking-firebase.yaml",
}
TREE_NAMES = {"docs", "frontend", "infra", "scripts", "services"}
SOURCE_EXTENSIONS = {
    ".css", ".html", ".ini", ".js", ".mako", ".md", ".png", ".ps1", ".py",
    ".sh", ".ts", ".tsx", ".txt", ".webmanifest", ".webp", ".yaml",
}
SOURCE_NAMES = {".dockerignore", "Caddyfile", "Dockerfile"}
JSON_FILES = {"frontend/package.json", "frontend/package-lock.json", "frontend/tsconfig.json"}
REQUIRED_PWA_FILES = {
    "frontend/public/manifest.webmanifest",
    "frontend/public/sw.js",
    "frontend/public/icons/icon-192.png",
    "frontend/public/icons/icon-512.png",
    "frontend/public/icons/icon-maskable-512.png",
}
BLOCKED_DIRECTORIES = {".git", ".aws", ".codex", ".secrets", ".venv", "node_modules", "dist", "__pycache__", ".pytest_cache"}
SECRET_CONTENT_MARKERS = (
    *(f"-----BEGIN {kind}PRIVATE KEY-----".encode() for kind in ("", "RSA ", "EC ", "OPENSSH ")),
    b'"type": "service_account"',
    b'"private_key_id":',
    b"BEGIN PRIVATE KEY",
)


def included(path: Path) -> bool:
    if len(path.parts) == 1:
        return path.name in ROOT_FILES
    if path.as_posix() in JSON_FILES | {"deliverables/GymFlow-Kich-Ban-Demo.md"}:
        return True
    return (path.parts[0] in TREE_NAMES and not any(part in BLOCKED_DIRECTORIES for part in path.parts)
            and (path.suffix in SOURCE_EXTENSIONS or path.name in SOURCE_NAMES))


def create_archive(destination: Path) -> None:
    raw = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT)
    paths = sorted({Path(name) for name in raw.decode("utf-8").split("\0") if name and included(Path(name))})
    with NamedTemporaryFile(dir=destination.parent, prefix="gymflow-source-", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=7) as archive:
            for path in paths:
                source = ROOT / path
                if not source.is_file() or source.is_symlink() or not source.resolve().is_relative_to(ROOT):
                    raise ValueError(f"Not a regular workspace source: {path.as_posix()}")
                content = source.read_bytes()
                if path.as_posix() != "scripts/package_release.py" and any(marker in content for marker in SECRET_CONTENT_MARKERS):
                    raise ValueError(f"Secret/key marker detected at {path.as_posix()}")
                archive.writestr(ZipInfo.from_file(source, path.as_posix()), content, compress_type=ZIP_DEFLATED)
        with ZipFile(temporary) as archive:
            names = set(archive.namelist())
            if archive.testzip() or names != {path.as_posix() for path in paths}:
                raise RuntimeError("Archive verification did not match the source allowlist.")
            missing_pwa = REQUIRED_PWA_FILES - names
            if missing_pwa:
                raise RuntimeError(f"Missing required PWA assets in archive: {sorted(missing_pwa)}")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    print(f"{len(paths)} source files, SHA-256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    create_archive(args.destination.resolve())
