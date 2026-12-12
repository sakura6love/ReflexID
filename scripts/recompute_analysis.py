"""复用已有预测重新汇总 + 线上复核/离线错误分离（不重跑实验）。

- 识别结果按 **确认后的 object_role**(package/body/unknown) 重新分组；不再用旧 region_type 称机身/包装。
- 线上复核(online_review)：仅用图像/候选/分数/固定规则，**不含真值**。
    字符结果冲突 = 存在 >=2 个不同非空 SN 候选且其分数接近(<0.05)。
    方向不确定但字符串一致 = 非空候选同一 SN 但 top2 分数接近 -> 记录 dir_uncertain_consistent（不算字符冲突）。
- 离线(offline)：需真值，"选中方向错但其他方向命中" 单列，**不并入 online_review**。
"""
import csv
import glob
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, os.getcwd())

CONFLICT_GAP = 0.05
WORK = "dataset/annotation_work.csv"
DIR_RECORD = "dataset/eval_device1/dir_record/dir_record.json"


def _role_map() -> dict:
    rows = list(csv.DictReader(open(WORK, encoding="utf-8")))
    return {r["sample_id"]: (r.get("object_role") or "unknown") for r in rows}


def _latest_dir_corrected() -> dict:
    files = sorted(glob.glob("dataset/eval_device1/dir_corrected/run_*/summary.json"))
    if not files:
        return {}
    return json.load(open(files[-1], encoding="utf-8"))


def _grp(recs):
    n = len(recs)
    ex = sum(1 for r in recs if r["exact"])
    ed = sum(r["edit_distance"] for r in recs)
    ch = sum(len(r["true_sn"]) for r in recs)
    return {"n": n, "exact": ex, "accuracy": ex / n if n else 0.0,
            "cer": ed / ch if ch else 0.0}


def main():
    roles = _role_map()
    out = {"review_split": {}, "by_object_role": {}, "by_legacy_region_type": {}}

    # (1) 线上/离线分离（来自 dir_record）
    dr = json.load(open(DIR_RECORD, encoding="utf-8"))["records"]
    online_review = 0
    dir_uncertain_consistent = 0
    offline_selection_error = 0
    detail = []
    for r in dr:
        angs = r["angles"]
        nonempty = [(a, angs[a]["predicted"], angs[a]["score"])
                    for a in ("0", "90", "180", "270") if angs[a]["predicted"]]
        preds = {p for _, p, _ in nonempty}
        scores = sorted((s for _, _, s in nonempty), reverse=True)
        char_conflict = len(preds) > 1 and len(scores) > 1 and (scores[0] - scores[1]) < CONFLICT_GAP
        same_str_uncertain = (len(preds) == 1 and len(scores) > 1
                              and (scores[0] - scores[1]) < CONFLICT_GAP)
        sel_err_offline = (not r["selected_exact"]) and bool(r["any_angle_exact_diag"])
        if char_conflict:
            online_review += 1
        if same_str_uncertain:
            dir_uncertain_consistent += 1
        if sel_err_offline:
            offline_selection_error += 1
        detail.append({"sample_id": r["sample_id"], "object_role": roles.get(r["sample_id"], "unknown"),
                       "online_review": char_conflict, "dir_uncertain_consistent": same_str_uncertain,
                       "offline_selection_error": sel_err_offline})
    out["review_split"] = {
        "online_review_count": online_review,
        "dir_uncertain_consistent_count": dir_uncertain_consistent,
        "offline_selection_error_count": offline_selection_error,
        "note": ("online_review 仅用图像/候选/分数/固定规则，不含真值；"
                 "offline_selection_error 需真值，单列不并入 online_review；"
                 "N=" + str(len(dr))),
    }
    out["review_detail"] = detail

    # (2) 识别结果按 object_role 重新分组（复用 dir_corrected 预测）
    dc = _latest_dir_corrected()
    recs = dc.get("records", [])
    by_role = defaultdict(list)
    by_rt = defaultdict(list)
    for rec in recs:
        role = roles.get(rec["sample_id"], "unknown")
        for b in ("original", "clahe", "gradient"):
            c = rec["corrected"][b]
            item = {"exact": c["exact"], "edit_distance": c["edit_distance"], "true_sn": rec["true_sn"]}
            by_role[(role, b)].append(item)
            by_rt[(rec["region_type"], b)].append(item)
    for role in ("package", "body", "unknown"):
        out["by_object_role"][role] = {
            b: _grp(by_role.get((role, b), [])) for b in ("original", "clahe", "gradient")
        }
    for rt in ("printed", "engraved"):
        out["by_legacy_region_type"][rt] = {
            b: _grp(by_rt.get((rt, b), [])) for b in ("original", "clahe", "gradient")
        }
    out["note"] = ("object_role 已确认者按 package/body 归组，其余 unknown；"
                   "by_legacy_region_type 仅作旧标签组参考，非已验证身份；复用已有预测，未重跑。")

    p = Path("dataset/eval_device1/corrected_analysis.json")
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    rs = out["review_split"]
    print("线上复核 online_review_count:", rs["online_review_count"])
    print("方向不确定但字符串一致 dir_uncertain_consistent:", rs["dir_uncertain_consistent_count"])
    print("离线'选错但其他方向命中'(需真值):", rs["offline_selection_error_count"])
    print("（三者分开，不合并）")
    for role in ("package", "body", "unknown"):
        g = out["by_object_role"][role]
        print(f"[object_role={role}] "
              f"orig {g['original']['exact']}/{g['original']['n']} | "
              f"clahe {g['clahe']['exact']}/{g['clahe']['n']}")
    print("已写:", p)


if __name__ == "__main__":
    main()