# 爆炒江湖 · 自动化脚本

Win10 + MuMu 模拟器 12（多开，目标实例「爆炒江湖」）的游戏挂机脚本。
设计目标：**宿主 CPU / 内存占用尽量低**，挂机类游戏不需要高实时性。

完整选型与原理见 [docs/MuMu12-游戏自动化方案.md](docs/MuMu12-游戏自动化方案.md)。

---

## 当前进度

- [x] 项目骨架、虚拟环境、单 exe 入口
- [x] MuMu 实例发现（按名字）、启动 / 关闭、ADB 端口自动读取
- [x] 截图（exec-out raw 优先，390 ms/帧，实测见下）、点击 / 拖拽 / 按键、游戏启停
- [x] 模板匹配（ROI + 灰度 + 热加载）
- [x] OCR 封装（RapidOCR，按需启用）
- [x] 状态机 + 弹窗处理 + 卡死检测 + 日志
- [x] 截图 / 标注工具
- [x] 主页面 + 开业流程模板 33 个（默认主题，扁平存放，见 [模板清单](#模板清单)）
- [x] 默认主题单次校验（按「开业」按钮判定）+ 结束开业结算（不客气啦 → 退回开业）+ 开业 3 阶段流程（确认菜单 → 开始营业 → 返回主页）
- [x] `test` 测试模式（`BCJH.exe --test` / 图形界面 `Test 1`，调度配置见 `config/user.yaml`）
- [ ] 补齐其余挂机业务流程（探索、后厨、集市、任务等）

---

## 快速开始

**双击 `启动控制台.vbs`**（推荐，跨机器免安全弹窗、无黑框）或 **`BCJH.exe`** 直接打开轻量级图形操作界面（左侧功能与 Test 1/2/3 菜单、右上调度器队列、右下实时日志）；如需旧版控制台菜单可运行 `BCJH.exe --menu`。

```
====================================================
  爆炒江湖 · 自动化
====================================================
  1) 运行脚本（挂机）
  2) 环境自检
  3) 模板工作台（截图 / 框选 / 导出）
  4) 截一张图
  5) 模板命中探测（按分数调阈值）
  6) 启动模拟器
  7) 关闭模拟器
  0) 退出
```

只想开模板工作台的话，直接双击 **`启动模板工作台.cmd`**，不弹控制台。

也可以在命令行里带参数直接跑：

```bat
BCJH.exe --check      :: 自检（模拟器可以不开）
BCJH.exe --shot       :: 截一张图
BCJH.exe --label      :: 模板工作台
```

## 命令

| 命令 | 作用 |
|---|---|
| `BCJH.exe`（双击） | 交互菜单；`--menu` 可强制显示 |
| `BCJH.exe --check` | 环境、实例、分辨率、模板、OCR 自检 |
| `BCJH.exe --start` / `--stop` | 启动 / 关闭模拟器 |
| `BCJH.exe --adb-fix` | 重启 adb 服务、重连设备、试截一张（连不上时先跑这个） |
| `BCJH.exe --shot` | 截图到 `logs/shots/` |
| `BCJH.exe --label [图片]` | 打开模板工作台（截图 / 多框 / 导出），默认最新截图 |
| `BCJH.exe --probe` | 截图 + 打印所有模板命中分数（调阈值） |

离线自检（不需要模拟器，验证找图/哈希/状态机/OCR）：

```bat
.venv\Scripts\python.exe tools\selftest.py --ocr
```

截图方案基准（实测各路径耗时，换机器/换分辨率后可重跑）：

```bat
.venv\Scripts\python.exe tools\bench_shot.py -n 8
```

---

## 截图路径（实测）

720×1280，本机 MuMu（1 核 / 1.75 GB），每种 8 帧取中位数：

| 路径 | 耗时 | 帧率 | 说明 |
|---|---|---|---|
| `adb exec-out screencap` | **390 ms** | 2.5 fps | **默认**，不分配 pty |
| `adb shell screencap -p` | 780 ms | 1.3 fps | 模拟器内 PNG 编码吃 vCPU |
| `adb shell screencap` | 1020 ms | 1.0 fps | pty 传 3.6 MB 裸数据最慢 |

结论：时间几乎全花在**传输**（解析只要 3 ms）。`adb shell` 会分配 pty，同样的 3.6 MB
走 pty 要 900 ms、走 `exec-out` 只要 360 ms；PNG 虽然把体积压到 1.1 MB，但编码在
模拟器 vCPU 上做，反而更慢。所以默认 `exec-out` raw，失败自动回退 shell raw → PNG。

`Device.screencap(method=...)` 可以强制指定 `execout` / `shell` / `png` 用于排查。

---

## 目录结构

```
BCJH/
├─ BCJH.exe              入口（5 KB 启动器，调用 .venv 里的 python）
├─ main.py               命令行入口
├─ config.yaml           所有可调参数
├─ requirements.txt
├─ docs/                 方案文档
├─ .venv/                Python 3.14 虚拟环境（已装好依赖）
├─ bcjh/
│  ├─ config.py          配置（支持 cfg.emulator.instance.name 写法）
│  ├─ log.py             控制台 + 按天日志
│  ├─ device/
│  │  ├─ mumu.py         MuMuManager：info / launch / shutdown / app
│  │  └─ adb.py          ADB：截图 / 点击 / 滑动 / 应用启停
│  ├─ vision/
│  │  ├─ matcher.py      模板匹配 + 画面哈希
│  │  └─ ocr.py          RapidOCR 懒加载
│  └─ flow/
│     ├─ context.py      Ctx：find / tap / text / idle
│     ├─ popup.py        通用弹窗
│     ├─ states.py       ★ 状态流程（下一步主要改这里）
│     └─ engine.py       主循环
├─ tools/
│  ├─ studio.py          ★ 模板工作台（集成版，--label 调用）
│  ├─ label.py           旧版单框标注（保留备用）
│  ├─ make_templates.py  按坐标批量裁模板 + 生成预览拼版
│  ├─ bench_shot.py      截图方案基准（raw / png / exec-out 对比）
│  └─ pip_bootstrap.py   受限环境下的 pip 包装（见下文）
├─ Studio/               ★ 独立模板工作台（Studio.exe + 自带 adb/截图）
│  ├─ Studio.exe
│  ├─ config.json
│  ├─ shots/  exports/  logs/
│  └─ build.ps1
├─ templates/            ★ 模板图，文件名即模板名
├─ exports/              工作台导出的选区（带 manifest.json）
└─ logs/
   ├─ app.log
   └─ shots/             截图
```

---

## 模板工作台

> **独立版**：`Studio\Studio.exe`（见 [Studio/README.md](Studio/README.md)）。
> 它自带 adb 连接与截图，不读本项目 config，产物全部落在 `Studio\` 下，
> 做模板建议直接用这个。下面这节是集成在 `BCJH.exe --label` 里的旧版，功能相同但依赖项目环境。

双击 `启动模板工作台.cmd`（或 `BCJH.exe` 菜单选 3）打开，启动后自动截一张。
左边是画面，右边是选区列表。

![模板工作台](docs/studio_ui.png)

| 操作 | 说明 |
|---|---|
| 截图 | 抓一张模拟器当前画面，**可以反复点**；首次要等 `adb start-server`（约 7 s），之后复用连接约 0.6 s/张。点一次就发起一次，上一张没回来也不会卡住 |
| 打开图片 | 用已有截图，模拟器没开也能做模板 |
| 拖框 | 在画面上按住左键拖动，松开即生成选区 |
| 选中 / 移动 | 单击框体选中，按住框体拖动可整体移动 |
| 调整大小 | 选中后拖四角/四边的小方块 |
| 改名 | **双击列表的「名称」单元格**直接改；也可用下方名称框 |
| 改大小 / 位置 | **双击「大小」**写 `60x120`、**双击「起始」**写 `(300, 400)`；序号列不可改 |
| 预览调边框 | 在预览图上拖四角/四边的小方块改范围，主画面的框同步变化（悬停时光标会变） |
| 删除 | `Delete` 键或「删除选中」按钮 |
| 缩放 | 「适应窗口」或「＋ / －」 |
| 导出 | 写到 `exports/<时间戳>/`，路径自动进剪贴板 |

> 截图失败只在**右下角状态栏**用红字提示（例如 `截图失败：ADB 传输不可用…`），
> 不再弹模态对话框——模态框会把整个窗口置灰，看起来就像"按钮全部不可用"。
> 状态栏开头有版本号（如 `v1.3`），可以用它确认自己跑的是不是最新代码。

列表实时显示 **序号 / 名称 / 大小 / 起始坐标**，点条目会在下方显示该范围的放大预览。
一个框 35×75 的牌子在 61% 缩放下只有 21×46 像素，预览会按比例放大方便确认。

导出目录里有两份清单，用序号跟我沟通即可：

```
exports/20261125_123456/
├─ 01_mingchulu.png
├─ 02_tujian.png
├─ manifest.json     # 机器读：序号、名称、文件、x/y/w/h
└─ 清单.txt          # 人读：同样内容的表格
```

比如「01 和 02 是主界面按钮，03 做成弹窗关闭键」，我按 `manifest.json` 就能定位到具体坐标和图片。

无界面自检（改完代码跑一遍，验证建框/移动/缩放/改名/导出整条链路）：

```bat
.venv\Scripts\python.exe tools\studio.py --selftest
```

截图失败的排查：脚本会先 `adb get-state` 探活（几十毫秒），传输断了自动 `adb connect`；
模拟器或 adb 服务确实没了会在 1–2 秒内报错，而不是等 30 秒。

报错文案对照：

| 报错 | 含义 | 处理 |
|---|---|---|
| `连接被拒绝 / 10061` | 5037 上**没有** adb 服务在跑（不是连接数满） | `BCJH.exe --adb-fix` 会自动拉起 |
| `device '...' not found` | 服务在，但该端口没连上 | `--adb-fix` 会重连 |
| `offline` | 传输在但设备没就绪 | 等模拟器开机完成，或 `--start` |
| `截图超时（30s）` | 旧版本才会出现；现在会被上面的检查提前拦掉 | 重开工作台 |

adb 服务是跟着拉起它的进程走的：**关掉工作台（或强杀它的进程树）可能把 adb server 一起带走**，
下次连接会重新拉起（首次约 6 秒），属正常现象。

---

## 模板清单

`templates/` 扁平存放 33 个（默认主题，720×1280）：

| 模板 | 含义 | 尺寸 |
|---|---|---|
| `Chefs` | 名厨录 | 80×34 |
| `Guide` | 图鉴 | 80×34 |
| `Storage` | 仓库 | 80×34 |
| `Gacha` | 招募 | 80×34 |
| `Feast` | 宴会 | 80×34 |
| `Lab` | 实验室 | 80×34 |
| `BackKitchen` | 后厨 | 80×34 |
| `Tasks` | 任务 | 80×34 |
| `Explore` | 探索 | 80×34 |
| `Market` | 集市 | 80×34 |
| `Open` | 开业（已裁去角标） | 53×21 |
| `EndOpen` | 开业下方「营业结束」文字 | 76×20 |
| `NotOpen_night` | 开业下方「未开业」夜间背景 | 76×20 |
| `SkipGuest` | 营业结束贵客界面「跳过」 | 116×45 |
| `1ClickHarvest` | 探索界面「一键收菜」 | 91×87 |
| `Harvest` | 一键收菜弹窗「收菜」 | 145×51 |
| `Confirm` | 收菜后弹窗「确定」 | 145×52 |
| `Exploring` | 探索界面「探索中」按钮 | 166×53 |
| `ExploreClock` | 探索界面各点位时钟图标 | 34×36 |
| `ExploreBack2Home` | 探索界面右上角「退」返回主页 | 50×46 |
| `StartGame` | 启动封面「开始游戏」按钮 | 240×75 |
| `NotOpen` | 开业下方「未营业」白天背景 | 76×20 |
| `DailyGiftYeah` | 领取每日签到奖励「耶！」按钮 | 179×63 |
| `Bukeqila` | 结束开业结算弹窗「不客气啦」 | 200×50 |
| `Back2Open` | 结束开业界面右上角「退」 | 54×46 |
| `ProfilePic_Shali` | 头像（点开玩家信息） | 67×66 |
| `icon_switch` | 主页面标记（左下绿块） | 23×20 |
| `theme_switch` | 玩家信息里的主题按钮 | 48×48 |
| `LeftArrow_Theme` | 主题滑块左箭头 | 31×41 |
| `DragButton_Theme` | 主题滑块把手 | 24×25 |
| `ConfirmMenu` | 开业阶段 1：确认菜单 | 164×52 |
| `StartCook` | 开业阶段 2：开始营业 | 187×59 |
| `OpenBack2Home` | 开业阶段 3：右上角「退」返回主页 | 54×46 |

生成方式：

- 主页 11 个按钮：`tools/make_default_templates.py`（统一 80×34，
  预览 [docs/default_templates_preview.png](docs/default_templates_preview.png)、
  定位 [docs/default_templates_overlay.png](docs/default_templates_overlay.png)）；
- 其余：工作台导出后直接放到 `templates/`。

> 旧的「山水照影」主题导航牌（`nav_*` 11 个 + `ui_gonggao`/`ui_libao`）在切到默认主题后
> 全部失效（0 命中），已删除；需要时用 `tools/make_templates.py` 从该主题的截图重建。

裁剪时踩过的两个坑，重建模板时注意：

- **框里不许有会变的像素**。`nav_kaiye` 右边就是每秒跳动的倒计时、左上角压着"任务"
  角标，按统一尺寸裁会在两帧之间从 1.000 掉到 0.854；收到牌子内部后跨帧稳定 1.000。
- **"牌"角标会消失**。`宴会/招募/集市/公告` 角上的深色圆角标表示该玩法有可领内容，
  读完就没了，模板要避开。

## 做模板的流程

1. 把模拟器切到目标界面，`BCJH.exe --shot`。
2. `BCJH.exe --label`，窗口里拖框选中按钮（只框图标/文字，别框整条 UI），回车输入名字，例如 `home_start`。
3. 模板存为 `templates/home_start.png`，**保存时中心坐标会自动复制到剪贴板**。
4. 重新 `--shot` 换界面，重复。
5. `BCJH.exe --probe` 看命中分数：正常应 ≥ 0.90，低于 0.80 说明模板选得不好（半透明、会动、太大）。

批量裁（同一界面上有很多按钮时比手拖快）：改 `tools/make_templates.py` 里的
`CENTERS`（中心点，统一 50×110）或 `BOXES`（异形元素给外框），然后：

```bat
.venv\Scripts\python.exe tools\make_templates.py
```

注意：

- 模板必须在**目标分辨率 720×1280、目标画质**下截取；
- 同一按钮不同皮肤/活动各存一份，流程里用 `ctx.find_any(["a","b"])`；
- 加了新模板不用重启脚本，`Matcher` 会热加载。

## 写流程

`bcjh/flow/states.py` 里，一个函数就是一个状态：

```python
@state("home")
def home(ctx):
    if ctx.tap_template("home_start", threshold=0.88):
        return "busy"          # 点到了 → 切到 busy
    return None                # 没看到 → 留在 home
```

引擎每秒截一帧，先处理弹窗，再调当前状态函数；返回新状态名就切换。
`ctx.idle_for(30)` 表示"确实没事干"，主循环会把轮询间隔拉长到 `idle_interval`，CPU 接近 0。

---

## 环境

- Python 3.14（项目内 `.venv`，不污染系统环境）
- 依赖：adbutils 2.12、opencv-python-headless 5.0、numpy 2.5、PyYAML、Pillow、rapidocr 3.10、onnxruntime 1.31
- OCR 模型随 rapidocr 包一起安装，**离线可用**，首次识别约 1–2 秒，之后常驻内存

重装依赖：

```bat
.venv\Scripts\python.exe tools\pip_bootstrap.py install --no-clean -r requirements.txt
```

> `pip_bootstrap.py` 的作用：本机沙箱会让 `tempfile.mkdtemp()` 建出的目录不可写，pip 解包时会 `PermissionError`。
> 这个包装把临时目录换成普通 `makedirs`，其余行为与 pip 一致。直接 `pip install` 会失败时用它。

重新编译入口 exe（一般不需要）：

```bat
powershell -ExecutionPolicy Bypass -File launcher\build.ps1
```

---

## 低配机注意事项

- 模拟器：1 核 / 1.75 GB / 720×1280 / 30 帧 已经比较克制；游戏内画质建议调到最低。
- `--check` 里若显示 `Hyper-V: True`，MuMu 会走 Hyper-V 模式，性能明显下降；不用 WSL2/Docker 的话建议在「Windows 功能」里关掉 Hyper-V 与内核隔离，并确认 BIOS 已开 VT。
- 脚本本身：1 秒 1 帧时，Python 进程约 150–250 MB 内存、个位数 CPU。
- 只在必要的小区域做 OCR；`ocr.enabled` 默认关闭。

## 说明

- 坐标、模板都绑定 720×1280；换分辨率必须重做。
- 游戏更新改 UI 后，模板可能失效，`--probe` 是最快的排查方式。
- 自动化可能违反游戏用户协议，请自行评估风险，建议低频、单账号使用。
