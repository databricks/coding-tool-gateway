"""Keep pinned Claude Desktop builds stable on disposable CI runners."""

import os
import plistlib
import sys
from pathlib import Path

MACOS_POLICY = Path("/Library/Managed Preferences/com.anthropic.claudefordesktop.plist")
WINDOWS_POLICY = r"SOFTWARE\Policies\Claude"


def disable_macos_updates(path):
    policy = plistlib.loads(path.read_bytes()) if path.exists() else {}
    if not isinstance(policy, dict):
        raise ValueError("Claude Desktop managed preferences must be a dictionary")
    policy["disableAutoUpdates"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(policy))
    if plistlib.loads(path.read_bytes()).get("disableAutoUpdates") is not True:
        raise RuntimeError("Claude Desktop update policy was not retained")


def disable_windows_updates():
    import winreg

    access = winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, WINDOWS_POLICY, 0, access) as key:
        winreg.SetValueEx(key, "disableAutoUpdates", 0, winreg.REG_DWORD, 1)
        if winreg.QueryValueEx(key, "disableAutoUpdates") != (1, winreg.REG_DWORD):
            raise RuntimeError("Claude Desktop update policy was not retained")


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run on a disposable GitHub Actions runner")
    if sys.platform == "darwin":
        disable_macos_updates(MACOS_POLICY)
    elif sys.platform == "win32":
        disable_windows_updates()
    else:
        raise RuntimeError("Claude Desktop CI policy supports macOS and Windows only")
    print("Claude Desktop automatic updates disabled for the pinned CI build")


if __name__ == "__main__":
    main()
