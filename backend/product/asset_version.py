"""资源版本注入与部署版本解析（纯标准库，便于无 OCR 模型的单元测试）。

部署版本真源来自环境变量 ``REFLEXID_DEPLOY_VERSION``（部署时写入 systemd 的
``EnvironmentFile``，取 git 短哈希）；缺省回退到内置版本常量，保证未注入时仍可用。
"""

from __future__ import annotations

import re
from typing import Mapping

DEFAULT_VERSION = "1.0.0"

# 匹配 HTML 中 app.css / app.js 的引用，允许已有或缺失 ?v= 查询串，统一改写。
_CSS_RE = re.compile(r"/static/css/app\.css(?:\?v=[^\"'\s>]*)?")
_JS_RE = re.compile(r"/static/js/app\.js(?:\?v=[^\"'\s>]*)?")


def resolve_deploy_version(environ: Mapping[str, str] | None = None) -> str:
    """返回部署版本号：优先环境变量，缺省回退内置常量。"""
    env = environ if environ is not None else {}
    value = (env.get("REFLEXID_DEPLOY_VERSION") or "").strip()
    return value or DEFAULT_VERSION


def inject_asset_version(html: str, version: str) -> str:
    """为 HTML 中的 app.css / app.js 引用追加 ``?v=<version>``，破除浏览器旧缓存。

    - 同时处理已带 ``?v=`` 的旧值与裸路径两种形态；
    - 仅改写这两类静态资源，其余引用保持不变。
    """
    version = (version or "").strip() or DEFAULT_VERSION
    html = _CSS_RE.sub(f"/static/css/app.css?v={version}", html)
    html = _JS_RE.sub(f"/static/js/app.js?v={version}", html)
    return html
