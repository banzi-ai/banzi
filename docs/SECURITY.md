# 安全与隐私 · Security and privacy

## 适用范围

班子 Banzi 供可信的本机操作者试用。服务仅绑定回环地址。请勿通过公网隧道、反向代理或端口转发共享本机管理页面。每次核对桌面提示中的端口和数字，拒绝未经本人发起的登录。在共享设备上使用独立的系统用户和浏览器配置。

两种安装共用源码和通用工具。独立安装使用专属数据目录，工作文件与原有项目分开。原桌面安装继续使用原入口、工作区和已登记的本机工具。两种安装升级时都保留原登录和会话，不自动迁移。发布包包含工具加载、权限校验和空间恢复代码。各自的工作数据、凭据、私有技能、接口程序和登记文件只留在本机。**不要把真实工作区、数据库、安装标记或扩展复制进解压目录。** 数据库中的绝对路径可能仍指向正在使用的文件。独立测试应使用合成数据。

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

首次 `setup` 在默认服务配置下优先沿用本机 Codex 已登录的 ChatGPT 账号，也能识别兼容的 API。两者都不可用时，按 Codex 提示单独登录即可，无需指定 Ego 浏览器。网页六位数字只用于确认本机浏览器访问班子。若想从一开始就单独登录，可在首次安装时加 `--auth login`，指定使用 API 则加 `--auth api`。

沿用本机登录时，班子不复制登录凭据。牛马共用本机 Codex 配置和账号额度，新会话可能出现在 Codex 中。**班子固定使用原 `CODEX_HOME` 目录，账号随该目录当前的登录而变。** 请勿随意更换目录或切换账号。若已退出，请在原来的本机 Codex 中恢复登录，再重启班子。班子备份不含本机 Codex 目录里的原生会话历史。

## 自动更新与备份

官方独立 ZIP 版的启动器默认在启动后及运行期间每 6 小时访问 [GitHub 发布页](https://github.com/banzi-ai/banzi/releases)，包括 alpha 预览版。它从同一仓库获取安装包和 SHA-256 摘要，校验通过后才会安装。请确认信任该发布来源。变更 `BANZI_REPOSITORY` 不会把更新来源改成其他仓库。原桌面安装、源码和演示环境不参与自动更新。

默认开启自动更新。班长可在网页右上角「班长 · 设置」里关闭或重新开启「自动更新」。开关保存在本机，重启后仍然有效。关闭后，已经下载但尚未切换的更新也不会安装。启动环境中禁用自动更新时，网页开关为只读。

班子会等待连续空闲约 30 秒且飞书收发完成，再把 `BanziCommunity` 备份到同级的 `BanziUpdates`。启动器目录保留原样。新版接单前若未通过启动检查，启动器会自动回退。新版开始接单后，不再用旧备份覆盖数据。自动更新成功、失败和回退时都不主动通知。班长可随时打开右上角的「设置」查看当前运行版本和自动更新开关。

`BanziUpdates` 中既有备份也有会被执行的新版程序。请限制这两个目录的读写权限，避免上传、共享或手工替换其中的文件。启动器会清理旧版本及关联备份，需长期保存的资料请另行备份。若想自行审核后再升级，启动前设 `BANZI_AUTO_UPDATE=0`，保留已生效版本并关闭后续自动更新。

## Codex API

- 从运行 Codex 的同一终端启动。班子可以识别当前用户 `CODEX_HOME`（默认 `~/.codex`）内的 API 配置和密钥，或读取启动环境的 `OPENAI_API_KEY`。
- 自定义接口须支持 Responses 和流式回复。可沿用 openai_base_url 或当前 model_provider 的 base_url、env_key 及 model。网关使用 HTTPS，本机回环可用 HTTP。密钥通过 env_key 指定时，启动进程需要能读取这个变量。仅支持 Chat Completions、额外认证头或外部认证命令的配置无法直接沿用。
- 已使用专用目录 `.codex-community` 的安装，可在本次启动命令末尾加 `--auth api` 或 `--auth login`。已固定使用本机 Codex 目录的安装请继续用原启动方式。自定义网关已指定模型时，本次运行的成员使用该模型，原成员设置保留。缺少推理强度的模型使用默认设置。
- 请核对提供商、计费账号和班友访问范围。班友任务也会通过所选接口，可能产生费用。启动器在内存中读取 API Key，通过 Codex 子进程环境传递，不写入班子凭据文件或启动参数。不要将密钥发到聊天、日志或工单。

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

Banzi uses the same code and shared tools for both installation types. Standalone setup keeps work files in a dedicated data folder, separate from existing projects. Original desktop installations use their existing launcher, workspace and previously registered tools. Upgrades preserve sign-ins and chats for both installation types without automatic migration. Releases include provider loading, access checks and space recovery. Private data, credentials, custom Skills, provider programs and registrations stay local. **Never copy a live workspace, database, installation marker or extension into an extracted release.** Stored paths can still point to the original files. Use synthetic data for testing.

Windows protects SQLite values with per-user DPAPI. On macOS the encryption key lives in Keychain and keychain.id identifies it. Attachments, outputs, work logs and the separate Codex sign-in and thread files are outside that protection. Treat the entire data folder and backups as sensitive.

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

With the default provider, the first `setup` prefers your existing ChatGPT sign-in in local Codex. It also recognizes compatible API configurations. If neither is available, follow the Codex prompt to sign in separately. This step does not require Ego. The six digits on the web page only confirm local browser access to Banzi. On first setup, you can choose `--auth login` for a separate sign-in or `--auth api` for API access.

When using your local sign-in, Banzi shares Codex settings and account quota without copying credentials. New chats may appear in Codex. **Banzi keeps using the original `CODEX_HOME` directory and follows the account signed in there.** Avoid changing that directory or switching accounts. If signed out, sign back in through the original local Codex installation and restart Banzi. Banzi backups exclude native chat history in the local Codex directory.

## Automatic updates and backups

By default, the official standalone ZIP launcher checks [GitHub releases](https://github.com/banzi-ai/banzi/releases) at startup and every six hours while running. This includes alpha previews. It verifies each archive against the SHA-256 digest from the same repository before installing it. Enable automatic updates only if you trust that source. Changing `BANZI_REPOSITORY` cannot redirect updates to another repository. Original desktop installations, source checkouts and demos skip automatic updates.

Automatic updates are on by default. The owner can turn them off or back on in **Settings** at the top right. This preference survives restarts. Turning it off cancels any staged update that has yet to switch. If the launch environment disables updates, the switch is read-only.

Banzi waits for about 30 seconds of idle time and for Feishu messages to finish processing. It backs up `BanziCommunity` to the adjacent `BanziUpdates` folder and leaves the launcher folder intact. If the new version fails startup checks before accepting work, the launcher rolls back automatically. Once the new version accepts work, it preserves the current data. Updates, failures and rollbacks are silent. Open Settings at the top right to see the running version and the automatic update switch.

`BanziUpdates` holds both backups and executable code. Restrict read and write access to both folders. Avoid uploading, sharing or manually replacing their contents. The launcher removes older versions and associated backups, so keep separate backups for long-term recovery. To review future releases yourself, set `BANZI_AUTO_UPDATE=0` before launch. This leaves the current version active.

## Using Codex with an API key

- Start Banzi from the same terminal as Codex. Banzi can read API settings and keys from the current user's `CODEX_HOME` (default `~/.codex`) or use `OPENAI_API_KEY` from the launch environment.
- Gateways must support streaming Responses. Banzi reads openai_base_url or the selected model_provider's base_url, env_key and model. Use HTTPS or a loopback HTTP URL. The variable named by env_key must be present at launch. Chat Completions-only endpoints, extra authentication headers and external credential commands are unsupported.
- Installations using the dedicated `.codex-community` directory can select `--auth api` or `--auth login` for the current launch. If your installation uses the original local Codex directory, keep using the original launch settings. A custom endpoint with a configured model uses it for this run without replacing saved agent settings. Models without effort options use their own default.
- Check the provider, billing account and teammate access before sharing. Teammate requests also use the selected endpoint and can incur charges. The launcher reads the key in memory and passes it in the Codex process environment. It keeps the key out of Banzi credential files and command arguments. Keep keys out of chats, logs and support requests.

## Optional Feishu integration

Invite bots only to trusted groups and tell members which messages may reach the model. Feishu's `im:message.group_msg` permission allows an app to read messages in groups it joins. Only when someone explicitly @mentions the agent does Banzi use ordinary text from the latest 50 messages in that group as background for the model. Each mention can include up to 50 messages of up to 1,000 characters each. There is no age limit, so older messages may be included more than once. This background cannot authorize actions. Explicit mentions still work without this permission.

When you quote a message and @mention an agent, Banzi verifies the directly quoted message in that group, even if it falls outside the last 50 messages or was quoted before. It includes up to 12,000 characters and marks longer quotes as truncated. You can quote a question and simply mention the agent. Quoted text cannot authorize actions. If the original is unavailable, the agent can ask for the text when needed.

An explicit mention can retrieve an attachment quoted directly in the same group. Without a quote, an attachment request searches up to 50 recent messages within 30 minutes. Supplemental downloads are limited to three files, 100 MiB total and up to 30 seconds. Recalled, edited or unverifiable historical files are skipped. Copies already saved in the group workspace remain after a recall. Never share credentials.

When using local Codex sign-in, verified teammate and group workspaces receive a managed project `.codex/config.toml` and, if needed, an exact project trust entry in the local Codex configuration. Conflicts stop desktop handoff for that project. Revocation only removes unchanged entries created by Banzi. Compatible desktops have a protected layout backup before sidebar changes.

Feishu sends marked outputs, file links into this chat’s 交付 or 附件 folders, and standalone attachment paths as files. The message shows only filenames. Each path is sent once. Only link originals you intend to share. A child conversation that shares a workspace can send files from its own output folder only.

Everyone in the group can see replies and files, share context and ask the agent to act through explicit mentions. Each bot and group pair has its own chat, separate from DMs and previous app bindings. Group messages never authorize owner management actions.

You can use the web interface without a Feishu account or a linked app. Standalone setup installs the Feishu SDK and QR code library. If you connect Feishu in China, it handles app registration, identity checks, contacts, messages and files. Review the requested permissions when connecting. Use a separate app for testing and keep only one receiver active per app. New apps receive a public preset image URL from images.weserv.nl backed by imgdb.io. You can override this with your own HTTPS directory. Banzi does not upload local images to a host. Stopping Banzi does not revoke remote permissions or delete remote data.

Teammate access is enabled by default. The owner can review teammates’ chat history and work summaries. Before startup or upgrade, check app visibility and inform participants. Restrict access to trusted users. **Standalone installations only** can set `BANZI_ALLOW_GUESTS=0` before startup for owner-only access. Original desktop installations retain their existing access rules. Revoke unnecessary permissions in Feishu in either case. Never store credentials in skills. This preview is unsuitable for mutually untrusted tenants.
