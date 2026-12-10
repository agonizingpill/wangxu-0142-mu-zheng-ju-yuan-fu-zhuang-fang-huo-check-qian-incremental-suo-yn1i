"""Compatibility alias for the skirt allocation implementation."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import reserve_skirt, match_skirt

allocate = reserve_skirt
reserve = reserve_skirt
match = match_skirt
find = match_skirt
