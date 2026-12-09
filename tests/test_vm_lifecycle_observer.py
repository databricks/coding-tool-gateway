import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/macos"


@pytest.fixture
def observer(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("observer", SCRIPTS / "vm_lifecycle_observer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_scoped_retains_reparented_children_but_rejects_reused_pid(observer):
    def row(pid, ppid, path, start="first"):
        return {"pid": pid, "ppid": ppid, "path": path, "start": start}

    remembered = set()
    rows = [
        row(1, 0, observer.APP + "MacOS/Claude"),
        row(2, 1, "/opt/sdk/node"),
        row(3, 0, observer.VZ + "VM"),
        row(4, 0, "/unrelated"),
    ]
    found = observer.scoped({"rows": rows}, remembered)
    assert {item["pid"] for item in found} == {1, 2, 3}
    assert next(item for item in found if item["pid"] == 3)["reason"] == "framework_unassigned"
    assert (
        observer.scoped({"rows": [row(2, 0, "/opt/sdk/node")]}, remembered)[0]["reason"]
        == "remembered_descendant"
    )
    assert observer.scoped({"rows": [row(2, 0, "/unrelated", "second")]}, remembered) == []


def test_stop_hook_delegates_exact_once_preserving_result_and_exception(observer, monkeypatch):
    events = []
    monkeypatch.setattr(observer, "hook", events.append)
    token = object()

    def original(*args, **kwargs):
        events.append((args, kwargs))
        return token

    namespace = {"stop_app": original}
    observer.install_hooks(namespace)
    assert namespace["stop_app"](token, flag=True) is token
    assert events == ["before-stop", ((token,), {"flag": True}), "after-stop"]
    events.clear()

    def failure():
        events.append("original")
        raise RuntimeError("original failure")

    namespace = {"stop_app": failure}
    observer.install_hooks(namespace)
    with pytest.raises(RuntimeError, match="original failure"):
        namespace["stop_app"]()
    assert events == ["before-stop", "original", "after-stop"]


@pytest.mark.parametrize("output_limit", [1, 5_000_000])
def test_real_stdout_text_capture_redaction_bounds_and_raw_deletion(
    observer, monkeypatch, tmp_path, output_limit
):
    private = tmp_path / "private"
    private.mkdir()
    output = tmp_path / "output"
    helper = tmp_path / "sample.py"
    helper.write_text(
        "import json,pathlib\n"
        + f"pathlib.Path({str(private / 'stop')!r}).touch()\n"
        + "print(json.dumps({'rows': [{'pid': 123, 'ppid': 1, 'start': 'first', 'path': '/Applications/Claude.app/Contents/MacOS/Claude', 'cpu': 1, 'rssKB': 1}], 'pathUnavailable': 0}))\n"
    )
    monkeypatch.setattr(observer, "__file__", str(helper))
    monkeypatch.setattr(observer, "MAX_OUTPUT", output_limit)
    monkeypatch.setenv("DATABRICKS_BEARER", "private-sentinel")
    real_popen = subprocess.Popen
    monkeypatch.setattr(
        observer.process,
        "popen",
        lambda *a, **k: real_popen(
            [
                sys.executable,
                "-c",
                'import json,time; print(json.dumps({"processID":123,"eventMessage":"VM error private-sentinel /Users/test/secret","subsystem":"com.apple.Virtualization"}),flush=True); time.sleep(1)',
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ),
    )
    monkeypatch.setattr(observer, "crash_metadata", lambda *a: {"reports": []})
    observer.observe(private, output)
    status = json.loads((output / "status.json").read_text())
    assert status["rawDeleted"] is True
    assert not (private / "virtualization-private.jsonl").exists()
    assert (output / "processes.jsonl").stat().st_size <= output_limit
    rendered = "".join(path.read_text() for path in output.iterdir())
    assert "private-sentinel" not in rendered
    assert "/Users/test/secret" not in rendered
    if output_limit == 1:
        assert status["snapshotOverflow"] is True
    else:
        assert status["snapshots"] == 1
        assert json.loads((output / "processes.jsonl").read_text())["processes"][0]["pid"] == 123


def test_instrumentation_preserves_launch_call_and_stop_function(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location(
        "instrument", SCRIPTS / "instrument-vm-observer.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = subprocess.run(
        ["/usr/bin/git", "show", f"{module.BASE}:scripts/cowork-inference/macos/probe.py"],
        cwd=SCRIPTS,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    root = tmp_path / "harness"
    probe = root / "scripts/cowork-inference/macos/probe.py"
    probe.parent.mkdir(parents=True)
    probe.write_text(original)
    output = tmp_path / "evidence"
    output.mkdir()
    monkeypatch.setattr(
        module.process,
        "run",
        lambda command, **kwargs: SimpleNamespace(
            stdout=original if "show" in command else "patch"
        ),
    )
    module.instrument(root, SCRIPTS.parents[2], output)
    modified = probe.read_text()

    def extract(code):
        tree = ast.parse(code)
        stop = next(
            item
            for item in tree.body
            if isinstance(item, ast.FunctionDef) and item.name == "stop_app"
        )
        launches = [
            item
            for item in ast.walk(tree)
            if isinstance(item, ast.Call)
            and isinstance(item.func, ast.Attribute)
            and item.func.attr == "popen"
        ]
        return ast.dump(stop), [ast.dump(item) for item in launches]

    assert extract(original) == extract(modified)
    report = json.loads((output / "observer-instrumentation.json").read_text())
    assert report["nativeAcceptance"] is False
    assert report["baseSHA"] == module.BASE
    assert "os.environ[" not in modified[len(original) :]


def test_sampler_uses_public_pidpath_api_without_command_arguments(observer):
    source = Path(observer.__file__).read_text()
    assert '"pid=,ppid=,lstart=,%cpu=,rss="' in source
    assert "proc_pidpath" in source
    assert "ctypes.Structure" not in source
    assert '"args="' not in source and '"command="' not in source
