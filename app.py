"""文印室开窗信封排程 —— Flask 网页应用。

页面：
  /plan       排程结果（最少款数、逐件安排、失配/无合适信封/撤下记录）
  /envelopes  信封款式录入（最多 22 款）
  /slips      通知单录入（最多 20 份，每份最多 3 种折法）
  /sealed     装封登记（师傅登记已装封的款式与折法，重排时固定）
"""

import math
import os
import uuid
from datetime import datetime

from flask import Flask, abort, flash, redirect, render_template, request, url_for

from logic import fits, new_fold_id
from sample import sample_envelopes, sample_slips
from store import Store

MAX_ENVELOPES = 22
MAX_SLIPS = 20
MAX_FOLDS = 3


def _new_id(state):
    ids = {e["id"] for e in state["envelopes"]} | {s["id"] for s in state["slips"]}
    while True:
        i = uuid.uuid4().hex[:8]
        if i not in ids:
            return i


def _num(form, key, lo, hi, label, positive=False):
    raw = form.get(key, "").strip()
    try:
        v = float(raw)
    except ValueError:
        raise ValueError(f"{label}不是有效数字")
    if not math.isfinite(v):
        raise ValueError(f"{label}不是有效数字")
    if positive and v <= 0:
        raise ValueError(f"{label}必须为正数")
    if not positive and v < lo:
        raise ValueError(f"{label}不能小于 {lo:g}")
    if v > hi:
        raise ValueError(f"{label}不能大于 {hi:g}")
    return v


def _rect(form, prefix, label):
    x = _num(form, f"{prefix}_x", 0, 500, f"{label} x")
    y = _num(form, f"{prefix}_y", 0, 500, f"{label} y")
    w = _num(form, f"{prefix}_w", 0, 500, f"{label}宽", positive=True)
    h = _num(form, f"{prefix}_h", 0, 500, f"{label}高", positive=True)
    return [x, y, w, h]


def _name(form, key, label):
    name = form.get(key, "").strip()
    if not name:
        raise ValueError(f"{label}不能为空")
    if len(name) > 40:
        raise ValueError(f"{label}过长（40 字以内）")
    return name


def _fold_form(form):
    return {
        "label": form.get("label", "").strip()[:40],
        "addr": _rect(form, "addr", "地址栏"),
        "internal": _rect(form, "internal", "内部栏"),
        "sx": _num(form, "sx", 0, 50, "横向最大滑移量"),
        "sy": _num(form, "sy", 0, 50, "纵向最大滑移量"),
    }


def create_app(store):
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY", "printshop-dev-key")

    @app.template_filter("num")
    def num(v):
        try:
            return "%g" % float(v)
        except (TypeError, ValueError):
            return v

    def env_map():
        return {e["id"]: e for e in store.state["envelopes"]}

    def slip_map():
        return {s["id"]: s for s in store.state["slips"]}

    # ---------- 排程 ----------

    @app.route("/")
    def index():
        return redirect(url_for("plan"))

    @app.route("/plan")
    def plan():
        report = store.state.get("report")
        if isinstance(report, dict):
            report.setdefault("assignments", {})
            report.setdefault("withdrawn", [])
            report.setdefault("no_fit", [])
            report.setdefault("mismatch", [])
            report.setdefault("used", {})
            report.setdefault("total_styles", 0)
        return render_template(
            "plan.html", state=store.state, report=report,
            envs=env_map(), slips=slip_map(),
            max_env=MAX_ENVELOPES, max_slips=MAX_SLIPS, max_folds=MAX_FOLDS,
        )

    @app.route("/replan", methods=["POST"])
    def do_replan():
        store.update(lambda st: None)
        flash("已重新排程", "ok")
        return redirect(url_for("plan"))

    @app.route("/sample", methods=["POST"])
    def load_sample():
        def op(st):
            st["envelopes"] = sample_envelopes()
            st["slips"] = sample_slips()
            st["sealed"] = {}
            st["plan"] = {}
        store.update(op)
        flash("已载入样例数据（5 款信封、6 份通知单）", "ok")
        return redirect(url_for("plan"))

    @app.route("/clear", methods=["POST"])
    def clear():
        def op(st):
            st["envelopes"] = []
            st["slips"] = []
            st["sealed"] = {}
            st["plan"] = {}
        store.update(op)
        flash("已清空全部数据", "ok")
        return redirect(url_for("plan"))

    # ---------- 信封款式 ----------

    @app.route("/envelopes")
    def envelopes():
        return render_template("envelopes.html", state=store.state, max_env=MAX_ENVELOPES)

    @app.route("/envelopes", methods=["POST"])
    def envelope_add():
        try:
            name = _name(request.form, "name", "款式名称")
            win = _rect(request.form, "win", "窗口")

            def op(st):
                if len(st["envelopes"]) >= MAX_ENVELOPES:
                    raise ValueError(f"信封款式最多 {MAX_ENVELOPES} 款")
                st["envelopes"].append({"id": _new_id(st), "name": name, "win": win})
            store.update(op)
            flash(f"已添加信封款式「{name}」", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("envelopes"))

    @app.route("/envelopes/<eid>/update", methods=["POST"])
    def envelope_update(eid):
        try:
            name = _name(request.form, "name", "款式名称")
            win = _rect(request.form, "win", "窗口")

            def op(st):
                e = next((x for x in st["envelopes"] if x["id"] == eid), None)
                if e is None:
                    raise ValueError("款式不存在")
                e["name"] = name
                e["win"] = win
            store.update(op)
            flash("已保存款式修改", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("envelopes"))

    @app.route("/envelopes/<eid>/delete", methods=["POST"])
    def envelope_delete(eid):
        def op(st):
            st["envelopes"] = [e for e in st["envelopes"] if e["id"] != eid]
        store.update(op)
        flash("已删除款式；相关装封记录保留并标记失配", "ok")
        return redirect(url_for("envelopes"))

    # ---------- 通知单 ----------

    @app.route("/slips")
    def slips():
        return render_template("slips.html", state=store.state, max_slips=MAX_SLIPS,
                               max_folds=MAX_FOLDS)

    @app.route("/slips", methods=["POST"])
    def slip_add():
        try:
            name = _name(request.form, "name", "通知单名称")

            def op(st):
                if len(st["slips"]) >= MAX_SLIPS:
                    raise ValueError(f"通知单最多 {MAX_SLIPS} 份")
                st["slips"].append({"id": _new_id(st), "name": name, "folds": []})
            store.update(op)
            flash(f"已添加通知单「{name}」，请在详情页录入折法", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("slips"))

    @app.route("/slips/<sid>")
    def slip_detail(sid):
        s = slip_map().get(sid)
        if s is None:
            abort(404)
        envs = store.state["envelopes"]
        fit = [[e["name"] for e in envs if fits(e, f)] for f in s["folds"]]
        return render_template("slip_detail.html", s=s, sid=sid, fit=fit,
                               max_folds=MAX_FOLDS)

    @app.route("/slips/<sid>/update", methods=["POST"])
    def slip_update(sid):
        try:
            name = _name(request.form, "name", "通知单名称")

            def op(st):
                s = next((x for x in st["slips"] if x["id"] == sid), None)
                if s is None:
                    raise ValueError("通知单不存在")
                s["name"] = name
            store.update(op)
            flash("已保存通知单名称", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("slip_detail", sid=sid))

    @app.route("/slips/<sid>/delete", methods=["POST"])
    def slip_delete(sid):
        def op(st):
            st["slips"] = [s for s in st["slips"] if s["id"] != sid]
            # 装封记录保留（排程页会标记"通知单已删除"）
        store.update(op)
        flash("已删除通知单；其装封记录保留", "ok")
        return redirect(url_for("slips"))

    @app.route("/slips/<sid>/folds", methods=["POST"])
    def fold_add(sid):
        try:
            fold = _fold_form(request.form)

            def op(st):
                s = next((x for x in st["slips"] if x["id"] == sid), None)
                if s is None:
                    raise ValueError("通知单不存在")
                if len(s["folds"]) >= MAX_FOLDS:
                    raise ValueError(f"每份通知单最多 {MAX_FOLDS} 种折法")
                if not fold["label"]:
                    fold["label"] = f"折法{len(s['folds']) + 1}"
                fold["id"] = new_fold_id(st)
                s["folds"].append(fold)
            store.update(op)
            flash("已添加折法", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("slip_detail", sid=sid))

    @app.route("/slips/<sid>/folds/<int:idx>/update", methods=["POST"])
    def fold_update(sid, idx):
        try:
            fold = _fold_form(request.form)

            def op(st):
                s = next((x for x in st["slips"] if x["id"] == sid), None)
                if s is None or not (0 <= idx < len(s["folds"])):
                    raise ValueError("折法不存在")
                if not fold["label"]:
                    fold["label"] = f"折法{idx + 1}"
                fold["id"] = s["folds"][idx].get("id") or new_fold_id(st)
                s["folds"][idx] = fold
            store.update(op)
            flash("已保存折法", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("slip_detail", sid=sid))

    @app.route("/slips/<sid>/folds/<int:idx>/delete", methods=["POST"])
    def fold_delete(sid, idx):
        def op(st):
            s = next((x for x in st["slips"] if x["id"] == sid), None)
            if s is not None and 0 <= idx < len(s["folds"]):
                s["folds"].pop(idx)
        store.update(op)
        flash("已删除折法；引用它的装封记录会标记失配", "ok")
        return redirect(url_for("slip_detail", sid=sid))

    # ---------- 装封登记 ----------

    @app.route("/sealed")
    def sealed():
        report = store.state.get("report") or {}
        assigns = report.get("assignments", {})
        envs = env_map()
        slips = slip_map()
        unsealed = []
        for s in store.state["slips"]:
            if s["id"] in store.state["sealed"]:
                continue
            a = assigns.get(s["id"])
            hint = None
            if a and a.get("env_id") in envs:
                hint = {"env_id": a["env_id"],
                        "env_name": envs[a["env_id"]]["name"],
                        "fold_no": a.get("fold_no"),
                        "fold_label": a.get("fold_label", "")}
            unsealed.append({"slip": s, "hint": hint})
        records = []
        for sid, rec in store.state["sealed"].items():
            records.append({
                "slip_id": sid,
                "slip_name": slips[sid]["name"] if sid in slips else "（通知单已删除）",
                "env_name": envs[rec["env_id"]]["name"] if rec["env_id"] in envs else "（款式已删除）",
                "fold_no": assigns.get(sid, {}).get("fold_no"),
                "fold_label": rec.get("fold_label", ""),
                "problem": assigns.get(sid, {}).get("problem"),
                "ts": rec.get("ts", ""),
            })
        return render_template("sealed.html", unsealed=unsealed, records=records,
                               envelopes=store.state["envelopes"])

    @app.route("/sealed", methods=["POST"])
    def sealed_add():
        try:
            sid = request.form.get("slip_id", "")
            eid = request.form.get("env_id", "")
            raw_fold = request.form.get("fold", "")
            try:
                fold_no = int(raw_fold)
            except ValueError:
                raise ValueError("折法序号不是有效数字")
            ts = datetime.now().isoformat(timespec="seconds")

            def op(st):
                s = next((x for x in st["slips"] if x["id"] == sid), None)
                if s is None:
                    raise ValueError("通知单不存在")
                if sid in st["sealed"]:
                    raise ValueError("该通知单已有装封记录")
                if not any(e["id"] == eid for e in st["envelopes"]):
                    raise ValueError("信封款式不存在")
                if not (1 <= fold_no <= len(s["folds"])):
                    raise ValueError(f"折法序号需在 1~{len(s['folds'])} 之间")
                fold = s["folds"][fold_no - 1]
                st["sealed"][sid] = {
                    "env_id": eid, "fold_id": fold.get("id"),
                    "fold_no": fold_no, "fold_label": fold.get("label", ""),
                    "ts": ts,
                }
                return s
            s = store.update(op)
            env = env_map()[eid]
            if not fits(env, s["folds"][fold_no - 1]):
                flash("已登记。注意：该组合当前不满足滑移约束，排程页已标记失配", "err")
            else:
                flash(f"已登记装封：{s['name']} → {env['name']} / 折法{fold_no}", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("sealed"))

    @app.route("/sealed/<sid>/delete", methods=["POST"])
    def sealed_delete(sid):
        def op(st):
            st["sealed"].pop(sid, None)
        store.update(op)
        flash("已撤销该装封记录，通知单回到待排程", "ok")
        return redirect(url_for("sealed"))

    # 启动时若没有排程报告（新数据目录）则先排一次；
    # 已有报告则原样展示（保留上次更正产生的撤下/失配记录）
    if store.state.get("report") is None:
        store.update(lambda st: None)
    return app


def _default_store():
    data_dir = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
    return Store(os.path.join(data_dir, "state.json"))


app = create_app(_default_store())

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
