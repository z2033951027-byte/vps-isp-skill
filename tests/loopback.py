"""Local integration test. No ISP account or public listener required."""

import base64
import hashlib
import json
import os
import socket
import socketserver
import ssl
import subprocess as sp
import tempfile
import threading
import time
from pathlib import Path

assets = Path(__file__).resolve().parents[1] / "skills/vps-isp/assets"
if not __debug__:
    raise RuntimeError("Run without -O")
seen = []


def getport():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Mock(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        h = self.rfile.readline()
        headers = b""
        while True:
            line = self.rfile.readline()
            if line in (b"", b"\r\n"):
                break
            headers += line
        seen.append(h)
        assert base64.b64encode(b"REPLACE_ISP_USER:REPLACE_ISP_SECRET") in headers
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        if self.rfile.readline():
            self.wfile.write(
                b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nMOCK"
            )


def run():
    sp.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            "server.key",
            "-out",
            "server.crt",
            "-subj",
            "/CN=access.example.com",
            "-addext",
            "subjectAltName=DNS:access.example.com,DNS:gateway.example.com",
            "-days",
            "1",
        ],
        check=True,
        stderr=sp.DEVNULL,
    )
    m = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Mock)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain("server.crt", "server.key")
    m.socket = ctx.wrap_socket(m.socket, server_side=True)
    threading.Thread(target=m.serve_forever, daemon=True).start()
    cfg = json.loads((assets / "server.json").read_text())
    o = cfg["outbounds"][0]
    o.update(server="127.0.0.1", server_port=m.server_address[1])
    o["tls"]["certificate_path"] = "server.crt"
    cfg["dns"]["servers"] = [
        {
            "type": "hosts",
            "tag": "system",
            "predefined": {
                "test.example.com": "203.0.113.9",
                "invalid.example.com": "127.0.0.1",
            },
        }
    ]
    s = getport()
    cfg["inbounds"][0]["listen_port"] = s
    Path("srv.json").write_text(json.dumps(cfg))
    fp = hashlib.sha256(
        ssl.PEM_cert_to_DER_cert(Path("server.crt").read_text())
    ).hexdigest()
    sb = sp.Popen(["sing-box", "run", "-c", "srv.json"])
    try:
        time.sleep(0.5)
        for mode in ["ok", "badpass", "badpin", "offline"]:
            if mode == "offline":
                m.shutdown()
                m.server_close()
            p = getport()
            c = (
                (assets / "client.yaml")
                .read_text()
                .replace("server: access.example.com", "server: 127.0.0.1")
                .replace("18443", str(s))
                .replace("17880", str(p))
                .replace(
                    "udp: false",
                    'udp: false\n    fingerprint: "'
                    + ("a" * 64 if mode == "badpin" else fp)
                    + '"',
                )
            )
            Path("cli.yaml").write_text(
                c.replace("REPLACE_ACCESS_SECRET", "BAD") if mode == "badpass" else c
            )
            cli = sp.Popen(
                [
                    os.environ.get("MIHOMO", "mihomo"),
                    "-d",
                    str(Path.cwd()),
                    "-f",
                    str(Path.cwd() / "cli.yaml"),
                ],
                stdout=sp.DEVNULL,
            )
            try:
                time.sleep(0.6)
                for dst in (
                    [
                        "203.0.113.9",
                        "test.example.com",
                        "127.0.0.1",
                        "169.254.169.254",
                        "10.0.0.1",
                        "invalid.example.com",
                    ]
                    if mode == "ok"
                    else ["203.0.113.9"]
                ):
                    r = sp.run(
                        [
                            "curl",
                            "-q",
                            "--noproxy",
                            "",
                            "-s",
                            "-m",
                            "2",
                            "-x",
                            f"http://127.0.0.1:{p}",
                            "http://" + dst + "/",
                        ],
                        check=False,
                        capture_output=True,
                    )
                    assert cli.poll() is None and sb.poll() is None
                    assert (r.stdout == b"MOCK") == (
                        mode == "ok" and dst in ("203.0.113.9", "test.example.com")
                    )
                    assert seen == [b"CONNECT 203.0.113.9:80 HTTP/1.1\r\n"] * (
                        1 if mode == "ok" and dst == "203.0.113.9" else 2
                    )
                    print("PASS", mode, dst)
            finally:
                cli.terminate()
                cli.wait()
    finally:
        sb.terminate()
        sb.wait()
        m.shutdown()
        m.server_close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        origin = Path.cwd()
        try:
            os.chdir(tmp)
            run()
        finally:
            os.chdir(origin)
