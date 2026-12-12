import json
import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/cowork-inference/macos/vm-cache.py"
cache_tools = runpy.run_path(str(SCRIPT))
DESKTOP_SHA256 = "a" * 64
ORIGIN = "b" * 40


@pytest.fixture
def cached_download(tmp_path):
    bundle = tmp_path / "source"
    bundle.mkdir()
    (bundle / "rootfs.img.zst").write_bytes(b"compressed vendor image")
    for name in cache_tools["ORIGIN_FILES"]:
        (bundle / name).write_text(ORIGIN)
    (bundle / "rootfs.img").write_bytes(b"expanded image")
    (bundle / "sessiondata.img").write_bytes(b"private session state")
    (bundle / "credentials.json").write_text("private credentials")
    cache = tmp_path / "cache"
    cache_tools["stage_cache"](bundle, cache, DESKTOP_SHA256, "X64")
    return bundle, cache, tmp_path / "destination/bundle"


def test_cache_restores_only_download_and_native_origin_metadata(cached_download):
    source, cache, destination = cached_download
    assert {p.name for p in cache.iterdir()} == {*cache_tools["CACHE_FILES"], "manifest.json"}
    assert cache_tools["restore_cache"](cache, destination, DESKTOP_SHA256, "X64") == (
        True,
        "restored",
    )
    assert {p.name for p in destination.iterdir()} == set(cache_tools["CACHE_FILES"])
    for name in cache_tools["CACHE_FILES"]:
        assert (destination / name).read_bytes() == (source / name).read_bytes()
    assert (source / "sessiondata.img").read_bytes() == b"private session state"


@pytest.mark.parametrize(
    "damage",
    (
        "corrupt",
        "truncated",
        "missing-origin",
        "wrong-origin",
        "bad-manifest",
        "extra-file",
        "symlink",
    ),
)
def test_bad_cache_falls_back_without_creating_a_partial_bundle(cached_download, damage):
    _, cache, destination = cached_download
    archive = cache / "rootfs.img.zst"
    if damage == "corrupt":
        archive.write_bytes(b"x" * archive.stat().st_size)
    elif damage == "truncated":
        archive.write_bytes(b"partial")
    elif damage == "missing-origin":
        (cache / ".rootfs.img.origin").unlink()
    elif damage == "wrong-origin":
        (cache / ".rootfs.img.zst.origin").write_text("c" * 40)
    elif damage == "bad-manifest":
        (cache / "manifest.json").write_text("not json")
    elif damage == "extra-file":
        (cache / "sessiondata.img").write_bytes(b"state must never be restored")
    else:
        archive.rename(cache.parent / "outside")
        archive.symlink_to(cache.parent / "outside")
    assert cache_tools["restore_cache"](cache, destination, DESKTOP_SHA256, "X64") == (
        False,
        "invalid",
    )
    assert not destination.exists()


@pytest.mark.parametrize("build,architecture", [("c" * 64, "X64"), (DESKTOP_SHA256, "ARM64")])
def test_cache_from_another_build_or_architecture_is_not_restored(
    cached_download, build, architecture
):
    _, cache, destination = cached_download
    assert cache_tools["restore_cache"](cache, destination, build, architecture)[0] is False
    assert not destination.exists()


def test_missing_cache_uses_the_normal_cold_path(tmp_path):
    destination = tmp_path / "bundle"
    assert cache_tools["restore_cache"](
        tmp_path / "missing", destination, DESKTOP_SHA256, "X64"
    ) == (
        False,
        "miss",
    )
    assert not destination.exists()


def test_restore_never_overwrites_an_existing_vm_bundle(cached_download):
    _, cache, destination = cached_download
    destination.mkdir(parents=True)
    session = destination / "sessiondata.img"
    session.write_bytes(b"existing state")
    assert cache_tools["restore_cache"](cache, destination, DESKTOP_SHA256, "X64") == (
        False,
        "existing-bundle",
    )
    assert list(destination.iterdir()) == [session]
    assert session.read_bytes() == b"existing state"


def test_staging_rejects_mismatched_origin_without_replacing_a_good_cache(cached_download):
    source, cache, _ = cached_download
    original = (cache / "manifest.json").read_bytes()
    (source / ".rootfs.img.origin").write_text("c" * 40)
    with pytest.raises(ValueError, match="origins differ"):
        cache_tools["stage_cache"](source, cache, DESKTOP_SHA256, "X64")
    assert (cache / "manifest.json").read_bytes() == original


def test_manifest_cannot_redirect_restoration_to_other_files(cached_download):
    _, cache, destination = cached_download
    manifest = json.loads((cache / "manifest.json").read_text())
    manifest["files"] = ["../../credentials.json"]
    (cache / "manifest.json").write_text(json.dumps(manifest))
    assert cache_tools["restore_cache"](cache, destination, DESKTOP_SHA256, "X64")[0] is True
    assert {p.name for p in destination.iterdir()} == set(cache_tools["CACHE_FILES"])


def test_interrupted_copy_leaves_no_partial_vm_bundle(cached_download, monkeypatch):
    _, cache, destination = cached_download

    def interrupted_copy(source, target):
        Path(target).write_bytes(b"partial copy")
        raise OSError("disk write failed")

    # Inject a filesystem failure after validation, during atomic installation.
    monkeypatch.setattr(cache_tools["shutil"], "copyfile", interrupted_copy)
    assert cache_tools["restore_cache"](cache, destination, DESKTOP_SHA256, "X64") == (
        False,
        "invalid",
    )
    assert not destination.exists()
    assert list(destination.parent.iterdir()) == []
