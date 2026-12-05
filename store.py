"""状态持久化：JSON 文件存储，改动后自动重排并落盘。"""

import copy
import json
import os
import threading

from logic import replan

DEFAULT_STATE = {
    "envelopes": [],   # [{id, name, win:[x,y,w,h]}]
    "slips": [],       # [{id, name, folds:[{label, addr, internal, sx, sy}]}]
    "sealed": {},      # slip_id -> {env_id, fold, ts}
    "plan": {},        # slip_id -> {env_id, fold}（仅未装封）
    "report": None,    # 最近一次排程报告
}


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.state = copy.deepcopy(DEFAULT_STATE)
        self.load()

    def load(self):
        with self.lock:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for k in DEFAULT_STATE:
                    if k in data:
                        self.state[k] = data[k]

    def save(self):
        with self.lock:
            d = os.path.dirname(self.path)
            if d:
                os.makedirs(d, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def update(self, fn):
        """在锁内执行修改 fn(state)，随后自动重排并保存。fn 的返回值原样返回。"""
        with self.lock:
            result = fn(self.state)
            plan, report = replan(self.state)
            self.state["plan"] = plan
            self.state["report"] = report
            self.save()
            return result
