# backend/app/modules/game_systems/schemas/rules/rule_engine_removal.py

"""Контракты плана и будущего подтверждённого выполнения операции."""

from pydantic import Field
from backend.app.modules.game_systems.schemas.rules.rule_engine_lifecycle import RuleEngineRemovalPreview


class RuleEngineRemovalPlan(RuleEngineRemovalPreview):
	snapshot_token: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
