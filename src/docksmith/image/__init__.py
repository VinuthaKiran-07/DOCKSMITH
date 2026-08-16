"""
Image building logic.
"""

import hashlib
import json
import os
import platform
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Optional

from docksmith.parser import Instruction
from docksmith.cache import BuildCache
from docksmith.state import (
    ensure_state_dirs,
    save_image_manifest,
    get_layer_path,
    get_cache_path,
    image_exists,
    load_image_manifest,
    DOCKSMITH_HOME,
    LAYERS_DIR,
)


class ImageBuilder:
    def __init__(
        self,
        context: Path,
        name: str,
        tag: str,
        no_cache: bool = False,
    ):
        self.context = context
        self.name = name
        self.tag = tag
        self.no_cache = no_cache
        self.layers: List[Dict] = []
        self.env: Dict[str, str] = {}
        self.workdir = ""
        self.cmd: Optional[List[str]] = None
        self.base_digest = ""
        self.total_steps = 0
        self.current_step = 0
        self.cache = BuildCache(no_cache=no_cache)
        self.last_layer_digest = ""
        self.created_timestamp = ""

    def build(self, instructions: List[Instruction]) -> dict:
        ensure_state_dirs()

        layer_producing_steps = [i for i in instructions if i.type in ("COPY", "RUN")]
        self.total_steps = len(layer_producing_steps)

        start_time = time.time()

        for instruction in instructions:
            self._execute_instruction(instruction)

        duration = time.time() - start_time
        manifest_digest = self._compute_manifest_digest()

        if not self.created_timestamp:
            self.created_timestamp = datetime.now(timezone.utc).isoformat()

        manifest = {
            "name": self.name,
            "tag": self.tag,
            "digest": manifest_digest,
            "created": self.created_timestamp,
            "config": {
                "Env": [f"{k}={v}" for k, v in sorted(self.env.items())],
                "Cmd": self.cmd or [],
                "WorkingDir": self.workdir,
            },
            "layers": self.layers,
        }

        save_image_manifest(manifest)

        print(
            f"Successfully built {manifest['digest'][:19]} {self.name}:{self.tag} ({duration:.2f}s)"
        )
        return manifest

    def _execute_instruction(self, instruction: Instruction) -> None:
        if instruction.type == "FROM":
            self._execute_from(instruction)
        elif instruction.type == "COPY":
            self._execute_copy(instruction)
        elif instruction.type == "RUN":
            self._execute_run(instruction)
        elif instruction.type == "WORKDIR":
            self._execute_workdir(instruction)
        elif instruction.type == "ENV":
            self._execute_env(instruction)
        elif instruction.type == "CMD":
            self._execute_cmd(instruction)

    def _execute_from(self, instruction: Instruction) -> None:
        image = instruction.args["image"]
        tag = instruction.args["tag"]

        print(f"Step : FROM {image}:{tag}")

        if not image_exists(image, tag):
            raise RuntimeError(
                f"Image {image}:{tag} not found in local store. "
                f"Please import base images first."
            )

        base_manifest = load_image_manifest(image, tag)
        if not base_manifest:
            raise RuntimeError(f"Failed to load image {image}:{tag}")

        self.base_digest = base_manifest.get("digest", "")
        self.last_layer_digest = self.base_digest
        self.layers = list(base_manifest.get("layers", []))

        if self.layers:
            self.last_layer_digest = self.layers[-1]["digest"]

        config = base_manifest.get("config", {})
        self.env = dict(kv.split("=", 1) for kv in config.get("Env", []))
        self.workdir = config.get("WorkingDir", "")
        self.cmd = config.get("Cmd", [])
        self.created_timestamp = base_manifest.get("created", "")

    def _execute_copy(self, instruction: Instruction) -> None:
        self.current_step += 1
        print(f"Step {self.current_step}/{self.total_steps} : {instruction.raw_text}")

        src = instruction.args["src"]
        dest = instruction.args["dest"]

        source_hashes = self._compute_source_hashes(src)
        cache_key = self.cache.compute_cache_key(
            self.last_layer_digest,
            instruction.raw_text,
            self.workdir,
            self.env,
            source_hashes,
        )

        cached = self.cache.lookup(cache_key)
        if cached:
            layer_digest = cached["layer_digest"]
            layer_path = get_layer_path(layer_digest)

            if layer_path.exists():
                layer_info = {
                    "digest": layer_digest,
                    "size": layer_path.stat().st_size,
                    "createdBy": instruction.raw_text,
                }
                self.layers.append(layer_info)
                self.last_layer_digest = layer_digest
                print(f"[CACHE HIT]")
                return

        with tempfile.TemporaryDirectory() as tmpdir:
            rootfs = Path(tmpdir) / "rootfs"
            rootfs.mkdir()

            self._extract_layers_to(rootfs)

            before_files = self._snapshot_files(rootfs)

            self._ensure_workdir_exists(rootfs)

            dest_path = rootfs / dest.lstrip("/")
            dest_path.parent.mkdir(parents=True, exist_ok=True)

            files_to_copy = self._resolve_copy_source(src)

            for src_file in files_to_copy:
                if src_file.is_dir():
                    rel_name = src_file.name
                    target = (
                        dest_path / rel_name
                        if len(files_to_copy) > 1 or src == "."
                        else dest_path
                    )
                    self._copy_dir(src_file, target)
                else:
                    if len(files_to_copy) == 1:
                        target = dest_path
                    else:
                        target = dest_path / src_file.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(src_file.read_bytes())

            layer_path = self._create_delta_tar(rootfs, before_files)
            layer_digest = self._compute_digest(layer_path)

            layer_info = {
                "digest": layer_digest,
                "size": layer_path.stat().st_size,
                "createdBy": instruction.raw_text,
            }
            self.layers.append(layer_info)
            self.last_layer_digest = layer_digest

            final_layer_path = get_layer_path(layer_digest)
            if not final_layer_path.exists():
                layer_path.rename(final_layer_path)

            self.cache.store(cache_key, layer_digest, instruction.raw_text)
            self.cache.mark_cascade()
            print(f"[CACHE MISS] 0.00s")

    def _execute_run(self, instruction: Instruction) -> None:
        self.current_step += 1
        command = instruction.args["command"]
        print(f"Step {self.current_step}/{self.total_steps} : RUN {command}")

        cache_key = self.cache.compute_cache_key(
            self.last_layer_digest,
            instruction.raw_text,
            self.workdir,
            self.env,
        )

        cached = self.cache.lookup(cache_key)
        if cached:
            layer_digest = cached["layer_digest"]
            layer_path = get_layer_path(layer_digest)

            if layer_path.exists():
                layer_info = {
                    "digest": layer_digest,
                    "size": layer_path.stat().st_size,
                    "createdBy": instruction.raw_text,
                }
                self.layers.append(layer_info)
                self.last_layer_digest = layer_digest
                print(f"[CACHE HIT]")
                return

        with tempfile.TemporaryDirectory() as tmpdir:
            rootfs = Path(tmpdir) / "rootfs"
            rootfs.mkdir()

            self._extract_layers_to(rootfs)

            before_files = self._snapshot_files(rootfs)

            self._ensure_workdir_exists(rootfs)

            from docksmith.runtime import Container

            temp_manifest = {
                "config": {
                    "Env": [f"{k}={v}" for k, v in self.env.items()],
                    "WorkingDir": self.workdir,
                },
                "layers": self.layers,
            }

            container = Container(temp_manifest, rootfs_override=rootfs)
            start_time = time.time()
            exit_code = container.execute_in_isolation(command)
            duration = time.time() - start_time

            layer_path = self._create_delta_tar(rootfs, before_files)
            layer_digest = self._compute_digest(layer_path)

            layer_info = {
                "digest": layer_digest,
                "size": layer_path.stat().st_size,
                "createdBy": instruction.raw_text,
            }
            self.layers.append(layer_info)
            self.last_layer_digest = layer_digest

            final_layer_path = get_layer_path(layer_digest)
            if not final_layer_path.exists():
                layer_path.rename(final_layer_path)

            self.cache.store(cache_key, layer_digest, instruction.raw_text)
            self.cache.mark_cascade()
            print(f"[CACHE MISS] {duration:.2f}s")

    def _execute_workdir(self, instruction: Instruction) -> None:
        self.workdir = instruction.args["path"]

    def _execute_env(self, instruction: Instruction) -> None:
        key = instruction.args["key"]
        value = instruction.args["value"]
        self.env[key] = value

    def _execute_cmd(self, instruction: Instruction) -> None:
        self.cmd = instruction.args["cmd"]

    def _compute_source_hashes(self, src: str) -> List[str]:
        files_to_copy = self._resolve_copy_source(src)
        hashes = []

        for f in files_to_copy:
            if f.is_file():
                hashes.append(self.cache.compute_file_hash(f))
            elif f.is_dir():
                for item in sorted(f.rglob("*")):
                    if item.is_file():
                        hashes.append(self.cache.compute_file_hash(item))

        return hashes

    def _extract_layers_to(self, rootfs: Path) -> None:
        for layer_info in self.layers:
            digest = layer_info["digest"]
            layer_path = get_layer_path(digest)

            if not layer_path.exists():
                raise RuntimeError(f"Layer {digest} not found")

            with tarfile.open(layer_path, "r") as tar:
                symlinks_to_create = []

                for member in tar.getmembers():
                    if member.name.startswith("/") or ".." in member.name:
                        continue

                    member_path = rootfs / member.name.lstrip("./")

                    if member.isdir():
                        member_path.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        member_path.parent.mkdir(parents=True, exist_ok=True)
                        fileobj = tar.extractfile(member)
                        if fileobj:
                            member_path.write_bytes(fileobj.read())
                    elif member.issym():
                        symlinks_to_create.append((member_path, member.linkname))

                for member_path, linkname in symlinks_to_create:
                    member_path.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        if member_path.exists() or member_path.is_symlink():
                            member_path.unlink()
                        member_path.symlink_to(linkname)
                    except OSError:
                        if platform.system() != "Windows":
                            raise

    def _ensure_workdir_exists(self, rootfs: Path) -> None:
        if self.workdir:
            workdir_path = rootfs / self.workdir.lstrip("/")
            workdir_path.mkdir(parents=True, exist_ok=True)

    def _resolve_copy_source(self, src: str) -> List[Path]:
        full_src = self.context / src

        if "*" in src:
            matches = sorted(self.context.glob(src))
            if not matches:
                raise RuntimeError(f"No files matching: {src}")
            return list(matches)

        if src == ".":
            return list(sorted(full_src.iterdir()))

        if not full_src.exists():
            raise RuntimeError(f"Source not found: {src}")

        return [full_src]

    def _copy_dir(self, src: Path, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if item.is_dir():
                self._copy_dir(item, dest / item.name)
            else:
                (dest / item.name).write_bytes(item.read_bytes())

    def _snapshot_files(self, rootfs: Path) -> Dict[str, str]:
        snapshot = {}
        for item in rootfs.rglob("*"):
            if item.is_file():
                rel_path = str(item.relative_to(rootfs))
                snapshot[rel_path] = self._file_hash(item)
            elif item.is_symlink():
                rel_path = str(item.relative_to(rootfs))
                try:
                    snapshot[rel_path] = f"symlink:{item.readlink()}"
                except OSError:
                    pass
        return snapshot

    def _file_hash(self, path: Path) -> str:
        sha256 = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    sha256.update(chunk)
            return sha256.hexdigest()
        except OSError:
            return ""

    def _create_delta_tar(self, rootfs: Path, before_files: Dict[str, str]) -> Path:
        layer_file = Path(tempfile.mktemp(suffix=".tar"))

        entries_to_add = []

        for item in sorted(rootfs.rglob("*")):
            rel_path = str(item.relative_to(rootfs))

            if item.is_file():
                current_hash = self._file_hash(item)
                previous_hash = before_files.get(rel_path)

                if previous_hash != current_hash:
                    entries_to_add.append((item, rel_path, "file"))
            elif item.is_dir():
                if rel_path not in before_files:
                    entries_to_add.append((item, rel_path, "dir"))
            elif item.is_symlink():
                try:
                    current_target = f"symlink:{item.readlink()}"
                    previous_target = before_files.get(rel_path)

                    if previous_target != current_target:
                        entries_to_add.append((item, rel_path, "symlink"))
                except OSError:
                    pass

        with tarfile.open(layer_file, "w") as tar:
            for item, rel_path, entry_type in entries_to_add:
                info = tar.gettarinfo(item, arcname=rel_path)
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""

                if entry_type == "file":
                    with open(item, "rb") as f:
                        tar.addfile(info, f)
                else:
                    tar.addfile(info)

        return layer_file

    def _create_layer_tar(self, rootfs: Path) -> Path:
        layer_file = Path(tempfile.mktemp(suffix=".tar"))

        with tarfile.open(layer_file, "w") as tar:
            for item in sorted(rootfs.rglob("*")):
                if item.is_file():
                    arcname = str(item.relative_to(rootfs))
                    info = tar.gettarinfo(item, arcname=arcname)
                    info.mtime = 0
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    with open(item, "rb") as f:
                        tar.addfile(info, f)

        return layer_file

    def _compute_digest(self, path: Path) -> str:
        sha256 = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return f"sha256:{sha256.hexdigest()}"

    def _compute_manifest_digest(self) -> str:
        manifest = {
            "name": self.name,
            "tag": self.tag,
            "digest": "",
            "created": "",
            "config": {
                "Env": [f"{k}={v}" for k, v in sorted(self.env.items())],
                "Cmd": self.cmd or [],
                "WorkingDir": self.workdir,
            },
            "layers": self.layers,
        }

        canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
        sha256 = hashlib.sha256(canonical.encode()).hexdigest()
        return f"sha256:{sha256}"
