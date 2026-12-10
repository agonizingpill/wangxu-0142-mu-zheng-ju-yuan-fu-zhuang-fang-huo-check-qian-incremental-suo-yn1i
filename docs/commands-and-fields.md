# 请求字段和参照关系

- `stage-area` 读取 hall, rig_height, audience，关联 无外部记录。示例请求 `{"ref": "flybridge", "hall": "河岸黑匣", "rig_height": 8, "audience": true}`。
- `garment-tag` 读取 tag, weave, slot, solvent_sensitive，关联 stages。示例请求 `{"ref": "g-blue", "tag": "BLUE-4", "weave": "棉麻", "slot": "左前", "solvent_sensitive": true, "stages": "flybridge"}`。
- `fire-check` 读取 inspection, terms, issued_on, valid_until, pass_mark，关联 garments。示例请求 `{"ref": "proof-blue", "inspection": "2026-4-A", "terms": "棉麻 外套 干式", "issued_on": "2026-12-09", "valid_until": "2027-01-09", "pass_mark": true, "garments": "g-blue"}`。
- `shelf-rule` 读取 classification, storage_limit, compartment，关联 checks, stages。示例请求 `{"ref": "rule-7", "classification": "front", "storage_limit": 30, "compartment": "东柜", "checks": "proof-blue", "stages": "flybridge"}`。
- `wardrobe-index-mark` 读取 review_date, marker, approved，关联 shelf_rules。示例请求 `{"ref": "ready-7", "review_date": "2026-12-10", "marker": "二号装台席", "approved": true, "shelf_rules": "rule-7"}`。

## 替裙留单

- `match-skirt` / `find-substitute-skirt` 读取 `length`（也接受 `length_cm`、`length_mm`、`unit`）、`on`、`stage`、可选 `tolerance_cm`、`prefer`。`100cm` 与 `1000mm` 归一为 1000 mm；默认容差 2 cm，返回 `selected`、`candidates`、`ticket_ref` 和 `ticket_number`。
- `reserve-skirt` / `allocate-skirt` / `open-measure-order` 额外要求 `order_no`（亦接受 `measure_no`、`measurement_no`、`量衣单号`），可选 `actor`、`seat`。成功结果包含 `order_no`、`skirt_ref`、`skirt_length_cm`、`check_ref`、`ticket_no`、`match_type`、`difference_cm`、`ticket_status`、`can_collect`。
- `inspect-measure-order` 读取 `order_no`，回查原单及票证实时状态；票被 `withdraw-fire-check` 作废后返回 `ticket_status="void"`、`voided=true`、`ticket_valid=false`。
- `collect-skirt` 领取已预留且票证仍有效的裙子；`cancel-skirt-order` 取消未领取单并释放库存。`seed-skirt-scene`（admin）安装 80 件标准库存：77 件 80 cm，以及 98、100、102 cm 各一件。
