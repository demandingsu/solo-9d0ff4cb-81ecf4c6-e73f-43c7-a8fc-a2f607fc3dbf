"""核心逻辑自测：滑移约束、最少款数覆盖（对拍暴力解）、重排行为。"""

import itertools
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from logic import fits, migrate_state, min_cover, replan
from sample import sample_envelopes, sample_slips


class FitTest(unittest.TestCase):
    def setUp(self):
        self.env = {"win": [20, 30, 90, 35]}  # 窗口 [20,110] x [30,65]

    def test_ok_with_slip(self):
        fold = {"addr": [25, 35, 80, 25], "internal": [25, 80, 80, 30], "sx": 2, "sy": 2}
        self.assertTrue(fits(self.env, fold))

    def test_address_slips_out(self):
        # 地址栏向左滑 2 后 x=19 < 20，露出窗口
        fold = {"addr": [21, 35, 80, 25], "internal": [25, 80, 80, 30], "sx": 2, "sy": 2}
        self.assertFalse(fits(self.env, fold))

    def test_internal_exposed_by_slip(self):
        # 内部栏向上滑 2 后顶边 y=64，与窗口 (底边 65) 相交 -> 露出
        fold = {"addr": [25, 35, 80, 25], "internal": [25, 66, 80, 30], "sx": 0, "sy": 2}
        self.assertFalse(fits(self.env, fold))

    def test_internal_touching_edge_ok(self):
        # 内部栏顶边与窗口底边相接（无面积相交）视为被遮住
        fold = {"addr": [22, 32, 86, 31], "internal": [22, 65, 86, 30], "sx": 0, "sy": 0}
        self.assertTrue(fits(self.env, fold))

    def test_internal_outside_window_ok(self):
        fold = {"addr": [25, 35, 80, 25], "internal": [25, 70, 80, 30], "sx": 2, "sy": 2}
        self.assertTrue(fits(self.env, fold))


class MinCoverTest(unittest.TestCase):
    def test_free_styles_preferred(self):
        masks = {"a": 0b11, "b": 0b10, "c": 0b01}
        got = min_cover(masks, free_styles={"b"}, target=0b11)
        # b 免费盖住第 2 位，只需再花 1 款盖第 1 位
        self.assertIsNotNone(got)
        paid = [e for e in got if e != "b"]
        self.assertEqual(len(paid), 1)
        union = 0
        for e in got:
            union |= masks[e]
        self.assertEqual(union & 0b11, 0b11)

    def test_against_bruteforce_random(self):
        rng = random.Random(20261205)
        for case in range(300):
            n_styles = rng.randint(1, 9)
            n_slips = rng.randint(1, 9)
            masks = {}
            for i in range(n_styles):
                m = 0
                for j in range(n_slips):
                    if rng.random() < 0.4:
                        m |= 1 << j
                masks[f"e{i}"] = m
            coverable = 0
            for m in masks.values():
                coverable |= m
            target = coverable
            free = {e for e in masks if rng.random() < 0.3}

            got = min_cover(masks, free, target)
            self.assertIsNotNone(got, f"case {case} 无解")
            union = 0
            for e in got:
                union |= masks[e]
            self.assertEqual(union & target, target, f"case {case} 未全覆盖")
            got_cost = len([e for e in got if e not in free])

            # 暴力求最优
            nonfree = [e for e in masks if e not in free]
            free_union = 0
            for e in free:
                free_union |= masks[e]
            best = None
            for r in range(len(nonfree) + 1):
                for combo in itertools.combinations(nonfree, r):
                    u = free_union
                    for e in combo:
                        u |= masks[e]
                    if u & target == target:
                        best = r
                        break
                if best is not None:
                    break
            self.assertEqual(got_cost, best, f"case {case} 非最优: got {got_cost}, want {best}")


def _sample_state():
    return {"envelopes": sample_envelopes(), "slips": sample_slips(),
            "sealed": {}, "plan": {}, "report": None}


def _fid(state, sid, idx):
    return state["slips"][[s["id"] for s in state["slips"]].index(sid)]["folds"][idx]["id"]


class ReplanTest(unittest.TestCase):
    def test_sample_min_styles(self):
        st = _sample_state()
        plan, report = replan(st)
        self.assertEqual(report["total_styles"], 2)
        self.assertEqual(set(report["used"]), {"e1", "e2"})
        self.assertEqual(report["no_fit"], ["s5"])
        self.assertEqual(plan["s4"]["env_id"], "e1")
        self.assertEqual(plan["s4"]["fold_id"], _fid(st, "s4", 1))
        self.assertEqual(plan["s2"]["env_id"], "e2")
        self.assertEqual(plan["s2"]["fold_id"], _fid(st, "s2", 1))
        self.assertEqual(report["mismatch"], [])

    def test_sealed_fixed_and_counted(self):
        st = _sample_state()
        st["sealed"]["s2"] = {"env_id": "e3", "fold_id": _fid(st, "s2", 0), "ts": "t"}
        plan, report = replan(st)
        # e3 由装封引入并计入总数；s2 固定不被改派
        self.assertEqual(report["total_styles"], 3)
        self.assertIn("e3", report["used"])
        a = report["assignments"]["s2"]
        self.assertTrue(a["sealed"])
        self.assertEqual((a["env_id"], a["fold_id"]), ("e3", _fid(st, "s2", 0)))
        self.assertIsNone(a["problem"])
        self.assertNotIn("s2", plan)

    def test_sealed_mismatch_after_correction(self):
        st = _sample_state()
        st["sealed"]["s2"] = {"env_id": "e3", "fold_id": _fid(st, "s2", 0), "ts": "t"}
        st["plan"], _ = replan(st)
        # 更正：缩小 e3 窗口，使 s2 折法1 不再满足约束
        st["envelopes"][2]["win"] = [70, 35, 70, 25]
        plan, report = replan(st)
        probs = {m["slip_id"]: m["reason"] for m in report["mismatch"]}
        self.assertIn("s2", probs)
        # 装封记录保留、款式仍计入总数
        self.assertIn("e3", report["used"])
        self.assertTrue(report["assignments"]["s2"]["sealed"])

    def test_sealed_kept_when_slip_deleted(self):
        st = _sample_state()
        st["sealed"]["s2"] = {"env_id": "e3", "fold_id": _fid(st, "s2", 0), "ts": "t"}
        st["plan"], _ = replan(st)
        st["slips"] = [s for s in st["slips"] if s["id"] != "s2"]
        plan, report = replan(st)
        probs = {m["slip_id"]: m["reason"] for m in report["mismatch"]}
        self.assertEqual(probs.get("s2"), "通知单已删除")
        self.assertIn("e3", report["used"])  # 款式仍计入总数

    def test_no_fit_and_withdrawn(self):
        st = _sample_state()
        st["plan"], _ = replan(st)
        # 删除 e1：s4 失去唯一适配 -> 无合适信封；s1/s3 改派 e2 -> 旧安排被调整
        st["envelopes"] = [e for e in st["envelopes"] if e["id"] != "e1"]
        plan, report = replan(st)
        self.assertIn("s4", report["no_fit"])
        self.assertNotIn("s4", plan)
        w = {x["slip_id"]: x["reason"] for x in report["withdrawn"]}
        self.assertEqual(w.get("s4"), "无合适信封，撤下旧安排")
        self.assertEqual(w.get("s1"), "重排后调整：更换款式")
        self.assertEqual(report["total_styles"], 1)  # 只剩 e2 即可覆盖其余
        self.assertEqual(set(report["used"]), {"e2"})

    def test_plan_stable_when_nothing_changes(self):
        st = _sample_state()
        plan1, _ = replan(st)
        st["plan"] = plan1
        plan2, report = replan(st)
        self.assertEqual(plan1, plan2)
        self.assertEqual(report["withdrawn"], [])

    # ---------- 折法身份：删除前面的折法只算改号 ----------

    def test_delete_previous_fold_is_renumber_not_reassignment(self):
        st = _sample_state()
        st["plan"], _ = replan(st)
        was = st["plan"]["s4"]  # e1 / 折法2（下标 1）
        self.assertEqual(was["fold_id"], _fid(st, "s4", 1))
        # 删除 s4 的折法1：原折法2 变成列表中的第 1 项，但 id 不变
        s4 = next(s for s in st["slips"] if s["id"] == "s4")
        s4["folds"].pop(0)
        plan, report = replan(st)
        self.assertEqual(plan["s4"]["env_id"], "e1")
        self.assertEqual(plan["s4"]["fold_id"], was["fold_id"])
        self.assertEqual(plan["s4"]["fold_no"], 1)       # 改号后的当前序号
        self.assertEqual(plan["s4"]["fold_label"], "标准折")
        self.assertEqual(report["withdrawn"], [])         # 改号不算调整

    def test_delete_referenced_fold_is_reported_with_old_number(self):
        st = _sample_state()
        st["plan"], _ = replan(st)
        was = st["plan"]["s4"]  # e1 / 折法2（下标 1）
        s4 = next(s for s in st["slips"] if s["id"] == "s4")
        s4["folds"] = [f for f in s4["folds"] if f["id"] != was["fold_id"]]
        plan, report = replan(st)
        self.assertEqual(report["no_fit"], ["s4", "s5"])
        w = next(x for x in report["withdrawn"] if x["slip_id"] == "s4")
        self.assertEqual(w["reason"], "无合适信封，撤下旧安排")
        self.assertIsNone(w["new"])
        # 原折法已删，但清单仍保留删除前的序号与名称
        self.assertEqual(w["old"]["fold_no"], 2)
        self.assertEqual(w["old"]["fold_label"], "标准折")
        self.assertTrue(w["old"]["fold_removed"])
        self.assertEqual(w["old"]["env_name"], "DL-左窗")

    def test_fold_swap_reports_before_and_after(self):
        env = {"id": "e1", "name": "单窗", "win": [20, 30, 90, 35]}
        fold = {"label": "原折", "addr": [25, 35, 80, 25],
                "internal": [25, 80, 80, 30], "sx": 2, "sy": 2}
        st = {"envelopes": [env], "slips": [{"id": "sx", "name": "单据",
                                             "folds": [dict(fold, id="a"),
                                                       dict(fold, id="b",
                                                            label="新折")]}],
              "sealed": {}, "plan": {}, "report": None}
        st["plan"], _ = replan(st)
        self.assertEqual(st["plan"]["sx"]["fold_id"], "a")
        # 删掉原折法，同一款式改用另一种折法
        st["slips"][0]["folds"] = [f for f in st["slips"][0]["folds"]
                                   if f["id"] != "a"]
        plan, report = replan(st)
        self.assertEqual(plan["sx"]["env_id"], "e1")
        self.assertEqual(plan["sx"]["fold_id"], "b")
        w = report["withdrawn"][0]
        self.assertEqual(w["old"]["env_id"], "e1")
        self.assertEqual(w["old"]["fold_no"], 1)
        self.assertEqual(w["old"]["fold_label"], "原折")
        self.assertTrue(w["old"]["fold_removed"])
        self.assertEqual(w["new"]["env_id"], "e1")
        self.assertEqual(w["new"]["fold_no"], 1)
        self.assertEqual(w["new"]["fold_label"], "新折")
        self.assertEqual(w["reason"], "重排后调整：更换折法")


class MigrationTest(unittest.TestCase):
    LEGACY = {
        "envelopes": [
            {"id": "e1", "name": "DL-左窗", "win": [20, 30, 90, 35]},
            {"id": "e2", "name": "DL-宽窗", "win": [15, 25, 115, 45]},
        ],
        "slips": [
            {"id": "s4", "name": "会议通知", "folds": [
                {"label": "紧边折", "addr": [20, 28, 88, 34],
                 "internal": [20, 70, 88, 40], "sx": 1, "sy": 1},
                {"label": "标准折", "addr": [22, 31, 84, 31],
                 "internal": [22, 66, 84, 36], "sx": 1, "sy": 1},
            ]},
        ],
        "sealed": {"s4": {"env_id": "e1", "fold": 1, "ts": "t"}},
        "plan": {},
        "report": None,
    }

    def test_legacy_indexes_map_through_file_order(self):
        import copy
        st = copy.deepcopy(self.LEGACY)
        migrate_state(st)
        s4 = st["slips"][0]
        ids = [f["id"] for f in s4["folds"]]
        self.assertEqual(st["sealed"]["s4"]["fold_id"], ids[1])
        self.assertEqual(st["sealed"]["s4"]["fold_no"], 2)
        self.assertEqual(st["sealed"]["s4"]["fold_label"], "标准折")
        self.assertEqual(st["schema"], 2)
        self.assertEqual(st["migration"]["fold_index_to_id"], {"s4": ids})
        # 升级后删掉折法1：装封记录仍指标准折，不顶替成紧边折
        s4["folds"].pop(0)
        st["plan"] = {}
        plan, report = replan(st)
        a = report["assignments"]["s4"]
        self.assertTrue(a["sealed"])
        self.assertEqual(a["fold_id"], ids[1])
        self.assertEqual(a["fold_no"], 1)
        self.assertEqual(a["fold_label"], "标准折")
        self.assertIsNone(a["problem"])


if __name__ == "__main__":
    unittest.main()
