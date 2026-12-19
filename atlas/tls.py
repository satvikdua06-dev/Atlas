"""HTTPS for the shared profile: this computer's network addresses and a certificate Atlas makes for itself.

Browsers only allow the microphone on HTTPS (or on the device's own address), so other devices need HTTPS for
voice. The certificate is self-made, so each device shows a warning once; nothing is sent anywhere to make it.
"""
import datetime
import ipaddress
import os
import socket
import ssl


def primary_address():
    """The address of the network this computer uses by default (Wi-Fi or cable). A UDP 'connect' only asks
    Windows which route it would take; nothing is sent."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def lan_addresses():
    """IPv4 addresses other devices can use to reach this computer, the main network's first (no loopback or
    self-assigned ones). The rest are usually virtual adapters (WSL, VirtualBox, VPNs)."""
    found = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        ip = ipaddress.ip_address(a)
        if not ip.is_loopback and not ip.is_link_local:
            out.append(a)
    main = primary_address()
    if main and main not in out and not ipaddress.ip_address(main).is_loopback:
        out.append(main)
    return sorted(out, key=lambda a: (a != main, not ipaddress.ip_address(a).is_private, a))


def _names_in(cert_path):
    try:
        from cryptography import x509
        cert = x509.load_pem_x509_certificate(open(cert_path, "rb").read())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = {str(x) for x in san.get_values_for_type(x509.IPAddress)} | set(san.get_values_for_type(x509.DNSName))
        left = cert.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc)
        return names if left.days > 30 else set()
    except Exception:
        return set()


def ensure_cert(folder, addresses=None):
    """Return (cert_path, key_path), making a new certificate when a current address isn't in the old one."""
    os.makedirs(folder, exist_ok=True)
    cert_path, key_path = os.path.join(folder, "atlas-cert.pem"), os.path.join(folder, "atlas-key.pem")
    host = socket.gethostname()
    want = {"localhost", "127.0.0.1", host, *(addresses if addresses is not None else lan_addresses())}
    if os.path.exists(cert_path) and os.path.exists(key_path) and want <= _names_in(cert_path):
        return cert_path, key_path
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"File Atlas on {host}")])
    alt = []
    for w in sorted(want):
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(w)))
        except ValueError:
            alt.append(x509.DNSName(w))
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def server_context(cert_path, key_path):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert_path, key_path)
    return ctx
