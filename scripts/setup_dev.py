"""Create local demo secrets without replacing existing configuration."""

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


def prepare_keys() -> None:
    directory = ROOT / ".secrets"
    directory.mkdir(exist_ok=True, mode=0o700)
    private = directory / "jwt-private.pem"
    public = directory / "jwt-public.pem"
    if private.is_file() and public.is_file():
        return
    if public.exists() and not private.exists():
        raise SystemExit("Thiếu khóa JWT riêng. Khôi phục cặp khóa trước khi tiếp tục.")
    openssl = find_openssl()
    if not private.exists():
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
    with public.open("xb") as key_file:
        key_file.write(generated_public)


def main() -> None:
    prepare_keys()
    destination = ROOT / ".env"
    if not destination.exists():
        template = (ROOT / ".env.example").read_text(encoding="utf-8")
        values = re.sub(
            r"(?m)^([A-Z_]+)=$",
            lambda match: match.group(0) + secrets.token_urlsafe(28)
            if match.group(1) in SECRET_VARIABLES else match.group(0),
            template,
        )
        descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as env_file:
            env_file.write(values)
    print("Local .env and JWT keys are ready.")


if __name__ == "__main__":
    main()
