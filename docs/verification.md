# 试用清单 · Trial checklist

## 验证范围

| 对象 | 验证情况 |
| --- | --- |
| 班子 Banzi 0.2.0-alpha.107 | 模拟 macOS 的 Codex (Aperitif) 网络进程完成一次桌面连接。检查错误角色、父进程、签名、文件替换及重复连接均被拒绝。实机另核对自动重开、原对话和飞书长连接。 |
| 班子 Banzi 0.2.0-alpha.106 | 离线模拟跨目录升级，检查 29 个群聊和访客工作区。启动时先核对新版技能路径，再同步本地配置。另测手改保留和撤权。以下实机检查需在目标版本单独完成。 |
| 班子 Banzi 0.2.0-alpha.62 | 用模拟群消息验证直接引用、重复引用、富文本、跨群拒绝和撤回。核对排队和重启后引用正文仍能送入原会话。 |
| 班子 Banzi 0.2.0-alpha.61 | 验证群聊里的浏览器工具在没有第二条飞书长连接时也能核实机器人身份。覆盖身份不符、被撤回的消息、应用不可见和私聊。 |
| 班子 Banzi 0.2.0-alpha.60 | 用隔离的临时安装和模拟传输验证连续换版、旧任务补充、协作并行、同群下一条消息使用新版、回执丢失和回退。验证桌面占用原会话时，群消息保留渠道标识和发言人并进入原队列。 |
| 班子 Banzi 0.2.0-alpha.58 | 用模拟群消息核对直连与跨成员协作的技能调用，覆盖原发起人变更、授权撤销和只读报表路径。未向真实群聊发消息。 |
| 班子 Banzi 0.2.0-alpha.57 | 验证一个主对话和两张协作单并行运行，暂停只影响指定协作。使用临时 Codex 实测独立对话创建与重启后接续，执行与回传采用模拟消息。 |
| 班子 Banzi 0.2.0-alpha.56 | 隔离测试覆盖更新时继续处理原任务、原会话补充、新请求换版、结果去重、更新失败及关闭自动更新。未使用真实飞书消息。 |
| 班子 Banzi 0.2.0-alpha.55 | 在隔离的 Windows 环境中用真实 Codex 进程复现并验证群聊续聊、权限范围和撤销，用模拟侧栏库核对旧分组迁移。飞书收件测试使用模拟消息与资源，覆盖群附件直接引用、近期匹配、跨群拒绝和重复投递。尚未实测 Mac 桌面显示。 |
| 班子 Banzi 0.2.0-alpha.54 | 模拟验证普通群聊不触发回复，点名时只参考本群前 30 分钟内最多 12 条普通文字，未获群消息读取权限时仍能处理点名。 |
| 班子 Banzi 0.2.0-alpha.53 | 模拟验证飞书回查时以应用标识返回的群聊点名，核对原文和点名对象，拒绝内容或对象不符的消息。 |
| 班子 Banzi 0.2.0-alpha.52 | 模拟验证群内点名、原消息引用回复、同名群隔离、多人接续、附件、撤回及私聊手动切换。 |
| 班子 Banzi 0.2.0-alpha.51 | 在临时工作区验证首次飞书单聊授权、共享页与交互工具共存、技能登记与撤销、Ego 延后启动恢复及安装包一致性。使用模拟站点，不含真实业务登录。 |
| 班子 Banzi 0.2.0-alpha.50 | 用临时工作区检验 Windows 协作目录的访问、空间恢复请求的重试与防重复处理。 |
| 班子 Banzi 0.2.0-alpha.49 | 使用本地模拟消息验证每匹马独立汇报、指定班友、计划预测、缺项重拟及保留已约定的复查。 |
| 班子 Banzi 0.2.0-alpha.48 | 用模拟数据验证计划汇报、班长私聊身份、接收账号变更、断线恢复和回执去重。 |
| 班子 Banzi 0.2.0-alpha.47 | 验证马在原对话复盘、执行和日内复查，以及暂停、重启去重和用户隔离。使用真实 Codex 进程与模拟回复。 |
| 班子 Banzi 0.2.0-alpha.46 | 核验本机 Codex 的分区和项目、原对话接续、网页入口与班友隔离。Windows 上使用真实 Codex 进程和模拟回复，未验证 Mac 桌面显示。 |
| 班子 Banzi 0.2.0-alpha.45 | 模拟飞书连续收到两件独立工作，核对分开处理和分别回复。覆盖上一件已完成、同一文档重复分享、原消息引用、网页手选对话及重启后重复投递。 |
| 班子 Banzi 0.2.0-alpha.44 | 模拟飞书私聊，核对 GitHub 链接、指定成员、确认后安装和分配。覆盖版本锁定、同名替换、过期、跨会话确认、限流和不安全路径拒绝。 |
| 班子 Banzi 0.2.0-alpha.43 | 模拟飞书私聊，验证内推改名确认、随包技能安装与绑定、外部技能导入、同名保护和重复消息处理。另测过期、文件变更、引用旧预览和非班长请求。 |
| 班子 Banzi 0.2.0-alpha.42 | 在隔离环境检查任务摘要中的进度、日期、隐私遮挡和原记录时间。用模拟数据核对内推预览与技能安装、重名时统一加长成员短 ID、独立对话与班内协作补充。飞书收发使用模拟通道。 |
| 班子 Banzi 0.2.0-alpha.34 | 在 Windows 临时安装目录中核对本机 Codex 的 ChatGPT 登录检测和重启接续，未发起付费请求。用模拟配置检查个人工具隔离、独立登录、API 兼容和原目录保护。 |
| 班子 Banzi 0.2.0-alpha.33 | 用模拟团队验证飞书、网页、Codex 的班内协作、班友独立会话、并发、回执核对、防止重复派单和新成员接入。 |
| 班子 Banzi 0.2.0-alpha.32 | 用模拟对话验证首屏与历史翻页、快速切换、历史失败记录、附件内容核验、撤回和网络异常重试。 |
| 班子 Banzi 0.2.0-alpha.31 | 用模拟成员验证牛马类型切换、改名后绑定、权限拒绝、个人经验保留、复盘周期及写入失败回退。 |
| 班子 Banzi 0.2.0-alpha.30 | 用模拟清单验证启动和使用前检查、并发补建、编号变化、重名及回执不明时停止。 |
| 班子 Banzi 0.2.0-alpha.29 | 验证 Ego 直连、班友会话工具更新和授权隔离。 |
| 班子 Banzi 0.2.0-alpha.28 | 验证会话目录迁移后的原会话核验、权限隔离和待处理附件状态。 |
| 班子 Banzi 0.2.0-alpha.27 | 验证耗时只读操作的分层超时、普通请求时限不变及受管工具配置校验。 |
| 班子 Banzi 0.2.0-alpha.26 | 验证自动更新、失败与回退均静默，设置显示运行版本，工作摘要按筛选结果翻页。 |
| 班子 Banzi 0.2.0-alpha.25 | 用合成数据检查桌面会话归属修复、主动移走的会话保持原位、可选扩展缺失时照常启动，以及慢速下载和超时处理。 |
| 班子 Banzi 0.2.0-alpha.24 | 验证默认自动更新、关闭和重新开启、重启保留设置、取消待切换更新。长会话按页加载，检查切换会话、已读消息不重复和草稿保留。在 Windows 临时目录里模拟发布，启动独立子进程核对忙时延后、空闲切换、原入口重启、启动失败回退和最新记录保留。模拟飞书收发、附件和连接恢复，未连接真实飞书。 |
| 班子 Banzi 0.2.0-alpha.21 | 在 Windows 临时环境中，用本机 Codex 和模拟 Responses 接口核对自定义模型、环境变量密钥和文件密钥。首次对话收到回复，重启后恢复原会话。Ego 使用模拟空间，未调用外部付费模型。 |
| 班子 Banzi 0.2.0-alpha.20 | 检查页眉和标签页图标、中英文社区赞助链接、隐藏选项和自定义仓库配置。 |
| 班子 Banzi 0.2.0-alpha.19 | 使用合成数据检查中英文协作指引、已有成员升级、新成员首次建会话和重复启动。检查班友资料隔离，协作名单排除自己、已撤权和离岗成员。 |
| 班子 Banzi 0.2.0-alpha.18 | Windows 上 157 项 Python 测试、110 项 Node.js 测试通过。中英文演示都完成了找老黄牛招聘和给新成员发送任务。在独立的测试目录中，不接入飞书，使用真实 Codex app-server、Ego 空间和本地模拟模型，验证了网页收发、附件、改岗及重启后恢复原会话和文件。本次没有实测 Mac 安装或飞书收发。 |
| 班子 Banzi 0.2.0-alpha.17 | 在 Windows 上全新解压，156 项 Python 测试和 109 项 Node.js 测试共 265 项通过。中英文演示均核对了初始成员、头像和改岗。重新打包的 SHA-256 与原包相同。另在原 Windows 桌面环境完成备份和空闲升级，核对了网页、已有飞书连接、会话和工具。 |
| 班子 Banzi 0.2.0-alpha.4 | 中英文离线演示检查了招聘模板、桌面和手机布局及多选技能。桌面模拟测试核验了首次对话指引、空选、重复与失效技能。未在真实团队试招。 |
| 班子 Banzi 0.2.0-alpha.3 | 在中英文离线演示中检查了网页直招和老黄牛代招。桌面模式使用合成数据核验个人指引、固定空间、原对话、协作名单、手动绑定技能和重名保护。未进行真实账号招聘。 |
| 班子 Banzi 0.2.0-alpha.2 | 在 Windows 原桌面环境等任务空闲后完成备份和升级，核验网页、飞书连接、历史会话和工作摘要。 |
| 早期独立预览版 | 曾在 Windows 独立环境完成首次登录、Ego 空间创建、飞书扫码及头像核对、真实模型对话和文件回传。这些记录仅适用于当时的版本。 |
| macOS | 试点结果仅适用于对应环境。正式 ZIP 的新装、旧版升级、登录、钥匙串与真实飞书双向插话需分项记录。 |

## 先离线验证

使用全新解压目录。演示数据随进程销毁。首次默认只有副班长，点击并发送跨境电商示例后，检查三名新成员的分工、会话和技能，切换语言后确认草稿仍在。查看工作摘要的筛选、排序和时间。请勿输入真实资料。

## 在独立环境验证网页流程

1. 在独立测试环境中，用已登录 ChatGPT 的本机 Codex 运行首次 `setup`。核对是否沿用登录、工作目录是否分开，确认网页和系统窗口的六位数字一致。无需飞书账号或绑定。确认只有老黄牛，头像可见，已有专属 Ego 空间。
2. 从「牛马会话」给老黄牛分派任务，追加一条要求。在原会话核对回复和历史记录。让老黄牛招聘成员，再试一次手动招聘。检查岗位、技能、独立对话、Ego 空间和个人工作指引。
3. 修改岗位并刷新页面，核对原对话仍可用。试着粘贴附件、切换语言和筛选工作摘要。用合成材料检查多个成员的工作区互不混用。
4. 等任务结束后停止服务，备份数据目录，重新启动，核对原成员、消息、文件与技能。用专门的测试数据演练恢复和回退。macOS 还需在实体 Mac 上另行核对钥匙串、目录权限和重启。

另用隔离环境验证两种本机 Codex 配置。新装时核对 ChatGPT 与兼容的流式 Responses API 都使用本机 Codex 会话目录。检查 `--auth login` 只核对现有 ChatGPT 登录，`--auth api` 只使用 API，两者都不可用时提示在本机配置，不发起单独登录。切换 `CODEX_HOME` 不得重建会话，退出后应在原 Codex 恢复登录。确认班子备份不含本机 Codex 目录的原生历史和凭据。

用合成的旧版 API 团队升级。检查共享窗口沿用 `BanziCommunity/.codex-community` 中原有的会话，原桌面历史留在原目录，成员、飞书绑定和回执不变。用临时环境变量和模拟端点验证密钥只对获授权的启动进程可用，未写进日志、启动参数或明文文件。检查缺少变量、配置不匹配和现有任务在途时的处理。班友和群聊不得接入班长的共享会话。

## macOS 共享执行验收

1. 分别用独立的测试环境检查新装、启用自动更新的旧版和需要手动升级的旧版。记录原版本、启动入口、历史位置、成员和飞书绑定。每个机器人只保留一个接收实例。使用普通用户和兼容的官方桌面应用，不改系统权限。
2. 在原桌面运行测试任务时启动班子。核对网页版本、队列和原任务仍能正常推进，确认没有另开窗口或切走任务。等任务完成，由用户正常退出应用。核对班子空闲后只打开一次，看到共享服务已连接。单独记录仍在等待、签名或依赖检查失败的情况。
3. 仅在获得授权的测试私聊中，先从飞书发起任务，在结束前从桌面原对话补充一句。再从桌面发起，运行中从飞书补充。无需前缀。两次分别核对原会话、同一轮的补充和最终回复，检查飞书回执、无重复执行、无新增分支。仅看到聊天文字不足以证明插话成功。
4. 核对各成员的原会话、项目、权限、历史和飞书绑定，检查另一个成员也可接入。确认班友和群聊仍各自隔离。复查私有依赖目录、手改配置、旧版 API 历史和重启行为。单独测试禁用自动接入，确认不会为接入强行关闭原窗口。

## 原桌面安装升级前

1. 保留原启动入口和安装标记，清点原工作区、Codex 项目、会话、飞书绑定、Ego 空间、技能和扩展。源码包不含团队数据和私有扩展。
2. 用合成数据演练原入口和权限。禁止将真实工作区、数据库、安装标记或凭据复制到测试目录。旧数据库中的路径仍可能指向原文件。
3. 等待在途任务、排队消息和文件交付完成，确认没有扫码流程或待核回执。备份原代码、数据和本机配置，核对恢复方法。未经验证请继续用原安装。
4. 更新后从原入口核对登录、历史、成员头像、工具权限和工作摘要。同一飞书应用只启动一个接收实例。核对已有消息与回执，避免重发。异常时停用新实例，按备份恢复匹配的代码与数据。

## 可选验证中国版飞书

- 使用受控可见范围的飞书测试应用。核对扫码、关闭后重开、过期与重取。新建应用时核对飞书预览与网页的头像一致，实际效果以扫码预览和创建结果为准。姓名需平台返回，首次注册会申请对应权限，已有应用若缺权限需在平台补齐并生效。
- 让班长在副班长的飞书单聊中提出实际用人需求。先查回复和真实成员卡片，再验证改名、技能绑定、生成文字技能和解绑。单独检查每个新成员的飞书绑定。
- 由已知测试班友发送两条相邻的消息、图片、短视频和普通文件。核对先收到接收确认，运行中补充进入同一轮，飞书能收到编号问题、格式化结果与交付原件。网页核对姓名、只读查阅和会话隔离。第三方应用占用写入权时不能强制插入，回执不明时避免重复投递。
- 在测试环境中断后重连，检查已知会话的补收和去重。没有历史游标的首次离线来信需要单独检查。按[共享网页设置](browser.md)核对指定内容与未共享内容的边界。

## English

### What has been verified

**Banzi 0.2.0-alpha.107** simulates a macOS Codex (Aperitif) network process connecting once. It checks that invalid roles, parents and signatures, changed binaries and repeated connections are rejected. On hardware, verify automatic reopening, existing conversations and Feishu connections separately.

**Banzi 0.2.0-alpha.106** uses an offline upgrade fixture with 29 group and guest workspaces. It checks that startup revalidates skill paths before syncing project settings. Other fixtures cover user edits and revocation. Record results for the release ZIP on actual hardware separately from any pilot.

**Banzi 0.2.0-alpha.62** tests direct and repeated quotes, rich text, cross-group rejection and recalled messages with simulated Feishu events. It checks that queueing and restarting preserve the quote for the original conversation.

**Banzi 0.2.0-alpha.61** checks bot identity for browser requests in group conversations without a second Feishu subscription. Tests cover identity mismatches, recalled posts, visibility restrictions and direct messages.

**Banzi 0.2.0-alpha.60** uses temporary installations and simulated transports to check consecutive updates, corrections to ongoing work, concurrent collaboration, new requests in the same group, missing receipts and rollback. The tests also check that group messages retain their channel and sender when queued while the desktop holds the conversation.

**Banzi 0.2.0-alpha.58** uses simulated group messages to check direct and delegated skill access, sender changes, revocation and read-only report paths. No messages were sent to a live group.

**Banzi 0.2.0-alpha.57** checks parallel requests and corrections on separate threads. A temporary Codex installation verifies creation and recovery. Execution and delivery use simulated messages.

**Banzi 0.2.0-alpha.56** uses isolated tests to check old and new tasks, corrections, delivery deduplication, failed activations and opt-out. No live Feishu messages were sent.

**Banzi 0.2.0-alpha.55** exercises group resume and revocation with real Windows Codex processes and synthetic chats. Project migration uses a simulated desktop store. Feishu fixtures cover quoted attachments, recent files, duplicate events and cross-group rejection. Mac desktop rendering remains unverified.

**Banzi 0.2.0-alpha.54** simulates silent group discussion, an explicit mention using up to 12 ordinary texts from the same group in the previous 30 minutes, and a mention when group history is unavailable.

**Banzi 0.2.0-alpha.53** tests Feishu group mentions returned as application IDs. A different message body or mention target must fail verification.

**Banzi 0.2.0-alpha.52** simulates direct mentions, replies to the original group message, separate groups sharing a name, multiple senders, files, withdrawals and manual DM selection.

**Banzi 0.2.0-alpha.51** tests first-message grants, read-only pages alongside interactive browser tools, registration and revocation, delayed Ego startup and package parity with synthetic fixtures.

**Banzi 0.2.0-alpha.50** checks Windows workspace mailbox access and verifies that a transient read error can be retried without repeating space creation in an isolated workspace.

**Banzi 0.2.0-alpha.49** checks direct Horse reports, named teammate delivery, outcome forecasts and a single revision preserving the scheduled check using simulated messages.

**Banzi 0.2.0-alpha.48** checks plan reports, verified owner DMs, binding changes, reconnects and duplicate prevention using local simulations.

**Banzi 0.2.0-alpha.47** checks daily goal reviews, same-day follow-ups, pause controls and restart recovery in the original owner chat. Local tests use real Codex processes with simulated replies.

**Banzi 0.2.0-alpha.46** checks local Codex projects, sections, web shortcuts and original chat handoff using real Windows Codex processes with simulated replies. Mac desktop display remains unverified.

**Banzi 0.2.0-alpha.45** checks separate Feishu chats and independent replies for new projects, including simultaneous arrivals, completed work, repeated links, quoted replies, manual web selection and duplicate delivery after restart.

**Banzi 0.2.0-alpha.44** covers public GitHub links, pinned revisions, recipient selection and confirmed installation in simulated Feishu chats. Checks include replacement agents, expired or cross-chat confirmations, rate limits and unsafe paths.

**Banzi 0.2.0-alpha.43** covers referral renaming and hiring, bundled skill installation and assignment, and external skill imports in simulated Feishu chats. Tests include name conflicts, duplicate events, expiry, changed files, stale replies and requests from non-owners.

**Banzi 0.2.0-alpha.42** covers ordinary task progress and dates, sensitive entries, original timestamps, referral previews, bundled skills, shared ID prefixes on name conflicts, separate conversations and follow-ups on team requests. Feishu tests use a simulated channel.

**Banzi 0.2.0-alpha.34** checked local Codex ChatGPT sign-in and restart in a temporary Windows installation without sending model requests. Synthetic tests covered tool isolation, separate sign-in, API compatibility and existing conversation directories.

**Banzi 0.2.0-alpha.33** uses a synthetic team to check collaboration across Feishu, the web and Codex, isolated teammate chats, concurrent requests, receipt matching, duplicate prevention and new hires.

**Banzi 0.2.0-alpha.32** uses synthetic conversations to check paging, rapid switching, older delivery failures, attachment verification, withdrawals and retries after network errors.

**Banzi 0.2.0-alpha.31** uses synthetic members to check type changes, skill assignment after a rename, access controls, preserved notes, review periods and rollback on write failure.

**Banzi 0.2.0-alpha.30** uses synthetic inventories to check startup and on-demand recovery, concurrent requests, changed IDs, duplicate names and uncertain creation results.

**Banzi 0.2.0-alpha.29** covers direct Ego access, scoped teammate tools and configuration refresh.

**Banzi 0.2.0-alpha.28** covers relocated session roots, isolation and pending attachment status.

**Banzi 0.2.0-alpha.27** covers extended deadlines for designated long reads, standard request limits and managed tool configuration checks.

**Banzi 0.2.0-alpha.26** covers silent updates, version display in Settings and pagination of filtered work summaries.

**Banzi 0.2.0-alpha.25** includes tests for desktop project links, intentional moves, optional adapter availability and bounded downloads on slower connections.

**Banzi 0.2.0-alpha.24** includes tests for update preferences across restarts, cancellation of pending updates, paged chats, conversation switching, deduplication and keeping drafts. It was exercised with temporary data and separate Windows processes. Simulated releases covered busy workers, idle upgrades, relaunching from the original folder, rollback before accepting work and preservation of the most recent records. Feishu transfers and reconnects were simulated.

**Banzi 0.2.0-alpha.21** was tested in isolated Windows directories with a local Codex runtime and a simulated Responses endpoint. Tests covered custom models, API keys from the environment and file authentication, first replies and history after restarting. The checks used a simulated Ego space and no paid model calls.

**Banzi 0.2.0-alpha.20** covers the header and tab icon, the Community sponsor link in both languages, opt-out and custom repository settings.

**Banzi 0.2.0-alpha.19** uses synthetic fixtures to check both languages, existing agents, new hires and repeated startup. Tests check teammate isolation and exclude the agent itself, revoked chats and retired members from the collaboration directory.

**Banzi 0.2.0-alpha.18** passed 157 Python tests and 110 Node.js tests on Windows. Both language demos covered hiring through Old Ox and sending a task to a new agent. In an isolated Windows profile without Feishu, we tested the web app with Codex app-server, a dedicated Ego space and a simulated local model. Checks covered messages, attachments, changing a role and recovering the conversation and files after restart. We did not test on a physical Mac or exchange live Feishu messages in this round.

**Banzi 0.2.0-alpha.17** passed all 265 tests in a clean Windows extraction, including 156 Python tests and 109 Node.js tests. Both language demos covered the initial agent, avatars and role changes. The rebuilt archive matched the original SHA-256 digest. An existing Windows desktop installation was also backed up and upgraded while idle. Checks covered the web app, existing Feishu connections, conversations and tools.

For **Banzi 0.2.0-alpha.4**, the Chinese and English demos covered the hiring template, desktop and mobile layouts, and multiple skill selection. A synthetic desktop test checked the first conversation guide and empty, duplicate and stale selections. No live team member was hired.

For **Banzi 0.2.0-alpha.3**, the Chinese and English demos covered direct hiring and hiring through Old Ox. A synthetic desktop test checked the personal guide, dedicated space, original conversation, team roster, manual skill assignment and duplicate name handling. No live account was created. For **0.2.0-alpha.2**, an existing Windows desktop installation was backed up and upgraded while idle. The web interface, Feishu connections, chat history and work log were verified. **An earlier standalone Windows preview** completed initial sign-in, Ego space creation, Feishu QR registration, avatar checks, live model responses and file delivery. Those results apply to the earlier build. A physical Mac still needs testing.

### Test the web interface without Feishu

Start from a clean extraction. Run the demo in both languages and check that the workspace starts with one deputy. Inspect the three sample hires, work logs, draft preservation and task separation. Discard demo data on exit.

1. In an isolated test environment, start the first `setup` with a test account signed in to ChatGPT through local Codex. Check sign-in reuse, separate working folders and matching six-digit numbers on the web page and system prompt. Leave Feishu disconnected. Check that Old Ox is the only agent and has an avatar and a dedicated Ego space.
2. Open **Chats**, assign a task and send a follow-up. Verify both messages and the reply in the same conversation. Try hiring through Old Ox and manually. Check the roles, skills, separate chats, Ego spaces and agent guides.
3. Edit a role and refresh the page. Confirm that the original chat still works. Try pasting an attachment, switching languages and filtering the work log. Use synthetic data to check that agents keep their workspaces separate.
4. Once tasks finish, stop the service, back up the data directory and restart. Verify agents, messages, files and skills. Practice restoration and rollback with test data. On macOS, Keychain, filesystem permissions and restart behavior still need testing on a physical Mac.

In isolated environments, check that fresh ChatGPT and compatible streaming Responses API setups use the local Codex session directory. Verify `--auth login` only checks the existing local ChatGPT sign-in and `--auth api` uses only the configured API. With neither available, check for guidance to configure local Codex without starting a separate login. Changing `CODEX_HOME` must not create replacement conversations. Restore signed-out accounts in the original Codex installation. Confirm that Banzi backups exclude native history and credentials from the local Codex directory.

Upgrade a synthetic legacy API team. Verify that the shared desktop continues loading history from `BanziCommunity/.codex-community` and leaves ordinary desktop history, members, Feishu bindings and receipts intact. Use temporary variables and a mock endpoint to check that only intended processes receive the key and no plaintext keys appear in logs, arguments or files. Test missing variables, mismatched settings and ongoing tasks. Teammate and group conversations must stay separate from the owner’s shared sessions.

### Verify macOS shared execution

1. Use separate fixtures for a fresh install, an automatic update and a manual upgrade. Record the existing version, launcher, history location, agents and Feishu bindings. Keep one receiver per bot. Use a regular OS account and a compatible official desktop app. Leave system permissions intact.
2. Start Banzi with a test task running on the desktop. Check the web version, queue and ongoing work. Confirm that no second window opens and the task stays in place. Once work finishes, let the user quit the app normally. Verify that Banzi opens it once when idle and reports a verified connection. Record pending, signature and dependency failures separately.
3. In an authorized test DM, start a task in Feishu and add instructions in the original desktop conversation while the task runs. Then start a task on the desktop and add instructions from Feishu. Use ordinary messages. For each direction, verify the same conversation and active turn, the final reply and the Feishu receipt. Check for duplicate work or new branches. Seeing a message alone does not prove it reached the running task.
4. Verify each agent’s original conversations, projects, permissions, history and Feishu bindings. Try a second agent and confirm teammate DMs and group chats stay isolated. Check private dependency folders, user edits, legacy API history and restart behavior. Test opting out separately and verify Banzi leaves the existing window open.

### Upgrade an existing desktop installation

For an original desktop upgrade, inventory the existing launcher, projects, bindings, skills and local extensions. Releases exclude team data and private extensions. Rehearse with synthetic fixtures. Never copy a live workspace, database, credentials or installation marker into a test folder. Stored paths can still reference the originals. Wait for queued tasks, transfers, pairing and delivery checks to finish. Back up matching code, local configuration and data, then check the rollback procedure. Verify the original login, history, portraits, tool access and work logs after the switch. Keep only one Feishu receiver active per app and review receipts before retrying any delivery.

### Optional checks for Feishu in China

Use dedicated accounts and a small trusted Feishu audience. Check QR expiry, names, avatars, assistant creation, skill assignment and generated guides. Try an active-turn follow-up, a numbered question, formatted replies and file, image and video delivery. Verify owner history and teammate isolation. Another writer may prevent immediate steering. Check reconnect and deduplication. First-ever offline messages may lack a recovery cursor. Verify [shared page access](browser.md).

## 运行中更新 · Live updates

在临时安装中让两位班友分别发消息。第一位收到接收确认后切换兼容版本，随后给原会话补充说明，再让第二位开始新工作。核对前者沿用原执行进程，后者使用新版，两个会话分别只收到一次结果。切换时原有下载应能完成，刷新后显示新版。模拟提交失败时，原网页和消息处理应继续可用。

可切换的范围包括页面资源、兼容的网页请求处理、飞书收发和任务执行逻辑。监听端口、飞书长连接、已有的 Codex 执行进程和本机数据库由原服务保留。修改表结构、权限、常驻程序、接口签名或依赖时，仍需整套升级。升级期间请保留原程序和工作区。

In a temporary installation, start a task, apply a compatible update and send a correction to the original conversation. Start another conversation and verify the new code handles it. Each result should arrive once. In-flight downloads should complete. A failed activation should leave the original website and messages working. Changes to the host, permissions, storage, dependencies or process protocols require the regular idle upgrade.

## 本地自动化测试 · Automated checks

从 GitHub 源码根目录运行以下命令。Run these commands from a source checkout containing `app/tests/`.

Python 3.12+ and Node.js 22+. On macOS install app/requirements-macos.txt in a virtual environment first.

```sh
npm --prefix app ci --ignore-scripts --no-audit --no-fund
npm --prefix app test
python -B -X utf8 -m unittest discover -s app -v
node --check app/ego.mjs
python -B -X utf8 tools/release.py --check
```
