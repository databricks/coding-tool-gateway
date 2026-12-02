"""Keep the three independently packaged MDM installers on the same ug revision."""

import re
from pathlib import Path

MDM = Path(__file__).resolve().parents[1] / "scripts" / "mdm"


def test_mdm_installers_pin_the_same_ug_commit():
    shell_refs = [
        re.search(r'UG_REF="\$\{UG_REF:-([0-9a-f]{40})\}"', (MDM / name).read_text())
        for name in ("macos-provision.sh", "linux-provision.sh")
    ]
    windows_ref = re.search(
        r"\[string\]\$UgRef = '([0-9a-f]{40})'",
        (MDM / "windows-provision.ps1").read_text(),
    )
    assert all(shell_refs) and windows_ref is not None
    assert len({match.group(1) for match in [*shell_refs, windows_ref] if match}) == 1
