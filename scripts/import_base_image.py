#!/usr/bin/env python3
"""
Script to import base images into Docksmith.
This script downloads a minimal base image and imports it into the local store.
Run this once before building any images.
"""

import hashlib
import json
import tarfile
import tempfile
import urllib.request
import sys
from pathlib import Path

DOCKSMITH_HOME = Path.home() / ".docksmith"
IMAGES_DIR = DOCKSMITH_HOME / "images"
LAYERS_DIR = DOCKSMITH_HOME / "layers"


def download_alpine_minirootfs():
    """Download Alpine Linux mini root filesystem."""
    version = "3.18.6"
    url = f"https://dl-cdn.alpinelinux.org/alpine/v3.18/releases/x86_64/alpine-minirootfs-{version}-x86_64.tar.gz"

    print(f"Downloading Alpine {version} mini rootfs...")
    print(f"URL: {url}")

    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
        urllib.request.urlretrieve(url, tmp.name)
        print(f"Downloaded to {tmp.name}")
        return Path(tmp.name)


def compute_digest(path: Path) -> str:
    """Compute SHA-256 digest of a file."""
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return f"sha256:{sha256.hexdigest()}"


def create_deterministic_tar(original_tar: Path) -> tuple[Path, str]:
    """
    Create a deterministic tar with:
    - Sorted entries
    - Zeroed timestamps
    - Consistent uid/gid
    """
    print("Creating deterministic tar archive...")

    output_path = Path(tempfile.mktemp(suffix=".tar"))

    with tarfile.open(original_tar, "r:gz") as in_tar:
        members = list(in_tar.getmembers())
        members.sort(key=lambda x: x.name)

        with tarfile.open(output_path, "w") as out_tar:
            for member in members:
                member.mtime = 0
                member.uid = 0
                member.gid = 0
                member.uname = ""
                member.gname = ""

                if member.isfile():
                    fileobj = in_tar.extractfile(member)
                    out_tar.addfile(member, fileobj)
                else:
                    out_tar.addfile(member)

    digest = compute_digest(output_path)
    print(f"Created deterministic tar with digest: {digest}")

    return output_path, digest


def import_base_image():
    """Import Alpine as a base image into Docksmith."""
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    LAYERS_DIR.mkdir(parents=True, exist_ok=True)

    downloaded_tar = download_alpine_minirootfs()

    try:
        layer_tar, layer_digest = create_deterministic_tar(downloaded_tar)

        layer_filename = layer_digest.replace("sha256:", "")
        layer_path = LAYERS_DIR / layer_filename

        if layer_path.exists():
            print(f"Layer already exists: {layer_digest}")
        else:
            layer_tar.rename(layer_path)
            print(f"Layer stored at: {layer_path}")

        from datetime import datetime, timezone

        manifest = {
            "name": "alpine",
            "tag": "3.18",
            "digest": "",
            "created": datetime.now(timezone.utc).isoformat(),
            "config": {
                "Env": [
                    "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
                ],
                "Cmd": ["/bin/sh"],
                "WorkingDir": "/",
            },
            "layers": [
                {
                    "digest": layer_digest,
                    "size": layer_path.stat().st_size,
                    "createdBy": "<alpine base image>",
                }
            ],
        }

        canonical = json.dumps(
            {
                "name": manifest["name"],
                "tag": manifest["tag"],
                "digest": "",
                "created": "",
                "config": manifest["config"],
                "layers": manifest["layers"],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        manifest["digest"] = f"sha256:{hashlib.sha256(canonical.encode()).hexdigest()}"

        manifest_path = IMAGES_DIR / "alpine_3.18.json"
        with open(manifest_path, "w") as f:
            json.dump(manifest, f, indent=2)

        print(f"\nSuccessfully imported alpine:3.18")
        print(f"  Manifest: {manifest_path}")
        print(f"  Digest: {manifest['digest']}")
        print(f"  Layer: {layer_digest}")

    finally:
        if downloaded_tar.exists():
            downloaded_tar.unlink()


if __name__ == "__main__":
    import_base_image()
