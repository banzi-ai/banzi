# 用 Ego 操作网页

English below · [安全与隐私](SECURITY.md)

**直接告诉牛马要做什么。** 例如，私聊发送链接，请它「比较这两款产品的规格」，或在群里说「@小助手 把这份附件上传到活动页，存为草稿」。只在可信班友和群里使用，群内回复和交付文件全群可见。

## 各会话如何使用浏览器

在飞书私聊、群聊、班子网页和 Codex 里，牛马都由 Codex 直接运行 `ego-browser nodejs`。打开网站、读取内容、点击、填表和上传都无需登记网站。演示版不连接真实浏览器。

同一位牛马为班长、每位班友和每个群分别使用一个固定 Ego 空间。再次从同一会话进入，会接续原空间的标签页。不同空间可能共用登录。操作前请核对账号和提交记录，避免两人修改同一份草稿或重复提交。

**只接入可信班友和群。** 班友和群聊使用与班长相同的 Codex 执行设置。每个会话以自己的工作目录为根，使用 `:workspace`、按需请求审批（`on-request`）和自动审核（`auto_review`）。本机运行账号的权限和现有命令规则仍适用。班子不会为此修改全局权限。请把本机可读文件和浏览器已登录账号的可用操作纳入接入评估。

## 找不到空间或无法打开网页

- **命令不可用、连接失败或权限不足。** 先核对 Ego 是否启动、本机 Codex 能否运行 `ego-browser`，再查看该会话实际返回的错误。清单读取失败时不会把空间当作丢失。
- **空间确实缺失。** 每次接续前按完整名称核对当前编号。若清单有效且该名称缺失，牛马通过当前会话的 `.banzi-help` 请求班子核实绑定和 Ego 实例。通过核验后按同一名称补建空白空间，再由 Codex 直接接续。遇到重名、绑定不符或创建结果不明时会停止。
- **网站要求登录。** 补建空白空间无法还原旧标签页和登录状态。请在对应空间核对并按网站要求登录。对已提交的操作，先确认结果再继续。

## 业务 Skill 和本机工具

班长、班友私聊和群聊均由 Codex 按牛马绑定的业务 Skill 直接调用本机工具。请按 Skill 说明安装依赖并核对账号。班子不额外注册业务工具，也不在项目配置里屏蔽本机的 MCP 服务。接入前请检查本机已经启用的工具及其权限。

升级时，旧任务可能仍在使用原有的接口程序和登记文件。请先保留这些文件，等任务结束后再清理。若旧 Skill 只写了专用工具的调用方式，请改为提供可在本机直接运行的步骤，勿将凭据写入 Skill 或内推包。

# Using Ego Browser

**Tell your agent what you need.** Send a link in a DM and ask for a product comparison. In a group, try “@Atlas, upload this attachment to the event page and save it as a draft.” Everyone in the group can see the reply and delivered files.

## How chats use the browser

Codex runs `ego-browser nodejs` directly in Feishu DMs, groups, the Banzi web app and Codex. Opening a site, reading, clicking, filling forms and uploading require no site registration. The demo never connects to a real browser.

Each agent keeps a separate Ego space for the owner, each teammate and each group. Returning to a chat resumes that space’s tabs. Spaces can share sign-ins in one browser. Check the account and past submissions before acting to avoid concurrent edits or duplicates.

**Only connect trusted teammates and groups.** DMs and groups use the same Codex settings as owner chats. Each uses its own working directory with `:workspace`, `on-request` approvals and `auto_review`. Existing OS account privileges and command rules apply. Banzi does not change global permissions for browser use. Consider readable local files and the actions available to signed-in browser accounts when granting access.

## Troubleshooting

- **Command, connection or permission error.** Check that Ego is running and local Codex can run `ego-browser`. Inspect the error in the affected chat. A failed space listing does not establish that the space is missing.
- **Missing space.** Codex matches the full name to the current ID before each claim. If the inventory is valid and that name is absent, the agent requests recovery through this chat's `.banzi-help`. Banzi verifies the binding and Ego instance before creating a blank space with that name. Codex then claims it directly. Duplicate names, mismatched bindings or an uncertain creation result stop this process.
- **Sign-in required.** A replacement cannot restore old tabs or sign-ins. Check the account in that space and sign in if needed. Review earlier submissions before continuing.

## Business Skills and local tools

In owner chats, teammate DMs and groups, Codex uses local tools directly as described by the agent's assigned business Skills. Check the dependencies and account for each Skill. Banzi leaves the local MCP server list unchanged. Review enabled tools and permissions before sharing access.

Keep legacy providers and registration files in place until work started before the upgrade finishes. If a Skill only describes a legacy tool, update its instructions with steps Codex can run locally. Keep credentials out of Skills and referrals.
