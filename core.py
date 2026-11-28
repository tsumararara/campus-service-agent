# -*- coding: utf-8 -*-
"""
一站式校园服务智能客服 —— 智能体内核
=====================================
设计原则：
1) 可解释：每一次分档都输出 sim1 / sim2 / margin / confidence，能逐步复算，不是黑箱。
2) 可复现：不依赖外部 API，纯 Python 标准库；LLM 是可选插件（见 llm.py），
   关闭时走「检索增强 + 抽取式生成」，结果确定、可回归测试。
3) 可审计：每一次对话、每一张工单、每一条未命中问题都落盘成 JSONL，
   看板直接读日志，不预置任何数字。
"""

import json
import math
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
LOGS = BASE / "logs"
LOGS.mkdir(exist_ok=True)

try:
    from . import tools as toolmod
except ImportError:  # 允许 python app/core.py 直接跑
    import tools as toolmod  # type: ignore

# 个人信息类工具：必须先核验身份才调用（人工确认节点的技术落点）
TOOL_BALANCE = re.compile(r"我(的)?(校园卡|饭卡|卡)?(里)?(还)?有(多少|几)钱|我的余额|查一下余额|余额还剩|我卡里")
TOOL_TIMETABLE = re.compile(r"我(的)?课表|今天有什么课|明天有什么课|课表查询")
TOOL_IDENTITY = re.compile(r"验证身份|学号\s*20\d{6}")

INTENTS = ["校园卡", "宿舍报修", "教务学籍", "奖助学金", "图书馆", "医保报销", "场地借用", "投诉建议"]
OTHER = "其他"

# ---------------------------------------------------------------- 文本归一化

_PUNCT = re.compile(r"[\s，。！？、；：“”‘’（）《》【】,.!?;:()\[\]\"'~`@#$%^&*_+=|\\/<>…—\-·]+")
_FW = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
)

# 同义词归一化表（口语、简称、常见错别字 → 知识库用词）
# 只收「同义替换后不改变语义」的词，像「证明」这种本身有歧义的词绝不替换。
SYNONYMS = [
    ("一卡通", "校园卡"), ("饭卡", "校园卡"), ("学生卡", "校园卡"), ("校卡", "校园卡"), ("補办", "补办"),
    ("补卡", "补办"), ("重新办卡", "补办"), ("挂失卡", "挂失"), ("冻卡", "挂失"),
    ("弄丢", "丢了"), ("遗失", "丢了"), ("掉了", "丢了"), ("找谁修", "报修"), ("怎么约", "预约"),
    ("交钱", "收费"), ("要不要钱", "收费"), ("收费吗", "收费"),
    ("报修", "报修"), ("報修", "报修"), ("维修", "报修"), ("修理", "报修"), ("修一下", "报修"),
    ("漏水", "漏水"), ("成绩单", "成绩单"), ("成绩证明", "成绩单"), ("在读", "在读证明"),
    ("奖学金", "奖学金"), ("国奖", "国家奖学金"), ("励志奖", "励志奖学金"), ("助学金", "助学金"),
    ("贫困认定", "困难认定"), ("困难生", "困难认定"), ("助学贷款", "助学贷款"), ("生源地贷款", "生源地贷款"),
    ("图书证", "借阅"), ("借书证", "借阅"), ("超期", "逾期"), ("过期", "逾期"), ("还书", "还书"),
    ("知网", "数据库"), ("cnki", "数据库"), ("万方", "数据库"), ("维普", "数据库"),
    ("下论文", "数据库"), ("文献", "数据库"), ("校外访问", "校外"),
    ("医保", "医保"), ("报销", "报销"), ("门诊", "门诊"), ("住院", "住院"), ("转诊", "转诊"),
    ("教室", "教室"), ("场地", "场地"), ("报告厅", "报告厅"), ("活动室", "活动室"),
    ("羽毛球场", "羽毛球"), ("球场", "球场"), ("体育馆", "体育馆"), ("游泳馆", "游泳馆"),
    ("投诉", "投诉"), ("举报", "举报"), ("建议", "建议"), ("态度差", "态度"), ("吵", "噪音"),
    ("太吵", "噪音"), ("吵死", "噪音"), ("味道", "异味"),
    ("请假", "请假"), ("病假", "请假"), ("事假", "请假"), ("缓考", "缓考"), ("休学", "休学"),
    ("转专业", "转专业"), ("选课", "选课"), ("退课", "退课"), ("抢课", "选课"),
    ("人工", "人工"), ("客服", "人工"), ("真人", "人工"),
]
_SYN = sorted(SYNONYMS, key=lambda kv: -len(kv[0]))

# 负面反馈词：连续出现两次即转人工
NEGATIVE = re.compile(r"不对|不是|没用|答非所问|听不懂|你没懂|转人工|人工客服|真人|说了半天")
HUMAN_REQ = re.compile(r"转人工|人工客服|找人工|真人|叫客服|要人接|转接")

# 高风险词：命中即进红档（不自动回复）
HIGH_RISK = re.compile(
    r"退款|退费|退钱|多扣|扣错|乱扣|重复扣|身份证号|银行卡号|密码|泄露|举报|起诉|律师|食物中毒|拉肚子|受伤|打架|诈骗|报警|维权|索赔|隐私"
)

# 收费类问题：不直接进红档，改为「先答流程 + 提示费用」，这是相对参考方案修掉的误转人工 bug
FEE = re.compile(r"多少钱|收费|工本费|费用|多少钱|贵不贵|交钱")

STOP_GRAMS = {"那个", "这个", "怎么", "什么", "可以", "请问", "一下", "我要", "我想", "一个", "能不", "不能", "在哪", "哪里"}
# 虚词单字：由它组成的 bigram 是「语法噪声」，不应该和「漏水」「逾期」同权
STOP_CHARS = set("的了吗呢啊吧是在这那我你他她它们个和与及有没去上下会能可要就都也还而但却很太更最又再让给把被对从到为之其所以如果因为哪什么怎样如何多少几")

# 指代词：出现即说明信息不足，必须先澄清再回答（这是参考方案里最容易翻车的地方）
REFER = re.compile(r"那个|这个|那种|刚才那|上面那|之前说|刚才说|它怎么|我那个")
# 「证明」本身是一族事项（在读/成绩单/学历/在职），没有限定词就不能猜
PROOF = re.compile(r"证明")
PROOF_LIMIT = re.compile(r"在读|成绩单|学历|学位|中英文|英文版|毕业|入党|政审|实习|签证|在职")

# 没有任何业务信息的招呼语：只能追问，不能转人工、更不能硬答
NEED_INFO = re.compile(r"问个事|问一下|咨询一下|想问一下|在吗|有人吗|你好|您好|hello|在不在")

# 实体一致性：问题主体必须在命中条目里真实出现过，防止「食堂几点开门」被图书馆条目接走
ENTITIES = {
    "食堂": ["食堂", "餐饮", "饮食"],
    "图书馆": ["图书馆", "借阅"],
    "宿舍": ["宿舍", "楼栋", "宿管"],
    "教室": ["教室"],
    "体育馆": ["体育馆", "球场", "羽毛球", "游泳", "田径场"],
    "校医院": ["校医院", "医保", "门诊", "住院"],
    "校园卡": ["校园卡"],
    "成绩单": ["成绩单"],
    "奖助": ["奖学金", "助学金", "资助"],
}


def normalize(text: str) -> str:
    s = (text or "").strip().translate(_FW).lower()
    s = _PUNCT.sub("", s)
    for a, b in _SYN:
        s = s.replace(a, b)
    return s


def grams(s: str):
    """中文按字 bigram 切分；单字保底。"""
    if not s:
        return set()
    if len(s) == 1:
        return {s}
    return {s[i:i + 2] for i in range(len(s) - 1)}


# ---------------------------------------------------------------- 知识库与检索

class KB:
    """IDF 加权覆盖率检索。故意不用向量模型：零依赖、结果可解释、可离线复现。"""

    def __init__(self, path: Path):
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.meta = raw["meta"]
        self.entries = [{**e, "norm": normalize(e["question"])} for e in raw["entries"]]
        self.docs = []
        for e in self.entries:
            w = {}

            def add(text, weight):
                norm = normalize(text or "")
                for g in grams(norm):
                    base = 0.15 if g in STOP_GRAMS else weight
                    w[g] = max(w.get(g, 0.0), base)
                # 单字也入索引（低权），否则「卡没了」这类两三个字的短问句会整句打空
                for ch in norm:
                    if ch not in STOP_CHARS:
                        w[ch] = max(w.get(ch, 0.0), 0.35 * weight)

            add(e["question"], 3.0)
            for s in e.get("similar", []):
                add(s, 2.0)
            add(e.get("conclusion", ""), 1.0)
            add(e.get("entry", ""), 0.8)
            for n in e.get("need", []):
                add(n, 0.6)
            add(e.get("department", ""), 0.6)
            self.docs.append(w)

        n = len(self.docs)
        df = {}
        for w in self.docs:
            for g in w:
                df[g] = df.get(g, 0) + 1
        self.idf = {g: math.log(1 + n / c) for g, c in df.items()}
        # 未登录词（知识库里一次都没出现）：按「半常见词」计权，而不是按最高 idf。
        # 否则用户随口带的一句「昨天在食堂」就会把整句分数稀释到转人工（这是实测出来的坑）。
        self.idf_oov = math.log(1 + n / 3)

    def _qweight(self, g: str, boost: float = 1.0) -> float:
        """查询端权重：虚词降权，实词按 IDF 加权。这一步决定了「在哪打印」不会稀释「成绩单」。"""
        w = self.idf.get(g, self.idf_oov) * boost
        if g in STOP_GRAMS:
            return w * 0.12
        if len(g) == 1:
            return w * 0.55
        stop = sum(1 for ch in g if ch in STOP_CHARS)
        if stop == len(g):
            return w * 0.12
        if stop:
            return w * 0.55
        return w

    def search(self, query: str, topk: int = 3):
        norm = normalize(query)
        qg = grams(norm)
        if not qg:
            return []
        weights = {g: self._qweight(g) for g in qg}
        if len(norm) <= 6:  # 短问句补单字，避免整句打空
            for ch in norm:
                if ch not in STOP_CHARS:
                    weights[ch] = max(weights.get(ch, 0.0), self._qweight(ch))
        denom = sum(weights.values()) or 1.0
        scored = []
        for e, w in zip(self.entries, self.docs):
            # 字段加权内积：命中「标准问题/相似问法」远比命中「需要带什么」里的一个词更有判别力
            num = sum(wt * w.get(g, 0.0) for g, wt in weights.items())
            sim = num / (3.0 * denom)
            if e["norm"] and len(norm) >= 8 and e["norm"] in norm:  # 整句子串命中兜底（短句不放行，
                sim = max(sim, 0.95)                                  # 否则「证明怎么开」会被当成「在读证明怎么开」）
            scored.append((round(min(sim, 1.0), 4), e))
        scored.sort(key=lambda x: -x[0])
        return scored[:topk]


# ---------------------------------------------------------------- 意图与槽位

INTENT_LEXICON = {
    "校园卡": ["校园卡", "卡", "挂失", "余额", "充值", "消费流水", "补办", "圈存", "刷卡", "解挂"],
    "宿舍报修": ["宿舍", "报修", "漏水", "跳闸", "水阀", "空开", "热水器", "师傅", "维修"],
    "教务学籍": ["成绩单", "在读证明", "请假", "转专业", "选课", "退课", "缓考", "学籍", "教务处", "绩点"],
    "奖助学金": ["奖学金", "助学金", "励志", "困难认定", "助学贷款", "资助", "评议", "公示"],
    "图书馆": ["图书馆", "借阅", "逾期", "滞纳金", "座位", "研讨间", "数据库", "知网", "还书", "开馆"],
    "医保报销": ["医保", "报销", "门诊", "住院", "发票", "转诊", "备案", "医保码", "电子凭证"],
    "场地借用": ["教室", "场地", "报告厅", "活动室", "体育馆", "羽毛球", "球场", "预约", "审批", "社团"],
    "投诉建议": ["投诉", "举报", "建议", "噪音", "态度", "卫生", "异味", "校长信箱", "维权"],
}

ROOM_RE = re.compile(r"(\d{1,2}|[一二三四五六七八九十]{1,2})\s*(栋|号楼|舍)\s*(\d{3,4})")
TIME_RE = re.compile(r"(今天|明天|后天|周[一二三四五六日]|星期[一二三四五六日]|上午|下午|晚上|半夜|周末|晚上|点)")


def extract_slots(text: str):
    slots = {}
    m = ROOM_RE.search(text)
    if m:
        slots["楼栋房间"] = m.group(0)
    t = TIME_RE.search(text)
    if t:
        slots["时间"] = t.group(1)
    if FEE.search(text):
        slots["费用相关"] = "是"
    return slots


def intent_scores(text: str):
    norm = normalize(text)
    scores = {}
    for intent, words in INTENT_LEXICON.items():
        s = 0.0
        for w in words:
            if w in norm:
                s += 1.0 + 0.5 * (len(w) - 1)
        scores[intent] = s
    return scores


# ---------------------------------------------------------------- 工单、日志、会话

class Store:
    def __init__(self, persist: bool = True):
        self.persist = persist
        self._mem = []
        self.lock = threading.Lock()
        self.tickets_path = LOGS / "tickets.json"
        self.turns_path = LOGS / "turns.jsonl"
        self.gaps_path = LOGS / "gaps.jsonl"
        self.feedback_path = LOGS / "feedback.jsonl"
        self.sessions = {}
        if not self.tickets_path.exists():
            self.tickets_path.write_text("[]", encoding="utf-8")

    # -- 工单
    def _load_tickets(self):
        if not self.persist:
            return list(self._mem)
        try:
            return json.loads(self.tickets_path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save_tickets(self, tickets):
        if not self.persist:
            self._mem = list(tickets)
            return
        self.tickets_path.write_text(json.dumps(tickets, ensure_ascii=False, indent=2), encoding="utf-8")

    def create_ticket(self, session_id, question, intent, dept, tried, slots, priority="P2"):
        with self.lock:
            tickets = self._load_tickets()
            today = datetime.now().strftime("%Y%m%d")
            seq = sum(1 for t in tickets if t["id"].startswith(f"A{today}")) + 1
            tk = {
                "id": f"A{today}-{seq:02d}",
                "session_id": session_id,
                "question": question,
                "intent": intent,
                "department": dept,
                "priority": priority,
                "slots": slots,
                "status": "待接单",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "claimed_by": None,
                "reply": None,
                "closed_at": None,
                "summary": {},  # 由 agent 填 4 行摘要
                "tried": tried,
            }
            tickets.append(tk)
            self._save_tickets(tickets)
            return tk

    def update_ticket(self, ticket_id, **patch):
        with self.lock:
            tickets = self._load_tickets()
            for t in tickets:
                if t["id"] == ticket_id:
                    t.update(patch)
                    if patch.get("status") == "已回复":
                        t["closed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self._save_tickets(tickets)
                    return t
            return None

    def list_tickets(self, limit=100):
        with self.lock:
            return list(reversed(self._load_tickets()))[:limit]

    # -- 会话
    def session(self, sid):
        with self.lock:
            return self.sessions.setdefault(sid, {
                "id": sid, "turns": 0, "prev_intent": None, "prev_entry": None,
                "negatives": 0, "awaiting_clarify": False, "last_question": "", "pending": [],
            })

    # -- 日志
    def log_turn(self, rec):
        with self.lock:
            with self.turns_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def log_gap(self, rec):
        with self.lock:
            with self.gaps_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def log_feedback(self, rec):
        with self.lock:
            with self.feedback_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # -- 看板聚合：全部从日志实时统计，不写死任何数字
    def stats(self):
        turns = []
        if self.turns_path.exists():
            for line in self.turns_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        turns.append(json.loads(line))
                    except Exception:
                        pass
        gaps = []
        if self.gaps_path.exists():
            for line in self.gaps_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        gaps.append(json.loads(line))
                    except Exception:
                        pass
        fb = []
        if self.feedback_path.exists():
            for line in self.feedback_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        fb.append(json.loads(line))
                    except Exception:
                        pass
        tickets = self._load_tickets()

        total = len(turns)
        by_color = {"green": 0, "yellow": 0, "red": 0}
        lat = []
        for t in turns:
            by_color[t.get("color", "green")] = by_color.get(t.get("color", "green"), 0) + 1
            if t.get("latency_ms"):
                lat.append(t["latency_ms"])
        green = by_color.get("green", 0)
        answered = sum(1 for t in turns if t.get("color") == "green" and t.get("supported", True))
        intent_acc = [t["intent_correct"] for t in turns if "intent_correct" in t]

        # 未命中问题聚合（知识库补丁清单）
        gap_counter = {}
        for g in gaps:
            key = g.get("normalized", "")[:24]
            gap_counter[key] = gap_counter.get(key, 0) + 1
        gap_list = sorted(gap_counter.items(), key=lambda kv: -kv[1])[:10]

        dept = {}
        for t in tickets:
            dept[t.get("department", "未分配")] = dept.get(t.get("department", "未分配"), 0) + 1
        up = sum(1 for f in fb if f.get("rating") == "up")
        down = sum(1 for f in fb if f.get("rating") == "down")

        return {
            "total_turns": total,
            "colors": by_color,
            "auto_solve_rate": round(answered / total, 4) if total else 0,
            "avg_latency_ms": round(sum(lat) / len(lat), 1) if lat else 0,
            "p95_latency_ms": sorted(lat)[int(len(lat) * 0.95) - 1] if lat else 0,
            "human_rate": round((by_color.get("red", 0)) / total, 4) if total else 0,
            "tickets_open": sum(1 for t in tickets if t["status"] in ("待接单", "已接单")),
            "tickets_total": len(tickets),
            "tickets_by_dept": dept,
            "gaps": [{"question": k, "count": v} for k, v in gap_list],
            "feedback": {"up": up, "down": down, "positive_rate": round(up / (up + down), 3) if (up + down) else None},
            "intent_accuracy_logged": round(sum(intent_acc) / len(intent_acc), 4) if intent_acc else None,
        }


# ---------------------------------------------------------------- 智能体

class Agent:
    def __init__(self, kb: KB, store: Store, use_llm: bool = False):
        self.kb = kb
        self.store = store
        self.use_llm = use_llm
        # 启动时一次性载入指南，避免每次回答都读盘（评测 16 万次调用时这是数量级差异）
        try:
            _g = json.loads((DATA / "guides.json").read_text(encoding="utf-8"))
            self._guides = {g["intent"]: g for g in _g["guides"]}
        except Exception:
            self._guides = {}
        # 分档阈值：由 tools/tune.py 在 69 条开发集上网格搜索（960 组）后取平台区中位数，
        # 再交给 tools/run_eval.py 在 31 条留出集上一次性验证。改这里请重跑上面两个脚本。
        self.GREEN_CONF = 0.54
        self.GREEN_MARGIN = 0.04
        self.RED_CONF = 0.30
        self.SIM_FLOOR = 0.40
        self.HIGH_SIM_FOR_ENTRY = 0.45

    # -- 置信度：检索覆盖率 + Top1/Top2 间距，两个信号相乘更保守
    def _confidence(self, sim1, sim2):
        margin = max(0.0, sim1 - sim2)
        return round(0.72 * sim1 + 0.28 * min(1.0, margin / 0.18), 4), round(margin, 4)

    def _answer_from_entry(self, e, q):
        """抽取式生成：答案只由知识库字段拼装，不允许出现库里没有的电话和地点。"""
        return {
            "type": "green",
            "intent": e["intent"],
            "title": e["question"],
            "conclusion": e["conclusion"],
            "entry": e["entry"],
            "need": e.get("need", []),
            "source": e["source"],
            "department": e["department"],
            "location": e.get("location", ""),
            "hotline": e.get("hotline", ""),
            "updated": e.get("updated", ""),
            "guide": self._guide_for(e),
            "footer": "以上信息来自知识库。若与实际办理不一致，请点「转人工」或拨责任部门电话核对。",
        }

    def _guide_for(self, e):
        it = self._guides.get(e["intent"])
        if not it:
            return None
        return {"id": it["id"], "title": it["title"], "pitfalls": it.get("pitfalls", [])}

    def _clarify(self, q, cands, reason, hint=None):
        pool = [(s, e) for s, e in cands if (hint is None or e["intent"] == hint)] or cands
        opts = []
        seen = set()
        for sim, e in pool[:3]:
            if sim < 0.28 or e["id"] in seen:
                continue
            seen.add(e["id"])
            opts.append({"label": e["question"], "entry_id": e["id"], "intent": e["intent"]})
        if len(opts) < 2:  # 追问最好给两个以上的选项，学生才有的选
            for sim, e in pool:
                if len(opts) >= 3:
                    break
                if e["id"] not in seen and sim >= 0.05:
                    seen.add(e["id"])
                    opts.append({"label": e["question"], "entry_id": e["id"], "intent": e["intent"]})
        if not opts:
            opts = [{"label": e["question"], "entry_id": e["id"], "intent": e["intent"]}
                    for _, e in pool[:2]]
        lead = {
            "ambiguous": "你的问题可能指几种情况，我先确认一下，避免给错办理地点：",
            "fee": "这个问题的答案和费用有关，我先确认你要问的是流程还是费用：",
            "short": "信息还差一点，我需要再确认一句：",
        }.get(reason, "我先确认一下：")
        return {
            "type": "yellow",
            "intent": opts[0]["intent"] if opts else OTHER,
            "text": lead,
            "options": opts,
            "footer": "选一个最接近的，我直接给你「结论 + 办理入口 + 还需要什么」。两次说不清我会直接转人工。",
        }

    def _is_ambiguous(self, text, explicit_intent, top_intent=None):
        """指代 + 一族事项没说清，都算信息不足，必须先问一句再答。"""
        if REFER.search(text):
            return True
        if PROOF.search(text) and not PROOF_LIMIT.search(text):
            return (explicit_intent in ("教务学籍", OTHER)) and (top_intent in ("教务学籍", None, OTHER))
        return False

    def _entity_mismatch(self, text, entry):
        """问题主体必须在该条目里真实出现过。防「食堂几点开门」被图书馆的开放时间接走。"""
        norm = normalize(text)
        doc = normalize(" ".join([
            entry["question"], entry.get("conclusion", ""), entry.get("entry", ""),
            entry.get("department", ""), " ".join(entry.get("similar", [])),
            " ".join(entry.get("need", [])),
        ]))
        for key, aliases in ENTITIES.items():
            if key in norm and not any(a in doc for a in aliases):
                return key
        return None

    def _answer_pending(self, session, text, cands):
        """上一轮已追问，本轮用户在候选里选了 → 直接给答案，不重复追问。"""
        pend = session.get("pending") or []
        if not pend:
            return None
        norm = normalize(text)
        for sim, e in cands:
            if e["id"] in pend and (e["norm"] in norm or norm in e["norm"] or sim >= 0.6):
                return e
        return None

    def _ticket(self, session, q, top, conf, tried, reason):
        e = top[1] if top else None
        dept = (e or {}).get("department") or "党政办公室"
        priority = "P1" if (HIGH_RISK.search(q) or (e or {}).get("intent") == "投诉建议") else "P2"
        tk = self.store.create_ticket(
            session["id"], q,
            intent=(e or {}).get("intent", OTHER),
            dept=dept,
            tried=tried,
            slots=extract_slots(q),
            priority=priority,
        )
        tk["summary"] = {
            "学生诉求": q,
            "已确认信息": f"意图：{(e or {}).get('intent', OTHER)}；置信度：{conf}；渠道：H5 对话",
            "已尝试回答": tried or "未生成自动回复（直接转人工）",
            "建议转交部门": dept,
        }
        self.store.update_ticket(tk["id"], summary=tk["summary"], tried=tried, slots=tk["slots"])
        return {
            "type": "red",
            "intent": (e or {}).get("intent", OTHER),
            "ticket": tk,
            "text": f"这个问题我交给了人工客服，工单号 {tk['id']}，客服会在 5 分钟内接入（工作时间）。",
            "reason": reason,
            "footer": "转人工时，客服看到的不是空白对话，而是下面这张 4 行摘要卡；你可以直接补充情况。",
        }

    def _parse_identity(self, text):
        sid = re.search(r"20\d{6}", text or "")
        if not sid:
            return None, None
        rest = (text or "").replace(sid.group(0), " ")
        code = re.search(r"\b(\d{4})\b", rest)
        return sid.group(0), (code.group(1) if code else None)

    def _tool_reply(self, session, text):
        """工具调用：先身份核验 → 再调模拟接口 → 最后组织成人话（不把 JSON 甩给学生）。"""
        sid, code = self._parse_identity(text)
        if TOOL_BALANCE.search(text):
            kind = "balance"
        elif TOOL_TIMETABLE.search(text):
            kind = "timetable"
        else:
            kind = session.get("tool_kind") or "balance"  # 学生只回了「验证身份 学号 验证码」
        label = "校园卡余额" if kind == "balance" else "课表"
        session["tool_kind"] = kind
        if sid and code:
            info, err = toolmod.verify(sid, code)
            if err:
                return {
                    "type": "yellow", "intent": "校园卡",
                    "text": f"身份校验没有通过：{err}。请重新输入「学号 + 4 位验证码」。",
                    "options": [{"label": "验证身份：学号 20230101，验证码 0101", "entry_id": "", "intent": "校园卡"}],
                    "footer": "这是人工确认节点：涉及个人信息，必须先核验身份，智能体不代替系统鉴权。",
                }, "tool_auth_failed"
            session["tool_token"] = info["token"]
            session["tool_name"] = info["name"]
        token = session.get("tool_token")
        if not token:
            return {
                "type": "yellow", "intent": "校园卡",
                "text": f"查{label}属于个人信息，需要先核验身份。演示环境请用下面这个账号（模拟数据）：",
                "options": [{"label": "验证身份：学号 20230101，验证码 0101", "entry_id": "", "intent": "校园卡"}],
                "footer": "校验通过后才会调用工具接口，且返回内容脱敏；每一步都写审计日志。",
            }, "tool_need_identity"
        try:
            if kind == "balance":
                data = toolmod.query_card_balance(token)
                rows = [
                    ["持卡人", data["student"]],
                    ["学号", data["masked_id"]],
                    ["当前余额", f'{data["balance"]:.2f} 元'],
                    ["数据时间", data["as_of"]],
                ]
            else:
                data = toolmod.query_timetable(token)
                rows = [["周次", data["weekday"]]] + [[f"第 {i+1} 节", c] for i, c in enumerate(data["courses"])]
        except PermissionError as e:
            session.pop("tool_token", None)
            return {"type": "yellow", "intent": "校园卡", "text": str(e),
                    "options": [], "footer": "请重新验证身份后重试。"}, "tool_auth_expired"
        return {
            "type": "tool", "intent": "校园卡",
            "title": f"{label}（已核验身份 · 脱敏返回）",
            "rows": rows, "note": data["note"],
            "footer": "数据来自工具接口而非大模型生成；模型只负责把结果说成一句人话。",
        }, "tool_call_ok"

    # -- 主入口
    def chat(self, session_id: str, text: str, engine_mode: str = "offline"):
        t0 = time.perf_counter()
        session = self.store.session(session_id)
        norm = normalize(text)
        cands = self.kb.search(text, topk=6)
        sim1 = cands[0][0] if cands else 0.0
        sim2 = cands[1][0] if len(cands) > 1 else 0.0
        conf, margin = self._confidence(sim1, sim2)
        iscores = intent_scores(text)
        explicit_intent = max(iscores, key=iscores.get) if iscores and max(iscores.values()) > 0 else OTHER

        top = cands[0] if cands else None
        top_intent = top[1]["intent"] if top else None
        mismatch = self._entity_mismatch(text, top[1]) if (top and sim1 >= 0.3) else None

        # 实体过滤重排：Top1 若与问题主体冲突，往下找第一个不冲突的条目。
        # 否则「食堂几点开门」会被图书馆条目接走，「食堂卡丢了怎么挂失」又会被补办条目挡回人工。
        if mismatch:
            floor = max(self.RED_CONF, 0.55 * sim1)
            for s, e in cands[1:]:
                if s < floor:
                    break
                if self._entity_mismatch(text, e) is None:
                    rest = [(s2, e2) for s2, e2 in cands if e2["id"] != e["id"]]
                    cands = [(s, e)] + rest
                    top = cands[0]
                    top_intent = e["intent"]
                    sim1, sim2 = cands[0][0], cands[1][0] if len(cands) > 1 else 0.0
                    conf, margin = self._confidence(sim1, sim2)
                    mismatch = None
                    break
        route_reason = ""

        # 1) 明确要人工 / 连续两次没解决 → 红档（优先级最高，不让 AI 硬答）
        if HUMAN_REQ.search(text):
            resp = self._ticket(session, text, top, conf, "用户主动要求人工", "用户要求人工")
            route_reason = "user_requested_human"
        elif NEGATIVE.search(text) and session["negatives"] >= 1:
            resp = self._ticket(session, text, top, conf, session.get("last_question", ""), "连续两次未解决")
            route_reason = "two_strikes"
        # 2) 高风险词（退款、隐私、安全、举报）→ 红档，不自动回复
        elif HIGH_RISK.search(text):
            resp = self._ticket(session, text, top, conf,
                               f"知识库匹配到：{top[1]['id'] if top else '无'}，涉及退款/隐私/安全，按规则不自动回复",
                               "命中高风险词")
            route_reason = "high_risk"
        # 2.5) 个人信息类查询 → 工具调用（先核验身份，再返回脱敏数据）
        elif TOOL_BALANCE.search(text) or TOOL_TIMETABLE.search(text) or TOOL_IDENTITY.search(text):
            resp, route_reason = self._tool_reply(session, text)
            if resp["type"] == "yellow":
                session["pending"] = []
        # 3) 上一轮追问过，本轮选了候选 → 直接答
        elif (pending_entry := self._answer_pending(session, text, cands)) is not None:
            mm = self._entity_mismatch(text, pending_entry)
            if mm:
                resp = self._ticket(session, text, top, conf,
                                   f"已定位到《{pending_entry['question']}》，但问题主体（{mm}）与其不符，转人工核对",
                                   f"实体不一致：{mm}")
                route_reason = "entity_mismatch"
            else:
                resp = self._answer_from_entry(pending_entry, text)
                route_reason = "clarified_pick"
        # 4) 招呼语、没有任何业务信息 → 追问，不建工单
        elif NEED_INFO.search(text) and sim1 < 0.5:
            resp = self._clarify(text, cands, "short")
            route_reason = "small_talk"
        # 5) 指代 / 一族事项没限定 → 黄档追问，绝不猜
        elif self._is_ambiguous(text, explicit_intent, top_intent):
            hint = top_intent if top_intent not in (None, OTHER) else (
                explicit_intent if explicit_intent != OTHER else None)
            if PROOF.search(text) and not PROOF_LIMIT.search(text):
                # 「证明」是一族事项：只在证明/成绩单这一族里给候选，并按相似度排序
                sims = {e["id"]: s for s, e in self.kb.search(text, topk=len(self.kb.entries))}
                pool = sorted([(sims.get(e["id"], 0.0), e) for e in self.kb.entries
                               if re.search(r"证明|成绩单", e["question"])], key=lambda x: -x[0])
                resp = self._clarify(text, pool, "ambiguous", hint="教务学籍")
            else:
                resp = self._clarify(text, cands, "ambiguous", hint=hint)
                if len(resp["options"]) < 2:
                    resp = self._clarify(text, self.kb.search(text + " 证明 成绩单 在读 材料", topk=4),
                                         "ambiguous", hint="教务学籍")
            route_reason = "ambiguous_refer"
        # 6) 问题主体与命中条目不是一回事 → 说明系统没有这本账，转人工，不硬答
        elif mismatch:
            resp = self._ticket(session, text, top, conf,
                               f"最接近的条目是《{top[1]['question']}》，但问题主体（{mismatch}）在该条目中没有对应内容，按「不猜」原则转人工",
                               f"实体不一致：{mismatch}")
            route_reason = "entity_mismatch"
        # 7) 投诉建议 → 一律红档
        elif top and sim1 >= 0.3 and top_intent == "投诉建议":
            resp = self._ticket(session, text, top, conf,
                               f"已定位到《{top[1]['question']}》，按投诉流程转办", "投诉类必须人工")
            route_reason = "complaint"
        # 8) 条目自身标注必须人工核验（如退款调账、住院结算）
        elif top and sim1 >= self.HIGH_SIM_FOR_ENTRY and top[1].get("must_human"):
            resp = self._ticket(session, text, top, conf,
                               f"已生成参考答复：{top[1]['conclusion'][:40]}…，需人工核验后回复", "条目要求人工核验")
            route_reason = "entry_requires_human"
        # 9) 绿档：置信度与间距同时达标
        elif conf >= self.GREEN_CONF and margin >= self.GREEN_MARGIN and sim1 >= self.SIM_FLOOR:
            resp = self._answer_from_entry(top[1], text)
            if FEE.search(text):
                resp["fee_hint"] = "涉及费用，具体金额以窗口现场核定为准；本条不代收、不代缴。"
            route_reason = "high_confidence"
        # 10) 黄档：能定位大类但说不清（或字数过短，如「怎么办」）→ 追问
        elif sim1 >= self.RED_CONF or len(norm) <= 3:
            reason = "fee" if FEE.search(text) else "short"
            hint = top_intent if top_intent not in (None, OTHER) else (
                explicit_intent if explicit_intent != OTHER else None)
            resp = self._clarify(text, cands, reason, hint=hint)
            route_reason = "low_confidence_ask"
        # 11) 查不到 → 红档 + 记入未命中池（知识库补丁清单）
        else:
            resp = self._ticket(session, text, top, conf, "知识库无命中，已记录为待补条目", "知识库无命中")
            route_reason = "no_hit"
            if len(norm) >= 3:
                self.store.log_gap({"question": text, "normalized": norm, "confidence": conf,
                                    "at": datetime.now().isoformat(timespec="seconds")})

        # 会话状态：黄档记录待选项，绿/红档清空
        if resp["type"] == "yellow":
            session["pending"] = [o["entry_id"] for o in resp.get("options", []) if o.get("entry_id")]
            session["awaiting_clarify"] = True
        else:
            session["pending"] = []
            session["awaiting_clarify"] = False
        color_log = resp["type"] if resp["type"] in ("green", "yellow", "red") else "green"

        latency = round((time.perf_counter() - t0) * 1000, 1)

        # 更新会话状态
        session["turns"] += 1
        if NEGATIVE.search(text):
            session["negatives"] += 1
        else:
            session["negatives"] = 0
        if resp["type"] == "green" and top:
            session["prev_intent"] = top[1]["intent"]
            session["prev_entry"] = top[1]["id"]
            session["awaiting_clarify"] = False
            session["last_question"] = text

        turn_id = uuid.uuid4().hex[:12]
        rec = {
            "turn_id": turn_id,
            "session_id": session_id,
            "at": datetime.now().isoformat(timespec="seconds"),
            "question": text,
            "normalized": norm,
            "intent": resp.get("intent", OTHER),
            "color": color_log,
            "confidence": conf,
            "sim1": round(sim1, 4),
            "sim2": round(sim2, 4),
            "margin": margin,
            "top_entry": top[1]["id"] if top else None,
            "latency_ms": latency,
            "engine": engine_mode,
        }
        self.store.log_turn(rec)

        return {
            "turn_id": turn_id,
            "session_id": session_id,
            "reply": resp,
            "debug": {
                "intent": rec["intent"],
                "color": color_log,
                "confidence": conf,
                "sim1": round(sim1, 4),
                "sim2": round(sim2, 4),
                "margin": margin,
                "top3": [{"id": e["id"], "question": e["question"], "sim": round(s, 4)} for s, e in cands[:3]],
                "latency_ms": latency,
                "engine": engine_mode,
                "route_reason": route_reason,
                "entity_mismatch": mismatch,
                "policy": {
                    "green": f"conf ≥ {self.GREEN_CONF} 且 margin ≥ {self.GREEN_MARGIN} 且 sim1 ≥ {self.SIM_FLOOR}",
                    "yellow": f"能定位大类但 conf < {self.GREEN_CONF}：追问一句补全",
                    "red": f"高风险词 / 投诉 / 实体不一致 / 条目要求人工 / sim1 < {self.RED_CONF} 且无候选 / 连续两次未解决",
                },
            },
        }


def load_default(use_llm: bool = False, persist: bool = True) -> Agent:
    kb = KB(DATA / "knowledge_base.json")
    store = Store(persist=persist)
    return Agent(kb, store, use_llm=use_llm)


if __name__ == "__main__":
    import sys
    a = load_default()
    q = sys.argv[1] if len(sys.argv) > 1 else "校园卡丢了怎么补办"
    r = a.chat("demo-" + uuid.uuid4().hex[:6], q)
    print(json.dumps(r, ensure_ascii=False, indent=2))


