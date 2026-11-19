from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.modules.cfdi_sync.gateway import FakeSatGateway

TEST_RFC = "EKU9003173C9"
TEST_PASSWORD = "12345678a"


def make_efirma(rfc: str = TEST_RFC, password: str = TEST_PASSWORD, days: int = 365, csd: bool = False):
    """A self-signed certificate shaped like a SAT e.firma: RFC in x500UniqueIdentifier,
    4 extensions (FIEL) or 2 (CSD), DER-encoded .cer and encrypted PKCS#8 DER .key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "ESCUELA KEMPER URGATE"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ESCUELA KEMPER URGATE"),
        x509.NameAttribute(NameOID.X500_UNIQUE_IDENTIFIER, f"{rfc} / XAXX010101000"),
        x509.NameAttribute(NameOID.SERIAL_NUMBER, " / CURP000000HDFXXX00"),
    ])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(int("3330303031303030303030353030303033343136", 16))
        .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(True, True, True, True, False, False, False, False, False), critical=True)
    )
    if not csd:
        builder = (
            builder
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        )
    cert = builder.sign(key, hashes.SHA256())
    cer = cert.public_bytes(serialization.Encoding.DER)
    key_der = key.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password.encode()),
    )
    return cer, key_der


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, vault_key=Fernet.generate_key().decode(), start_worker=False)


@pytest.fixture
def gateway():
    return FakeSatGateway(per_month=10, polls_until_ready=1)


@pytest.fixture
def app(settings, gateway):
    return create_app(settings, gateway=gateway)


@pytest.fixture
def api(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def ctx(app):
    return app.state.ctx
