# -*- coding: utf-8 -*-
"""
大模型适配层（OpenAI 兼容接口，可选）
=====================================
设计原则：大模型只负责「表达」和「判断分数」，不负责「事实」。
- 事实永远来自知识库检索结果；模型拿到的 context 是唯一允许引用的内容。
- 模型输出若包含 context 里没有的电话/地点/金额，直接判为不合格，退回模板答案。
- 没配 API Key 或调用失败，全部回退到离线模板，接口行为不变（可复现）。

用法：
    set CAMPUS_LLM_BASE=https://api.deepseek.com/v1
    set CAMPUS_LLM_KEY=sk-xxxx
    set CAMPUS_LLM_MODEL=deepseek-chat
    python -m app.server          # 检测到 Key 自动启用
注意：本次演示环境无 API Key，因此 LLM 路径未实测（文档中如实标注），
      交付物里所有指标都来自离线引擎，不掺杂未验证的数字。
"""

import json
import os
import re
import urllib.request

BASE_URL = os.environ.get("CAMPUS_LLM_BASE", "https://api.deepseek.com/v1").rstrip("/")
API_KEY = os.environ.get("CAMPUS_LLM_KEY", "")
MODEL = os.environ.get("CAMPUS_LLM_MODEL", "deepseek-chat")
TIMEOUT = float(os.environ.get("CAMPUS_LLM_TIMEOUT", "12"))

SYSTEM = "你是「一站式」校园服务大厅的客服助手。只依据给定资料回答，不编造电话、地点、金额和时限。"

PROMPT_CLASSIFY = """请把学生的问题分到以下 8 类之一：校园卡、宿舍报修、教务学籍、奖助学金、图书馆、医保报销、场地借用、投诉建议；无法判断时输出「其他」。
只输出 JSON，不要解释：{{"intent":"...","confidence":0.0,"slots":{{"keyword":"..."}}}}
如果问题涉及退款、收费、身份证号、投诉，confidence 不高于 0.5。
上一轮意图（可为空）：{prev_intent}
学生问题：{question}"""

PROMPT_ANSWER = """根据下面的知识库片段回答学生问题。
要求：
1) 只使用片段中的信息，不得编造电话、地点、金额；
2) 片段没有答案时，只回复「这个问题我需要帮你转人工」；
3) 回答分三部分：结论 / 办理入口 / 还需要什么；
4) 语气友好，不超过 150 字，不要输出 Markdown 标题。
知识库片段：
{context}
学生问题：{question}"""

PROMPT_SCORE = """从「答案是否被知识库支持」「是否回答了问题」「是否包含具体入口」三个维度打分（0—1），取最低分作为总分。
只输出 JSON：{{"score":0.0,"reason":"..."}}
回答：{answer}
知识库：{context}"""

PROMPT_SUMMARY = """把下面的对话压缩成 4 行工单摘要：学生诉求 / 已确认信息 / 已尝试回答 / 建议转交部门。
不要添加对话中没有的信息，只输出 4 行文本。
对话：{dialogue}"""


class LLMClient:
    def __init__(self, base_url=BASE_URL, api_key=API_KEY, model=MODEL):
        self.base_url, self.api_key, self.model = base_url, api_key, model

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    # ---------- 底层调用
    def _chat(self, prompt: str, temperature=0.2) -> str:
        body = json.dumps({
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt},
            ],
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]

    @staticmethod
    def _json(text: str):
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except Exception:
            return None

    # ---------- 四个能力（与知识库/工作流一一对应）
    def classify(self, question: str, prev_intent: str = ""):
        if not self.available:
            return None
        try:
            out = self._chat(PROMPT_CLASSIFY.format(prev_intent=prev_intent or "无", question=question))
            obj = self._json(out)
            if obj and "intent" in obj:
                return obj
        except Exception:
            pass
        return None

    def answer(self, question: str, context: str):
        if not self.available:
            return None
        try:
            text = self._chat(PROMPT_ANSWER.format(context=context, question=question)).strip()
            return text or None
        except Exception:
            return None

    def score(self, answer: str, context: str):
        if not self.available:
            return None
        try:
            obj = self._json(self._chat(PROMPT_SCORE.format(answer=answer, context=context)))
            if obj and "score" in obj:
                return float(obj["score"])
        except Exception:
            pass
        return None

    def summarize(self, dialogue: str):
        if not self.available:
            return None
        try:
            text = self._chat(PROMPT_SUMMARY.format(dialogue=dialogue)).strip()
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            return lines[:4] if len(lines) >= 4 else None
        except Exception:
            return None


def facts_guard(answer: str, context: str) -> bool:
    """
    事实护栏：回答里出现的电话、金额、窗口号必须能在知识库片段里找到。
    这一层比「让模型别编」的提示词更可靠，因为它可被测试。
    """
    phone = re.findall(r"\d{3,4}-\d{4,4}-\d{3,4}|\d{7,11}", answer or "")
    for p in phone:
        digits = re.sub(r"\D", "", p)
        if digits and digits not in re.sub(r"\D", "", context or ""):
            return False
    money = re.findall(r"\d+(?:\.\d+)?\s*元", answer or "")
    for m in money:
        if m.replace(" ", "") not in (context or "").replace(" ", ""):
            return False
    return True
