# 班子安装说明 · Install Banzi with Codex

如果你正在用 Codex，把「帮我安装并打开班子 https://github.com/banzi-ai/banzi」发给它就可以了。下面是 Codex 执行安装时用的步骤。

In Codex, send “Install and open Banzi for me from https://github.com/banzi-ai/banzi”. The steps below are for the agent doing the installation.

## 安装目标 · Target

安装当前用户的独立网页版，启动后打开浏览器。使用提问者的语言。默认无需飞书。只有明确要求试用演示时才启动 demo。

Install the standalone web app for the current user, start it and open it in their browser. Use the user's language. Feishu is optional. Run the offline demo only if the user asks to try it.

| 项目 · Item | 值 · Value |
| --- | --- |
| 发布版 · Release | [v0.2.0-alpha.21](https://github.com/banzi-ai/banzi/releases/tag/v0.2.0-alpha.21) |
| 官方下载 · Official archive | [Banzi-Community-0.2.0-alpha.21.zip](https://github.com/banzi-ai/banzi/releases/download/v0.2.0-alpha.21/Banzi-Community-0.2.0-alpha.21.zip) |
| SHA-256 | `5d1bc68500db8301724fc7dc80dad0452a2096e38782ab9f85632216256f4725` |
| 本机网页 · Local app | `http://127.0.0.1:17831/` |
| Windows 数据 · Data | `%LOCALAPPDATA%\BanziCommunity` |
| macOS 数据 · Data | `~/Library/Application Support/BanziCommunity` |

## 中文

1. **先检查是否装过。** 按下方方法检查本机网页。已有班子在运行就直接打开，保留原来的团队和任务。端口被其他服务占用时不要结束它。若已有数据，先找原来的启动入口。换一个代码目录仍会使用同一份数据。普通安装不覆盖旧目录、不自动升级或迁移。
2. **准备程序。** 新装时下载上表的 ZIP 并核对 SHA-256。校验失败就停止。解压到用户有写入权限的独立空目录，进入包含 `launch.py` 的文件夹。保留这个目录供下次启动。不要把真实工作区、密钥或数据库复制进去。
3. **补齐环境。** 检查 Python 3.12 或 3.13、Node.js 22 或更高版本、npm、支持 app-server 的 Codex 和 `ego-browser`。优先复用已安装的版本。缺项时通过系统包管理器或官方安装包补齐，保留其他项目的环境。缺少 Ego 时使用 [Ego 官方下载页](https://lite.ego.app/download)。需要本人操作时说明当前一步，完成后重新检测并继续。首次安装前 `launch.py check` 可能只缺飞书 SDK 和二维码组件，继续执行 setup 即可自动安装。
4. **按下方命令启动。** 选择对应系统的一条命令，保持服务进程运行。按需让用户在官方窗口登录班子专用的 Codex 环境，亲自完成系统授权、Ego 初始化和本机数字核对。不要代为确认或复制登录凭据。
5. **验收再交付。** 按下方方法检查服务，确认成功后打开本机网页，告诉用户下次如何启动。若只到登录页，说明还需要本人登录。安装过程无需代发消息、创建额外成员或绑定飞书。

## English

1. **Check for an existing installation.** Probe the local app as described below. If Banzi is running, open it and keep existing work intact. Leave unrelated processes alone. If there is existing data, look for the original launcher first. A different code folder still shares the same user data. Keep upgrades and migrations separate from installation.
2. **Get the app.** For a new installation, download the ZIP linked above and verify its SHA-256 before extraction. Stop on a mismatch. Extract into a new, empty folder writable by the user. Work in the folder containing `launch.py` and keep it for future launches. Keep workspaces, databases and credentials out of the code folder.
3. **Prepare dependencies.** Check for Python 3.12 or 3.13, Node.js 22 or newer, npm, Codex with app-server and `ego-browser`. Reuse compatible versions. Install missing tools from the system package manager or official installers without replacing another project's setup. Get Ego from its [official download page](https://lite.ego.app/download). Recheck after any required interaction. If the initial `launch.py check` only reports missing Feishu SDK or QR packages, continue with setup. It installs those dependencies automatically.
4. **Start the service.** Run the appropriate command below and keep the service running. Let the user handle system permissions, Ego onboarding, sign-in to Banzi's dedicated Codex environment and the local number check. Never copy credentials or approve an identity prompt on the user's behalf.
5. **Verify and open.** Check the service as described below, open the local app and tell the user how to launch it again. If sign-in is pending, say so. Installation does not require sending a message, hiring extra agents or connecting Feishu.

## 启动与检查 · Start and verify

使用持续运行的独立进程，在启动目录执行。服务正常时命令会保持运行。英文界面把 `zh` 换成 `en`。

Launch a separate, long-running process in the extracted folder. A healthy server keeps running. For English, replace `zh` with `en`.

默认保留班子已有的专用登录。初次安装从当前用户的 Codex 配置和启动环境识别 API。使用环境变量时请从同一终端启动，不要让用户把密钥发到聊天或贴入命令。使用自定义网关时，需支持 Responses 接口。用户明确选择 API 时追加 `--auth api`，要求单独登录时追加 `--auth login`。网页启动只说明服务可用，第一条对话可验证模型和额度。不要自动发送付费测试消息。

Setup preserves an existing Banzi sign-in. On first use it checks the current Codex configuration and launch environment for API access. Start from the same terminal if keys are supplied by environment variables. Never ask for keys in chat or command arguments. Custom gateways must support Responses. Append `--auth api` or `--auth login` only if the user selects that mode. The local page confirms startup. The first chat tests model access, so avoid automated billable requests.

**Windows** · 如果需要，把 `python` 换成已核实的解释器路径。Use the verified Python executable if needed.

```powershell
python -u -B -X utf8 launch.py setup --lang zh --no-open
```

**macOS** · 使用 Python 3.12 以上的 `python3`。Use Python 3.12+ as `python3`. Apple silicon 实机安装尚待验证。Physical Mac installation is still unverified.

```sh
sh Start-Mac.command --lang zh --no-open
```

**检查 · Check**

向上表的本机地址发送以下请求，无需登录令牌。启动中限时重试并检查进程状态。用户交互完成后继续检查。

Send this request to the local app without a token. Retry for a bounded time while the process starts. After a user interaction, resume checking.

```http
POST /api/check HTTP/1.1
Host: 127.0.0.1:17831
Origin: http://127.0.0.1:17831
Content-Type: application/json
Content-Length: 2

{}
```

新装成功应返回 HTTP 200，`version` 为 `0.2.0-alpha.21`，`demo` 和 `desktop` 均为 `false`。随后打开上表的本机网页。以后可用解压目录的 `Start-Windows.cmd` 或 `sh Start-Mac.command` 启动。

For a new installation expect HTTP 200, `version` equal to `0.2.0-alpha.21`, and both `demo` and `desktop` set to `false`. Then open the local app above. To restart later, use `Start-Windows.cmd` or `sh Start-Mac.command` in the same folder.
