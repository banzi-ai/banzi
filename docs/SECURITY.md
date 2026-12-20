# 安全与隐私 · Security and privacy

## 适用范围

班子 Banzi **0.2.0-alpha.20** 供可信的本机操作者试用。服务仅绑定回环地址。请勿通过公网隧道、反向代理或端口转发共享本机管理页面。每次核对桌面提示中的端口和数字，拒绝未经本人发起的登录。在共享设备上使用独立的系统用户和浏览器配置。

两种安装共用源码。全新独立安装使用专属数据目录、登录和 Codex 环境。原桌面安装使用原入口、原工作区和本机已有的扩展。发布包不含原桌面团队的任何数据、账号凭据、私有技能或业务扩展。**不要把真实工作区、数据库、安装标记或扩展复制进解压目录。** 数据库中的绝对路径可能仍指向正在使用的文件。独立测试应使用合成数据。

SQLite 的键值记录使用当前系统用户的密钥保护。Windows 用 DPAPI。macOS 通过钥匙串保存随机密钥，数据目录内的 keychain.id 用于定位密钥。附件、交付文件、工作记录、Codex 登录与会话资料另存本地，不属于 SQLite 值的加密范围。请按敏感数据管理整个目录及备份。勿把运行目录、令牌、登录二维码、用户标识、截图或真实消息提交到公开仓库。

真实模式下，发给模型的任务和相关文件可能交给模型服务。Ego 会在同一浏览器安装中创建单独命名的工作空间。请自行确认其中登录的账号。

## 可选的飞书接入

网页使用无需飞书账号或绑定。独立安装会安装飞书 SDK 和二维码组件。若启用中国版飞书，飞书会处理扫码、账号与应用标识、消息、联系人显示名和文件。发起应用绑定时请检查注册页上的权限。测试接入时请使用独立的测试应用。同一应用只运行一个接收实例。新建应用时班子会传入所选内置头像的公开图片链接，默认由 images.weserv.nl 转发 imgdb.io 的图片。可改用自有 HTTPS 目录。班子不会把本地图片上传到图床。关闭本地服务不能撤销飞书授权或删除云端数据。

班友单聊默认开启，所有者可查看会话记录及摘要。首次启动和升级前请确认应用可见范围，只向可信班友开放，并告知记录的使用范围。**仅在独立安装中**，可在启动前设置 `BANZI_ALLOW_GUESTS=0` 限制为本人使用。原桌面安装沿用原有访问规则。两种模式都应在飞书撤销不再需要的访问。隔离检查失败时班友对话无法启动。共享的技能目录和指定的浏览器网页区域对该成员的班友可见。请勿将凭据写进技能。此版本不适用于互不信任的租户。

## Reporting

Use the repository's private **Report a vulnerability** feature if the maintainer has enabled it. Otherwise request a private contact through a public issue without including technical details, private data or credentials. 请通过仓库私密漏洞报告功能联系维护者。若还未开启，只请求私下联系，不在普通 Issue 中公开漏洞细节。

## Trust boundaries

Run locally under a trusted OS account. Never expose the administrative UI over a tunnel or a shared reverse proxy. Accept only login prompts you initiated and check the port and digits. Use a separate OS account and browser profile on shared machines.

Banzi **0.2.0-alpha.20** uses the same code for both installation types. Standalone setup has dedicated data, login and Codex storage. Original desktop installations use their existing launcher, workspace and locally installed extensions. Releases exclude private data, credentials, custom skills and business extensions. **Never copy a live workspace, database, installation marker or extension into an extracted release.** Stored paths can still point to the original files. Use synthetic data for testing.

Windows protects SQLite values with per-user DPAPI. On macOS the encryption key lives in Keychain and keychain.id identifies it. Attachments, outputs, work logs and the separate Codex sign-in and thread files are outside that protection. Treat the entire data folder and backups as sensitive.

In live mode, model providers may process task content and files. Ego creates separate named spaces inside the local browser installation. Verify each signed-in account.

## Optional Feishu integration

You can use the web interface without a Feishu account or a linked app. Standalone setup installs the Feishu SDK and QR code library. If you connect Feishu in China, it handles app registration, identity checks, contacts, messages and files. Review the requested permissions when connecting. Use a separate app for testing and keep only one receiver active per app. New apps receive a public preset image URL from images.weserv.nl backed by imgdb.io. You can override this with your own HTTPS directory. Banzi does not upload local images to a host. Stopping Banzi does not revoke remote permissions or delete remote data.

Teammate access is enabled by default. The owner can review teammates’ chat history and work summaries. Before startup or upgrade, check app visibility and inform participants. Restrict access to trusted users. **Standalone installations only** can set `BANZI_ALLOW_GUESTS=0` before startup for owner-only access. Original desktop installations retain their existing access rules. Revoke unnecessary permissions in Feishu in either case. Teammates require a verified sandbox. Assigned skill folders and shared browser sections are visible to those using the member. Never store credentials there. This preview is unsuitable for mutually untrusted tenants.
