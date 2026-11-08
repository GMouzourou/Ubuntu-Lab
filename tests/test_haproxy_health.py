import socket
import tempfile
import threading
import unittest
from pathlib import Path

from scripts.check_haproxy_backends import backend_health_errors, read_haproxy_stats


HEADER = "# pxname,svname,status"


class HAProxyHealthTests(unittest.TestCase):
    def test_accepts_each_required_backend_with_an_up_server(self):
        stats = "\n".join(
            (
                HEADER,
                "rke2_api_backend,node1,UP",
                "rke2_supervisor_api_backend,node2,UP",
            )
        )
        self.assertEqual([], backend_health_errors(stats))

    def test_rejects_backend_without_a_healthy_server(self):
        stats = "\n".join(
            (
                HEADER,
                "rke2_api_backend,node1,DOWN",
                "rke2_supervisor_api_backend,node2,UP",
            )
        )
        self.assertEqual(
            ["rke2_api_backend has no healthy server"],
            backend_health_errors(stats),
        )

    def test_rejects_missing_backend_and_malformed_stats(self):
        stats = "\n".join(
            (
                HEADER,
                "rke2_api_backend,node1,UP",
            )
        )
        self.assertEqual(
            ["rke2_supervisor_api_backend has no healthy server"],
            backend_health_errors(stats),
        )
        self.assertEqual(
            ["HAProxy stats response has no usable CSV header"],
            backend_health_errors("not HAProxy stats"),
        )

    def test_reads_stats_from_the_unix_socket(self):
        response = f"{HEADER}\nrke2_api_backend,node1,UP\n".encode()
        requests = []
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "haproxy.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(socket_path))
                server.listen(1)

                def serve_stats():
                    connection, _ = server.accept()
                    with connection:
                        requests.append(connection.recv(128))
                        connection.sendall(response)

                worker = threading.Thread(target=serve_stats)
                worker.start()
                stats = read_haproxy_stats(socket_path)
                worker.join()

        self.assertEqual(response.decode(), stats)
        self.assertEqual([b"show stat\nquit\n"], requests)


if __name__ == "__main__":
    unittest.main()
