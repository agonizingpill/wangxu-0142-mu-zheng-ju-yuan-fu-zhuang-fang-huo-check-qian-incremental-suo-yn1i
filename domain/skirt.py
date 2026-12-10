"""替裙留单：单位归一、±2 cm 容差、原子留裙与原单票证回查。

业务规则（河岸黑匣剧院装台前）：

* 裙长抄在演出当日已发布且仍有效的防火检查票上；
* ``100cm`` 与 ``1000mm`` 是同一长度，必须稳定命中同一条戏裙；
* 有同长空闲戏裙时优先同长；没有同长时，相差不超过 2 cm 可穿；
* 超出容差报缺，不允许硬派；
* 凭量衣单号留裙，原单永久保存命中的戏裙与检查票；
* 两席并发提交时，数据库条件更新和部分唯一索引保证一件戏裙最多一张有效单；
* 晚到的 ``withdraw-fire-check`` 使原票作废后，原单回看会实时显示作废，
  且不能领取该裙；快照不补位、不偷偷换裙。
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import math
import re
import sqlite3
import unicodedata
from datetime import date
from typing import Any

from domain import checks, garments, stages
from runtime.errors import BusinessError

DEFAULT_ON = "2026-12-10"
DEFAULT_STAGE = "flybridge"
DEFAULT_TOLERANCE_CM = 2
TOLERANCE_MM = DEFAULT_TOLERANCE_CM * 10
MAX_LENGTH_MM = 100_000

LENGTH_FIELDS = (
    "length", "skirt_length", "target_length", "measure_length",
    "length_text", "size", "length_value", "裙长", "量衣长度", "长度",
)
LENGTH_CM_FIELDS = (
    "length_cm", "skirt_length_cm", "target_length_cm", "measure_length_cm",
    "length_cm_value",
)
LENGTH_MM_FIELDS = (
    "length_mm", "skirt_length_mm", "target_length_mm", "measure_length_mm",
    "length_mm_value",
)
UNIT_FIELDS = ("unit", "length_unit", "units", "length_unit_name", "单位")
ORDER_NO_FIELDS = (
    "order_no", "measure_no", "measurement_no", "slip_no", "sheet_no",
    "order_id", "measure_order_no", "measure_order_id", "留裙单号", "量衣单号", "单号",
)
ACTOR_FIELDS = (
    "actor", "actor_name", "performer", "player", "cast_name", "演员", "演员名",
)
SEAT_FIELDS = (
    "seat", "seat_no", "seat_name", "station", "desk", "operator_seat",
    "submitted_by", "marker", "operator", "席位", "装台席",
)
DATE_FIELDS = (
    "on", "date", "check_date", "query_date", "installation_day", "day",
    "query_on", "日期", "查票日期", "演出日期",
)
STAGE_FIELDS = (
    "stage", "stage_ref", "stage_area", "area", "zone", "hall",
    "stage_name", "场区", "辖区", "舞台区",
)
TOLERANCE_FIELDS = (
    "tolerance_cm", "max_difference_cm", "max_diff_cm", "allowance_cm",
    "tolerance", "公差厘米", "容差",
)
PREFER_FIELDS = ("prefer", "tie_break", "tiebreak", "preference", "tie_breaker")

UNIT_FACTOR_MM = {
    "mm": 1,
    "millimeter": 1,
    "millimeters": 1,
    "millimetre": 1,
    "millimetres": 1,
    "毫米": 1,
    "cm": 10,
    "centimeter": 10,
    "centimeters": 10,
    "centimetre": 10,
    "centimetres": 10,
    "厘米": 10,
    "公分": 10,
    "m": 1000,
    "meter": 1000,
    "meters": 1000,
    "metre": 1000,
    "metres": 1000,
    "米": 1000,
}

_NUMBER_UNIT = re.compile(r"^(\d+(?:\.\d+)?)\s*([A-Za-z]+|[㐀-鿿]+)?$")
_NUMBER_WITH_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*([A-Za-z]+|[㐀-鿿]+)?")
_MISSING = object()


# ---------------------------------------------------------------------------
# 输入解析与单位归一
# ---------------------------------------------------------------------------

def _normalize_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return unicodedata.normalize("NFC", value).strip()


def _pick(body: dict[str, Any], names: tuple[str, ...], default: Any = _MISSING) -> Any:
    if not isinstance(body, dict):
        raise BusinessError("Command body must be an object", 400, code="invalid_input")
    for name in names:
        if name in body and body[name] is not None:
            return body[name]
    if default is _MISSING:
        raise BusinessError(f"Missing required field: {names[0]}", 400, code="missing_field")
    return default


def _text(body: dict[str, Any], names: tuple[str, ...], *, default: str = "",
          limit: int = 120, required: bool = False) -> str:
    value = _pick(body, names, default if not required else _MISSING)
    if value is None:
        value = default
    if not isinstance(value, str):
        raise BusinessError(f"{'/'.join(names)} expects text", 400, code="invalid_field")
    normalized = unicodedata.normalize("NFC", value).strip()
    if required and not normalized:
        raise BusinessError(f"{'/'.join(names)} is required", 400, code="missing_field")
    if len(normalized) > limit or any(
        unicodedata.category(ch) in {"Cc", "Cs"} for ch in normalized
    ):
        raise BusinessError(f"{'/'.join(names)} is too long or contains control characters",
                            400, code="invalid_field")
    return normalized


def parse_length_mm(value: Any = _MISSING, unit: Any = None) -> int:
    """Parse ``100cm`` / ``1000mm`` / ``100厘米`` into integer millimetres."""
    if value is _MISSING:
        raise BusinessError("Skirt length is required", 400, code="missing_length")
    if isinstance(value, bool):
        raise BusinessError("Skirt length expects a number or a length string",
                            400, code="invalid_length")

    text_unit: str | None = None
    if isinstance(value, (int, float, Decimal)):
        try:
            raw = Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise BusinessError("Skirt length expects a finite number",
                                400, code="invalid_length") from None
    elif isinstance(value, str):
        compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).strip().lower())
        match = _NUMBER_UNIT.match(compact)
        if match is None:
            match = _NUMBER_WITH_UNIT.search(compact)
        if match is None:
            raise BusinessError(f"Unrecognized skirt length: {value!r}",
                                400, code="invalid_length")
        raw = Decimal(match.group(1))
        text_unit = match.group(2)
    else:
        raise BusinessError("Skirt length expects a number or a length string",
                            400, code="invalid_length")

    unit_value = unit if unit is not None else text_unit
    if unit_value is None or unit_value == "":
        unit_value = "cm"
    if not isinstance(unit_value, str):
        raise BusinessError("Length unit expects text such as cm or mm",
                            400, code="invalid_length")
    unit_key = unicodedata.normalize("NFKC", unit_value).strip().lower().replace(" ", "")
    factor = UNIT_FACTOR_MM.get(unit_key)
    if factor is None:
        raise BusinessError(f"Unsupported length unit: {unit_value!r}",
                            400, code="invalid_unit")

    millimetres = raw * Decimal(factor)
    if not millimetres.is_finite() or millimetres <= 0 or millimetres > Decimal(MAX_LENGTH_MM):
        raise BusinessError("Skirt length is outside the supported range",
                            400, code="invalid_length")
    return int(millimetres.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def length_cm_label(length_mm: int) -> int | float:
    if length_mm % 10 == 0:
        return length_mm // 10
    return round(length_mm / 10, 2)


def extract_target_mm(body: dict[str, Any]) -> int:
    if any(body.get(name) is not None for name in LENGTH_MM_FIELDS):
        explicit_unit = body.get("unit") or body.get("length_unit")
        return parse_length_mm(_pick(body, LENGTH_MM_FIELDS), explicit_unit or "mm")
    if any(body.get(name) is not None for name in LENGTH_CM_FIELDS):
        return parse_length_mm(_pick(body, LENGTH_CM_FIELDS), "cm")
    return parse_length_mm(_pick(body, LENGTH_FIELDS),
                           _pick(body, UNIT_FIELDS, default=None))


def parse_tolerance_mm(body: dict[str, Any]) -> int:
    raw = _pick(body, TOLERANCE_FIELDS, default=DEFAULT_TOLERANCE_CM)
    if isinstance(raw, bool):
        raise BusinessError("Tolerance expects a number of centimetres",
                            400, code="invalid_field")
    if isinstance(raw, int):
        centimetres = raw
    elif isinstance(raw, float) and math.isfinite(raw):
        centimetres = int(round(raw))
    elif isinstance(raw, str) and raw.strip().isdigit():
        centimetres = int(raw.strip())
    else:
        raise BusinessError("Tolerance expects an integer number of centimetres",
                            400, code="invalid_field")
    if not 0 <= centimetres <= 100:
        raise BusinessError("Tolerance must be between 0 and 100 cm",
                            400, code="invalid_field")
    return centimetres * 10


def parse_on_date(body: dict[str, Any]) -> str:
    raw = _pick(body, DATE_FIELDS, default=date.today().isoformat())
    if not isinstance(raw, str):
        raise BusinessError("Query date must be YYYY-MM-DD", 400, code="invalid_date")
    try:
        return date.fromisoformat(raw.strip()).isoformat()
    except ValueError:
        raise BusinessError("Query date must be YYYY-MM-DD", 400,
                            code="invalid_date") from None


def parse_prefer(body: dict[str, Any]) -> str:
    raw = _pick(body, PREFER_FIELDS, default="shorter")
    if not isinstance(raw, str):
        return "shorter"
    value = unicodedata.normalize("NFKC", raw).strip().lower().replace("_", "-")
    if value in {"shorter", "short", "shortest", "short-first", "短", "短的优先", "偏短"}:
        return "shorter"
    if value in {"longer", "long", "longest", "long-first", "长", "长的优先", "偏长"}:
        return "longer"
    if value in {"ref", "id", "stable", "order", "编号", "票号"}:
        return "ref"
    raise BusinessError("tie-break must be shorter, longer or ref",
                        400, code="invalid_field")


def requested_unit(body: dict[str, Any]) -> str:
    explicit = body.get("unit") or body.get("length_unit") or body.get("units")
    if explicit is not None:
        key = unicodedata.normalize("NFKC", str(explicit)).strip().lower().replace(" ", "")
        return key if key in UNIT_FACTOR_MM else str(explicit)[:16]
    if any(body.get(name) is not None for name in LENGTH_MM_FIELDS):
        return "mm"
    if any(body.get(name) is not None for name in LENGTH_CM_FIELDS):
        return "cm"
    raw = body.get(LENGTH_FIELDS[0])
    if isinstance(raw, str):
        match = _NUMBER_UNIT.match(re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw).strip().lower()))
        unit = match.group(2) if match else None
        if unit:
            key = unit.lower()
            return key if key in UNIT_FACTOR_MM else unit[:16]
    return "cm"


def parse_query_spec(body: dict[str, Any], *, require_order_no: bool = False) -> dict[str, Any]:
    target_mm = extract_target_mm(body)
    tolerance_mm = parse_tolerance_mm(body)
    on_date = parse_on_date(body)
    stage = _text(body, STAGE_FIELDS, default=DEFAULT_STAGE, limit=80)
    prefer = parse_prefer(body)
    order_no = _text(body, ORDER_NO_FIELDS, required=require_order_no, limit=80)
    actor = _text(body, ACTOR_FIELDS, limit=120)
    seat = _text(body, SEAT_FIELDS, limit=120)
    return {
        "order_no": order_no,
        "actor": actor,
        "seat": seat,
        "target_mm": target_mm,
        "target_cm": length_cm_label(target_mm),
        "target_text": _length_display(body, target_mm),
        "requested_unit": requested_unit(body),
        "tolerance_mm": tolerance_mm,
        "tolerance_cm": length_cm_label(tolerance_mm),
        "on": on_date,
        "stage": stage,
        "prefer": prefer,
    }


def _length_display(body: dict[str, Any], target_mm: int) -> str:
    for name in LENGTH_FIELDS:
        value = body.get(name)
        if isinstance(value, str) and value.strip():
            return unicodedata.normalize("NFC", value).strip()[:120]
    for name in LENGTH_CM_FIELDS:
        if body.get(name) is not None:
            return f"{length_cm_label(target_mm)}cm"
    for name in LENGTH_MM_FIELDS:
        if body.get(name) is not None:
            return f"{target_mm}mm"
    return f"{length_cm_label(target_mm)}cm"


# ---------------------------------------------------------------------------
# Candidate discovery
# ---------------------------------------------------------------------------

CANDIDATE_SQL = """
SELECT sk.ref AS skirt_ref,
       sk.physical_code AS physical_code,
       sk.length_mm AS length_mm,
       sk.length_cm AS length_cm,
       sk.stage_ref AS stage_ref,
       sk.hang_position AS hang_position,
       sk.status AS skirt_status,
       sk.note AS note,
       sk.check_ref AS check_ref,
       sk.check_revision AS skirt_check_revision,
       c.revision AS check_revision,
       c.withdrawn AS check_withdrawn,
       c.inspection AS ticket_no,
       c.terms AS ticket_terms,
       c.issued_on AS issued_on,
       c.valid_until AS valid_until,
       c.pass_mark AS pass_mark,
       c.source AS check_source,
       g.ref AS garment_ref,
       g.entry_key AS entry_key,
       g.tag AS garment_tag,
       g.withdrawn AS garment_withdrawn,
       st.ref AS area_ref,
       st.withdrawn AS stage_withdrawn
  FROM skirt_items AS sk
  JOIN checks_current AS c ON c.ref = sk.check_ref
  JOIN garments_current AS g ON g.ref = c.garments_ref
                           AND g.revision = c.garments_revision
  JOIN stages_current AS st ON st.ref = g.stages_ref
                           AND st.revision = g.stages_revision
 WHERE sk.status = 'available'
   AND ABS(sk.length_mm - :target_mm) <= :tolerance_mm
   AND c.withdrawn = 0
   AND c.pass_mark = 1
   AND c.issued_on <= :on_date
   AND c.valid_until >= :on_date
   AND g.withdrawn = 0
   AND st.withdrawn = 0
   AND (:stage = '' OR sk.stage_ref = :stage)
"""


def _candidate_dict(row: sqlite3.Row, target_mm: int) -> dict[str, Any]:
    item = dict(row)
    difference_mm = abs(int(item["length_mm"]) - target_mm)
    item.update({
        "skirt_id": item["skirt_ref"],
        "length_cm": length_cm_label(int(item["length_mm"])),
        "difference_mm": difference_mm,
        "difference_cm": length_cm_label(difference_mm),
        "match_type": "exact" if difference_mm == 0 else "within_tolerance",
        "ticket_ref": item["check_ref"],
        "ticket_number": item["ticket_no"],
        "ticket": {
            "ref": item["check_ref"],
            "ticket_no": item["ticket_no"],
            "inspection": item["ticket_no"],
            "revision": item["check_revision"],
            "issued_on": item["issued_on"],
            "valid_until": item["valid_until"],
            "pass_mark": bool(item["pass_mark"]),
        },
    })
    return item


def find_candidates(conn: sqlite3.Connection, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Return wearable idle skirts, best match first (exact then nearest)."""
    length_order = "sk.length_mm ASC" if spec["prefer"] != "longer" else "sk.length_mm DESC"
    sql = CANDIDATE_SQL + f"""
 ORDER BY CASE WHEN sk.length_mm = :target_mm THEN 0 ELSE 1 END,
          ABS(sk.length_mm - :target_mm),
          {length_order},
          sk.ref
"""
    rows = conn.execute(sql, {
        "target_mm": spec["target_mm"],
        "tolerance_mm": spec["tolerance_mm"],
        "on_date": spec["on"],
        "stage": spec["stage"],
    }).fetchall()
    return [_candidate_dict(row, spec["target_mm"]) for row in rows]


def find_nearest_outside_tolerance(conn: sqlite3.Connection, spec: dict[str, Any],
                                   limit: int = 5) -> list[dict[str, Any]]:
    """Diagnostic candidates used by shortage responses."""
    rows = conn.execute(
        """
        SELECT sk.ref AS skirt_ref, sk.physical_code, sk.length_mm, sk.length_cm,
               sk.stage_ref, sk.hang_position, sk.status AS skirt_status,
               sk.check_ref, sk.check_revision AS skirt_check_revision,
               c.revision AS check_revision, c.withdrawn AS check_withdrawn,
               c.inspection AS ticket_no, c.issued_on, c.valid_until, c.pass_mark
          FROM skirt_items AS sk
          JOIN checks_current AS c ON c.ref = sk.check_ref
         WHERE sk.status = 'available'
           AND (? = '' OR sk.stage_ref = ?)
         ORDER BY ABS(sk.length_mm - ?), sk.length_mm, sk.ref
         LIMIT ?
        """,
        (spec["stage"], spec["stage"], spec["target_mm"], limit),
    ).fetchall()
    return [_candidate_dict(row, spec["target_mm"]) for row in rows]


# ---------------------------------------------------------------------------
# Read models
# ---------------------------------------------------------------------------

def ticket_view(conn: sqlite3.Connection, order: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    check_ref = order["check_ref"]
    stored_revision = order["check_revision"]
    if not check_ref:
        return {
            "ref": None, "check_ref": None, "exists": False, "status": "missing",
            "valid": False, "voided": False, "withdrawn": False,
            "stored_revision": stored_revision,
        }
    row = checks.current(conn, check_ref)
    if row is None:
        return {
            "ref": check_ref, "check_ref": check_ref, "exists": False,
            "status": "missing", "valid": False, "voided": False, "withdrawn": False,
            "stored_revision": stored_revision,
        }
    current = dict(row)
    live = checks.read_live(conn, check_ref)
    on_date = order["on_date"] or DEFAULT_ON
    try:
        today = date.fromisoformat(on_date)
        in_date = date.fromisoformat(current["issued_on"]) <= today <= date.fromisoformat(
            current["valid_until"]
        )
    except (ValueError, TypeError):
        in_date = False

    withdrawn = bool(current["withdrawn"])
    if withdrawn:
        status = "void"
    elif live is None:
        status = "unavailable"
    elif not bool(current["pass_mark"]):
        status = "denied"
    elif not in_date:
        status = "expired"
    else:
        status = "valid"

    void_reason = current["source"] if withdrawn else None
    return {
        "ref": check_ref,
        "check_ref": check_ref,
        "ticket_no": current["inspection"],
        "inspection": current["inspection"],
        "exists": True,
        "status": status,
        "valid": status == "valid",
        "voided": withdrawn,
        "withdrawn": withdrawn,
        "void_reason": void_reason,
        "reason": void_reason,
        "stored_revision": stored_revision,
        "revision": current["revision"],
        "current_revision": current["revision"],
        "issued_on": current["issued_on"],
        "valid_until": current["valid_until"],
        "pass_mark": bool(current["pass_mark"]),
        "in_date": in_date,
    }


def skirt_view(conn: sqlite3.Connection, ref: str | None) -> dict[str, Any] | None:
    if not ref:
        return None
    row = conn.execute("SELECT * FROM skirt_items WHERE ref=?", (ref,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["length_cm"] = length_cm_label(int(item["length_mm"]))
    item["skirt_id"] = item["ref"]
    return item


def order_view(conn: sqlite3.Connection, order_no: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM skirt_orders WHERE order_no=?", (order_no,)).fetchone()
    if row is None:
        raise BusinessError("Measure order was not found", 404, code="order_not_found")
    order = dict(row)
    skirt = skirt_view(conn, order["skirt_ref"])
    ticket = ticket_view(conn, order)
    reservation_active = order["status"] in {"reserved", "issued", "blocked"}
    ticket_ok = bool(ticket["valid"])
    collectible = order["status"] == "reserved" and ticket_ok and skirt is not None
    result = {
        **order,
        "order_id": order["order_no"],
        "measure_no": order["order_no"],
        "measure_order_no": order["order_no"],
        "requested_length": order["target_length_text"],
        "target_length_cm": length_cm_label(int(order["target_length_mm"])),
        "tolerance_cm": length_cm_label(int(order["tolerance_mm"])),
        "skirt_id": order["skirt_ref"],
        "skirt_ref": order["skirt_ref"],
        "skirt_length_cm": length_cm_label(int(order["skirt_length_mm"]))
        if order["skirt_length_mm"] is not None else None,
        "length_cm": length_cm_label(int(order["skirt_length_mm"]))
        if order["skirt_length_mm"] is not None else None,
        "skirt": skirt,
        "ticket_ref": order["check_ref"],
        "check_ref": order["check_ref"],
        "ticket_number": order["ticket_no"],
        "ticket_no": order["ticket_no"],
        "inspection": order["ticket_no"],
        "check_revision": order["check_revision"],
        "ticket": ticket,
        "check": ticket,
        "ticket_status": ticket["status"],
        "ticket_valid": ticket_ok,
        "ticket_voided": bool(ticket["voided"]),
        "voided": bool(ticket["voided"]),
        "reservation_active": reservation_active,
        "fulfillable": reservation_active and ticket_ok,
        "can_collect": collectible,
        "collection_allowed": collectible,
        "collected": order["status"] == "issued",
        "difference_cm": length_cm_label(int(order["difference_mm"])),
    }
    return result


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def match_skirt(conn: sqlite3.Connection, body: dict[str, Any], role: str = "viewer") -> dict[str, Any]:
    """Read-only ticket/length lookup: return the best wearable skirt."""
    spec = parse_query_spec(body)
    candidates = find_candidates(conn, spec)
    common = {
        "status": "matched" if candidates else "shortage",
        "found": bool(candidates),
        "target_length_mm": spec["target_mm"],
        "target_length_cm": spec["target_cm"],
        "target_length_text": spec["target_text"],
        "tolerance_mm": spec["tolerance_mm"],
        "tolerance_cm": spec["tolerance_cm"],
        "on": spec["on"],
        "stage": spec["stage"],
        "count": len(candidates),
    }
    if candidates:
        top = candidates[0]
        return {
            **common,
            "match": top,
            "selected": top,
            "recommendation": top,
            "best": top,
            "skirt": top,
            "candidates": candidates[:25],
            "candidate_refs": [item["skirt_ref"] for item in candidates[:25]],
            "ticket_ref": top["check_ref"],
            "ticket_number": top["ticket_no"],
            "check_ref": top["check_ref"],
        }
    nearest = find_nearest_outside_tolerance(conn, spec)
    return {
        **common,
        "reason": "no_wearable_skirt_within_tolerance",
        "message": f"No skirt within {spec['tolerance_cm']} cm of {spec['target_text']}",
        "candidates": nearest[:10],
        "nearest": nearest[0] if nearest else None,
    }


# Aliases used by tests/CLI that prefer a function-style name.
find_substitute_skirt = match_skirt
search_skirts = match_skirt
lookup_skirt = match_skirt


def _claim_candidate(conn: sqlite3.Connection, spec: dict[str, Any]) -> dict[str, Any] | None:
    candidates = find_candidates(conn, spec)
    for candidate in candidates:
        cursor = conn.execute(
            "UPDATE skirt_items SET status='reserved', updated_at=CURRENT_TIMESTAMP "
            "WHERE ref=? AND status='available'",
            (candidate["skirt_ref"],),
        )
        if cursor.rowcount == 1:
            claimed = conn.execute(
                "SELECT * FROM skirt_items WHERE ref=?", (candidate["skirt_ref"],)
            ).fetchone()
            result = candidate
            result["skirt_status"] = claimed["status"] if claimed else "reserved"
            return result
    return None


def reserve_skirt(conn: sqlite3.Connection, body: dict[str, Any], role: str = "operator") -> dict[str, Any]:
    """Create or replay the order keyed by measurement slip number and claim one skirt."""
    spec = parse_query_spec(body, require_order_no=True)
    order_no = spec["order_no"]

    existing = conn.execute("SELECT * FROM skirt_orders WHERE order_no=?", (order_no,)).fetchone()
    if existing is not None:
        if (existing["target_length_mm"] != spec["target_mm"]
                or existing["on_date"] != spec["on"]
                or existing["stage_ref"] != spec["stage"]):
            raise BusinessError(
                "Measurement order number was already used for a different length or query",
                409, code="order_conflict",
            )
        return order_view(conn, order_no)

    claimed = _claim_candidate(conn, spec)
    if claimed is None:
        raise BusinessError(
            f"No wearable skirt within {spec['tolerance_cm']} cm of {spec['target_text']}",
            409, code="skirt_shortage",
        )

    try:
        conn.execute(
            """
            INSERT INTO skirt_orders (
                order_no, actor, seat, target_length_mm, target_length_cm,
                target_length_text, length_unit, tolerance_mm, prefer, on_date,
                stage_ref, status, skirt_ref, skirt_length_mm, check_ref,
                check_revision, ticket_no, match_type, difference_mm, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_no, spec["actor"], spec["seat"], spec["target_mm"],
                int(spec["target_cm"]) if isinstance(spec["target_cm"], int) else round(spec["target_cm"]),
                spec["target_text"], spec["requested_unit"],
                spec["tolerance_mm"], spec["prefer"], spec["on"], spec["stage"],
                claimed["skirt_ref"], int(claimed["length_mm"]),
                claimed["check_ref"], int(claimed["check_revision"]),
                claimed["ticket_no"], claimed["match_type"], int(claimed["difference_mm"]),
                role or "operator",
            ),
        )
    except sqlite3.IntegrityError as error:
        # Concurrent creation of the same order number or the active-skirt unique
        # index. The transaction-level handler caller rolls the failed command back.
        raise BusinessError("Order or skirt reservation conflicts with an active record",
                            409, code="reservation_conflict") from error

    return order_view(conn, order_no)


allocate_skirt = reserve_skirt
hold_skirt = reserve_skirt
open_measure_order = reserve_skirt
create_measure_order = reserve_skirt
submit_measure_order = reserve_skirt
reserve_measure_order = reserve_skirt
assign_skirt = reserve_skirt
keep_skirt = reserve_skirt


def inspect_order(conn: sqlite3.Connection, body: dict[str, Any], role: str = "viewer") -> dict[str, Any]:
    order_no = _text(body, ORDER_NO_FIELDS, required=True, limit=80)
    return order_view(conn, order_no)


inspect_skirt_order = inspect_order
get_order = inspect_order
get_measure_order = inspect_order
inspect_reservation = inspect_order


def list_orders(conn: sqlite3.Connection, body: dict[str, Any], role: str = "viewer") -> dict[str, Any]:
    limit_raw = _pick(body, ("limit", "page_size", "per_page"), default=25)
    if type(limit_raw) is not int or not 1 <= limit_raw <= 100:
        raise BusinessError("limit expects an integer from 1 to 100",
                            400, code="invalid_field")
    after = _text(body, ("after", "cursor", "order_no", "since"), default="", limit=80)
    status = _text(body, ("status", "order_status"), default="", limit=32)
    if status and status not in {"reserved", "issued", "returned", "cancelled",
                                 "shortage", "blocked"}:
        raise BusinessError("Unknown order status", 400, code="invalid_field")
    rows = conn.execute(
        """
        SELECT order_no FROM skirt_orders
         WHERE (? = '' OR order_no > ?)
           AND (? = '' OR status = ?)
         ORDER BY order_no ASC
         LIMIT ?
        """,
        (after, after, status, status, limit_raw),
    ).fetchall()
    orders = [order_view(conn, row["order_no"]) for row in rows]
    return {
        "orders": orders,
        "entries": orders,
        "count": len(orders),
        "after": orders[-1]["order_no"] if len(orders) == limit_raw else None,
        "limit": limit_raw,
    }


list_measure_orders = list_orders
list_skirt_reservations = list_orders


def collect_skirt(conn: sqlite3.Connection, body: dict[str, Any], role: str = "operator") -> dict[str, Any]:
    order_no = _text(body, ORDER_NO_FIELDS, required=True, limit=80)
    view = order_view(conn, order_no)
    if view["status"] == "issued":
        return {**view, "collected": True, "already_issued": True}
    if view["status"] != "reserved":
        raise BusinessError(f"Order status {view['status']} cannot be collected",
                            409, code="order_not_collectable")
    if not view["ticket_valid"]:
        code = "ticket_void" if view["voided"] else "ticket_unavailable"
        label = "voided" if view["voided"] else "unavailable"
        raise BusinessError(
            f"The fire check ticket for this skirt is {label}; the skirt cannot be handed over",
            409, code=code,
        )
    conn.execute("UPDATE skirt_orders SET status='issued', updated_at=CURRENT_TIMESTAMP "
                 "WHERE order_no=?", (order_no,))
    conn.execute("UPDATE skirt_items SET status='issued', updated_at=CURRENT_TIMESTAMP "
                 "WHERE ref=?", (view["skirt_ref"],))
    return {**order_view(conn, order_no), "collected": True}


handover_skirt = collect_skirt
receive_skirt = collect_skirt
deliver_skirt = collect_skirt


def cancel_order(conn: sqlite3.Connection, body: dict[str, Any], role: str = "operator") -> dict[str, Any]:
    order_no = _text(body, ORDER_NO_FIELDS, required=True, limit=80)
    view = order_view(conn, order_no)
    if view["status"] == "issued":
        raise BusinessError("Issued orders cannot be cancelled", 409, code="order_issued")
    if view["status"] == "cancelled":
        return view
    conn.execute("UPDATE skirt_orders SET status='cancelled', updated_at=CURRENT_TIMESTAMP "
                 "WHERE order_no=?", (order_no,))
    if view["skirt_ref"]:
        conn.execute("UPDATE skirt_items SET status='available', updated_at=CURRENT_TIMESTAMP "
                     "WHERE ref=? AND status='reserved'", (view["skirt_ref"],))
    return order_view(conn, order_no)


release_skirt_order = cancel_order
cancel_skirt_order = cancel_order


# ---------------------------------------------------------------------------
# Inventory registration and canonical 80-skirt scenario
# ---------------------------------------------------------------------------

def register_skirt(conn: sqlite3.Connection, body: dict[str, Any], role: str = "operator") -> dict[str, Any]:
    ref = _text(body, ("ref", "skirt_ref", "skirt_id", "id"), required=True, limit=80)
    length_mm = extract_target_mm(body)
    check_ref = _text(body, ("check_ref", "check", "ticket_ref", "proof", "proof_ref"),
                      required=True, limit=80)
    check_row = checks.current(conn, check_ref)
    if check_row is None:
        raise BusinessError("Fire check ticket does not exist", 404, code="check_not_found")
    check_revision = body.get("check_revision") or check_row["revision"]
    if type(check_revision) is not int or check_revision <= 0:
        raise BusinessError("check_revision expects a positive integer",
                            400, code="invalid_field")
    stage_ref = _text(body, STAGE_FIELDS, default=DEFAULT_STAGE, limit=80)
    physical_code = _text(body, ("physical_code", "code", "tag", "skirt_code"), default=ref, limit=120)
    hang_position = _text(body, ("hang_position", "slot", "position", "挂位"), default="", limit=80)
    note = _text(body, ("note", "remarks"), default="", limit=400)

    existing = conn.execute("SELECT status FROM skirt_items WHERE ref=?", (ref,)).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO skirt_items (
                ref, physical_code, length_mm, length_cm, stage_ref, hang_position,
                status, check_ref, check_revision, note
            ) VALUES (?, ?, ?, ?, ?, ?, 'available', ?, ?, ?)
            """,
            (ref, physical_code, length_mm, length_cm_label(length_mm), stage_ref,
             hang_position, check_ref, check_revision, note),
        )
    elif existing["status"] == "available":
        conn.execute(
            """
            UPDATE skirt_items SET physical_code=?, length_mm=?, length_cm=?,
                   stage_ref=?, hang_position=?, check_ref=?, check_revision=?, note=?,
                   updated_at=CURRENT_TIMESTAMP
             WHERE ref=? AND status='available'
            """,
            (physical_code, length_mm, length_cm_label(length_mm), stage_ref,
             hang_position, check_ref, check_revision, note, ref),
        )
    return skirt_view(conn, ref)


def inspect_skirt(conn: sqlite3.Connection, body: dict[str, Any], role: str = "viewer") -> dict[str, Any]:
    ref = _text(body, ("ref", "skirt_ref", "skirt_id", "id"), required=True, limit=80)
    item = skirt_view(conn, ref)
    if item is None:
        raise BusinessError("Skirt was not found", 404, code="skirt_not_found")
    order = conn.execute(
        "SELECT * FROM skirt_orders WHERE skirt_ref=? AND status IN ('reserved','issued','blocked') "
        "ORDER BY created_at DESC, order_no DESC LIMIT 1",
        (ref,),
    ).fetchone()
    item["active_order"] = order["order_no"] if order else None
    item["ticket"] = ticket_view(conn, order or {"check_ref": item["check_ref"],
                                                 "check_revision": item["check_revision"],
                                                 "on_date": DEFAULT_ON})
    return item


def list_skirts(conn: sqlite3.Connection, body: dict[str, Any], role: str = "viewer") -> dict[str, Any]:
    limit_raw = _pick(body, ("limit", "page_size", "per_page"), default=100)
    if type(limit_raw) is not int or not 1 <= limit_raw <= 500:
        raise BusinessError("limit expects an integer from 1 to 500",
                            400, code="invalid_field")
    after = _text(body, ("after", "cursor", "ref"), default="", limit=80)
    length_cm = body.get("length_cm") or body.get("target_length_cm")
    rows = conn.execute(
        """
        SELECT * FROM skirt_items
         WHERE (? = '' OR ref > ?)
           AND (? IS NULL OR length_cm = ?)
         ORDER BY ref ASC
         LIMIT ?
        """,
        (after, after, length_cm if isinstance(length_cm, int) else None, length_cm,
         limit_raw),
    ).fetchall()
    entries = [skirt_view(conn, row["ref"]) for row in rows]
    return {"skirts": entries, "entries": entries, "count": len(entries),
            "after": entries[-1]["ref"] if len(entries) == limit_raw else None}


def scenario_specs() -> list[tuple[str, int, str, str, str]]:
    """Canonical hanging rack: 77 x 80 cm plus 98/100/102 cm."""
    specs: list[tuple[str, int, str, str, str]] = []
    for index in range(1, 78):
        number = f"{index:03d}"
        specs.append((
            f"skirt-80-{number}", 800,
            f"g-skirt-80-{number}", f"proof-skirt-80-{number}",
            f"F-2026-80-{number}",
        ))
    for ref, centimetres in (("skirt-098", 98), ("skirt-100", 100), ("skirt-102", 102)):
        number = ref.split("-")[-1]
        specs.append((ref, centimetres * 10, f"g-{ref}", f"proof-{ref}", f"F-2026-{number}"))
    return specs


def install_scenario(conn: sqlite3.Connection, *, on: str = DEFAULT_ON,
                     stage_ref: str = DEFAULT_STAGE) -> dict[str, Any]:
    """Create the canonical 80-skirt rack and its same-day valid fire tickets."""
    if stages.current(conn, stage_ref) is None:
        stages.apply(conn, {
            "ref": stage_ref,
            "hall": "河岸黑匣",
            "rig_height": 8,
            "audience": True,
        }, "admin")

    slots = ("左前", "左后", "右前", "右后", "吊杆")
    installed = 0
    for index, (skirt_ref, length_mm, garment_ref, check_ref, ticket_no) in enumerate(
        scenario_specs(), start=1
    ):
        number = skirt_ref.rsplit("-", 1)[-1]
        if garments.current(conn, garment_ref) is None:
            garments.apply(conn, {
                "ref": garment_ref,
                "tag": f"SKIRT-{number}",
                "weave": "真丝缎",
                "slot": slots[index % len(slots)],
                "solvent_sensitive": index % 3 == 0,
                "stages": stage_ref,
            }, "operator")
        if checks.current(conn, check_ref) is None:
            checks.apply(conn, {
                "ref": check_ref,
                "inspection": ticket_no,
                "terms": f"戏裙 防火 {length_mm // 10}cm 舞台装台",
                "issued_on": "2026-12-09",
                "valid_until": "2027-01-09",
                "pass_mark": True,
                "garments": garment_ref,
            }, "operator")
        check_row = checks.current(conn, check_ref)
        if conn.execute("SELECT 1 FROM skirt_items WHERE ref=?", (skirt_ref,)).fetchone() is None:
            conn.execute(
                """
                INSERT INTO skirt_items (
                    ref, physical_code, length_mm, length_cm, stage_ref, hang_position,
                    status, check_ref, check_revision, note
                ) VALUES (?, ?, ?, ?, ?, ?, 'available', ?, ?, ?)
                """,
                (
                    skirt_ref, f"TAG-{number}", length_mm, length_mm // 10,
                    stage_ref, f"挂位-{index:02d}", check_ref, check_row["revision"],
                    "同场戏裙",
                ),
            )
            installed += 1

    counts = conn.execute(
        "SELECT length_cm, count(*) AS n FROM skirt_items GROUP BY length_cm ORDER BY length_cm"
    ).fetchall()
    return {
        "status": "installed",
        "total_skirts": conn.execute("SELECT count(*) AS n FROM skirt_items").fetchone()["n"],
        "installed_new": installed,
        "on": on,
        "length_counts": {str(row["length_cm"]): row["n"] for row in counts},
        "exact_targets": {"98": "skirt-098", "100": "skirt-100", "102": "skirt-102"},
    }


def seed_scenario_command(conn: sqlite3.Connection, body: dict[str, Any], role: str = "admin") -> dict[str, Any]:
    on = parse_on_date(body) if body.get("on") or body.get("date") else DEFAULT_ON
    stage_ref = _text(body, STAGE_FIELDS, default=DEFAULT_STAGE, limit=80)
    return install_scenario(conn, on=on, stage_ref=stage_ref)


def publish_scenario(conn: sqlite3.Connection, *, on: str = DEFAULT_ON,
                     stage_ref: str = DEFAULT_STAGE) -> dict[str, Any]:
    """Install the rack and publish every ticket through the existing index chain."""
    from domain import index_marks, shelf_rules, wardrobe_search

    scene = install_scenario(conn, on=on, stage_ref=stage_ref)
    published_new = 0
    for skirt_ref, _length_mm, _garment_ref, check_ref, _ticket_no in scenario_specs():
        rule_ref = f"rule-{skirt_ref}"
        mark_ref = f"mark-{skirt_ref}"
        if shelf_rules.current(conn, rule_ref) is None:
            shelf_rules.apply(conn, {
                "ref": rule_ref,
                "classification": "front",
                "storage_limit": 30,
                "compartment": "戏裙挂柜",
                "checks": check_ref,
                "stages": stage_ref,
            }, "admin")
        if index_marks.current(conn, mark_ref) is None:
            index_marks.apply(conn, {
                "ref": mark_ref,
                "review_date": on,
                "marker": "二号服装席",
                "approved": True,
                "shelf_rules": rule_ref,
            }, "admin")
        if conn.execute("SELECT 1 FROM wardrobe_changes WHERE proof=?", (check_ref,)).fetchone() is None:
            previous = conn.execute(
                "SELECT COALESCE(max(generation), 0) FROM wardrobe_changes"
            ).fetchone()[0]
            wardrobe_search.publish(conn, {"mark": mark_ref, "previous": previous}, "admin")
            published_new += 1
    head = conn.execute("SELECT generation FROM wardrobe_head WHERE slot=1").fetchone()
    return {
        **scene,
        "published_new": published_new,
        "head_generation": head["generation"] if head else None,
    }


def publish_scenario_command(conn: sqlite3.Connection, body: dict[str, Any], role: str = "admin") -> dict[str, Any]:
    on = parse_on_date(body) if body.get("on") or body.get("date") else DEFAULT_ON
    stage_ref = _text(body, STAGE_FIELDS, default=DEFAULT_STAGE, limit=80)
    return publish_scenario(conn, on=on, stage_ref=stage_ref)


# A small end-to-end replay used by ``python -m app demo`` and manual checks.
def demo_replay(conn: sqlite3.Connection) -> dict[str, Any]:
    # The generic app demo withdraws its seeded flybridge stage while replaying
    # the older chain; keep the skirt rack in its own live stage for the demo.
    stage = "skirt-rack"
    scene = install_scenario(conn, stage_ref=stage)
    cm = match_skirt(conn, {"length": "100cm", "on": DEFAULT_ON, "stage": stage}, "viewer")
    mm = match_skirt(conn, {"length": "1000mm", "on": DEFAULT_ON, "stage": stage}, "viewer")
    order = reserve_skirt(conn, {
        "order_no": "M-DEMO-100",
        "actor": "走台演员甲",
        "seat": "一号服装席",
        "length": "100cm",
        "on": DEFAULT_ON,
        "stage": stage,
    }, "operator")
    checks.withdraw(conn, {
        "ref": "proof-skirt-100",
        "expected_revision": 1,
        "reason": "晚到的作废记录",
    }, "admin")
    reread = inspect_order(conn, {"order_no": "M-DEMO-100"}, "operator")
    try:
        collect_skirt(conn, {"order_no": "M-DEMO-100"}, "operator")
        collected = {"allowed": True}
    except BusinessError as error:
        collected = {"allowed": False, "code": error.code, "detail": str(error)}
    return {
        "scene": scene,
        "stage": stage,
        "cm_top": cm["selected"]["skirt_ref"],
        "mm_top": mm["selected"]["skirt_ref"],
        "same_top": cm["selected"]["skirt_ref"] == mm["selected"]["skirt_ref"],
        "reserved": {
            "order_no": order["order_no"],
            "skirt_ref": order["skirt_ref"],
            "check_ref": order["check_ref"],
            "ticket_no": order["ticket_no"],
        },
        "after_void": {
            "ticket_status": reread["ticket_status"],
            "voided": reread["voided"],
            "ticket_valid": reread["ticket_valid"],
            "can_collect": reread["can_collect"],
        },
        "collect_attempt": collected,
    }


# ---------------------------------------------------------------------------
# Short functional aliases for direct Python callers and alternate test APIs
# ---------------------------------------------------------------------------

def parse_length_cm(value: Any = _MISSING, unit: Any = None) -> int | float:
    """Parse a length expression and return its canonical centimetre value."""
    return length_cm_label(parse_length_mm(value, unit))


def normalize_length_mm(value: Any = _MISSING, unit: Any = None) -> int:
    return parse_length_mm(value, unit)


def normalize_length_cm(value: Any = _MISSING, unit: Any = None) -> int | float:
    return parse_length_cm(value, unit)


def select_skirt(conn: sqlite3.Connection, length: Any, *, on: str = DEFAULT_ON,
                 stage: str = DEFAULT_STAGE, tolerance_cm: int = DEFAULT_TOLERANCE_CM,
                 prefer: str = "shorter") -> dict[str, Any] | None:
    """Return the best idle candidate for a simple length argument, or ``None``."""
    spec = parse_query_spec({
        "length": length, "on": on, "stage": stage,
        "tolerance_cm": tolerance_cm, "prefer": prefer,
    })
    candidates = find_candidates(conn, spec)
    return candidates[0] if candidates else None


def reserve_skirt_by_length(conn: sqlite3.Connection, order_no: str, length: Any,
                            *, on: str = DEFAULT_ON, stage: str = DEFAULT_STAGE,
                            actor: str = "", seat: str = "",
                            role: str = "operator") -> dict[str, Any]:
    return reserve_skirt(conn, {
        "order_no": order_no, "length": length, "on": on, "stage": stage,
        "actor": actor, "seat": seat,
    }, role)


allocate = reserve_skirt
reserve = reserve_skirt
create_order = reserve_skirt
open_order = reserve_skirt
claim = reserve_skirt
hold = reserve_skirt
find = match_skirt
search = match_skirt
query = match_skirt
choose = select_skirt
get_order = inspect_order
inspect = inspect_order
collect = collect_skirt
handover = collect_skirt
cancel = cancel_order
release = cancel_order
register = register_skirt
seed_scene = install_scenario
