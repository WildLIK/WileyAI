"""Verify the portable Android cipher with a Python-generated known answer."""

import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import unicodedata

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_android_memory_transfer_cipher(tmp_path):
    java, javac = shutil.which("java"), shutil.which("javac")
    if not java or not javac:
        pytest.skip("JDK is unavailable")
    source = ROOT / "android/app/src/main/java/ru/wildlik/wileyai/mobile/MemoryTransferCrypto.java"
    probe = ROOT / "tests/android/MemoryTransferCryptoProbe.java"
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(source), str(probe)], check=True)
    password = unicodedata.normalize("NFKC", "WileyАI-２.５🔒").encode("utf-8")
    key = hashlib.pbkdf2_hmac("sha256", password, bytes(range(16)), 600_000, dklen=32)
    cipher = AESGCM(key).encrypt(bytes(range(16, 28)), "Тест межплатформенной памяти".encode("utf-8"), b"wileyai-memory:1")
    expected = base64.b64encode(cipher).decode("ascii")
    fixture = json.loads((ROOT / "tests/fixtures/r09-memory-transfer.json").read_text(encoding="utf-8"))
    envelope = fixture["envelope"]
    result = subprocess.run(
        [java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.MemoryTransferCryptoProbe", expected,
         base64.b64encode(fixture["password"].encode()).decode("ascii"), envelope["salt"], envelope["nonce"], envelope["ciphertext"]],
        check=True, capture_output=True,
    )
    assert json.loads(base64.b64decode(result.stdout)) == fixture["payload"]
