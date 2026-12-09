"""Self-signed TLS certificate helper for DriveGuard Q phone camera HTTPS."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ipaddress
import os
from pathlib import Path
import shutil
import socket
import subprocess
from typing import Iterable

DEFAULT_CERT_DIR = Path(__file__).resolve().parent.parent / "data" / "certs"


def _detect_local_ips(extra_ips: Iterable[str] | None = None) -> list[str]:
    ips: list[str] = ["127.0.0.1"]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            lan = sock.getsockname()[0]
            if lan and lan not in ips:
                ips.append(lan)
        finally:
            sock.close()
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    for ip in extra_ips or ():
        s = str(ip).strip()
        if s and s not in ips:
            ips.append(s)
    return ips


def _find_openssl() -> str | None:
    found = shutil.which("openssl")
    if found:
        return found
    git = shutil.which("git")
    if os.name == "nt" and git:
        bundled = Path(git).resolve().parent.parent / "usr" / "bin" / "openssl.exe"
        if bundled.is_file():
            return str(bundled)
    git_openssl = Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
    if git_openssl.is_file():
        return str(git_openssl)
    return None


def _generate_with_openssl(cert_path: Path, key_path: Path, ips: list[str]) -> bool:
    openssl_bin = _find_openssl()
    if not openssl_bin:
        return False

    alt_lines = ["DNS.1 = localhost"] + [f"IP.{idx + 1} = {ip}" for idx, ip in enumerate(ips)]
    cnf_path = cert_path.parent / "openssl_san.cnf"
    cnf_text = (
        "[req]\n"
        "distinguished_name = req_distinguished_name\n"
        "x509_extensions = v3_req\n"
        "prompt = no\n"
        "[req_distinguished_name]\n"
        "CN = DriveGuard Q\n"
        "[v3_req]\n"
        "subjectAltName = @alt_names\n"
        "[alt_names]\n"
        + "\n".join(alt_lines)
        + "\n"
    )
    try:
        cnf_path.write_text(cnf_text, encoding="utf-8")
        res = subprocess.run(
            [
                openssl_bin,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key_path),
                "-out",
                str(cert_path),
                "-days",
                "30",
                "-config",
                str(cnf_path),
                "-extensions",
                "v3_req",
            ],
            capture_output=True,
            timeout=15,
            check=False,
        )
        return res.returncode == 0 and cert_path.is_file() and key_path.is_file()
    except Exception:
        return False
    finally:
        if cnf_path.exists():
            try:
                cnf_path.unlink()
            except OSError:
                pass


def _generate_with_cryptography(cert_path: Path, key_path: Path, ips: list[str]) -> bool:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        return False

    try:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DriveGuard Q")])
        san_entries: list[x509.GeneralName] = [x509.DNSName("localhost")]
        for ip_str in ips:
            try:
                san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
            except ValueError:
                continue

        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .sign(key, hashes.SHA256())
        )
        key_path.write_bytes(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return True
    except Exception:
        return False


def ensure_self_signed_cert(
    cert_dir: Path | str | None = None,
    extra_ips: Iterable[str] | None = None,
) -> tuple[Path, Path] | None:
    """Ensure self-signed cert.pem and key.pem exist in cert_dir; return paths or None."""
    target_dir = Path(cert_dir) if cert_dir is not None else DEFAULT_CERT_DIR
    cert_path = target_dir / "cert.pem"
    key_path = target_dir / "key.pem"

    if (
        cert_path.is_file()
        and key_path.is_file()
        and cert_path.stat().st_size > 0
        and key_path.stat().st_size > 0
    ):
        return cert_path, key_path

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None

    ips = _detect_local_ips(extra_ips)
    if _generate_with_openssl(cert_path, key_path, ips):
        return cert_path, key_path
    if _generate_with_cryptography(cert_path, key_path, ips):
        return cert_path, key_path
    return None
