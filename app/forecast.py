"""Outcome-oriented planning guidance and a lightweight completeness check."""

import re

from settings import tr


def instructions(follow: bool) -> str:
    prior = tr(
        "先对照上次预测和实绩，说明偏差原因、调整及调整后的预期。"
        if follow
        else "从目标和期限倒推今天必须取得的进展。",
        "Compare actuals with the last forecast. Explain any miss and revise the estimate."
        if follow
        else "Work backwards from the target and deadline to what must change today.",
    )
    return prior + tr(
        "按以下短标题汇报，每个目标单独算。\n"
        "**目标与差距** 写明截止日、目标、最新实绩及数据日期，算出剩余缺口和所需日均进度。\n"
        "**今日行动** 按贡献排序。说明何时做什么、做多少、怎样影响目标。区分已做和待做，单纯查数不计作增长。\n"
        "**预计结果** 逐项估计新增贡献，去重后给出今天和到期的保守至乐观总量、预计达成率、剩余差额及能否达标。"
        "只计已有授权范围内的行动，暂停和待批方案单列。若仍不足，主动提出补差动作和额外贡献，标明依赖或待批项。\n"
        "**测算依据** 写出同口径的历史基线、样本或产能和简短算式。明确区分事实、假设和预测。"
        "所需进度与预测分列。数据有限时列假设和条件测算。没有可靠依据时写明缺什么、何时补、在什么条件下能达标，给出可验证的交付预期，不编造数值。"
        "非数值目标用可验收的成果、完成条件和剩余步骤。\n"
        "**验收与调整** 指定复查时间、验收标准和低于预期时的替代动作。",
        " Use these short headings for each goal.\n"
        "**Target and gap** Give the deadline, target, dated actuals, gap and required daily pace.\n"
        "**Actions** Prioritize by impact. Give timing, volume, intended effect and what is already done. "
        "Credit no growth to checking figures alone.\n"
        "**Forecast** Estimate the incremental effect of each authorized action. Avoid double counting. "
        "Give low and high totals for today and the deadline, expected attainment, remaining gap and feasibility. "
        "Separate paused or unapproved ideas. If short, propose extra action, likely gain and dependencies.\n"
        "**Basis** Show a short calculation from comparable observations or capacity. Label assumptions. "
        "Keep the pace required distinct from the forecast. If data is limited, give a conditional scenario. "
        "If evidence is missing, state what is missing, when it can be obtained, what meeting the goal requires "
        "and what output can be verified. Never invent figures. For qualitative goals, forecast deliverables, "
        "acceptance criteria and remaining steps.\n"
        "**Review and adjust** Give a check time, threshold and alternative action if results fall short.",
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
    ("具体行动", "concrete action"): (
        r"行动|措施|方案|优先|安排|制作|产出|改写|优化|补齐|补做|设计|完成|修复|改进|整理|"
        r"测试|试验|执行|交付|提交|发布|上线|推出|调整|增加|新增|联系|跟进|准备|起草|"
        r"\b(?:actions?|plan to|will|draft|ship|release|prepare|deliver|build|produce|"
        r"complete|test|update|revise|create|fix|submit|launch|send|contact|improve|add)\b"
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
        r"验收|复查|复核|核验|检验|检查|验证|复测|对照|回看|阈值|观察|"
        r"\b(?:review|recheck|verify|check|threshold|test|measure|compare|acceptance|validate)\b"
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


def assess(body: str) -> list[str]:
    """Flag conspicuously absent material, not accuracy or business feasibility."""
    facts = list(_facts(body.partition("<oai-mem-citation>")[0]))
    text = "\n".join(facts)
    missing = [
        tr(*label)
        for label, cue in _CHECKS.items()
        if label not in (_REVIEW, _OUTCOME) and not re.search(cue, text, re.I)
    ]
    if not _has_estimate(text):
        missing.append(tr(*_OUTCOME))
    if not any(
        _TIME.search(line) and re.search(_CHECKS[_REVIEW], line, re.I) for line in facts
    ):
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
            "无有效目标或全部暂停时只说明现状。其余按下列要求修订。\n",
            "Revise today's plan only. Use existing results, plans and logs from your own conversation. "
            "Honor current goals, pauses and permissions. Return a complete revision in this chat only. "
            "Do not execute or repeat work, contact anyone, send messages, spend, write files, "
            "change settings or create timers. If all work is paused or no goal is active, explain and stop.\n",
        )
        + reason
        + instructions(False)
    )
