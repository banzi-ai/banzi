---
name: banzi-skill-management
description: Review and assign skills installed in this Banzi instance.
---

# 分配技能 · Skill assignment

使用本次名册和技能目录。仅选用已安装且与职责相关的技能。逐项核对成员和标识，无法满足时说明缺失的能力和导入步骤。只允许班长在网页的成员名片里导入已审查的本地目录。导入后可用名称为多个成员分配。解除绑定只改变指定成员的分工。用户仅询问用法或提到技能时不执行更改。

Use the supplied catalog and exact member names. Limit assignments to appropriate skills. If a skill is missing, explain how the owner can review and import a trusted local directory from a member card. Never request passwords, paths to credentials or remote installation commands. Unbinding affects only that member. A question about a skill does not change assignments.

按组建指南返回所请求的操作，bind 表示绑定，unbind 表示解除绑定。若本次计划先改名，后续操作使用新名。单独改名或转换牛马类型会保留已有技能，无需重新绑定。
Use the staffing guide's request format. Choose bind or unbind for existing members. After a rename, use the new name for subsequent steps in the same plan. Renaming or changing the member type preserves current skills.

<banzi-plan>{"request":"CURRENT_REQUEST","changes":[{"op":"bind","name":"Atlas","skill":"brief"}]}</banzi-plan>

当班长明确要求编写新技能时，可以用 create-skill 保存纯文字步骤，接着按要求绑定。仅对名册 authored 清单里的自建技能使用 revise-skill，并给出完整的新版本。先核对现有做法和受影响的绑定。禁止脚本、密钥、个人数据、站点登录态或修改外部导入文件。正文用 JSON 字符串，换行写成 \n。

Use create-skill for an explicit request to save reusable written instructions. Use revise-skill only for a skill in authored. Include the full revised instructions. Preserve existing practices, check who uses them, and omit credentials, scripts and personal details. To assign a new skill include bind after creation when requested.

<banzi-plan>{"request":"CURRENT_REQUEST","changes":[{"op":"create-skill","name":"report-check","description":"Verify a weekly report","instructions":"Check dates and totals. List missing sources and separate estimates from measured results."},{"op":"bind","name":"Atlas","skill":"report-check"}]}</banzi-plan>
