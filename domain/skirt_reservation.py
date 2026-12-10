"""Compatibility alias for skirt reservation (留裙单) handling."""
from domain.skirt import *  # noqa: F401,F403
from domain.skirt import reserve_skirt, inspect_order, list_orders, collect_skirt

reserve = reserve_skirt
allocate = reserve_skirt
create_order = reserve_skirt
get_order = inspect_order
list_reservations = list_orders
collect = collect_skirt
