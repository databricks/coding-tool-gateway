import plistlib
import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/cowork-inference/update-policy.py"
policy = runpy.run_path(str(SCRIPT))


@pytest.mark.parametrize("existing", [None, {"disableAutoUpdates": False, "other": ["preserved"]}])
def test_macos_update_policy_preserves_existing_preferences(tmp_path, existing):
    path = tmp_path / "managed/desktop.plist"
    if existing is not None:
        path.parent.mkdir()
        path.write_bytes(plistlib.dumps(existing))
    policy["disable_macos_updates"](path)
    assert plistlib.loads(path.read_bytes()) == {**(existing or {}), "disableAutoUpdates": True}


@pytest.mark.parametrize("original", [b"invalid plist", plistlib.dumps(["not a dictionary"])])
def test_macos_update_policy_does_not_replace_malformed_preferences(tmp_path, original):
    path = tmp_path / "desktop.plist"
    path.write_bytes(original)
    with pytest.raises(ValueError):
        policy["disable_macos_updates"](path)
    assert path.read_bytes() == original
