"""Generate a self-signed TLS certificate for the nginx reverse proxy.

Writes movie.crt / movie.key (PEM) into the nginx conf directory so nginx.conf can
reference them as conf/certs/movie.crt. Re-run with --force to rotate.

Requires the optional dev dependency `cryptography` (see requirements-dev.txt).
"""
import argparse
import datetime
import ipaddress
import socket
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = Path(r"<NGINX_HOME>\conf\certs")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def local_names():
    """Hostnames and IPs a LAN browser may use to reach this machine."""
    names, addresses = set(), set()
    host = socket.gethostname()
    if host:
        names.add(host)
    for candidate in {host, host + ".local", "localhost"}:
        try:
            for info in socket.getaddrinfo(candidate, None):
                address = info[4][0]
                try:
                    addresses.add(str(ipaddress.ip_address(address)))
                except ValueError:
                    pass
        except OSError:
            pass
    try:
        from engine.security import lan_addresses
        addresses.update(lan_addresses())
    except Exception:
        pass
    return names, addresses


def build(cert_dir, days, extra_sans, force):
    cert_path, key_path = cert_dir / "movie.crt", cert_dir / "movie.key"
    if cert_path.exists() and key_path.exists() and not force:
        print(f"already exists: {cert_path}（用 --force 重新生成）")
        return cert_path, key_path
    names, addresses = local_names()
    names |= {"localhost"} | {name for name in extra_sans if not _is_ip(name)}
    addresses |= {"127.0.0.1", "::1"} | {name for name in extra_sans if _is_ip(name)}
    names = {_ascii_name(name) for name in names}
    names.discard("")

    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "movie-catalog-lab"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "local demo"),
    ])
    alt = [x509.DNSName(name) for name in sorted(names)]
    alt += [x509.IPAddress(ipaddress.ip_address(address)) for address in sorted(addresses)]
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                     key_encipherment=True, data_encipherment=False,
                                     key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False),
                       critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    print(f"证书：{cert_path}")
    print(f"私钥：{key_path}")
    print(f"有效期至：{certificate.not_valid_after_utc:%Y-%m-%d}")
    print("SAN：" + ", ".join(sorted(names) + sorted(addresses)))
    print("自签名证书需要浏览器手动信任；换成正式证书后可在 nginx 里打开 HSTS。")
    return cert_path, key_path


def _is_ip(value):
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _ascii_name(value):
    """DNSName 只接受 ASCII；中文计算机名做 IDNA 编码，做不到就跳过。"""
    try:
        return value.encode("ascii").decode("ascii").lower()
    except UnicodeEncodeError:
        try:
            return value.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(DEFAULT_DIR), help="证书输出目录")
    parser.add_argument("--days", type=int, default=1095)
    parser.add_argument("--san", action="append", default=[], metavar="NAME", help="追加域名或 IP")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    build(Path(args.out), args.days, args.san, args.force)


if __name__ == "__main__":
    main()
