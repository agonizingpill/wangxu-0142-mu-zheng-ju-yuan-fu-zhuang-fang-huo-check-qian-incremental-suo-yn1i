"""Acceptance tests for the substitute-skirt (替裙) allocation scenario."""
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime import dispatch, storage
from runtime.errors import BusinessError
from domain import checks, skirt, stages, garments, wardrobe_search

ON = "2026-12-10"
STAGE = "flybridge"
BODY_CM = {"length": "100cm", "on": ON, "stage": STAGE}
BODY_MM = {"length": "1000mm", "on": ON, "stage": STAGE}


def build_canonical_rack(path: Path) -> dict:
    with storage.transaction(path) as conn:
        return skirt.install_scenario(conn, on=ON, stage_ref=STAGE)


def build_single_skirt(path: Path, *, length_cm: int = 100) -> None:
    with storage.transaction(path) as conn:
        stages.apply(conn, {
            "ref": STAGE, "hall": "河岸黑匣", "rig_height": 8, "audience": True,
        }, "admin")
        garments.apply(conn, {
            "ref": "g-only", "tag": "SKIRT-ONLY", "weave": "缎面",
            "slot": "左前", "solvent_sensitive": False, "stages": STAGE,
        }, "operator")
        checks.apply(conn, {
            "ref": "proof-only", "inspection": "F-ONLY-100",
            "terms": "戏裙 防火 100cm", "issued_on": "2026-12-09",
            "valid_until": "2027-01-09", "pass_mark": True,
            "garments": "g-only",
        }, "operator")
        skirt.register_skirt(conn, {
            "ref": "skirt-only", "physical_code": "TAG-ONLY",
            "length_cm": length_cm, "check_ref": "proof-only",
            "stage": STAGE,
        }, "operator")


class SkirtScenarioTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="skirt-test-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "skirts.sqlite3"
        self.scene = build_canonical_rack(self.path)

    def test_published_rack_tickets_are_visible_to_existing_search(self):
        published_dir = TemporaryDirectory(prefix="skirt-published-")
        self.addCleanup(published_dir.cleanup)
        published_path = Path(published_dir.name) / "published.sqlite3"
        with storage.transaction(published_path) as conn:
            result = skirt.publish_scenario(conn, on=ON, stage_ref=STAGE)
        self.assertEqual(result["total_skirts"], 80)
        self.assertEqual(result["published_new"], 80)
        self.assertEqual(result["head_generation"], 80)

        with storage.transaction(published_path, write=False) as conn:
            search = wardrobe_search.search(
                conn, {"terms": "100cm", "stage": STAGE, "on": ON}, "viewer"
            )
            self.assertEqual(search["status"], "matched")
            refs = [proof["check"] for proof in search["proofs"]]
            self.assertIn("proof-skirt-100", refs)
            target = next(proof for proof in search["proofs"] if proof["check"] == "proof-skirt-100")
            self.assertEqual(target["garment"], "g-skirt-100")

            # The skirt matcher still normalizes units even though the legacy
            # token search treats the written unit tokens literally.
            matched = skirt.match_skirt(
                conn, {"length": "1000mm", "on": ON, "stage": STAGE}, "viewer"
            )
            self.assertEqual(matched["selected"]["skirt_ref"], "skirt-100")

    # -- unit normalization and deterministic top choice -------------------

    def test_canonical_rack_has_77_eighty_and_three_special_lengths(self):
        self.assertEqual(self.scene["total_skirts"], 80)
        self.assertEqual(self.scene["length_counts"], {"80": 77, "98": 1, "100": 1, "102": 1})
        with storage.transaction(self.path, write=False) as conn:
            rows = conn.execute(
                "SELECT length_cm, count(*) AS n FROM skirt_items GROUP BY length_cm"
            ).fetchall()
            self.assertEqual({row["length_cm"]: row["n"] for row in rows},
                             {80: 77, 98: 1, 100: 1, 102: 1})

    def test_length_parser_accepts_cm_mm_and_chinese_units(self):
        cases = {
            "100cm": 1000, "100 CM": 1000, "100厘米": 1000, "100公分": 1000,
            "1000mm": 1000, "1000毫米": 1000, "1m": 1000, "1米": 1000,
            "98cm": 980, "1020mm": 1020,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(skirt.parse_length_mm(text), expected)
        self.assertEqual(skirt.parse_length_mm(100, "mm"), 100)
        self.assertEqual(skirt.extract_target_mm({"length_cm": 100}), 1000)
        self.assertEqual(skirt.extract_target_mm({"length_mm": 1000}), 1000)

    def test_cm_and_mm_writeups_select_the_same_hundred_cm_skirt(self):
        cm = dispatch.invoke("match-skirt", BODY_CM, "viewer", self.path)
        mm = dispatch.invoke("find-substitute-skirt", BODY_MM, "viewer", self.path)
        chinese = dispatch.invoke(
            "search-skirt", {"length": "100厘米", "on": ON, "stage": STAGE},
            "viewer", self.path,
        )

        for result in (cm, mm, chinese):
            self.assertEqual(result["status"], "matched")
            self.assertEqual(result["selected"]["skirt_ref"], "skirt-100")
            self.assertEqual(result["selected"]["length_mm"], 1000)
            self.assertEqual(result["selected"]["match_type"], "exact")
            self.assertEqual(result["selected"]["check_ref"], "proof-skirt-100")
            self.assertEqual(result["selected"]["ticket_number"], "F-2026-100")

        self.assertEqual(cm["selected"]["skirt_ref"], mm["selected"]["skirt_ref"])
        self.assertEqual(mm["selected"]["skirt_ref"], chinese["selected"]["skirt_ref"])
        # The historical unit bug would have fallen back to an 80 cm rack item.
        self.assertNotEqual(mm["selected"]["length_cm"], 80)
        self.assertNotIn("skirt-80-", mm["selected"]["skirt_ref"])

    # -- tolerance rules ----------------------------------------------------

    def test_two_centimetre_tolerance_is_inclusive_and_outer_lengths_are_shortage(self):
        accepted = {
            78: "skirt-80-001", 82: "skirt-80-001",
            96: "skirt-098", 97: "skirt-098", 99: "skirt-098",
            101: "skirt-100", 103: "skirt-102", 104: "skirt-102",
        }
        with storage.transaction(self.path, write=False) as conn:
            for target_cm, expected_ref in accepted.items():
                result = skirt.match_skirt(
                    conn, {"length": f"{target_cm}cm", "on": ON, "stage": STAGE}, "viewer"
                )
                self.assertEqual(result["status"], "matched", target_cm)
                self.assertEqual(result["selected"]["skirt_ref"], expected_ref, target_cm)
                self.assertLessEqual(result["selected"]["difference_mm"], 20)

            for target_cm in (77, 95, 105):
                result = skirt.match_skirt(
                    conn, {"length": f"{target_cm}cm", "on": ON, "stage": STAGE}, "viewer"
                )
                self.assertEqual(result["status"], "shortage", target_cm)
                self.assertEqual(result["reason"], "no_wearable_skirt_within_tolerance")
                with self.assertRaises(BusinessError) as failure:
                    skirt.reserve_skirt(
                        conn,
                        {"order_no": f"SHORT-{target_cm}", "length": f"{target_cm}cm",
                         "on": ON, "stage": STAGE},
                        "operator",
                    )
                self.assertEqual(failure.exception.code, "skirt_shortage")

    def test_invalid_length_and_missing_order_number_are_rejected(self):
        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("match-skirt", {"length": "一佰厘米", "on": ON}, "viewer", self.path)
        self.assertEqual(failure.exception.status, 400)
        with self.assertRaises(BusinessError) as missing:
            dispatch.invoke("reserve-skirt", {"length": "100cm"}, "operator", self.path)
        self.assertEqual(missing.exception.code, "missing_field")

    # -- order persistence, idempotency and authorization -------------------

    def test_order_records_which_skirt_and_which_ticket_and_replays(self):
        body = {
            "order_no": "M-100-CM", "actor": "走台演员甲", "seat": "一号服装席",
            "length": "100cm", "on": ON, "stage": STAGE,
        }
        first = dispatch.invoke("reserve-skirt", body, "operator", self.path)
        self.assertEqual(first["status"], "reserved")
        self.assertEqual(first["skirt_ref"], "skirt-100")
        self.assertEqual(first["skirt_length_cm"], 100)
        self.assertEqual(first["check_ref"], "proof-skirt-100")
        self.assertEqual(first["ticket_no"], "F-2026-100")
        self.assertEqual(first["match_type"], "exact")
        self.assertTrue(first["can_collect"])

        retry = dispatch.invoke("allocate-skirt", body, "operator", self.path)
        self.assertEqual(retry["order_no"], first["order_no"])
        self.assertEqual(retry["skirt_ref"], first["skirt_ref"])
        self.assertEqual(retry["check_ref"], first["check_ref"])

        inspected = dispatch.invoke(
            "inspect-measure-order", {"order_no": "M-100-CM"}, "operator", self.path
        )
        self.assertEqual(inspected["skirt"]["ref"], "skirt-100")
        self.assertEqual(inspected["ticket"]["ref"], "proof-skirt-100")
        self.assertEqual(inspected["ticket"]["ticket_no"], "F-2026-100")
        self.assertEqual(inspected["actor"], "走台演员甲")

        with storage.transaction(self.path, write=False) as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM skirt_orders WHERE order_no=?",
                             ("M-100-CM",)).fetchone()["n"], 1
            )
            self.assertEqual(
                conn.execute("SELECT status FROM skirt_items WHERE ref='skirt-100'")
                .fetchone()["status"], "reserved"
            )

        with self.assertRaises(BusinessError) as conflict:
            dispatch.invoke("reserve-skirt", {**body, "length": "98cm"}, "operator", self.path)
        self.assertEqual(conflict.exception.code, "order_conflict")

        with self.assertRaises(BusinessError) as forbidden:
            dispatch.invoke("reserve-skirt", body, "viewer", self.path)
        self.assertEqual(forbidden.exception.status, 403)

    def test_list_read_models_expose_orders_and_inventory(self):
        dispatch.invoke("reserve-skirt", {
            "order_no": "M-LIST-1", "length": "1000mm", "on": ON, "stage": STAGE,
        }, "operator", self.path)
        orders = dispatch.invoke("list-measure-orders", {"limit": 10}, "operator", self.path)
        self.assertEqual([order["order_no"] for order in orders["orders"]], ["M-LIST-1"])
        skirts = dispatch.invoke("list-skirts", {"limit": 100}, "viewer", self.path)
        self.assertEqual(skirts["count"], 80)
        self.assertIsNone(skirts["after"])
        one = dispatch.invoke("inspect-skirt", {"ref": "skirt-100"}, "viewer", self.path)
        self.assertEqual(one["length_cm"], 100)
        self.assertEqual(one["active_order"], "M-LIST-1")

    # -- concurrency --------------------------------------------------------

    def test_two_seats_concurrent_orders_get_distinct_skirts(self):
        results: list[dict] = []
        errors: list[Exception] = []
        barrier = threading.Barrier(2)

        def submit(seat: int, length: str) -> None:
            barrier.wait()
            try:
                result = dispatch.invoke("reserve-skirt", {
                    "order_no": f"M-CONCURRENT-{seat}",
                    "actor": f"演员{seat}",
                    "seat": f"服装席{seat}",
                    "length": length,
                    "on": ON,
                    "stage": STAGE,
                }, "operator", self.path)
                results.append(result)
            except Exception as exc:  # recorded and asserted below
                errors.append(exc)

        threads = [
            threading.Thread(target=submit, args=(1, "100cm")),
            threading.Thread(target=submit, args=(2, "1000mm")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(), "concurrent reservation hung")

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        refs = [result["skirt_ref"] for result in results]
        self.assertEqual(len(set(refs)), 2)
        self.assertTrue(set(refs) <= {"skirt-098", "skirt-100", "skirt-102"})
        for result in results:
            self.assertTrue(result["ticket_valid"])

        with storage.transaction(self.path, write=False) as conn:
            duplicates = conn.execute(
                """
                SELECT skirt_ref, count(*) AS n
                  FROM skirt_orders
                 WHERE status IN ('reserved', 'issued', 'blocked')
                   AND skirt_ref IS NOT NULL
                 GROUP BY skirt_ref HAVING n > 1
                """
            ).fetchall()
            self.assertEqual(duplicates, [])

    def test_eight_threads_same_order_number_create_one_order(self):
        results: list[dict] = []
        errors: list[Exception] = []
        barrier = threading.Barrier(8)

        def submit(index: int) -> None:
            barrier.wait()
            try:
                results.append(dispatch.invoke("reserve-skirt", {
                    "order_no": "M-SAME-ORDER",
                    "actor": f"演员-{index}",
                    "seat": f"席-{index}",
                    "length": "100cm",
                    "on": ON,
                    "stage": STAGE,
                }, "operator", self.path))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=submit, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive())

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        self.assertTrue(all(result["skirt_ref"] == "skirt-100" for result in results))
        with storage.transaction(self.path, write=False) as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM skirt_orders WHERE order_no='M-SAME-ORDER'")
                .fetchone()["n"], 1
            )
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM skirt_orders WHERE skirt_ref='skirt-100' "
                             "AND status IN ('reserved','issued','blocked')").fetchone()["n"], 1
            )

    def test_concurrent_orders_for_one_only_skirt_have_one_winner(self):
        temp = TemporaryDirectory(prefix="skirt-one-")
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "one.sqlite3"
        build_single_skirt(path)

        outcomes = []
        barrier = threading.Barrier(2)

        def submit(index: int) -> None:
            barrier.wait()
            try:
                result = dispatch.invoke("reserve-skirt", {
                    "order_no": f"M-ONLY-{index}", "length": "100cm",
                    "on": ON, "stage": STAGE,
                }, "operator", path)
                outcomes.append(("ok", result))
            except BusinessError as error:
                outcomes.append(("error", error.code))

        threads = [threading.Thread(target=submit, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive())

        self.assertEqual(len(outcomes), 2)
        self.assertEqual(sum(kind == "ok" for kind, _ in outcomes), 1)
        self.assertEqual(sum(code == "skirt_shortage" for kind, code in outcomes if kind == "error"), 1)
        winner = next(result for kind, result in outcomes if kind == "ok")
        self.assertEqual(winner["skirt_ref"], "skirt-only")
        with storage.transaction(path, write=False) as conn:
            self.assertEqual(
                conn.execute("SELECT status FROM skirt_items WHERE ref='skirt-only'").fetchone()["status"],
                "reserved",
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) AS n FROM skirt_orders WHERE skirt_ref='skirt-only' "
                    "AND status IN ('reserved','issued','blocked')"
                ).fetchone()["n"], 1
            )

    # -- late ticket void ---------------------------------------------------

    def test_late_void_makes_original_order_show_void_and_blocks_collection(self):
        order = dispatch.invoke("reserve-skirt", {
            "order_no": "M-VOID-100", "actor": "亮相演员", "seat": "二号席",
            "length": "100cm", "on": ON, "stage": STAGE,
        }, "operator", self.path)
        self.assertEqual(order["skirt_ref"], "skirt-100")

        dispatch.invoke("withdraw-fire-check", {
            "ref": "proof-skirt-100", "expected_revision": 1,
            "reason": "晚到的作废记录",
        }, "admin", self.path)

        reread = dispatch.invoke(
            "inspect-skirt-order", {"order_no": "M-VOID-100"}, "operator", self.path
        )
        self.assertEqual(reread["skirt_ref"], "skirt-100")
        self.assertEqual(reread["check_ref"], "proof-skirt-100")
        self.assertTrue(reread["voided"])
        self.assertEqual(reread["ticket_status"], "void")
        self.assertFalse(reread["ticket_valid"])
        self.assertFalse(reread["can_collect"])
        self.assertEqual(reread["ticket"]["void_reason"], "晚到的作废记录")

        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("collect-skirt", {"order_no": "M-VOID-100"}, "operator", self.path)
        self.assertEqual(failure.exception.code, "ticket_void")

        # The original order and its skirt/ticket linkage are retained; the
        # void does not replace the skirt or silently release the reservation.
        with storage.transaction(self.path, write=False) as conn:
            row = conn.execute(
                "SELECT order_no, skirt_ref, check_ref, status FROM skirt_orders "
                "WHERE order_no='M-VOID-100'"
            ).fetchone()
            self.assertEqual(tuple(row), ("M-VOID-100", "skirt-100", "proof-skirt-100", "reserved"))
            self.assertEqual(
                conn.execute("SELECT status FROM skirt_items WHERE ref='skirt-100'").fetchone()["status"],
                "reserved",
            )

    # -- performance SLA ----------------------------------------------------

    def test_100_lookups_at_least_95_return_ticket_within_8_ms(self):
        body = dict(BODY_MM)
        for _ in range(10):
            dispatch.invoke("match-skirt", body, "viewer", self.path)

        latencies_ms = []
        ticket_numbers = []
        for _ in range(100):
            started = time.perf_counter()
            result = dispatch.invoke("match-skirt", body, "viewer", self.path)
            latencies_ms.append((time.perf_counter() - started) * 1000)
            ticket_numbers.append(result["ticket_number"])

        fast_count = sum(latency <= 8.0 for latency in latencies_ms)
        ordered = sorted(latencies_ms)
        self.assertGreaterEqual(
            fast_count, 95,
            f"only {fast_count}/100 calls were <= 8 ms; "
            f"p95={ordered[94]:.3f} ms max={ordered[-1]:.3f} ms",
        )
        self.assertEqual(set(ticket_numbers), {"F-2026-100"})

    def test_100_repeated_reservations_on_one_order_keep_same_skirt_and_sla(self):
        body = {
            "order_no": "M-PERF-100", "length": "100cm",
            "on": ON, "stage": STAGE,
        }
        first = dispatch.invoke("reserve-skirt", body, "operator", self.path)
        self.assertEqual(first["skirt_ref"], "skirt-100")

        latencies_ms = []
        skirts = set()
        ticket_numbers = set()
        for _ in range(100):
            started = time.perf_counter()
            result = dispatch.invoke("reserve-skirt", body, "operator", self.path)
            latencies_ms.append((time.perf_counter() - started) * 1000)
            skirts.add(result["skirt_ref"])
            ticket_numbers.add(result["ticket_number"])

        fast_count = sum(latency <= 8.0 for latency in latencies_ms)
        self.assertGreaterEqual(fast_count, 95)
        self.assertEqual(skirts, {"skirt-100"})
        self.assertEqual(ticket_numbers, {"F-2026-100"})
        with storage.transaction(self.path, write=False) as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM skirt_orders WHERE order_no='M-PERF-100'")
                .fetchone()["n"], 1
            )

    def test_command_aliases_are_registered_for_roles(self):
        operator_commands = dispatch.list_for("operator")
        viewer_commands = dispatch.list_for("viewer")
        for name in (
            "reserve-skirt", "allocate-skirt", "open-measure-order",
            "match-skirt", "find-substitute-skirt", "inspect-measure-order",
            "list-measure-orders", "collect-skirt",
        ):
            self.assertIn(name, operator_commands)
        for name in ("match-skirt", "inspect-measure-order", "list-measure-orders"):
            self.assertIn(name, viewer_commands)
        self.assertNotIn("reserve-skirt", viewer_commands)


if __name__ == "__main__":
    unittest.main()
