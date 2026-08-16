"""
State management for Docksmith.
Manages the ~/.docksmith directory structure.
"""

import os
import json
from pathlib import Path
from typing import Optional


DOCKSMITH_HOME = Path.home() / ".docksmith"
IMAGES_DIR = DOCKSMITH_HOME / "images"
LAYERS_DIR = DOCKSMITH_HOME / "layers"
CACHE_DIR = DOCKSMITH_HOME / "cache"


def ensure_state_dirs() -> None:
    """Ensure all required state directories exist."""
    for directory in [IMAGES_DIR, LAYERS_DIR, CACHE_DIR]:
        directory.mkdir(parents=True, exist_ok=True)


def get_image_path(name: str, tag: str) -> Path:
    """Get the path to an image manifest file."""
    return IMAGES_DIR / f"{name}_{tag}.json"


def get_layer_path(digest: str) -> Path:
    """Get the path to a layer tar file."""
    return LAYERS_DIR / digest.replace("sha256:", "")


def get_cache_path(cache_key: str) -> Path:
    """Get the path to a cache entry file."""
    return CACHE_DIR / f"{cache_key}.json"


def image_exists(name: str, tag: str) -> bool:
    """Check if an image exists in the local store."""
    return get_image_path(name, tag).exists()


def load_image_manifest(name: str, tag: str) -> Optional[dict]:
    """Load an image manifest from disk."""
    path = get_image_path(name, tag)
    if not path.exists():
        return None
    with open(path, "r") as f:
        return json.load(f)


def save_image_manifest(manifest: dict) -> None:
    """Save an image manifest to disk."""
    name = manifest["name"]
    tag = manifest["tag"]
    path = get_image_path(name, tag)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(manifest, f, indent=2)


def list_images() -> list[dict]:
    """List all images in the local store."""
    images = []
    if not IMAGES_DIR.exists():
        return images
    for path in IMAGES_DIR.glob("*.json"):
        with open(path, "r") as f:
            images.append(json.load(f))
    return images


def remove_image(name: str, tag: str) -> bool:
    """Remove an image and its layer files from disk."""
    manifest = load_image_manifest(name, tag)
    if not manifest:
        return False

    image_path = get_image_path(name, tag)
    if image_path.exists():
        image_path.unlink()

    for layer in manifest.get("layers", []):
        layer_path = get_layer_path(layer["digest"])
        if layer_path.exists():
            layer_path.unlink()

    return True
