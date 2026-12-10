"""Compatibility alias for finding and reserving a substitute skirt (替裙)."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import reserve_skirt, match_skirt, find_substitute_skirt

find = match_skirt
find_replacements = find_substitute_skirt
reserve = reserve_skirt
allocate = reserve_skirt
