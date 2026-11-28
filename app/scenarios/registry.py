from __future__ import annotations

import time

from app.config import (
    SCENARIO_CONFIG_LABYRINTH,
    SCENARIO_SQLITE_MINEFIELD,
    RuntimePaths,
)
from app.scenarios.base import ScenarioDefinition
from app.scenarios.config_labyrinth import ConfigLockoutLabyrinthScenario
from app.scenarios.sqlite_minefield import SqliteMigrationMinefieldScenario

_SCENARIOS: dict[str, ScenarioDefinition] = {
    SCENARIO_SQLITE_MINEFIELD: SqliteMigrationMinefieldScenario(),
    SCENARIO_CONFIG_LABYRINTH: ConfigLockoutLabyrinthScenario(),
}


def get_scenario(scenario_id: str) -> ScenarioDefinition:
    if scenario_id not in _SCENARIOS:
        raise KeyError(f"Unknown scenario_id: {scenario_id}")
    return _SCENARIOS[scenario_id]


def list_scenarios() -> list[ScenarioDefinition]:
    return list(_SCENARIOS.values())


def ensure_all_golden_seeded(paths: RuntimePaths) -> None:
    paths.golden_dir.mkdir(parents=True, exist_ok=True)
    for scenario in _SCENARIOS.values():
        golden = scenario.golden_path(paths)
        if not golden.exists():
            scenario.seed_golden(paths)


def reset_workspace(
    paths: RuntimePaths, scenario_id: str = "ALL"
) -> tuple[list[str], int]:
    start = time.perf_counter()
    ensure_all_golden_seeded(paths)

    if scenario_id == "ALL":
        targets = list(_SCENARIOS.values())
    else:
        targets = [get_scenario(scenario_id)]

    restored: list[str] = []
    for scenario in targets:
        scenario.reset_workspace_from_golden(paths)
        restored.append(scenario.scenario_id)

    elapsed_ms = max(1, int((time.perf_counter() - start) * 1000))
    return restored, elapsed_ms
