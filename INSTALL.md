# 班子安装说明 · Install Banzi with Codex

如果你正在用 Codex，把「帮我安装并打开班子 https://github.com/banzi-ai/banzi」发给它就可以了。装过的用户直接说「帮我更新班子」。以下步骤由 Codex 执行，无需逐项让用户操作。

In Codex, send “Install and open Banzi for me from https://github.com/banzi-ai/banzi”. Existing users can say “Update Banzi for me”. The agent performs these steps.

## 安装目标 · Target

安装当前用户的独立网页版，启动后打开浏览器。使用提问者的语言。默认无需飞书。只有明确要求试用演示时才启动 demo。

Install the standalone web app for the current user, start it and open it in their browser. Use the user's language. Feishu is optional. Run the offline demo only if the user asks to try it.

| 项目 · Item | 值 · Value |
| --- | --- |
| 发布版 · Release | [v0.2.0-alpha.101](https://github.com/banzi-ai/banzi/releases/tag/v0.2.0-alpha.101) |
| 官方下载 · Official archive | [Banzi-Community-0.2.0-alpha.101.zip](https://github.com/banzi-ai/banzi/releases/download/v0.2.0-alpha.101/Banzi-Community-0.2.0-alpha.101.zip) |
| SHA-256 | `2eadca04d7a326963f5148db59639244f6447c3bb1964262f0072df517ae6b2c` |
| 本机网页 · Local app | `http://127.0.0.1:17831/` |
| Windows 数据 · Data | `%LOCALAPPDATA%\BanziCommunity` |
| macOS 数据 · Data | `~/Library/Application Support/BanziCommunity` |

## 中文

1. **先检查是否装过。** 按下方方法检查本机网页。只要求安装或打开时，优先打开已运行的班子或使用原启动入口。不要另起重复服务、覆盖旧目录或结束占用端口的其他进程。用户要求更新时先核对现有更新器，无法自动更新的旧独立版才按「一次性升级」操作。
2. **准备程序。** 新装时下载上表的 ZIP 并核对 SHA-256。校验失败就停止。解压到用户有写入权限的独立空目录，进入包含 `launch.py` 的文件夹。保留这个目录供下次启动。不要把真实工作区、密钥或数据库复制进去。
3. **补齐环境。** 检查 Python 3.12 或 3.13、Node.js 22 或更高版本、npm、支持 app-server 的 Codex 和 `ego-browser`。优先复用已安装的版本。缺项时通过系统包管理器或官方安装包补齐，保留其他项目的环境。缺少 Ego 时使用 [Ego 官方下载页](https://lite.ego.app/download)。需要本人操作时说明当前一步，完成后重新检测并继续。首次安装前 `launch.py check` 可能只缺飞书 SDK 和二维码组件，继续执行 setup 即可自动安装。
4. **按下方命令启动。** 选择对应系统的一条命令，保持服务进程运行。班子自动沿用本机 Codex 的 ChatGPT 登录或兼容的 API。若两者都不可用，请用户在本机 Codex 中完成配置后再继续，无需为班子另外登录。系统授权、Ego 初始化和网页六位数字核对由用户本人完成。六位数字只用于确认本机网页访问。不要代为确认或复制登录凭据。
5. **验收再交付。** 按下方方法检查服务，确认成功后打开本机网页，告诉用户下次如何启动。如果还在等待网页六位数字核对，请说明当前状态。安装过程无需代发消息、创建额外成员或绑定飞书。

### 安装与更新都要核对共享连接

- 支持 Windows x64、Python 3.12 或 3.13、完整的商店版 ChatGPT 和运行中的 Codex 沙箱服务。安装与更新都会核对本机 Codex 的 ChatGPT 登录或兼容的 API，并自动为班长本人准备共享连接。首次使用会从 PyPI 下载经过摘要校验的依赖，安装到当前用户的私有目录 `%LOCALAPPDATA%\BanziCommunityShared`，不改全局 Python。不要另行启动执行服务、改全局环境或手动复制凭据。
- 看到「共享执行服务已连接」才报告连接成功。「共享入口已就绪」表示等待原窗口完全退出。保持班子运行，用户自然退出 ChatGPT 且班子空闲时会打开一次。不要为验证强退窗口或抢占任务。若已在使用，保持原实例。用户授权并提供测试消息时，再验证双向插话。
- 以后可通过桌面的「ChatGPT（班子共享）」进入。任务栏固定由用户自行确认，原商店固定项不会被替换。若当前版本不兼容或共享准备失败，保留原服务，核对 Windows 应用、Python、依赖网络、同名快捷方式及启动环境。班友和群聊仍在各自的隔离会话工作。不要为接入共享服务切换账号或重建历史。
- 旧用户说「帮我更新班子」时，核对原安装、版本和更新设置。优先用已有更新器并等它确认生效。没有可用的更新器时，按下节操作。若已是目标版本，检查当前连接和保留情况即可。不要为了接入而覆盖已有数据。

### 独立版一次性升级

已安装用户只需说「帮我更新班子」。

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

1. **Check for an existing installation.** Probe the local app as described below. For an install or open request, open a running instance or reuse the existing launcher. Avoid duplicate services and keep existing folders intact. Leave unrelated processes alone. For updates, check the existing updater first. Use the one-time upgrade procedure for older standalone installations that cannot update automatically.
2. **Get the app.** For a new installation, download the ZIP linked above and verify its SHA-256 before extraction. Stop on a mismatch. Extract into a new, empty folder writable by the user. Work in the folder containing `launch.py` and keep it for future launches. Keep workspaces, databases and credentials out of the code folder.
3. **Prepare dependencies.** Check for Python 3.12 or 3.13, Node.js 22 or newer, npm, Codex with app-server and `ego-browser`. Reuse compatible versions. Install missing tools from the system package manager or official installers without replacing another project's setup. Get Ego from its [official download page](https://lite.ego.app/download). Recheck after any required interaction. If the initial `launch.py check` only reports missing Feishu SDK or QR packages, continue with setup. It installs those dependencies automatically.
4. **Start the service.** Run the appropriate command below and keep the service running. Banzi automatically uses the ChatGPT sign-in or compatible API configuration from local Codex. If neither is available, have the user configure local Codex before continuing. No additional Banzi sign-in is needed. Let the user handle system permissions, Ego onboarding and the six-digit check for local browser access. Never copy credentials or approve an identity prompt on the user's behalf.
5. **Verify and open.** Check the service as described below, open the local app and tell the user how to launch it again. If the six-digit browser check is pending, say so. Installation does not require sending a message, hiring extra agents or connecting Feishu.

### Verify shared execution on setup and update

On x64 Windows with Python 3.12 or 3.13, a compatible Store ChatGPT installation and the running Codex sandbox service, both setup and updates verify the local Codex ChatGPT sign-in or compatible API configuration and prepare the owner's shared connection. Banzi installs hash-checked wheels from PyPI into the private `%LOCALAPPDATA%\BanziCommunityShared` folder. Leave the global Python environment, existing shortcuts, credentials and taskbar alone.

Report a connection only after it succeeds. The launcher may still be waiting for the existing desktop to exit naturally and Banzi to become idle. Leave work running. The first switch opens ChatGPT once. For later starts use **ChatGPT（班子共享）**. Pinning is optional and up to the user. Teammates and groups keep isolated sessions. If setup fails, preserve existing services and check the Windows app, Python, dependency downloads, shortcut conflicts and launch environment. Never copy credentials, switch accounts or recreate chats to enable sharing.

For updates, inspect the original installation and prefer its own updater. Wait for version confirmation. If no compatible updater exists, follow the steps below. If already current, verify the connection and preserved data.

### One-time upgrade for standalone installations

Ask Codex to “Update Banzi for me”.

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

- **启动方式。** 新装和更新默认自动识别本机 Codex 配置。只有用户指定时才追加参数。保留的 `--auth login` 只选用本机 Codex 已登录的 ChatGPT，`--auth api` 只选用本机 API。原来为班子单独登录的流程已停用，保留旧数据。无法核实对应配置时请在原本机 Codex 中处理，不跨账号接续。
- **会话位置。** 新装使用本机 Codex 会话目录（`CODEX_HOME`，默认 `~/.codex`），班子单独保存工作文件。升级旧 API 安装时，如果历史在 `BanziCommunity/.codex-community`，共享窗口会从原处加载。普通桌面的历史留在原目录，不复制、不合并。班子备份不含本机 Codex 目录内的原生历史。核对原团队、会话与飞书绑定时不要为测试另建对话。
- **使用 API。** 自定义网关须支持流式 Responses。临时密钥变量只传给继承该环境的进程，请从已配置变量的终端启动班子。若桌面快捷方式读不到变量，回到原终端启动，勿把密钥写进快捷方式、命令参数、聊天或日志。班子不将 API 密钥明文写入磁盘。网页启动不能证明模型和额度可用，不要自动发送付费测试消息。

- **Startup.** On setup and update, let Banzi detect the local Codex configuration. Use flags only when requested. The legacy `--auth login` flag selects only an existing ChatGPT sign-in in local Codex. `--auth api` selects only the local API configuration. Separate Banzi sign-in has been retired. Preserve older data. Resolve missing access in the original local Codex environment without switching accounts.
- **History.** New installations use the local Codex session directory (`CODEX_HOME`, default `~/.codex`). Work files stay separate. When an older API installation has chats under `BanziCommunity/.codex-community`, the shared desktop continues loading them there. Ordinary desktop history stays in place. Do not copy or merge histories. Banzi backups exclude native chat history in the local Codex directory. Check the original team, chats and Feishu bindings without creating a test conversation.
- **API access.** Custom gateways must support streaming Responses. Temporary key variables reach only processes that inherit that launch environment. Start Banzi in the configured terminal. If a desktop shortcut cannot read a variable, use the original terminal. Keep keys out of shortcuts, command arguments, chat and logs. Banzi does not write plaintext API keys to disk. A working web page does not verify the model or billing access. Avoid automatic billable test messages.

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

本次新装或一次性升级应返回 HTTP 200，`version` 为 `0.2.0-alpha.101`，`demo` 和 `desktop` 均为 `false`。随后打开上表的本机网页。以后可用解压目录的 `Start-Windows.cmd` 或 `sh Start-Mac.command` 启动。后续自动更新后，核对当次生效的版本。

For this installation or one-time upgrade, expect HTTP 200, `version` equal to `0.2.0-alpha.101`, and both `demo` and `desktop` set to `false`. Then open the local app above. To restart later, use `Start-Windows.cmd` or `sh Start-Mac.command` in the same folder. After an automatic update, check the newly active version.
