"""Compatibility alias for the fitting-room handoff (试装间/领取) workflow."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import reserve_skirt, collect_skirt, inspect_order

reserve = reserve_skirt
collect = collect_skirt
handover = collect_skirt
inspect = inspect_order
