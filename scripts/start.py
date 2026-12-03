"""Start the local GymFlow stack, including first-run setup."""

import argparse
import os
import shutil
import subprocess
import sys
from urllib.error import URLError

from demo import Client, seed_classes
from setup_dev import ROOT, main as prepare_local_config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--demo",
        action=argparse.BooleanOptionalAction,
        help="seed demo data explicitly or skip it with --no-demo",
    )
    args = parser.parse_args()

    docker = shutil.which("docker")
    if not docker:
        raise SystemExit("Cần cài Docker Desktop hoặc Docker Engine cùng Docker Compose.")

    def run(*arguments: str, capture: bool = False) -> str:
        result = subprocess.run(
            [docker, *arguments], cwd=ROOT, check=True, text=True,
            encoding="utf-8", capture_output=capture,
        )
        return result.stdout.strip() if capture else ""

    if run("info", "--format", "{{.OSType}}", capture=True) != "linux":
        raise SystemExit("GymFlow cần Docker ở chế độ Linux containers.")

    env_file = ROOT / ".env"
    pending = ROOT / ".secrets" / "demo-seed-pending"
    if not env_file.exists():
        project = os.environ.get("COMPOSE_PROJECT_NAME") or "gymflow"
        existing = run(
            "volume", "ls", "--quiet",
            "--filter", f"label=com.docker.compose.project={project}",
            "--filter", "label=com.docker.compose.volume=postgres-data",
            capture=True,
        )
        if existing:
            raise SystemExit(
                f"Project Docker {project} đã có dữ liệu PostgreSQL. "
                "Hãy khôi phục .env và cặp khóa JWT của project để tiếp tục."
            )
        if args.demo is not False:
            pending.parent.mkdir(exist_ok=True, mode=0o700)
            pending.write_text(project, encoding="utf-8")

    prepare_local_config()
    compose = ["compose", "--env-file", ".env", "-f", "compose.yaml"]
    # Use Compose interpolation for dotenv quoting and process-environment overrides.
    settings = dict(
        line.split("=", 1)
        for line in run(*compose, "config", "--environment", capture=True).splitlines()
        if "=" in line
    )
    for prefix, overlay in (
        ("FIREBASE", "compose.firebase.yaml"),
        ("BOOKING_FIREBASE", "compose.booking-firebase.yaml"),
    ):
        if settings.get(f"{prefix}_STORAGE_BUCKET") and settings.get(f"{prefix}_CREDENTIALS_SOURCE"):
            compose.extend(("-f", overlay))

    project = settings["COMPOSE_PROJECT_NAME"]
    pending_demo = pending.is_file() and pending.read_text(encoding="utf-8") == project
    demo_allowed = (settings.get("APP_ENV") or "development") in {"development", "test"}
    if args.demo and not demo_allowed:
        raise SystemExit("Chỉ nạp dữ liệu mẫu khi APP_ENV là development hoặc test.")
    seed = demo_allowed and (pending_demo if args.demo is None else args.demo)

    print("Đang dựng image và chờ các dịch vụ GymFlow sẵn sàng...", flush=True)
    run(*compose, "up", "-d", "--build", "--wait", "--wait-timeout", "180")
    port = settings.get("GATEWAY_PORT") or "8080"
    client = Client(f"http://127.0.0.1:{port}", settings.get("DEMO_PASSWORD", ""))
    if client.call("/health")[1] != {"status": "ok", "service": "gateway"}:
        raise SystemExit("Cổng ứng dụng chưa trả về trạng thái sẵn sàng của GymFlow.")
    if seed:
        run(*compose, "exec", "-T", "membership", "python", "-m", "app.seed")
        seed_classes(client)
        print("Tài khoản mẫu admin@gymflow.test dùng DEMO_PASSWORD trong .env.")
    if pending_demo:
        pending.unlink(missing_ok=True)
    print(f"GymFlow sẵn sàng tại http://localhost:{port}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr.strip(), file=sys.stderr)
        raise SystemExit(f"Lệnh Docker thất bại (mã {error.returncode}).")
    except (URLError, RuntimeError) as error:
        raise SystemExit(str(error))
