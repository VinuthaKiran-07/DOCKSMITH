"""Tests for image and layer format."""

import hashlib
import json
import tarfile
import tempfile
from pathlib import Path

import pytest

from docksmith.image import ImageBuilder
from docksmith.state import (
    save_image_manifest,
    get_layer_path,
    ensure_state_dirs,
)


class TestLayerTarCreation:
    """Tests for layer tar creation with deterministic properties."""

    def test_tar_entries_sorted_by_path(self, tmp_path):
        """Verify tar entries are sorted by path."""
        rootfs = tmp_path / "rootfs"
        rootfs.mkdir()
        (rootfs / "z_file.txt").write_text("z")
        (rootfs / "a_file.txt").write_text("a")
        (rootfs / "m_file.txt").write_text("m")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer_path = builder._create_layer_tar(rootfs)

        with tarfile.open(layer_path, "r") as tar:
            names = [m.name for m in tar.getmembers()]
        assert names == sorted(names)

    def test_all_timestamps_zeroed(self, tmp_path):
        """Verify all timestamps in tar are zeroed."""
        rootfs = tmp_path / "rootfs"
        rootfs.mkdir()
        (rootfs / "file.txt").write_text("content")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer_path = builder._create_layer_tar(rootfs)

        with tarfile.open(layer_path, "r") as tar:
            for member in tar.getmembers():
                assert member.mtime == 0

    def test_uid_gid_zeroed(self, tmp_path):
        """Verify uid and gid are set to 0."""
        rootfs = tmp_path / "rootfs"
        rootfs.mkdir()
        (rootfs / "file.txt").write_text("content")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer_path = builder._create_layer_tar(rootfs)

        with tarfile.open(layer_path, "r") as tar:
            for member in tar.getmembers():
                assert member.uid == 0
                assert member.gid == 0

    def test_uname_gname_empty(self, tmp_path):
        """Verify uname and gname are empty."""
        rootfs = tmp_path / "rootfs"
        rootfs.mkdir()
        (rootfs / "file.txt").write_text("content")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer_path = builder._create_layer_tar(rootfs)

        with tarfile.open(layer_path, "r") as tar:
            for member in tar.getmembers():
                assert member.uname == ""
                assert member.gname == ""

    def test_deterministic_tar_identical_content(self, tmp_path):
        """Verify identical content produces identical tar digests."""
        rootfs1 = tmp_path / "rootfs1"
        rootfs2 = tmp_path / "rootfs2"
        rootfs1.mkdir()
        rootfs2.mkdir()

        for rootfs in [rootfs1, rootfs2]:
            (rootfs / "file1.txt").write_text("content1")
            (rootfs / "file2.txt").write_text("content2")
            (rootfs / "subdir").mkdir()
            (rootfs / "subdir" / "file3.txt").write_text("content3")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer1 = builder._create_layer_tar(rootfs1)
        layer2 = builder._create_layer_tar(rootfs2)

        digest1 = builder._compute_digest(layer1)
        digest2 = builder._compute_digest(layer2)
        assert digest1 == digest2


class TestLayerDigestComputation:
    """Tests for layer digest computation."""

    def test_digest_format(self, tmp_path):
        """Verify digest is in sha256:hex format."""
        rootfs = tmp_path / "rootfs"
        rootfs.mkdir()
        (rootfs / "file.txt").write_text("content")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer_path = builder._create_layer_tar(rootfs)
        digest = builder._compute_digest(layer_path)

        assert digest.startswith("sha256:")
        hex_part = digest[7:]
        assert len(hex_part) == 64
        assert all(c in "0123456789abcdef" for c in hex_part)

    def test_digest_matches_sha256(self, tmp_path):
        """Verify digest matches actual SHA-256 of file."""
        rootfs = tmp_path / "rootfs"
        rootfs.mkdir()
        (rootfs / "file.txt").write_text("test content")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer_path = builder._create_layer_tar(rootfs)
        digest = builder._compute_digest(layer_path)

        sha256 = hashlib.sha256()
        with open(layer_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)

        assert digest == f"sha256:{sha256.hexdigest()}"

    def test_different_content_different_digest(self, tmp_path):
        """Verify different content produces different digests."""
        rootfs1 = tmp_path / "rootfs1"
        rootfs2 = tmp_path / "rootfs2"
        rootfs1.mkdir()
        rootfs2.mkdir()

        (rootfs1 / "file.txt").write_text("content1")
        (rootfs2 / "file.txt").write_text("content2")

        builder = ImageBuilder(tmp_path, "test", "latest")
        layer1 = builder._create_layer_tar(rootfs1)
        layer2 = builder._create_layer_tar(rootfs2)

        digest1 = builder._compute_digest(layer1)
        digest2 = builder._compute_digest(layer2)
        assert digest1 != digest2


class TestManifestDigestComputation:
    """Tests for manifest digest computation."""

    def test_manifest_digest_format(self, tmp_path):
        """Verify manifest digest is in sha256:hex format."""
        builder = ImageBuilder(tmp_path, "testimage", "v1")
        builder.env = {"KEY": "value"}
        builder.workdir = "/app"
        builder.cmd = ["python", "main.py"]
        builder.layers = [{"digest": "sha256:abc123", "size": 100}]

        digest = builder._compute_manifest_digest()

        assert digest.startswith("sha256:")
        hex_part = digest[7:]
        assert len(hex_part) == 64
        assert all(c in "0123456789abcdef" for c in hex_part)

    def test_identical_manifests_same_digest(self, tmp_path):
        """Verify identical manifest content produces identical digests."""
        builder1 = ImageBuilder(tmp_path, "test", "latest")
        builder1.env = {"KEY1": "val1", "KEY2": "val2"}
        builder1.workdir = "/app"
        builder1.cmd = ["cmd"]
        builder1.layers = [{"digest": "sha256:abc", "size": 100}]

        builder2 = ImageBuilder(tmp_path, "test", "latest")
        builder2.env = {"KEY2": "val2", "KEY1": "val1"}
        builder2.workdir = "/app"
        builder2.cmd = ["cmd"]
        builder2.layers = [{"digest": "sha256:abc", "size": 100}]

        digest1 = builder1._compute_manifest_digest()
        digest2 = builder2._compute_manifest_digest()
        assert digest1 == digest2

    def test_different_manifests_different_digest(self, tmp_path):
        """Verify different manifest content produces different digests."""
        builder1 = ImageBuilder(tmp_path, "test", "v1")
        builder1.env = {"KEY": "value1"}
        builder1.layers = []

        builder2 = ImageBuilder(tmp_path, "test", "v2")
        builder2.env = {"KEY": "value2"}
        builder2.layers = []

        digest1 = builder1._compute_manifest_digest()
        digest2 = builder2._compute_manifest_digest()
        assert digest1 != digest2

    def test_manifest_digest_deterministic(self, tmp_path):
        """Verify manifest digest is deterministic (sorted keys)."""
        builder = ImageBuilder(tmp_path, "test", "latest")
        builder.env = {"Z_KEY": "z", "A_KEY": "a", "M_KEY": "m"}
        builder.layers = []

        digest1 = builder._compute_manifest_digest()
        digest2 = builder._compute_manifest_digest()
        assert digest1 == digest2


class TestImageManifestSerialization:
    """Tests for image manifest serialization."""

    def test_manifest_structure(self, tmp_path):
        """Verify manifest has required fields."""
        ensure_state_dirs()
        builder = ImageBuilder(tmp_path, "testimage", "v1")
        builder.env = {"ENV_VAR": "value"}
        builder.workdir = "/workdir"
        builder.cmd = ["executable", "arg"]
        builder.layers = [
            {"digest": "sha256:layer1", "size": 100, "createdBy": "RUN echo"}
        ]

        manifest = {
            "name": builder.name,
            "tag": builder.tag,
            "digest": builder._compute_manifest_digest(),
            "created": "2024-01-01T00:00:00+00:00",
            "config": {
                "Env": [f"{k}={v}" for k, v in sorted(builder.env.items())],
                "Cmd": builder.cmd,
                "WorkingDir": builder.workdir,
            },
            "layers": builder.layers,
        }

        assert manifest["name"] == "testimage"
        assert manifest["tag"] == "v1"
        assert manifest["digest"].startswith("sha256:")
        assert "created" in manifest
        assert manifest["config"]["Env"] == ["ENV_VAR=value"]
        assert manifest["config"]["Cmd"] == ["executable", "arg"]
        assert manifest["config"]["WorkingDir"] == "/workdir"
        assert len(manifest["layers"]) == 1

    def test_manifest_json_serializable(self, tmp_path):
        """Verify manifest can be serialized to JSON."""
        builder = ImageBuilder(tmp_path, "test", "latest")
        builder.env = {"KEY": "value"}
        builder.layers = []

        manifest = {
            "name": builder.name,
            "tag": builder.tag,
            "digest": builder._compute_manifest_digest(),
            "created": "2024-01-01T00:00:00+00:00",
            "config": {
                "Env": [f"{k}={v}" for k, v in sorted(builder.env.items())],
                "Cmd": builder.cmd or [],
                "WorkingDir": builder.workdir,
            },
            "layers": builder.layers,
        }

        json_str = json.dumps(manifest)
        parsed = json.loads(json_str)
        assert parsed == manifest

    def test_manifest_canonical_form(self, tmp_path):
        """Verify manifest uses canonical JSON (sorted keys, no spaces)."""
        builder = ImageBuilder(tmp_path, "test", "latest")
        builder.env = {"B": "2", "A": "1"}
        builder.layers = [{"digest": "sha256:abc", "size": 100}]

        manifest = {
            "name": builder.name,
            "tag": builder.tag,
            "digest": "",
            "created": "",
            "config": {
                "Env": [f"{k}={v}" for k, v in sorted(builder.env.items())],
                "Cmd": builder.cmd or [],
                "WorkingDir": builder.workdir,
            },
            "layers": builder.layers,
        }

        canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
        assert ": " not in canonical
        assert '"A=1"' in canonical
        assert '"B=2"' in canonical

    def test_env_sorted_in_manifest(self, tmp_path):
        """Verify Env variables are sorted in manifest."""
        builder = ImageBuilder(tmp_path, "test", "latest")
        builder.env = {"Z_VAR": "z", "A_VAR": "a", "M_VAR": "m"}

        manifest_config_env = [f"{k}={v}" for k, v in sorted(builder.env.items())]
        assert manifest_config_env == ["A_VAR=a", "M_VAR=m", "Z_VAR=z"]
