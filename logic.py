"""核心逻辑：滑移约束校验 + 最少信封款式排程。

坐标系：信封面左上角为原点，x 向右、y 向下，单位 mm。
所有矩形均为 [x, y, w, h]（左上角坐标 + 宽高）。

约束模型：信纸在信封内可发生滑移，水平偏移量 |dx| <= sx、垂直 |dy| <= sy。
对某信封（窗口 W）与某折法（地址栏 A、内部栏 I、滑移量 sx/sy）：
  1) 地址栏始终全露：任意允许滑移下 A 平移后仍含于 W。
     最不利情况在四角，等价于 A 四边各向外扩 (sx, sy) 后仍含于 W。
  2) 内部栏始终被遮住：任意允许滑移下 I 平移后与 W 不相交。
     等价于 I 四边各向外扩 (sx, sy) 后与 W 仍不相交（边缘相接不算相交）。

折法身份：
  折法在列表中会因删除前面的折法而改号。排程、装封、撤下清单都不能再以列表
  下标作为身份，否则"改号"会被误当作"改配"。每个折法带一个持久的 ``id``；
  旧数据在首次载入时按当时文件里的顺序建立 ``下标 -> id`` 对应关系，转为 id
  引用后再保存。清单同时保留更正前的序号与名称快照，因此原折法即使已删除，
  也能与更正后的安排逐项对照。
"""

import uuid
from datetime import datetime

SCHEMA_VERSION = 2


def _expand(rect):
    x, y, w, h = rect
    return x, y, x + w, y + h


def fits(env, fold):
    """某折法在某信封上，在允许滑移量内是否始终满足约束。"""
    wx1, wy1, wx2, wy2 = _expand(env["win"])
    ax1, ay1, ax2, ay2 = _expand(fold["addr"])
    ix1, iy1, ix2, iy2 = _expand(fold["internal"])
    sx = float(fold["sx"])
    sy = float(fold["sy"])
    # 1) 地址栏在最不利滑移下仍完整落在窗口内
    if ax1 - sx < wx1 or ax2 + sx > wx2 or ay1 - sy < wy1 or ay2 + sy > wy2:
        return False
    # 2) 内部栏膨胀后与窗口仍不相交（相接视为被遮住）
    ex1, ey1, ex2, ey2 = ix1 - sx, iy1 - sy, ix2 + sx, iy2 + sy
    return ex2 <= wx1 or ex1 >= wx2 or ey2 <= wy1 or ey1 >= wy2


def _popcount(x):
    return bin(x).count("1")


def min_cover(style_masks, free_styles, target):
    """最小新增款数集合覆盖。

    style_masks: {信封id: 该信封可承接的通知单位掩码}
    free_styles: 已装封使用、已计入总数的款式（再用不增加款数）
    target:      需要覆盖的通知单位集合
    返回选中的信封 id 集合（含用到的免费款式）；target 中每位均可覆盖时必有解。
    """
    chosen = set()
    covered = 0
    for eid in free_styles:
        m = style_masks.get(eid, 0)
        if m & target:
            chosen.add(eid)
            covered |= m
    rest_target = target & ~covered
    if rest_target == 0:
        return chosen

    # 候选：非免费且能覆盖剩余目标的款式；去掉被包含的（成本相同，掩码小的无用）
    items = []
    for eid, m in style_masks.items():
        if eid in free_styles:
            continue
        mm = m & rest_target
        if mm:
            items.append((eid, mm))
    items.sort(key=lambda t: -_popcount(t[1]))
    filtered = []
    for eid, m in items:
        if any(m | om == om for _, om in filtered):  # m 被已有掩码包含
            continue
        filtered.append((eid, m))
    items = filtered
    n = len(items)

    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] | items[i][1]

    best = {"k": None, "pick": None}

    # 贪心先求一个上界
    cov = 0
    pick = []
    while True:
        rem = rest_target & ~cov
        if not rem:
            break
        g, bi = max((_popcount(m & rem), i) for i, (_, m) in enumerate(items))
        if g == 0:
            break
        pick.append(bi)
        cov |= items[bi][1]
    if not (rest_target & ~cov):
        best["k"] = len(pick)
        best["pick"] = list(pick)

    def dfs(i, cov, cnt, pick):
        rem = rest_target & ~cov
        if not rem:
            if best["k"] is None or cnt < best["k"]:
                best["k"] = cnt
                best["pick"] = pick.copy()
            return
        if i == n:
            return
        if best["k"] is not None and cnt >= best["k"]:
            return
        if rem & ~suffix[i]:  # 剩余款式全用上也盖不住
            return
        maxgain = 0
        for j in range(i, n):
            g = _popcount(items[j][1] & rem)
            if g > maxgain:
                maxgain = g
        if maxgain == 0:
            return
        lb = cnt + -(-_popcount(rem) // maxgain)  # 下界：每张最多盖 maxgain 位
        if best["k"] is not None and lb >= best["k"]:
            return
        if items[i][1] & rem:
            pick.append(i)
            dfs(i + 1, cov | items[i][1], cnt + 1, pick)
            pick.pop()
        dfs(i + 1, cov, cnt, pick)

    dfs(0, 0, 0, [])
    if best["pick"] is None:
        return None  # 不应发生：target 只含可覆盖的通知单
    chosen |= {items[i][0] for i in best["pick"]}
    return chosen


# ---------- 折法身份 ----------


def _used_fold_ids(state):
    used = set()
    for s in state.get("slips", []):
        for f in s.get("folds", []):
            fid = f.get("id")
            if fid:
                used.add(fid)
    return used


def new_fold_id(state):
    """生成一个在全部通知单中都不重复的折法 id。"""
    used = _used_fold_ids(state)
    while True:
        fid = uuid.uuid4().hex[:8]
        if fid not in used:
            return fid


def fold_index(slip, fold_id):
    """按稳定 id 在当前折法列表中定位；已删除时返回 None。"""
    if slip is None or not fold_id:
        return None
    for i, f in enumerate(slip.get("folds", [])):
        if f.get("id") == fold_id:
            return i
    return None


def _ref_index(ref):
    """旧引用里的列表下标：plan/sealed 的 fold 为 0 起，fold_no 为 1 起。"""
    if isinstance(ref.get("fold"), int):
        return ref["fold"]
    if isinstance(ref.get("fold_no"), int):
        return ref["fold_no"] - 1
    return None


def _fill_ref(ref, slip, ids, env_by_id, with_status=False):
    """把一条旧的下标引用就地补成 id 引用，并补齐当时的快照。返回是否有改动。"""
    changed = False
    idx = _ref_index(ref)
    if "fold" in ref:
        del ref["fold"]
        changed = True
    if not ref.get("fold_id"):
        if idx is not None and 0 <= idx < len(ids):
            ref["fold_id"] = ids[idx]
        elif "fold_id" not in ref:
            ref["fold_id"] = None
        changed = True
    if "fold_no" not in ref or "fold_label" not in ref:
        cur = fold_index(slip, ref.get("fold_id")) if slip else None
        if cur is None and idx is not None and 0 <= idx < len(ids):
            cur = idx
        if cur is not None and slip is not None:
            ref.setdefault("fold_no", cur + 1)
            ref.setdefault("fold_label", slip["folds"][cur].get("label", ""))
        else:
            ref.setdefault("fold_no", None)
            ref.setdefault("fold_label", "")
        changed = True
    if "env_name" not in ref:
        e = env_by_id.get(ref.get("env_id"))
        ref["env_name"] = e["name"] if e else ""
        changed = True
    if with_status and "env_removed" not in ref:
        ref["env_removed"] = ref.get("env_id") not in env_by_id
        changed = True
    if slip is not None and "slip_name" not in ref:
        ref["slip_name"] = slip.get("name", "")
        changed = True
    return changed


def migrate_state(state):
    """就地升级状态，返回是否有改动。

    兼容旧格式（无 schema / 折法无 id / 排程与装封用 ``fold`` 下标）：
    先按**当前文件里的折法顺序**为每个折法分配持久 id，再把旧下标按这个
    对应关系换算成 id。之后删除前面的折法不会再让后面的折法"顶替"身份。
    """
    changed = False
    old_schema = state.get("schema")
    state.setdefault("envelopes", [])
    state.setdefault("slips", [])
    state.setdefault("sealed", {})
    state.setdefault("plan", {})
    state.setdefault("report", None)

    env_by_id = {e["id"]: e for e in state["envelopes"]}
    slip_by_id = {s["id"]: s for s in state["slips"]}

    used = set()
    index_maps = {}
    for s in state["slips"]:
        folds = s.setdefault("folds", [])
        ids = []
        for f in folds:
            fid = f.get("id")
            if not fid or fid in used:
                fid = uuid.uuid4().hex[:8]
                while fid in used:
                    fid = uuid.uuid4().hex[:8]
                f["id"] = fid
                changed = True
            used.add(fid)
            ids.append(fid)
        index_maps[s["id"]] = ids

    for sid, ref in (state.get("plan") or {}).items():
        if isinstance(ref, dict):
            changed |= _fill_ref(ref, slip_by_id.get(sid), index_maps.get(sid, []),
                                 env_by_id)
    for sid, rec in (state.get("sealed") or {}).items():
        if isinstance(rec, dict):
            changed |= _fill_ref(rec, slip_by_id.get(sid), index_maps.get(sid, []),
                                 env_by_id)

    # 旧报告也补齐为新结构，重启后仍能原样展示撤下清单。
    report = state.get("report")
    if isinstance(report, dict):
        for sid, a in (report.get("assignments") or {}).items():
            if isinstance(a, dict):
                changed |= _fill_ref(a, slip_by_id.get(sid), index_maps.get(sid, []),
                                     env_by_id)
        for w in report.get("withdrawn") or []:
            if not isinstance(w, dict):
                continue
            old = w.get("old")
            if isinstance(old, dict):
                changed |= _fill_ref(old, slip_by_id.get(w.get("slip_id")),
                                     index_maps.get(w.get("slip_id"), []), env_by_id,
                                     with_status=True)
            if "new" not in w:
                # 旧报告只记了原因、没记更正后的安排；若这次是"调整"，
                # 文件里落盘的 plan 就是更正后的安排，按当时的下标对应关系接续。
                sid = w.get("slip_id")
                new = None
                p = state["plan"].get(sid)
                if "调整" in str(w.get("reason", "")) and isinstance(p, dict):
                    new = dict(p)
                    new["env_removed"] = new.get("env_id") not in env_by_id
                    new["fold_removed"] = fold_index(
                        slip_by_id.get(sid), new.get("fold_id")) is None
                w["new"] = new
                changed = True
            if "slip_name" not in w:
                slip = slip_by_id.get(w.get("slip_id"))
                old = w.get("old") if isinstance(w.get("old"), dict) else {}
                w["slip_name"] = (slip.get("name") if slip else
                                  old.get("slip_name") or w.get("slip_id", ""))
                changed = True

    if old_schema != SCHEMA_VERSION:
        state["schema"] = SCHEMA_VERSION
        changed = True
        # 明确记录升级时文件里的下标对应关系，便于追溯旧序号。
        # 全新的空状态不记迁移日志；旧数据（无论是否带 schema）都记录。
        if state["slips"] or state["sealed"] or state["plan"]:
            state["migration"] = {
                "from_schema": old_schema,
                "ts": datetime.now().isoformat(timespec="seconds"),
                "fold_index_to_id": {sid: list(ids)
                                     for sid, ids in index_maps.items()},
            }
    return changed


# ---------- 排程 ----------


def _snapshot(slip, idx):
    """某个折法在当前位置的完整快照（序号从 1 起）。"""
    if slip is None or idx is None or not (0 <= idx < len(slip["folds"])):
        return {"fold_id": None, "fold_no": None, "fold_label": ""}
    f = slip["folds"][idx]
    return {"fold_id": f.get("id"), "fold_no": idx + 1,
            "fold_label": f.get("label", "")}


def _arrangement(env, slip, idx):
    snap = _snapshot(slip, idx)
    return {
        "env_id": env["id"] if env else None,
        "env_name": env["name"] if env else "",
        **snap,
    }


def _old_arrangement(old, slip, env_by_id, slip_by_id, sid):
    """旧安排：优先用旧排程保存的更正前快照，缺失时再从当前数据补。"""
    old = old or {}
    env_id = old.get("env_id")
    env = env_by_id.get(env_id)
    fid = old.get("fold_id")
    cur = fold_index(slip, fid) if slip else None
    snap = _snapshot(slip, cur) if cur is not None else {}
    return {
        "env_id": env_id,
        "env_name": old.get("env_name") or (env["name"] if env else ""),
        "fold_id": fid,
        "fold_no": old.get("fold_no", snap.get("fold_no")),
        "fold_label": old.get("fold_label", snap.get("fold_label", "")),
        "fold_removed": (slip is not None and (fid is None or cur is None)),
        "env_removed": env is None,
    }


def replan(state):
    """根据当前数据重排。返回 (plan, report)。

    - 折法一律用稳定 id 引用。只要原信封款式仍在选用、原折法也仍可用，
      就沿用原折法；删除前面的折法导致的改号不算调整。
    - 已装封信件固定其登记的款式与折法，款式计入总数；
      若更正后登记组合失效（款式/折法被删、约束不再满足），标记失配但仍保留记录。
    - 未装封通知单在剩余可覆盖范围内求最少新增款数；
      无合适信封的列入 no_fit；旧安排被替换或撤下的列入 withdrawn，
      并同时给出更正前/后安排。
    """
    migrate_state(state)

    envs = state["envelopes"]
    slips = state["slips"]
    sealed = state["sealed"]
    env_by_id = {e["id"]: e for e in envs}
    slip_by_id = {s["id"]: s for s in slips}
    old_plan = state.get("plan") or {}

    assignments = {}
    mismatch = []
    sealed_styles = set()

    # 1) 已装封：固定并校验。折法按 id 定位，前面的折法被删也不会换指。
    for sid, rec in sealed.items():
        env = env_by_id.get(rec.get("env_id"))
        slip = slip_by_id.get(sid)
        fid = rec.get("fold_id")
        idx = fold_index(slip, fid)
        problem = None
        if slip is None:
            problem = "通知单已删除"
        elif env is None:
            problem = "信封款式已删除"
        elif idx is None:
            problem = "登记的折法已删除"
        elif not fits(env, slip["folds"][idx]):
            problem = "更正后滑移约束不再满足"
        if env is not None:
            sealed_styles.add(env["id"])

        snap = _snapshot(slip, idx) if idx is not None else {}
        assignments[sid] = {
            "env_id": rec.get("env_id"),
            "env_name": env["name"] if env else rec.get("env_name", ""),
            "fold_id": fid,
            "fold_no": snap.get("fold_no", rec.get("fold_no")),
            "fold_label": snap.get("fold_label", rec.get("fold_label", "")),
            "fold_removed": idx is None,
            "sealed": True,
            "problem": problem,
        }
        if problem:
            mismatch.append({"slip_id": sid, "reason": problem})

    # 2) 未装封：计算每个（通知单, 信封）可用的折法
    todo = [s for s in slips if s["id"] not in sealed]
    index = {s["id"]: i for i, s in enumerate(todo)}
    fold_ok = {}       # (slip_id, env_id) -> [可用折法下标]
    style_masks = {}   # env_id -> 可承接通知单位掩码
    for s in todo:
        for e in envs:
            oks = [i for i, f in enumerate(s["folds"]) if fits(e, f)]
            if oks:
                fold_ok[(s["id"], e["id"])] = oks
                style_masks[e["id"]] = style_masks.get(e["id"], 0) | (1 << index[s["id"]])

    target = 0
    no_fit = []
    for s in todo:
        bit = 1 << index[s["id"]]
        if any(style_masks.get(e["id"], 0) & bit for e in envs):
            target |= bit
        else:
            no_fit.append(s["id"])

    # 3) 最少款数覆盖（已装封款式免费用）
    chosen = min_cover(style_masks, sealed_styles, target) or set()
    chosen |= sealed_styles

    # 4) 逐件指派：原款式+原折法都可用则原样沿用（改号不算调整）；
    #    否则尽量少改：先留在原款式，再试把原折法用到仍选用的款式。
    new_plan = {}
    for s in todo:
        sid = s["id"]
        if sid in no_fit:
            continue
        old = old_plan.get(sid) or {}
        old_env = old.get("env_id")
        old_idx = fold_index(s, old.get("fold_id"))
        pick_env = None
        pick_idx = None

        if old_env in chosen:
            oks = fold_ok.get((sid, old_env), [])
            if old_idx is not None and old_idx in oks:
                pick_env, pick_idx = old_env, old_idx
            elif oks:
                # 款式不变，折法换用同款式的另一种
                pick_env, pick_idx = old_env, oks[0]

        if pick_env is None and old_idx is not None:
            for e in envs:
                if e["id"] in chosen and old_idx in fold_ok.get((sid, e["id"]), []):
                    pick_env, pick_idx = e["id"], old_idx
                    break

        if pick_env is None:
            for e in envs:
                oks = fold_ok.get((sid, e["id"]))
                if oks and e["id"] in chosen:
                    pick_env, pick_idx = e["id"], oks[0]
                    break

        if pick_env is None:  # 理论上 target 已保证可覆盖
            no_fit.append(sid)
            continue

        e = env_by_id[pick_env]
        entry = {**_arrangement(e, s, pick_idx), "slip_name": s["name"]}
        new_plan[sid] = entry
        assignments[sid] = {
            **entry,
            "fold_removed": False,
            "sealed": False,
            "problem": None,
        }

    # 5) 旧安排的撤下/调整记录（装封记录始终保留，不算撤下）
    withdrawn = []
    for sid, old in old_plan.items():
        if sid in sealed:
            continue
        new = new_plan.get(sid)
        slip = slip_by_id.get(sid)
        old_arr = _old_arrangement(old, slip, env_by_id, slip_by_id, sid)
        if new is None:
            reason = ("通知单已删除，撤下旧安排" if sid not in slip_by_id
                      else "无合适信封，撤下旧安排")
            withdrawn.append({
                "slip_id": sid,
                "slip_name": old.get("slip_name") or (slip["name"] if slip else sid),
                "old": old_arr,
                "new": None,
                "reason": reason,
            })
        elif (new["env_id"] != old.get("env_id")
              or new.get("fold_id") != old.get("fold_id")):
            env_chg = new["env_id"] != old.get("env_id")
            fold_chg = new.get("fold_id") != old.get("fold_id")
            if env_chg and fold_chg:
                what = "更换款式与折法"
            elif env_chg:
                what = "更换款式"
            else:
                what = "更换折法"
            withdrawn.append({
                "slip_id": sid,
                "slip_name": old.get("slip_name") or (slip["name"] if slip else sid),
                "old": old_arr,
                "new": {**new, "fold_removed": False, "env_removed": False},
                "reason": "重排后调整：" + what,
            })

    # 6) 款式使用统计（已装封款式即使失配也计入总数）
    used = {}
    for a in assignments.values():
        eid = a["env_id"]
        if eid in env_by_id:
            u = used.setdefault(eid, {"count": 0, "sealed": 0})
            u["count"] += 1
            if a["sealed"]:
                u["sealed"] += 1

    report = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "assignments": assignments,
        "no_fit": no_fit,
        "mismatch": mismatch,
        "withdrawn": withdrawn,
        "used": used,
        "total_styles": len(used),
    }
    return new_plan, report
