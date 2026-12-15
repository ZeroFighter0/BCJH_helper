# BCJH Studio · 独立模板工作台

独立小工具：**自己连 adb、自己截图**。不读主项目的 `config.yaml`，不经过 `MuMuManager`，
也不依赖 `adbutils / numpy / opencv` —— 只用 `adb.exe` 和 Pillow。

## 目录

```
Studio/
├─ Studio.exe        双击启动（5.5 MB）
├─ _internal/        运行库（约 64 MB，别删）
├─ studio.py         源码
├─ config.json       配置
├─ build.ps1         重新打包
├─ shots/            截图自动存这里
├─ exports/          导出的模板 + manifest.json
└─ logs/             crash.log / adb_diag.txt
```

整个目录可以整体拷走，换台机器只要改 `config.json` 里的 adb 路径。

## 用法

双击 `Studio.exe`，打开后自动截一张当前模拟器画面。

| 操作 | 说明 |
|---|---|
| 截图 | 抓当前画面，可反复点；失败只在右下角红字提示，不弹框 |
| 打开图片 | 用已有截图做模板 |
| 诊断 | 重连 adb、试截一张，过程写到 `logs/adb_diag.txt` |
| 拖框 | 在画面上按住左键拖出选区 |
| 选中 / 移动 | 单击框体，按住拖动可整体移动 |
| 调整大小 | 拖框体四角/四边的小方块 |
| 改名 | 双击列表「名称」，或下方名称框 |
| 改大小 / 位置 | 双击「大小」写 `60x120`、双击「起始」写 `(300, 400)` |
| 预览调边框 | 在预览图上拖四角/四边，主画面同步 |
| 删除 | `Delete` 键或按钮 |
| 导出 | 写到 `exports/<时间戳>/`，路径进剪贴板 |

## 截图流程（不依赖 MuMuManager）

1. `adb devices`；
2. 没有可用设备 → `adb start-server` → `adb connect 127.0.0.1:<ports>` 逐个试；
3. `adb -s <serial> exec-out screencap` 取裸数据（不分配 pty，最快），按 12/16 字节头解析；
4. 失败退回 `exec-out screencap -p`（PNG）；
5. 单次 adb 调用超时 8 秒，失败立刻红字报错，界面不阻塞。

实测（720×1280，连上之后）：**0.45–0.56 秒/帧**。

## 配置

```json
{
  "adb": "",
  "serial": "",
  "ports": [16384, 16416, 5555],
  "timeout": 8,
  "out_dir": "shots",
  "export_dir": "exports"
}
```

- `adb` 留空自动找：MuMu 常见安装位置 → PATH → 常见目录扫 `shell\adb.exe`。
- `serial` 留空自动选：优先 `127.0.0.1:*`，其次 `emulator-*`；都没有就连 `ports`。
- `timeout` 单次 adb 调用超时，网络/模拟器卡住时不用等 30 秒。

## 自己打包

```bat
powershell -ExecutionPolicy Bypass -File build.ps1
```

需要 `.venv` 里装 `pillow pyinstaller`（`requirements.txt`）。

打包方式是 **onedir**：`Studio.exe` + `_internal\`。不用 onefile 的原因——
onefile 每次启动都要把 60 多 MB 解压到 `%TEMP%`，首次要 2–3 秒，
且临时目录被策略限制时直接起不来（`Failed to create parent directory structure`）。

## 排查

点「诊断」，或命令行：

```bat
Studio.exe --diag
```

会打印 adb 路径、版本、设备列表、选中的 serial、状态、试截图耗时。
界面崩溃会写 `logs/crash.log`。
