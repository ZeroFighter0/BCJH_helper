# MuMu 模拟器 12 游戏自动化方案（低配机优化版）

> 目标：Win10 + MuMu 模拟器 12 内运行的手游，实现点击、拖拽、找图、OCR、模拟器启停、游戏启停。
> 约束：CPU 性能较弱，整套方案要把**宿主 CPU 与内存开销**压到最低。
> 本文是选型与落地方案，代码为骨架，需按实际游戏分辨率/包名调整。

---

## 一、结论先行

**推荐方案：PC 侧单进程 Python + ADB（adbutils 持久连接）+ OpenCV 模板匹配 + RapidOCR（ONNX CPU）+ MuMuManager 命令行。**

| 层 | 选型 | 理由 |
|---|---|---|
| 设备控制 | ADB `input tap/swipe`，adbutils 复用连接 | 不抢占鼠标、不要求窗口在前台，开销远低于桌面级模拟点击 |
| 找图 | `cv2.matchTemplate` + ROI + 灰度 | 单次 1–5 ms，无模型、无显存占用 |
| OCR | RapidOCR（PP-OCR mobile，ONNX Runtime CPU） | 模型共约十几 MB，单行识别几十毫秒，内存约 100–200 MB |
| 模拟器启停 | `MuMuManager.exe control -v 0 launch/shutdown` | 官方接口，能拿到启动状态与 ADB 端口 |
| 应用启停 | `control app launch/close` 或 `am start/force-stop` | 不依赖 UI，稳定 |
| 调度 | 一个 Python 进程内的状态机 + 自适应轮询 | 无 GUI 框架、无浏览器内核，常驻内存最小 |

**不要用**：Airtest IDE（Electron，常驻内存高）、uiautomator2（游戏是 SurfaceView，没有控件树）、pyautogui（全屏抓屏 + 抢占鼠标，CPU 高且必须窗口可见）、按键精灵（封闭、误判多、难维护）。

预期开销：脚本进程 **约 150–250 MB 内存、1–5% CPU**（1 秒轮询）；真正吃 CPU 的是模拟器本身，所以第六节的模拟器参数比脚本优化更关键。

---

## 二、需求与技术映射

| 需求 | 实现 | 关键点 |
|---|---|---|
| 模拟点击 | `adb shell input tap x y` | 坐标基于 **720×1280** 固定分辨率，换分辨率要重标定 |
| 拖拽 | `adb shell input swipe x1 y1 x2 y2 300` | 时长 ≥200 ms 才被多数游戏识别为拖拽 |
| 图片识别 | 模板匹配，只在 ROI 内搜 | 模板必须与运行时同分辨率、同画质截取 |
| 图片转文字 | RapidOCR，裁 ROI + 单行识别 | 固定位置文本可跳过检测模型，速度提升数倍 |
| 模拟器关闭/启动 | MuMuManager `control` | 启动后要等 `sys.boot_completed=1`，不能只看进程存在 |
| 游戏关闭/启动 | `am force-stop` / `am start` | 关游戏比 `app close` 更彻底，冷启动更干净 |

---

## 三、为什么这样选（低开销视角）

### 3.1 控制方式：ADB 而非桌面模拟

- ADB 走本地回环，单条 `input tap` 约 20–60 ms，CPU 开销可忽略；不需要模拟器窗口可见、不需要鼠标焦点，可以后台跑。
- 桌面方案（pyautogui / 大漠插件）要全屏截图、要窗口置顶、DPI 缩放还会导致坐标漂移，且会跟你抢鼠标。
- MuMuManager 自带的 `adb -v 0 -c "..."` 每次调用都会新起一个进程（约 100 ms + 进程创建开销），**只适合一次性操作**，不适合循环里高频调用；循环里用 adbutils 的持久连接。

### 3.2 为什么不用 uiautomator2 / Poco

手游画面由 Unity/UE 渲染在一个 SurfaceView 里，无障碍树里几乎只有一层空壳，`dump` 拿不到按钮节点。强行用只会得到"每个界面都一样"的树，还额外付出 uiautomator 注入进程的内存。**画面理解只能靠找图 + OCR。**

### 3.3 OCR 选型对比

| 方案 | 体积/内存 | 中文游戏字体效果 | 单次耗时（CPU） | 结论 |
|---|---|---|---|---|
| PaddleOCR 完整版 | 500 MB+，内存 1 GB 级 | 好 | 慢，初始化数秒 | 低配机排除 |
| **RapidOCR（ONNX, mobile）** | **模型十几 MB，内存约 150 MB** | **好** | **单行 30–120 ms** | **推荐** |
| Tesseract | 约 50 MB | 一般，需预处理 | 中等 | 备选 |
| Windows 自带 OCR | 0（需装语言包） | 一般，艺术字差 | 快 | 备选，绑定 WinRT 麻烦 |
| 云 OCR（百度/腾讯） | 0 | 好 | 200–500 ms + 网络 | 只做兜底，别放主循环 |

要点：**OCR 只对必要的小区域做**，不要整屏识别。位置固定的数值（体力、金币、倒计时）可以 `use_det=False` 直接单行识别，省掉检测模型。

### 3.4 找图选型

模板匹配足够，不需要 SIFT/ORB（特征点匹配在游戏 UI 上反而不稳且更慢）。低配机优化：

- 只在 ROI 内匹配，不要全屏；
- 灰度匹配；
- 模板预先裁小（只保留最具辨识度的一块，比如按钮图标，不要整条 UI）；
- 阈值 0.85 左右，并做**连续两帧确认**，避免动画帧误判；
- 不做多尺度匹配（缩放搜索会让耗时翻十倍），靠固定模拟器分辨率解决。

---

## 四、总体架构

```
┌──────────────────────────── Python 单进程 ────────────────────────────┐
│                                                                       │
│  supervisor（守护/异常恢复）                                            │
│      │                                                                │
│  state machine（状态机：启动→登录→大厅→战斗→结算→…）                     │
│      │        │                │                 │                     │
│  device 层    vision 层        flow 层           config 层              │
│  ├ adb      ├ matcher        ├ states.py        ├ 包名/分辨率          │
│  ├ 截图      ├ ocr            ├ actions.py       ├ 区域 ROI 定义        │
│  └ 启停      └ 区域裁剪        └ 弹窗处理         └ 阈值/超时           │
│                                                                       │
└───────────────┬───────────────────────────────┬───────────────────────┘
                │ ADB (127.0.0.1:16384)          │ 进程调用
        ┌───────▼────────┐              ┌───────▼─────────────┐
        │ MuMu 模拟器 12 │              │ MuMuManager.exe     │
        │  └ 游戏 App     │              │ launch/shutdown/app │
        └────────────────┘              └─────────────────────┘
```

数据流：`截图 → 裁剪 ROI → 模板匹配/OCR → 状态决策 → 点击 → 等待 → 再截图`。

---

## 五、关键实现

### 5.1 目录结构

```
mumu_bot/
├─ config.yaml            # 唯一需要改的文件：路径、包名、坐标、阈值
├─ main.py                # 入口：守护 + 状态机
├─ device/
│  ├─ mumu.py             # MuMuManager 封装（info/launch/shutdown/app）
│  └─ adb.py              # 连接、截图、点击、拖拽、按键
├─ vision/
│  ├─ matcher.py          # 模板匹配（ROI/灰度/多模板）
│  └─ ocr.py              # RapidOCR 封装 + 结果缓存
├─ flow/
│  ├─ states.py           # 状态定义与转移表
│  └─ popup.py            # 通用弹窗（公告/更新/关闭按钮）
├─ templates/             # 模板图，按 720×1280 截取
├─ tools/
│  ├─ shot.py             # 一键截屏到 templates/，用于做模板
│  └─ pick.py             # 鼠标取坐标（Tkinter，标准库，无额外依赖）
└─ logs/                  # 文本日志 + 失败截图
```

### 5.2 连接：端口不要写死

MuMu 12 每个实例的 ADB 端口不同，重启后也可能变，**每次都从 `info` 读**：

```python
import json, subprocess
from pathlib import Path

MGR = Path(r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe")

def vm_info(index: int = 0) -> dict:
    out = subprocess.run([str(MGR), "info", "-v", str(index)],
                         capture_output=True, text=True,
                         encoding="utf-8", timeout=15).stdout
    data = json.loads(out)
    return data[0] if isinstance(data, list) else data

info = vm_info(0)
serial = f"{info['adb_host_ip']}:{info['adb_port']}"   # 例如 127.0.0.1:16384
```

同时 `info` 里这几个字段很有用：`is_android_started`（安卓是否起来）、`is_process_started`（进程是否在）、`pid`（强杀用）、`vt_enabled`（虚拟化是否开启）、`hyperv_enabled`（开了 Hyper-V 会明显掉性能）。

连接（adbutils 需要与模拟器自带的 adb 版本一致，先指定路径，避免版本冲突）：

```python
import os
os.environ["ADBUTILS_ADB_PATH"] = r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe"

from adbutils import AdbClient
client = AdbClient(host="127.0.0.1", port=5037)
client.connect(serial, timeout=5)
dev = client.device(serial)
```

### 5.3 模拟器 / 游戏启停

```python
def emulator_start(index=0, timeout=180):
    subprocess.run([str(MGR), "control", "-v", str(index), "launch"], timeout=30)
    return wait_boot(index, timeout)

def wait_boot(index, timeout):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if vm_info(index)["is_android_started"]:
                if dev.shell("getprop sys.boot_completed").strip() == "1":
                    return True
        except Exception:
            pass
        time.sleep(2)
    return False

def emulator_stop(index=0):
    subprocess.run([str(MGR), "control", "-v", str(index), "shutdown"], timeout=60)
```

- **正常关闭优先用 `shutdown`**（走安卓关机流程，不会把虚拟磁盘写坏）；30 秒还没退，再用 `taskkill /PID <info.pid> /F` 兜底。
- 启动时还可以直接带包名，省一次 `am start`：`control -v 0 launch -pkg com.example.game`。
- 游戏启停：

```python
dev.shell(["am", "force-stop", PKG])
dev.shell(["am", "start", "-n", f"{PKG}/{ACTIVITY}"])   # 或 monkey -p PKG -c android.intent.category.LAUNCHER 1
dev.app_current().package                                # 判断当前前台是不是游戏
```

### 5.4 截图：优先 raw，其次 PNG

`adb shell screencap` 的 PNG 压缩是在**模拟器的 vCPU 上**完成的，而 vCPU 就是你宿主的 CPU。720×1280 下 PNG 编码约 30–60 ms，raw 几乎只做一次内存拷贝。所以循环里用 raw：

```python
import numpy as np, cv2

def screencap(dev) -> np.ndarray:
    raw = dev.shell("screencap", encoding=None)      # RGBA8888 + 16 字节头
    w = int.from_bytes(raw[0:4], "little")
    h = int.from_bytes(raw[4:8], "little")
    buf = np.frombuffer(raw[16:16 + w * h * 4], np.uint8).reshape(h, w, 4)
    return cv2.cvtColor(buf, cv2.COLOR_RGBA2BGR)
```

兼容写法（部分机型头是 12 字节）：

```python
def screencap_png(dev) -> np.ndarray:
    png = dev.shell("screencap -p", encoding=None)
    return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
```

建议：raw 为主，异常时自动降级到 PNG；并把 `screencap` 结果尺寸与配置比对，不一致直接报错（说明分辨率/DPI 变了，坐标全部失效）。

### 5.5 点击与拖拽

```python
import random, time

def tap(dev, x, y, jitter=3):
    dev.shell(["input", "tap",
               str(x + random.randint(-jitter, jitter)),
               str(y + random.randint(-jitter, jitter))])

def swipe(dev, x1, y1, x2, y2, ms=300):
    dev.shell(["input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms)])

def wait(lo=0.25, hi=0.55):
    time.sleep(random.uniform(lo, hi))
```

高频连点（每秒多次）时 `input` 每条都会在安卓侧起一个进程（约 50–100 ms 模拟器 CPU），这时才需要考虑上 **minitouch**（推送二进制 + socket 直连，延迟 5 ms 级）。回合制/挂机类游戏不需要。

### 5.6 找图

```python
def find(screen, tpl, roi=None, th=0.86):
    x0, y0, x1, y1 = roi or (0, 0, screen.shape[1], screen.shape[0])
    sub = screen[y0:y1, x0:x1]
    if sub.shape[0] < tpl.shape[0] or sub.shape[1] < tpl.shape[1]:
        return None
    res = cv2.matchTemplate(cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY),
                            cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY),
                            cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if score < th:
        return None
    h, w = tpl.shape[:2]
    return x0 + loc[0] + w // 2, y0 + loc[1] + h // 2, round(score, 3)
```

模板制作规范（直接决定稳定性和 CPU）：

1. 用 `tools/shot.py` 在**目标分辨率、目标画质**下截图；
2. 只裁按钮的图标部分（40×40 ~ 120×80），不裁整条 UI；
3. 避开半透明、渐变、会动的元素；
4. 同一按钮在不同皮肤/活动下各存一张，`find_any()` 依次匹配（先匹配最常用的）。

### 5.7 OCR

```python
from rapidocr import RapidOCR

ocr = RapidOCR()          # 首次调用才加载模型，启动不卡

def read_text(crop, single_line=True):
    if single_line:
        r = ocr(crop, use_det=False, use_cls=False, use_rec=True)
    else:
        r = ocr(crop)
    return " ".join(r.txts) if r.txts else ""
```

低配机三条纪律：

- **只识别 ROI**（例如体力区域 200×40），不整屏；
- 固定位置文本走 `use_det=False`，跳过检测模型；
- 结果缓存 1–2 秒，同一帧不要重复 OCR。

数值类文本建议再加一层正则清洗（`r"\d+"`、去空格、`O→0`、`l→1`），比换更大模型划算。

### 5.8 状态机主循环

```python
STATE = "boot"

while running:
    screen = screencap(dev)

    # 0) 全局弹窗优先处理（公告、更新、断线重连、关闭按钮）
    if handle_popup(dev, screen):
        wait(); continue

    # 1) 当前状态：先确认"我还是这个状态"，再决定动作
    if STATE == "main":
        if btn := find(screen, TPL["battle"], roi=ROI_BOTTOM, th=0.88):
            tap(dev, btn[0], btn[1]); STATE = "battle_loading"
        elif find(screen, TPL["energy_empty"], roi=ROI_ENERGY):
            STATE = "wait_energy"          # 进入长等待，轮询间隔拉长到 30 s
        else:
            tap(dev, *SAFE_POINT)           # 兜底：点空白，防卡死

    elif STATE == "battle_loading":
        if find(screen, TPL["auto_on"], roi=ROI_BOTTOM_RIGHT):
            dev.shell(["input", "tap", *AUTO_BTN])   # 开自动
            STATE = "battle"
        elif timeout(60):
            recover("battle_loading")       # 超时 → 重开游戏

    # 2) 自适应间隔：等待态 5–30 s，操作态 0.6–1.2 s
    time.sleep(poll_interval(STATE))
```

设计要点：

- **状态 = 可验证的画面特征**。每个状态至少有一个"进入条件"（anchor 模板）和一个"离开条件"，否则会瞎点。
- **兜底点击**：3–5 次没识别到任何东西，点一次屏幕空白区并重新截图（很多游戏需要点一下才刷新）。
- **卡死检测**：同一状态停留超过阈值、或连续 N 帧画面哈希相同 → 先返回键，再重启游戏，最后重启模拟器。
- **长等待**（等体力、等冷却）时把轮询拉到 20–60 s，CPU 占用接近 0；用 `time.sleep` 而不是忙等。
- 失败时保存当帧截图到 `logs/`，调阈值全靠它。

### 5.9 守护与恢复

```
异常分层：
  adb 断连      → 重新 connect；仍失败 → 重启模拟器
  游戏进程没了  → am start；连续 3 次失败 → 重启模拟器
  状态卡住      → 返回键 → 重启游戏 → 重启模拟器（逐级升级）
  脚本自身异常  → 捕获后 sleep 3 s 继续，不让整个进程退出
```

再配一个 Windows 计划任务开机自启 + 单实例互斥（`CreateMutex`），避免重复运行。

---

## 六、低配机参数（比脚本优化更重要）

### 6.1 模拟器设置

| 项 | 建议值 | 说明 |
|---|---|---|
| 分辨率/DPI | 720×1280 / 320 | 像素少一半，截图+找图+渲染都省；**低于 540p 会影响 OCR** |
| CPU / 内存 | 2 核 / 2 GB（8G 主机）<br>3 核 / 3 GB（16G 主机） | 给多了反而和宿主抢资源 |
| 帧率 | 上限 30，开启动态帧率 | 挂机游戏 30 帧足够 |
| 渲染模式 | DirectX | Intel/AMD 集显上通常比 Vulkan 省 CPU；有独显可试 Vulkan |
| 声音 | 关闭 | 省一个音频线程 |
| 后台保活 | 开 | 窗口最小化不被挂起 |
| Hyper-V / 内核隔离 | 关闭（若不用 WSL2/Docker） | `info` 里 `hyperv_enabled=true` 会明显掉性能 |
| VT 虚拟化 | 必须在 BIOS 开启 | `vt_enabled=false` 时性能差一个量级 |

命令行批量设（**改分辨率建议在 GUI 里做**，配置键值随版本变化，改前用 `setting -v 0 -k <key> -i` 确认可选值）：

```bat
MuMuManager.exe setting -v 0 -k max_frame_rate -val 30
MuMuManager.exe setting -v 0 -k dynamic_adjust_frame_rate -val true
MuMuManager.exe setting -v 0 -k performance_cpu.custom -val 2
MuMuManager.exe setting -v 0 -k performance_mem.custom -val 2
MuMuManager.exe setting -v 0 -k system_volume_close -val true
MuMuManager.exe setting -v 0 -k app_keptlive -val true
:: 运行期限制模拟器 CPU 上限（百分比）
MuMuManager.exe control -v 0 tool downcpu -c 75
```

### 6.2 游戏内设置

优先级最高的一步：**画质调到最低、关闭阴影/粒子/抗锯齿、帧率 30、关闭背景音乐**。这一步省下的 CPU 通常比脚本所有优化加起来还多。

### 6.3 安卓侧 / Windows 侧

```bat
adb shell settings put global window_animation_scale 0
adb shell settings put global transition_animation_scale 0
adb shell settings put global animator_duration_scale 0
adb shell svc power stayon true
```

- Windows：电源计划"平衡"即可（高性能只是解锁上限，不降低占用）；
- 杀毒软件把模拟器安装目录、虚拟磁盘目录加入排除项，能明显减少 IO/CPU 抖动；
- 不要同时开浏览器、视频、其他模拟器。

---

## 七、资源预算（估算，实测因机而异）

| 进程 | 内存 | CPU（挂机态） |
|---|---|---|
| MuMu 模拟器（720p/30fps/2 核） | 1.8–2.5 GB | 15–35%（视游戏） |
| 游戏 App（在模拟器内） | 含在上项 | 含在上项 |
| Python 脚本（含 OpenCV + RapidOCR） | 150–250 MB | 1–5% |
| adb server | 20–40 MB | <1% |

主机建议：**4 核 / 8 GB 起步**，脚本 1 秒 1 帧时整机仍有余量。如果只有 4 GB 内存，把模拟器压到 1.5–2 GB + 540p，并接受 OCR 精度下降。

---

## 八、实施计划

| 阶段 | 内容 | 产出 | 估时 |
|---|---|---|---|
| P0 | Python 3.11 x64 环境，装 `adbutils opencv-python-headless numpy rapidocr onnxruntime pyyaml` | 能连上模拟器、能截图 | 0.5 天 |
| P1 | device 层：info/启停/截图/点击/拖拽/按键 | 命令行能手动控制 | 1 天 |
| P2 | 工具：截屏、裁模板、Tkinter 取坐标 | 5 分钟做好一个新按钮 | 0.5 天 |
| P3 | 单条主流程状态机（登录→大厅→一场战斗→结算） | 能跑通一次闭环 | 2–3 天 |
| P4 | OCR 接入（体力/倒计时/奖励数字） | 能读关键数值 | 1 天 |
| P5 | 弹窗处理、卡死恢复、日志与失败截图 | 可无人值守 | 2 天 |
| P6 | 计划任务自启、单实例、配置外置 | 交付 | 0.5 天 |

合计约 **1–1.5 周**做出稳定版；只做固定点击循环的话 P1+P2 两天就能用。

---

## 九、风险与注意事项

1. **合规风险**：多数游戏用户协议禁止第三方自动化，存在封号可能。建议只做单账号、低频、加随机延迟，不要 7×24 高强度刷取。
2. **分辨率/DPI 一变，所有坐标和模板全部失效**。配置里存一份分辨率，启动时校验，不一致直接拒绝运行。
3. **游戏更新会改 UI**，模板和 ROI 需要维护。尽量用"文字/数字"（OCR）而不是纯图标判断关键状态，抗改版能力更强。
4. **adb 版本冲突**：MuMu 自带 adb，和系统里 Android Studio 的 adb 版本不一致会互相踢掉设备。统一用 `ADBUTILS_ADB_PATH` 指向模拟器自带的那个。
5. **长时间运行内存增长**：Python 侧每帧新建 ndarray 不会泄漏，但要避免把截图无限 append 到列表；日志按天切分。
6. **OCR 不是万能的**：艺术字、描边字、半透明背景识别率会掉。能靠模板判断的就别用 OCR。
7. **别把 sleep 写成忙等**，也别用 `while True: screenshot()` 全速轮询——这是低配机最常见的 CPU 杀手。

---

## 十、需要你确认的信息

1. 游戏是**回合制/挂机**还是**实时操作**？（决定是否需要 minitouch、轮询频率）
2. 主机 CPU 型号、内存大小、有没有独显？（决定模拟器分配几核几 G、渲染模式）
3. 是否**多开**？（多开时每个实例 +2 GB，弱机不建议超过 1 开）
4. OCR 主要识别什么？（纯数字最快；长中文文本要考虑模型和区域）
5. 是否接受 Python 环境，还是要打包成单个 exe？

确认后我可以直接按这个骨架把 P0–P3 的代码写出来，包括 `config.yaml`、截图/取坐标工具和第一条完整流程。
