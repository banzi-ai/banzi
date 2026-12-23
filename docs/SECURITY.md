# 安全与隐私 · Security and privacy

## 适用范围

班子 Banzi **0.2.0-alpha.33** 供可信的本机操作者试用。服务仅绑定回环地址。请勿通过公网隧道、反向代理或端口转发共享本机管理页面。每次核对桌面提示中的端口和数字，拒绝未经本人发起的登录。在共享设备上使用独立的系统用户和浏览器配置。

两种安装共用源码。全新独立安装使用专属数据目录和 Codex 环境。原桌面安装使用原入口、原工作区和本机已有的扩展。发布包不含原桌面团队的任何数据、账号凭据、私有技能或业务扩展。**不要把真实工作区、数据库、安装标记或扩展复制进解压目录。** 数据库中的绝对路径可能仍指向正在使用的文件。独立测试应使用合成数据。

SQLite 的键值记录使用当前系统用户的密钥保护。Windows 用 DPAPI。macOS 通过钥匙串保存随机密钥，数据目录内的 keychain.id 用于定位密钥。附件、交付文件、工作记录、Codex 登录与会话资料另存本地，不属于 SQLite 值的加密范围。请按敏感数据管理整个目录及备份。勿把运行目录、令牌、登录二维码、用户标识、截图或真实消息提交到公开仓库。

真实模式下，发给模型的任务和相关文件可能交给模型服务。Ego 会在同一浏览器安装中创建单独命名的工作空间。请自行确认其中登录的账号。

班子运行时，协作请求和答复以明文 JSON 文件保存在发起会话的 `.banzi-help` 目录。班子会处理该目录中符合格式的请求。请把写入权限留给本会话，不向其中解压附件或同步外部文件。协作只转交必要的文字，沿用原发起人的身份。接收成员忙时单独排队，结果由原成员核实后回复。

## 自动更新与备份

官方独立 ZIP 版的启动器默认在启动后及运行期间每 6 小时访问 [GitHub 发布页](https://github.com/banzi-ai/banzi/releases)，包括 alpha 预览版。它从同一仓库获取安装包和 SHA-256 摘要，校验通过后才会安装。请确认信任该发布来源。变更 `BANZI_REPOSITORY` 不会把更新来源改成其他仓库。原桌面安装、源码和演示环境不参与自动更新。

默认开启自动更新。班长可在网页右上角「班长 · 设置」里关闭或重新开启「自动更新」。开关保存在本机，重启后仍然有效。关闭后，已经下载但尚未切换的更新也不会安装。启动环境中禁用自动更新时，网页开关为只读。

班子会等待连续空闲约 30 秒且飞书收发完成，再把 `BanziCommunity` 备份到同级的 `BanziUpdates`。启动器目录保留原样。新版接单前若未通过启动检查，启动器会自动回退。新版开始接单后，不再用旧备份覆盖数据。自动更新成功、失败和回退时都不主动通知。班长可随时打开右上角的「设置」查看当前运行版本和自动更新开关。

`BanziUpdates` 中既有备份也有会被执行的新版程序。请限制这两个目录的读写权限，避免上传、共享或手工替换其中的文件。启动器会清理旧版本及关联备份，需长期保存的资料请另行备份。若想自行审核后再升级，启动前设 `BANZI_AUTO_UPDATE=0`，保留已生效版本并关闭后续自动更新。

## Codex API

- 从运行 Codex 的同一终端启动。默认先保留班子已有的专用登录。首次使用读取当前用户 CODEX_HOME（默认 ~/.codex）内的配置和 API Key，或读取启动环境的 OPENAI_API_KEY。已有 ChatGPT 登录令牌不会复制给班子。订阅用户按提示在独立环境登录。
- 自定义接口须支持 Responses 和流式回复。可沿用 openai_base_url 或当前 model_provider 的 base_url、env_key 及 model。网关使用 HTTPS，本机回环可用 HTTP。密钥通过 env_key 指定时，启动进程需要能读取这个变量。仅支持 Chat Completions、额外认证头或外部认证命令的配置无法直接沿用。
- 已有专用登录但本次需要使用 API，可在启动命令末尾加 `--auth api`。改用独立登录则加 `--auth login`。切换只对本次运行生效。自定义网关已指定模型时，本次运行的成员使用该模型，原成员设置保留。缺少推理强度的模型使用默认设置。
- 请核对提供商、计费账号和班友访问范围。班友任务也会通过所选接口，可能产生费用。启动器在内存中读取 API Key，通过 Codex 子进程环境传递，不写入班子凭据文件或启动参数。不要将密钥发到聊天、日志或工单。

## 可选的飞书接入

网页使用无需飞书账号或绑定。独立安装会安装飞书 SDK 和二维码组件。若启用中国版飞书，飞书会处理扫码、账号与应用标识、消息、联系人显示名和文件。发起应用绑定时请检查注册页上的权限。测试接入时请使用独立的测试应用。同一应用只运行一个接收实例。新建应用时班子会传入所选内置头像的公开图片链接，默认由 images.weserv.nl 转发 imgdb.io 的图片。可改用自有 HTTPS 目录。班子不会把本地图片上传到图床。关闭本地服务不能撤销飞书授权或删除云端数据。

班友单聊默认开启，所有者可查看会话记录及摘要。首次启动和升级前请确认应用可见范围，只向可信班友开放，并告知记录的使用范围。**仅在独立安装中**，可在启动前设置 `BANZI_ALLOW_GUESTS=0` 限制为本人使用。原桌面安装沿用原有访问规则。两种模式都应在飞书撤销不再需要的访问。隔离检查失败时班友对话无法启动。共享的技能目录和指定的浏览器网页区域对该成员的班友可见。请勿将凭据写进技能。此版本不适用于互不信任的租户。

## Reporting

Use the repository's private **Report a vulnerability** feature if the maintainer has enabled it. Otherwise request a private contact through a public issue without including technical details, private data or credentials. 请通过仓库私密漏洞报告功能联系维护者。若还未开启，只请求私下联系，不在普通 Issue 中公开漏洞细节。

## Trust boundaries

Run locally under a trusted OS account. Never expose the administrative UI over a tunnel or a shared reverse proxy. Accept only login prompts you initiated and check the port and digits. Use a separate OS account and browser profile on shared machines.

Banzi **0.2.0-alpha.33** uses the same code for both installation types. Standalone setup has dedicated data and Codex storage. Original desktop installations use their existing launcher, workspace and locally installed extensions. Releases exclude private data, credentials, custom skills and business extensions. **Never copy a live workspace, database, installation marker or extension into an extracted release.** Stored paths can still point to the original files. Use synthetic data for testing.

Windows protects SQLite values with per-user DPAPI. On macOS the encryption key lives in Keychain and keychain.id identifies it. Attachments, outputs, work logs and the separate Codex sign-in and thread files are outside that protection. Treat the entire data folder and backups as sensitive.

In live mode, model providers may process task content and files. Ego creates separate named spaces inside the local browser installation. Verify each signed-in account.

While Banzi runs, it processes requests in the initiating chat's `.banzi-help` directory. Requests and replies are local, plain-text JSON files. Limit write access to that chat. Never extract attachments or sync external files into this directory. Share only necessary text. The helper works under the same requester's identity in a separate turn. The requesting agent checks the result and replies to the user.

## Automatic updates and backups

By default, the official standalone ZIP launcher checks [GitHub releases](https://github.com/banzi-ai/banzi/releases) at startup and every six hours while running. This includes alpha previews. It verifies each archive against the SHA-256 digest from the same repository before installing it. Enable automatic updates only if you trust that source. Changing `BANZI_REPOSITORY` cannot redirect updates to another repository. Original desktop installations, source checkouts and demos skip automatic updates.

Automatic updates are on by default. The owner can turn them off or back on in **Settings** at the top right. This preference survives restarts. Turning it off cancels any staged update that has yet to switch. If the launch environment disables updates, the switch is read-only.

Banzi waits for about 30 seconds of idle time and for Feishu messages to finish processing. It backs up `BanziCommunity` to the adjacent `BanziUpdates` folder and leaves the launcher folder intact. If the new version fails startup checks before accepting work, the launcher rolls back automatically. Once the new version accepts work, it preserves the current data. Updates, failures and rollbacks are silent. Open Settings at the top right to see the running version and the automatic update switch.

`BanziUpdates` holds both backups and executable code. Restrict read and write access to both folders. Avoid uploading, sharing or manually replacing their contents. The launcher removes older versions and associated backups, so keep separate backups for long-term recovery. To review future releases yourself, set `BANZI_AUTO_UPDATE=0` before launch. This leaves the current version active.

## Using Codex with an API key

- Start Banzi from the same terminal as Codex. Existing dedicated sign-ins take priority. First use checks the current user's CODEX_HOME (default ~/.codex) for Codex settings and API key authentication, or uses OPENAI_API_KEY. ChatGPT tokens are never copied. Subscription users sign in separately when prompted.
- Gateways must support streaming Responses. Banzi reads openai_base_url or the selected model_provider's base_url, env_key and model. Use HTTPS or a loopback HTTP URL. The variable named by env_key must be present at launch. Chat Completions-only endpoints, extra authentication headers and external credential commands are unsupported.
- Use --auth api to select API access over an existing dedicated sign-in, or --auth login for a separate login. These flags apply to one launch. A custom endpoint with a configured model uses it for this run without replacing saved agent settings. Models without effort options use their own default.
- Check the provider, billing account and teammate access before sharing. Teammate requests also use the selected endpoint and can incur charges. The launcher reads the key in memory and passes it in the Codex process environment. It keeps the key out of Banzi credential files and command arguments. Keep keys out of chats, logs and support requests.

## Optional Feishu integration

You can use the web interface without a Feishu account or a linked app. Standalone setup installs the Feishu SDK and QR code library. If you connect Feishu in China, it handles app registration, identity checks, contacts, messages and files. Review the requested permissions when connecting. Use a separate app for testing and keep only one receiver active per app. New apps receive a public preset image URL from images.weserv.nl backed by imgdb.io. You can override this with your own HTTPS directory. Banzi does not upload local images to a host. Stopping Banzi does not revoke remote permissions or delete remote data.

Teammate access is enabled by default. The owner can review teammates’ chat history and work summaries. Before startup or upgrade, check app visibility and inform participants. Restrict access to trusted users. **Standalone installations only** can set `BANZI_ALLOW_GUESTS=0` before startup for owner-only access. Original desktop installations retain their existing access rules. Revoke unnecessary permissions in Feishu in either case. Teammates require a verified sandbox. Assigned skill folders and shared browser sections are visible to those using the member. Never store credentials there. This preview is unsuitable for mutually untrusted tenants.
