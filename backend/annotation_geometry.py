"""标注坐标几何工具。

屏幕坐标（canvas，含缩放/平移）与原图坐标（方向校正后原始分辨率）互转，
拖拽框归一化（支持任意方向拖拽），以及区域边界校验。

前端 JS 使用相同公式；此处 Python 实现供后端校验与单元测试。
"""

from __future__ import annotations


def screen_to_image(
    sx: float,
    sy: float,
    scale: float,
    offset_x: float,
    offset_y: float,
) -> tuple[float, float]:
    """屏幕坐标 -> 原图坐标。scale 为显示缩放，offset 为图片左上角在屏幕的偏移。"""
    if scale <= 0:
        raise ValueError("scale 必须为正数")
    return ((sx - offset_x) / scale, (sy - offset_y) / scale)


def image_to_screen(
    ix: float,
    iy: float,
    scale: float,
    offset_x: float,
    offset_y: float,
) -> tuple[float, float]:
    """原图坐标 -> 屏幕坐标。"""
    if scale <= 0:
        raise ValueError("scale 必须为正数")
    return (ix * scale + offset_x, iy * scale + offset_y)


def box_from_drag(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> tuple[int, int, int, int]:
    """由拖拽起止点（原图坐标）得到规范化的 (x, y, w, h)，支持任意拖拽方向。"""
    x = min(x0, x1)
    y = min(y0, y1)
    w = abs(x1 - x0)
    h = abs(y1 - y0)
    return (int(round(x)), int(round(y)), int(round(w)), int(round(h)))


def validate_box(
    x: int,
    y: int,
    w: int,
    h: int,
    img_w: int,
    img_h: int,
) -> list[str]:
    """校验区域框（原图坐标）。返回错误列表（空表示合法）。"""
    errors: list[str] = []
    for name, val in (("x", x), ("y", y), ("width", w), ("height", h)):
        if not isinstance(val, int):
            errors.append(f"{name} 必须为整数: {val!r}")
    if w <= 0 or h <= 0:
        errors.append(f"宽高必须为正: w={w}, h={h}")
    if x < 0 or y < 0:
        errors.append(f"坐标不能为负: x={x}, y={y}")
    if w > 0 and h > 0 and (x + w > img_w or y + h > img_h):
        errors.append(
            f"区域超出图像边界: region=({x},{y},{w},{h}), image=({img_w}x{img_h})"
        )
    return errors
