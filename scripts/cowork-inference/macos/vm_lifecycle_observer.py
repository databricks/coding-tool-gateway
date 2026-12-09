import ctypes
import json
import os
import re
import selectors
import subprocess
import sys
import time
from pathlib import Path

from diagnostics import redact

from ucode.os_compatibility import subprocess_cross_os as process

APP = "/Applications/Claude.app/Contents/"
VZ = "/System/Library/Frameworks/Virtualization.framework/"
MAX_SECONDS = 2280
MAX_SNAPSHOTS = 2400
MAX_OUTPUT = 5_000_000
MAX_RAW = 8_000_000


def safe(value):
    text = redact(str(value))
    return re.sub(r"/(?:Users|home|private/var|var/folders)/[^\s\"'<>]+", "[PRIVATE_PATH]", text)


def sample():
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    lib.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    lib.proc_pidpath.restype = ctypes.c_int
    result = process.run(
        ["/bin/ps", "-axo", "pid=,ppid=,lstart=,%cpu=,rss="],
        capture_output=True,
        text=True,
        check=True,
        timeout=0.5,
        env={**os.environ, "LC_ALL": "C"},
    )
    rows = []
    unavailable = 0
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) != 9:
            unavailable += 1
            continue
        pid, ppid = map(int, fields[:2])
        buffer = ctypes.create_string_buffer(4096)
        count = lib.proc_pidpath(pid, buffer, len(buffer))
        if count <= 0:
            unavailable += 1
            continue
        rows.append(
            {
                "pid": pid,
                "ppid": ppid,
                "start": " ".join(fields[2:7]),
                "cpu": float(fields[7]),
                "rssKB": int(fields[8]),
                "path": buffer.value.decode("utf-8", errors="replace"),
            }
        )
    return {"rows": rows, "pathUnavailable": unavailable}


def scoped(snapshot, remembered):
    rows = snapshot["rows"]
    identities = {f"{row['pid']}:{row['start']}": row for row in rows}
    owned = {key for key, row in identities.items() if row["path"].startswith(APP)}
    reasons = dict.fromkeys(owned, "exact_bundle")
    for key in remembered & identities.keys():
        owned.add(key)
        reasons.setdefault(key, "remembered_descendant")
    while True:
        pids = {identities[key]["pid"] for key in owned}
        children = {key for key, row in identities.items() if row["ppid"] in pids} - owned
        if not children:
            break
        owned |= children
        reasons.update(dict.fromkeys(children, "descendant"))
    remembered |= owned
    framework = {key for key, row in identities.items() if row["path"].startswith(VZ)}
    return [
        {**identities[key], "reason": reasons.get(key, "framework_unassigned")}
        for key in sorted(owned | framework)
    ]


def hook(label):
    private = Path(os.environ["RUNNER_TEMP"]) / "cowork-vm-observer-private"
    request = private / f"request-{os.getpid()}-{time.monotonic_ns()}.json"
    started = time.monotonic()
    try:
        request.write_text(json.dumps({"label": label, "wall": time.time(), "monotonic": started}))
        ack = request.with_suffix(".ack")
        while time.monotonic() - started < 2:
            if ack.exists():
                ack.unlink()
                return
            time.sleep(0.02)
    except OSError:
        pass
    try:
        output = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence" / "vm-observer"
        output.mkdir(exist_ok=True)
        with (output / "unavailable-hooks.jsonl").open("a") as stream:
            stream.write(
                json.dumps(
                    {
                        "label": label,
                        "snapshotUnavailable": True,
                        "elapsed": time.monotonic() - started,
                    }
                )
                + "\n"
            )
    except OSError:
        pass


def install_hooks(namespace):
    original_stop = namespace["stop_app"]

    def observed_stop(*args, **kwargs):
        hook("before-stop")
        try:
            return original_stop(*args, **kwargs)
        finally:
            hook("after-stop")

    namespace["stop_app"] = observed_stop


def crash_metadata(started, ended, paths):
    reports = []
    unavailable = []
    for directory in [
        Path.home() / "Library/Logs/DiagnosticReports",
        Path("/Library/Logs/DiagnosticReports"),
    ]:
        try:
            candidates = list(directory.iterdir())
        except OSError as exc:
            unavailable.append(type(exc).__name__)
            continue
        for path in candidates:
            try:
                info = path.stat()
                if path.suffix not in {".ips", ".crash"} or not started <= info.st_mtime <= ended:
                    continue
                if len(reports) >= 20:
                    return {"reports": reports, "overflow": True, "unavailable": unavailable}
                if info.st_size > 2_000_000:
                    unavailable.append("oversize_report_skipped")
                    continue
                text = path.read_text(errors="replace")
                if path.suffix == ".ips":
                    decoder = json.JSONDecoder()
                    _, offset = decoder.raw_decode(text)
                    body = text[offset:].lstrip()
                    data = decoder.raw_decode(body)[0] if body else json.loads(text)
                    executable = data.get("procPath", "")
                    if executable not in paths and not executable.startswith(APP):
                        continue
                    exception = data.get("exception", {})
                    termination = data.get("termination", {})
                    reports.append(
                        {
                            "timestamp": data.get("captureTime"),
                            "pid": data.get("pid"),
                            "ppid": data.get("parentPid"),
                            "path": executable,
                            "exceptionType": exception.get("type"),
                            "exceptionCode": str(exception.get("codes", ""))[:100],
                            "terminationNamespace": termination.get("namespace"),
                            "terminationCode": termination.get("code"),
                            "osVersion": data.get("osVersion", {}).get("train"),
                            "appVersion": data.get("bundleInfo", {}).get(
                                "CFBundleShortVersionString"
                            ),
                        }
                    )
                else:
                    fields = dict(
                        re.findall(
                            r"^(Path|Date/Time|OS Version|Exception Type|Exception Codes|Termination Reason):\s*(.*)$",
                            text,
                            re.M,
                        )
                    )
                    executable = fields.get("Path", "")
                    if executable in paths or executable.startswith(APP):
                        reports.append({key: value[:200] for key, value in fields.items()})
            except (OSError, ValueError, TypeError, AttributeError):
                unavailable.append("report_parse_unavailable")
    return {"reports": reports, "unavailable": unavailable}


def observe(private, output):
    started = time.time()
    deadline = time.monotonic() + MAX_SECONDS
    output.mkdir(parents=True, exist_ok=True)
    remembered = set()
    all_pids, paths = set(), set()
    count = size = raw_size = 0
    status = {
        "instrumented": True,
        "baseSHA": "a6d03be56939ab8947642ee89dd53c12f3112c82",
        "snapshotTimeoutSeconds": 0.8,
        "hookBoundSeconds": 2,
        "frameworkOwnership": "unassigned unless separately correlated",
    }
    raw = private / "virtualization-private.jsonl"
    log = None
    selector = selectors.DefaultSelector()
    try:
        log = process.popen(
            [
                "/usr/bin/log",
                "stream",
                "--style",
                "ndjson",
                "--level",
                "info",
                "--predicate",
                'subsystem BEGINSWITH "com.apple.Virtualization" OR process == "com.apple.Virtualization.VirtualMachine"',
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        os.set_blocking(log.stdout.fileno(), False)
        selector.register(log.stdout, selectors.EVENT_READ)
        with raw.open("wb") as capture, (output / "processes.jsonl").open("w") as snapshots:
            os.chmod(raw, 0o600)
            while time.monotonic() < deadline and not (private / "stop").exists():
                requests = sorted(private.glob("request-*.json"))[:16]
                marker = json.loads(requests[0].read_text()) if requests else {"label": "periodic"}
                entry = {"wall": time.time(), "monotonic": time.monotonic(), "marker": marker}
                if count >= MAX_SNAPSHOTS or size >= MAX_OUTPUT:
                    status["snapshotOverflow"] = True
                    break
                try:
                    result = process.run(
                        [sys.executable, __file__, "sample"],
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=0.8,
                    )
                    if len(result.stdout.encode()) > 1_000_000:
                        raise ValueError("snapshot_size_bound")
                    full = json.loads(result.stdout)
                    rows = scoped(full, remembered)
                    all_pids.update(row["pid"] for row in rows)
                    paths.update(row["path"] for row in rows)
                    entry.update(
                        processes=rows,
                        pathUnavailable=full["pathUnavailable"],
                        snapshotElapsed=time.monotonic() - entry["monotonic"],
                    )
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    entry["unavailable"] = type(exc).__name__
                rendered = safe(json.dumps(entry)) + "\n"
                if size + len(rendered.encode()) > MAX_OUTPUT:
                    status["snapshotOverflow"] = True
                    break
                snapshots.write(rendered)
                snapshots.flush()
                size += len(rendered.encode())
                count += 1
                if requests:
                    requests[0].with_suffix(".ack").touch()
                    requests[0].unlink()
                for key, _ in selector.select(timeout=0.25):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        status["unifiedLogExited"] = log.poll()
                        selector.unregister(key.fileobj)
                    elif raw_size + len(chunk) <= MAX_RAW:
                        capture.write(chunk)
                        raw_size += len(chunk)
                    else:
                        status["unifiedLogOverflow"] = True
                        log.terminate()
                        selector.unregister(key.fileobj)
                if not requests:
                    time.sleep(0.75)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        status["observerUnavailable"] = type(exc).__name__
    finally:
        if log is not None:
            try:
                log.terminate()
                log.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                log.kill()
                log.wait(timeout=2)
        status.update(
            snapshots=count, rawBytes=raw_size, lifetimeBoundReached=time.monotonic() >= deadline
        )
        exported = 0
        try:
            with (output / "virtualization.jsonl").open("w") as stream:
                if raw.exists():
                    for line in raw.read_text(errors="replace").splitlines():
                        try:
                            item = json.loads(line)
                        except ValueError:
                            continue
                        pid = item.get("processID")
                        if pid not in all_pids:
                            continue
                        message = item.get("eventMessage", "")
                        if not re.search(
                            r"vm|guest|boot|start|stop|fail|error|fault|connection", message, re.I
                        ):
                            continue
                        row = {
                            key: item.get(key)
                            for key in [
                                "timestamp",
                                "subsystem",
                                "category",
                                "processID",
                                "activityIdentifier",
                                "messageType",
                            ]
                        }
                        row["message"] = message[:512]
                        row["ownership"] = "unassigned_framework_or_observed_process"
                        rendered = safe(json.dumps(row)) + "\n"
                        if exported + len(rendered.encode()) > 1_000_000:
                            status["unifiedExportOverflow"] = True
                            break
                        stream.write(rendered)
                        exported += len(rendered.encode())
            crashes = safe(json.dumps(crash_metadata(started, time.time(), paths)))
            if len(crashes.encode()) > 64000:
                crashes = json.dumps({"overflow": True})
            (output / "crashes.json").write_text(crashes)
        finally:
            raw.unlink(missing_ok=True)
            status["rawDeleted"] = not raw.exists()
            status["unifiedExportBytes"] = exported
            (output / "status.json").write_text(json.dumps(status, indent=2))


def main():
    if sys.argv[1] == "sample":
        print(json.dumps(sample()))
        return
    private = Path(os.environ["RUNNER_TEMP"]) / "cowork-vm-observer-private"
    output = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence/vm-observer"
    if sys.argv[1] == "start":
        private.mkdir(mode=0o700, exist_ok=False)
        with (private / "stderr").open("w") as errors:
            daemon = process.popen(
                [sys.executable, __file__, "observe"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=errors,
                start_new_session=True,
            )
        (private / "pid").write_text(str(daemon.pid))
    elif sys.argv[1] == "observe":
        observe(private, output)
    elif sys.argv[1] == "stop":
        (private / "stop").touch()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (output / "status.json").exists():
            time.sleep(0.1)
        if not (output / "status.json").exists():
            raise RuntimeError("Observer final artifact unavailable; raw evidence excluded")
        status = json.loads((output / "status.json").read_text())
        if status.get("rawDeleted") is not True or not status.get("snapshots"):
            raise RuntimeError("Observer finalization failed")


if __name__ == "__main__":
    main()
