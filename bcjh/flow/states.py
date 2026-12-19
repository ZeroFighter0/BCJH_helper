"""状态定义。

约定：
    - 每个状态是一个函数 `(ctx) -> 下一个状态名 | None`
    - 返回 None 表示留在当前状态
    - 状态函数必须"先确认画面，再动手"，不要盲目点击

命名以 glossary.txt 为准：代码里只用英文名。
新增状态：写一个 @state("名字") 函数即可，engine 会自动注册。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import time

from ..device.adb import Device
from .context import Ctx
from .scheduler import (
    TIME_FMT,
    has_claimed_daily_gift,
    load_restart_settings,
    load_schedule,
    mark_daily_gift_claimed,
    save_schedule,
    set_next_utc8_midnight,
    set_next_utc8_monday_midnight,
    update_next_run,
)

STATES: dict[str, object] = {}

# 主页判定：左下角的小绿块（工作台导出名 icon_switch），只在主页面出现
ROI_HOME_MARK = (0, 1215, 120, 1280)
# 绿块区域最低亮度：干净主页 114~202，弹窗压暗后只有 5~27，取中间值
HOME_MARK_MIN_MEAN = 60
# 左上角头像（导出名 ProfilePic_Shali）
ROI_AVATAR = (0, 0, 220, 200)
# 玩家信息里「当前主题」右侧的绿色播放按钮（导出名 theme_switch）
ROI_THEME_SWITCH = (440, 860, 620, 1000)
# 主题选择界面里那条横向滑块：左箭头 + 拖拽把手
ROI_DRAG_BAR = (60, 750, 690, 860)
# 拖拽参数：800ms 速度的 60% → 1333ms；终点比箭头再向左 100px（保证一次拖到底）
DRAG_MS = 1333
DRAG_LEFT_EXTRA = 100

# 启动封面「开始游戏」按钮（中心约 361, 954）
ROI_START_GAME = (200, 880, 520, 1030)
# 错误弹窗区域（Error502 / ErrorConfirm）
ROI_ERROR_POPUP = (80, 450, 640, 820)
# 每日签到弹窗「耶！」按钮（DailyGiftYeah，中心约 357, 708）
ROI_DAILY_GIFT_YEAH = (220, 630, 490, 780)
# 每日奖励「呼之玉出」(YuStore) 与「每日福利」(DailyYu / DailyYuYeah)
ROI_YU_STORE = (580, 240, 720, 360)
ROI_DAILY_YU = (100, 1110, 280, 1220)
ROI_DAILY_YU_YEAH = (230, 770, 490, 920)
# 每周奖励「限时礼包」(BundleStore) /「每周免费礼包」(FreeWeeklyGift) /「太棒了」(WeeklyGiftYeah) /「返回」(BundleBack2Home)
ROI_BUNDLE_STORE = (580, 130, 720, 240)
ROI_FREE_WEEKLY_GIFT = (80, 700, 260, 820)
ROI_WEEKLY_GIFT_YEAH = (250, 810, 490, 960)
ROI_BUNDLE_BACK = (620, 80, 720, 200)
RESTART_INTERVAL_SECS = 86400

# 主页「开业」牌匾（默认主题，已裁掉角标，53×21；兼容主页上下偏移 ~826..867）
ROI_OPEN = (280, 790, 435, 910)
# 结束开业贵客弹窗右下角「跳过」(SkipGuest，中心约 557, 1229)
ROI_SKIP_GUEST = (460, 1175, 655, 1275)
# 结束开业结算弹窗「不客气啦」（中心约 360, 1045）
ROI_BUKEQILA = (210, 990, 510, 1100)
# 结束开业「一键收玉」(1ClickYu，中心约 375, 1158)
ROI_1CLICK_YU = (280, 1080, 470, 1230)
# 结束开业「收下啦」(ShouYu，中心约 364, 897)
ROI_SHOU_YU = (230, 820, 500, 970)
# 开业阶段 1：配菜页右下角「确认菜单」（中心约 565, 1228）
ROI_CONFIRM_MENU = (440, 1165, 690, 1280)
# 开业阶段 2：今日菜单弹窗底部「开始营业」（中心约 353, 1226）
ROI_START_COOK = (210, 1160, 500, 1280)
# 营业界面 / 结束营业界面右上角「退」（OpenBack2Home / Back2Open）
ROI_OPEN_BACK = (620, 80, 720, 195)

# 主页「探索」牌匾（默认主题，80×34；兼容主页上下偏移）
ROI_EXPLORE = (40, 930, 210, 1100)
# 探索界面「一键收菜」（中心约 361, 1138）
ROI_1CLICK_HARVEST = (275, 1060, 445, 1215)
POS_1CLICK_HARVEST = (361, 1138)
# 一键收菜弹窗「整理菜地中」（中心约 359, 916）
ROI_EXPLORING = (230, 855, 485, 975)
# 一键收菜弹窗「收菜」（中心约 358, 916）
ROI_HARVEST = (240, 855, 480, 975)
# 收菜后弹窗「确定」（中心约 358, 917）
ROI_HARVEST_CONFIRM = (240, 855, 480, 975)
# 探索界面 01-08 处时间 OCR 固定区域（由 ExploreClock 中心 + Clock07 相对偏移 110×28 确定）
EXPLORE_OCR_SPOTS: list[tuple[str, tuple[int, int, int, int]]] = [
    ("牧场", (318, 359, 428, 387)),   # 01 时钟中心 (289, 371)
    ("作坊", (502, 472, 612, 500)),   # 02 时钟中心 (473, 484)
    ("鸡舍", (188, 591, 298, 619)),   # 03 时钟中心 (159, 603)
    ("菜棚", (482, 711, 592, 739)),   # 04 时钟中心 (453, 723)
    ("猪圈", (148, 808, 258, 836)),   # 05 时钟中心 (119, 820)
    ("菜地", (328, 925, 438, 953)),   # 06 时钟中心 (299, 937)
    ("池塘", (142, 1069, 252, 1097)), # 07 时钟中心 (113, 1081)，对应 Clock07
    ("森林", (478, 1099, 588, 1127)), # 08 时钟中心 (449, 1111)
]
# 探索界面右上角「退」（ExploreBack2Home，中心约 683, 147）
ROI_EXPLORE_BACK = (620, 80, 720, 195)


def state(name: str):
    def deco(fn):
        STATES[name] = fn
        return fn

    return deco


def _open_sub_roi(m_open) -> tuple[int, int, int, int]:
    """根据检测到的「开业」按钮中心，计算其下方「背景 / 营业结束 / 倒计时文本」所在区域。"""
    return (
        max(0, m_open.x - 58),
        max(0, m_open.y + 15),
        min(720, m_open.x + 62),
        min(1280, m_open.y + 50),
    )


def on_homepage(ctx: Ctx) -> bool:
    """是否为主页面 Homepage。

    只靠模板不够：弹窗会把背景压暗，而模板匹配对整体亮度不敏感，
    暗掉的绿块仍能匹配到 1.00。所以再加一道亮度闸门。
    """
    x0, y0, x1, y1 = ROI_HOME_MARK
    region = ctx.frame.gray[y0:y1, x0:x1]
    if float(region.mean()) < HOME_MARK_MIN_MEAN:
        ctx.log.debug("主页标记区域偏暗（均值 %.0f），判定为有弹窗遮挡", float(region.mean()))
        return False
    return ctx.find("icon_switch", roi=ROI_HOME_MARK, threshold=0.90) is not None


def in_player_info(ctx: Ctx) -> bool:
    """是否停在玩家信息面板。"""
    return ctx.find("theme_switch", roi=ROI_THEME_SWITCH, threshold=0.90) is not None


@state("unknown")
def unknown(ctx: Ctx):
    """兜底：按画面认出所处界面，能接就接上，认不出就空转。"""
    if not ctx.matcher.names():
        ctx.log.info("templates/ 为空 —— 先截图，再在工作台里做模板")
        ctx.idle_for(30)
        return None

    if in_player_info(ctx):
        return "avatar_opened"
    if on_homepage(ctx):
        return "home"
    if ctx.find("StartGame", roi=ROI_START_GAME, threshold=0.85):
        return "restart_wait_start_game"
    if ctx.find("LeftArrow_Theme", roi=ROI_DRAG_BAR, threshold=0.90):
        return "theme_select"
    if ctx.find("SkipGuest", roi=ROI_SKIP_GUEST, threshold=0.88):
        return "open_ending_skip_guest"
    if ctx.find("Bukeqila", roi=ROI_BUKEQILA, threshold=0.88):
        return "open_ending_bukeqila"
    # 注意优先级：配菜页同时有 ConfirmMenu 和右上角「退」，必须先判 ConfirmMenu / StartCook
    if ctx.find("ConfirmMenu", roi=ROI_CONFIRM_MENU, threshold=0.88):
        return "open_confirm_menu"
    if ctx.find("StartCook", roi=ROI_START_COOK, threshold=0.88):
        return "open_start_cook"
    if ctx.find("OpenBack2Home", roi=ROI_OPEN_BACK, threshold=0.88):
        return "open_back_home"

    ctx.log.debug("未命中任何状态模板，保持 unknown")
    return None


@state("home")
def home(ctx: Ctx):
    """主页面：检测「开业」→ 立刻判定其下方状态（营业结束 / 未开业 / 营业中）。"""
    if not on_homepage(ctx):
        ctx.log.warning("主页标记丢失（可能被弹窗挡住或已离开主页），回到 unknown")
        return "unknown"

    # 1. 查找「开业」按钮；若原定区域未检测到，先重置一次主页横向位置
    m_open = ctx.find("Open", roi=ROI_OPEN, threshold=0.85)
    if m_open is None:
        avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
        if avatar is not None and not ctx.data.get("home_reset_tried"):
            ctx.log.info("原定区域未检测到「开业」按钮，点击头像并点右侧 300px 重置主页位置")
            ctx.tap_match(avatar)
            ctx.sleep(1.0)
            ctx.capture()
            if in_player_info(ctx):
                reset_x = min(int(ctx.cfg.screen.width) - 5, avatar.x + 300)
                ctx.tap(reset_x, avatar.y)
                ctx.sleep(1.0)
                ctx.data["home_reset_tried"] = True
            return None

        ctx.log.warning("在主页未匹配到「开业」按钮，转入重启设置检查主题")
        ctx.data["home_reset_tried"] = False
        return "restart_check_theme"

    ctx.data["home_reset_tried"] = False

    # 2. 立刻检测「开业」按钮下方区域，优先级：营业结束(EndOpen) > 未营业(NotOpen/NotOpen_night) > OCR识别营业时间
    sub_roi = _open_sub_roi(m_open)

    m_ending = ctx.find("EndOpen", roi=sub_roi, threshold=0.85)
    if m_ending is not None:
        ctx.data["open_status"] = "营业结束"
        ctx.log.info("状态记录: 营业结束 (%.2f) → 点击「开业」并等待 7s", m_ending.score)
        ctx.tap_match(m_open)
        ctx.sleep(7.0)
        ctx.capture()
        ctx.data["open_retries"] = 0
        return "open_ending_skip_guest"

    m_not_open = ctx.find_any(["NotOpen", "NotOpen_night"], roi=sub_roi, threshold=0.85)
    if m_not_open is not None:
        ctx.data["open_status"] = "未开业"
        ctx.tap_match(m_open)
        ctx.sleep(1.0)
        ctx.capture()

        if on_homepage(ctx):
            ctx.log.info("点击「开业」后仍在主页面，下一轮重试")
            return None

        ctx.data["open_retries"] = 0
        ctx.log.info("状态记录: 未开业 (%s %.2f) → 点击「开业」进入确认菜单流程", m_not_open.name, m_not_open.score)
        if ctx.find("StartCook", roi=ROI_START_COOK, threshold=0.88):
            return "open_start_cook"
        return "open_confirm_menu"

    # 3. 既非「背景」也非「营业结束」→ 判定为「营业中」，OCR 识别剩余时间并写入调度配置，交还调度器
    ctx.data["open_status"] = "营业中"
    raw_text, secs = ctx.time_seconds(sub_roi)
    delay = secs if (secs is not None and secs > 0) else 30
    next_dt = update_next_run(ctx.cfg.root / "config" / "user.yaml", "open", delay)
    if secs is not None and secs > 0:
        ctx.log.info(
            "状态记录: 营业中 | OCR 识别: %r -> 延后 %d 秒，下次开业: %s",
            raw_text, delay, next_dt.strftime(TIME_FMT),
        )
    else:
        ctx.log.warning(
            "状态记录: 营业中 | OCR 识别: %r (未解析出有效时间)，延后 %d 秒，下次开业: %s",
            raw_text, delay, next_dt.strftime(TIME_FMT),
        )
    return "scheduler"


SCHEDULER_LOG_INTERVAL = 300.0


def _sleep_control(ctx: Ctx, sched_path: Path, sched: dict[str, datetime], now: datetime) -> None:
    """隐式休眠控制：距最近任务超过重启间隔时，提前设定分钟数安排重启并关闭游戏与模拟器。"""
    interval_min, lead_min = load_restart_settings(sched_path)
    threshold_secs = interval_min * 60.0
    lead_secs = lead_min * 60.0

    earliest_task, earliest_dt = min(sched.items(), key=lambda kv: kv[1])
    gap = (earliest_dt - now).total_seconds()
    if gap <= threshold_secs:
        return

    if earliest_task != "restart":
        wake_dt = earliest_dt - timedelta(seconds=lead_secs)
        if abs((sched["restart"] - wake_dt).total_seconds()) > 5:
            sched["restart"] = wake_dt
            save_schedule(sched_path, sched)
            ctx.log.info(
                "休眠控制：距下次「%s」还有 %.0f 秒（>%.1f分钟），已将重启时间设为 %s（提前 %.1f 分钟）",
                earliest_task,
                gap,
                interval_min,
                wake_dt.strftime(TIME_FMT),
                lead_min,
            )

    pkg = str(ctx.cfg.game.package or "")
    if pkg and ctx.dev is not None:
        try:
            ctx.dev.stop_app(pkg)
        except Exception as e:
            ctx.log.debug("关闭游戏时忽略异常: %s", e)

    if ctx.mumu is not None and ctx.mumu.is_running():
        ctx.log.info("休眠控制：关闭游戏与 MuMu 模拟器进入休眠")
        try:
            if ctx.dev is not None:
                ctx.dev.close()
        except Exception:
            pass
        ctx.dev = None
        if ctx.engine is not None:
            ctx.engine.dev = None
        ctx.mumu.stop()


@state("scheduler")
def scheduler(ctx: Ctx):
    """主调度器：读取 config/user.yaml，按时间从早到晚触发重启设置、开业或探索任务。"""
    sched_path: Path = ctx.cfg.root / "config" / "user.yaml"
    sched = load_schedule(sched_path)
    now = datetime.now()

    for task_key, next_dt in sorted(sched.items(), key=lambda kv: kv[1]):
        if now >= next_dt:
            ctx.data["scheduler_last_log"] = 0.0
            if task_key == "restart":
                ctx.log.info("调度器触发「重启设置」(计划 %s <= 当前 %s)", next_dt.strftime(TIME_FMT), now.strftime(TIME_FMT))
                return "restart_setup"
            if ctx.mumu is not None and not ctx.mumu.is_running():
                ctx.log.info("调度器触发「%s」，但模拟器未启动，先执行重启设置", task_key)
                return "restart_setup"
            if ctx.dev is None and ctx.mumu is not None:
                try:
                    serial = ctx.mumu.serial
                    if serial:
                        dev = Device(serial, ctx.cfg.adb).connect()
                        ctx.dev = dev
                        if ctx.engine is not None:
                            ctx.engine.dev = dev
                except Exception as e:
                    ctx.log.warning("调度器连接已运行的模拟器失败: %s", e)
            if ctx.dev is None:
                ctx.log.info("调度器触发「%s」，但设备未就绪，先执行重启设置", task_key)
                return "restart_setup"
            if task_key == "open":
                ctx.log.info("调度器触发「开业」(计划 %s <= 当前 %s)", next_dt.strftime(TIME_FMT), now.strftime(TIME_FMT))
                return "home"
            if task_key == "explore":
                ctx.log.info("调度器触发「探索」(计划 %s <= 当前 %s)", next_dt.strftime(TIME_FMT), now.strftime(TIME_FMT))
                return "harvest_home"
            if task_key == "daily_reward":
                ctx.log.info("调度器触发「每日奖励」(计划 %s <= 当前 %s)", next_dt.strftime(TIME_FMT), now.strftime(TIME_FMT))
                return "daily_reward_home"
            if task_key == "weekly_reward":
                ctx.log.info("调度器触发「每周奖励」(计划 %s <= 当前 %s)", next_dt.strftime(TIME_FMT), now.strftime(TIME_FMT))
                return "weekly_reward_home"

    _sleep_control(ctx, sched_path, sched, now)
    sched = load_schedule(sched_path)
    ordered = sorted(sched.items(), key=lambda kv: kv[1])
    remain = max(0.0, (ordered[0][1] - now).total_seconds())
    now_ts = time.time()
    last_log = float(ctx.data.get("scheduler_last_log", 0.0))
    if now_ts - last_log >= SCHEDULER_LOG_INTERVAL:
        ctx.data["scheduler_last_log"] = now_ts
        summary = " | ".join(f"{k} {dt.strftime(TIME_FMT)}" for k, dt in ordered)
        ctx.log.info("调度器等待中: %s（最近还需 %.0f 秒）", summary, remain)
    ctx.idle_for(min(max(1.0, remain), float(ctx.cfg.loop.idle_interval)))
    return None


# ====================================================================== 重启设置
def launch_and_verify_game(
    dev: Device,
    mumu,
    pkg: str,
    activity: str,
    sleep_fn,
    log,
    max_attempts: int = 3,
) -> bool:
    """启动游戏并在 5 秒后检测是否在前台运行，未启动则再次启动。"""
    for attempt in range(1, max_attempts + 1):
        if attempt == 1:
            log.info("启动游戏 %s", pkg)
            dev.start_app(pkg, activity)
        else:
            log.warning("游戏未成功启动，第 %d/%d 次重新启动 %s", attempt, max_attempts, pkg)
            if mumu is not None:
                mumu.launch_app(pkg)
            else:
                dev.start_app(pkg, activity)
        sleep_fn(5.0)
        cur = dev.app_current()
        if cur == pkg:
            log.info("启动后 5 秒检测：游戏已正确启动 (%s)", pkg)
            return True
        log.warning("启动后 5 秒检测：游戏未在前台 (当前: %s)", cur or "桌面")
    return False


@state("restart_setup")
def restart_setup(ctx: Ctx):
    """重启设置第 1 步：按「模拟器是否启动 > 游戏本体是否启动 > 是否处于主页」顺序判断并恢复。"""
    # 1. 模拟器是否启动
    if ctx.mumu is not None and not ctx.mumu.is_running():
        ctx.log.info("重启设置：启动 MuMu 模拟器")
        ctx.mumu.start(silent=bool(ctx.cfg.emulator.get("silent_launch", True)))
        deadline = time.time() + float(ctx.cfg.emulator.boot_timeout)
        while time.time() < deadline:
            try:
                if ctx.mumu.is_android_started() and ctx.mumu.serial:
                    break
            except Exception:
                pass
            ctx.sleep(2.0)

    if ctx.dev is None and ctx.mumu is not None:
        serial = ctx.mumu.serial
        if serial:
            dev = Device(serial, ctx.cfg.adb).connect()
            ctx.dev = dev
            if ctx.engine is not None:
                ctx.engine.dev = dev
            if not dev.boot_completed():
                ctx.mumu.wait_boot(dev.shell, timeout=float(ctx.cfg.emulator.boot_timeout))

    # 2. 游戏本体是否启动
    pkg = str(ctx.cfg.game.package or "")
    just_started = bool(ctx.data.pop("game_just_started", False))
    if not just_started and pkg and ctx.dev is not None:
        cur = ctx.dev.app_current()
        if cur != pkg:
            ctx.log.info("重启设置：游戏未在前台(%s)，准备启动游戏 %s", cur or "桌面", pkg)
            if not launch_and_verify_game(
                ctx.dev,
                ctx.mumu,
                pkg,
                str(ctx.cfg.game.activity or ""),
                ctx.sleep,
                ctx.log,
            ):
                ctx.log.error("重启设置：多次启动游戏仍未进入前台，下一轮重试")
                return None
            just_started = True

    if just_started:
        ctx.log.info("重启设置：游戏已启动，等待 20 秒后开始截图检测「开始游戏」…")
        ctx.sleep(20.0)
        return "restart_wait_start_game"

    # 3. 模拟器和游戏均已启动：先匹配错误弹窗，再判断是否处于主页
    ctx.capture()
    m_err = ctx.find("Error502", roi=ROI_ERROR_POPUP, threshold=0.85)
    if m_err is not None:
        ctx.log.warning("重启设置：检测到「Error502」错误弹窗 (%.2f)", m_err.score)
        m_confirm = ctx.find("ErrorConfirm", roi=ROI_ERROR_POPUP, threshold=0.85)
        if m_confirm is not None:
            ctx.log.info("重启设置：点击「ErrorConfirm」(%.2f)，等待 25 秒后检测「开始游戏」…", m_confirm.score)
            ctx.tap_match(m_confirm)
        else:
            ctx.log.warning("重启设置：未匹配到「ErrorConfirm」，仍等待 25 秒后检测「开始游戏」…")
        ctx.sleep(25.0)
        return "restart_wait_start_game"

    if on_homepage(ctx):
        ctx.log.info("重启设置：游戏已在主页面，直接进行主页与主题检查")
        return "restart_check_theme"

    if ctx.find("StartGame", roi=ROI_START_GAME, threshold=0.85):
        return "restart_wait_start_game"

    ctx.log.info("重启设置：游戏已启动但未在主页，等待 25 秒后检测「开始游戏」按钮…")
    ctx.sleep(25.0)
    return "restart_wait_start_game"


@state("restart_wait_start_game")
def restart_wait_start_game(ctx: Ctx):
    """重启设置第 2 步：以 1s 间隔检测并点击「开始游戏」(StartGame)。"""
    if on_homepage(ctx):
        ctx.log.info("重启设置：已进入主页面，进行主页与主题检查")
        return "restart_check_theme"

    m = ctx.find("StartGame", roi=ROI_START_GAME, threshold=0.85)
    if m is not None:
        ctx.tap_match(m)
        ctx.log.info("重启设置：点击「开始游戏」(%.2f)，等待进入主页", m.score)
        ctx.sleep(2.0)
        ctx.capture()
        sched_path = ctx.cfg.root / "config" / "user.yaml"
        if not has_claimed_daily_gift(sched_path):
            ctx.data["daily_gift_retries"] = 0
            ctx.log.info("重启设置：今日(UTC+8)首次登录，进入每日签到检测")
            return "restart_daily_gift"
        return "restart_wait_homepage"

    ctx.log.info("重启设置：未见「开始游戏」，1s 后重试")
    return None


@state("restart_daily_gift")
def restart_daily_gift(ctx: Ctx):
    """每日首次登录（UTC+8）：等待点击 DailyGiftYeah，1s 后点击头像右侧回到主页。"""
    sched_path = ctx.cfg.root / "config" / "user.yaml"
    if on_homepage(ctx):
        mark_daily_gift_claimed(sched_path)
        ctx.log.info("重启设置：已直接进入主页，标记今日(UTC+8)签到已处理")
        return "restart_check_theme"

    m = ctx.find("DailyGiftYeah", roi=ROI_DAILY_GIFT_YEAH, threshold=0.88)
    if m is not None:
        ctx.tap_match(m)
        ctx.log.info("重启设置：点击每日签到「耶！」(%.2f)，等待 1s 后点头像右侧回主页", m.score)
        ctx.sleep(1.0)
        avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
        reset_x = min(int(ctx.cfg.screen.width) - 5, (avatar.x + 300) if avatar else 350)
        reset_y = avatar.y if avatar else 51
        ctx.tap(reset_x, reset_y)
        mark_daily_gift_claimed(sched_path)
        ctx.sleep(1.0)
        ctx.capture()
        return "restart_wait_homepage"

    retries = int(ctx.data.get("daily_gift_retries", 0)) + 1
    ctx.data["daily_gift_retries"] = retries
    if retries >= 15:
        mark_daily_gift_claimed(sched_path)
        ctx.log.warning("重启设置：等待「DailyGiftYeah」超时，继续检查主页")
        return "restart_wait_homepage"
    ctx.sleep(1.0)
    return None


@state("restart_wait_homepage")
def restart_wait_homepage(ctx: Ctx):
    """重启设置第 3 步：等待进入主页面。"""
    if on_homepage(ctx):
        ctx.log.info("重启设置：已确认到达主页面，开始主页与主题检查")
        return "restart_check_theme"
    ctx.sleep(1.0)
    return None


@state("restart_check_theme")
def restart_check_theme(ctx: Ctx):
    """重启设置第 4 步：主页检测与默认主题切换。"""
    if not on_homepage(ctx):
        ctx.log.warning("重启设置：未在主页面，等待重新确认")
        ctx.sleep(1.0)
        return None

    m_open = ctx.find("Open", roi=ROI_OPEN, threshold=0.85)
    if m_open is None:
        avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
        if avatar is None:
            ctx.log.warning("重启设置：在主页未匹配到「开业」且未匹配到头像模板，稍后重试")
            return None

        if not ctx.data.get("home_reset_tried"):
            ctx.log.info("重启设置：未检测到「开业」，点击头像并点右侧 300px 重置主页位置")
            ctx.tap_match(avatar)
            ctx.sleep(1.0)
            ctx.capture()
            if not in_player_info(ctx):
                ctx.log.warning("点击头像后没进入玩家信息，下一轮重试")
                return None

            reset_x = min(int(ctx.cfg.screen.width) - 5, avatar.x + 300)
            ctx.log.info("点击头像右侧 300px (%d, %d) 重置主页位置", reset_x, avatar.y)
            ctx.tap(reset_x, avatar.y)
            ctx.sleep(1.0)
            ctx.data["home_reset_tried"] = True
            return None

        if not ctx.theme_checked and not ctx.theme_switched:
            ctx.log.info("重启设置：重置后仍未检测到默认主题「开业」，进入玩家信息切换至默认主题")
            ctx.tap_match(avatar)
            ctx.sleep(1.0)
            ctx.capture()
            if not in_player_info(ctx):
                ctx.log.warning("点击头像后没进入玩家信息，下一轮重试")
                return None
            ctx.log.info("点击头像 → 玩家信息 (%.2f)", avatar.score)
            return "avatar_opened"

        ctx.log.warning("重启设置：仍未匹配到「开业」，重置标记后重试")
        ctx.data["home_reset_tried"] = False
        return None

    ctx.data["home_reset_tried"] = False
    ctx.theme_checked = True
    next_dt = update_next_run(ctx.cfg.root / "config" / "user.yaml", "restart", RESTART_INTERVAL_SECS)
    ctx.log.info("重启设置完成：已确认默认主题「开业」(%.2f)，下次重启: %s", m_open.score, next_dt.strftime(TIME_FMT))

    if ctx.data.get("standalone_restart"):
        ctx.log.info("重启设置独立运行完成，自动停止")
        if ctx.engine is not None:
            ctx.engine.stop()
        return None
    return "scheduler"


@state("avatar_opened")
def avatar_opened(ctx: Ctx):
    """玩家信息：点「当前主题」右边的绿色按钮，进入主题选择。"""
    m = ctx.find("theme_switch", roi=ROI_THEME_SWITCH, threshold=0.90)
    if m is None:
        ctx.log.debug("玩家信息里没找到主题切换按钮，稍后重试")
        return None

    ctx.tap_match(m)
    ctx.sleep(1.0)
    # 点对了的话这个按钮会从画面上消失（切换到主题选择界面）
    if ctx.matcher.find(ctx.capture(), "theme_switch", ROI_THEME_SWITCH, threshold=0.90):
        ctx.log.warning("主题按钮仍在，点击未生效，下一轮重试")
        return None

    ctx.log.info("点击主题切换 → 主题选择 (%.2f)", m.score)
    return "theme_select"


@state("theme_select")
def theme_select(ctx: Ctx):
    """主题选择：把滑块把手一路向左拖到箭头位置，直到左箭头消失（回到默认主题）。"""
    arrow = ctx.find("LeftArrow_Theme", roi=ROI_DRAG_BAR, threshold=0.90)
    if arrow is None:
        ctx.log.info("左侧箭头已消失 → 已到默认主题")
        return "theme_done"

    knob = ctx.find("DragButton_Theme", roi=ROI_DRAG_BAR, threshold=0.90)
    if knob is None:
        ctx.log.warning("没找到拖拽把手，稍后重试")
        return None

    # 水平向左拖：保持把手的 y，终点取箭头的 x 再向左 100px，慢速拖（1333ms）
    x2 = max(5, arrow.x - DRAG_LEFT_EXTRA)
    ctx.log.info("拖动把手 (%d,%d) → (%d,%d)  %dms", knob.x, knob.y, x2, knob.y, DRAG_MS)
    ctx.dev.swipe(knob.x, knob.y, x2, knob.y, ms=DRAG_MS)
    ctx.sleep(1.0)

    ctx.capture()
    if ctx.find("LeftArrow_Theme", roi=ROI_DRAG_BAR, threshold=0.90) is None:
        ctx.log.info("左箭头消失 → 已到默认主题")
        return "theme_done"

    ctx.log.info("左箭头还在，再拖一次")
    return None


@state("theme_done")
def theme_done(ctx: Ctx):
    """默认主题已选中：连按两次返回（间隔 1 秒），回到主页面继续业务流程。"""
    for _ in range(2):
        ctx.dev.key("back")
        ctx.sleep(1.0)

    ctx.theme_switched = True
    ctx.capture()
    if on_homepage(ctx):
        ctx.log.info("已切换默认主题并回到主页面，继续检测「开业」按钮")
        return "restart_check_theme"

    ctx.log.warning("两次返回后不在主页面，交给 unknown 重新判断")
    return "unknown"


@state("open_ending_skip_guest")
def open_ending_skip_guest(ctx: Ctx):
    """结束开业前置：检测并点击跳过贵客（SkipGuest），未检测到则直接进入不客气啦。"""
    m = ctx.find("SkipGuest", roi=ROI_SKIP_GUEST, threshold=0.88)
    if m is not None:
        ctx.tap_match(m)
        ctx.sleep(1.0)
        ctx.capture()
        ctx.log.info("点击「跳过」(%.2f) → 进入不客气啦阶段", m.score)
    else:
        ctx.log.info("未检测到「跳过」，直接进入不客气啦阶段")
    return "open_ending_bukeqila"


@state("open_ending_bukeqila")
def open_ending_bukeqila(ctx: Ctx):
    """结束开业阶段 1：点击结算弹窗「不客气啦」(Bukeqila)。"""
    m = ctx.find("Bukeqila", roi=ROI_BUKEQILA, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("open_retries", 0)) + 1
        ctx.data["open_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「不客气啦」按钮 (%d/3)", retries)
            return None

        ctx.data["open_retries"] = 0
        if ctx.find("Back2Open", roi=ROI_OPEN_BACK, threshold=0.88):
            return "open_ending_back"
        ctx.log.warning("未找到「不客气啦」，交给 unknown 重新判断")
        return "unknown"

    ctx.data["open_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if ctx.find("Bukeqila", roi=ROI_BUKEQILA, threshold=0.88) is not None:
        ctx.log.warning("「不客气啦」仍在，点击未生效，下一轮重试")
        return None

    m_yu = ctx.find("1ClickYu", roi=ROI_1CLICK_YU, threshold=0.85)
    if m_yu is not None:
        ctx.log.info("点击「不客气啦」(%.2f) → 检测到「一键收玉」(%.2f)，点击并等待 5 秒…", m.score, m_yu.score)
        ctx.tap_match(m_yu)
        ctx.sleep(5.0)
        ctx.capture()
        return "open_ending_shou_yu"

    ctx.log.info("点击「不客气啦」 → 未见「一键收玉」，进入退回开业阶段 (%.2f)", m.score)
    return "open_ending_back"


@state("open_ending_shou_yu")
def open_ending_shou_yu(ctx: Ctx):
    """结束开业阶段 1.5：点击收玉弹窗「收下啦」(ShouYu)，之后退回开业/主页。"""
    m = ctx.find("ShouYu", roi=ROI_SHOU_YU, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("open_retries", 0)) + 1
        ctx.data["open_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「收下啦」按钮 (%d/3)", retries)
            return None

        ctx.data["open_retries"] = 0
        ctx.log.warning("未找到「收下啦」，尝试继续退回开业阶段")
        return "open_ending_back"

    ctx.data["open_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if ctx.find("ShouYu", roi=ROI_SHOU_YU, threshold=0.88) is not None:
        ctx.log.warning("「收下啦」仍在，点击未生效，下一轮重试")
        return None

    ctx.log.info("点击「收下啦」 → 退回开业阶段 (%.2f)", m.score)
    return "open_ending_back"


@state("open_ending_back")
def open_ending_back(ctx: Ctx):
    """结束开业阶段 2：点击右上角「退」(Back2Open)，将状态转为「未开业」。"""
    if on_homepage(ctx):
        ctx.data["open_retries"] = 0
        ctx.data["open_status"] = "未开业"
        ctx.log.info("状态切换: 营业结束 -> 未开业（已回到主页面）")
        return "home"

    m = ctx.find("Back2Open", roi=ROI_OPEN_BACK, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("open_retries", 0)) + 1
        ctx.data["open_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「退回开业」按钮 (%d/3)", retries)
            return None

        ctx.data["open_retries"] = 0
        ctx.log.warning("未找到「退回开业」，交给 unknown 重新判断")
        return "unknown"

    ctx.data["open_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(3.0)
    ctx.capture()
    if on_homepage(ctx):
        ctx.data["open_status"] = "未开业"
        ctx.log.info("点击「退回开业」成功 (%.2f)，状态切换: 营业结束 -> 未开业", m.score)
        return "home"
    if ctx.find("ConfirmMenu", roi=ROI_CONFIRM_MENU, threshold=0.88):
        ctx.data["open_status"] = "未开业"
        ctx.log.info("点击「退回开业」成功 (%.2f)，状态切换: 营业结束 -> 未开业（已进入配菜页）", m.score)
        return "open_confirm_menu"
    if ctx.find("Back2Open", roi=ROI_OPEN_BACK, threshold=0.88) is not None:
        ctx.log.warning("「退回开业」仍在，点击未生效，下一轮重试")
        return None

    ctx.log.warning("点击「退回开业」后未确认画面，交给 unknown 重新判断")
    return "unknown"


@state("open_confirm_menu")
def open_confirm_menu(ctx: Ctx):
    """开业阶段 1：点击右下角「确认菜单」(ConfirmMenu)。"""
    m = ctx.find("ConfirmMenu", roi=ROI_CONFIRM_MENU, threshold=0.88)
    if m is None:
        if ctx.find("StartCook", roi=ROI_START_COOK, threshold=0.88):
            ctx.data["open_retries"] = 0
            return "open_start_cook"

        retries = int(ctx.data.get("open_retries", 0)) + 1
        ctx.data["open_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「确认菜单」按钮 (%d/3)", retries)
            return None

        ctx.data["open_retries"] = 0
        if ctx.find("OpenBack2Home", roi=ROI_OPEN_BACK, threshold=0.88):
            ctx.log.info("未见「确认菜单」但已在营业界面（可能正在营业中），直接返回主页")
            return "open_back_home"

        ctx.log.warning("未找到「确认菜单」，交给 unknown 重新判断")
        return "unknown"

    ctx.data["open_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if ctx.find("ConfirmMenu", roi=ROI_CONFIRM_MENU, threshold=0.88) is not None:
        ctx.log.warning("「确认菜单」仍在，点击未生效，下一轮重试")
        return None

    ctx.log.info("点击「确认菜单」 → 开始营业阶段 (%.2f)", m.score)
    return "open_start_cook"


@state("open_start_cook")
def open_start_cook(ctx: Ctx):
    """开业阶段 2：点击底部「开始营业」(StartCook)。"""
    m = ctx.find("StartCook", roi=ROI_START_COOK, threshold=0.88)
    if m is None:
        if ctx.find("ConfirmMenu", roi=ROI_CONFIRM_MENU, threshold=0.88):
            ctx.data["open_retries"] = 0
            return "open_confirm_menu"

        retries = int(ctx.data.get("open_retries", 0)) + 1
        ctx.data["open_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「开始营业」按钮 (%d/3)", retries)
            return None

        ctx.data["open_retries"] = 0
        if ctx.find("OpenBack2Home", roi=ROI_OPEN_BACK, threshold=0.88):
            return "open_back_home"

        ctx.log.warning("未找到「开始营业」，交给 unknown 重新判断")
        return "unknown"

    ctx.data["open_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if ctx.find("StartCook", roi=ROI_START_COOK, threshold=0.88) is not None:
        ctx.log.warning("「开始营业」仍在，点击未生效，下一轮重试")
        return None

    ctx.log.info("点击「开始营业」 → 返回主页阶段 (%.2f)", m.score)
    return "open_back_home"


@state("open_back_home")
def open_back_home(ctx: Ctx):
    """开业阶段 3：点击右上角「退」(OpenBack2Home) 返回主页面。"""
    if on_homepage(ctx):
        ctx.data["open_retries"] = 0
        ctx.log.info("已在主页面 → 回到 home 读取开业剩余时间")
        return "home"

    m = ctx.find("OpenBack2Home", roi=ROI_OPEN_BACK, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("open_retries", 0)) + 1
        ctx.data["open_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待右上角「退」按钮 (%d/3)", retries)
            return None

        ctx.data["open_retries"] = 0
        ctx.log.warning("营业界面未找到「退」按钮，交给 unknown 重新判断")
        return "unknown"

    ctx.data["open_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if on_homepage(ctx):
        ctx.log.info("点击「退」返回主页 (%.2f) → 回到 home 读取开业剩余时间", m.score)
        return "home"
    if ctx.find("OpenBack2Home", roi=ROI_OPEN_BACK, threshold=0.88) is not None:
        ctx.log.warning("「退」按钮仍在，点击未生效，下一轮重试")
        return None

    ctx.sleep(1.0)
    ctx.capture()
    if on_homepage(ctx):
        ctx.log.info("点击「退」返回主页 (%.2f) → 回到 home 读取开业剩余时间", m.score)
        return "home"

    ctx.log.warning("点击「退」后未确认主页，交给 unknown 重新判断")
    return "unknown"


@state("flow_done")
def flow_done(ctx: Ctx):
    """兼容占位：交还调度器。"""
    return "scheduler"


# ====================================================================== 收菜流程（test2）
@state("harvest_home")
def harvest_home(ctx: Ctx):
    """收菜第 1 步：在主页面点击「探索」(Explore)。"""
    if not on_homepage(ctx):
        ctx.log.warning("不在主页面，等待或重试")
        return None

    m = ctx.find("Explore", roi=ROI_EXPLORE, threshold=0.85)
    if m is None:
        avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
        if avatar is not None and not ctx.data.get("harvest_reset_tried"):
            ctx.log.info("未检测到「探索」按钮，点击头像并点右侧 300px 重置主页位置")
            ctx.tap_match(avatar)
            ctx.sleep(1.0)
            ctx.capture()
            if in_player_info(ctx):
                reset_x = min(int(ctx.cfg.screen.width) - 5, avatar.x + 300)
                ctx.tap(reset_x, avatar.y)
                ctx.sleep(1.0)
                ctx.data["harvest_reset_tried"] = True
            return None
        ctx.log.warning("在主页未匹配到「探索」按钮，稍后重试")
        ctx.data["harvest_reset_tried"] = False
        return None

    ctx.data["harvest_reset_tried"] = False
    ctx.data["harvest_retries"] = 0
    ctx.data["1click_harvest_pos"] = (m.x, m.y)
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「探索」 → 一键收菜阶段 (%.2f)", m.score)
    return "harvest_1click"


@state("harvest_1click")
def harvest_1click(ctx: Ctx):
    """收菜第 2 步：点击「一键收菜」(1ClickHarvest)。"""
    m = ctx.find("1ClickHarvest", roi=ROI_1CLICK_HARVEST, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("harvest_retries", 0)) + 1
        ctx.data["harvest_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「一键收菜」按钮 (%d/3)", retries)
            return None
        ctx.data["harvest_retries"] = 0
        ctx.log.warning("未找到「一键收菜」按钮")
        return None

    ctx.data["harvest_retries"] = 0
    ctx.data["1click_harvest_pos"] = (m.x, m.y)
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「一键收菜」 → 收菜确认阶段 (%.2f)", m.score)
    return "harvest_do"


@state("harvest_do")
def harvest_do(ctx: Ctx):
    """收菜第 3 步：先检测「整理菜地中」(Exploring)，有则点一键收菜坐标结束；否则点击「收菜」。"""
    m_exp = ctx.find("Exploring", roi=ROI_EXPLORING, threshold=0.88)
    if m_exp is not None:
        ctx.data["harvest_retries"] = 0
        x, y = ctx.data.get("1click_harvest_pos", POS_1CLICK_HARVEST)
        ctx.log.info("检测到「整理菜地中」(%.2f)，点击一键收菜坐标 (%d, %d)", m_exp.score, x, y)
        ctx.tap(x, y)
        ctx.sleep(1.0)
        ctx.capture()
        return "harvest_ocr"

    m = ctx.find("Harvest", roi=ROI_HARVEST, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("harvest_retries", 0)) + 1
        ctx.data["harvest_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「收菜」按钮 (%d/3)", retries)
            return None
        ctx.data["harvest_retries"] = 0
        ctx.log.warning("未找到「收菜」按钮")
        return None

    ctx.data["harvest_retries"] = 0
    ctx.data["1click_harvest_pos"] = (m.x, m.y)
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「收菜」 → 确定阶段 (%.2f)", m.score)
    return "harvest_confirm"


@state("harvest_confirm")
def harvest_confirm(ctx: Ctx):
    """收菜第 4 步：点击「确定」(Confirm)。"""
    m = ctx.find("Confirm", roi=ROI_HARVEST_CONFIRM, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("harvest_retries", 0)) + 1
        ctx.data["harvest_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「确定」按钮 (%d/3)", retries)
            return None
        ctx.data["harvest_retries"] = 0
        ctx.log.warning("未找到「确定」按钮")
        return None

    ctx.data["harvest_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「确定」(%.2f) → 进入探索 8 处时间 OCR 识别", m.score)
    return "harvest_ocr"


@state("harvest_ocr")
def harvest_ocr(ctx: Ctx):
    """收菜第 5 步：直接读取探索界面 01-08 固定坐标的时间 OCR，并取最短秒数。"""
    times: list[int] = []
    for name, roi in EXPLORE_OCR_SPOTS:
        raw_text, secs = ctx.time_seconds(roi)
        if secs is not None and secs > 0:
            times.append(secs)
            ctx.log.info("%s剩余%d秒（OCR: %r）", name, secs, raw_text)
        else:
            ctx.log.info("%s未识别到剩余时间（OCR: %r）", name, raw_text)

    if times:
        wait_secs = min(times)
        ctx.log.info("探索 OCR 完成（有效 %d/8 处），最短等待时间: %d 秒", len(times), wait_secs)
    else:
        wait_secs = 60
        ctx.log.warning("探索 OCR 未解析出任何有效时间，兜底等待 %d 秒", wait_secs)

    ctx.data["harvest_wait_secs"] = wait_secs
    ctx.data["harvest_retries"] = 0
    return "harvest_back_home"


@state("harvest_back_home")
def harvest_back_home(ctx: Ctx):
    """收菜第 6 步：点击右上角「退」(ExploreBack2Home) 返回主页并更新调度时间，交还调度器。"""
    if on_homepage(ctx):
        wait_secs = int(ctx.data.get("harvest_wait_secs", 60))
        next_dt = update_next_run(ctx.cfg.root / "config" / "user.yaml", "explore", wait_secs)
        ctx.log.info("已回到主页 | 下次探索时间: %s（等待 %d 秒）", next_dt.strftime(TIME_FMT), wait_secs)
        return "scheduler"

    m = ctx.find("ExploreBack2Home", roi=ROI_EXPLORE_BACK, threshold=0.88)
    if m is None:
        retries = int(ctx.data.get("harvest_retries", 0)) + 1
        ctx.data["harvest_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「探索返回主页」按钮 (%d/3)", retries)
            return None
        ctx.data["harvest_retries"] = 0
        ctx.log.warning("未找到「探索返回主页」按钮")
        return None

    ctx.data["harvest_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if on_homepage(ctx):
        wait_secs = int(ctx.data.get("harvest_wait_secs", 60))
        next_dt = update_next_run(ctx.cfg.root / "config" / "user.yaml", "explore", wait_secs)
        ctx.log.info("点击「退」返回主页 (%.2f) | 下次探索时间: %s（等待 %d 秒）", m.score, next_dt.strftime(TIME_FMT), wait_secs)
        return "scheduler"

    ctx.log.warning("点击「探索返回主页」后未确认主页，下一轮重试")
    return None


@state("harvest_done")
def harvest_done(ctx: Ctx):
    """收菜结束占位：交还调度器。"""
    return "scheduler"


# ====================================================================== 每日奖励流程
@state("daily_reward_home")
def daily_reward_home(ctx: Ctx):
    """每日奖励第 1 步：在主页面点击「集市」(Market)。"""
    if not on_homepage(ctx):
        ctx.log.warning("不在主页面，等待或重试")
        return None

    m = ctx.find("Market", threshold=0.85)
    if m is None:
        avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
        if avatar is not None and not ctx.data.get("daily_reward_reset_tried"):
            ctx.log.info("未检测到「集市」按钮，点击头像并点右侧 300px 重置主页位置")
            ctx.tap_match(avatar)
            ctx.sleep(1.0)
            ctx.capture()
            if in_player_info(ctx):
                reset_x = min(int(ctx.cfg.screen.width) - 5, avatar.x + 300)
                ctx.tap(reset_x, avatar.y)
                ctx.sleep(1.0)
                ctx.data["daily_reward_reset_tried"] = True
            return None
        ctx.log.warning("在主页未匹配到「集市」按钮，稍后重试")
        ctx.data["daily_reward_reset_tried"] = False
        return None

    ctx.data["daily_reward_reset_tried"] = False
    ctx.data["daily_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「集市」 → 一键全买阶段 (%.2f)", m.score)
    return "daily_reward_all_buy"


@state("daily_reward_all_buy")
def daily_reward_all_buy(ctx: Ctx):
    """每日奖励第 2 步：点击「一键全买」(1ClickAllBuy)。"""
    m = ctx.find("1ClickAllBuy", threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
        ctx.data["daily_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「一键全买」按钮 (%d/3)", retries)
            return None
        ctx.data["daily_reward_retries"] = 0
        ctx.log.warning("未找到「一键全买」按钮，返回主页")
        return "daily_reward_back_home"

    ctx.data["daily_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「一键全买」 → 确认购买阶段 (%.2f)", m.score)
    return "daily_reward_confirm"


@state("daily_reward_confirm")
def daily_reward_confirm(ctx: Ctx):
    """每日奖励第 3 步：点击「确认购买」(BuyConfirm)。"""
    m = ctx.find("BuyConfirm", threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
        ctx.data["daily_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「确认购买」按钮 (%d/3)", retries)
            return None
        ctx.data["daily_reward_retries"] = 0
        ctx.log.info("未找到「确认购买」按钮，直接返回主页")
        return "daily_reward_back_home"

    ctx.data["daily_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「确认购买」 → 返回主页阶段 (%.2f)", m.score)
    return "daily_reward_back_home"


@state("daily_reward_back_home")
def daily_reward_back_home(ctx: Ctx):
    """每日奖励第 4 步：从集市点击头像右侧回到主页，然后进入呼之玉出流程。"""
    if on_homepage(ctx):
        ctx.data["daily_reward_retries"] = 0
        ctx.log.info("集市已返回主页 → 点击「呼之玉出」(YuStore)")
        return "daily_reward_yu_store"

    avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
    reset_x = min(int(ctx.cfg.screen.width) - 5, (avatar.x + 300) if avatar else 350)
    reset_y = avatar.y if avatar else 51
    ctx.tap(reset_x, reset_y)
    ctx.sleep(1.0)
    ctx.capture()
    if on_homepage(ctx):
        ctx.data["daily_reward_retries"] = 0
        ctx.log.info("点击头像右侧返回主页 → 点击「呼之玉出」(YuStore)")
        return "daily_reward_yu_store"

    retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
    ctx.data["daily_reward_retries"] = retries
    if retries < 3:
        ctx.log.warning("点击头像右侧后未确认主页，重试 (%d/3)", retries)
        return None

    ctx.data["daily_reward_retries"] = 0
    ctx.log.warning("集市返回主页超时，交给 unknown 重新判断")
    return "unknown"


@state("daily_reward_yu_store")
def daily_reward_yu_store(ctx: Ctx):
    """每日奖励第 5 步：在主页点击「呼之玉出」(YuStore)。"""
    m = ctx.find("YuStore", roi=ROI_YU_STORE, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
        ctx.data["daily_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「呼之玉出」按钮 (%d/3)", retries)
            return None
        ctx.data["daily_reward_retries"] = 0
        ctx.log.warning("未找到「呼之玉出」按钮，结束每日奖励")
        return "daily_reward_yu_back_home"

    ctx.data["daily_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「呼之玉出」 → 每日福利阶段 (%.2f)", m.score)
    return "daily_reward_daily_yu"


@state("daily_reward_daily_yu")
def daily_reward_daily_yu(ctx: Ctx):
    """每日奖励第 6 步：点击「每日福利」(DailyYu) 上方 50pt。"""
    m = ctx.find("DailyYu", roi=ROI_DAILY_YU, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
        ctx.data["daily_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「每日福利」按钮 (%d/3)", retries)
            return None
        ctx.data["daily_reward_retries"] = 0
        ctx.log.warning("未找到「每日福利」按钮，返回主页")
        return "daily_reward_yu_back_home"

    ctx.data["daily_reward_retries"] = 0
    tap_y = max(5, m.y - 50)
    ctx.tap(m.x, tap_y)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「每日福利」上方 50pt (%d, %d) → 每日福利耶阶段 (%.2f)", m.x, tap_y, m.score)
    return "daily_reward_daily_yu_yeah"


@state("daily_reward_daily_yu_yeah")
def daily_reward_daily_yu_yeah(ctx: Ctx):
    """每日奖励第 7 步：点击「每日福利耶」(DailyYuYeah)。"""
    m = ctx.find("DailyYuYeah", roi=ROI_DAILY_YU_YEAH, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
        ctx.data["daily_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「每日福利耶」按钮 (%d/3)", retries)
            return None
        ctx.data["daily_reward_retries"] = 0
        ctx.log.info("未找到「每日福利耶」按钮，返回主页")
        return "daily_reward_yu_back_home"

    ctx.data["daily_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「每日福利耶」 → 返回主页阶段 (%.2f)", m.score)
    return "daily_reward_yu_back_home"


@state("daily_reward_yu_back_home")
def daily_reward_yu_back_home(ctx: Ctx):
    """每日奖励第 8 步：点击头像右侧返回主页，并设定下次执行时间为次日 0 时（UTC+8）。"""
    sched_path = ctx.cfg.root / "config" / "user.yaml"
    if on_homepage(ctx):
        ctx.data["daily_reward_retries"] = 0
        next_dt = set_next_utc8_midnight(sched_path, "daily_reward")
        ctx.log.info("每日奖励已完成，下次执行时间设为 %s", next_dt.strftime(TIME_FMT))
        return "scheduler"

    avatar = ctx.find("ProfilePic_Shali", roi=ROI_AVATAR, threshold=0.90)
    reset_x = min(int(ctx.cfg.screen.width) - 5, (avatar.x + 300) if avatar else 350)
    reset_y = avatar.y if avatar else 51
    ctx.tap(reset_x, reset_y)
    ctx.sleep(1.0)
    ctx.capture()
    if on_homepage(ctx):
        ctx.data["daily_reward_retries"] = 0
        next_dt = set_next_utc8_midnight(sched_path, "daily_reward")
        ctx.log.info("点击头像右侧返回主页，下次每日奖励时间设为 %s", next_dt.strftime(TIME_FMT))
        return "scheduler"

    retries = int(ctx.data.get("daily_reward_retries", 0)) + 1
    ctx.data["daily_reward_retries"] = retries
    if retries < 3:
        ctx.log.warning("点击头像右侧后未确认主页，重试 (%d/3)", retries)
        return None

    ctx.data["daily_reward_retries"] = 0
    next_dt = set_next_utc8_midnight(sched_path, "daily_reward")
    ctx.log.warning("返回主页超时，仍将下次每日奖励时间设为 %s，交由调度器处理", next_dt.strftime(TIME_FMT))
    return "scheduler"


# ====================================================================== 每周奖励流程
@state("weekly_reward_home")
def weekly_reward_home(ctx: Ctx):
    """每周奖励第 1 步：在主页面点击「限时礼包」(BundleStore)。"""
    if not on_homepage(ctx):
        ctx.log.warning("不在主页面，等待或重试")
        return None

    m = ctx.find("BundleStore", roi=ROI_BUNDLE_STORE, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("weekly_reward_retries", 0)) + 1
        ctx.data["weekly_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「限时礼包」按钮 (%d/3)", retries)
            return None
        ctx.data["weekly_reward_retries"] = 0
        ctx.log.warning("未找到「限时礼包」按钮，交给 unknown 重新判断")
        return "unknown"

    ctx.data["weekly_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「限时礼包」 → 每周免费礼包阶段 (%.2f)", m.score)
    return "weekly_reward_free_gift"


@state("weekly_reward_free_gift")
def weekly_reward_free_gift(ctx: Ctx):
    """每周奖励第 2 步：点击「每周免费礼包」(FreeWeeklyGift)，未检测到则直接返回主页。"""
    m = ctx.find("FreeWeeklyGift", roi=ROI_FREE_WEEKLY_GIFT, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("weekly_reward_retries", 0)) + 1
        ctx.data["weekly_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「每周免费礼包」按钮 (%d/3)", retries)
            return None
        ctx.data["weekly_reward_retries"] = 0
        ctx.log.info("未检测到「每周免费礼包」，直接点击礼包返回主页")
        return "weekly_reward_back_home"

    ctx.data["weekly_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「每周免费礼包」 → 太棒了阶段 (%.2f)", m.score)
    return "weekly_reward_yeah"


@state("weekly_reward_yeah")
def weekly_reward_yeah(ctx: Ctx):
    """每周奖励第 3 步：点击「太棒了」(WeeklyGiftYeah)。"""
    m = ctx.find("WeeklyGiftYeah", roi=ROI_WEEKLY_GIFT_YEAH, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("weekly_reward_retries", 0)) + 1
        ctx.data["weekly_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「太棒了」按钮 (%d/3)", retries)
            return None
        ctx.data["weekly_reward_retries"] = 0
        ctx.log.info("未找到「太棒了」按钮，直接返回主页")
        return "weekly_reward_back_home"

    ctx.data["weekly_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    ctx.log.info("点击「太棒了」 → 礼包返回主页阶段 (%.2f)", m.score)
    return "weekly_reward_back_home"


@state("weekly_reward_back_home")
def weekly_reward_back_home(ctx: Ctx):
    """每周奖励第 4 步：点击「礼包返回主页」(BundleBack2Home)，并设定下次执行时间为下周一 0 时（UTC+8）。"""
    sched_path = ctx.cfg.root / "config" / "user.yaml"
    if on_homepage(ctx):
        ctx.data["weekly_reward_retries"] = 0
        next_dt = set_next_utc8_monday_midnight(sched_path, "weekly_reward")
        ctx.log.info("每周奖励已完成，下次执行时间设为 %s", next_dt.strftime(TIME_FMT))
        return "scheduler"

    m = ctx.find("BundleBack2Home", roi=ROI_BUNDLE_BACK, threshold=0.85)
    if m is None:
        retries = int(ctx.data.get("weekly_reward_retries", 0)) + 1
        ctx.data["weekly_reward_retries"] = retries
        if retries < 3:
            ctx.log.debug("等待「礼包返回主页」按钮 (%d/3)", retries)
            return None
        ctx.data["weekly_reward_retries"] = 0
        ctx.log.warning("未找到「礼包返回主页」按钮，交给 unknown 重新判断")
        return "unknown"

    ctx.data["weekly_reward_retries"] = 0
    ctx.tap_match(m)
    ctx.sleep(1.0)
    ctx.capture()
    if on_homepage(ctx):
        next_dt = set_next_utc8_monday_midnight(sched_path, "weekly_reward")
        ctx.log.info("点击「礼包返回主页」成功 (%.2f)，下次执行时间设为 %s", m.score, next_dt.strftime(TIME_FMT))
        return "scheduler"

    ctx.log.warning("点击「礼包返回主页」后未确认主页，下一轮重试")
    return None
