"""规则模板：不同地区 / 品类 / 配送方式对应不同的采集清单。

产品主张是「规则驱动采集」——同一个 SN，规则不同，要拍的东西不同；
模板把这条业务差异做成可配置数据，而不是写死在页面里。
"""

from __future__ import annotations

TEMPLATES: list[dict] = [
    {
        "key": "laptop_fz_2026",
        "name": "笔记本 · 福建国补",
        "region": "福建",
        "category": "笔记本",
        "delivery": "快递配送",
        "summary": "包装标签 + 机身铭牌 + 包装同框；同框不允许拼接替代。",
        "policy": {
            "allow_compose": False,
            "coframe_required": True,
            "note": "该地区要求包装与设备出现在同一张原始照片中，拼接图视为无效材料。",
        },
        "items": [
            {
                "key": "package_sn",
                "label": "包装箱标签",
                "hint": "箱体条码标签上的 SN，只框 SN 字符本身，含完整字母数字。",
                "kind": "sn",
                "required": 1,
                "seq": 1,
                "mode": "single",
            },
            {
                "key": "body_sn",
                "label": "机身铭牌",
                "hint": "机身底壳或铭牌上的 SN；常在散热孔附近，反光时换角度。",
                "kind": "sn",
                "required": 1,
                "seq": 2,
                "mode": "single",
            },
            {
                "key": "coframe",
                "label": "包装与机身同框",
                "hint": "同一张原始照片里同时出现包装标签与机身铭牌，不要拼接。",
                "kind": "coframe",
                "required": 1,
                "seq": 3,
                "mode": "coframe",
            },
            {
                "key": "screen_on",
                "label": "开机亮屏",
                "hint": "设备开机进入桌面，证明实物在位（按当地规则可选）。",
                "kind": "attr",
                "required": 0,
                "seq": 4,
                "mode": "attr",
            },
        ],
        "checks": [
            {"key": "dual_consistency", "label": "双码一致性", "desc": "包装 SN 与机身 SN 必须由两侧独立识别后比较。"},
            {"key": "coframe_evidence", "label": "同框证据", "desc": "存在一张同时包含两处 SN 的原始照片。"},
            {"key": "capture_quality", "label": "影像可用性", "desc": "亮度、反光、清晰度在可读范围内。"},
        ],
    },
    {
        "key": "phone_fz_2026",
        "name": "手机 · 福建国补",
        "region": "福建",
        "category": "手机",
        "delivery": "快递配送",
        "summary": "包装标签 + 机身/卡托 SN + 开机亮屏；亮屏用于确认实物在场。",
        "policy": {
            "allow_compose": False,
            "coframe_required": False,
            "note": "手机同框拍摄难度高，允许分张上传，但亮屏照片不可替代。",
        },
        "items": [
            {
                "key": "package_sn",
                "label": "包装盒标签",
                "hint": "包装盒背面或侧面标签上的 SN / IMEI 行。",
                "kind": "sn",
                "required": 1,
                "seq": 1,
                "mode": "single",
            },
            {
                "key": "body_sn",
                "label": "机身 / 卡托 SN",
                "hint": "卡托内侧或机身背部铭文，字很小，尽量贴近并避开高光。",
                "kind": "sn",
                "required": 1,
                "seq": 2,
                "mode": "single",
            },
            {
                "key": "screen_on",
                "label": "开机亮屏",
                "hint": "设备解锁进入桌面，屏幕与机身同时可见。",
                "kind": "attr",
                "required": 1,
                "seq": 3,
                "mode": "attr",
            },
        ],
        "checks": [
            {"key": "dual_consistency", "label": "双码一致性", "desc": "包装与机身两侧独立识别后比较。"},
            {"key": "screen_evidence", "label": "亮屏证据", "desc": "存在开机亮屏照片。"},
            {"key": "capture_quality", "label": "影像可用性", "desc": "亮度、反光、清晰度在可读范围内。"},
        ],
    },
    {
        "key": "appliance_gd_2026",
        "name": "家电 · 广东国补",
        "region": "广东",
        "category": "家电",
        "delivery": "送装一体",
        "summary": "机身铭牌 + 包装标签 + 同框；送装场景需现场一次拍全。",
        "policy": {
            "allow_compose": False,
            "coframe_required": True,
            "note": "广东要求送装现场同框取证，事后补拍不作为有效材料。",
        },
        "items": [
            {
                "key": "body_sn",
                "label": "机身铭牌",
                "hint": "铭牌通常是金属蚀刻，强光下几乎看不见，注意压低反光。",
                "kind": "sn",
                "required": 1,
                "seq": 1,
                "mode": "single",
            },
            {
                "key": "package_sn",
                "label": "包装标签",
                "hint": "外箱标签的 SN 行。",
                "kind": "sn",
                "required": 1,
                "seq": 2,
                "mode": "single",
            },
            {
                "key": "coframe",
                "label": "铭牌与包装同框",
                "hint": "一张照片里同时出现铭牌与外箱标签，必要时后退取全景。",
                "kind": "coframe",
                "required": 1,
                "seq": 3,
                "mode": "coframe",
            },
        ],
        "checks": [
            {"key": "dual_consistency", "label": "双码一致性", "desc": "铭牌与包装独立识别后比较。"},
            {"key": "coframe_evidence", "label": "同框证据", "desc": "存在同时包含两处 SN 的原始照片。"},
            {"key": "capture_quality", "label": "影像可用性", "desc": "亮度、反光、清晰度在可读范围内。"},
        ],
    },
]

_BY_KEY = {t["key"]: t for t in TEMPLATES}


def get_template(key: str) -> dict | None:
    return _BY_KEY.get(key)


def required_sn_items(template: dict) -> list[dict]:
    return [i for i in template["items"] if i["kind"] == "sn" and i["required"]]
