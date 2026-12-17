"""Stage a real candidate installer through SignedUpdates on a disposable CI VM."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import sys

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.signed_updates import ASSETS, CATALOG, MANIFEST, SignedUpdates

BASELINE = "0.14.59"


def public(key):
    der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode("ascii")


class FileStream(httpx.AsyncByteStream):
    def __init__(self, path):
        self.path = path

    async def __aiter__(self):
        with self.path.open("rb") as source:
            while block := source.read(1024 * 1024):
                yield block


async def stage(key, candidate, installed, scratch):
    version = json.loads((Path(__file__).resolve().parents[1] / "release-version.json").read_bytes())["version"]
    tag = "v" + version
    backend = installed / "resources/backend"
    key_pin = (backend / "update-key.spki").read_text(encoding="ascii").strip()
    if key_pin != public(key) or json.loads((backend / "release-version.json").read_bytes())["version"] != BASELINE:
        raise ValueError("Unexpected baseline trust pin or version")
    with candidate.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    item = {"platform": "windows", "arch": "x64", "name": candidate.name,
            "size": candidate.stat().st_size, "sha256": digest, "version": version,
            "authentication": "signed-manifest"}
    payload = json.dumps({"schema": 2, "tag": tag, "notes": "WileyAI CI upgrade fixture", "artifacts": [item]}).encode()
    envelope = {"payload": base64.b64encode(payload).decode("ascii"),
                "signature": base64.b64encode(key.sign(payload, ec.ECDSA(hashes.SHA256()))).decode("ascii")}

    def response(request):
        url = str(request.url)
        if url == CATALOG:
            return httpx.Response(200, json={"tag_name": tag, "assets": [{"name": MANIFEST}, {"name": candidate.name}]})
        if url == f"{ASSETS}/{tag}/{MANIFEST}":
            return httpx.Response(200, json=envelope)
        if url == f"{ASSETS}/{tag}/{candidate.name}":
            return httpx.Response(200, stream=FileStream(candidate))
        raise ValueError("Unexpected update fixture request")

    updater = SignedUpdates(scratch, key_pin, transport=httpx.MockTransport(response))
    offer = await updater.check(BASELINE)
    if not offer or offer["sha256"] != digest:
        raise ValueError("Candidate offer was not authenticated")
    await updater.download()
    print(updater.installer())


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Only run this fixture on a disposable GitHub-hosted VM")
    parser = argparse.ArgumentParser()
    parser.add_argument("key", type=Path)
    parser.add_argument("--stage", type=Path, nargs=3, metavar=("CANDIDATE", "INSTALLED", "SCRATCH"))
    args = parser.parse_args()
    if args.stage:
        key = serialization.load_pem_private_key(args.key.read_bytes(), password=None)
        asyncio.run(stage(key, *args.stage))
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        with args.key.open("xb") as file:
            file.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
        with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as environment:
            environment.write("WILEYAI_UPDATE_PUBLIC_KEY=" + public(key) + "\n")


if __name__ == "__main__":
    main()
