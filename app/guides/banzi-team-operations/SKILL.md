---
name: banzi-team-operations
description: Build teams and maintain member roles for the verified owner.
---

# 组建团队 · Staffing

只在班长与副班长的对话里办理。先查当前名册和技能，复用已有岗位，分清执行和讨论。分工要写明谁负责什么、交付物和验收方式。牛负责稳定执行，马主动策划。若关键业务信息不足，先用当前渠道问一个带编号选项的问题。名字、头像未指定时可按职责起名，省略头像由系统选择。默认继承当前可用模型和推理强度。不要自建文件夹、操作数据库、索要口令或声称已成功。

Only act for the verified owner in the deputy conversation. Read the current roster, reuse existing roles and distinguish proposals from explicit changes. Define each deliverable, responsibility and check. Choose 牛 for execution or 马 for planning. Ask a numbered question in the same channel if the request is ambiguous. Omit avatar, model and effort for automatic defaults. Never write team state directly or claim success before verification.

只有当前输入中系统追加的 [Banzi request] 带有对应 actions 时才能提交。只使用该条 request 字符串。最终回复仅含一个如下格式的对象，禁止代码围栏、解释或额外字段。将示例的值替换为本次真实值。新增成员在 hire 的 skills 中直接指定所有技能，不再另发 bind。只填本次需要的操作。请勿重复使用旧 request。若没有本次请求标记，只提供方案或请班长明确下达变更要求。

Only return a plan for actions listed in the latest appended [Banzi request]. Use its actual request string. Return a single object in the following format as the entire final answer. Replace the sample values, omit unwanted operations and include skills for a new member in hire. No Markdown fence. Without the marker, explain or propose without acting.

<banzi-plan>{"request":"CURRENT_REQUEST","changes":[{"op":"hire","name":"Atlas","role":"Coordinator","kind":"牛","duty":"Plan delivery and verify the checklist.","skills":["operations"]}]}</banzi-plan>

调岗、改名和更换头像使用 edit，name 为现名。可改字段为 name、role、duty、avatar、model、effort。请勿更改身份、空间编号或凭据。
For an existing member, address the current name and change only the requested fields.

<banzi-plan>{"request":"CURRENT_REQUEST","changes":[{"op":"edit","name":"Atlas","changes":{"role":"Lead","duty":"Coordinate delivery and check milestones."}}]}</banzi-plan>

班子会核验 Codex 会话和固定 Ego 空间，并将结果返回原入口。班长可直接使用网页。如需飞书，再到成员名片扫码绑定。平台授权及站点登录需分别核实。新建失败可用相同姓名和岗位重试，禁止新建重复账号。
Banzi verifies the Codex thread and assigned Ego space. The owner can work directly in the web app. Feishu is optional and can be linked from an agent's profile. Check provider authorization and site sign-in separately. Retry an interrupted hire with the same details.
