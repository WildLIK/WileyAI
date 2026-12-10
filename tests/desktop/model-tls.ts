import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, join, resolve } from "node:path";

// Trust a fresh loopback-only certificate inside the disposable Python worker.
// Production TLS verification and the owner's trust store stay intact.
export async function modelTls() {
  const directory = await mkdtemp(join(tmpdir(), "wiley-model-tls-"));
  const python = resolve(".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  execFileSync(python, ["-", directory], { input: `
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
import sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

root = Path(sys.argv[1])
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "WileyAI loopback fixture")])
now = datetime.now(timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256()))
(root / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
(root / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
` });
  await writeFile(join(directory, "sitecustomize.py"), [
    "from pathlib import Path",
    "import certifi",
    "certifi.where = lambda: str(Path(__file__).with_name('cert.pem'))",
  ].join("\n"));
  return {
    credentials: { key: await readFile(join(directory, "key.pem")), cert: await readFile(join(directory, "cert.pem")) },
    env: { PYTHONPATH: [directory, process.env.PYTHONPATH].filter(Boolean).join(delimiter) },
  };
}
