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


if __name__ == "__main__":
    unittest.main()
