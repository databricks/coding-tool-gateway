"""Status reports may be inserted only between complete terminal commands."""

import threading

import pytest

from ucode.terminal_output import TerminalOutput

REPORT = b"\x1b]7501;state=working:id=ug/test\x07"


@pytest.mark.parametrize(
    "command",
    [
        b"\x1b[31m",
        b"\x1b[?2026h",
        b"\x1b(0",
        b"\x1b]0;title\x07",
        b"\x1b]0;title\x1b\\",
        b"\x1bPpayload\x1b\\",
        b"\x1b_apc\x1b\\",
        b"\x1b^private\x1b\\",
        "\u009b31m".encode(),
        "\u009dtitle\u009c".encode(),
        "é".encode(),
        "中".encode(),
        "😀".encode(),
    ],
)
def test_every_split_of_a_terminal_command_or_character_defers_reports(command):
    for split in range(1, len(command)):
        writes = []
        output = TerminalOutput(writes.append)
        output.forward(command[:split])
        output.enqueue(REPORT)
        output.flush()
        assert b"".join(writes) == command[:split], split
        output.forward(command[split:])
        assert b"".join(writes) == command + REPORT, split


def test_a_report_arriving_while_the_application_is_quiet_is_published():
    writes = []
    output = TerminalOutput(writes.append)
    output.enqueue(REPORT)
    output.flush()
    output.flush()
    assert writes == [REPORT]


@pytest.mark.parametrize("unfinished", [b"\x1b[3", b"\x1b]title", b"\xf0\x9f"])
def test_exit_cancels_incomplete_output_before_clearing_and_ignores_late_reports(unfinished):
    writes = []
    output = TerminalOutput(writes.append)
    output.forward(unfinished)
    clear = b"\x1b]7501;state=clear:id=ug\x07"
    output.enqueue(clear)
    output.finish()
    output.enqueue(REPORT)
    output.flush()
    assert b"".join(writes) == unfinished + b"\x18" + clear


def test_the_worker_only_queues_and_the_relay_alone_writes():
    writes = []
    owner = threading.get_ident()

    def write(data):
        assert threading.get_ident() == owner
        writes.append(data)

    output = TerminalOutput(write)
    output.forward(b"\x1b[3")
    worker = threading.Thread(target=lambda: output.enqueue(REPORT))
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert writes == [b"\x1b[3"]
    output.forward(b"1m")
    assert b"".join(writes) == b"\x1b[31m" + REPORT
