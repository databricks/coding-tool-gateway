"""Launcher-owned Smart Router commands for the native Codex terminal."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

from websockets.exceptions import ConnectionClosed

from ucode.smart_routing.codex_feedback import (
    CodexFeedbackInput,
    CodexSmartRouter,
    ThreadOwnership,
    smart_router_command,
)


class CodexRouterCommands:
    def __init__(
        self,
        router: CodexSmartRouter,
        inputs: CodexFeedbackInput,
        send: Callable[[str], Awaitable[None]],
        notify: Callable[[str], Awaitable[None]],
        log: Callable[[str], None],
    ):
        self.router, self.inputs = router, inputs
        self.send, self.notify = send, notify
        self.log = log
        self.initialize_request: str | int | None = None
        self.initialized = False
        self.pending: dict[str, asyncio.Future] = {}
        self.active: tuple[str, str] | None = None
        self.command_tasks: set[asyncio.Task] = set()
        self.upload_tasks: set[asyncio.Task] = set()

    def observe(self, message: dict) -> bool:
        request_id = message.get("id")
        if message.get("method") is not None or not isinstance(request_id, (str, int)):
            return False
        if request_id == self.initialize_request:
            self.initialized = "result" in message
            self.initialize_request = None
            return False
        if isinstance(request_id, str) and request_id.startswith("ug-router-history-"):
            future = self.pending.get(request_id)
            if future is not None and not future.done():
                future.set_result(message)
            return True
        return False

    async def interrupt(self, message: dict) -> bool:
        params = message.get("params")
        if message.get("method") != "turn/interrupt" or not isinstance(params, dict):
            return False
        if self.active is None or params.get("threadId") != self.active[0]:
            return False
        if params.get("turnId") not in (None, self.active[1]):
            return False
        self.inputs.cancel(*self.active)
        if isinstance(message.get("id"), (str, int)):
            await self.notify(json.dumps({"id": message["id"], "result": {}}))
        return True

    async def before_tui(self, message: dict) -> bool:
        method, params, request_id = (
            message.get("method"),
            message.get("params"),
            message.get("id"),
        )
        if not isinstance(params, dict) or not isinstance(request_id, (str, int)):
            return False
        if method == "initialize":
            self.initialize_request = request_id
            return False
        if (
            method == "turn/start"
            and self.active is not None
            and params.get("threadId") == self.active[0]
        ):
            await self.notify(
                json.dumps(
                    {
                        "id": request_id,
                        "error": {
                            "code": -32600,
                            "message": "Finish or cancel the Smart Router command first.",
                        },
                    }
                )
            )
            return True
        action = smart_router_command(params) if method == "turn/start" else None
        thread_id = params.get("threadId")
        if (
            action is None
            or not self.initialized
            or not isinstance(thread_id, str)
            or self.router.threads.get(thread_id) is not ThreadOwnership.ROOT
        ):
            return False
        turn_id = f"ug-smart-router-{uuid4().hex}"
        self.active = (thread_id, turn_id)
        task = asyncio.create_task(self.run_command(request_id, thread_id, turn_id, action))
        self.command_tasks.add(task)
        task.add_done_callback(self.command_done)
        return True

    def command_done(self, task: asyncio.Task) -> None:
        self.command_tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            self.log(f"[ERR] Smart Router command: {type(error).__name__}")

    async def run_command(
        self, request_id: str | int, thread_id: str, turn_id: str, action: str
    ) -> None:
        turn = {"id": turn_id, "items": [], "status": "inProgress", "error": None}
        await self.notify(json.dumps({"id": request_id, "result": {"turn": turn}}))
        await self.notify(
            json.dumps(
                {
                    "method": "turn/started",
                    "params": {
                        "threadId": thread_id,
                        "turn": turn,
                    },
                }
            )
        )

        async def ask(question: dict):
            return await self.inputs.ask(thread_id, turn_id, question)

        try:
            if action == "off":
                self.router.off_turns.add((thread_id, turn_id))
            response = await self.router.call(
                {
                    "threadId": thread_id,
                    "turnId": turn_id,
                    "arguments": {"action": action},
                },
                ask,
            )
            text = response["contentItems"][0]["text"]
            result = json.loads(text) if response["success"] else {"message": text}
            text = "\n".join([result["message"], *result.get("notices", [])])
            try:
                await self.save_result(thread_id, turn_id, f"$smart-router {action}", text)
            except (OSError, ValueError, TimeoutError):
                text += "\nCould not save this command's result to conversation history."
            item = await self.display(thread_id, turn_id, text, item_id=f"{turn_id}-result")
            turn = {**turn, "items": [item], "status": "completed"}
            await self.notify(
                json.dumps(
                    {
                        "method": "turn/completed",
                        "params": {
                            "threadId": thread_id,
                            "turn": turn,
                        },
                    }
                )
            )
            if result.get("delivery") == "pending":
                task = asyncio.create_task(
                    self.report_delivery(thread_id, turn_id, result["feedback_id"])
                )
                self.upload_tasks.add(task)
                task.add_done_callback(self.upload_tasks.discard)
        finally:
            self.router.off_turns.discard((thread_id, turn_id))
            self.inputs.canceled_turns.discard((thread_id, turn_id))
            self.active = None

    async def save_result(self, thread_id: str, turn_id: str, command: str, text: str) -> None:
        request_id = f"ug-router-history-{uuid4().hex}"
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = future
        try:
            await self.send(
                json.dumps(
                    {
                        "id": request_id,
                        "method": "thread/inject_items",
                        "params": {
                            "threadId": thread_id,
                            "items": [
                                {
                                    "type": "message",
                                    "id": f"{turn_id}-command",
                                    "role": "user",
                                    "content": [{"type": "input_text", "text": command}],
                                },
                                {
                                    "type": "message",
                                    "id": f"{turn_id}-result",
                                    "role": "assistant",
                                    "content": [{"type": "output_text", "text": text}],
                                },
                            ],
                        },
                    }
                )
            )
            reply = await asyncio.wait_for(future, 10)
            if "error" in reply:
                raise ValueError("Could not save the command result.")
        finally:
            self.pending.pop(request_id, None)

    async def display(
        self, thread_id: str, turn_id: str, text: str, *, item_id: str | None = None
    ) -> dict:
        item = {
            "type": "agentMessage",
            "id": item_id or f"ug-router-{uuid4().hex}",
            "text": text,
            "phase": None,
            "memoryCitation": None,
        }
        for method, timestamp in (
            ("item/started", "startedAtMs"),
            ("item/completed", "completedAtMs"),
        ):
            await self.notify(
                json.dumps(
                    {
                        "method": method,
                        "params": {
                            "threadId": thread_id,
                            "turnId": turn_id,
                            "item": item,
                            timestamp: int(time.time() * 1000),
                        },
                    }
                )
            )
        return item

    async def report_delivery(self, thread_id: str, turn_id: str, report_id: str) -> None:
        process = self.router.uploads.pop(report_id)
        try:
            status = await self.router.delivery(report_id, process)
            text = status["message"]
        except (OSError, ValueError):
            text = f"Feedback delivery is unconfirmed. Feedback ID: {report_id}."
        try:
            await self.display(thread_id, turn_id, text)
        except (OSError, ConnectionClosed):
            pass
