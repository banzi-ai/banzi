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

## 可选的本机接口和只读工具

以下配置仅供维护专用 `banziapi` 接口和 `banziread` 读工具的管理员使用。**浏览网页无需做以下配置。** 旧站点清单和只读区域设置不再限制网页操作。撤销专用工具也不会关闭浏览器访问。

1. 审查本机程序。将提供方文件放在 `~/.codex/skills/<skill>/.local-api/`。这里的 `~` 指运行班子的系统用户主目录。程序可以使用本机服务账号的权限。请勿把凭据或登录状态放进技能和内推包。
2. 在 `~/.codex/banzi-local/registry.json` 中保留原有条目，按下方示例登记实际文件。将示例占位值替换为对应文件的 64 位小写 SHA-256 摘要。`entries` 的两个值分别指向提供方和 Python 入口文件。只读工具需要同一个提供方的 `metric_tool.py` 和 `shared_read.py`，仅使用只读工具时 `entries` 可为空。
3. 将最终清单文件的 SHA-256 摘要单独写入下表中的校验文件。保留普通文件，避免使用链接。重新启动班子，为指定牛马绑定对应的本机 Skill，并使用测试数据核对。解除技能绑定可停用该成员的专用工具。要撤销某个程序，删除相应登记条目，更新清单摘要并重启。

| 安装 / Installation | 校验文件 / Registry pin |
| --- | --- |
| Windows | `%LOCALAPPDATA%/BanziCommunity/.private/installed_skills.sha256` |
| macOS | `~/Library/Application Support/BanziCommunity/.private/installed_skills.sha256` |
| 原桌面安装 / Original desktop | 程序目录下原有的 `installed_skills.sha256` / Existing pin in the application directory |

```json
{
  "version": 1,
  "files": {"sample-team": {"service.py": "<sha256-of-service.py>"}},
  "entries": {"sample-team": ["sample-team", "service.py"]}
}
```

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

## Optional local APIs and read tools

These instructions apply only to administrators maintaining dedicated `banziapi` and `banziread` programs. **Skip this section for web browsing.** Old site lists and read-only region settings no longer constrain browser actions. Revoking a dedicated tool does not disable browser access.

1. Review local provider files in `~/.codex/skills/<skill>/.local-api/`. Here `~` is the home directory of the OS user running Banzi. Providers run with the service account's permissions. Keep credentials and sign-in state out of skills and referrals.
2. Use the example above to update `~/.codex/banzi-local/registry.json` while preserving existing registrations. Replace the placeholder with the file’s 64-character lowercase SHA-256 digest. Each `entries` pair identifies a provider and its Python entry point. Read tools require `metric_tool.py` and `shared_read.py` from the same provider. A read-only setup can leave `entries` empty.
3. Write the digest of the final registry to the pin file in the table above. Use regular files, avoid links and restart Banzi. Assign the local Skill to the agent and verify with test data. Unassign the Skill to disable the dedicated tools for that agent. To revoke a program, remove its registration, update the pin and restart.
