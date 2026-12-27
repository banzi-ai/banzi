"""Outcome-oriented planning guidance and a lightweight completeness check."""

import re

from settings import tr


def instructions(follow: bool) -> str:
    prior = tr(
        "有新实绩时与上次预测对照，说明偏差和对预期的影响。"
        if follow
        else "结合目标和期限判断今天的优先级。",
        "Compare new actuals with the last forecast and explain how differences affect the outlook."
        if follow
        else "Use the target and deadline to decide today's priorities.",
    )
    return prior + tr(
        "按实际情况简短汇报，不要求固定格式。\n"
        "说明目标、期限、最新可核实的结果和差距。有合适行动时说明选择理由及预期贡献，区分实绩、计划和预测。"
        "仅计入已获授权的事项，暂停或待批的方案单列。\n"
        "据现有证据判断到期能否达标。数据充分时可给出保守估计、达成率或区间，说明依据，区分所需日均进度与实际预测。"
        "非数值目标说明预计可交付成果和验收标准。如有差距，说明限制或可行的补差办法。\n"
        "说明复查时间或再判断条件、届时看什么。缺数据、需要等待或没有合适动作时，说明原因、对目标的影响及何时能重新判断即可。"
        "无法可靠预测就直说，不编造数值或进展。",
        " Keep the report concise and use the format that fits.\n"
        "Give the goal, deadline, latest verified results and gap. If an action is worthwhile, explain why and its expected incremental contribution. "
        "Separate actuals from plans and forecasts. Exclude paused and unapproved work from expected gains.\n"
        "Forecast whether the goal is achievable by the deadline. Where supported, give a range or likely attainment and the evidence behind it. "
        "Distinguish required pace from expected results. For qualitative goals, describe deliverables and acceptance criteria. "
        "Explain any shortfall or realistic options to close it.\n"
        "Say what to check and when or under what conditions. If evidence is missing, you are waiting or there is no useful action, "
        "explain why, how the goal is affected and when to reassess. Say when a forecast is unreliable. Never invent figures or progress.",
    )


# These are hints for a single editing pass, never an authorization check.
# A heading can provide context for the next line, but an empty heading is not evidence.
_LABEL = re.compile(
    r"(?:目标(?:与差距)?|差距|今日行动|行动|预计结果|预测|测算依据|依据|验收与调整|验收|调整|"
    r"target(?: and gap)?|goal|gap|actions?|forecast|basis|evidence|review(?: and adjust)?)",
    re.I,
)
_OUTCOME = ("预计贡献及能否达标", "expected contribution and feasibility")
_REVIEW = ("验收时间和标准", "check time and acceptance test")
_CHECKS = {
    ("目标与差距", "target and gap"): (
        r"目标|缺口|差距|尚差|还差|达标|达成率|剩余|尚需|"
        r"\b(?:target|goal|shortfall|gap|remaining|attainment|on track)\b"
    ),
    ("测算依据或缺少的证据", "basis or missing evidence"): (
        r"依据|基线|基准|样本|历史|过去|近\s*[一二两三四五六七八九十\d]|按.{1,20}(?:均|率|计|每)|"
        r"参考|根据|产能|假设|若每|以往|上周|昨日|缺少|缺乏|缺失|暂无|不足以|数据不足|[×÷=]|"
        r"\b(?:basis|evidence|based on|assuming|assumptions?|history|historical|baseline|"
        r"last week|recent|average|per day|sample|capacity|missing|insufficient|no data)\b"
    ),
    _OUTCOME: (
        r"预计|预期|预估|预测|估算|有望|可(?:达|新增|完成|交付|带来|增加|产出|减少)|将达|"
        r"\b(?:forecast|projection|projected|expect(?:ed)?|estimate(?:d)?|likely|"
        r"could (?:add|reach|yield)|can deliver|should (?:deliver|reach|yield))\b"
    ),
    _REVIEW: (
        r"验收|复查|复核|核验|检验|检查|验证|复测|对照|回看|阈值|观察|再判断|重新判断|再评估|重估|"
        r"\b(?:review|recheck|verify|check|threshold|test|measure|compare|acceptance|validate|reassess|reconsider)\b"
    ),
}
_TIME = re.compile(
    r"(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d(?!\d)|[零一二三四五六七八九十两\d]+\s*(?:点|时|日|号)|"
    r"今晚|午后|上午|下午|中午|明早|明晚|明天|收盘|下班前|周[一二三四五六日天]|"
    r"\b(?:noon|midnight|tonight|tomorrow|end of day|eod|morning|afternoon|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|\d{1,2}\s*(?:am|pm))\b",
    re.I,
)
_SHORT = ("差额及补差动作", "shortfall and additional action")
_MISSED = re.compile(
    r"仍差|仍缺|仍有缺口|无法达标|不能达标|难以达标|不达标|"
    r"\b(?:still short|fall short|miss the target|unlikely to meet|below target)\b",
    re.I,
)
_EXTRA = re.compile(
    r"补差|补足|补齐|补做|新增方案|额外|加做|追加|备选|替代|若.{1,40}则|改为|待批|"
    r"\b(?:alternative|extra|more|additional|instead|fallback|approval|switch)\b",
    re.I,
)
_BLANK = re.compile(r"(?:待定|暂无|待补|待确认|待核|未知|无|tbd|n/a|[.。…—-]+)", re.I)
_NUMERIC_GOAL = re.compile(
    r"(?:目标|缺口|尚差|还差|\b(?:target|goal|gap)\b)[^。，、.!\n\d]{0,18}\d", re.I
)
_LIMIT = re.compile(
    r"无(?:法|依据)|不足|缺(?:少|失|乏)|暂无|待核|"
    r"\b(?:cannot|insufficient|missing|not enough|no (?:data|basis|evidence))\b",
    re.I,
)
_CONDITION = re.compile(
    r"一旦|(?:待|等|当|若).{1,50}(?:后|时|再|就)|(?:更新|恢复|到齐|到位|收到|确认|返回|公布|出炉|批准|通过|结束|完成|解除)后|"
    r"\b(?:once|when|after|as soon as|if)\b", re.I,
)
_WAIT = re.compile(
    r"等待|待批|尚未|还未|未到|未出|未更新|暂无|无合适|没有合适|无需|不宜|暂不|缺少|缺失|数据不足|无法预测|"
    r"\b(?:waiting|awaiting|pending|not yet|not available|missing|insufficient|cannot forecast|no (?:useful |suitable )?action)\b",
    re.I,
)


def _has_estimate(text):
    """Keep dated observations or a target quota from masquerading as impact."""
    claims = list(re.finditer(_CHECKS[_OUTCOME], text, re.I))
    if not claims:
        return False
    if not _NUMERIC_GOAL.search(text) or _LIMIT.search(text):
        return True
    for claim in claims:
        result = text[claim.end() : claim.end() + 120]
        if re.search(
            r"\d|[零一二两三四五六七八九十]+(?:份|件|项|次|个|成|倍)|\bzero\b",
            _TIME.sub("", result),
            re.I,
        ):
            return True
    return False


def _facts(body):
    heading = ""
    for line in body.splitlines():
        line = re.sub(r"[*#_~'|\x60]", " ", line)
        line = re.sub(r"\s+", " ", line).strip(" \t:：-")
        line = re.sub(r"^\d{1,2}(?:[、)]\s*|[.]\s+)", "", line)
        if not line or line.startswith("[banzi-next "):
            continue
        if _LABEL.fullmatch(line):
            heading = line
            continue
        if not _BLANK.fullmatch(re.split(r"[:：]\s*", line)[-1]):
            yield heading + " " + line
        heading = ""


def assess(body: str, *, waiting=False) -> list[str]:
    """Flag conspicuously absent material, not accuracy or business feasibility."""
    facts = list(_facts(body.partition("<oai-mem-citation>")[0]))
    text = "\n".join(facts)
    # A waiting report has no obligation to manufacture a business action or
    # numeric gain. These hints never authorize work or schedule a new turn.
    review = [line for line in facts if re.search(_CHECKS[_REVIEW], line, re.I)]
    has_check = any(_TIME.search(line) or _CONDITION.search(line) for line in review)
    if (waiting and text.strip()) or (has_check and _WAIT.search(text)):
        return []
    missing = [
        tr(*label)
        for label, cue in _CHECKS.items()
        if label not in (_REVIEW, _OUTCOME) and not re.search(cue, text, re.I)
    ]
    if not _has_estimate(text):
        missing.append(tr(*_OUTCOME))
    if not has_check:
        missing.append(tr(*_REVIEW))
    if _MISSED.search(text) and not _EXTRA.search(text):
        missing.append(tr(*_SHORT))
    return missing


def revision(missing: list[str]) -> str:
    """A read-only planning turn, also suitable for revising today's earlier plan."""
    selected = [
        tr(*label)
        for label in (*_CHECKS, _SHORT)
        if any(name in missing for name in label)
    ]
    reason = (
        tr(
            "重点补充" + "、".join(selected) + "。",
            "Focus on " + ", ".join(selected) + ". ",
        )
        if selected
        else ""
    )
    return (
        tr(
            "仅重拟今天的计划。只读本会话已有结果、本人工作安排及记录，遵守最新目标、暂停和授权范围。"
            "只在原对话给出完整修订稿。禁止执行或重做业务、联系他人、外发、花费、写文件、更改设置或新建定时任务。"
            "无有效目标或全部暂停时只说明现状。需要等待时说明原因和再判断条件即可。\n",
            "Revise today's plan only. Use existing results, plans and logs from your own conversation. "
            "Honor current goals, pauses and permissions. Return a complete revision in this chat only. "
            "Do not execute or repeat work, contact anyone, send messages, spend, write files, "
            "change settings or create timers. If all work is paused or no goal is active, explain and stop. "
            "When waiting, explain why and when to reassess.\n",
        )
        + reason
        + instructions(False)
    )
