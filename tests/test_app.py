"""Flask 路由自测：录入上限、样例排程、装封登记、更正后失配、持久化。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from store import Store


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "state.json")
        self.store = Store(self.db)
        self.app = create_app(self.store)
        self.app.testing = True
        self.c = self.app.test_client()

    # ---------- 上限 ----------

    def test_envelope_limit_22(self):
        for i in range(22):
            self.c.post("/envelopes", data={
                "name": f"E{i}", "win_x": 1, "win_y": 1, "win_w": 10, "win_h": 10})
        self.assertEqual(len(self.store.state["envelopes"]), 22)
        r = self.c.post("/envelopes", data={
            "name": "E23", "win_x": 1, "win_y": 1, "win_w": 10, "win_h": 10},
            follow_redirects=True)
        self.assertEqual(len(self.store.state["envelopes"]), 22)
        self.assertIn("最多 22 款", r.get_data(as_text=True))

    def test_slip_limit_20(self):
        for i in range(20):
            self.c.post("/slips", data={"name": f"S{i}"})
        self.assertEqual(len(self.store.state["slips"]), 20)
        r = self.c.post("/slips", data={"name": "S21"}, follow_redirects=True)
        self.assertEqual(len(self.store.state["slips"]), 20)
        self.assertIn("最多 20 份", r.get_data(as_text=True))

    def test_fold_limit_3(self):
        self.c.post("/slips", data={"name": "S1"})
        sid = self.store.state["slips"][0]["id"]
        fold = {"addr_x": 1, "addr_y": 1, "addr_w": 5, "addr_h": 5,
                "internal_x": 20, "internal_y": 20, "internal_w": 5, "internal_h": 5,
                "sx": 1, "sy": 1}
        for _ in range(3):
            self.c.post(f"/slips/{sid}/folds", data=fold)
        self.assertEqual(len(self.store.state["slips"][0]["folds"]), 3)
        r = self.c.post(f"/slips/{sid}/folds", data=fold, follow_redirects=True)
        self.assertEqual(len(self.store.state["slips"][0]["folds"]), 3)
        self.assertIn("最多 3 种折法", r.get_data(as_text=True))

    def test_invalid_rect_rejected(self):
        r = self.c.post("/envelopes", data={
            "name": "bad", "win_x": 1, "win_y": 1, "win_w": 0, "win_h": 10},
            follow_redirects=True)
        self.assertEqual(len(self.store.state["envelopes"]), 0)
        self.assertIn("必须为正数", r.get_data(as_text=True))

    # ---------- 样例全流程 ----------

    def test_sample_plan_seal_correct_flow(self):
        # 载入样例 -> 最少 2 款
        self.c.post("/sample", follow_redirects=True)
        rep = self.store.state["report"]
        self.assertEqual(rep["total_styles"], 2)
        self.assertEqual(set(rep["used"]), {"e1", "e2"})
        self.assertEqual(rep["no_fit"], ["s5"])
        html = self.c.get("/plan").get_data(as_text=True)
        self.assertIn("没有合适信封", html)
        self.assertIn("催款单", html)

        # 装封 s2 -> e3 折法1：固定且 e3 计入总数 -> 共 3 款
        r = self.c.post("/sealed", data={"slip_id": "s2", "env_id": "e3", "fold": "1"},
                        follow_redirects=True)
        self.assertIn("已登记装封", r.get_data(as_text=True))
        rep = self.store.state["report"]
        self.assertEqual(rep["total_styles"], 3)
        self.assertIn("e3", rep["used"])
        self.assertTrue(rep["assignments"]["s2"]["sealed"])

        # 更正 e3 窗口 -> 原装封失配，记录保留
        self.c.post("/envelopes/e3/update", data={
            "name": "DL-右窗", "win_x": 70, "win_y": 35, "win_w": 70, "win_h": 25},
            follow_redirects=True)
        rep = self.store.state["report"]
        self.assertIn("s2", [m["slip_id"] for m in rep["mismatch"]])
        self.assertIn("s2", self.store.state["sealed"])
        self.assertIn("e3", rep["used"])
        html = self.c.get("/plan").get_data(as_text=True)
        self.assertIn("失配", html)

        # 撤销装封 -> s2 回到待排程，失配消失
        self.c.post("/sealed/s2/delete", follow_redirects=True)
        rep = self.store.state["report"]
        self.assertEqual(rep["mismatch"], [])
        self.assertNotIn("s2", self.store.state["sealed"])

    def test_sealed_rejects_bad_fold(self):
        self.c.post("/sample")
        r = self.c.post("/sealed", data={"slip_id": "s1", "env_id": "e1", "fold": "9"},
                        follow_redirects=True)
        self.assertNotIn("s1", self.store.state["sealed"])
        self.assertIn("折法序号需在", r.get_data(as_text=True))

    def test_sealed_allows_mismatch_combo_with_warning(self):
        self.c.post("/sample")
        # s5 任何折法都不适配 e1，仍允许登记（实际已装封），但应提示失配
        r = self.c.post("/sealed", data={"slip_id": "s5", "env_id": "e1", "fold": "1"},
                        follow_redirects=True)
        self.assertIn("s5", self.store.state["sealed"])
        self.assertIn("不满足滑移约束", r.get_data(as_text=True))
        rep = self.store.state["report"]
        self.assertIn("s5", [m["slip_id"] for m in rep["mismatch"]])

    # ---------- 持久化 ----------

    def test_persistence(self):
        self.c.post("/sample")
        self.c.post("/sealed", data={"slip_id": "s2", "env_id": "e3", "fold": "1"})
        store2 = Store(self.db)
        self.assertEqual(len(store2.state["envelopes"]), 5)
        self.assertEqual(len(store2.state["slips"]), 6)
        self.assertIn("s2", store2.state["sealed"])

    def test_report_survives_restart(self):
        # 删除 e1 产生撤下记录后，模拟重启（新 Store + 新 app），报告应原样保留
        self.c.post("/sample")
        self.c.post("/envelopes/e1/delete")
        withdrawn_before = self.store.state["report"]["withdrawn"]
        self.assertTrue(any(w["slip_id"] == "s4" for w in withdrawn_before))
        app2 = create_app(Store(self.db))
        rep = app2.test_client().get("/plan")
        self.assertIn("撤下", rep.get_data(as_text=True))
        self.assertEqual(self.store.state["report"]["withdrawn"], withdrawn_before)

    def test_pages_render(self):
        self.c.post("/sample")
        r = self.c.get("/")
        self.assertEqual(r.status_code, 302)  # 首页重定向到排程页
        for path in ["/plan", "/envelopes", "/slips", "/slips/s1", "/sealed"]:
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)

    # ---------- 折法删除/改号 ----------

    def _s4(self):
        return next(s for s in self.store.state["slips"] if s["id"] == "s4")

    def test_delete_earlier_fold_not_listed_as_adjustment(self):
        self.c.post("/sample")
        before = self.store.state["plan"]["s4"]
        self.assertEqual(before["fold_no"], 2)
        # 删除 s4 折法1（前面的折法）：原折法2 改号为 1，但安排不变
        self.c.post("/slips/s4/folds/0/delete", follow_redirects=True)
        rep = self.store.state["report"]
        self.assertEqual(rep["withdrawn"], [])
        now = self.store.state["plan"]["s4"]
        self.assertEqual(now["fold_id"], before["fold_id"])
        self.assertEqual(now["fold_no"], 1)
        self.assertEqual(now["fold_label"], "标准折")
        html = self.c.get("/plan").get_data(as_text=True)
        self.assertNotIn("已撤下/调整的旧安排", html)

    def test_delete_referenced_fold_keeps_old_number_in_list(self):
        self.c.post("/sample")
        before = self.store.state["plan"]["s4"]
        self.assertEqual(before["fold_no"], 2)
        # 删除 s4 折法2（当前安排用的折法），只留下无合适信封的折法1
        self.c.post("/slips/s4/folds/1/delete", follow_redirects=True)
        rep = self.store.state["report"]
        w = next(x for x in rep["withdrawn"] if x["slip_id"] == "s4")
        self.assertEqual(w["reason"], "无合适信封，撤下旧安排")
        self.assertIsNone(w["new"])
        self.assertEqual(w["old"]["fold_no"], 2)
        self.assertEqual(w["old"]["fold_label"], "标准折")
        self.assertTrue(w["old"]["fold_removed"])
        html = self.c.get("/plan").get_data(as_text=True)
        self.assertIn("更正前安排", html)
        self.assertIn("折法2（标准折）", html)
        self.assertIn("原折法已删除", html)
        self.assertIn("撤下（无安排）", html)

    def test_actual_fold_change_lists_before_and_after(self):
        self.c.post("/sample")
        # 给「会议通知」补一个同样适配 e1 的折法，固化原安排
        self.c.post("/slips/s4/folds/1/delete", follow_redirects=True)
        self.c.post("/slips/s4/folds", data={
            "label": "备用折", "addr_x": 22, "addr_y": 31, "addr_w": 84,
            "addr_h": 31, "internal_x": 22, "internal_y": 66,
            "internal_w": 84, "internal_h": 36, "sx": 1, "sy": 1,
        })
        before = self.store.state["plan"]["s4"]
        self.assertEqual(before["env_id"], "e1")
        self.assertEqual(before["fold_label"], "备用折")
        # 整体改写这条折法的位置参数，使 e1 不再适配、改由 e2 承接
        self.c.post("/slips/s4/folds/1/update", data={
            "label": "备用折", "addr_x": 30, "addr_y": 32, "addr_w": 84,
            "addr_h": 30, "internal_x": 30, "internal_y": 75,
            "internal_w": 84, "internal_h": 15, "sx": 2, "sy": 2,
        }, follow_redirects=True)
        rep = self.store.state["report"]
        w = next(x for x in rep["withdrawn"] if x["slip_id"] == "s4")
        self.assertEqual(w["old"]["env_id"], "e1")
        self.assertEqual(w["old"]["env_name"], "DL-左窗")
        self.assertEqual(w["old"]["fold_no"], before["fold_no"])
        self.assertEqual(w["old"]["fold_label"], "备用折")
        self.assertNotEqual(w["new"]["env_id"], w["old"]["env_id"])
        self.assertEqual(w["new"]["env_name"], "DL-宽窗")
        self.assertEqual(w["reason"], "重排后调整：更换款式")
        html = self.c.get("/plan").get_data(as_text=True)
        self.assertIn("更正前安排", html)
        self.assertIn("更正后安排", html)
        self.assertIn("更换款式", html)

    def test_same_style_fold_swap_lists_before_and_after(self):
        self.c.post("/sample")
        before = self.store.state["plan"]["s1"]  # e1 / 折法1
        self.assertEqual(before["fold_no"], 1)
        # 先补一个同样适配 e1 的新折法，再删掉原折法：同款式 e1 下换折法
        self.c.post("/slips/s1/folds", data={
            "label": "新折法", "addr_x": 25, "addr_y": 35, "addr_w": 80,
            "addr_h": 25, "internal_x": 25, "internal_y": 80,
            "internal_w": 80, "internal_h": 30, "sx": 2, "sy": 2,
        })
        self.assertEqual(self.store.state["plan"]["s1"]["fold_no"], 1)
        self.c.post("/slips/s1/folds/0/delete")
        rep = self.store.state["report"]
        w = next(x for x in rep["withdrawn"] if x["slip_id"] == "s1")
        self.assertEqual(w["old"]["env_id"], "e1")
        self.assertEqual(w["old"]["fold_no"], 1)
        self.assertEqual(w["old"]["fold_label"], "三折·地址在上")
        self.assertTrue(w["old"]["fold_removed"])
        self.assertEqual(w["new"]["env_id"], "e1")
        self.assertEqual(w["new"]["fold_label"], "新折法")
        self.assertEqual(w["reason"], "重排后调整：更换折法")
        html = self.c.get("/plan").get_data(as_text=True)
        self.assertIn("更换折法", html)

    def test_withdrawn_list_survives_restart(self):
        self.c.post("/sample")
        self.c.post("/slips/s4/folds/1/delete")
        before = self.store.state["report"]["withdrawn"]
        self.assertTrue(before)
        app2 = create_app(Store(self.db))
        html = app2.test_client().get("/plan").get_data(as_text=True)
        self.assertIn("折法2（标准折）", html)
        self.assertIn("撤下（无安排）", html)
        self.assertEqual(self.store.state["report"]["withdrawn"], before)

    # ---------- 旧数据升级 ----------

    def test_legacy_state_migrates_on_load_and_restart(self):
        import json
        legacy = {
            "envelopes": [
                {"id": "e1", "name": "DL-左窗", "win": [20, 30, 90, 35]},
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
        with open(self.db, "w", encoding="utf-8") as f:
            json.dump(legacy, f, ensure_ascii=False)
        store = Store(self.db)
        ids = [f["id"] for f in store.state["slips"][0]["folds"]]
        self.assertEqual(store.state["schema"], 2)
        self.assertEqual(store.state["sealed"]["s4"]["fold_id"], ids[1])
        self.assertEqual(store.state["migration"]["fold_index_to_id"]["s4"], ids)
        app = create_app(store)
        html = app.test_client().get("/plan").get_data(as_text=True)
        self.assertIn("标准折", html)
        # 重启后仍是同一对应关系，装封记录依旧指向折法2的内容
        store2 = Store(self.db)
        self.assertEqual(store2.state["sealed"]["s4"]["fold_id"], ids[1])

    def test_legacy_report_resumes_after_restart(self):
        import json
        # 旧版删除 e1 后落盘的报告：带 fold 下标、没有更正后安排快照
        legacy = {
            "envelopes": [{"id": "e2", "name": "DL-宽窗", "win": [15, 25, 115, 45]}],
            "slips": [{"id": "s4", "name": "会议通知", "folds": [
                {"label": "紧边折", "addr": [20, 28, 88, 34],
                 "internal": [20, 70, 88, 40], "sx": 1, "sy": 1},
                {"label": "标准折", "addr": [22, 31, 84, 31],
                 "internal": [22, 66, 84, 36], "sx": 1, "sy": 1},
            ]}],
            "sealed": {},
            "plan": {},
            "report": {
                "ts": "t", "assignments": {},
                "no_fit": ["s4"], "mismatch": [],
                "withdrawn": [{
                    "slip_id": "s4",
                    "old": {"env_id": "e1", "fold": 1},
                    "reason": "无合适信封，撤下旧安排",
                }],
                "used": {}, "total_styles": 0,
            },
        }
        with open(self.db, "w", encoding="utf-8") as f:
            json.dump(legacy, f, ensure_ascii=False)
        store = Store(self.db)
        w = store.state["report"]["withdrawn"][0]
        self.assertEqual(w["slip_name"], "会议通知")
        self.assertEqual(w["old"]["fold_no"], 2)
        self.assertEqual(w["old"]["fold_label"], "标准折")
        self.assertEqual(w["old"]["env_name"], "")
        self.assertTrue(w["old"]["env_removed"])
        self.assertIsNone(w["new"])
        self.assertIn("migration", store.state)
        # 重启后（新 Store）清单仍在
        app2 = create_app(Store(self.db))
        html = app2.test_client().get("/plan").get_data(as_text=True)
        self.assertIn("撤下", html)
        self.assertIn("折法2（标准折）", html)


if __name__ == "__main__":
    unittest.main()
