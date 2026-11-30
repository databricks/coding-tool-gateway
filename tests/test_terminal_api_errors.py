"""Distinguish Codex's ongoing reconnect from a terminal request failure."""

import unittest

from tests.integration.utils.evidence import assert_no_terminal_api_error


class TestTerminalApiErrors(unittest.TestCase):
    def test_inner_retry_exhaustion_during_native_reconnect_is_not_terminal(self):
        for heading in ("Server is busy, reconnecting", "Reconnecting..."):
            for attempt in (1, 5):
                for status in ("429 Too Many Requests", "503 Service Unavailable"):
                    with self.subTest(heading=heading, attempt=attempt, status=status):
                        screen = (
                            f"◦ {heading} {attempt}/5 (3s • esc to interrupt)\n"
                            f"  └ Exceeded retry limit, last status: {status}\n"
                            "› Ask Codex to do anything"
                        )
                        assert_no_terminal_api_error(screen)

    def test_terminal_exhaustion_is_not_hidden_by_another_reconnect(self):
        retrying = (
            "◦ Server is busy, reconnecting 1/5 (3s • esc to interrupt)\n"
            "  └ Exceeded retry limit, last status: 429 Too Many Requests\n"
        )
        terminal = "■ Exceeded retry limit, last status: 429 Too Many Requests"
        for screen in (terminal, retrying + terminal, terminal + "\n" + retrying):
            with self.subTest(screen=screen):
                with self.assertRaises(AssertionError) as error:
                    assert_no_terminal_api_error(screen)
                self.assertIn(screen, str(error.exception))

    def test_reconnect_does_not_hide_a_permanent_error(self):
        for detail in (
            "unexpected status 401 Unauthorized",
            "unexpected status 403 Forbidden: PERMISSION_DENIED",
            "Exceeded retry limit, last status: 403 Forbidden",
        ):
            with self.subTest(detail=detail):
                screen = (
                    "◦ Server is busy, reconnecting 1/5 (3s • esc to interrupt)\n"
                    f"  └ {detail}"
                )
                with self.assertRaises(AssertionError):
                    assert_no_terminal_api_error(screen)

    def test_earlier_reconnect_does_not_hide_a_later_failure(self):
        for prefix in (
            "◦ Server is busy, reconnecting 1/5 (3s • esc to interrupt)\n• Request failed",
            "Server is busy, reconnecting 1/5",
        ):
            with self.subTest(prefix=prefix):
                screen = prefix + "\n  └ Exceeded retry limit, last status: 429 Too Many Requests"
                with self.assertRaises(AssertionError):
                    assert_no_terminal_api_error(screen)
