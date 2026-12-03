"""Create local demo secrets on fresh environments or perform read-only checks on existing setups."""

import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
SECRET_VARIABLES = {
    "POSTGRES_ADMIN_PASSWORD",
    "MEMBERSHIP_DB_PASSWORD",
    "PAYMENT_DB_PASSWORD",
    "BOOKING_DB_PASSWORD",
    "RABBITMQ_PASSWORD",
    "MEMBERSHIP_PAYMENT_TOKEN",
    "PAYMENT_MEMBERSHIP_TOKEN",
    "BOOKING_MEMBERSHIP_TOKEN",
    "DEMO_PASSWORD",
}


def find_openssl() -> str:
    executable = shutil.which("openssl")
    if executable:
        return executable
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            git_root = Path(git).resolve().parents[1]
            for relative_path in ("mingw64/bin/openssl.exe", "usr/bin/openssl.exe"):
                bundled = git_root / relative_path
                if bundled.is_file():
                    return str(bundled)
    raise SystemExit("Cần OpenSSL trên PATH hoặc OpenSSL đi kèm Git for Windows.")


def parse_env_keys(path: Path) -> dict[str, bool]:
    """Return map of key -> has_non_empty_value without exposing values."""
    result: dict[str, bool] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = bool(value.strip())
    return result


def verify_existing_setup(env_path: Path) -> None:
    """Read-only verification when .env already exists (preserves live secrets and data)."""
    secrets_dir = ROOT / ".secrets"
    private = secrets_dir / "jwt-private.pem"
    public = secrets_dir / "jwt-public.pem"

    errors: list[str] = []
    if not private.is_file():
        errors.append("Thiếu .secrets/jwt-private.pem")
    if not public.is_file():
        errors.append("Thiếu .secrets/jwt-public.pem")

    env_status = parse_env_keys(env_path)
    missing_vars = sorted(k for k in SECRET_VARIABLES if not env_status.get(k, False))
    if missing_vars:
        errors.append("Thiếu hoặc rỗng biến nền tảng trong .env: " + ", ".join(missing_vars))

    if errors:
        raise SystemExit(
            "Chế độ kiểm tra chỉ đọc (.env đã tồn tại — không tự ghi đè):\n- "
            + "\n- ".join(errors)
        )
    print("Read-only check passed: existing .env and JWT key pair are intact and unmodified.")


def prepare_keys_exclusive() -> None:
    directory = ROOT / ".secrets"
    directory.mkdir(exist_ok=True, mode=0o700)
    private = directory / "jwt-private.pem"
    public = directory / "jwt-public.pem"
    if private.is_file() and public.is_file():
        return
    if private.exists() or public.exists():
        raise SystemExit("Cặp khóa JWT không đầy đủ trong .secrets/. Khôi phục thủ công trước khi tiếp tục.")
    openssl = find_openssl()
    generated = subprocess.run(
        [openssl, "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
        capture_output=True,
        check=True,
    ).stdout
    descriptor = os.open(private, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as key_file:
        key_file.write(generated)
    generated_public = subprocess.run(
        [openssl, "pkey", "-in", str(private), "-pubout"], capture_output=True, check=True
    ).stdout
    descriptor_pub = os.open(public, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    with os.fdopen(descriptor_pub, "wb") as key_file:
        key_file.write(generated_public)


def main() -> None:
    destination = ROOT / ".env"
    if destination.exists():
        verify_existing_setup(destination)
        return

    prepare_keys_exclusive()
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    values = re.sub(
        r"(?m)^([A-Z_]+)=$",
        lambda match: match.group(0) + secrets.token_urlsafe(28)
        if match.group(1) in SECRET_VARIABLES
        else match.group(0),
        template,
    )
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as env_file:
        env_file.write(values)
    print("Fresh local .env and JWT keys created.")


if __name__ == "__main__":
    main()
