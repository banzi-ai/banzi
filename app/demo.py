"""Local-only walkthrough. No Codex, browser automation or Feishu transport."""

import json
import re
import secrets
from copy import deepcopy
from types import SimpleNamespace

from deputy import CLOSE, MARKER, OPEN, owner_chat, review_line
from team import Team, key, tr


def example_plan(c, payload):
    """Only the documented example uses these simulated roles. Live planning uses Codex."""
    if not owner_chat(c) or len(payload) != 1:
        return
    text, sep, data = payload[0]["text"].partition(MARKER)
    if not sep or not re.search(r"跨境电商|电商|e-?commerce", text, re.I):
        return
    req, _ = json.JSONDecoder().raw_decode(data)
    if "hire" not in req["actions"]:
        return
    zh = bool(re.search(r"电商", text))
    cards = (
        [
            (
                "运营牛",
                "运营负责人",
                "制定店铺运营计划，跟踪库存与订单并协调交付。",
                "牛",
                "operations",
            ),
            (
                "创意马",
                "内容策划",
                "策划商品卖点、选题和发布日历，交付双语文案。",
                "马",
                "content-planning",
            ),
            (
                "数据牛",
                "数据分析",
                "核对销售和投放指标，标明数据缺口并提出改进建议。",
                "牛",
                "data-analysis",
            ),
        ]
        if zh
        else [
            (
                "Atlas",
                "Operations lead",
                "Plan store operations and track inventory, orders and delivery.",
                "牛",
                "operations",
            ),
            (
                "Maple",
                "Content planner",
                "Create a bilingual editorial calendar and product copy.",
                "马",
                "content-planning",
            ),
            (
                "Pine",
                "Data analyst",
                "Check sales and ad metrics and report gaps and recommendations.",
                "牛",
                "data-analysis",
            ),
        ]
    )
    changes = [
        dict(op="hire", name=n, role=r, duty=d, kind=k, skills=[s])
        for n, r, d, k, s in cards
    ]
    return (
        OPEN
        + json.dumps(dict(request=req["request"], changes=changes), ensure_ascii=False)
        + CLOSE
    )


class EphemeralCodec:
    """Only for disposable synthetic data under a TemporaryDirectory."""

    def protect(self, value):
        return value

    def unprotect(self, value):
        return value


class DemoAgent:
    def __init__(self):
        self.threads = {}

    def project(self, path, name):
        return "demo-" + key(str(path))[:12]

    def models(self):
        return {"demo": ["medium"]}

    def create(self, m, c):
        tid = "demo-" + secrets.token_hex(8)
        self.threads[tid] = dict(id=tid, name=m["name"], turns=[])
        return tid

    def read(self, c, full=True):
        return deepcopy(self.threads[c["thread"]])

    def update(self, m, c):
        self.threads[c["thread"]]["name"] = m["name"]

    rename = update

    def send(self, m, c, payload, client_id):
        tid = secrets.token_hex(8)
        answer = example_plan(c, payload) or tr(
            "演示回复已生成。本次消息仅保存在临时目录，未向任何外部服务发送。",
            "Demo reply. This message stays in a temporary folder. No external service was contacted.",
        )
        turn = dict(
            id=tid,
            status="completed",
            items=[
                dict(type="userMessage", clientId=client_id, content=payload),
                dict(type="agentMessage", phase="final_answer", text=answer),
            ],
        )
        self.threads[c["thread"]]["turns"].append(turn)
        review_line(
            c, tr("任务：体验班子的本地对话。", "Task: Try a local conversation.")
        )
        return tid, "已提交"

    def close(self):
        pass


class DemoBridge:
    def __init__(self, team, dispatcher):
        self.pipes = {}
        self.team = team
        for mid in team.get()["members"]:
            self.link(mid)

    def link(self, mid):
        with self.team.lock:
            t = self.team.get()
            t["apps"][mid] = dict(version="demo")
            self.team.save(t)

    def request_names(self, *args):
        pass

    def info(self, mid):
        return dict(
            state=tr("模拟连接", "Simulated"), bound=True, waiting=False, pending=None
        )


def make_demo(root):
    api = DemoAgent()
    team = Team(
        root, api=api, ego=lambda name: int(key(name)[:7], 16), codec=EphemeralCodec()
    )
    team.demo = True
    team.bridge = DemoBridge
    team.demo_login = SimpleNamespace(approve=lambda port, digits: True)
    team.setup()
    return team
