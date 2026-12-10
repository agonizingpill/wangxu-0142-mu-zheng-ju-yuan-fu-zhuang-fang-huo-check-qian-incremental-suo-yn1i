-- 替裙留单：戏裙库存、量衣单与防火检查票快照。
-- 裙长统一以毫米落库；100cm 与 1000mm 归一后必须命中同一件。
CREATE TABLE skirt_items (
    ref TEXT PRIMARY KEY CHECK(length(ref) BETWEEN 1 AND 80),
    physical_code TEXT NOT NULL DEFAULT '' CHECK(length(physical_code) BETWEEN 0 AND 120),
    length_mm INTEGER NOT NULL CHECK(length_mm BETWEEN 1 AND 100000),
    length_cm INTEGER NOT NULL CHECK(length_cm BETWEEN 1 AND 10000),
    stage_ref TEXT NOT NULL DEFAULT 'flybridge' CHECK(length(stage_ref) BETWEEN 0 AND 80),
    hang_position TEXT NOT NULL DEFAULT '' CHECK(length(hang_position) BETWEEN 0 AND 80),
    status TEXT NOT NULL DEFAULT 'available'
        CHECK(status IN ('available', 'reserved', 'issued', 'returned', 'retired')),
    check_ref TEXT NOT NULL CHECK(length(check_ref) BETWEEN 1 AND 80),
    check_revision INTEGER NOT NULL CHECK(check_revision > 0),
    note TEXT NOT NULL DEFAULT '' CHECK(length(note) BETWEEN 0 AND 400),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (check_ref, check_revision) REFERENCES checks_revisions (ref, revision)
);

CREATE INDEX skirt_items_length_status ON skirt_items (length_mm, status, ref);
CREATE INDEX skirt_items_stage_length ON skirt_items (stage_ref, length_mm, status, ref);
CREATE INDEX skirt_items_check ON skirt_items (check_ref, check_revision);

CREATE TABLE skirt_orders (
    order_no TEXT PRIMARY KEY CHECK(length(order_no) BETWEEN 1 AND 80),
    actor TEXT NOT NULL DEFAULT '' CHECK(length(actor) BETWEEN 0 AND 120),
    seat TEXT NOT NULL DEFAULT '' CHECK(length(seat) BETWEEN 0 AND 120),
    target_length_mm INTEGER NOT NULL CHECK(target_length_mm BETWEEN 1 AND 100000),
    target_length_cm INTEGER NOT NULL CHECK(target_length_cm BETWEEN 1 AND 10000),
    target_length_text TEXT NOT NULL CHECK(length(target_length_text) BETWEEN 1 AND 120),
    length_unit TEXT NOT NULL DEFAULT 'cm' CHECK(length(length_unit) BETWEEN 1 AND 16),
    tolerance_mm INTEGER NOT NULL DEFAULT 20 CHECK(tolerance_mm BETWEEN 0 AND 1000),
    prefer TEXT NOT NULL DEFAULT 'shorter'
        CHECK(prefer IN ('shorter', 'longer', 'ref')),
    on_date TEXT NOT NULL DEFAULT '' CHECK(length(on_date) BETWEEN 0 AND 10),
    stage_ref TEXT NOT NULL DEFAULT 'flybridge' CHECK(length(stage_ref) BETWEEN 0 AND 80),
    status TEXT NOT NULL DEFAULT 'reserved'
        CHECK(status IN ('reserved', 'issued', 'returned', 'cancelled', 'shortage', 'blocked')),
    skirt_ref TEXT,
    skirt_length_mm INTEGER,
    check_ref TEXT,
    check_revision INTEGER,
    ticket_no TEXT NOT NULL DEFAULT '' CHECK(length(ticket_no) BETWEEN 0 AND 400),
    match_type TEXT NOT NULL DEFAULT 'none'
        CHECK(match_type IN ('exact', 'within_tolerance', 'none')),
    difference_mm INTEGER NOT NULL DEFAULT 0 CHECK(difference_mm >= 0),
    created_by TEXT NOT NULL DEFAULT 'operator' CHECK(length(created_by) BETWEEN 1 AND 80),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (skirt_ref) REFERENCES skirt_items (ref)
);

CREATE INDEX skirt_orders_status ON skirt_orders (status, order_no);
CREATE INDEX skirt_orders_skirt ON skirt_orders (skirt_ref);
CREATE INDEX skirt_orders_check ON skirt_orders (check_ref);

-- 同一件戏裙最多进入一张仍有效（已留或已领）的量衣单；作废原票不会删除原单。
CREATE UNIQUE INDEX skirt_orders_one_active_skirt
    ON skirt_orders (skirt_ref)
    WHERE skirt_ref IS NOT NULL
      AND status IN ('reserved', 'issued', 'blocked');
