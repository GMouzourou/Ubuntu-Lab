import argparse
import csv
import io
import socket
import sys
from pathlib import Path


REQUIRED_BACKENDS = ("rke2_api_backend", "rke2_supervisor_api_backend")


def backend_health_errors(stats):
    lines = [
        line[2:] if line.startswith("# ") else line
        for line in stats.splitlines()
    ]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    if not reader.fieldnames or not {"pxname", "svname", "status"}.issubset(reader.fieldnames):
        return ["HAProxy stats response has no usable CSV header"]

    healthy_servers = {backend: False for backend in REQUIRED_BACKENDS}
    for row in reader:
        backend = row.get("pxname")
        server = row.get("svname")
        status = row.get("status") or ""
        if backend in healthy_servers and server not in {"BACKEND", "FRONTEND"}:
            healthy_servers[backend] |= status.startswith("UP")

    return [
        f"{backend} has no healthy server"
        for backend, healthy in healthy_servers.items()
        if not healthy
    ]


def read_haproxy_stats(socket_path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(2)
        connection.connect(str(socket_path))
        connection.sendall(b"show stat\nquit\n")
        chunks = []
        while True:
            chunk = connection.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks).decode("utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--socket",
        type=Path,
        default=Path("/run/haproxy/admin.sock"),
    )
    args = parser.parse_args()

    try:
        errors = backend_health_errors(read_haproxy_stats(args.socket))
    except (OSError, UnicodeDecodeError) as error:
        print(f"HAProxy health check failed: {error}", file=sys.stderr)
        return 1

    if errors:
        print("; ".join(errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
