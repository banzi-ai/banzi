# 安全与隐私 · Security and privacy

## 适用范围

班子 Banzi 供可信的本机操作者试用。服务仅绑定回环地址。请勿通过公网隧道、反向代理或端口转发共享本机管理页面。每次核对桌面提示中的端口和数字，拒绝未经本人发起的登录。在共享设备上使用独立的系统用户和浏览器配置。

两种安装共用源码和通用工具。独立安装使用专属数据目录，工作文件与原有项目分开。原桌面安装继续使用原入口、工作区和已登记的本机工具。升级时保留已有会话和绑定，不自动迁移或合并历史。发布包包含工具加载、权限校验和空间恢复代码。各自的工作数据、凭据、私有技能、接口程序和登记文件只留在本机。**不要把真实工作区、数据库、安装标记或扩展复制进解压目录。** 数据库中的绝对路径可能仍指向正在使用的文件。独立测试应使用合成数据。

SQLite 的键值记录使用当前系统用户的密钥保护。Windows 用 DPAPI。macOS 通过钥匙串保存随机密钥，数据目录内的 keychain.id 用于定位密钥。附件、交付文件、工作记录、Codex 登录与会话资料另存本地，不属于 SQLite 值的加密范围。请按敏感数据管理整个目录及备份。勿把运行目录、令牌、登录二维码、用户标识、截图或真实消息提交到公开仓库。

真实模式下，发给模型的任务和相关文件可能交给模型服务。Ego 会在同一浏览器安装中创建单独命名的工作空间。请自行确认其中登录的账号。

班子运行时，协作请求和答复以明文 JSON 文件保存在发起会话的 `.banzi-help` 目录。班子会处理该目录中符合格式的请求。请把写入权限留给本会话，不向其中解压附件或同步外部文件。协作只转交必要的文字，沿用原发起人的身份。接收成员忙时单独排队，结果由原成员核实后回复。

## 班友工具和信任范围

- **只接入可信班友和群。** 班长、班友私聊和群聊都采用同一套 Codex 执行设置。每个会话以自己的工作目录为根，使用 `:workspace`、按需请求审批（`on-request`）和自动审核（`auto_review`）。本机运行账号的权限和现有命令规则仍适用。班子不会为此修改全局权限或自动同意所有请求。
- 各入口均由 Codex 直接运行 `ego-browser`。打开页面、点击、填表和上传无需登记网站。升级后，请重新检查应用可见范围和浏览器中的账号。旧的站点清单和只读区域设置不再限制网页操作。
- 班长、每位班友和每个群使用各自的工作目录和 Ego 空间。空间分开管理标签页，同一浏览器可能共用登录。**请按班友可能访问本机可读文件、已登录账号中的数据和操作权限来安排接入。** 请使用专门的工作账号，勿在聊天中发送凭据。群内回复和文件全群可见。
- 所有会话都由 Codex 直接使用牛马已绑定的业务 Skill。班友和群聊不额外注入专用代理，项目配置也不再屏蔽本机的 MCP 服务。升级前请审查这些服务能访问哪些数据、能操作哪些账号，以及可能产生的费用。班子管理权限仍按发起人核验。详见[浏览器与本机工具](browser.md)。
- 从 GitHub、内推包或聊天中导入同名 Skill 不会继承登记。登记的 Python 程序按本机服务权限运行，可能访问账号、修改数据或产生费用。SHA-256 用于核对文件完整性，不能证明程序安全。只登记审查过的文件，限制登记清单、校验文件和程序目录的写入权限。
- 撤销专用工具不会关闭浏览器访问、取消已提交的操作或清除会话中已分享的内容。要停止某人使用，请在飞书撤销相应访问并核对群成员。
- Ego 晚于班子启动时，班子会识别新进程，待稳定后核对空间。不会定时巡检标签页。补建空白空间无法恢复登录和标签，也不会重放任务。

## Codex 登录与本机确认

`setup` 和 `run` 默认沿用本机 Codex 中已登录的 ChatGPT 或兼容 Responses 的 API。`--auth login` 仅用于指定本机 Codex 已有的 ChatGPT 登录，`--auth api` 仅使用 API 配置。若没有可用配置，请先在本机 Codex 中处理，再启动班子。班子无需另行登录。网页六位数字只用于确认本机浏览器访问。

新装时两种方式都使用本机 Codex 会话目录（`CODEX_HOME`，默认 `~/.codex`）。牛马会使用相应的账号额度或 API 计费，新会话可能出现在 Codex 中。**请保留原会话目录。** 退出 ChatGPT 后请在原本机 Codex 中恢复登录。旧版单独登录的资料原样保留，班子不会复制旧凭据或代为重新登录。自动更新的备份不含本机 Codex 目录里的原生会话历史。

## 自动更新与备份

官方独立 ZIP 版的启动器默认在启动后及运行期间每 6 小时访问 [GitHub 发布页](https://github.com/banzi-ai/banzi/releases)，包括 alpha 预览版。它从同一仓库获取安装包和 SHA-256 摘要，校验通过后才会安装。请确认信任该发布来源。变更 `BANZI_REPOSITORY` 不会把更新来源改成其他仓库。原桌面安装、源码和演示环境不参与自动更新。

默认开启自动更新。班长可在网页右上角「班长 · 设置」里关闭或重新开启「自动更新」。开关保存在本机，重启后仍然有效。关闭后，已经下载但尚未切换的更新也不会安装。启动环境中禁用自动更新时，网页开关为只读。

班子会等待连续空闲约 30 秒且飞书收发完成，再把 `BanziCommunity` 备份到同级的 `BanziUpdates`。启动器目录保留原样。新版接单前若未通过启动检查，启动器会自动回退。新版开始接单后，不再用旧备份覆盖数据。自动更新成功、失败和回退时都不主动通知。班长可随时打开右上角的「设置」查看当前运行版本和自动更新开关。

`BanziUpdates` 中既有备份也有会被执行的新版程序。请限制这两个目录的读写权限，避免上传、共享或手工替换其中的文件。启动器会清理旧版本及关联备份，需长期保存的资料请另行备份。若想自行审核后再升级，启动前设 `BANZI_AUTO_UPDATE=0`，保留已生效版本并关闭后续自动更新。

## Codex API

- 班子从本机 Codex 读取 API 配置。密钥可来自本机 Codex 的 API 凭据、提供商 `env_key` 指定的变量，或匹配当前接口的 `OPENAI_API_KEY`、`CODEX_API_KEY`。对于仅通过 `OPENAI_BASE_URL` 指定的自定义地址，需同时在启动环境中提供对应密钥。
- 自定义接口须支持流式 Responses。可沿用 `openai_base_url` 或当前 `model_provider` 的 `base_url`、`env_key` 及模型设置。使用 HTTPS 和 Bearer 认证，本机回环服务也可用 HTTP。仅支持 Chat Completions、需要额外认证头、查询参数或外部认证命令的接口无法直接使用。
- 如果只在当前终端设置临时变量，需从这个终端启动班子。另开的终端、桌面快捷方式或登录启动项可能读不到。自定义网关已指定模型时，本次运行的成员使用该模型，原成员设置保留。缺少推理强度的模型使用默认设置。
- 升级旧 API 安装时，若历史在 `BanziCommunity/.codex-community`，班子和共享窗口继续从原处加载。原桌面会话仍在本机 Codex 目录。若找不到匹配的 API，请恢复原提供商配置，不要换账号、移动历史或重建团队。
- 请核对提供商、计费账号和班友访问范围。班友任务也会通过所选接口，可能产生费用。班子在内存中读取 API 密钥，交给需要它的 Codex 进程，不把明文密钥写入磁盘或启动参数。不要将密钥发到聊天、快捷方式、日志或工单。

## 可选的飞书接入

网页使用无需飞书账号或绑定。独立安装会安装飞书 SDK 和二维码组件。若启用中国版飞书，飞书会处理扫码、账号与应用标识、消息、联系人显示名和文件。发起应用绑定时请检查注册页上的权限。测试接入时请使用独立的测试应用。同一应用只运行一个接收实例。新建应用时班子会传入所选内置头像的公开图片链接，默认由 images.weserv.nl 转发 imgdb.io 的图片。可改用自有 HTTPS 目录。班子不会把本地图片上传到图床。关闭本地服务不能撤销飞书授权或删除云端数据。

请只在可信群里邀请牛马，并告知群成员哪些消息会交给模型处理。飞书的 `im:message.group_msg` 权限允许应用读取所在群的消息。只有群成员明确 @ 当前牛马时，班子才会读取同群最近 50 条消息中的普通文字作为模型背景。每次最多传入 50 条，每条最多 1,000 个字符。没有时间下限，较早的消息也可能随多次点名重复传入。背景内容不能授权执行操作。未授予此权限时，群成员仍可直接点名提问。

引用消息并 @ 牛马时，班子会单独核对本群直接引用的原文，即使它不在最近 50 条消息中或之前已经引用过。每次最多读取 12,000 个字符，超出会标明截断。可以直接引用问题并点名，引用本身不能授权执行操作。无法核实原文时，牛马会在需要时请你补充。

群内点名可以读取同群直接引用的文件。未引用时，明确要求处理附件才会从本群最近 30 分钟内最多 50 条消息中匹配。补取最多 3 份、总计 100 MiB，下载预算最多 30 秒。无法核验、已撤回或编辑过的历史附件会跳过。下载后的文件保存在群工作区，撤回飞书消息无法删除已下载的副本。请勿分享凭据。

沿用本机 Codex 登录时，班子为已核验的班友和群聊在对应牛马目录写入受管的 `.codex/config.toml`，按需在本机 Codex 配置中登记该目录的信任条目。保留用户原有配置，遇到冲突时停止该项接续。撤销时只清理班子生成且未被改动的条目。兼容的桌面端会在侧边栏同步前保存一份受保护的布局备份。

飞书回传时，回复中标明交付的文件、指向本会话“交付”或“附件”目录的文件链接，以及单独一行的附件路径，会作为文件发送。正文只保留文件名。相同路径只发送一次。不要在回复中链接不打算分享的原件。复用工作目录的子对话只能发送自己的交付文件。

群成员共用对话，能看到回复与交付文件，并可通过点名让牛马执行操作。不同群、不同绑定与私聊分别保存对话，群里不能执行班长管理命令。

班友单聊默认开启，所有者可查看会话记录及摘要。首次启动和升级前请确认应用可见范围，只向可信班友开放，并告知记录的使用范围。**仅在独立安装中**，可在启动前设置 `BANZI_ALLOW_GUESTS=0` 限制为本人使用。原桌面安装沿用原有访问规则。两种模式都应在飞书撤销不再需要的访问。请勿将凭据写进技能。此版本不适用于互不信任的租户。

## Reporting

Use the repository's private **Report a vulnerability** feature if the maintainer has enabled it. Otherwise request a private contact through a public issue without including technical details, private data or credentials. 请通过仓库私密漏洞报告功能联系维护者。若还未开启，只请求私下联系，不在普通 Issue 中公开漏洞细节。

## Trust boundaries

Run locally under a trusted OS account. Never expose the administrative UI over a tunnel or a shared reverse proxy. Accept only login prompts you initiated and check the port and digits. Use a separate OS account and browser profile on shared machines.

Banzi uses the same code and shared tools for both installation types. Standalone setup keeps work files in a dedicated data folder, separate from existing projects. Original desktop installations use their existing launcher, workspace and previously registered tools. Upgrades preserve conversations and bindings without moving or merging histories. Releases include provider loading, access checks and space recovery. Private data, credentials, custom Skills, provider programs and registrations stay local. **Never copy a live workspace, database, installation marker or extension into an extracted release.** Stored paths can still point to the original files. Use synthetic data for testing.

Windows protects SQLite values with per-user DPAPI. On macOS the encryption key lives in Keychain and keychain.id identifies it. Attachments, outputs, work logs, Codex credentials and conversation files are outside that protection. Treat the entire data folder and backups as sensitive.

In live mode, model providers may process task content and files. Ego creates separate named spaces inside the local browser installation. Verify each signed-in account.

While Banzi runs, it processes requests in the initiating chat's `.banzi-help` directory. Requests and replies are local, plain-text JSON files. Limit write access to that chat. Never extract attachments or sync external files into this directory. Share only necessary text. The helper works under the same requester's identity in a separate turn. The requesting agent checks the result and replies to the user.

## Teammate tools and trust

- **Connect only trusted teammates and groups.** Owner chats, teammate DMs and groups use the same Codex settings. Each uses its own working directory with `:workspace`, `on-request` approvals and `auto_review`. The local account’s permissions and existing command rules still apply. Banzi does not change global permissions or grant blanket approval.
- Codex runs `ego-browser` directly in every chat. Opening pages, clicking, filling forms and uploading require no site registration. Recheck Feishu visibility and browser accounts on upgrade. Previous lists of sites and read-only regions no longer limit browser actions.
- Each agent uses separate working directories and Ego spaces for the owner, each teammate and each group. Spaces separate tabs but can share sign-ins in one browser. **Assume teammates may have access to readable files and the data and actions available to signed-in accounts.** Use dedicated work accounts and keep credentials out of chats. Group replies and files are visible to everyone in the group.
- In every chat, Codex uses the agent’s assigned business Skills directly. Banzi no longer adds dedicated proxies for teammates and groups or disables local MCP servers in managed project settings. Before upgrading, review which accounts and data the enabled services can access and what charges they can incur. Banzi still verifies the requester’s management privileges. See [browser and local tools](browser.md).
- Importing a same-name Skill from GitHub, a referral or a chat never transfers a registration. Registered Python providers run with the local service account’s privileges. They may access accounts, change data or incur charges. SHA-256 checks file integrity but cannot establish safety. Review each provider and restrict write access to the registry, pin and program directories.
- Revoking a dedicated tool does not disable browser access, cancel submissions or erase previously shared content. To stop a person's access, revoke it in Feishu and check group membership.
- When Ego starts later, Banzi detects the new process and checks spaces after it settles. There are no periodic inspections of tabs. Recreating an empty space cannot restore tabs or sign-in and never replays a task.

## Codex sign-in and local access

By default, `setup` and `run` use an existing ChatGPT sign-in or compatible Responses API configuration from local Codex. `--auth login` selects only the local Codex ChatGPT sign-in. `--auth api` selects only the API configuration. If neither is available, configure local Codex before starting Banzi. No additional Banzi sign-in is required. The six digits on the web page only confirm local browser access.

New installations use the local Codex session directory (`CODEX_HOME`, default `~/.codex`) for both modes. Agents use the account quota or API billing, and new chats may appear in Codex. **Keep the original session directory.** If signed out of ChatGPT, restore access in the original local Codex installation. Older separate sign-in data stays in place. Banzi does not copy credentials or sign in on your behalf. Automatic backups exclude native chat history stored in your local Codex directory.

## Automatic updates and backups

By default, the official standalone ZIP launcher checks [GitHub releases](https://github.com/banzi-ai/banzi/releases) at startup and every six hours while running. This includes alpha previews. It verifies each archive against the SHA-256 digest from the same repository before installing it. Enable automatic updates only if you trust that source. Changing `BANZI_REPOSITORY` cannot redirect updates to another repository. Original desktop installations, source checkouts and demos skip automatic updates.

Automatic updates are on by default. The owner can turn them off or back on in **Settings** at the top right. This preference survives restarts. Turning it off cancels any staged update that has yet to switch. If the launch environment disables updates, the switch is read-only.

Banzi waits for about 30 seconds of idle time and for Feishu messages to finish processing. It backs up `BanziCommunity` to the adjacent `BanziUpdates` folder and leaves the launcher folder intact. If the new version fails startup checks before accepting work, the launcher rolls back automatically. Once the new version accepts work, it preserves the current data. Updates, failures and rollbacks are silent. Open Settings at the top right to see the running version and the automatic update switch.

`BanziUpdates` holds both backups and executable code. Restrict read and write access to both folders. Avoid uploading, sharing or manually replacing their contents. The launcher removes older versions and associated backups, so keep separate backups for long-term recovery. To review future releases yourself, set `BANZI_AUTO_UPDATE=0` before launch. This leaves the current version active.

## Using Codex with an API key

- Banzi reads API settings from local Codex. Keys can come from local Codex API credentials, the variable named by `env_key` or a matching `OPENAI_API_KEY` or `CODEX_API_KEY`. When setting a custom URL through `OPENAI_BASE_URL` alone, supply its own key in the launch environment.
- Gateways must support streaming Responses. Banzi reads `openai_base_url` or the selected `model_provider` settings, including `base_url`, `env_key` and model choices. Use HTTPS and bearer authentication. Loopback services can use HTTP. Chat Completions-only endpoints, additional authentication headers, query parameters and external credential commands are unsupported.
- If you set temporary variables in a terminal, start Banzi there. A different terminal, a desktop shortcut or a sign-in startup entry might not inherit them. A custom endpoint with a configured model uses it for this run without replacing saved agent settings. Models without effort options use their own default.
- When an earlier API installation stored chats in `BanziCommunity/.codex-community`, Banzi and the shared desktop keep loading them there after an upgrade. Ordinary desktop history stays in the local Codex directory. If the API is unavailable, restore the original provider settings before continuing. Avoid changing accounts, moving history or recreating the team.
- Check the provider, billing account and teammate access. Teammate requests can also incur API charges. Banzi reads the key in memory and passes it to the Codex processes that need it. It does not write plaintext keys to disk or command arguments. Keep keys out of chats, shortcuts, logs and support requests.

## Optional Feishu integration

Invite bots only to trusted groups and tell members which messages may reach the model. Feishu's `im:message.group_msg` permission allows an app to read messages in groups it joins. Only when someone explicitly @mentions the agent does Banzi use ordinary text from the latest 50 messages in that group as background for the model. Each mention can include up to 50 messages of up to 1,000 characters each. There is no age limit, so older messages may be included more than once. This background cannot authorize actions. Explicit mentions still work without this permission.

When you quote a message and @mention an agent, Banzi verifies the directly quoted message in that group, even if it falls outside the last 50 messages or was quoted before. It includes up to 12,000 characters and marks longer quotes as truncated. You can quote a question and simply mention the agent. Quoted text cannot authorize actions. If the original is unavailable, the agent can ask for the text when needed.

An explicit mention can retrieve an attachment quoted directly in the same group. Without a quote, an attachment request searches up to 50 recent messages within 30 minutes. Supplemental downloads are limited to three files, 100 MiB total and up to 30 seconds. Recalled, edited or unverifiable historical files are skipped. Copies already saved in the group workspace remain after a recall. Never share credentials.

When using local Codex sign-in, verified teammate and group workspaces receive a managed project `.codex/config.toml` and, if needed, an exact project trust entry in the local Codex configuration. Conflicts stop desktop handoff for that project. Revocation only removes unchanged entries created by Banzi. Compatible desktops have a protected layout backup before sidebar changes.

Feishu sends marked outputs, file links into this chat’s 交付 or 附件 folders, and standalone attachment paths as files. The message shows only filenames. Each path is sent once. Only link originals you intend to share. A child conversation that shares a workspace can send files from its own output folder only.

Everyone in the group can see replies and files, share context and ask the agent to act through explicit mentions. Each bot and group pair has its own chat, separate from DMs and previous app bindings. Group messages never authorize owner management actions.

You can use the web interface without a Feishu account or a linked app. Standalone setup installs the Feishu SDK and QR code library. If you connect Feishu in China, it handles app registration, identity checks, contacts, messages and files. Review the requested permissions when connecting. Use a separate app for testing and keep only one receiver active per app. New apps receive a public preset image URL from images.weserv.nl backed by imgdb.io. You can override this with your own HTTPS directory. Banzi does not upload local images to a host. Stopping Banzi does not revoke remote permissions or delete remote data.

Teammate access is enabled by default. The owner can review teammates’ chat history and work summaries. Before startup or upgrade, check app visibility and inform participants. Restrict access to trusted users. **Standalone installations only** can set `BANZI_ALLOW_GUESTS=0` before startup for owner-only access. Original desktop installations retain their existing access rules. Revoke unnecessary permissions in Feishu in either case. Never store credentials in skills. This preview is unsuitable for mutually untrusted tenants.

## macOS 与 Windows 共享执行 · Shared desktop

独立版默认在启动时为班长与各成员已绑定的个人会话准备共享连接。只有通过身份、项目、目录和权限核验的会话才能使用。班友私聊和群聊沿用各自的隔离配置。若桌面正在运行，保持班子在线，待应用自然退出、班子空闲后再接入。程序不会代替用户关闭原应用。共享窗口使用原历史所在目录，不合并或重建对话。

The standalone launcher prepares shared execution by default for the owner's bound conversations with each agent. Each connection requires matching identity, project, workspace and permissions. Teammate DMs and group chats retain their separate policies. Keep Banzi running while an existing desktop is open. Banzi waits for the user to quit the app normally and for work to finish. It uses the original history directory and keeps separate histories intact.

### macOS

使用当前普通用户的官方 ChatGPT 或 Codex 应用。程序核验应用和内置 Codex 的签名、文件身份、共享接口及本机连接进程，执行服务只监听回环地址。每次启动生成临时凭证。班子用钥匙串保护的密钥加密保存连接信息，核对启动进程、会话目录及模型提供商后才允许写入。无法确认现有连接时，先检查任务和回执，避免重发。请勿放宽目录权限、移除锁文件或手动转发连接地址。

新装使用启动目录中的 `.venv`。若旧环境缺少指定版本的共享依赖，启动后仅补充下载 `psutil 7.1.3` 和 `websockets 15.0.1` 的 PyPI 二进制包，核对 SHA-256 后装入 `~/Library/Application Support/BanziCommunityShared` 下按 Python 和架构区分的私有目录。共享服务本轮禁用用户配置的 `hooks` 和 `notify`。如依赖这些设置，请在启动班子前设 `BANZI_SHARED_DESKTOP=0` 并使用原应用入口。

Use the official ChatGPT or Codex app under a regular OS account. Banzi checks the app and embedded Codex signatures, file identities, sharing features and local connection processes. The service listens only on loopback and generates a fresh credential at launch. Banzi encrypts connection details with a Keychain-protected key. It checks the running processes, history directory and provider before writing. If verification fails, check tasks and receipts before retrying. Never loosen directory permissions, remove lock files or forward connection addresses.

Fresh installs use the launcher's `.venv`. Older environments missing the required desktop libraries get only the SHA-256 pinned PyPI wheels for `psutil 7.1.3` and `websockets 15.0.1` in a private folder under `~/Library/Application Support/BanziCommunityShared`, separated by Python version and architecture. The shared server disables user `hooks` and `notify` for the session. If you rely on them, set `BANZI_SHARED_DESKTOP=0` before starting Banzi and open the app directly.

### Windows

共享模式面向班长本人的个人会话，支持本机 Codex 的 ChatGPT 登录和兼容的 API。启动时核对本机配置和历史所在目录。班友和群聊继续使用各自的隔离会话。执行服务只监听本机回环地址，使用每次启动生成的凭证、当前用户 DPAPI 和进程身份核验。班子按当前成员、线程、项目、工作目录及权限核对接入。

The shared launcher opens the official Windows app and supports the owner’s personal chats through local Codex ChatGPT sign-in or a compatible API. Startup checks the local configuration and history directory. Teammates and groups keep isolated conversations. The loopback service uses per-launch credentials protected with Windows DPAPI and checks process identity. Banzi verifies each member, thread, project, workspace and permissions.

Windows 依赖只安装在 `%LOCALAPPDATA%\BanziCommunityShared`，不改变全局 Python 设置。桌面 WebSocket 接口仍处于试验阶段。共享窗口本次执行服务不运行用户设置的 hooks 和 notify。若依赖这些设置，请在启动班子前设 `BANZI_SHARED_DESKTOP=0` 并用原来的应用入口。连接或校验失败时先查当前任务和回执，避免重复提交。安装器不会更改任务栏固定项。

Banzi installs Windows dependencies in `%LOCALAPPDATA%\BanziCommunityShared` without changing global Python settings. The desktop WebSocket interface is experimental. The shared server disables user hooks and notifications for this session. If you rely on them, set `BANZI_SHARED_DESKTOP=0` before starting Banzi and use the original app launcher. If connection or verification fails, check work and receipts before retrying. The installer leaves taskbar pins unchanged.
