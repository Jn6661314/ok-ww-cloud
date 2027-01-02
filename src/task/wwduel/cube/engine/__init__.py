"""Core pure-logic engine for OK-WW Cube Duel (FateDice)."""
from .models import (
    ActionType,
    BadgeDef,
    BattleDecision,
    BattlePhase,
    BattleState,
    ComboChoice,
    CoreBadgeArchetype,
    CoreBadgeDef,
    DiceDef,
    LoadoutPlan,
    RolledDie,
    WeatherModifiers,
)
from .weather_parser import parse_weather
from .rules_loader import RulesRepository
from .scoring import ScoringEngine
from .battle_solver import BattleSolver

__all__ = [
    "ActionType",
    "BadgeDef",
    "BattleDecision",
    "BattlePhase",
    "BattleState",
    "ComboChoice",
    "CoreBadgeArchetype",
    "CoreBadgeDef",
    "DiceDef",
    "LoadoutPlan",
    "RolledDie",
    "RulesRepository",
    "ScoringEngine",
    "BattleSolver",
]
