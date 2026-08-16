"""
Build cache for Docksmith.
"""

import hashlib
import json
from pathlib import Path
from typing import Dict, Optional, List

from docksmith.state import (
    CACHE_DIR,
    LAYERS_DIR,
    get_cache_path,
    get_layer_path,
)


class BuildCache:
    def __init__(self, no_cache: bool = False):
        self.no_cache = no_cache
        self._cascade_miss = False

    def compute_cache_key(
        self,
        previous_digest: str,
        instruction_text: str,
        workdir: str,
        env: Dict[str, str],
        source_hashes: Optional[List[str]] = None,
    ) -> str:
        env_str = ""
        if env:
            sorted_items = sorted(env.items())
            env_str = ";".join(f"{k}={v}" for k, v in sorted_items)

        key_parts = [
            previous_digest,
            instruction_text,
            workdir,
            env_str,
        ]

        if source_hashes:
            key_parts.extend(sorted(source_hashes))

        key_str = "|".join(key_parts)
        sha256 = hashlib.sha256(key_str.encode()).hexdigest()
        return f"sha256:{sha256}"

    def compute_file_hash(self, path: Path) -> str:
        sha256 = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return f"sha256:{sha256.hexdigest()}"

    def lookup(self, cache_key: str) -> Optional[dict]:
        if self.no_cache or self._cascade_miss:
            return None

        cache_path = get_cache_path(cache_key.replace("sha256:", ""))
        if not cache_path.exists():
            return None

        with open(cache_path, "r") as f:
            entry = json.load(f)

        layer_digest = entry.get("layer_digest")
        layer_path = get_layer_path(layer_digest)

        if not layer_path.exists():
            return None

        return entry

    def store(self, cache_key: str, layer_digest: str, instruction: str) -> None:
        if self.no_cache:
            return

        cache_path = get_cache_path(cache_key.replace("sha256:", ""))
        cache_path.parent.mkdir(parents=True, exist_ok=True)

        entry = {
            "cache_key": cache_key,
            "layer_digest": layer_digest,
            "instruction": instruction,
        }

        with open(cache_path, "w") as f:
            json.dump(entry, f, indent=2)

    def mark_cascade(self) -> None:
        self._cascade_miss = True

    def reset_cascade(self) -> None:
        self._cascade_miss = False
