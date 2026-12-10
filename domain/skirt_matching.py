"""Compatibility alias for skirt length matching and unit normalization."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import (
    match_skirt, find_candidates, parse_length_mm, parse_length_cm, select_skirt,
)

match = match_skirt
find = match_skirt
normalize_length = parse_length_mm
parse_length = parse_length_mm
choose = select_skirt
