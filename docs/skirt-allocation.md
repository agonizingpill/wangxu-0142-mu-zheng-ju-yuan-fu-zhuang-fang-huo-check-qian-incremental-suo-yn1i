# 替裙留单（Skirt substitution）

河岸黑匣剧院装台前，服装员在查票接口为走台演员找替裙。裙长来自演出当日已发布且仍有效的防火检查票；量衣单可能写 `100cm`，也可能写 `1000mm`，两种写法必须归一到同一长度并优先命中同长戏裙。

## 业务规则

1. **单位归一**：支持 `cm`/`厘米`/`公分`、`mm`/`毫米`、`m`/`米`，以及 `length_cm`、`length_mm` 字段。内部统一按毫米比较，`100cm == 1000mm == 1000mm`。
2. **选择顺序**：
   - 先选长度完全相同且空闲、票证当日有效的戏裙；
   - 没有同长时，选择绝对差不超过 `2 cm`（`20 mm`）的候选；
   - 等距时默认优先较短件（上台阶不易踩裙摆），可用 `prefer=longer` 改为优先较长件（亮相遮靴口），或 `prefer=ref` 按编号稳定排序；
   - 超过 `±2 cm` 返回 `skirt_shortage`，不硬派。
3. **一单一群**：`order_no`（量衣单号）是留单幂等身份；重复提交同一单号且长度/日期/场区一致时回读原单。数据库条件更新把 `skirt_items.status` 从 `available` 改为 `reserved`，并有部分唯一索引保证一件裙最多进入一张 `reserved/issued/blocked` 有效单。
4. **原单可追溯**：`skirt_orders` 保存命中的 `skirt_ref`、长度、`check_ref`、票号 `ticket_no/inspection`、票版本、匹配类型和差值；`inspect-measure-order` 实时叠加检查票当前状态。
5. **晚到作废**：管理席仍用既有 `withdraw-fire-check` 作废 `proof-skirt-100`。原单不会被删除或偷偷换裙；回看时 `ticket_status="void"`、`voided=true`、`ticket_valid=false`、`can_collect=false`，调用 `collect-skirt` 返回 `ticket_void`。

标准场景由 `skirt.install_scenario` / `seed-skirt-scene` 建立：同场 80 件戏裙，77 件长 `80 cm`，另有 `skirt-098`、`skirt-100`、`skirt-102` 各一件，并为每件建立当日有效防火检查票。`publish-skirt-scene` 还会补齐货架规则、发布戳和既有倒排索引代际。

## 主要命令

| 命令 | 角色 | 处理函数 | 说明 |
|---|---|---|---|
| `match-skirt` / `find-substitute-skirt` / `search-skirt` | 全部 | `skirt.match_skirt` | 只读查询最佳候选和票号，不落单 |
| `reserve-skirt` / `allocate-skirt` / `open-measure-order` | operator, admin | `skirt.reserve_skirt` | 按量衣单号原子留裙并保存票证快照 |
| `inspect-measure-order` / `get-skirt-order` | 全部 | `skirt.inspect_order` | 回查原单、戏裙和票证实时状态 |
| `list-measure-orders` | 全部 | `skirt.list_orders` | 按单号游标分页列单 |
| `collect-skirt` / `handover-skirt` | operator, admin | `skirt.collect_skirt` | 票证有效时把原单和戏裙置为已领取 |
| `cancel-skirt-order` / `release-skirt-order` | operator, admin | `skirt.cancel_order` | 取消未领取单并释放戏裙 |
| `register-skirt` / `skirt-tag` | operator, admin | `skirt.register_skirt` | 登记一件戏裙及其防火票 |
| `list-skirts` / `inspect-skirt` | 全部 | `skirt.list_skirts` / `inspect_skirt` | 库存读模型 |
| `seed-skirt-scene` | admin | `skirt.seed_scenario_command` | 安装 80 件标准场景 |
| `publish-skirt-scene` | admin | `skirt.publish_scenario_command` | 安装并发布完整索引链 |

为兼容不同调用命名，`commands.py` 还注册了 `find-skirt`、`lookup-skirt`、`hold-skirt`、`claim-skirt`、`create-measure-order`、`inspect-skirt-order`、`list-skirt-orders`、`receive-skirt` 等别名；`domain/skirt_order.py`、`domain/skirt_orders.py`、`domain/skirt_allocation.py`、`domain/measure_order.py`、`domain/substitute_skirt.py` 均为同一实现的导入兼容层。

## CLI 示例

```sh
SERVICE_DATABASE=/tmp/skirt.sqlite3 python3 -m app seed
SERVICE_DATABASE=/tmp/skirt.sqlite3 python3 -m app call seed-skirt-scene \
  --role admin --body '{"on":"2026-12-10"}'

# 两种写法必须返回同一件 skirt-100 / F-2026-100
python3 -m app call match-skirt --role viewer \
  --body '{"length":"100cm","on":"2026-12-10","stage":"flybridge"}'
python3 -m app call match-skirt --role viewer \
  --body '{"length":"1000mm","on":"2026-12-10","stage":"flybridge"}'

python3 -m app call reserve-skirt --role operator --body \
  '{"order_no":"M-100","actor":"走台演员","seat":"一号服装席","length":"100cm","on":"2026-12-10","stage":"flybridge"}'

python3 -m app call withdraw-fire-check --role admin --body \
  '{"ref":"proof-skirt-100","expected_revision":1,"reason":"晚到的作废记录"}'

python3 -m app call inspect-measure-order --role operator --body '{"order_no":"M-100"}'
python3 -m app call collect-skirt --role operator --body '{"order_no":"M-100"}'
```

HTTP 路径为 `POST /commands/match-skirt`、`POST /commands/reserve-skirt`、`POST /commands/inspect-measure-order` 等，先通过 `POST /session` 获取 Bearer token。

## 性能与并发验证

`tests/test_skirt.py` 覆盖：

- 80 件库存的 `77×80 + 98/100/102` 分布；
- `100cm`、`1000mm`、中文单位和显式 mm/cm 字段归一到同一件；
- ±2 cm 边界包含、超出报缺；
- 单号幂等、不同长度复用单号冲突、角色权限；
- 2 席不同演员并发、8 线程同单号、唯一戏裙两线程竞争；
- 晚到作废后原单可见 `void` 且领取被拒；
- 100 次完整 `dispatch.invoke("match-skirt")` 中至少 95 次不超过 8 ms；
- 80 张票发布后仍可被既有 `search-installation-proofs` 检索。

```sh
python3 -m unittest tests.test_skirt -v
pytest -q
python3 -m app demo   # 输出中的 skirt 段会重放单位归一、留裙、作废和领取失败
```

实现使用单条集合化候选 SQL、`(length_mm,status,ref)` 索引、SQLite `BEGIN IMMEDIATE` 条件更新和部分唯一索引；`runtime/storage.py` 还为文件库保留进程内锚连接并设置 `synchronous=NORMAL`，避免短连接关闭时的 checkpoint/fsync 抖动影响 8 ms 预算。
