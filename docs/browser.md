# 班友可以用哪些网页和工具

English below · [安全与隐私](SECURITY.md)

**查网页直接发链接。** 真实安装中，班友可以私聊牛马，或在飞书群里点名说「@小助手 帮我读一下这个链接，列出三个要点」，再附上普通公网 HTTPS 地址。牛马会在自己的固定 Ego 空间里用 `open` 打开、用 `read` 读取，无需登记站点。`sites` 只列已配置的快捷入口，列表为空也可以直接发链接。

**先确认哪些信息可以分享。** 这个空间沿用已有登录状态，班友可能看到共用账号能访问的数据。群内回复和文件全群可见。请勿发送密码、验证码或含登录凭据的链接。仅使用这位牛马的空间，不访问本机或内网地址。

| 想做什么 | 使用的工具 | 谁来准备 |
| --- | --- | --- |
| 打开并读取普通公网 HTTPS 网页 | `ego_browser` 的 `browser` | 直接发链接 |
| 查看已打开页面中的指定文字 | `banzi_page` | 班长指定页面和区域 |
| 在指定网站填表或提交 | `ego_browser` 的 `browser` | 管理员登记站点，班长绑定对应 Skill |
| 执行指定接口操作 | `banziapi` 的 `skill_api` | 管理员登记经审查的程序，班长绑定对应 Skill |
| 使用专用只读查询 | `banziread` | 管理员登记一对读工具和查询程序，班长绑定该 Skill |

班友需通过飞书私聊或群内点名消息核验及会话隔离检查。共享文字和工具结果可能进入模型及聊天记录，班长可以查看记录。演示模式不连接真实浏览器。

## 固定空间找不到时

班子可以比 Ego 先启动。运行期间会检测 Ego 进程是否启动或重启，等它稳定约两分钟后核对空间清单，使用时也会检查。**不会定时巡检标签页或网页内容。** 班子按登记全名匹配空间，编号变化不影响接续。

核实原实例、绑定和稳定清单后，才会给确实缺失的空间补建同名空白空间。首次登记要有至少一个可核实的原空间。重名、实例不符或上次创建结果不明时会停止相应操作。**补建无法还原登录、标签页或上次操作。** 请在该空间重新登录、打开页面，先核对上次提交结果，避免重复提交。

## 给常查的页面区域起名

已有的 `banzi_page` 配置继续生效。想给看板上的某块区域起个名字，方便反复查询时，可按下面的步骤设置。独立安装使用下方的数据目录，文中的 `~` 指运行班子的系统用户主目录。

| 系统 / System | 数据目录 / Data directory |
| --- | --- |
| Windows | `%LOCALAPPDATA%/BanziCommunity` |
| macOS | `~/Library/Application Support/BanziCommunity` |

1. 把需要的 Skill 绑定给牛马。例如使用内置的 `brief`。
2. 在数据目录的 `.private/banzi-pages.json` 保存下面的 UTF-8 示例，换成实际地址和选择器。两层键分别是 Skill 名和页面名。
3. 在该牛马的固定空间中登录，保留一个匹配的标签。确认选定区域的所有文字都可以向班友分享。重启班子后，请班友问“查一下 brief.daily 的订单数”。
4. 工具用 `{}` 列出已授权的名称，用 `{"page":"brief.daily"}` 读取当前内容。页面过期时请先在 Ego 刷新。

```json
{
  "brief": {
    "daily": {
      "url": "https://reports.example.org/team",
      "selector": "#orders"
    }
  }
}
```

仅支持带路径或结尾斜杠的公网 HTTPS 地址，域名使用小写。不要带端口、查询参数、片段或编码路径。使用唯一匹配的 `#id` 或 `.class`，最多 32 页，每次最多 16,384 个可见字符。空间忙、地址变化、匹配数量不对或结果过长时不返回内容。此工具不能打开链接、刷新、操作表单、跨框架读取或运行脚本。

所有绑定该 Skill 的牛马都适用，各自只读取自己空间内的内容。删除或修改条目后，原授权在下次读取时失效。新增或修改后重启班子。已有只读配置可继续使用，不会因登记其他工具而变成可写。

## 本机管理员可选的工具登记

普通网页可以直接打开、阅读、滚动和跟随同站链接。**填表、上传、提交和调用私有接口仍需登记。** 已有登记继续生效。安装、内推或绑定 Skill 本身不会授予这些权限。登记的 Python 程序能以本机运行账号的权限执行。先审查来源和代码，使用专门的低权限测试账号，避免授权同时承载私人资料的网站。禁止把密钥、登录状态或真实配置放进 Skill、内推包或公开仓库。

下面是仅用于核对格式的虚构站点，不含 Python 代码。请使用测试环境，保留已有登记，避免覆盖其他工具。

1. 准备本机 Skill `~/.codex/skills/sample-team/SKILL.md`，文件头包含 `name: sample-team` 和 `description`。避免与内置 Skill 重名。在它旁边创建 `.local-api/sites.json`，按下方示例填写。
2. 计算 `sites.json` 实际文件的 SHA-256，将下方第二个示例中的占位值替换为 64 位小写十六进制摘要。按 UTF-8 保存到 `~/.codex/banzi-local/registry.json`。这里使用系统主目录下的 `.codex`，即使指定了其他 `CODEX_HOME` 也一样。
3. 单独计算最终 `registry.json` 的 SHA-256，将摘要本身作为一行纯文本写入数据目录的 `.private/installed_skills.sha256`。原桌面安装沿用原工作区和程序目录中的旧校验文件。不要移动它。请使用普通文件，不要使用软链接或硬链接。
4. 等工作空闲后重启班子，在“我的牛马”绑定刚登记的本机 Skill。由可访问该牛马的班友发起新的飞书单聊消息，用 `sites` 核对配置的入口。只查询测试内容，不提交表单。

### sites.json

```json
{
  "version": 1,
  "skill": "sample-team",
  "sites": ["https://reports.example.org/board"],
  "extra": [],
  "rules": {"https://reports.example.org": {}}
}
```

### registry.json

```json
{
  "version": 1,
  "files": {"sample-team": {"sites.json": "<sha256-of-sites.json>"}},
  "entries": {}
}
```

- **站点范围**。`sites` 和 `extra` 都会授权对应 HTTPS 来源，`rules` 中每个来源有一项。**示例中的 `/board` 是入口，授权范围可能包括同一来源下的其他页面。** 可用操作包括点击、填表和上传本会话目录内允许的文件。部分敏感操作会被拦截。遇到登录或验证码，请由账号持有人处理。
- **API**。`files` 按 Skill 名列出 `.local-api` 下每个经审核文件的文件名和摘要。`entries` 仅用于接口，格式为 `{"sample-team":["sample-team","service.py"]}`，依次指向已登记的提供方和 Python 入口文件。先在 `files` 登记该文件。站点规则与 API 可以分别启用。使用 `list` 查看允许的操作。
- **只读工具**。同一提供方需登记 `metric_tool.py` 和 `shared_read.py`，只能有一个读工具提供方。仅做只读查询时可保持 `entries` 为空。接口和查询程序的合成示例见源码仓库的 `app/tests/test_installed_skills.py`。
- **撤销**。只停某个牛马时解除对应 Skill 绑定。停用指定工具时删除相应登记项，重新计算清单摘要。停用全部登记工具时移除校验文件。变更后空闲重启，并用新消息核对工具列表。撤销登记后仍能读取普通公网网页，已提交的操作也不会自动撤销。若要停止某位班友使用，请在飞书撤销访问。

# Web pages and tools for teammates

**Send a link to read a page.** In a live installation, teammates can DM an agent or mention it in a Feishu group. Try “@Atlas, summarize this page in three points” with a public HTTPS link. The agent uses `open` and `read` in its assigned Ego space. No site registration is needed. `sites` lists configured shortcuts only. You can send a link even if the list is empty.

**Check what you can share.** The space keeps its existing sign-in, so teammates may see data available to the shared account. Everyone in the group can see replies and files. Never send passwords, verification codes or links containing credentials. Use only the agent’s own space and avoid local or private network addresses.

| Goal | Tool | Setup |
| --- | --- | --- |
| Open and read a public HTTPS page | `browser` on `ego_browser` | Send a link |
| Read selected text on an open tab | `banzi_page` | The owner selects a page and section |
| Fill or submit a form | `browser` on `ego_browser` | Register the sites and assign the Skill |
| Call named operations | `skill_api` on `banziapi` | Register a reviewed provider and assign the Skill |
| Run a dedicated read-only query | `banziread` | Register a reader pair and assign its Skill |

Feishu teammates need a verified DM or group mention and an isolated chat. Shared text and results can reach the model and conversation history. The owner can review conversations. Demos never connect to a real browser.

## Missing Ego spaces

Banzi can start before Ego. It watches for a new Ego process, lets it settle for about two minutes, then checks the space inventory. It also verifies spaces on use. **There is no periodic inspection of tabs or page content.** Banzi matches the full registered name even when IDs change.

Only a verified instance, binding and stable inventory allow a missing space to be recreated with the same name. Initial enrollment needs at least one verifiable existing space. A duplicate, a different instance or an uncertain previous creation stops the affected action. **A blank replacement cannot restore sign-in, tabs or prior actions.** Sign in again in that space, open the required pages and check previous submissions before repeating anything.

## Name a section for repeated lookups

Existing `banzi_page` settings still work. To give a dashboard section a name for repeated lookups, follow the steps below. Find the standalone data directory in the Windows and macOS table above. Here `~` means the home directory of the OS user running Banzi.

1. Assign a Skill such as the built-in `brief` to the agent.
2. Save the first JSON example above as UTF-8 in `.private/banzi-pages.json` inside the data directory. Replace the URL and selector. The two levels of keys identify the Skill and page.
3. In the agent’s assigned space, sign in and leave one matching tab open. Check that the entire selected section can be shared. Restart Banzi and ask a teammate to request the order count from `brief.daily`.
4. The reader accepts `{}` to list available names and `{"page":"brief.daily"}` to read the current section. Refresh in Ego first if the page is stale.

Use a public HTTPS URL with a lowercase domain and explicit path or trailing slash. Omit ports, queries, fragments and encoded paths. Use one unique `#id` or `.class`. The maximum is 32 pages and 16,384 visible characters per read. Busy spaces, changed addresses, missing or duplicate matches and oversized results yield no content. This reader cannot navigate, refresh, operate forms, read child frames or run scripts.

All agents assigned that Skill can read the section in their own spaces. Removing or editing a page invalidates the previous grant on the next read. Restart after additions or changes. Existing page settings remain read-only when other tools are enabled.

## Optional local registration for administrators

Teammates can open and read ordinary pages, scroll and follow same-site links. **Form entry, submissions, uploads and private API calls still require registration.** Existing registrations remain in effect. Importing, referring or assigning a Skill alone grants no such access. Python providers run with the local service account’s privileges. Review their code and origin, use a limited test account and avoid sites that also hold private information. Keep credentials, sign-ins and real configurations out of Skills, referral packages and public repositories.

The two JSON examples above use a fictional site and contain no executable code. Use a test environment and preserve existing registrations.

1. Prepare `~/.codex/skills/sample-team/SKILL.md` with `name: sample-team` and a description in its front matter. Avoid built-in names. Save the site example above in `.local-api/sites.json` alongside it.
2. Compute SHA-256 over the actual bytes of `sites.json`. Replace the placeholder in the registry example above with the 64 lowercase hexadecimal digits. Save the UTF-8 registry at `~/.codex/banzi-local/registry.json`. This path uses the OS home directory even with a custom `CODEX_HOME`.
3. Hash the finished registry file separately. Save only that lowercase digest on one plain-text line in `.private/installed_skills.sha256` in the data directory. Existing desktop installations keep their workspace and original pin beside the program. Use regular files without symbolic or hard links.
4. Restart Banzi when idle, assign the registered local Skill under **My team**, then send a fresh Feishu direct message as an authorized teammate. Check the configured shortcuts with `sites`. Use synthetic data and avoid submitting forms.

**Scope.** Both `sites` and `extra` authorize HTTPS origins. Include one `rules` entry per origin. **The example path `/board` is an entry point. Other pages on that origin may be accessible.** Interactions can include clicks, form input and uploads of eligible files from this chat’s workspace. Some sensitive actions are blocked. Leave sign-in and verification to the account holder.

**APIs.** Under `files`, map each Skill to its reviewed file names and SHA-256 digests in `.local-api`. An optional `entries` mapping such as `{"sample-team":["sample-team","service.py"]}` identifies the registered provider and Python entry point. Register that file under `files` first. Sites and APIs can be enabled independently. Use `list` to inspect available operations.

**Dedicated reader.** Register `metric_tool.py` and `shared_read.py` together under a single provider. Only one reader provider is supported. For a reader alone, leave `entries` empty. The source repository includes synthetic examples in `app/tests/test_installed_skills.py`.

**Revocation.** Unbind a Skill to remove it from one agent. To disable a tool, remove its registration and update the registry digest. Remove the pin to disable all registered tools. Restart when idle and check the tool list in a new message. Public web reading remains available after revocation. This will not undo actions already submitted. Revoke access in Feishu to remove a teammate.
