"""Compatibility alias for measurement-order (量衣单) handling."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import reserve_skirt, match_skirt, inspect_order, list_orders

create_order = reserve_skirt
open_order = reserve_skirt
reserve = reserve_skirt
find = match_skirt
get_order = inspect_order
list_all = list_orders
