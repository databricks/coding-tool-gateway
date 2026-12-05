"""Tests for agents/copilot.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
import uuid

import pytest

from ucode.agents import copilot
from ucode.databricks import (
    AnthropicModelCatalog,
    ModelServiceEntry,
)
from ucode.telemetry import client_platform

WS = "https://example.databricks.com"
PROXY = "http://127.0.0.1:4321"
SONNET = "system.ai.claude-sonnet-5-5"
GPT = "system.ai.gpt-5-4"
SONNET_REF = "databricks/claude-sonnet-5-5"
GPT_REF = "databricks-responses/gpt-5-4"


def catalog(*ids: str) -> list[copilot.CopilotModel]:
    return copilot.build_copilot_catalog(ids)


class TestCopilotSpec:
    def test_binary(self):
        assert copilot.SPEC["binary"] == "copilot"

    def test_package(self):
        assert copilot.SPEC["package"] == "@github/copilot"

    def test_display(self):
        assert copilot.SPEC["display"] == "GitHub Copilot CLI"

    def test_config_path_is_ucode_env_file(self):
        assert copilot.SPEC["config_path"].name == "ucode.env"


class TestClassifyCopilotModel:
    @pytest.mark.parametrize(
        ("model", "wire"),
        [
            ("system.ai.claude-sonnet-5-5", "anthropic"),
            ("system.ai.claude-sonnet-5-5[1m]", "anthropic"),
            ("databricks-claude-sonnet-4-6", "anthropic"),
            ("main.models.claude-opus-4-7", "anthropic"),
            ("system.ai.gpt-5-4", "responses"),
            ("system.ai.gpt-6-1-sol", "responses"),
            ("databricks-gpt-5-3-codex", "responses"),
            ("system.ai.gpt-4-1", "completions"),
            ("system.ai.gpt-6.1-sol", "responses"),
            ("databricks-gpt-4o", "completions"),
            ("system.ai.gpt-4o-mini", "completions"),
            ("gpt-5.4", "responses"),
            ("claude-sonnet-4.5", "anthropic"),
            ("system.ai.glm-5-3", "completions"),
            ("system.ai.kimi-k3-1-pro", "completions"),
            ("system.ai.deepseek-v4-1-flash-1017", "completions"),
            ("databricks-glm-5-3-flash-scale", "completions"),
            ("system.ai.kimi-k3-neo", "completions"),
            ("system.ai.glm-9", "completions"),
        ],
    )
    def test_names_decide_the_wire(self, model, wire):
        assert copilot.classify_copilot_model(model) == wire

    @pytest.mark.parametrize(
        ("model", "reason"),
        [
            ("system.ai.gemini-3-flash", "Gemini"),
            ("system.ai.gpt-oss-120b", "Claude, GPT, GLM, Kimi and DeepSeek"),
            ("system.ai.meta-llama-3-3-70b-instruct", "Claude, GPT"),
            ("system.ai.gte-large-en", "Claude, GPT"),
            ("system.ai.claude-opus-4-1", "thinking"),
            ("anthropic-aigw-12e8d1ee-system.ai.gpt-5-6-sol", "alias"),
        ],
    )
    def test_excluded_models_say_why(self, model, reason):
        assert copilot.classify_copilot_model(model) is None
        assert reason in (copilot.copilot_exclusion_reason(model) or "")

    def test_advertised_routes_only_exclude(self):
        assert copilot.classify_copilot_model(SONNET, ["mlflow/v1/embeddings"]) is None
        # gpt-5-3-codex lists only openai/codex Responses, which the gateway also serves on mlflow.
        codex_routes = ["openai/v1/responses", "codex/v1/responses"]
        assert (
            copilot.classify_copilot_model("system.ai.gpt-5-3-codex", codex_routes) == "responses"
        )

    def test_open_models_need_chat_completions(self):
        deepseek = "system.ai.deepseek-v4-1-flash-1017"
        routes = ["mlflow/v1/chat/completions", "mlflow/v1/responses"]

        assert copilot.classify_copilot_model(deepseek, routes) == "completions"
        assert copilot.classify_copilot_model(deepseek, ["mlflow/v1/responses"]) is None


class TestBuildCopilotCatalog:
    def test_orders_claude_by_family_newest_first_then_gpt(self):
        models = catalog(
            "system.ai.gpt-5-4",
            "system.ai.claude-haiku-4-5",
            "system.ai.claude-sonnet-4-6",
            "system.ai.gpt-6-1-sol",
            "system.ai.claude-sonnet-5-5",
            "system.ai.claude-opus-5-5",
            "system.ai.claude-fable-5-1",
            "system.ai.gemini-3-flash",
        )

        assert [m.id for m in models] == [
            "system.ai.claude-fable-5-1",
            "system.ai.claude-opus-5-5",
            "system.ai.claude-sonnet-5-5",
            "system.ai.claude-sonnet-4-6",
            "system.ai.claude-haiku-4-5",
            "system.ai.gpt-6-1-sol",
            "system.ai.gpt-5-4",
        ]

    def test_open_models_come_after_gpt_on_chat_completions(self):
        models = catalog(
            "system.ai.kimi-k3",
            "system.ai.deepseek-v4-1-flash-1017",
            "system.ai.gpt-4o",
            "system.ai.glm-5-3",
            SONNET,
        )

        assert [m.id for m in models] == [
            SONNET,
            "system.ai.gpt-4o",
            "system.ai.deepseek-v4-1-flash-1017",
            "system.ai.glm-5-3",
            "system.ai.kimi-k3",
        ]

    def test_uses_the_listing_routes_and_drops_duplicates(self):
        models = copilot.build_copilot_catalog(
            [
                ModelServiceEntry(SONNET, ("anthropic/v1/messages",)),
                ModelServiceEntry("system.ai.gte-large-en", ("mlflow/v1/embeddings",)),
                SONNET,
            ]
        )

        assert models == [copilot.CopilotModel(SONNET, "anthropic")]
        assert models[0].ref == SONNET_REF


class TestCatalogFromListings:
    def test_prefers_the_model_services_listing_per_family(self):
        entries = [ModelServiceEntry(GPT), ModelServiceEntry("system.ai.gemini-3-flash")]
        fallback = [SONNET, "databricks-gpt-5-5"]

        assert copilot.catalog_from_listings(entries, fallback) == catalog(SONNET, GPT)

    def test_a_listing_with_only_unusable_models_keeps_the_gateway_families(self):
        entries = [ModelServiceEntry("system.ai.gemini-3-flash")]

        assert copilot.catalog_from_listings(entries, [SONNET, GPT]) == catalog(SONNET, GPT)

    def test_falls_back_to_the_gateway_listings(self):
        assert copilot.catalog_from_listings(None, ["databricks-claude-sonnet-4-6"]) == catalog(
            "databricks-claude-sonnet-4-6"
        )

    def test_prefers_the_anthropic_route_listing_with_its_limits(self):
        gateway = AnthropicModelCatalog(
            model_ids=[
                "system.ai.claude-opus-4-8",
                "anthropic-aigw-481f0baa-system.ai.gpt-6-luna",
                "anthropic-aigw-73ea02b2-system.ai.glm-5-2",
                "system.ai.claude-opus-4-1",
            ],
            model_id_to_display_name={},
            model_id_to_limits={
                "system.ai.claude-opus-4-8": (1_000_000, 128_000),
                "anthropic-aigw-481f0baa-system.ai.gpt-6-luna": (922_000, 128_000),
            },
        )

        models = copilot.catalog_from_listings([ModelServiceEntry(GPT)], [SONNET], gateway)

        assert [(m.id, m.wire, m.listed_limits) for m in models] == [
            ("system.ai.claude-opus-4-8", "anthropic", (1_000_000, 128_000)),
            ("system.ai.gpt-6-luna", "responses", (922_000, 128_000)),
        ]

    def test_open_models_come_from_the_model_services_listing(self):
        gateway = AnthropicModelCatalog(
            model_ids=[
                "system.ai.claude-opus-4-8",
                "anthropic-aigw-ba377e31-system.ai.kimi-k3",
                "anthropic-aigw-73ea02b2-system.ai.glm-5-2",
            ],
            model_id_to_display_name={},
        )
        entries = [
            ModelServiceEntry("system.ai.glm-5-2", ("mlflow/v1/chat/completions",)),
            ModelServiceEntry(
                "system.ai.deepseek-v4-1-flash-1017", ("mlflow/v1/chat/completions",)
            ),
            ModelServiceEntry("system.ai.kimi-k3-neo", ("mlflow/v1/chat/completions",)),
        ]

        models = copilot.catalog_from_listings(entries, [SONNET], gateway)

        assert [(m.id, m.wire) for m in models] == [
            ("system.ai.claude-opus-4-8", "anthropic"),
            ("system.ai.deepseek-v4-1-flash-1017", "completions"),
            ("system.ai.glm-5-2", "completions"),
            ("system.ai.kimi-k3-neo", "completions"),
        ]

    def test_open_models_dont_stand_in_for_a_missing_gpt_family(self):
        entries = [ModelServiceEntry(SONNET), ModelServiceEntry("system.ai.glm-5-2")]

        models = copilot.catalog_from_listings(entries, [SONNET, GPT, "system.ai.kimi-k3"])

        assert [m.id for m in models] == [SONNET, GPT, "system.ai.glm-5-2"]

    def test_an_anthropic_route_listing_of_only_open_models_falls_back(self):
        gateway = AnthropicModelCatalog(
            model_ids=["anthropic-aigw-ba377e31-system.ai.kimi-k3"], model_id_to_display_name={}
        )

        models = copilot.catalog_from_listings([ModelServiceEntry(GPT)], [SONNET], gateway)

        assert models == catalog(SONNET, GPT)

    def test_an_anthropic_route_listing_without_usable_models_falls_back(self):
        gateway = AnthropicModelCatalog(
            model_ids=[], model_id_to_display_name={}, error_msg="HTTP 404"
        )

        assert copilot.catalog_from_listings(
            [ModelServiceEntry(GPT)], [SONNET], gateway
        ) == catalog(SONNET, GPT)

    def test_no_answer_keeps_the_saved_catalog(self):
        assert copilot.catalog_from_listings(None, []) is None

    def test_an_answer_with_nothing_usable_is_an_empty_catalog(self):
        assert (
            copilot.catalog_from_listings([ModelServiceEntry("system.ai.gemini-3-flash")], []) == []
        )


class TestCopilotCatalog:
    def test_managed_list_wins_and_skips_what_copilot_cannot_use(self):
        state = {
            "copilot_static_models": [GPT, "system.ai.gemini-3-flash"],
            "copilot_catalog": copilot.catalog_state(catalog(SONNET)),
        }

        assert copilot.copilot_catalog(state) == catalog(GPT)
        assert copilot.unservable_static_models(state) == [
            (
                "system.ai.gemini-3-flash",
                copilot.copilot_exclusion_reason("system.ai.gemini-3-flash"),
            )
        ]

    def test_managed_list_takes_the_limits_discovery_saved(self):
        discovered = [
            copilot.CopilotModel(SONNET, "anthropic"),
            copilot.CopilotModel(GPT, "responses", (922_000, 128_000)),
        ]
        state = {
            "copilot_static_models": [GPT],
            "copilot_catalog": copilot.catalog_state(discovered),
        }

        [model] = copilot.copilot_catalog(state)

        assert model.listed_limits == (922_000, 128_000)
        assert copilot.catalog_model_limits(model) == (794_000, 128_000)

    def test_managed_model_without_saved_limits_keeps_copilots_default(self):
        state = {
            "copilot_static_models": [GPT],
            "copilot_catalog": copilot.catalog_state(catalog(SONNET)),
        }

        [model] = copilot.copilot_catalog(state)

        assert copilot.catalog_model_limits(model) is None

    def test_an_unusable_managed_list_falls_back_to_discovery(self):
        state = {
            "copilot_static_models": ["system.ai.gemini-3-flash"],
            "copilot_catalog": copilot.catalog_state(catalog(SONNET)),
        }

        assert copilot.copilot_catalog(state) == catalog(SONNET)
        assert copilot.unservable_static_models(state) == []

    def test_saved_catalog(self):
        saved = copilot.catalog_state(catalog(SONNET, GPT))

        assert saved["models"] == [SONNET, GPT]
        assert saved["discovered_at"].endswith("+00:00")
        assert copilot.copilot_catalog({"copilot_catalog": saved}) == catalog(SONNET, GPT)

    def test_saved_catalog_keeps_the_listed_limits(self):
        models = [
            copilot.CopilotModel(SONNET, "anthropic"),
            copilot.CopilotModel(GPT, "responses", (922_000, 128_000)),
        ]

        saved = copilot.catalog_state(models)
        restored = copilot.copilot_catalog({"copilot_catalog": saved})

        assert saved["limits"] == {GPT: [922_000, 128_000]}
        assert [m.listed_limits for m in restored] == [None, (922_000, 128_000)]

    def test_malformed_saved_limits_are_ignored(self):
        saved = dict(copilot.catalog_state(catalog(GPT)), limits={GPT: [0, 1], SONNET: "x"})

        restored = copilot.copilot_catalog({"copilot_catalog": saved})

        assert [copilot.catalog_model_limits(m) for m in restored] == [None]

    def test_an_empty_saved_catalog_does_not_revive_older_lists(self):
        state = {"copilot_catalog": copilot.catalog_state([]), "codex_models": [GPT]}
        assert copilot.copilot_catalog(state) == []

    def test_state_from_before_the_catalog_uses_the_claude_and_gpt_lists(self):
        state = {
            "claude_models": {"sonnet": SONNET},
            "codex_models": [GPT, "system.ai.gpt-oss-120b"],
        }
        assert copilot.copilot_catalog(state) == catalog(SONNET, GPT)


class TestResolveCopilotModel:
    MODELS = catalog(SONNET, GPT, "databricks-claude-opus-4-7")

    @pytest.mark.parametrize(
        "requested",
        [
            SONNET,
            "claude-sonnet-5-5",
            "CLAUDE-Sonnet-5-5",
            f"{SONNET}[1m]",
            SONNET_REF,
            f"dbx-anthropic/{SONNET}",
        ],
    )
    def test_accepts_ids_short_names_and_refs(self, requested):
        assert copilot.resolve_copilot_model(requested, self.MODELS).id == SONNET

    def test_accepts_the_databricks_prefix(self):
        assert copilot.resolve_copilot_model("claude-opus-4-7", self.MODELS).id == (
            "databricks-claude-opus-4-7"
        )

    def test_prefers_the_system_ai_id(self):
        models = catalog("databricks-claude-sonnet-5-5", SONNET)
        assert copilot.resolve_copilot_model("claude-sonnet-5-5", models).id == SONNET

    def test_unknown_model_lists_what_is_available(self):
        with pytest.raises(RuntimeError) as error:
            copilot.resolve_copilot_model("system.ai.gemini-3-flash", self.MODELS)

        message = str(error.value)
        assert "Gemini" in message
        assert f"databricks: databricks-claude-opus-4-7, {SONNET}" in message
        assert f"databricks-responses: {GPT}" in message


class TestLaunchModel:
    MODELS = catalog(SONNET, "system.ai.claude-opus-5-5", GPT)

    def test_requested_model_wins(self):
        state = {"copilot_default_model": SONNET}
        assert copilot.launch_model(state, self.MODELS, requested=GPT).id == GPT

    def test_managed_default_then_list(self):
        assert copilot.launch_model({"copilot_default_model": GPT}, self.MODELS).id == GPT
        assert copilot.launch_model({"copilot_static_models": [GPT]}, catalog(GPT)).id == GPT

    @pytest.mark.parametrize(
        ("ids", "expected"),
        [
            ((GPT, "system.ai.claude-opus-5-5", SONNET), SONNET),
            ((GPT, "system.ai.claude-opus-5-5"), "system.ai.claude-opus-5-5"),
            (("system.ai.claude-fable-5", GPT), GPT),
            (("system.ai.kimi-k3", "system.ai.gpt-4o"), "system.ai.gpt-4o"),
            (("system.ai.kimi-k3", "system.ai.claude-fable-5"), "system.ai.claude-fable-5"),
            (("system.ai.kimi-k3",), "system.ai.kimi-k3"),
        ],
    )
    def test_defaults_to_sonnet_then_opus_then_gpt(self, ids, expected):
        assert copilot.launch_model({}, catalog(*ids)).id == expected

    def test_a_provider_service_starts_on_gpt_before_an_open_model(self):
        models, _ = copilot.build_catalog(
            [("gpt-4o", ()), ("deepseek-v4-1-flash", ()), ("glm-5-2", ())],
            provider_type="openai",
        )

        assert copilot.launch_model({}, models, managed_list=False).id == "gpt-4o"

    def test_an_unavailable_requested_model_warns_and_falls_through(self, capsys):
        model = copilot.launch_model({}, self.MODELS, requested="system.ai.gemini-3-flash")

        assert model.id == SONNET
        assert "gemini-3-flash isn't available in ug copilot" in capsys.readouterr().out

    def test_default_model_is_quiet(self, capsys):
        assert copilot.default_model({"copilot_default_model": "missing"}) is None

    def test_a_managed_models_list_picks_the_start_model(self):
        assert copilot.launch_model({"copilot_models": [GPT]}, self.MODELS).id == GPT

    def test_an_unservable_managed_entry_is_skipped_without_a_second_warning(self, capsys):
        state = {"copilot_static_models": ["system.ai.gemini-3-flash", GPT]}

        assert copilot.launch_model(state, catalog(GPT)).id == GPT
        assert "isn't available" not in capsys.readouterr().out

    def test_a_repeated_candidate_warns_once(self, capsys):
        state = {"copilot_default_model": "system.ai.missing"}

        copilot.launch_model(state, self.MODELS, requested="system.ai.missing")

        assert capsys.readouterr().out.count("isn't available") == 1
        state = {"copilot_default_model": "missing", "codex_models": [GPT]}
        assert copilot.default_model(state) == GPT
        assert capsys.readouterr().out == ""


class TestRewriteModelArgs:
    MODELS = catalog(SONNET, GPT)

    @pytest.mark.parametrize(
        "args",
        [["--model", GPT], [f"--model={GPT}"], ["-m", "gpt-5-4"], ["--model", SONNET, "-m", GPT]],
    )
    def test_rewrites_to_the_registry_ref(self, args):
        rewritten, selected = copilot.rewrite_model_args(["-p", "hi", *args], self.MODELS)

        assert selected == copilot.CopilotModel(GPT, "responses")
        assert rewritten[:2] == ["-p", "hi"]
        assert rewritten[-2:] == ["--model", GPT_REF]

    def test_leaves_arguments_after_the_separator(self):
        rewritten, selected = copilot.rewrite_model_args(["--", "--model", "x"], self.MODELS)
        assert (rewritten, selected) == (["--", "--model", "x"], None)

    def test_unknown_model_raises(self):
        with pytest.raises(RuntimeError, match="isn't available"):
            copilot.rewrite_model_args(["--model", "system.ai.claude-opus-4-1"], self.MODELS)


class TestCopilotCatalogModelId:
    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("system.ai.claude-sonnet-5-5", "claude-sonnet-5.5"),
            ("system.ai.claude-opus-4-7[1m]", "claude-opus-4.7"),
            ("system.ai.claude-sonnet-5", "claude-sonnet-5"),
            ("system.ai.claude-haiku-4-5", "claude-haiku-4.5"),
            ("system.ai.claude-haiku-5-5", "claude-sonnet-5.5"),
            ("databricks-claude-sonnet-4-6", "claude-sonnet-4.6"),
            ("claude-sonnet-4-5-20250929", "claude-sonnet-4.5"),
            ("us.anthropic.claude-sonnet-4-6", "claude-sonnet-4.6"),
            ("claude-sonnet-4-5@20250929", "claude-sonnet-4.5"),
            ("us.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4.5"),
            ("global.anthropic.claude-opus-4-8", "claude-opus-4.8"),
            ("anthropic.claude-opus-4-8", "claude-opus-4.8"),
            ("anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4.5"),
        ],
    )
    def test_maps_claude_ids(self, model, expected):
        assert copilot.copilot_catalog_model_id(model) == expected

    def test_other_models_have_no_catalog_id(self):
        assert copilot.copilot_catalog_model_id(GPT) is None


class TestSystemAiClaudeModel:
    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("system.ai.claude-opus-5-5", "claude-opus-5-5"),
            ("system.ai.claude-sonnet-5[1m]", "claude-sonnet-5"),
            ("system.ai.claude-opus-4-7[foo.bar]", "claude-opus-4-7"),
            ("anthropic-aigw-1234abcd-system.ai.claude-haiku-5-5", "claude-haiku-5-5"),
            ("system.ai.claude-haiku-4-5-20251001", "claude-haiku-4-5"),
            ("System.AI.Claude-Opus-5-5", "claude-opus-5-5"),
            ("system.ai.claude-mythos-1", "claude-mythos-1"),
        ],
    )
    def test_returns_the_claude_model_behind_system_ai_ids(self, model, expected):
        assert copilot.system_ai_claude_model(model) == expected

    @pytest.mark.parametrize(
        "model",
        [
            "system.ai.claude-sonnet",
            "system.ai.claude-opus-9-admin",
            "system.ai.claude-fable-old",
            "main.models.claude-sonnet-5",
            "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
            "claude-haiku-4-5",
            "system.ai.gpt-5",
            "main.models.my-endpoint",
            "main.default.leelly",
            "databricks-claude-haiku-4-5",
        ],
    )
    def test_other_models_behave_as_themselves(self, model):
        assert copilot.system_ai_claude_model(model) is None


class TestClassifyProviderModel:
    @pytest.mark.parametrize(
        ("model", "provider_type", "wire"),
        [
            ("claude-sonnet-5", "anthropic", "anthropic"),
            ("us.anthropic.claude-sonnet-4-6", "amazon_bedrock", "anthropic"),
            ("anthropic.claude-opus-4-8", "bedrock_mantle", "anthropic"),
            ("gpt-5.5", "openai", "responses"),
            ("gpt-5-nano", "openai", "responses"),
            ("o3-mini", "openai", "responses"),
            ("gpt-4o", "azure_openai", "completions"),
            ("my-gpt4o-deployment", "azure_openai", "completions"),
            ("claude-opus-4-8", "microsoft_foundry", "anthropic"),
            ("gpt-5-nano", "microsoft_foundry", "responses"),
            ("deepseek", "microsoft_foundry", "completions"),
        ],
    )
    def test_provider_type_and_id_decide_the_wire(self, model, provider_type, wire):
        assert copilot.classify_model(model, provider_type=provider_type) == (wire, None)

    def test_declared_non_chat_apis_exclude(self):
        wire, why = copilot.classify_model(
            "embed-v-4-0", ["openai/v1/embeddings"], provider_type="openai"
        )

        assert wire is None
        assert "isn't a chat model" in why
        assert copilot.classify_model(
            "gpt-5.2-chat", ["openai/v1/chat/completions"], provider_type="azure_openai"
        ) == ("responses", None)

    @pytest.mark.parametrize(
        ("model", "provider_type", "reason"),
        [
            ("us.anthropic.claude-sonnet-4-6", "openai", None),
            ("amazon.titan-text-express-v1", "amazon_bedrock", "Claude models"),
        ],
    )
    def test_unusable_models_say_why(self, model, provider_type, reason):
        wire, why = copilot.classify_model(model, provider_type=provider_type)
        if reason is None:
            assert wire == "completions"
        else:
            assert wire is None
            assert reason in why


def provider_models(models, provider_type, api_types=None):
    api_types = api_types or {}
    return copilot.build_catalog(
        ((model, api_types.get(model, ())) for model in models), provider_type=provider_type
    )


class TestBuildProviderCatalog:
    def test_keeps_usable_models_in_catalog_order_and_reports_the_rest(self):
        models, skipped = provider_models(
            ["gpt-4o", "text-embedding-3-small", "gpt-5.5", "gpt-5.5"],
            "openai",
            {"text-embedding-3-small": ["openai/v1/embeddings"]},
        )

        assert [(m.id, m.wire) for m in models] == [
            ("gpt-5.5", "responses"),
            ("gpt-4o", "completions"),
        ]
        assert skipped == [
            ("text-embedding-3-small", "it isn't a chat model (it serves openai/v1/embeddings)")
        ]

    def test_foundry_claude_uses_anthropic_whatever_it_declares(self):
        chat = ["openai/v1/chat/completions"]
        models, skipped = provider_models(
            ["deepseek", "claude-opus-4-8"],
            "microsoft_foundry",
            {"deepseek": chat, "claude-opus-4-8": chat},
        )

        assert [(m.id, m.wire) for m in models] == [
            ("claude-opus-4-8", "anthropic"),
            ("deepseek", "completions"),
        ]
        assert skipped == []

    def test_orders_dotted_provider_versions_newest_first(self):
        models, _ = provider_models(
            ["gpt-5", "gpt-5.6", "gpt-5.1", "gpt-5.5", "o1", "o4-mini", "o3"], "openai"
        )

        assert [m.id for m in models] == [
            "gpt-5.6",
            "gpt-5.5",
            "gpt-5.1",
            "gpt-5",
            "o4-mini",
            "o3",
            "o1",
        ]


MPS = "main.default.anthropic_mps"


def _model_service(*models):
    """A UC model service whose routing has one live pay-per-token destination per model."""
    return {
        "config": {
            "routing": {
                "destinations": [
                    {"traffic_percentage": 100, "pay_per_token_config": {"model": f"models/{m}"}}
                    for m in models
                ]
            }
        }
    }


OVERFLOW = (
    b'{"error_code":"BAD_REQUEST","message":"{\\"error\\":\\"Input exceeds the model\'s maximum'
    b' context length. Reduce the length of the input messages.\\"}"}'
)


class TestRecognizableContextOverflow:
    def test_puts_copilots_words_before_the_gateways(self):
        rewritten = copilot.recognizable_context_overflow(OVERFLOW)

        assert rewritten == OVERFLOW.replace(b"Input exceeds", b"prompt is too long: Input exceeds")
        inner = json.loads(json.loads(rewritten)["message"])
        assert inner["error"].startswith("prompt is too long: Input exceeds")

    def test_the_runtime_wording_too(self):
        body = (
            b'{"message":"The input (1100000 tokens) is longer than the model\'s context length'
            b' (1048576 tokens)."}'
        )

        assert copilot.recognizable_context_overflow(body) == body.replace(
            b"The input", b"prompt is too long: The input"
        )

    @pytest.mark.parametrize(
        "body",
        [
            b'{"error":{"message":"prompt is too long: 210000 tokens > 200000 maximum"}}',
            b'{"error_code":"BAD_REQUEST","message":"max_tokens exceeds the limit"}',
            b"\xff\xfe",
        ],
    )
    def test_other_bodies_are_relayed_unchanged(self, body):
        assert copilot.recognizable_context_overflow(body) is None


class TestCopilotModelLimits:
    @pytest.mark.parametrize(
        ("model", "tokens"),
        [
            ("system.ai.claude-sonnet-5-5", (1_000_000, 128_000)),
            ("system.ai.claude-haiku-5-5", (1_000_000, 128_000)),
            ("system.ai.claude-opus-4-8", (1_000_000, 128_000)),
            ("system.ai.claude-opus-6", (1_000_000, 128_000)),
            ("system.ai.claude-sonnet-4-6", (1_000_000, 128_000)),
            ("system.ai.claude-haiku-4-5", (200_000, 32_000)),
            ("system.ai.claude-sonnet-4-5", (200_000, 32_000)),
            ("system.ai.claude-opus-4-5", (200_000, 32_000)),
            ("system.ai.claude-opus-4-1", (200_000, 32_000)),
            ("system.ai.claude-opus-4-0", (200_000, 32_000)),
        ],
    )
    def test_claude_token_limits_by_name(self, model, tokens):
        assert copilot.claude_token_limits(model) == tokens

    def test_gpt_has_no_limits_by_name(self):
        assert copilot.claude_token_limits(GPT) is None

    def test_claude_prompt_leaves_room_for_the_output(self):
        model = copilot.CopilotModel(SONNET, "anthropic")

        assert copilot.catalog_model_limits(model) == (872_000, 128_000)

    def test_listed_limits_win_over_the_name(self):
        model = copilot.CopilotModel(SONNET, "anthropic", (200_000, 64_000))

        assert copilot.catalog_model_limits(model) == (136_000, 64_000)

    def test_gpt_prompt_leaves_room_for_the_output(self):
        model = copilot.CopilotModel(GPT, "responses", (922_000, 128_000))

        assert copilot.catalog_model_limits(model) == (794_000, 128_000)

    def test_gpt_without_listed_limits_keeps_copilots_defaults(self):
        assert copilot.catalog_model_limits(copilot.CopilotModel(GPT, "responses")) is None

    @pytest.mark.parametrize(
        "model",
        ["system.ai.glm-5-3", "system.ai.kimi-k3-1-pro", "deepseek-v4-1-flash", "glm-9"],
    )
    def test_open_models_keep_the_prompt_well_inside_their_window(self, model):
        limits = copilot.catalog_model_limits(copilot.CopilotModel(model, "completions"))

        assert limits == (687_000, 32_000)

    def test_a_listed_output_that_fills_the_window_is_ignored(self):
        model = copilot.CopilotModel(SONNET, "anthropic", (64_000, 64_000))

        assert copilot.catalog_model_limits(model) is None


class TestRenderProvidersConfig:
    def test_readable_labels_preserve_model_and_wire_identity(self):
        models = catalog("main.team.provider.anthropic.claude-sonnet-5", GPT)

        entries = copilot.render_providers_config(models, PROXY, "secret")["models"]

        assert {entry["wireModel"]: entry["name"] for entry in entries} == {
            "main.team.provider.anthropic.claude-sonnet-5": "Claude Sonnet 5",
            GPT: "GPT 5.4",
        }
        assert [entry["id"] for entry in entries] == [
            "main.team.provider.anthropic.claude-sonnet-5",
            "gpt-5-4",
        ]
        assert entries[0]["modelId"] == "claude-sonnet-5"

    def test_direct_provider_retains_raw_region_distinctions(self):
        ids = ["us.anthropic.claude-sonnet-5", "eu.anthropic.claude-sonnet-5"]
        models = [copilot.CopilotModel(model_id, "anthropic") for model_id in ids]

        entries = copilot.render_providers_config(models, PROXY, "secret", provider_service=MPS)[
            "models"
        ]

        assert [entry["name"] for entry in entries] == ids
        assert [entry["wireModel"] for entry in entries] == ids

    def test_duplicate_labels_keep_distinct_exact_ids(self):
        ids = ["main.team_a.provider.openai.gpt-5.5", "main.team_b.provider.openai.gpt-5.5"]
        models = [copilot.CopilotModel(model_id, "responses") for model_id in ids]

        entries = copilot.render_providers_config(models, PROXY, "secret")["models"]

        assert [entry["name"] for entry in entries] == ids
        assert [entry["id"] for entry in entries] == ids
        assert [entry["wireModel"] for entry in entries] == ids

    def test_one_provider_per_wire_in_use_on_the_proxy(self):
        config = copilot.render_providers_config(catalog(SONNET, GPT), PROXY, "secret")

        assert config["providers"] == [
            {
                "name": "databricks",
                "type": "anthropic",
                "baseUrl": f"{PROXY}/ai-gateway/anthropic",
                "bearerToken": "secret",
            },
            {
                "name": "databricks-responses",
                "type": "openai",
                "wireApi": "responses",
                "baseUrl": f"{PROXY}/ai-gateway/mlflow/v1",
                "bearerToken": "secret",
            },
        ]

    def test_completions_provider(self):
        config = copilot.render_providers_config(catalog("system.ai.gpt-4-1"), PROXY, "secret")
        assert [(p["name"], p.get("wireApi")) for p in config["providers"]] == [
            ("databricks-completions", "completions")
        ]

    def test_models_carry_claude_settings_and_limits(self):
        config = copilot.render_providers_config(catalog(SONNET, GPT), PROXY, "secret")

        assert config["models"] == [
            {
                "id": "claude-sonnet-5-5",
                "provider": "databricks",
                "wireModel": SONNET,
                "name": "Claude Sonnet 5.5",
                "modelId": "claude-sonnet-5.5",
                "maxPromptTokens": 872_000,
                "maxOutputTokens": 128_000,
            },
            {
                "id": "gpt-5-4",
                "provider": "databricks-responses",
                "wireModel": GPT,
                "name": "GPT 5.4",
            },
        ]

    def test_open_models_get_limits_and_no_catalog_id(self):
        config = copilot.render_providers_config(catalog("system.ai.kimi-k3"), PROXY, "secret")

        assert config["models"] == [
            {
                "id": "kimi-k3",
                "provider": "databricks-completions",
                "wireModel": "system.ai.kimi-k3",
                "name": "Kimi K3",
                "maxPromptTokens": 687_000,
                "maxOutputTokens": 32_000,
            }
        ]

    def test_provider_service_routes_every_provider_by_header(self):
        claude, _ = provider_models(["claude-sonnet-4-6"], "anthropic")
        gpt, _ = provider_models(["gpt-5.5", "gpt-4o"], "openai")

        config = copilot.render_providers_config(
            claude + gpt, PROXY, "secret", provider_service=MPS
        )

        assert config["providers"] == [
            {
                "name": "databricks",
                "type": "anthropic",
                "baseUrl": f"{PROXY}/ai-gateway/anthropic",
                "bearerToken": "secret",
                "headers": {"Databricks-Model-Provider-Service": MPS},
            },
            {
                "name": "databricks-responses",
                "type": "openai",
                "wireApi": "responses",
                "baseUrl": f"{PROXY}/ai-gateway/openai/v1",
                "bearerToken": "secret",
                "headers": {"Databricks-Model-Provider-Service": MPS},
            },
            {
                "name": "databricks-completions",
                "type": "openai",
                "wireApi": "completions",
                "baseUrl": f"{PROXY}/ai-gateway/openai/v1",
                "bearerToken": "secret",
                "headers": {"Databricks-Model-Provider-Service": MPS},
            },
        ]

    def test_provider_service_claude_keeps_its_id_and_its_limits(self):
        claude, _ = provider_models(["claude-sonnet-4-6"], "anthropic")

        config = copilot.render_providers_config(claude, PROXY, "secret", provider_service=MPS)

        assert config["models"] == [
            {
                "id": "claude-sonnet-4-6",
                "provider": "databricks",
                "wireModel": "claude-sonnet-4-6",
                "name": "claude-sonnet-4-6",
                "modelId": "claude-sonnet-4.6",
                "maxPromptTokens": 872_000,
                "maxOutputTokens": 128_000,
            }
        ]

    def test_gpt_gets_its_listed_limits(self):
        model = copilot.CopilotModel(GPT, "responses", (922_000, 128_000))

        config = copilot.render_providers_config([model], PROXY, "secret")

        assert config["models"][0]["maxPromptTokens"] == 794_000
        assert config["models"][0]["maxOutputTokens"] == 128_000

    def test_ids_and_names_stay_full_where_the_short_ones_collide(self):
        opus = "system.ai.claude-opus-5-5"

        config = copilot.render_providers_config(
            catalog(SONNET, "claude-sonnet-5-5", opus), PROXY, "secret"
        )

        assert {m["wireModel"]: (m["id"], m["name"]) for m in config["models"]} == {
            SONNET: (SONNET, SONNET),
            "claude-sonnet-5-5": ("claude-sonnet-5-5", "claude-sonnet-5-5"),
            opus: ("claude-opus-5-5", "Claude Opus 5.5"),
        }
        assert len({f"{m['provider']}/{m['id']}" for m in config["models"]}) == 3


class TestBuildRuntimeEnv:
    def test_points_copilot_at_the_registry(self, tmp_path):
        env = copilot.build_runtime_env(tmp_path / "providers.json", catalog(GPT)[0])

        assert env["COPILOT_PROVIDERS_CONFIG"] == str(tmp_path / "providers.json")
        assert env["COPILOT_MODEL"] == GPT_REF
        assert env["COPILOT_OFFLINE"] == "true"
        assert env["PATH"] == os.environ["PATH"]


class TestMcpServerConfig:
    # ucode registers the `ucode mcp-proxy ...` bridge as a `local` (stdio) MCP
    # server; the proxy refreshes the token, so no URL/bearer header here.
    PROXY_ARGV = ["ucode", "mcp-proxy", "--url", f"{WS}/api/2.0/mcp/functions/system/ai"]

    def test_builds_local_server_entry_from_proxy_argv(self):
        entry = copilot.build_mcp_server_entry(self.PROXY_ARGV)

        assert entry == {
            "type": "local",
            "command": self.PROXY_ARGV[0],
            "args": self.PROXY_ARGV[1:],
            "tools": ["*"],
        }


class TestCopilotUserMcpConfig:
    ENTRY = {"type": "local", "command": "ug", "args": ["mcp-proxy"], "tools": ["*"]}

    def test_a_config_ug_cannot_parse_is_left_alone(self):
        path = copilot.copilot_mcp_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        jsonc = '{\n  // mine\n  "mcpServers": {"mine": {"x": 1}},\n}\n'
        path.write_text(jsonc, encoding="utf-8")
        copilot.LEGACY_MCP_CONFIG_PATH.write_text(json.dumps({"mcpServers": {"old": self.ENTRY}}))

        with pytest.raises(RuntimeError, match="Remove the comments"):
            copilot.write_user_mcp_servers({"svc": self.ENTRY}, set())

        assert path.read_text(encoding="utf-8") == jsonc
        assert copilot.LEGACY_MCP_CONFIG_PATH.exists()

    def test_empty_legacy_side_file_is_removed_without_a_write(self):
        copilot.LEGACY_MCP_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        copilot.LEGACY_MCP_CONFIG_PATH.write_text("{}")

        copilot.migrate_legacy_mcp_config()

        assert not copilot.LEGACY_MCP_CONFIG_PATH.exists()
        assert not copilot.copilot_mcp_config_path().exists()

    def test_moves_legacy_side_file_servers_into_the_user_config(self):
        path = copilot.copilot_mcp_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mcpServers": {"mine": {"x": 1}}, "other": True}))
        copilot.LEGACY_MCP_CONFIG_PATH.write_text(
            json.dumps({"mcpServers": {"svc": self.ENTRY, "gone": self.ENTRY}})
        )
        copilot.LEGACY_MCP_BACKUP_PATH.write_text("{}")

        removed = copilot.write_user_mcp_servers({}, {"gone"})

        assert removed == {"gone"}
        written = json.loads(path.read_text())
        assert written["other"] is True
        assert written["mcpServers"] == {"mine": {"x": 1}, "svc": self.ENTRY}
        assert not copilot.LEGACY_MCP_CONFIG_PATH.exists()
        assert not copilot.LEGACY_MCP_BACKUP_PATH.exists()

    def test_migration_is_a_no_op_without_a_legacy_side_file(self):
        copilot.migrate_legacy_mcp_config()

        assert not copilot.copilot_mcp_config_path().exists()


STATE = {"workspace": WS, "copilot_catalog": {"models": [SONNET, GPT]}}


class TestManagedKeys:
    def test_only_the_model_and_offline_mode(self):
        assert copilot.MANAGED_KEYS == ["COPILOT_MODEL", "COPILOT_OFFLINE"]


class TestValidateCmd:
    def test_starts_with_binary(self):
        cmd = copilot.validate_cmd("copilot")
        assert cmd[0] == "copilot"

    def test_has_prompt_flag(self):
        cmd = copilot.validate_cmd("copilot")
        assert "--prompt" in cmd

    def test_lets_mcp_server_instructions_reach_the_model(self):
        cmd = copilot.validate_cmd("copilot")

        assert cmd[:2] == ["copilot", "--allow-all-mcp-server-instructions"]
        assert "--additional-mcp-config" not in cmd


SESSION = "0b6f3a52-2c5e-4d1e-9a51-1f2b8e4c7d90"


class TestSessionArgs:
    def test_a_new_session_gets_a_new_id_that_copilot_uses_too(self):
        args, session_id = copilot.session_args(["-p", "hi"])

        assert args == ["--session-id", session_id, "-p", "hi"]
        assert str(uuid.UUID(session_id)) == session_id

    @pytest.mark.parametrize(
        "args",
        [
            ["--session-id", SESSION],
            [f"--session-id={SESSION}"],
            ["--resume", SESSION.upper()],
            ["-r", SESSION, "-p", "hi"],
            [f"--resume={SESSION}"],
        ],
    )
    def test_a_session_named_by_uuid_keeps_its_id(self, args):
        assert copilot.session_args(args) == (args, SESSION)

    @pytest.mark.parametrize(
        "args",
        [["--continue"], ["--resume"], ["-r", "-p", "hi"], ["--resume=my-session"], ["sessions"]],
    )
    def test_a_session_picked_otherwise_gets_an_id_of_this_launch(self, args):
        new_args, session_id = copilot.session_args(args)

        assert new_args == args
        assert str(uuid.UUID(session_id)) == session_id
        assert copilot.session_args(args)[1] != session_id


class TestSubagentHeaders:
    SUBAGENT = {"x-interaction-type": "conversation-subagent"}

    def setup_method(self):
        self.adder = copilot.subagent_headers(SESSION)

    def _id(self, body, headers=SUBAGENT):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.adder(headers, raw).get("thread-id")

    def test_each_subagent_keeps_one_id_over_its_turns(self):
        first = {
            "messages": [{"role": "user", "content": [{"type": "text", "text": "find tests"}]}]
        }
        later = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "find tests",
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                },
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t"}]},
            ]
        }
        other = {"messages": [{"role": "user", "content": "read the docs"}]}

        assert self._id(first) == self._id(later)
        assert self._id(first).startswith(f"{SESSION}-")
        assert self._id(other) != self._id(first)

    def test_reads_the_first_user_message_of_each_api(self):
        prompt = "find tests"
        anthropic = {"system": "s", "messages": [{"role": "user", "content": prompt}]}
        completions = {
            "messages": [
                {"role": "system", "content": "the same for every subagent"},
                {"role": "user", "content": [{"type": "text", "text": prompt}]},
            ]
        }
        responses = {
            "instructions": "s",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": prompt}],
                }
            ],
        }

        assert self._id(anthropic) == self._id(completions) == self._id(responses)
        assert self._id({"input": prompt}) == self._id(anthropic)

    @pytest.mark.parametrize(
        ("headers", "body"),
        [
            (
                {"x-interaction-type": "conversation-user"},
                {"messages": [{"role": "user", "content": "hi"}]},
            ),
            ({}, {"messages": [{"role": "user", "content": "hi"}]}),
            (SUBAGENT, b"not json"),
            (SUBAGENT, {"messages": [{"role": "assistant", "content": "hi"}]}),
            (SUBAGENT, ["not", "an", "object"]),
        ],
    )
    def test_no_id_for_the_main_agent_or_a_body_it_cannot_read(self, headers, body):
        assert self._id(body, headers) is None

    def test_a_lone_surrogate_still_gets_an_id(self):
        body = b'{"messages": [{"role": "user", "content": "cut \\ud83d"}]}'

        assert self._id(body).startswith(f"{SESSION}-")

    def test_the_id_is_keyed_for_the_launch(self):
        body = json.dumps({"messages": [{"role": "user", "content": "find tests"}]}).encode()
        one, other = copilot.subagent_headers(SESSION), copilot.subagent_headers(SESSION)

        assert one(self.SUBAGENT, body) == one(self.SUBAGENT, body)
        assert one(self.SUBAGENT, body) != other(self.SUBAGENT, body)

    def test_without_a_launch_session_the_id_is_under_the_requests_own_session(self):
        adder = copilot.subagent_headers()
        body = json.dumps({"messages": [{"role": "user", "content": "find tests"}]}).encode()
        other_session = str(uuid.uuid4())

        mine = adder({**self.SUBAGENT, "x-client-session-id": SESSION}, body)["thread-id"]
        theirs = adder({**self.SUBAGENT, "x-client-session-id": other_session}, body)["thread-id"]

        assert mine.startswith(f"{SESSION}-")
        assert theirs.startswith(f"{other_session}-")
        assert adder(self.SUBAGENT, body) == {}


class TestWithSessionId:
    def test_adds_the_session_id_unless_an_admin_header_sets_it(self):
        assert copilot.with_session_id({"User-Agent": "u"}, SESSION) == {
            "session-id": SESSION,
            "User-Agent": "u",
        }
        assert copilot.with_session_id({"Session-Id": "admin"}, SESSION) == {"Session-Id": "admin"}


VSCODE_RUNTIME_UA = "copilot/1.0.111-0 (linux unknown) term/unknown client/vscode"


class TestSeatRuntimeHeaders:
    @pytest.fixture(autouse=True)
    def _ug_version(self, monkeypatch):
        monkeypatch.setattr(copilot, "ug_version", lambda: "0.9.0")

    @pytest.mark.parametrize(
        ("runtime", "expected"),
        [
            (VSCODE_RUNTIME_UA, "copilot/1.0.111-0 term/unknown client/vscode"),
            ("copilot/1.0.112", "copilot/1.0.112"),
            (None, "copilot/unknown"),
            ("", "copilot/unknown"),
            ("node (linux)", "copilot/unknown"),
            ("other/1 client/vscode", "copilot/unknown other/1 client/vscode"),
        ],
    )
    def test_user_agent_is_ugs_around_the_runtimes_products(self, runtime, expected):
        assert copilot.seat_runtime_user_agent(runtime) == (
            f"ucode/0.9.0 {expected} {client_platform()}"
        )

    def test_each_call_gets_its_own_chats_session_id(self):
        adder = copilot.seat_runtime_headers()
        other_chat = str(uuid.uuid4())

        one = adder({"User-Agent": VSCODE_RUNTIME_UA, "x-client-session-id": SESSION}, b"{}")
        other = adder({"User-Agent": VSCODE_RUNTIME_UA, "x-client-session-id": other_chat}, b"{}")

        assert one == {
            "User-Agent": f"ucode/0.9.0 copilot/1.0.111-0 term/unknown client/vscode "
            f"{client_platform()}",
            "session-id": SESSION,
        }
        assert other["session-id"] == other_chat

    @pytest.mark.parametrize("value", [None, "", "not-a-uuid"])
    def test_a_call_without_a_session_gets_no_session_id(self, value):
        headers = {"User-Agent": VSCODE_RUNTIME_UA}
        if value is not None:
            headers["x-client-session-id"] = value

        added = copilot.seat_runtime_headers()(headers, b"{}")

        assert "session-id" not in added
        assert added["User-Agent"].startswith("ucode/0.9.0 copilot/1.0.111-0 ")

    def test_a_subagent_call_gets_an_id_under_its_chat(self):
        body = json.dumps({"messages": [{"role": "user", "content": "find tests"}]}).encode()
        headers = {
            "User-Agent": VSCODE_RUNTIME_UA,
            "x-client-session-id": SESSION,
            "x-interaction-type": "conversation-subagent",
        }

        added = copilot.seat_runtime_headers()(headers, body)

        assert added["session-id"] == SESSION
        assert added["thread-id"].startswith(f"{SESSION}-")


SEAT_MPS = "main.ai.copilot_seats"
SEAT_SERVICE = {"provider_type": "github_copilot", "targets": ["gpt-5.5"], "relayed": True}


class TestSeatRelay:
    def test_keep_inherited_otel_is_exclusive_with_tracing(self):
        with pytest.raises(ValueError):
            copilot.seat_relay_env("u", mcp_host=None, tracing=True, keep_inherited_otel=True)

    def test_relay_serves_copilots_otel_path(self):
        from ucode import copilot_relay

        assert copilot_relay.OTEL_PATH == copilot.OTEL_PATH

    @pytest.mark.skipif(
        sys.platform != "win32", reason="only Windows leaves a terminated process's children up"
    )
    def test_windows_runtime_stops_when_the_wrapper_is_terminated(self, tmp_path):
        watching, stopped = tmp_path / "watching", tmp_path / "stopped"
        ug = textwrap.dedent(
            f"""
            import subprocess, sys
            from ucode.agents import copilot
            runtime = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            copilot._stop_with_wrapper(runtime)
            open({str(watching)!r}, "w").close()
            runtime.wait()
            open({str(stopped)!r}, "w").close()
            """
        )
        # The `ug.exe` launcher between the wrapper and ug's Python, which outlives the wrapper.
        launcher = (
            f"import subprocess, sys; sys.exit(subprocess.call([sys.executable, '-c', {ug!r}]))"
        )
        wrapper = textwrap.dedent(
            f"""
            import os, subprocess, sys, time
            env = {{**os.environ, {copilot.RUNTIME_WRAPPER_PID_ENV!r}: str(os.getpid())}}
            subprocess.Popen([sys.executable, "-c", {launcher!r}], env=env)
            time.sleep(120)
            """
        )
        process = subprocess.Popen([sys.executable, "-c", wrapper])
        deadline = time.monotonic() + 60
        while not watching.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        assert watching.exists()

        # How VS Code stops the runtime: it terminates the process it started.
        process.kill()
        process.wait()

        deadline = time.monotonic() + 30
        while not stopped.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        assert stopped.exists()


class TestExternalClaudeModel:
    @pytest.mark.parametrize(
        ("target", "expected"),
        [
            ("claude-haiku-5-5", "claude-haiku-5-5"),
            ("claude-sonnet-4-5-20250929", "claude-sonnet-4-5"),
            ("claude-sonnet-4-5@20250929", "claude-sonnet-4-5"),
            ("us.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4-5"),
            ("eu.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4-5"),
            ("global.anthropic.claude-opus-4-8", "claude-opus-4-8"),
            ("anthropic.claude-opus-4-8", "claude-opus-4-8"),
            ("databricks-claude-haiku-4-5", "claude-haiku-4-5"),
            ("system.ai.claude-haiku-4-5", "claude-haiku-4-5"),
            ("anthropic-aigw-1234abcd-claude-haiku-5-5", "claude-haiku-5-5"),
            ("System.AI.Claude-Opus-5-5", "claude-opus-5-5"),
        ],
    )
    def test_returns_the_claude_model_a_target_names(self, target, expected):
        assert copilot.external_claude_model(target) == expected

    @pytest.mark.parametrize(
        "target",
        [
            "main.models.my-endpoint",
            "main.models.claude-sonnet-5-desktop",
            "claude-deployment",
            "claude-sonnet",
            "claude-sonnet-4-5@default",
            "gpt-5.5",
        ],
    )
    def test_targets_that_do_not_name_a_claude_model_behave_as_themselves(self, target):
        assert copilot.external_claude_model(target) is None
