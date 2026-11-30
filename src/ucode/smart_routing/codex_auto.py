"""Launch-local Auto selection for the native Codex model menu."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import uuid4

from websockets.exceptions import ConnectionClosed

from ucode.config_io import atomic_write_json
from ucode.smart_routing.codex_feedback import (
    CodexFeedbackInput,
    CodexSmartRouter,
    ThreadOwnership,
    collect_feedback,
)
from ucode.smart_routing.session_env import (
    AUTO_MODEL,
    auto_state_path,
    session_routing_enabled,
    set_session_environment,
)


@dataclass(frozen=True)
class CapturedEffort:
    """Real thread effort an Auto placeholder replaced; `effort is None` is a real unset state."""

    effort: str | None


# The synthetic Auto row's fixed placeholder effort. The TUI's reasoning shortcuts
# walk a row's supported efforts (empty for Auto), so no user gesture can send an
# effort-bearing Auto update with any other value while Auto is current.
PLACEHOLDER_EFFORT = "medium"


class CodexAutoPicker:
    def __init__(
        self,
        router: CodexSmartRouter,
        inputs: CodexFeedbackInput,
        send: Callable[[str], Awaitable[None]],
        notify: Callable[[str], Awaitable[None]],
    ):
        self.router = router
        self.inputs = inputs
        self.send = send
        self.notify = notify
        self.models: dict[str, dict] = {}
        self.requests: dict[str | int, str] = {}
        self.pending: dict[str, asyncio.Future] = {}
        self.selections: dict[str | int, tuple[str, str | CapturedEffort | None]] = {}
        self.default_selection: str | None = None
        self.effort_before_auto: CapturedEffort | None = None
        self.settings: dict = {}
        self.thread_id: str | None = None
        self.turn_id = ""
        self.busy = False
        self.saved_model: str | None = None
        self.upload_tasks: set[asyncio.Task] = set()

    async def ui_enabled(self) -> bool:
        try:
            return await asyncio.to_thread(session_routing_enabled, self.router.controls)
        except (OSError, ValueError):
            return False

    @property
    def main_model(self) -> str | None:
        return self.settings.get("model")

    async def request(self, method: str, params: dict) -> None:
        request_id = f"ug-auto-{uuid4().hex}"
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = future
        try:
            await self.send(json.dumps({"id": request_id, "method": method, "params": params}))
            response = await asyncio.wait_for(future, timeout=10)
            if "error" in response:
                raise ValueError("Codex rejected the model change. Reopen /model to retry.")
        finally:
            self.pending.pop(request_id, None)

    async def before_tui(self, message: dict) -> bool:
        """Return True when a request was rejected locally."""
        method, params = message.get("method"), message.get("params")
        request_id = message.get("id")
        if not isinstance(params, dict) or not isinstance(request_id, (str, int)):
            return False
        if method in ("model/list", "thread/start", "thread/resume"):
            self.requests[request_id] = method
            if method != "model/list":
                # A new session invalidates a pending placeholder capture.
                self.effort_before_auto = None
        if method == "turn/start" and params.get("threadId") == self.thread_id:
            if self.busy:
                await self.notify(
                    json.dumps(
                        {
                            "id": request_id,
                            "error": {
                                "code": -32600,
                                "message": "Finish or cancel the Auto model picker first.",
                            },
                        }
                    )
                )
                return True
        if method == "thread/settings/update" and params.get("threadId") == self.thread_id:
            model = params.get("model")
            # Collaboration-only updates also carry the visible model (e.g. Shift+Tab).
            # Reselecting Auto without a model update is handled by its native config write.
            if isinstance(model, str) and self.main_model and not self.busy:
                if model == AUTO_MODEL or model in self.models:
                    self.busy = True
                    # A fresh selection displaces any pending placeholder capture.
                    self.effort_before_auto = None
                    # Auto's effort is only the synthetic row's placeholder.
                    effort = None if model == AUTO_MODEL else params.get("effort")
                    self.selections[request_id] = (model, effort)
                    # Accept the native menu action before opening a prompt: the TUI awaits this RPC.
                    params["model"] = self.main_model
                    params.pop("effort", None)
                    params.pop("collaborationMode", None)
            elif self.busy:
                params.pop("effort", None)
        if params.get("model") == AUTO_MODEL:
            if not self.main_model:
                await self.notify(
                    json.dumps(
                        {
                            "id": request_id,
                            "error": {
                                "code": -32602,
                                "message": "Auto needs an active main model. Select a model first.",
                            },
                        }
                    )
                )
                return True
            params["model"] = self.main_model
        collaboration = params.get("collaborationMode")
        if isinstance(collaboration, dict):
            settings = collaboration.get("settings")
            if isinstance(settings, dict) and settings.get("model") == AUTO_MODEL:
                settings["model"] = self.main_model
                if (
                    method == "thread/settings/update"
                    and params.get("threadId") == self.thread_id
                    and params.get("model") is None
                    and params.get("effort") == PLACEHOLDER_EFFORT
                    and not self.busy
                ):
                    # Only the Auto reselect applies the row's fixed placeholder (the
                    # shortcuts cannot step an effort the row does not advertise), so
                    # a real effort choice never matches and is forwarded untouched.
                    # The capture survives unrelated requests until the save consumes it.
                    effort = self.settings.get("effort")
                    self.effort_before_auto = CapturedEffort(effort)
                    if effort is None:
                        # null effort means "no change", so an unset effort must never
                        # get the placeholder; a collaboration mode would apply it too.
                        params.pop("effort", None)
                        settings["reasoning_effort"] = None
        # Native /model also saves defaults. Never persist the synthetic menu ID.
        edits = params.get("edits", []) if method == "config/batchWrite" else []
        if method == "config/value/write":
            edits = [params]
        # Only a config write that saves an effort consumes the pending capture:
        # the reselect save pairs its Auto model write with the effort default the
        # placeholder must not overwrite, while a lone Auto selection must not.
        saves_effort = any(
            isinstance(edit, dict) and edit.get("keyPath") == "model_reasoning_effort"
            for edit in edits
        )
        effort_before_auto = self.effort_before_auto
        if saves_effort:
            self.effort_before_auto = None
        else:
            effort_before_auto = None
        for edit in edits:
            if isinstance(edit, dict):
                if (
                    edit.get("keyPath") == "model"
                    and edit.get("value") == AUTO_MODEL
                    and not self.busy
                    and self.thread_id
                    and self.main_model
                ):
                    self.busy = True
                    self.selections[request_id] = (AUTO_MODEL, effort_before_auto)
                if edit.get("keyPath") == "model_reasoning_effort" and self.default_selection:
                    self.selections[request_id] = (self.default_selection, edit.get("value"))
                    self.default_selection = None
                if edit.get("keyPath") == "model" and (
                    edit.get("value") == AUTO_MODEL or self.busy
                ):
                    edit["value"] = self.main_model
                if edit.get("keyPath") == "model_reasoning_effort" and self.busy:
                    # An unset captured effort keeps the saved default unset instead of
                    # the placeholder leaking in.
                    edit["value"] = (
                        effort_before_auto.effort
                        if isinstance(effort_before_auto, CapturedEffort)
                        else self.settings.get("effort")
                    )
        return False

    async def observe(
        self, message: dict
    ) -> tuple[bool, tuple[str, str | CapturedEffort | None] | None]:
        """Consume private replies; otherwise annotate native models/settings in place."""
        request_id = message.get("id")
        is_reply = message.get("method") is None
        if is_reply and isinstance(request_id, str) and request_id.startswith("ug-auto-"):
            future = self.pending.get(request_id)
            if future is not None and not future.done():
                future.set_result(message)
            return True, None
        method = self.requests.pop(request_id, None) if is_reply else None
        result = message.get("result")
        if method == "model/list" and isinstance(result, dict):
            rows = result.get("data")
            if isinstance(rows, list):
                for row in rows:
                    if (
                        isinstance(row, dict)
                        and isinstance(row.get("model"), str)
                        and not row.get("hidden")
                        and row["model"] != AUTO_MODEL
                        and isinstance(row.get("defaultReasoningEffort"), str)
                        and isinstance(row.get("supportedReasoningEfforts"), list)
                        and all(
                            isinstance(option, dict)
                            and isinstance(option.get("reasoningEffort"), str)
                            for option in row["supportedReasoningEfforts"]
                        )
                    ):
                        self.models[row["model"]] = row
                if self.models and not any(
                    isinstance(row, dict) and row.get("model") == AUTO_MODEL for row in rows
                ):
                    base = self.models.get(self.main_model) or next(iter(self.models.values()))
                    result["data"] = [
                        {
                            **base,
                            "id": AUTO_MODEL,
                            "model": AUTO_MODEL,
                            "displayName": "Auto",
                            "description": "Choose your main model; smart-route subagents.",
                            "isDefault": False,
                            # Codex uses this for an empty list; max/ultra would open its effort popup.
                            "supportedReasoningEfforts": [],
                            "defaultReasoningEffort": PLACEHOLDER_EFFORT,
                        },
                        *rows,
                    ]
        if method in ("thread/start", "thread/resume") and isinstance(result, dict):
            thread = result.get("thread", {})
            thread_id = thread.get("id") if isinstance(thread, dict) else None
            if self.router.threads.get(thread_id) is ThreadOwnership.ROOT:
                self.thread_id = thread_id
                self.settings = {
                    "model": result.get("model"),
                    "effort": result.get("reasoningEffort"),
                }
                if await self.ui_enabled():
                    result["model"] = AUTO_MODEL
        params = message.get("params")
        if isinstance(params, dict) and params.get("threadId") == self.thread_id:
            if message.get("method") == "turn/started":
                turn = params.get("turn")
                self.turn_id = turn.get("id", "") if isinstance(turn, dict) else ""
            if message.get("method") == "thread/settings/updated":
                settings = params.get("threadSettings")
                if isinstance(settings, dict):
                    self.settings = settings.copy()
                    if await self.ui_enabled():
                        settings["model"] = AUTO_MODEL
        if (
            self.main_model
            and self.main_model != self.saved_model
            and (
                method in ("thread/start", "thread/resume")
                or message.get("method") == "thread/settings/updated"
            )
        ):
            try:
                await asyncio.to_thread(
                    atomic_write_json,
                    auto_state_path(self.router.controls),
                    {"model": self.main_model},
                )
                self.saved_model = self.main_model
            except (OSError, RuntimeError) as exc:
                logging.getLogger(__name__).warning(
                    "Could not update Codex Auto model state: %s", exc
                )
        choice = self.selections.pop(request_id, None) if is_reply else None
        if choice and "error" in message:
            self.default_selection = None
            captured = choice[1] if isinstance(choice[1], CapturedEffort) else None
            if captured is not None and captured.effort is not None:
                # The failed save leaves the placeholder the reselect applied upstream.
                # busy stays closed until the undo lands, so a newer /model choice
                # cannot complete first and race the restore.
                task = asyncio.create_task(self.undo_placeholder(captured))
                self.upload_tasks.add(task)
                task.add_done_callback(self.upload_tasks.discard)
            else:
                self.busy = False
            choice = None
        if choice and choice[0] != AUTO_MODEL and choice[1] is None and self.busy:
            # Enter saves its effort in a later batch write; the session shortcut sends it here.
            self.default_selection = choice[0]
            choice = None
        return False, choice

    async def ask(self, question: dict) -> list[str] | None:
        assert self.thread_id is not None
        # Picker prompts are independent of inference turns and must also work before the first prompt.
        return await self.inputs.ask(self.thread_id, f"ug-auto-{uuid4().hex}", question)

    async def route(self, action: str, reason: str | None = None) -> dict:
        arguments = {"action": action}
        if reason is not None:
            arguments["reason"] = reason
        async with self.router.lock:
            return await asyncio.to_thread(
                self.router.execute, {"threadId": self.thread_id, "arguments": arguments}
            )

    async def report_delivery(self, report_id: str) -> None:
        process = self.router.uploads.pop(report_id, None)
        if process is None:
            return
        try:
            result = await self.router.delivery(report_id, process)
            message = result["message"]
        except (OSError, RuntimeError, ValueError):
            message = f"Feedback delivery is unconfirmed. Feedback ID: {report_id}."
        try:
            await self.notify(
                json.dumps(
                    {
                        "method": "warning",
                        "params": {"threadId": self.thread_id, "message": message},
                    }
                )
            )
        except (OSError, RuntimeError, ConnectionClosed):
            pass

    async def undo_placeholder(self, captured: CapturedEffort) -> None:
        """Undo the placeholder a failed reselect save left applied on the thread.

        observe() keeps busy closed across this undo, so a newer /model choice
        cannot overwrite the thread effort or settings first.
        """
        try:
            await self.request(
                "thread/settings/update",
                {"threadId": self.thread_id, "effort": captured.effort},
            )
            self.settings["effort"] = captured.effort
        except (OSError, RuntimeError, ValueError, TimeoutError, KeyError, ConnectionClosed) as exc:
            # Keep reporting the placeholder the thread still runs on; the reopened
            # picker lets the next /model choice retry the restore.
            try:
                await self.notify(
                    json.dumps(
                        {
                            "method": "warning",
                            "params": {
                                "threadId": self.thread_id,
                                "message": (
                                    "Could not restore the previous reasoning effort: "
                                    f"{exc}. Reopen /model to pick it again."
                                ),
                            },
                        }
                    )
                )
            except (OSError, RuntimeError, ConnectionClosed):
                pass
        finally:
            self.busy = False

    async def choose(self, choice: tuple[str, str | CapturedEffort | None]) -> None:
        selection, requested_effort = choice
        # For Auto, a captured effort is the real one its placeholder replaced upstream.
        real_effort = (
            requested_effort.effort
            if isinstance(requested_effort, CapturedEffort)
            else requested_effort
        )
        # Only a captured set effort was displaced by the placeholder and needs
        # restoring; an unset one never received the placeholder (see before_tui).
        restore = (
            selection == AUTO_MODEL
            and isinstance(requested_effort, CapturedEffort)
            and real_effort is not None
        )
        old_settings = {**self.settings, **({"effort": real_effort} if restore else {})}
        old_controls = None
        restored = not restore
        try:
            old_controls = json.loads(await asyncio.to_thread(self.router.controls.read_text))
            if not isinstance(old_controls, dict):
                old_controls = None
                raise ValueError("Invalid Smart Router session controls.")
            if restore:
                await self.request(
                    "thread/settings/update",
                    {"threadId": self.thread_id, "effort": real_effort},
                )
                self.settings["effort"] = real_effort
                restored = True
            model = selection
            if selection == AUTO_MODEL:
                ordered = sorted(self.models, key=lambda name: name != self.main_model)
                names = {}
                for name in ordered:
                    display = self.models[name].get("displayName")
                    names[name] = display if isinstance(display, str) and display else name
                counts = Counter(names.values())
                labels = {
                    f"{display} ({name})" if counts[display] > 1 else display: name
                    for name, display in names.items()
                }
                answer = await self.ask(
                    {
                        "id": "auto_main_model",
                        "header": "Main model",
                        "question": "Choose the main model for Auto. Subagents will be smart-routed.",
                        "isOther": False,
                        "isSecret": False,
                        "options": [
                            {
                                "label": label,
                                "description": self.models[name].get("description", ""),
                            }
                            for label, name in labels.items()
                        ],
                    }
                )
                if not answer:
                    return
                model = labels.get(answer[0]) if len(answer) == 1 else None
                if model is None:
                    raise ValueError("Select a model from the offered Auto catalog.")
                if self.turn_id and model != self.main_model:
                    answer = await self.ask(
                        {
                            "id": "auto_confirm",
                            "header": "Switch model",
                            "question": "Changing the main model can lose prompt-cache reuse. Continue?",
                            "isOther": False,
                            "isSecret": False,
                            "options": [
                                {
                                    "label": "Switch model",
                                    "description": f"Use {answer[0]} for the main agent.",
                                },
                                {
                                    "label": "Cancel",
                                    "description": "Keep the current main model and routing state.",
                                },
                            ],
                        }
                    )
                    if answer != ["Switch model"]:
                        return
            row = self.models.get(model)
            if row is None:
                raise ValueError("The selected model is no longer available. Reopen /model.")
            effort = real_effort or old_settings.get("effort")
            supported_efforts = row["supportedReasoningEfforts"]
            if effort not in {option["reasoningEffort"] for option in supported_efforts}:
                effort = row["defaultReasoningEffort"]
            if selection == AUTO_MODEL and supported_efforts:
                answer = await self.ask(
                    {
                        "id": "auto_effort",
                        "header": "Reasoning",
                        "question": "Choose the reasoning effort for Auto's main model.",
                        "isOther": False,
                        "isSecret": False,
                        "options": [
                            {
                                "label": option["reasoningEffort"],
                                "description": option.get("description", ""),
                            }
                            for option in sorted(
                                supported_efforts,
                                key=lambda option: option["reasoningEffort"] != effort,
                            )
                        ],
                    }
                )
                if not answer:
                    return
                if len(answer) != 1 or answer[0] not in {
                    option["reasoningEffort"] for option in supported_efforts
                }:
                    raise ValueError("Select a reasoning effort from the offered model options.")
                effort = answer[0]
            result = await self.route("on" if selection == AUTO_MODEL else "off")
            if result.get("needs_reason"):
                reason = await collect_feedback(self.ask)
                if reason is None:
                    await self.route("cancel")
                    return
                result = await self.route("off", reason)
                if result.get("validation_error"):
                    raise ValueError(result["message"])
            if await self.ui_enabled() != (selection == AUTO_MODEL):
                if selection == AUTO_MODEL:
                    # Model-list validation deliberately keeps routing off; rollback must not undo it.
                    old_controls = None
                raise ValueError(result.get("message", "Could not change Smart Router state."))
            if result.get("delivery") == "pending":
                task = asyncio.create_task(self.report_delivery(result["feedback_id"]))
                self.upload_tasks.add(task)
                task.add_done_callback(self.upload_tasks.discard)
            await self.request(
                "thread/settings/update",
                {"threadId": self.thread_id, "model": model, "effort": effort},
            )
            await self.request(
                "config/batchWrite",
                {
                    "edits": [
                        {"keyPath": "model", "value": model, "mergeStrategy": "replace"},
                        {
                            "keyPath": "model_reasoning_effort",
                            "value": effort,
                            "mergeStrategy": "replace",
                        },
                    ]
                },
            )
            self.settings.update(model=model, effort=effort)
        except (OSError, RuntimeError, ValueError, TimeoutError, KeyError) as exc:
            # Restore the accepted model and routing state if a later step fails. The
            # settings restore doubles as a retry of a failed placeholder restore.
            message = str(exc)
            if old_controls is not None:
                try:
                    await asyncio.to_thread(
                        set_session_environment, old_controls, env=self.router.environment
                    )
                    await self.request(
                        "thread/settings/update",
                        {
                            "threadId": self.thread_id,
                            "model": old_settings["model"],
                            "effort": old_settings.get("effort"),
                        },
                    )
                    restored = True
                except (OSError, RuntimeError, ValueError, TimeoutError, KeyError) as rollback:
                    message += f" Could not restore the previous selection: {rollback}"
            elif restore and not restored:
                # The controls read or validation failed before the placeholder
                # restore could run; undo the placeholder even though no routing
                # state can be rolled back.
                try:
                    await self.request(
                        "thread/settings/update",
                        {"threadId": self.thread_id, "effort": old_settings.get("effort")},
                    )
                    restored = True
                except (OSError, RuntimeError, ValueError, TimeoutError, KeyError) as rollback:
                    message += f" Could not restore the previous selection: {rollback}"
            if restored:
                # A failed restore leaves the thread on the placeholder; keep reporting it.
                self.settings = old_settings
            await self.notify(
                json.dumps(
                    {
                        "method": "warning",
                        "params": {"threadId": self.thread_id, "message": message},
                    }
                )
            )
        finally:
            self.busy = False
            settings = self.settings.copy()
            if await self.ui_enabled():
                settings["model"] = AUTO_MODEL
            if {
                "approvalPolicy",
                "approvalsReviewer",
                "collaborationMode",
                "cwd",
                "modelProvider",
                "sandboxPolicy",
            } <= settings.keys():
                await self.notify(
                    json.dumps(
                        {
                            "method": "thread/settings/updated",
                            "params": {"threadId": self.thread_id, "threadSettings": settings},
                        }
                    )
                )
