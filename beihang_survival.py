#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
北航生存指南 —— 文字冒险小游戏
==============================
在北航度过 16 周学期，平衡学业、社交、健康与快乐。
每个属性初始为 50，范围 0–100。
每回合面临一个事件，做出 A/B/C 选择，影响你的大学命运。

依赖: requests, colorama, matplotlib (均为可选，缺失时相应功能降级)
运行: python beihang_survival.py
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── 可选依赖 ──────────────────────────────────────────────
try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

try:
    from colorama import Fore, Style, init as colorama_init
    colorama_init(autoreset=True)
    HAS_COLORAMA = True
except ImportError:
    HAS_COLORAMA = False
    # 造一个空壳，避免到处 if/else
    class _DummyStyle:
        BRIGHT = RESET_ALL = DIM = NORMAL = ""
    class _DummyFore:
        RED = GREEN = YELLOW = BLUE = CYAN = MAGENTA = WHITE = RESET = ""
    Fore = _DummyFore()
    Style = _DummyStyle()

try:
    import matplotlib
    matplotlib.use("Agg")  # 无 GUI 后端
    import matplotlib.pyplot as plt
    HAS_MPL = True
except ImportError:
    HAS_MPL = False


# ╔══════════════════════════════════════════════════════════╗
# ║                  核心数据结构                            ║
# ╚══════════════════════════════════════════════════════════╝

@dataclass
class Option:
    """单个选项"""
    text: str
    effects: Dict[str, int]  # {"academics": 5, "health": -3, ...}


@dataclass
class Event:
    """一个游戏事件"""
    description: str
    options: List[Option]  # 恰好 3 个 (A/B/C)


@dataclass
class Achievement:
    """成就定义"""
    id: str
    name: str
    description: str
    icon: str
    condition: str  # 用于 eval 的表达式，变量为 GameState 的属性


@dataclass
class GameState:
    """玩家完整状态"""
    academics: int = 50
    social: int = 50
    health: int = 50
    happiness: int = 50
    week: int = 1
    total_weeks: int = 16
    history: List[Dict[str, Any]] = field(default_factory=list)
    hospital_count: int = 0       # 连续住院次数
    achievements_unlocked: List[str] = field(default_factory=list)
    player_name: str = "北航学子"
    academic_trend: List[int] = field(default_factory=list)  # 每周学业值快照

    def clamp(self) -> None:
        """将所有属性限制在 0–100 之间"""
        for attr in ("academics", "social", "health", "happiness"):
            v = getattr(self, attr)
            setattr(self, attr, max(0, min(100, v)))

    def apply_effects(self, effects: Dict[str, int]) -> None:
        """应用属性增减"""
        for attr, delta in effects.items():
            if hasattr(self, attr):
                setattr(self, attr, getattr(self, attr) + delta)
        self.clamp()

    def snapshot(self) -> Dict[str, Any]:
        """返回可序列化的快照（用于存档）"""
        return {
            "academics": self.academics,
            "social": self.social,
            "health": self.health,
            "happiness": self.happiness,
            "week": self.week,
            "history": self.history,
            "hospital_count": self.hospital_count,
            "achievements_unlocked": self.achievements_unlocked,
            "player_name": self.player_name,
            "academic_trend": self.academic_trend,
            "saved_at": datetime.now().isoformat(),
        }

    @classmethod
    def from_snapshot(cls, data: Dict[str, Any]) -> "GameState":
        """从快照恢复状态"""
        gs = cls()
        for k in ("academics", "social", "health", "happiness", "week",
                  "history", "hospital_count", "achievements_unlocked",
                  "player_name", "academic_trend"):
            if k in data:
                setattr(gs, k, data[k])
        return gs


# ╔══════════════════════════════════════════════════════════╗
# ║                本地预设事件库（API fallback）             ║
# ╚══════════════════════════════════════════════════════════╝

PRESET_EVENTS: List[Event] = [
    # ── 学业类 ──
    Event(
        description="高等数学期中考试临近，但你还没怎么复习。今晚室友约你通宵刷题，你怎么选？",
        options=[
            Option("去图书馆通宵复习，拼一把！", {"academics": 8, "health": -5, "happiness": -3}),
            Option("正常作息，明天开始有计划地复习", {"academics": 4, "health": 2, "happiness": 1}),
            Option("反正还有时间，先打两把游戏放松一下", {"academics": -5, "health": 1, "happiness": 6, "social": 2}),
        ],
    ),
    Event(
        description="大作业 deadline 还剩三天，你发现队友基本没动。你在群里催了也没人回应。",
        options=[
            Option("自己扛起大旗，熬夜把项目写完", {"academics": 10, "health": -8, "happiness": -5, "social": -3}),
            Option("私聊每个队友分配任务，软硬兼施", {"academics": 5, "social": 4, "happiness": -2}),
            Option("摆烂了，随便交个半成品上去", {"academics": -8, "happiness": 3, "social": -1}),
        ],
    ),
    Event(
        description="选课系统开放了，你发现一门很水的公选课和一门硬核但有用的专业课时间冲突。",
        options=[
            Option("选硬核专业课，学真东西", {"academics": 7, "happiness": -3, "social": -1}),
            Option("选水课，轻松拿学分", {"academics": -2, "happiness": 5, "health": 2}),
            Option("都不选，去旁听另一门感兴趣的课", {"academics": 3, "happiness": 4, "social": 2}),
        ],
    ),
    Event(
        description="老师突然宣布下周随堂测验，占总评 15%。全班一片哀嚎。",
        options=[
            Option("立刻制定复习计划，周末泡图书馆", {"academics": 6, "health": -2, "happiness": -2, "social": -2}),
            Option("找学霸借笔记，临时抱佛脚", {"academics": 3, "social": 2, "happiness": -1}),
            Option("15% 而已，期末发挥好就行", {"academics": -6, "happiness": 3, "health": 1}),
        ],
    ),
    Event(
        description="你被抽中在课堂上做英文 presentation，但你口语不太好。",
        options=[
            Option("每天早起练口语，对着镜子反复练", {"academics": 5, "health": -2, "happiness": -3, "social": 2}),
            Option("找英语好的同学帮忙改稿 + 陪练", {"academics": 3, "social": 5, "happiness": 1}),
            Option("直接推掉，说身体不舒服", {"academics": -3, "social": -3, "happiness": 1, "health": 2}),
        ],
    ),

    # ── 社交类 ──
    Event(
        description="社团换届，学长学姐邀请你竞选部长。但你本身学业已经很忙了。",
        options=[
            Option("参选！锻炼领导力还能认识更多人", {"social": 8, "academics": -4, "health": -3, "happiness": 3}),
            Option("婉拒，但承诺继续为社团出力", {"social": 2, "academics": 1, "happiness": 1}),
            Option("直接退社，专心学业", {"academics": 4, "social": -6, "happiness": -2}),
        ],
    ),
    Event(
        description="室友最近总是很晚回来，动静很大，严重影响你睡眠。",
        options=[
            Option("直接和他/她好好谈一谈", {"social": 3, "health": 3, "happiness": -1}),
            Option("戴耳塞忍忍，不想伤了和气", {"health": -3, "happiness": -3, "social": 1}),
            Option("向辅导员反映，要求换宿舍", {"social": -4, "health": 5, "happiness": -2, "academics": -1}),
        ],
    ),
    Event(
        description="班级组织春游，但正好撞上你的一个重要的实验课。",
        options=[
            Option("翘实验去春游，青春只有一次！", {"happiness": 8, "social": 6, "academics": -6}),
            Option("去上实验课，完事后再赶过去汇合", {"academics": 3, "social": 2, "happiness": 1, "health": -2}),
            Option("不去春游，专心做实验并多完成一组数据", {"academics": 5, "social": -3, "happiness": -3}),
        ],
    ),
    Event(
        description="你在 BBS 上发了一篇帖子意外火了，但评论区有人杠你。",
        options=[
            Option("理性回复，用数据和逻辑说话", {"social": 4, "happiness": -1, "academics": 1}),
            Option("开小号怼回去，不能输了气势", {"social": -2, "happiness": 2, "health": -1}),
            Option("不理会，删帖保平安", {"happiness": -3, "social": -1, "health": 1}),
        ],
    ),

    # ── 健康类 ──
    Event(
        description="连续熬夜后，你开始感到头晕、注意力不集中。今天还发低烧了。",
        options=[
            Option("立即去校医院，好好休息一天", {"health": 10, "academics": -3, "happiness": -1}),
            Option("吃片退烧药硬撑着去上课", {"health": -5, "academics": 1, "happiness": -3}),
            Option("回宿舍睡一整天，课先不上了", {"health": 5, "academics": -5, "happiness": 2}),
        ],
    ),
    Event(
        description="体育课是 1500 米测试。你平时没怎么锻炼，心里有点发怵。",
        options=[
            Option("提前一周每天晨跑，认真准备", {"health": 6, "academics": -1, "happiness": -2}),
            Option("找同学帮打卡（代跑）", {"health": -2, "social": -3, "academics": -1, "happiness": 2}),
            Option("硬着头皮跑，跑完再说", {"health": -3, "happiness": -2, "academics": 0}),
        ],
    ),
    Event(
        description="食堂吃腻了，你开始天天点外卖。最近发现自己胖了，皮肤也变差了。",
        options=[
            Option("开始自己研究健康饮食，偶尔自己做饭", {"health": 5, "happiness": 2, "academics": -1}),
            Option("无所谓，好吃最重要", {"health": -5, "happiness": 4, "social": 1}),
            Option("和同学约饭打卡食堂隐藏菜单", {"health": 1, "social": 3, "happiness": 2}),
        ],
    ),
    Event(
        description="学校组织免费体检，你发现自己的指标有几项不太理想。",
        options=[
            Option("认真对待，调整作息和饮食", {"health": 8, "happiness": -2, "academics": -1}),
            Option("焦虑了几天但什么都没做", {"health": -1, "happiness": -4}),
            Option("和朋友倾诉，一起约运动", {"health": 4, "social": 3, "happiness": 2}),
        ],
    ),

    # ── 综合/随机类 ──
    Event(
        description="周末校园里有招聘会，虽然你才大二/大三，但听说可以提前了解行业。",
        options=[
            Option("认真准备简历，去现场和企业交流", {"academics": 3, "social": 5, "happiness": 2}),
            Option("随便逛逛，拿些宣传物料就回来", {"social": 1, "happiness": 1, "health": 1}),
            Option("周末就是要休息，不去", {"happiness": 3, "health": 3, "social": -2}),
        ],
    ),
    Event(
        description="你发现学校里有个很不错的讲座，但时间和一次重要的小组讨论冲突。",
        options=[
            Option("去听讲座，让组员录屏讨论内容", {"academics": 4, "social": -2, "happiness": 2}),
            Option("参加小组讨论，讲座看回放", {"academics": 2, "social": 3, "happiness": 0}),
            Option("两个都鸽了，今天状态不好想独处", {"health": 3, "happiness": 2, "academics": -4, "social": -3}),
        ],
    ),
    Event(
        description="期末考试周临近，图书馆一座难求。你每天早上 6 点就要起来抢座。",
        options=[
            Option("坚持早起抢座，每天学满 12 小时", {"academics": 10, "health": -6, "happiness": -5, "social": -3}),
            Option("在宿舍学，虽然效率低但舒服", {"academics": 2, "health": 2, "happiness": 1}),
            Option("和几个同学轮流占座，互相监督", {"academics": 6, "social": 4, "health": -1}),
        ],
    ),
    Event(
        description="你得到了一次去实验室跟导师做项目的机会，但要占用大量课余时间。",
        options=[
            Option("加入！早点接触科研对未来有好处", {"academics": 8, "social": 2, "health": -3, "happiness": -2}),
            Option("委婉拒绝，先把基础课学扎实", {"academics": 1, "health": 2, "happiness": 1}),
            Option("先去看看，觉得不合适再退出", {"academics": 3, "social": 1, "happiness": -1, "health": -1}),
        ],
    ),
    Event(
        description="双十一到了，你购物车里放了好多东西。花呗额度还剩不少。",
        options=[
            Option("理性消费，只买真正需要的", {"happiness": -1, "academics": 0}),
            Option("清空购物车！开心最重要", {"happiness": 8, "health": -1, "social": -1}),
            Option("买书和课程为主，投资自己", {"academics": 3, "happiness": 1}),
        ],
    ),
]

# 按周段分类的事件（最后几周偏向考试/终结类事件）
FINAL_WEEK_EVENTS: List[Event] = [
    Event(
        description="期末考试即将来临，这是决定你这学期命运的关键时刻。",
        options=[
            Option("全力以赴冲刺，每天高效复习", {"academics": 12, "health": -5, "happiness": -4, "social": -3}),
            Option("保持心态平稳，稳扎稳打", {"academics": 6, "health": 1, "happiness": 1}),
            Option("听天由命，看平时积累的底子", {"academics": -3, "happiness": 2, "health": 1}),
        ],
    ),
    Event(
        description="考试前一天，你发现重点复习的章节好像不考，而你没看的可能要考。",
        options=[
            Option("通宵把没看的快速过一遍", {"academics": 4, "health": -7, "happiness": -4}),
            Option("相信自己的判断，按原计划复习", {"academics": 2, "health": 1, "happiness": -1}),
            Option("直接睡觉，养足精神明天发挥", {"academics": -1, "health": 5, "happiness": 2}),
        ],
    ),
]


# ╔══════════════════════════════════════════════════════════╗
# ║                    成就系统                              ║
# ╚══════════════════════════════════════════════════════════╝

ACHIEVEMENTS: List[Achievement] = [
    Achievement("gpa_king",  "GPA 之王",   "学业值达到 95 以上",          "🎓",
                "state.academics >= 95"),
    Achievement("social_btr", "社交蝴蝶", "社交值达到 90 以上",           "🦋",
                "state.social >= 90"),
    Achievement("iron_man",   "铁人",       "健康值从未低于 40",            "💪",
                "all(h['health_after'] >= 40 for h in state.history)"),
    Achievement("happy_dog",  "快乐小狗",   "快乐值达到 95 以上",          "🐶",
                "state.happiness >= 95"),
    Achievement("balanced",   "均衡发展",   "四项属性全部 ≥ 70",           "⚖️",
                "state.academics >= 70 and state.social >= 70 and state.health >= 70 and state.happiness >= 70"),
    Achievement("survivor",   "生存专家",   "完成全部 16 周且未触发坏结局","🏆",
                "state.week > state.total_weeks and state.academics >= 60 and state.health > 20 and state.happiness > 20"),
    Achievement("speedrun",   "速通王者",   "第 8 周前学业值达到 80",      "⚡",
                "state.week <= 8 and state.academics >= 80"),
    Achievement("comeback",   "绝地反击",   "学业值曾低于 30，最终 ≥ 70",  "🔥",
                "any(h['academics_after'] < 30 for h in state.history) and state.academics >= 70"),
]


def check_achievements(state: GameState) -> List[Achievement]:
    """检查并解锁新成就，返回本轮新解锁的成就列表"""
    newly_unlocked: List[Achievement] = []
    for ach in ACHIEVEMENTS:
        if ach.id in state.achievements_unlocked:
            continue
        try:
            if eval(ach.condition, {"state": state, "all": all, "any": any}):
                state.achievements_unlocked.append(ach.id)
                newly_unlocked.append(ach)
        except Exception:
            pass
    return newly_unlocked


# ╔══════════════════════════════════════════════════════════╗
# ║                  AI 调用模块                              ║
# ╚══════════════════════════════════════════════════════════╝

# DeepSeek API 配置 — 可从环境变量覆盖
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
API_TIMEOUT = 15  # 秒


def _build_system_prompt(state: GameState) -> str:
    """构建 system prompt，充分传递当前状态和上下文"""
    recent = state.history[-5:] if state.history else []
    hist_text = ""
    for h in recent:
        hist_text += f"第{h['week']}周: {h['event_summary']} (选了: {h['choice']})\n"

    return f"""你是一个文字冒险游戏的事件生成器。游戏背景是"北航生存指南"——玩家是一名北航（北京航空航天大学）学生，
需要在一学期（16周）中平衡学业、社交、健康和快乐四项属性。

当前游戏状态：
- 第 {state.week} 周（共 16 周）
- 学业: {state.academics}/100
- 社交: {state.social}/100
- 健康: {state.health}/100
- 快乐: {state.happiness}/100

最近的游戏历史：
{hist_text if hist_text else "（游戏刚开始，没有历史记录）"}

请根据当前周数和属性值，生成一个符合北航大学生活情境的事件。要求：
1. 事件描述要具体、有代入感，符合中国大学尤其是理工科院校的特征
2. 提供恰好 3 个选项（A/B/C），每个选项的描述要简短有力
3. 每个选项对属性的增减值要合理（单项变化通常在 -10 到 +12 之间）
4. 事件难度和类型应根据当前属性值动态调整——如果某项属性很低，应给玩家补救机会
5. 最后几周（13-16周）应偏向期末/考试/总结类事件

你必须只返回一个 JSON 对象，格式如下（不要包含 markdown 代码块标记）：
{{
  "event": "事件描述文本",
  "options": [
    {{"text": "选项A", "effects": {{"academics": 3, "social": -1, "health": 0, "happiness": 2}}}},
    {{"text": "选项B", "effects": {{"academics": -2, "social": 3, "health": 1, "happiness": 1}}}},
    {{"text": "选项C", "effects": {{"academics": 1, "social": -1, "health": -2, "happiness": -1}}}}
  ]
}}"""


def call_deepseek(state: GameState) -> Optional[Event]:
    """调用 DeepSeek API 生成事件，失败返回 None"""
    if not HAS_REQUESTS or not DEEPSEEK_API_KEY:
        return None

    system_prompt = _build_system_prompt(state)
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "请生成本周的游戏事件（JSON 格式）。"},
        ],
        "temperature": 0.9,
        "max_tokens": 800,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers,
                             timeout=API_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return _parse_api_response(content)
    except Exception as e:
        cprint(f"[!] AI 调用失败，使用预设事件: {e}", "yellow")
        return None


def _parse_api_response(content: str) -> Optional[Event]:
    """解析 API 返回的 JSON 字符串为 Event 对象"""
    try:
        obj = json.loads(content)
        options = []
        for opt in obj.get("options", []):
            effects = {
                "academics": int(opt.get("effects", {}).get("academics", 0)),
                "social": int(opt.get("effects", {}).get("social", 0)),
                "health": int(opt.get("effects", {}).get("health", 0)),
                "happiness": int(opt.get("effects", {}).get("happiness", 0)),
            }
            options.append(Option(text=opt["text"], effects=effects))
        if len(options) != 3:
            return None
        return Event(description=obj["event"], options=options)
    except Exception:
        return None


def generate_event(state: GameState) -> Event:
    """生成事件：优先调 API，失败则从本地预设中随机选取"""
    # 尝试 AI 生成
    ai_event = call_deepseek(state)
    if ai_event is not None:
        return ai_event

    # fallback: 从预设事件库随机选
    if state.week >= 13:
        pool = PRESET_EVENTS + FINAL_WEEK_EVENTS
    else:
        pool = PRESET_EVENTS
    return random.choice(pool)


# ╔══════════════════════════════════════════════════════════╗
# ║                  存档 / 读档                             ║
# ╚══════════════════════════════════════════════════════════╝

SAVE_DIR = Path(__file__).parent / "saves"
SAVE_FILE = SAVE_DIR / "beihang_save.json"


def save_game(state: GameState) -> bool:
    """保存游戏到 JSON 文件"""
    try:
        SAVE_DIR.mkdir(parents=True, exist_ok=True)
        data = state.snapshot()
        with open(SAVE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        cprint(f"[!] 存档失败: {e}", "red")
        return False


def load_game() -> Optional[GameState]:
    """从 JSON 文件读取存档"""
    if not SAVE_FILE.exists():
        return None
    try:
        with open(SAVE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        cprint(f"[*] 读取存档: {data.get('saved_at', '未知时间')}", "cyan")
        return GameState.from_snapshot(data)
    except Exception as e:
        cprint(f"[!] 读档失败: {e}", "red")
        return None


def delete_save() -> None:
    """删除存档文件"""
    if SAVE_FILE.exists():
        SAVE_FILE.unlink()


# ╔══════════════════════════════════════════════════════════╗
# ║                  控制台输出工具                          ║
# ╚══════════════════════════════════════════════════════════╝

def cprint(text: str, color: str = "white", bold: bool = False) -> None:
    """带颜色的打印"""
    colors = {
        "red": Fore.RED, "green": Fore.GREEN, "yellow": Fore.YELLOW,
        "blue": Fore.BLUE, "cyan": Fore.CYAN, "magenta": Fore.MAGENTA,
        "white": Fore.WHITE,
    }
    c = colors.get(color, Fore.WHITE)
    s = Style.BRIGHT if bold else ""
    if HAS_COLORAMA:
        print(f"{s}{c}{text}{Style.RESET_ALL}")
    else:
        print(text)


def print_separator(char: str = "─", length: int = 56) -> None:
    """打印分隔线"""
    print(char * length)


def print_status(state: GameState) -> None:
    """打印当前状态面板"""
    print_separator()
    print(f"  📅 第 {state.week}/{state.total_weeks} 周  |  🏥 住院次数: {state.hospital_count}")
    print_separator("-")

    # 属性条
    attrs = [
        ("📖 学业  ", state.academics, "blue"),
        ("🤝 社交  ", state.social, "green"),
        ("💪 健康  ", state.health, "red"),
        ("😊 快乐  ", state.happiness, "yellow"),
    ]
    for label, val, color in attrs:
        bar_len = 20
        filled = int(val / 100 * bar_len)
        bar = "█" * filled + "░" * (bar_len - filled)
        # 低属性警告
        warn = " ⚠️ 危险!" if val <= 25 else ""
        cprint(f"  {label} [{bar}] {val:3d}/100{warn}", color, bold=(val <= 25))

    print_separator()


def print_event(event: Event) -> None:
    """打印事件和选项"""
    print()
    cprint("┌─ 本周事件 ─────────────────────────────────┐", "cyan")
    # 自动换行
    desc = event.description
    max_w = 46
    for i in range(0, len(desc), max_w):
        cprint(f"│  {desc[i:i+max_w]}", "cyan")
    cprint("└────────────────────────────────────────────┘", "cyan")
    print()

    labels = ["A", "B", "C"]
    colors = ["green", "yellow", "magenta"]
    for i, (opt, lbl, clr) in enumerate(zip(event.options, labels, colors)):
        effects_str = ", ".join(
            f"{k}: {'+' if v >= 0 else ''}{v}"
            for k, v in opt.effects.items() if v != 0
        )
        cprint(f"  [{lbl}] {opt.text}", clr)
        cprint(f"      影响 → {effects_str}", "white")


def print_ending(state: GameState, ending_type: str) -> None:
    """打印结局"""
    print()
    print_separator("═", 56)
    cprint("                  📋 游戏结束 📋", "cyan", bold=True)
    print_separator("═", 56)

    endings = {
        "perfect": ("🌟 完美毕业！", "你不仅学业优异，还拥有丰富的社交生活和健康的身体。\n"
                    "你拿到了心仪的 offer，北航以你为荣！"),
        "good": ("🎉 顺利毕业！", "你的大学生活充实而精彩，虽然有些小遗憾，\n"
                  "但你已经比大多数同学做得更好了。"),
        "normal": ("📜 勉强毕业", "你磕磕绊绊地拿到了毕业证。虽然不是最好的结果，\n"
                   "但至少没有白费这四年。"),
        "bad": ("😞 学业预警", "你的学业成绩不尽如人意。辅导员找你谈了话，\n"
                "下学期需要加倍努力了。"),
        "dropout": ("🚫 退学", "快乐值降到了临界点以下……\n"
                    "你在某个深夜给父母打了电话，决定暂时离开校园。\n"
                    "生活还很长，休息一下再出发也不错。"),
        "hospital": ("🏥 强制休学", "你的健康状况严重恶化，校方建议你休学一年。\n"
                     "身体是革命的本钱，好好调养。"),
    }

    title, desc = endings.get(ending_type, endings["normal"])
    cprint(f"  {title}", "yellow", bold=True)
    for line in desc.split("\n"):
        cprint(f"  {line}", "white")
    print()
    print_status(state)

    # 成就
    if state.achievements_unlocked:
        print()
        cprint("🏅 已解锁成就:", "yellow", bold=True)
        for ach_id in state.achievements_unlocked:
            ach = next((a for a in ACHIEVEMENTS if a.id == ach_id), None)
            if ach:
                cprint(f"  {ach.icon} {ach.name} — {ach.description}", "green")


# ╔══════════════════════════════════════════════════════════╗
# ║              边界条件 & 结局判定                         ║
# ╚══════════════════════════════════════════════════════════╝

def check_boundaries(state: GameState) -> Optional[str]:
    """
    检查边界条件，返回结局类型（字符串）或 None（继续游戏）。
    可能的返回值: "hospital", "dropout", "game_over_hospital"
    """
    # 快乐 ≤ 20 → 退学
    if state.happiness <= 20:
        return "dropout"

    # 健康 ≤ 20 → 住院
    if state.health <= 20:
        state.hospital_count += 1
        state.health = 30  # 住院后恢复一点
        state.happiness -= 10
        state.academics -= 5
        state.social += 3  # 同学来看望
        state.clamp()

        cprint("\n⚠️  你的健康状况亮起红灯！你被送进了校医院……", "red", bold=True)
        cprint("   医生建议你好好休息。健康恢复到 30，但学业和快乐受到轻微影响。", "red")
        cprint(f"   这是你第 {state.hospital_count} 次住院。", "red")

        # 记录住院事件
        state.history.append({
            "week": state.week,
            "event_summary": "健康过低，住院治疗",
            "choice": "（自动）住院",
            "academics_after": state.academics,
            "social_after": state.social,
            "health_after": state.health,
            "happiness_after": state.happiness,
        })
        state.academic_trend.append(state.academics)

        # 连续两次住院 → 强制休学
        if state.hospital_count >= 2:
            return "game_over_hospital"

    return None


def evaluate_ending(state: GameState) -> str:
    """根据最终属性评定结局"""
    a, s, h, hp = state.academics, state.social, state.health, state.happiness

    if a >= 90 and h >= 60 and s >= 60 and hp >= 60:
        return "perfect"
    elif a >= 75:
        return "good"
    elif a >= 60:
        return "normal"
    else:
        return "bad"


# ╔══════════════════════════════════════════════════════════╗
# ║                   可视化模块                             ║
# ╚══════════════════════════════════════════════════════════╝

def plot_trend(state: GameState) -> Optional[str]:
    """用 matplotlib 画学业变化趋势图，返回保存路径"""
    if not HAS_MPL or len(state.academic_trend) < 2:
        return None

    try:
        weeks = list(range(1, len(state.academic_trend) + 1))
        values = state.academic_trend

        fig, ax = plt.subplots(figsize=(10, 5))
        ax.plot(weeks, values, marker="o", linewidth=2, markersize=6,
                color="#1f77b4", markerfacecolor="#ff7f0e")
        ax.fill_between(weeks, values, alpha=0.15, color="#1f77b4")

        # 标注关键事件
        for h in state.history:
            w = h["week"]
            if w <= len(values):
                v = values[w - 1]
                if "住院" in str(h.get("event_summary", "")):
                    ax.annotate("🏥", (w, v), fontsize=14, ha="center",
                                xytext=(0, -18), textcoords="offset points")

        ax.axhline(y=60, color="green", linestyle="--", alpha=0.5, label="及格线 (60)")
        ax.axhline(y=80, color="orange", linestyle="--", alpha=0.5, label="优秀线 (80)")
        ax.set_xlabel("周数", fontsize=12)
        ax.set_ylabel("学业值", fontsize=12)
        ax.set_title(f"{state.player_name} 的学业变化趋势", fontsize=14, fontweight="bold")
        ax.set_xticks(range(1, len(weeks) + 1))
        ax.set_xlim(1, state.total_weeks)
        ax.set_ylim(0, 105)
        ax.legend(loc="lower right")
        ax.grid(True, alpha=0.3)

        path = SAVE_DIR / "academic_trend.png"
        SAVE_DIR.mkdir(parents=True, exist_ok=True)
        fig.tight_layout()
        fig.savefig(str(path), dpi=150)
        plt.close(fig)
        return str(path)
    except Exception as e:
        cprint(f"[!] 图表生成失败: {e}", "yellow")
        return None


# ╔══════════════════════════════════════════════════════════╗
# ║                   游戏主循环                             ║
# ╚══════════════════════════════════════════════════════════╝

def show_welcome() -> None:
    """显示欢迎画面"""
    print()
    print_separator("═", 56)
    cprint("           🏫  北航生存指南  🏫", "cyan", bold=True)
    cprint("        Beihang University Survival Guide", "cyan")
    print_separator("═", 56)
    print()
    cprint("  你是一名北航学子，即将开始新学期的旅程。", "white")
    cprint("  在 16 周里，你需要平衡好：", "white")
    cprint("    📖 学业  |  🤝 社交  |  💪 健康  |  😊 快乐", "white")
    print()
    cprint("  每个属性初始值 50，范围 0-100。", "white")
    cprint("  每回合选择 A/B/C 来决定你的行动。", "white")
    cprint("  注意：健康 ≤ 20 会住院，快乐 ≤ 20 会退学！", "yellow")
    print()
    print_separator("═", 56)

    # 检查 API 状态
    if HAS_REQUESTS and DEEPSEEK_API_KEY:
        cprint("  🌐 DeepSeek API 已配置，将使用 AI 生成事件", "green")
    else:
        cprint("  📦 使用本地预设事件库（设置 DEEPSEEK_API_KEY 环境变量可启用 AI）", "yellow")
    if not HAS_COLORAMA:
        cprint("  💡 安装 colorama 可获得彩色输出: pip install colorama", "white")
    if not HAS_MPL:
        cprint("  💡 安装 matplotlib 可生成趋势图: pip install matplotlib", "white")
    print_separator("═", 56)


def get_player_choice() -> str:
    """获取玩家选择（A/B/C），带输入验证"""
    while True:
        try:
            choice = input("  你的选择 [A/B/C] (S=存档 Q=退出): ").strip().upper()
            if choice in ("A", "B", "C", "S", "Q"):
                return choice
            cprint("  无效输入，请输入 A、B、C、S 或 Q", "yellow")
        except (EOFError, KeyboardInterrupt):
            return "Q"


def process_choice(state: GameState, event: Event, choice_label: str) -> None:
    """处理玩家选择，更新状态"""
    idx = ord(choice_label) - ord("A")
    opt = event.options[idx]

    before = {
        "academics": state.academics,
        "social": state.social,
        "health": state.health,
        "happiness": state.happiness,
    }

    state.apply_effects(opt.effects)

    # 记录到历史
    effects_summary = ", ".join(
        f"{k}:{'+' if v>=0 else ''}{v}"
        for k, v in opt.effects.items() if v != 0
    )
    state.history.append({
        "week": state.week,
        "event_summary": event.description[:60] + ("..." if len(event.description) > 60 else ""),
        "choice": f"{choice_label}: {opt.text}",
        "effects": effects_summary,
        "academics_after": state.academics,
        "social_after": state.social,
        "health_after": state.health,
        "happiness_after": state.happiness,
    })
    state.academic_trend.append(state.academics)

    # 打印变化
    print()
    cprint(f"  ▶ 你选择了 [{choice_label}]: {opt.text}", "cyan", bold=True)
    for attr, label in [("academics", "📖 学业"), ("social", "🤝 社交"),
                         ("health", "💪 健康"), ("happiness", "😊 快乐")]:
        delta = getattr(state, attr) - before[attr]
        if delta != 0:
            sign = "+" if delta >= 0 else ""
            color = "green" if delta >= 0 else "red"
            cprint(f"    {label}: {before[attr]} → {getattr(state, attr)} ({sign}{delta})", color)


# ── 主循环 ──

def game_loop(state: GameState) -> str:
    """
    运行游戏主循环。
    返回结局类型字符串。
    """
    while state.week <= state.total_weeks:
        # 快照本周起始学业值（如果还没记录）
        if len(state.academic_trend) < state.week:
            state.academic_trend.append(state.academics)

        print()
        cprint(f"═══════════════ 第 {state.week} 周 ═══════════════", "cyan", bold=True)
        print_status(state)

        # 生成事件
        event = generate_event(state)
        print_event(event)

        # 获取选择
        choice = get_player_choice()

        if choice == "Q":
            cprint("\n  确定退出吗？未保存的进度将丢失。", "yellow")
            confirm = input("  输入 Y 确认退出，任意键继续游戏: ").strip().upper()
            if confirm == "Y":
                return "quit"
            continue

        if choice == "S":
            if save_game(state):
                cprint("\n  ✅ 游戏已保存！", "green")
            continue

        # 处理选择
        process_choice(state, event, choice)

        # 检查成就
        new_achs = check_achievements(state)
        for ach in new_achs:
            cprint(f"\n  🏅 解锁成就: {ach.icon} {ach.name} — {ach.description}", "yellow", bold=True)

        # 边界检查
        boundary = check_boundaries(state)
        if boundary == "dropout":
            return "dropout"
        if boundary == "game_over_hospital":
            return "hospital"

        # 推进周数
        state.week += 1

        # 自动存档
        save_game(state)

        # 小暂停
        time.sleep(0.3)

    # 16 周结束，正常评定结局
    return evaluate_ending(state)


# ╔══════════════════════════════════════════════════════════╗
# ║                    主入口                                ║
# ╚══════════════════════════════════════════════════════════╝

def main() -> None:
    """主函数"""
    show_welcome()

    # 询问是否读档
    saved = load_game()
    if saved is not None:
        print()
        cprint(f"  发现存档: 第 {saved.week} 周，学业 {saved.academics}，"
               f"社交 {saved.social}，健康 {saved.health}，快乐 {saved.happiness}", "cyan")
        choice = input("  是否继续上次的游戏？[Y/n]: ").strip().upper()
        if choice in ("", "Y", "YES"):
            state = saved
        else:
            delete_save()
            cprint("  存档已删除，开始新游戏。", "yellow")
            state = GameState()
            state.player_name = input("  请输入你的名字（直接回车使用默认）: ").strip() or "北航学子"
    else:
        state = GameState()
        state.player_name = input("  请输入你的名字（直接回车使用默认）: ").strip() or "北航学子"

    # 运行主循环
    ending = game_loop(state)

    if ending == "quit":
        cprint("\n  游戏已退出。进度已自动保存。", "yellow")
        return

    # 显示结局
    print_ending(state, ending)

    # 最后检查一次成就
    check_achievements(state)
    if state.achievements_unlocked:
        cprint("\n🏅 最终成就汇总:", "yellow", bold=True)
        for ach_id in state.achievements_unlocked:
            ach = next((a for a in ACHIEVEMENTS if a.id == ach_id), None)
            if ach:
                cprint(f"  {ach.icon} {ach.name} — {ach.description}", "green")

    # 生成趋势图
    if HAS_MPL and len(state.academic_trend) >= 2:
        path = plot_trend(state)
        if path:
            cprint(f"\n📊 学业变化趋势图已保存至: {path}", "cyan")

    # 清理存档（已完成游戏）
    delete_save()
    cprint("\n  感谢游玩「北航生存指南」！", "cyan", bold=True)
    print()


if __name__ == "__main__":
    main()
