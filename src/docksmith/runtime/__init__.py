"""
Container runtime for Docksmith.
Handles process isolation and container execution.
"""

import os
import sys
import platform
import subprocess
import tempfile
import tarfile
import shutil
from pathlib import Path
from typing import Dict, Optional


class Container:
    def __init__(self, manifest: dict, rootfs_override: Optional[Path] = None):
        self.manifest = manifest
        self.rootfs_override = rootfs_override
        self._rootfs: Optional[Path] = None
        self._cleanup_rootfs = False

    def run(self, cmd: Optional[str], env_overrides: Dict[str, str]) -> int:
        try:
            self._prepare_rootfs()

            config = self.manifest.get("config", {})

            env = dict(kv.split("=", 1) for kv in config.get("Env", []))
            env.update(env_overrides)

            workdir = config.get("WorkingDir", "/")

            if cmd:
                command = cmd
            else:
                cmd_array = config.get("Cmd", [])
                if not cmd_array:
                    raise RuntimeError(
                        "No CMD defined in image and no command provided"
                    )
                command = " ".join(cmd_array)

            return self._execute(command, env, workdir)
        finally:
            self._cleanup()

    def execute_in_isolation(self, command: str) -> int:
        config = self.manifest.get("config", {})
        env = dict(kv.split("=", 1) for kv in config.get("Env", []))
        workdir = config.get("WorkingDir", "/")

        if self.rootfs_override:
            rootfs = self.rootfs_override
        else:
            self._prepare_rootfs()
            rootfs = self._rootfs

        if self._is_linux():
            return self._execute_in_namespace(rootfs, command, env, workdir)
        else:
            return self._execute_without_isolation(rootfs, command, env, workdir)

    def _prepare_rootfs(self) -> None:
        if self.rootfs_override:
            self._rootfs = self.rootfs_override
            return

        self._rootfs = Path(tempfile.mkdtemp(prefix="docksmith_"))
        self._cleanup_rootfs = True

        for layer_info in self.manifest.get("layers", []):
            digest = layer_info["digest"]
            from docksmith.state import get_layer_path

            layer_path = get_layer_path(digest)

            if not layer_path.exists():
                raise RuntimeError(f"Layer {digest} not found")

            self._extract_layer(layer_path, self._rootfs)

    def _extract_layer(self, layer_path: Path, rootfs: Path) -> None:
        symlinks_to_create = []

        with tarfile.open(layer_path, "r") as tar:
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

    def _execute(self, command: str, env: Dict[str, str], workdir: str) -> int:
        if self._rootfs is None:
            raise RuntimeError("Rootfs not prepared")

        if self._is_linux():
            return self._execute_in_namespace(self._rootfs, command, env, workdir)
        else:
            print(
                "Warning: Running on non-Linux system. "
                "Isolation is limited. Use a Linux VM for full isolation.",
                file=sys.stderr,
            )
            return self._execute_without_isolation(self._rootfs, command, env, workdir)

    def _execute_in_namespace(
        self, rootfs: Path, command: str, env: Dict[str, str], workdir: str
    ) -> int:
        workdir_path = rootfs / workdir.lstrip("/")
        workdir_path.mkdir(parents=True, exist_ok=True)

        env_exports = "\n".join(f"export {k}='{v}'" for k, v in env.items())

        inner_script = f"""#!/bin/sh
{env_exports}
cd {workdir}
exec {command}
"""
        inner_script_path = rootfs / ".docksmith_inner.sh"
        inner_script_path.write_text(inner_script)
        inner_script_path.chmod(0o755)

        try:
            result = self._try_namespace_isolation(rootfs, inner_script_path)
            if result is not None:
                return result
            result = self._try_chroot(rootfs)
            if result is not None:
                return result
            return self._execute_with_proot(rootfs, command, env, workdir)
        finally:
            inner_script_path.unlink(missing_ok=True)

    def _try_namespace_isolation(
        self, rootfs: Path, script_path: Path
    ) -> Optional[int]:
        outer_script = f"""#!/bin/sh
mkdir -p /proc /sys /dev 2>/dev/null || true
mount --bind {rootfs} {rootfs}
mount -t proc proc {rootfs}/proc 2>/dev/null || true
mount -t sysfs sys {rootfs}/sys 2>/dev/null || true
mount --bind /dev {rootfs}/dev 2>/dev/null || true
chroot {rootfs} /.docksmith_inner.sh
exit_code=$?
umount {rootfs}/dev 2>/dev/null || true
umount {rootfs}/sys 2>/dev/null || true
umount {rootfs}/proc 2>/dev/null || true
umount {rootfs} 2>/dev/null || true
exit $exit_code
"""
        outer_script_path = Path(tempfile.mktemp(suffix=".sh"))
        outer_script_path.write_text(outer_script)
        outer_script_path.chmod(0o755)

        try:
            result = subprocess.run(
                [
                    "unshare",
                    "--mount",
                    "--uts",
                    "--ipc",
                    "--net",
                    "--pid",
                    "--fork",
                    "--mount-proc",
                    str(outer_script_path),
                ],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0 and "Operation not permitted" in result.stderr:
                return None
            if result.stdout:
                print(result.stdout, end="")
            return result.returncode
        except FileNotFoundError:
            return None
        finally:
            outer_script_path.unlink(missing_ok=True)

    def _try_chroot(self, rootfs: Path) -> Optional[int]:
        try:
            result = subprocess.run(
                ["chroot", str(rootfs), "/.docksmith_inner.sh"],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0 and "Operation not permitted" in result.stderr:
                return None
            if result.stdout:
                print(result.stdout, end="")
            if result.stderr:
                pass
            return result.returncode
        except Exception:
            return None

    def _execute_with_proot(
        self, rootfs: Path, command: str, env: Dict[str, str], workdir: str
    ) -> int:
        env_exports = "\n".join(f"export {k}='{v}'" for k, v in env.items())

        script = f"""#!/bin/sh
{env_exports}
cd {workdir}
exec {command}
"""
        script_path = rootfs / ".docksmith_proot.sh"
        script_path.write_text(script)
        script_path.chmod(0o755)

        try:
            result = subprocess.run(
                [
                    "proot",
                    "-r",
                    str(rootfs),
                    "-b",
                    "/dev",
                    "-b",
                    "/proc",
                    "/.docksmith_proot.sh",
                ],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0 and "proot: not found" in result.stderr:
                print(
                    "Warning: Full isolation requires root privileges or proot. "
                    "Running with limited isolation.",
                    file=sys.stderr,
                )
                return self._execute_without_isolation(rootfs, command, env, workdir)
            if result.stdout:
                print(result.stdout, end="")
            return result.returncode
        except FileNotFoundError:
            print(
                "Warning: Full isolation requires root privileges or proot. "
                "Running with limited isolation.",
                file=sys.stderr,
            )
            return self._execute_without_isolation(rootfs, command, env, workdir)
        finally:
            script_path.unlink(missing_ok=True)

    def _execute_in_chroot(
        self, rootfs: Path, command: str, env: Dict[str, str], workdir: str
    ) -> int:
        workdir_path = rootfs / workdir.lstrip("/")
        workdir_path.mkdir(parents=True, exist_ok=True)

        script = f"""#!/bin/sh
cd {workdir}
exec {command}
"""

        script_path = rootfs / ".docksmith_run.sh"
        script_path.write_text(script)
        script_path.chmod(0o755)

        try:
            result = subprocess.run(
                ["chroot", str(rootfs), "/.docksmith_run.sh"],
                env=env if env else None,
            )
            return result.returncode
        finally:
            if script_path.exists():
                script_path.unlink()

    def _execute_without_isolation(
        self, rootfs: Path, command: str, env: Dict[str, str], workdir: str
    ) -> int:
        workdir_path = rootfs / workdir.lstrip("/")
        workdir_path.mkdir(parents=True, exist_ok=True)

        def translate_path(match) -> str:
            p = match.group(0)
            p_clean = p.rstrip("/")
            if p_clean == "" or p_clean == "/":
                return str(rootfs) + ("/" if p.endswith("/") else "")
            if p_clean.startswith("/"):
                translated = rootfs / p_clean.lstrip("/")
                if translated.exists() or translated.parent.exists():
                    return str(translated) + ("/" if p.endswith("/") else "")
            return p

        import re

        translated_command = re.sub(r"/[a-zA-Z0-9_\-./]*", translate_path, command)

        full_env = os.environ.copy()
        full_env.update(env)

        result = subprocess.run(
            translated_command,
            shell=True,
            cwd=str(workdir_path),
            env=full_env,
        )
        return result.returncode

    def _cleanup(self) -> None:
        if self._cleanup_rootfs and self._rootfs and self._rootfs.exists():
            shutil.rmtree(self._rootfs, ignore_errors=True)

    def _is_linux(self) -> bool:
        return sys.platform.startswith("linux")
