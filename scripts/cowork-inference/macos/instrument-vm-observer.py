import hashlib
import json
import sys
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os as process

BASE = "a6d03be56939ab8947642ee89dd53c12f3112c82"


def instrument(root, driver, output):
    probe = root / "scripts/cowork-inference/macos/probe.py"
    original = probe.read_text()
    expected = process.run(
        ["/usr/bin/git", "show", f"{BASE}:scripts/cowork-inference/macos/probe.py"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout
    if original != expected:
        raise ValueError("Observer requires exact unmodified a6 probe")
    launch = "                app = process.popen(\n"
    entry = 'if __name__ == "__main__":\n'
    if original.count(launch) != 1 or original.count(entry) != 1:
        raise ValueError("Unexpected probe boundaries")
    source = driver / "scripts/cowork-inference/macos/vm_lifecycle_observer.py"
    target = probe.with_name(source.name)
    target.write_bytes(source.read_bytes())
    modified = original.replace(
        launch, '                vm_observer.hook("before-launch")\n' + launch
    )
    modified = modified.replace(
        entry,
        "import vm_lifecycle_observer as vm_observer\n\nvm_observer.install_hooks(globals())\n\n\n"
        + entry,
    )
    probe.write_text(modified)
    patch = process.run(
        ["/usr/bin/git", "diff", "--", str(probe.relative_to(root))],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout
    (output / "observer-instrumentation.patch").write_text(patch)
    (output / "observer-instrumentation.json").write_text(
        json.dumps(
            {
                "baseSHA": BASE,
                "instrumented": True,
                "unmodifiedProbeSHA256": hashlib.sha256(original.encode()).hexdigest(),
                "instrumentedProbeSHA256": hashlib.sha256(modified.encode()).hexdigest(),
                "observerSHA256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "hooks": ["before-launch", "before-stop", "after-stop"],
                "timingChange": "Each synchronous observer hook adds up to 2 seconds; original stop is delegated exactly once; launch call unchanged",
                "nativeAcceptance": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    instrument(*(Path(value) for value in sys.argv[1:]))
