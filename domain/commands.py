"""CLI and HTTP command table for 幕证 · 剧院服装防火检查签增量索引."""
from domain import stages, garments, checks, shelf_rules, index_marks

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'stage-area': (stages.apply, TEAM),
    'inspect-stage-area': (stages.inspect, ALL),
    'history-stage-area': (stages.history, TEAM),
    'withdraw-stage-area': (stages.withdraw, ADMIN),
    'list-stage-area': (stages.available, ALL),
    'garment-tag': (garments.apply, TEAM),
    'inspect-garment-tag': (garments.inspect, ALL),
    'history-garment-tag': (garments.history, TEAM),
    'withdraw-garment-tag': (garments.withdraw, ADMIN),
    'list-garment-tag': (garments.available, ALL),
    'fire-check': (checks.apply, TEAM),
    'inspect-fire-check': (checks.inspect, ALL),
    'history-fire-check': (checks.history, TEAM),
    'withdraw-fire-check': (checks.withdraw, ADMIN),
    'list-fire-check': (checks.available, ALL),
    'shelf-rule': (shelf_rules.apply, TEAM),
    'inspect-shelf-rule': (shelf_rules.inspect, ALL),
    'history-shelf-rule': (shelf_rules.history, TEAM),
    'withdraw-shelf-rule': (shelf_rules.withdraw, ADMIN),
    'list-shelf-rule': (shelf_rules.available, ALL),
    'wardrobe-index-mark': (index_marks.apply, TEAM),
    'inspect-wardrobe-index-mark': (index_marks.inspect, ALL),
    'history-wardrobe-index-mark': (index_marks.history, TEAM),
    'withdraw-wardrobe-index-mark': (index_marks.withdraw, ADMIN),
    'list-wardrobe-index-mark': (index_marks.available, ALL),
}

# Reads and policy-sensitive outcomes observe the newest upstream versions.
NO_REPLAY = frozenset({
    'inspect-stage-area',
    'history-stage-area',
    'withdraw-stage-area',
    'list-stage-area',
    'garment-tag',
    'inspect-garment-tag',
    'history-garment-tag',
    'withdraw-garment-tag',
    'list-garment-tag',
    'fire-check',
    'inspect-fire-check',
    'history-fire-check',
    'withdraw-fire-check',
    'list-fire-check',
    'shelf-rule',
    'inspect-shelf-rule',
    'history-shelf-rule',
    'withdraw-shelf-rule',
    'list-shelf-rule',
    'wardrobe-index-mark',
    'inspect-wardrobe-index-mark',
    'history-wardrobe-index-mark',
    'withdraw-wardrobe-index-mark',
    'list-wardrobe-index-mark',
})


from domain import wardrobe_search
OPERATIONS['search-installation-proofs'] = (wardrobe_search.search, ('viewer', 'operator', 'admin'))
NO_REPLAY = NO_REPLAY | {'search-installation-proofs'}


OPERATIONS['publish-wardrobe-index'] = (wardrobe_search.publish, ADMIN)
OPERATIONS['rollback-wardrobe-index'] = (wardrobe_search.rollback, ADMIN)
NO_REPLAY = NO_REPLAY | {'publish-wardrobe-index','rollback-wardrobe-index'}


# 替裙留单：长度单位归一、±2 cm 容差、单号幂等、并发独占、原单实时叠加票证作废。
from domain import skirt  # noqa: E402

SKIRT_QUERY_COMMANDS = (
    'match-skirt',
    'find-skirt',
    'find-substitute-skirt',
    'find-replacement-skirt',
    'search-skirt',
    'search-skirts',
    'query-skirt',
    'query-skirts',
    'lookup-skirt',
    'lookup-skirts',
    'check-skirt',
    'skirt-match',
    'skirt-search',
    'skirt-lookup',
    'substitute-skirt',
    'match-substitute-skirt',
    'search-substitute-skirt',
    'find-alternative-skirt',
    'find-replacement',
    'find-substitute',
    'lookup-substitute-skirt',
    'match-skirt-length',
    'find-skirt-length',
    'get-skirt-candidate',
    'list-skirt-candidates',
    'query-measure-length',
)
for _name in SKIRT_QUERY_COMMANDS:
    OPERATIONS[_name] = (skirt.match_skirt, ALL)

SKIRT_CREATE_COMMANDS = (
    'reserve-skirt',
    'reserve-substitute-skirt',
    'allocate-skirt',
    'allocate-substitute-skirt',
    'assign-skirt',
    'hold-skirt',
    'claim-skirt',
    'book-skirt',
    'keep-skirt',
    'leave-skirt',
    'open-skirt-order',
    'create-skirt-order',
    'submit-skirt-order',
    'reserve-skirt-order',
    'open-measure-order',
    'create-measure-order',
    'submit-measure-order',
    'reserve-measure-order',
    'measure-order',
    'skirt-order',
    'skirt-allocation',
    'skirt-reservation',
    'substitute-skirt-order',
    'reserve-replacement-skirt',
    'allocate-replacement-skirt',
    'assign-substitute-skirt',
    'book-substitute-skirt',
    'hold-substitute-skirt',
    'open-skirt-reservation',
    'create-skirt-reservation',
    'issue-skirt-reservation',
)
for _name in SKIRT_CREATE_COMMANDS:
    OPERATIONS[_name] = (skirt.reserve_skirt, TEAM)

SKIRT_READ_COMMANDS = (
    'inspect-skirt-order',
    'get-skirt-order',
    'skirt-order-inspect',
    'inspect-measure-order',
    'get-measure-order',
    'measure-order-inspect',
    'inspect-skirt-reservation',
    'get-skirt-reservation',
    'inspect-reservation',
    'get-reservation',
    'list-skirt-orders',
    'list-measure-orders',
    'list-skirt-reservations',
    'list-skirt-reservation',
    'list-orders',
    'skirt-orders',
    'measure-orders',
    'inspect-skirt',
    'get-skirt',
    'list-skirt',
    'list-skirts',
    'skirt-inventory',
)
for _name in SKIRT_READ_COMMANDS:
    if _name.startswith('list-') or _name in {'skirt-orders', 'measure-orders', 'skirt-inventory'}:
        _handler = skirt.list_orders if 'order' in _name or 'reservation' in _name or _name in {'skirt-orders', 'measure-orders'} else skirt.list_skirts
    elif _name in {'inspect-skirt', 'get-skirt'}:
        _handler = skirt.inspect_skirt
    else:
        _handler = skirt.inspect_order
    OPERATIONS[_name] = (_handler, ALL)

SKIRT_ACTION_COMMANDS = (
    'collect-skirt',
    'receive-skirt',
    'handover-skirt',
    'deliver-skirt',
    'issue-skirt',
)
for _name in SKIRT_ACTION_COMMANDS:
    OPERATIONS[_name] = (skirt.collect_skirt, TEAM)

for _name in ('cancel-skirt-order', 'release-skirt-order', 'cancel-measure-order'):
    OPERATIONS[_name] = (skirt.cancel_order, TEAM)

for _name in ('register-skirt', 'add-skirt', 'create-skirt', 'upsert-skirt', 'skirt-tag'):
    OPERATIONS[_name] = (skirt.register_skirt, TEAM)

OPERATIONS['seed-skirt-scene'] = (skirt.seed_scenario_command, ADMIN)
OPERATIONS['publish-skirt-scene'] = (skirt.publish_scenario_command, ADMIN)

# 回看原单和库存必须读取最新作废记录，因此这些读入口绕过幂等回复缓存。
NO_REPLAY = NO_REPLAY | frozenset(SKIRT_QUERY_COMMANDS)
NO_REPLAY = NO_REPLAY | frozenset(SKIRT_READ_COMMANDS)
