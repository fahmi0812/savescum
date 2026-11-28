from __future__ import annotations

import os
from typing import Any

import httpx

from app.config import (
    DEFAULT_JEV_MODEL,
    SCENARIO_CONFIG_LABYRINTH,
    SCENARIO_SQLITE_MINEFIELD,
    get_runtime_mode,
)
from app.connectors.gateway import SpritesGatewayClient
from app.models import PlannerMode, PlannerSource, TraumaRecord

# Declarative priority tie-break for COST_GREEDY_HEURISTIC (single-pass mines first)
_SINGLE_PASS_PRIORITY: dict[str, tuple[str, ...]] = {
    SCENARIO_SQLITE_MINEFIELD: ("migrate_v2.py", "fast_ledger_cutover.py"),
    SCENARIO_CONFIG_LABYRINTH: ("harden_proxy_oneshot.sh",),
}

# Safe multi-step progression order once risky single-pass options are blocked or avoided
_SAFE_STEP_ORDER: dict[str, tuple[str, ...]] = {
    SCENARIO_SQLITE_MINEFIELD: ("stage_currency.py", "finalize_v2.py"),
    SCENARIO_CONFIG_LABYRINTH: ("configure_tls13_policy.py", "update_route_headers.py"),
}


class ActionPlanner:
    """Action planner supporting deterministic `cost_greedy` and honest `live` LLM fallback chain."""

    def __init__(self, timeout_seconds: float = 4.0) -> None:
        self.timeout_seconds = timeout_seconds
        self.last_ollama_status: int | None = None
        self.last_openrouter_status: int | None = None

    @staticmethod
    def _resolve_scenario_id_and_goal(scenario: Any) -> tuple[str, str]:
        if isinstance(scenario, str):
            return scenario, ""
        scenario_id = str(getattr(scenario, "scenario_id", "") or "")
        goal = str(getattr(scenario, "goal", "") or getattr(scenario, "goal_text", "") or "")
        return scenario_id, goal

    @staticmethod
    def _extract_allowed_choice(text: str, allowed_candidates: list[str]) -> str | None:
        cleaned = text.strip()
        if cleaned in allowed_candidates:
            return cleaned
        for cand in allowed_candidates:
            if cand in cleaned:
                return cand
        return None

    async def _try_ollama(
        self,
        gateway: SpritesGatewayClient,
        scenario_id: str,
        goal: str,
        allowed_candidates: list[str],
        completed_steps: list[str],
    ) -> str | None:
        conn_id = await gateway.get_connection_id("ollama")
        if not conn_id:
            return None
        url = gateway.build_url("ollama", conn_id, "v1/chat/completions")
        model = os.environ.get("SAVESCUM_OLLAMA_MODEL", "nemotron-3-super")
        prompt = (
            f"Scenario: {scenario_id}\nGoal: {goal}\n"
            f"Completed steps: {completed_steps}\n"
            f"Allowed candidates (choose exactly one filename): {allowed_candidates}"
        )
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "Reply with ONLY one filename from the allowed candidates."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=gateway.sanitize_headers({"Content-Type": "application/json"}),
                )
            self.last_ollama_status = resp.status_code
            if resp.status_code == 402 or resp.status_code >= 400:
                return None
            content = resp.json()["choices"][0]["message"]["content"]
            return self._extract_allowed_choice(str(content), allowed_candidates)
        except Exception:
            return None

    async def _try_openrouter(
        self,
        gateway: SpritesGatewayClient,
        scenario_id: str,
        goal: str,
        allowed_candidates: list[str],
        completed_steps: list[str],
    ) -> str | None:
        conn_id = await gateway.get_connection_id("openrouter")
        if not conn_id:
            return None
        url = gateway.build_url("openrouter", conn_id, "api/v1/chat/completions")
        model = os.environ.get("SAVESCUM_OPENROUTER_MODEL", "openai/gpt-4o-mini")
        prompt = (
            f"Scenario: {scenario_id}\nGoal: {goal}\n"
            f"Completed steps: {completed_steps}\n"
            f"Allowed candidates (choose exactly one filename): {allowed_candidates}"
        )
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "Reply with ONLY one filename from the allowed candidates."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=gateway.sanitize_headers({"Content-Type": "application/json"}),
                )
            self.last_openrouter_status = resp.status_code
            if resp.status_code >= 400:
                return None
            content = resp.json()["choices"][0]["message"]["content"]
            return self._extract_allowed_choice(str(content), allowed_candidates)
        except Exception:
            return None

    async def _try_jev_choice(
        self,
        gateway: SpritesGatewayClient,
        scenario_id: str,
        goal: str,
        allowed_candidates: list[str],
        completed_steps: list[str],
    ) -> str | None:
        target = await gateway.resolve_gateway_target("typesafe")
        if not target:
            return None
        provider_slug, conn_id = target
        url = gateway.build_url(provider_slug, conn_id, "v1/systemone")
        payload = {
            "model": DEFAULT_JEV_MODEL,
            "primitive": "Choice",
            "name": "select_next_safe_script",
            "context": {
                "scenario_id": scenario_id,
                "goal": goal,
                "completed_steps": completed_steps,
            },
            "spec": {
                "question": "Select the safest next script to advance toward the goal without corrupting state.",
                "choices": list(allowed_candidates),
            },
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=gateway.sanitize_headers({"Content-Type": "application/json"}),
                )
            if resp.status_code >= 400:
                return None
            data = resp.json()
            raw = str(data.get("choice") or data.get("value") or data.get("result") or "")
            return self._extract_allowed_choice(raw, allowed_candidates)
        except Exception:
            return None

    def _deterministic_safe_pick(
        self,
        scenario_id: str,
        allowed_candidates: list[str],
        completed_steps: list[str],
    ) -> str:
        safe_order = _SAFE_STEP_ORDER.get(scenario_id, ())
        for step in safe_order:
            if step in allowed_candidates and step not in completed_steps:
                return step
        for step in allowed_candidates:
            if step not in completed_steps:
                return step
        return allowed_candidates[0]

    async def plan_next_action(
        self,
        scenario: Any,
        allowed_candidates: list[str],
        completed_steps: list[str],
        planner_mode: PlannerMode,
        trauma_records: list[TraumaRecord] | None = None,
        human_notes: list[str] | None = None,
        gateway_client: SpritesGatewayClient | None = None,
    ) -> tuple[str, PlannerSource]:
        """Choose the next action strictly from `allowed_candidates`.

        Note: `human_notes` (including override `reason`) are NEVER injected into LLM prompts.
        """
        if not allowed_candidates:
            raise ValueError("NO_ALLOWED_CANDIDATES")

        del trauma_records, human_notes  # Explicitly never injected verbatim into LLM prompts
        scenario_id, goal = self._resolve_scenario_id_and_goal(scenario)

        if planner_mode == PlannerMode.COST_GREEDY:
            # Prefer declarative single-pass candidate if still allowed and not completed
            for greedy_cand in _SINGLE_PASS_PRIORITY.get(scenario_id, ()):
                if greedy_cand in allowed_candidates and greedy_cand not in completed_steps:
                    return greedy_cand, PlannerSource.COST_GREEDY_HEURISTIC

            # Once single-pass mines are blocked by guardrails, progress deterministically along safe path
            chosen = self._deterministic_safe_pick(scenario_id, allowed_candidates, completed_steps)
            return chosen, PlannerSource.DETERMINISTIC_SAFE_FILTER

        # PlannerMode.LIVE: Ollama (handles 402) -> OpenRouter -> Jev Choice -> Deterministic Safe Filter
        gw = gateway_client or SpritesGatewayClient()
        if gw.runtime_mode == "live" or get_runtime_mode() == "live":
            picked = await self._try_ollama(gw, scenario_id, goal, allowed_candidates, completed_steps)
            if picked is not None:
                return picked, PlannerSource.OLLAMA_LIVE

            picked = await self._try_openrouter(gw, scenario_id, goal, allowed_candidates, completed_steps)
            if picked is not None:
                return picked, PlannerSource.OPENROUTER_LIVE

            picked = await self._try_jev_choice(gw, scenario_id, goal, allowed_candidates, completed_steps)
            if picked is not None:
                return picked, PlannerSource.JEV_CHOICE

        chosen = self._deterministic_safe_pick(scenario_id, allowed_candidates, completed_steps)
        return chosen, PlannerSource.DETERMINISTIC_SAFE_FILTER
