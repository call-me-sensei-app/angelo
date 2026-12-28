# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ephemeral self-signed TLS certificate generation with IP SAN for LAN Phone/WebXR capture.

Phone camera, motion, and WebXR APIs require a browser Secure Context:
- ``http://127.0.0.1`` is ALWAYS a secure context on macOS, Windows, and Linux (local webcam).
- LAN phones/headsets (e.g. ``https://192.168.1.25:8765``) need an ephemeral self-signed X.509
  certificate carrying a Subject Alternative Name (SAN) matching the host's LAN IP.

Note (documented clearly to users): a click-through self-signed certificate enables browser sensor
APIs on a trusted home/studio LAN but does not defend against an active MITM attacker on untrusted Wi-Fi.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile


def _restrict_key_permissions(key_path: Path) -> None:
    if os.name == "posix":
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass


@dataclass(frozen=True)
class TlsBundle:
    """Generated certificate + private key file paths and fingerprint info."""

    cert_path: Path
    key_path: Path
    backend: str  # "cryptography" | "openssl"
    lan_ips: tuple[str, ...]
    temp_dir: Path | None = None

    def build_server_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(self.cert_path), keyfile=str(self.key_path))
        return ctx

    def cleanup(self) -> None:
        """Delete ephemeral private key & certificate files (and auto-created temp dir)."""
        for p in (self.key_path, self.cert_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        if self.temp_dir is not None:
            shutil.rmtree(self.temp_dir, ignore_errors=True)


def _generate_via_cryptography(out_dir: Path, lan_ips: list[str]) -> TlsBundle | None:
    try:
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except Exception:
        return None

    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Angelo MoCap LAN Companion")])
    san_entries: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    clean_ips: list[str] = []
    for raw_ip in lan_ips:
        try:
            ip_obj = ipaddress.ip_address(str(raw_ip).strip())
            san_entries.append(x509.IPAddress(ip_obj))
            clean_ips.append(str(ip_obj))
        except ValueError:
            continue

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=7))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path = out_dir / "angelo_mocap_lan.crt"
    key_path = out_dir / "angelo_mocap_lan.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    _restrict_key_permissions(key_path)
    return TlsBundle(cert_path=cert_path, key_path=key_path, backend="cryptography", lan_ips=tuple(clean_ips))


def _generate_via_openssl(out_dir: Path, lan_ips: list[str]) -> TlsBundle | None:
    exe = shutil.which("openssl")
    if not exe:
        return None
    san_parts = ["DNS:localhost", "IP:127.0.0.1"]
    clean_ips: list[str] = []
    for raw_ip in lan_ips:
        s = str(raw_ip).strip()
        if s and all(ch in "0123456789.:" for ch in s):
            san_parts.append(f"IP:{s}")
            clean_ips.append(s)
    cert_path = out_dir / "angelo_mocap_lan.crt"
    key_path = out_dir / "angelo_mocap_lan.key"
    cmd = [
        exe, "req", "-x509",
        "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-nodes", "-days", "7",
        "-subj", "/CN=Angelo MoCap LAN Companion",
        "-addext", f"subjectAltName={','.join(san_parts)}",
        "-keyout", str(key_path),
        "-out", str(cert_path),
    ]
    try:
        kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False, **kw)
    except Exception:
        return None
    if proc.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
        return None
    _restrict_key_permissions(key_path)
    return TlsBundle(cert_path=cert_path, key_path=key_path, backend="openssl", lan_ips=tuple(clean_ips))


def generate_ephemeral_lan_tls(lan_ips: list[str], *, work_dir: str | Path | None = None) -> TlsBundle | None:
    """Create an ephemeral EC P-256 IP-SAN TLS cert for LAN phones/headsets, or None if unavailable."""
    owned_tmp = work_dir is None
    out_dir = Path(work_dir) if work_dir is not None else Path(tempfile.mkdtemp(prefix="angelo_mocap_tls_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle = _generate_via_cryptography(out_dir, lan_ips)
    if bundle is None:
        bundle = _generate_via_openssl(out_dir, lan_ips)
    if bundle is None:
        if owned_tmp:
            shutil.rmtree(out_dir, ignore_errors=True)
        return None
    if owned_tmp:
        return TlsBundle(
            cert_path=bundle.cert_path,
            key_path=bundle.key_path,
            backend=bundle.backend,
            lan_ips=bundle.lan_ips,
            temp_dir=out_dir,
        )
    return bundle
