#!/usr/bin/env python3
"""Serve the wake lock test page over HTTPS with a throwaway self-signed certificate.

Run this on any machine on your network, then open the printed URL on the tablet.
"""
import functools
import http.server
import shutil
import socket
import ssl
import subprocess
import tempfile
from pathlib import Path

PORT = 8443
PAGE = Path(__file__).resolve().parent / "web" / "wakelock-test.html"


def lan_ip():
    # Connecting a UDP socket sends nothing; it only picks the outgoing interface.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]


def main():
    ip = lan_ip()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "www"
        root.mkdir()
        shutil.copy(PAGE, root / "index.html")
        cert, key = Path(tmp) / "cert.pem", Path(tmp) / "key.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
             "-subj", "/CN=frame-a-day-test", "-addext", f"subjectAltName=IP:{ip}",
             "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True,
        )
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
        server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        print(f"Open https://{ip}:{PORT}/ on the tablet and accept the certificate warning.")
        print("Press Ctrl+C to stop.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
