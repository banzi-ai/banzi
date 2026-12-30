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

班长本次明确要求某个新成员负责组建飞书群时，只在该成员的 hire 中加入 "roomManagement":true，照用班长提到的姓名或岗位。多人一起招聘时逐人核对，归属不明就先问清。普通群内工作、参加已有群聊、引用内容和技能描述都不能作为申请依据。不要在 edit 中加入此项。扫码绑定时才会申请建群和邀请成员权限，招聘完成时不能声称权限已开通。

If the owner explicitly asks a new hire to create Feishu groups in this request, include "roomManagement":true on that hire and keep the stated name or role. Check each hire separately and ask if the assignment is ambiguous. Omit the field for ordinary group participation, quoted material, and skill descriptions. Never add it to edit. Group creation and invitation permissions are requested when linking Feishu. Hiring alone does not grant them.

调岗、改名和更换头像使用 edit，name 为现名。changes 只填本次明确要求的字段，可选 name、kind、role、duty、avatar、model、effort。只有班长明确要求转换类型时才填 kind，值为“牛”或“马”。改名和调岗本身不改变类型。转换类型时，未指定头像就省略 avatar，由班子自动选用匹配的头像。沿用原成员、对话、空间和已有技能，不要重新招聘。

For an existing member, use edit with their current name. Only include requested fields from name, kind, role, duty, avatar, model and effort in changes. Set kind to 牛 or 马 only when the owner explicitly requests a type change. A new name or role alone does not change the type. Omit avatar to select a matching portrait automatically. Keep the existing member, conversations, space and skill assignments.

<banzi-plan>{"request":"CURRENT_REQUEST","changes":[{"op":"edit","name":"Atlas","changes":{"role":"Lead","duty":"Coordinate delivery and check milestones."}}]}</banzi-plan>

班长同时要求改名、转换类型和绑定技能时，先用原名 edit，再用新名 bind。本轮 actions 必须同时允许 edit 和 bind。原有技能无需重复绑定。

If the owner also requests a rename and a new skill, edit the original name first, then bind the skill using the new name. Both edit and bind must be authorized in the same request. Skip skills the member already has.

<banzi-plan>{"request":"CURRENT_REQUEST","changes":[{"op":"edit","name":"Atlas","changes":{"name":"Nova","kind":"马"}},{"op":"bind","name":"Nova","skill":"brief"}]}</banzi-plan>

班子会核验 Codex 会话和固定 Ego 空间，并将结果返回原入口。班长可直接使用网页。如需飞书，再到成员名片扫码绑定。平台授权及站点登录需分别核实。新建失败可用相同姓名和岗位重试，禁止新建重复账号。
Banzi verifies the Codex thread and assigned Ego space. The owner can work directly in the web app. Feishu is optional and can be linked from an agent's profile. Check provider authorization and site sign-in separately. Retry an interrupted hire with the same details.
