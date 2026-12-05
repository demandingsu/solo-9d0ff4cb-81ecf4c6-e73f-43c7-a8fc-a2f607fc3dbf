"""状态持久化：JSON 文件存储，改动后自动重排并落盘。"""

import copy
import json
import os
import threading

from logic import migrate_state, replan

DEFAULT_STATE = {
    "schema": 2,       # 数据版本；旧文件的折法下标在载入时升级为持久 id
    "envelopes": [],   # [{id, name, win:[x,y,w,h]}]
    "slips": [],       # [{id, name, folds:[{id, label, addr, internal, sx, sy}]}]
    "sealed": {},      # slip_id -> {env_id, fold_id, fold_no, fold_label, ts}
    "plan": {},        # slip_id -> {env_id, env_name, fold_id, fold_no, fold_label, slip_name}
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
                # 旧文件没有 schema 字段：按旧版本处理，让 migrate_state
                # 按文件中的折法顺序建立 下标 -> id 对应关系。
                self.state["schema"] = data.get("schema", 1)
                # 再补齐排程/装封/撤下记录中的快照，落盘后重启仍可查看。
                if migrate_state(self.state):
                    self.save()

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
