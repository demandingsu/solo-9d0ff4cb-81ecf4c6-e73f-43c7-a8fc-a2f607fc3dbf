"""核心逻辑：滑移约束校验 + 最少信封款式排程。

坐标系：信封面左上角为原点，x 向右、y 向下，单位 mm。
所有矩形均为 [x, y, w, h]（左上角坐标 + 宽高）。

约束模型：信纸在信封内可发生滑移，水平偏移量 |dx| <= sx、垂直 |dy| <= sy。
对某信封（窗口 W）与某折法（地址栏 A、内部栏 I、滑移量 sx/sy）：
  1) 地址栏始终全露：任意允许滑移下 A 平移后仍含于 W。
     最不利情况在四角，等价于 A 四边各向外扩 (sx, sy) 后仍含于 W。
  2) 内部栏始终被遮住：任意允许滑移下 I 平移后与 W 不相交。
     等价于 I 四边各向外扩 (sx, sy) 后与 W 仍不相交（边缘相接不算相交）。
"""

from datetime import datetime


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


def replan(state):
    """根据当前数据重排。返回 (plan, report)。

    - 已装封信件固定其登记的款式与折法，款式计入总数；
      若更正后登记组合失效（款式/折法被删、约束不再满足），标记失配但仍保留记录。
    - 未装封通知单在剩余可覆盖范围内求最少新增款数；
      无合适信封的列入 no_fit；旧安排被替换或撤下的列入 withdrawn。
    """
    envs = state["envelopes"]
    slips = state["slips"]
    sealed = state["sealed"]
    env_by_id = {e["id"]: e for e in envs}
    slip_by_id = {s["id"]: s for s in slips}
    old_plan = state.get("plan") or {}

    assignments = {}
    mismatch = []
    sealed_styles = set()

    # 1) 已装封：固定并校验
    for sid, rec in sealed.items():
        env = env_by_id.get(rec.get("env_id"))
        slip = slip_by_id.get(sid)
        fold_idx = rec.get("fold")
        problem = None
        if slip is None:
            problem = "通知单已删除"
        elif env is None:
            problem = "信封款式已删除"
        elif not isinstance(fold_idx, int) or not (0 <= fold_idx < len(slip["folds"])):
            problem = "登记的折法已删除"
        elif not fits(env, slip["folds"][fold_idx]):
            problem = "更正后滑移约束不再满足"
        if env is not None:
            sealed_styles.add(env["id"])
        assignments[sid] = {
            "env_id": rec.get("env_id"),
            "fold": fold_idx,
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

    # 4) 逐件指派：优先沿用旧安排（仍有效时），否则按款式录入顺序取首个可用折法
    new_plan = {}
    for s in todo:
        sid = s["id"]
        if sid in no_fit:
            continue
        old = old_plan.get(sid)
        if old and old.get("env_id") in chosen:
            oks = fold_ok.get((sid, old["env_id"]))
            if oks and old.get("fold") in oks:
                new_plan[sid] = {"env_id": old["env_id"], "fold": old["fold"]}
                assignments[sid] = {
                    "env_id": old["env_id"], "fold": old["fold"],
                    "sealed": False, "problem": None,
                }
                continue
        for e in envs:
            oks = fold_ok.get((sid, e["id"]))
            if oks and e["id"] in chosen:
                new_plan[sid] = {"env_id": e["id"], "fold": oks[0]}
                assignments[sid] = {
                    "env_id": e["id"], "fold": oks[0],
                    "sealed": False, "problem": None,
                }
                break

    # 5) 旧安排的撤下/调整记录（装封记录始终保留，不算撤下）
    withdrawn = []
    for sid, old in old_plan.items():
        if sid in sealed:
            continue
        new = new_plan.get(sid)
        if new is None:
            reason = "通知单已删除" if sid not in slip_by_id else "无合适信封，撤下旧安排"
            withdrawn.append({"slip_id": sid, "old": old, "reason": reason})
        elif new["env_id"] != old.get("env_id") or new["fold"] != old.get("fold"):
            withdrawn.append({"slip_id": sid, "old": old, "reason": "重排后调整"})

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
