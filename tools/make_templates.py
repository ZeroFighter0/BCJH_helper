"""从截图批量裁模板：给定标牌中心点 → 按统一尺寸成框 → 存 PNG + 生成预览。

用法：
    .venv\\Scripts\\python.exe tools\\make_templates.py            # 用最新截图
    .venv\\Scripts\\python.exe tools\\make_templates.py --image logs/shots/xxx.png

主界面导航牌的尺寸高度一致（约 50×110，含奶油色描边），位置也固定在场景里，
所以直接按"中心点 + 统一尺寸"裁。换分辨率/改版后先跑 tools/snap_centers.py
重新取中心，或者直接改下面的 CENTERS。

TILE: 导航牌统一尺寸（宽, 高）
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

TILE = (50, 110)  # 导航牌统一外框，含描边

# 导航牌中心点（720×1280）
CENTERS: dict[str, tuple[int, int]] = {
    "nav_mingchulu": (224, 334),   # 名厨录
    "nav_tujian": (551, 474),      # 图鉴
    "nav_cangku": (364, 600),      # 仓库
    "nav_houcu": (141, 659),       # 后厨
    "nav_shiyanshi": (434, 719),   # 实验室
    "nav_zhaomu": (588, 747),      # 招募
    "nav_tansuo": (196, 884),      # 探索
    "nav_renwu": (568, 920),       # 任务（右侧牌子）
}

# 非标牌元素，直接给外框 (x0, y0, x1, y1)
BOXES: dict[str, tuple[int, int, int, int]] = {
    # 开业牌子比其它牌略小，右边是每秒跳动的倒计时、左上角压着"任务"角标，
    # 统一尺寸会蹭到会变的像素，所以框死在牌子内部（跨帧分数 1.000）
    "nav_kaiye": (338, 826, 373, 901),
    # 宴会左上/右上有"牌"角标，且牌子左侧有角色走动，下移取干净部分
    "nav_yanhui": (160, 470, 204, 560),
    # 集市同样被"牌"角标压角，内缩避开（跨帧 0.943 → 0.972）
    "nav_jishi": (472, 1040, 508, 1118),
    # "公告"菱形牌去掉右上角"牌"角标（读完公告角标会消失），只留牌子下半部+文字
    "ui_gonggao": (626, 140, 704, 198),
    # 限时礼包：礼盒 + "限时礼包"文字，不含下面的倒计时
    "ui_libao": (634, 224, 716, 298),
}


def tiles() -> dict[str, tuple[int, int, int, int]]:
    out = {}
    w, h = TILE
    for name, (cx, cy) in CENTERS.items():
        out[name] = (cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2)
    out.update(BOXES)
    return out


def crop(img: np.ndarray, box) -> np.ndarray:
    x0, y0, x1, y1 = box
    h, w = img.shape[:2]
    return img[max(0, y0):min(h, y1), max(0, x0):min(w, x1)].copy()


def contact_sheet(items: list[tuple[str, np.ndarray]], scale: float = 2.6, cols: int = 4) -> np.ndarray:
    tiles_img = []
    for name, tpl in items:
        h, w = tpl.shape[:2]
        up = cv2.resize(tpl, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_NEAREST)
        tile = np.full((up.shape[0] + 28, up.shape[1] + 16, 3), 30, np.uint8)
        tile[28:28 + up.shape[0], 8:8 + up.shape[1]] = up
        cv2.putText(tile, name, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (0, 220, 255), 1, cv2.LINE_AA)
        tiles_img.append(tile)

    tw = max(t.shape[1] for t in tiles_img)
    th = max(t.shape[0] for t in tiles_img)
    rows = (len(tiles_img) + cols - 1) // cols
    sheet = np.full((rows * th, cols * tw, 3), 16, np.uint8)
    for i, t in enumerate(tiles_img):
        r, c = divmod(i, cols)
        sheet[r * th:r * th + t.shape[0], c * tw:c * tw + t.shape[1]] = t
    return sheet


def overlay(img: np.ndarray, boxes: dict[str, tuple[int, int, int, int]]) -> np.ndarray:
    vis = img.copy()
    for name, (x0, y0, x1, y1) in boxes.items():
        cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 0, 255), 1)
        cv2.putText(vis, name.replace("nav_", "").replace("ui_", ""), (x0 - 8, y0 - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 0, 255), 1, cv2.LINE_AA)
    return vis


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", help="源截图，默认取 logs/shots 最新一张")
    ap.add_argument("--out", default=str(ROOT / "templates"))
    args = ap.parse_args()

    if args.image:
        src = Path(args.image)
    else:
        shots = sorted((ROOT / "logs" / "shots").glob("*.png"), key=lambda p: p.stat().st_mtime)
        if not shots:
            print("没有截图，先运行 BCJH.exe --shot")
            return 2
        src = shots[-1]

    img = cv2.imread(str(src))
    if img is None:
        print(f"读不到图片: {src}")
        return 2
    print(f"源截图: {src.name}  {img.shape[1]}x{img.shape[0]}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    all_boxes = tiles()
    items = []
    for name, box in all_boxes.items():
        tpl = crop(img, box)
        cv2.imwrite(str(out_dir / f"{name}.png"), tpl)
        items.append((name, tpl))
        print(f"  {name:<16} {box[2]-box[0]:>3}x{box[3]-box[1]:<3}  ({box[0]}, {box[1]})")

    tmp = ROOT / "docs"
    tmp.mkdir(exist_ok=True)
    cv2.imwrite(str(tmp / "templates_preview.png"), contact_sheet(items))
    cv2.imwrite(str(tmp / "templates_overlay.png"), overlay(img, all_boxes))
    print(f"\n已写 {len(items)} 个模板到 {out_dir}")
    print(f"预览: {tmp / 'templates_preview.png'}")
    print(f"定位: {tmp / 'templates_overlay.png'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
