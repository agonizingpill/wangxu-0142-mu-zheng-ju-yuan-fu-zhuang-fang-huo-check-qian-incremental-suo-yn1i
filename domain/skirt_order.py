"""Compatibility alias for :mod:`domain.skirt` (singular order module name)."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import reserve_skirt, match_skirt, inspect_order

allocate = reserve_skirt
open_order = reserve_skirt
reserve = reserve_skirt
find = match_skirt
inspect = inspect_order
get_order = inspect_order
