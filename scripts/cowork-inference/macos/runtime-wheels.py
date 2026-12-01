"""Prepare a locked native ARM runtime on the protected package runner."""

import argparse
import hashlib
import json
import tomllib
from pathlib import Path
from urllib.parse import unquote, urlsplit

from packaging.requirements import Requirement

ARM_ENVIRONMENT = {
    "implementation_name": "cpython",
    "implementation_version": "3.12.10",
    "os_name": "posix",
    "platform_machine": "arm64",
    "platform_python_implementation": "CPython",
    "platform_release": "",
    "platform_system": "Darwin",
    "platform_version": "",
    "python_full_version": "3.12.10",
    "python_version": "3.12",
    "sys_platform": "darwin",
    "extra": "",
}


def arm_requirements(lines):
    pins = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        requirement = Requirement(line)
        if requirement.marker:
            if any(
                name in str(requirement.marker) for name in ("platform_release", "platform_version")
            ):
                raise ValueError("Runtime requires explicit target kernel metadata")
            if not requirement.marker.evaluate(ARM_ENVIRONMENT):
                continue
        versions = list(requirement.specifier)
        if (
            requirement.url
            or len(versions) != 1
            or versions[0].operator != "=="
            or "*" in versions[0].version
        ):
            raise ValueError(f"Runtime requirement is not exactly pinned: {requirement.name}")
        pin = f"{requirement.name}=={versions[0].version}"
        name = requirement.name.lower().replace("_", "-")
        if name in pins and pins[name] != pin:
            raise ValueError(f"Conflicting runtime pins: {requirement.name}")
        pins[name] = pin
    if not pins:
        raise ValueError("No native runtime requirements")
    return sorted(pins.values())


def verify_wheels(directory, lock):
    hashes = {
        unquote(urlsplit(wheel["url"]).path.rsplit("/", 1)[-1]): wheel["hash"]
        for package in lock["package"]
        for wheel in package.get("wheels", [])
    }
    verified = {}
    for path in directory.glob("*.whl"):
        with path.open("rb") as source:
            digest = "sha256:" + hashlib.file_digest(source, "sha256").hexdigest()
        if hashes.get(path.name) != digest:
            raise ValueError(f"Wheel does not match frozen lock: {path.name}")
        verified[path.name] = digest
    if not verified:
        raise ValueError("No runtime wheels downloaded")
    return verified


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    select = commands.add_parser("select")
    select.add_argument("--requirements", type=Path, required=True)
    select.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--directory", type=Path, required=True)
    verify.add_argument("--lock", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "select":
        pins = arm_requirements(args.requirements.read_text().splitlines())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text("\n".join(pins) + "\n")
        print(f"Selected {len(pins)} pinned ARM runtime dependencies")
        return
    with args.lock.open("rb") as source:
        verified = verify_wheels(args.directory, tomllib.load(source))
    (args.directory / "manifest.json").write_text(json.dumps(verified, indent=2) + "\n")
    print(f"Verified {len(verified)} runtime wheel hashes against frozen lock")


if __name__ == "__main__":
    main()
