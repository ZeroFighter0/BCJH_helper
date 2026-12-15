"""从默认主题主页截图批量裁主页按钮模板（统一 80x34，与 Open 一致）。

用法：
    .venv\\Scripts\\python.exe tools/make_default_templates.py [--image 路径]

先给每个按钮一个粗略中心，再在附近用「黄色招牌」色彩掩膜吸附到真实边界，
最后统一裁成 Open 模板的尺寸，输出到 templates/default/ 并生成预览图。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 统一尺寸：取自工作台导出的 01_Open.png (80x34)
TILE = (80, 34)

# 名称 → 牌匾中心（由黄色掩膜检测得到，后厨是人工量的）
CENTERS: dict[str, tuple[int, int]] = {
    "Chefs": (255, 396),        # 名厨录
    "Guide": (449, 399),        # 图鉴
    "Storage": (312, 587),      # 仓库
    "Gacha": (592, 617),        # 招募
    "Feast": (150, 669),        # 宴会
    "Lab": (435, 681),          # 实验室
    "BackKitchen": (209, 782),  # 后厨
    "Tasks": (513, 824),        # 任务
    "Explore": (112, 995),      # 探索
    "Market": (385, 1168),      # 集市
    "Open": (356, 823),         # 开业
}

SEARCH = 45  # 吸附搜索半径


def yellow_mask(img: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (15, 120, 150), (35, 255, 255))
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))


def snap(mask: np.ndarray, cx: int, cy: int):
    """在 (cx,cy) 附近取最大的黄色连通域，返回它的外接框。"""
    h, w = mask.shape[:2]
    x0, y0 = max(0, cx - SEARCH), max(0, cy - SEARCH)
    x1, y1 = min(w, cx + SEARCH), min(h, cy + SEARCH)
    win = np.zeros_like(mask)
    win[y0:y1, x0:x1] = mask[y0:y1, x0:x1]
    n, _, stats, _ = cv2.connectedComponentsWithStats(win, 8)
    if n <= 1:
        return None
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, cw, ch, area = stats[i]
    if area < 600:
        return None
    return int(x), int(y), int(cw), int(ch)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=str(ROOT / "logs" / "shots" / "default_home.png"))
    ap.add_argument("--out", default=str(ROOT / "templates"))
    args = ap.parse_args()

    img = cv2.imread(str(args.image))
    if img is None:
        print(f"读不到截图: {args.image}")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    mask = yellow_mask(img)
    tw, th = TILE

    items, boxes = [], {}
    for name, (cx, cy) in CENTERS.items():
        x0, y0 = cx - tw // 2, cy - th // 2
        tpl = img[y0:y0 + th, x0:x0 + tw].copy()
        cv2.imwrite(str(out / f"{name}.png"), tpl)
        boxes[name] = (x0, y0, x0 + tw, y0 + th)
        items.append((name, tpl))
        print(f"  {name:<12} 中心=({cx},{cy})  框=({x0},{y0})")

    # 预览：放大拼版 + 在原图上的定位框
    scale = 3
    tiles = []
    for name, tpl in items:
        up = cv2.resize(tpl, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        tile = np.full((up.shape[0] + 26, up.shape[1] + 12, 3), 28, np.uint8)
        tile[26:26 + up.shape[0], 6:6 + up.shape[1]] = up
        cv2.putText(tile, name, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 255), 1)
        tiles.append(tile)
    tw_ = max(t.shape[1] for t in tiles)
    th_ = max(t.shape[0] for t in tiles)
    cols = 4
    rows = (len(tiles) + cols - 1) // cols
    sheet = np.full((rows * th_, cols * tw_, 3), 16, np.uint8)
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        sheet[r * th_:r * th_ + t.shape[0], c * tw_:c * tw_ + t.shape[1]] = t
    cv2.imwrite(str(ROOT / "docs" / "default_templates_preview.png"), sheet)

    vis = img.copy()
    for name, (x0, y0, x1, y1) in boxes.items():
        cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 0, 255), 1)
        cv2.putText(vis, name, (x0 - 4, y0 - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (0, 0, 255), 1)
    cv2.imwrite(str(ROOT / "docs" / "default_templates_overlay.png"), vis)

    print(f"\n已写 {len(items)} 个模板到 {out}")
    print(f"预览: docs/default_templates_preview.png")
    print(f"定位: docs/default_templates_overlay.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
