# 班子安装说明 · Install Banzi with Codex

如果你正在用 Codex，把「帮我安装并打开班子 https://github.com/banzi-ai/banzi」发给它就可以了。下面是 Codex 执行安装时用的步骤。

In Codex, send “Install and open Banzi for me from https://github.com/banzi-ai/banzi”. The steps below are for the agent doing the installation.

## 安装目标 · Target

安装当前用户的独立网页版，启动后打开浏览器。使用提问者的语言。默认无需飞书。只有明确要求试用演示时才启动 demo。

Install the standalone web app for the current user, start it and open it in their browser. Use the user's language. Feishu is optional. Run the offline demo only if the user asks to try it.

| 项目 · Item | 值 · Value |
| --- | --- |
| 发布版 · Release | [v0.2.0-alpha.78](https://github.com/banzi-ai/banzi/releases/tag/v0.2.0-alpha.78) |
| 官方下载 · Official archive | [Banzi-Community-0.2.0-alpha.78.zip](https://github.com/banzi-ai/banzi/releases/download/v0.2.0-alpha.78/Banzi-Community-0.2.0-alpha.78.zip) |
| SHA-256 | `3050d6be363188bd81cd4a2b58fa6a1e2ff0e6a2af7a7b079bd268125c1d575b` |
| 本机网页 · Local app | `http://127.0.0.1:17831/` |
| Windows 数据 · Data | `%LOCALAPPDATA%\BanziCommunity` |
| macOS 数据 · Data | `~/Library/Application Support/BanziCommunity` |

## 中文

1. **先检查是否装过。** 按下方方法检查本机网页。只要求安装或打开时，优先打开已运行的班子或使用原启动入口。不要另起重复服务、覆盖旧目录或结束占用端口的其他进程。用户要求升级旧独立版时，按下面的「一次性升级」操作。
2. **准备程序。** 新装时下载上表的 ZIP 并核对 SHA-256。校验失败就停止。解压到用户有写入权限的独立空目录，进入包含 `launch.py` 的文件夹。保留这个目录供下次启动。不要把真实工作区、密钥或数据库复制进去。
3. **补齐环境。** 检查 Python 3.12 或 3.13、Node.js 22 或更高版本、npm、支持 app-server 的 Codex 和 `ego-browser`。优先复用已安装的版本。缺项时通过系统包管理器或官方安装包补齐，保留其他项目的环境。缺少 Ego 时使用 [Ego 官方下载页](https://lite.ego.app/download)。需要本人操作时说明当前一步，完成后重新检测并继续。首次安装前 `launch.py check` 可能只缺飞书 SDK 和二维码组件，继续执行 setup 即可自动安装。
4. **按下方命令启动。** 选择对应系统的一条命令，保持服务进程运行。沿用可用的本机 Codex 登录或 API。只有需要单独登录时，才让用户按 Codex 提示操作，无需指定 Ego 浏览器。系统授权、Ego 初始化和网页六位数字核对由用户本人完成。六位数字只用于确认本机网页访问。不要代为确认或复制登录凭据。
5. **验收再交付。** 按下方方法检查服务，确认成功后打开本机网页，告诉用户下次如何启动。若只到登录页，说明还需要本人登录。安装过程无需代发消息、创建额外成员或绑定飞书。

### 独立版一次性升级

已经安装的用户可以直接对 Codex 说「请按 https://github.com/banzi-ai/banzi/blob/main/INSTALL.md 的一次性升级步骤，把我现有的班子升级到最新版，保留团队、技能和飞书绑定，并核对运行版本。」

从 alpha.68 升级时请用下面的步骤。旧启动器会检查新版已移除的工具文件，无法自动安装本版。更早的独立版如果无法自动更新，也可以按下面的步骤升级。升级后请使用新目录的启动文件，包括原先设置了开机启动的快捷方式。

1. **核对旧版。** 确认是当前系统用户的独立安装，记下运行版本、启动目录、启动方式和数据位置。原桌面安装、源码开发目录和演示环境不走这个流程。已在目标版本或更高版本时沿用现有入口，避免降级。
2. **先准备新目录。** 按上表下载官方 ZIP 并验证 SHA-256，解压到另一个空目录，检查依赖。保留旧启动目录和程序。此时不要启动第二个实例。
3. **等空闲再备份。** 等队列和正在执行的任务完成，确认飞书没有正在处理或等待回传的消息。无法确认时继续等待，切勿强制结束任务。确认空闲后，从原启动入口正常停止旧服务，核实已退出。完整备份 `BanziCommunity` 到程序和数据目录之外的私有位置，检查备份可读后再切换。
4. **按原身份启动。** 在新目录执行下方启动命令。沿用同一系统用户、原数据目录、凭据和 API 环境。不要重建团队或移动数据。每个飞书应用只保留一个接收实例。
5. **检查再交付。** 按下方方法核对版本和模式，确认原团队和聊天记录可见，告知用户新的启动位置和备份位置。启动失败时保留现场，先核对新进程是否已接单。只有确认新版已退出且未写入新业务数据，才可按需用配套备份恢复旧版。已接单或状态不明时，不得用旧备份覆盖现有数据。

### 后续自动更新

保留新解压的官方 ZIP 启动目录，以后继续从这里启动。启动器在启动后及运行期间每 6 小时检查官方 GitHub 发布，包含 alpha 预览版。班子会先核对安装包的 SHA-256，保留原启动目录。

**兼容更新可以边工作边切换。** 正在执行的任务和补充消息留在原对话，后续新任务使用新版。网页刷新后可看到变化。涉及数据库、权限配置、飞书连接程序或底层依赖的更新，仍会等任务和消息处理完毕、连续空闲约 30 秒后备份再切换。首次从旧版升级也需要等空闲。

默认开启自动更新。班长可在网页右上角「班长 · 设置」里关闭或重新开启「自动更新」。开关保存在本机，重启后仍然有效。关闭后，已经下载但尚未切换的更新也不会安装。启动环境中禁用自动更新时，网页开关为只读。

新版未通过启动检查时自动回退。新版已经接单后，不再用旧备份覆盖新数据。自动更新成功、失败和回退时都不主动通知。班长可随时打开右上角的「设置」查看当前运行版本和自动更新开关。启动前设置环境变量 `BANZI_AUTO_UPDATE=0` 可关闭后续自动更新，保留已生效的版本。

## English

1. **Check for an existing installation.** Probe the local app as described below. For an install or open request, open a running instance or reuse the existing launcher. Avoid duplicate services and keep existing folders intact. Leave unrelated processes alone. For an explicit upgrade request, follow the one-time upgrade steps below.
2. **Get the app.** For a new installation, download the ZIP linked above and verify its SHA-256 before extraction. Stop on a mismatch. Extract into a new, empty folder writable by the user. Work in the folder containing `launch.py` and keep it for future launches. Keep workspaces, databases and credentials out of the code folder.
3. **Prepare dependencies.** Check for Python 3.12 or 3.13, Node.js 22 or newer, npm, Codex with app-server and `ego-browser`. Reuse compatible versions. Install missing tools from the system package manager or official installers without replacing another project's setup. Get Ego from its [official download page](https://lite.ego.app/download). Recheck after any required interaction. If the initial `launch.py check` only reports missing Feishu SDK or QR packages, continue with setup. It installs those dependencies automatically.
4. **Start the service.** Run the appropriate command below and keep the service running. Reuse local Codex sign-in or API access when available. Ask the user to follow Codex prompts only if a separate sign-in is needed. Codex sign-in does not require Ego. Let the user handle system permissions, Ego onboarding and the six-digit check, which only confirms access to the local web app. Never copy credentials or approve an identity prompt on the user's behalf.
5. **Verify and open.** Check the service as described below, open the local app and tell the user how to launch it again. If sign-in is pending, say so. Installation does not require sending a message, hiring extra agents or connecting Feishu.

### One-time upgrade for standalone installations

Ask Codex to “Follow the one-time upgrade steps in https://github.com/banzi-ai/banzi/blob/main/INSTALL.md to update my existing Banzi installation. Keep my team, skills and Feishu connections, then verify the running version.”

Use the steps below when upgrading from alpha.68. Its launcher requires tools removed from this release, so it cannot install this version automatically. These steps also work for earlier standalone versions that cannot update automatically. Use the new launcher going forward, including for any existing startup shortcuts.

1. **Identify the old installation.** Confirm it belongs to the current OS user. Record the version, launcher location, startup method and data folder. This procedure excludes original desktop installations, source checkouts and demos. If the installed version matches or exceeds the target, keep using it.
2. **Stage the new version.** Download the official ZIP above and verify its SHA-256. Extract it into another empty folder and check dependencies. Keep the old launcher and files. Do not start a second instance.
3. **Wait for idle time and back up.** Wait for queued and active tasks, incoming Feishu messages and outbound replies to finish. If unsure, keep waiting. Never force-quit active work. Stop the old service normally through its launcher and verify that it has exited. Back up the entire `BanziCommunity` folder to a private location outside both the application and data folders. Check that the backup is readable.
4. **Start under the same account.** Run the appropriate command below from the new folder. Keep the original data location, OS account, credentials and API environment. Leave the team and workspace in place. Keep only one active receiver per Feishu app.
5. **Verify the result.** Check the version and mode as described below and confirm the original team and chats remain visible. Tell the user where to find the new launcher and backup. If startup fails, preserve the current data. Restore the matching old backup only if needed and only after confirming that the new process has exited and accepted no work or new data. If work has started or the state is uncertain, do not overwrite current data.

### Future automatic updates

Keep launching Banzi from the new official ZIP folder. The launcher checks official GitHub releases at startup and every six hours while running, including alpha previews. Banzi verifies the archive’s SHA-256 and keeps the launcher folder intact.

**Compatible updates can take effect while work continues.** Running tasks and corrections stay in the original conversation. New tasks use the new version. Refresh the web page to see changes. The first upgrade from older builds and changes to storage, permissions, the Feishu client or runtime dependencies still wait for pending work and messages to finish, followed by about 30 seconds of idle time and a backup.

Automatic updates are on by default. The owner can turn them off or back on in **Settings** at the top right. This preference survives restarts. Turning it off cancels any staged update that has yet to switch. If the launch environment disables updates, the switch is read-only.

If the new version fails startup checks, Banzi rolls back automatically. Once it accepts work, Banzi preserves the current data. Updates, failures and rollbacks are silent. Open Settings at the top right to see the running version and the automatic update switch. Set `BANZI_AUTO_UPDATE=0` in the launch environment to disable future automatic updates and keep the active version.

## 启动与检查 · Start and verify

使用持续运行的独立进程，在启动目录执行。服务正常时命令会保持运行。英文界面把 `zh` 换成 `en`。

Launch a separate, long-running process in the extracted folder. A healthy server keeps running. For English, replace `zh` with `en`.

- **全新安装。** 首次 `setup` 优先沿用本机 Codex 的 ChatGPT 登录，也会识别兼容的 API 配置。用户明确要单独登录时追加 `--auth login`，指定使用 API 时追加 `--auth api`。已有独立安装和原桌面安装保留原登录和会话，不自动迁移。
- **沿用本机登录。** 班子固定使用原 `CODEX_HOME` 目录，跟随其中当前登录的账号，共用配置和额度。请勿擅自更换目录或账号。若已退出，请用户在原来的本机 Codex 中恢复登录，再启动班子。班子单独保存工作文件，新会话可能出现在 Codex 里。本机 Codex 目录里的原生会话历史不在班子备份中。
- **使用 API。** 从配置了密钥的同一终端启动，不要让用户把密钥发到聊天或贴入命令。自定义网关需支持 Responses 接口。网页启动只说明服务可用，第一条对话可验证模型和额度。不要自动发送付费测试消息。

- **New installation.** The first `setup` prefers an existing ChatGPT sign-in in local Codex and also recognizes compatible API settings. Append `--auth login` for a separate sign-in or `--auth api` for API access only when the user chooses that mode. Existing standalone and desktop installations keep their sign-ins and chats without automatic migration.
- **Local sign-in.** Banzi stays with the original `CODEX_HOME` directory and uses its current account, settings and quota. Do not change directories or accounts on the user's behalf. If signed out, have the user sign back in through the original local Codex installation and restart Banzi. Work files stay separate. New chats can appear in Codex. Banzi backups exclude native history in the local Codex directory.
- **API access.** Start from the same terminal if keys are supplied by environment variables. Never ask for keys in chat or command arguments. Custom gateways must support Responses. The local page confirms startup. The first chat tests model access, so avoid automated billable requests.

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

本次新装或一次性升级应返回 HTTP 200，`version` 为 `0.2.0-alpha.78`，`demo` 和 `desktop` 均为 `false`。随后打开上表的本机网页。以后可用解压目录的 `Start-Windows.cmd` 或 `sh Start-Mac.command` 启动。后续自动更新后，核对当次生效的版本。

For this installation or one-time upgrade, expect HTTP 200, `version` equal to `0.2.0-alpha.78`, and both `demo` and `desktop` set to `false`. Then open the local app above. To restart later, use `Start-Windows.cmd` or `sh Start-Mac.command` in the same folder. After an automatic update, check the newly active version.
