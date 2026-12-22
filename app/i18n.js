'use strict';

// Only UI strings are marked for localization. Files, conversations and names
// remain untouched, even when they exactly match a label.
const enText = Object.freeze({
  "消息待核验，请检查飞书连接": "Please check your Feishu connection.",
  "演示模式 · 数据仅临时保存，飞书、外部技能导入和文件上传已停用。": "Demo · Temporary data only. Feishu, external skill imports and uploads are disabled.",
  "演示模式不支持上传附件。": "File uploads are disabled in the demo.",
  "Shift + Enter 换行": "Shift + Enter for a new line",
  "模拟连接": "Simulated connection",
  "体验班子": "Explore Banzi",
  "进入演示": "Explore demo",
  "试试招聘牛马、分派任务、查看工作摘要。": "Hire agents, assign tasks and check the log.",
  "请填好姓名、岗位和职责": "Enter a name, role and responsibilities.",
  "成员资料过长": "Agent details are too long.",
  "名字已使用": "An agent already uses that name.",
  "成员不存在": "Agent not found.",
  "外部 Skill 含链接": "The imported skill contains links.",
  "已绑定同名 Skill": "A skill with this name is already linked.",
  "Ego 空间未能核验，保留原关联": "Could not verify the Ego space. The existing link was kept.",
  "工作记录目录无法访问": "Work log folder unavailable.",
  "对话名称需核对": "Check the conversation name.",
  "Codex 未返回可用模型，请检查登录。": "No Codex models available. Check sign-in.",
  "请求过大": "Request too large.",
  "班子": "Banzi",
  "当前运行版本 v{0}": "Running version v{0}",
  "牛马会话": "Chats",
  "我的牛马": "My team",
  "工作摘要": "Work log",
  "社区": "Community",
  "无班子，不工作。": "No Banzi, no work.",
  "让每个打工人都能赶上这波 AI 红利。": "Let every worker share in the benefits of AI.",
  "本机登录": "Sign in on this device",
  "点击验证后，请核对系统窗口中的六位数字。数字一致时才确认登录。": "Select Verify, then check the six digits in the system dialog. Confirm only if they match.",
  "验证班长身份": "Verify as owner",
  "班长": "Owner",
  "设置": "Settings",
  "自动更新": "Automatic updates",
  "班子会在空闲时先备份，再自动更新。": "When idle, Banzi makes a backup before updating automatically.",
  "班子启动时及运行期间每 6 小时检查一次 GitHub 发布的新版（含测试版）。空闲约 30 秒且没有飞书消息在处理时自动切换。": "Banzi checks GitHub for new releases, including prereleases, at startup and every 6 hours. It updates after about 30 seconds of inactivity when no Feishu messages are being processed.",
  "关闭后停止自动更新，保留当前版本。": "Turning this off stops automatic updates and keeps your current version.",
  "环境变量 BANZI_AUTO_UPDATE=0 已关闭自动更新。移除该设置并重启班子后可在这里修改。": "BANZI_AUTO_UPDATE=0 disables automatic updates. Unset this environment variable and restart Banzi to change this setting here.",
  "正在保存…": "Saving…",
  "已保存": "Saved",
  "团队管理": "Team admin",
  "老黄牛 · 管理": "Old Ox · Team admin",
  "沿用班长的 Codex 工作环境，每位班友使用独立的工作环境。": "The owner uses their current Codex workspace. Each teammate has an isolated profile.",
  "未能完成操作": "Could not complete this action.",
  "重试": "Retry",
  "语言": "Language",
  "支持班子 · 爱发电": "Support Banzi on Afdian",
  "反馈与建议 · GitHub": "Feedback on GitHub",
  "查看更新": "View releases",
  "牛": "Ox",
  "马": "Horse",
  "回到我的会话": "Back to my chat",
  "备注名": "Edit alias",
  "输入备注名，留空恢复原名": "Enter an alias or leave blank to restore the name",
  "保存": "Save",
  "设置会话备注名": "Set a chat alias",
  "仅班长可见。会话、工作摘要和 Codex 侧边栏优先显示备注名，清空后恢复飞书名。": "Only you can see this alias. It takes priority in chats, the work log and the Codex sidebar. Clear it to use the Feishu name.",
  "取消": "Cancel",
  "班长（我）": "Me (owner)",
  "会话对象": "Chat with",
  "切换会话对象": "Switch conversations",
  "只读查看 · {0} 与 {1} 的会话": "Read only · {0} with {1}",
  "当前会话已变更，请重新选择": "This chat changed. Select it again.",
  "会话已变更，请重新选择。": "This chat changed. Select it again.",
  "重新加载会话对象": "Reload people",
  "正在加载会话…": "Loading chat…",
  "会话加载超时": "Chat loading timed out.",
  "正在同步最新消息…": "Checking for new messages…",
  "暂时显示上次的消息，正在重试…": "Showing your last messages. Retrying…",
  "会话记录已变化，请刷新": "Chat history has changed. Refresh the page.",
  "加载更早消息": "Load earlier messages",
  "正在加载…": "Loading…",
  "给{0}发消息…": "Message {0}…",
  "这位班友还没有聊天记录": "No messages from this person yet.",
  "附件 · {0}": "File · {0}",
  "上传中 · {0}": "Uploading · {0}",
  "移除 {0}": "Remove {0}",
  "文件为空": "Empty file",
  "未收到附件路径": "No file path returned.",
  "{0} 上传失败 · {1}": "Failed to upload {0} · {1}",
  "无法读取剪贴板文件，请使用＋添加": "Could not read files from the clipboard. Use + to attach them.",
  "附件还在上传": "Files are still uploading.",
  "添加图片、视频或文件": "Attach images, videos or files",
  "可粘贴或拖入图片和文件 · Shift + Enter 换行": "Paste or drop files · Shift + Enter for a new line",
  "我是做跨境电商的，帮我组建一个运营团队": "I run a cross-border e-commerce business. Build an operations team for me.",
  "试试这样告诉我你的需求": "Try asking me this",
  "副班长的内置能力": "Built-in deputy skills",
  "班长可以在对话里组建团队、调整分工、分配已安装的技能。": "As owner, you can build your team, adjust responsibilities and assign installed skills in chat.",
  "内置": "Built in",
  "开始对话": "Open chat",
  "未预设头像，飞书将使用默认头像。": "No custom avatar was supplied. Feishu will use its default.",
  "二维码已过期，正在核验扫码结果": "QR code expired. Checking the scan result…",
  "二维码已过期，请重新绑定": "QR code expired. Connect again for a new code.",
  "剩余 {0} 秒": "Expires in {0} s",
  "发送  ↑": "Send  ↑",
  "正在加载会话对象…": "Loading people…",
  "确定": "Confirm",
  "选择头像": "Choose avatar",
  "选择头像 · {0}": "Choose avatar · {0}",
  "关闭": "Close",
  "姓名": "Name",
  "岗位": "Role",
  "职责": "Responsibilities",
  "模型": "Model",
  "推理强度": "Reasoning effort",
  "跟随模型默认设置": "Use model default",
  "名片已保存": "Changes saved",
  "保存修改": "Save changes",
  "工作环境": "Workspace",
  "业务 Skill": "Skills",
  "解绑": "Disconnect",
  "移除绑定": "Unlink",
  "解绑 {0}": "Unlink {0}",
  "保留本地源文件及其他成员的绑定。": "Local files and links to other agents will be kept.",
  "绑定本地 Skill": "Link installed skill",
  "绑定": "Link",
  "绑定外部 Skill": "Import skill",
  "选择已下载并核验的 Skill，填写本机目录或 SKILL.md 路径": "Path to a trusted skill folder or SKILL.md",
  "安装并绑定外部 Skill": "Install a trusted skill",
  "安装并绑定": "Install & link",
  "飞书": "Feishu",
  "飞书（可选）": "Feishu (optional)",
  "网页可直接使用。需要在飞书收发消息时，再绑定应用。": "You can use the web app now. Connect Feishu if you want to send and receive messages there.",
  "绑定飞书应用": "Connect Feishu",
  "{0}的飞书绑定二维码": "Feishu QR code for {0}",
  "查看二维码": "View QR code",
  "无法继续查看绑定状态，请刷新页面": "Connection status unavailable. Refresh this page.",
  "暂时无法获取绑定状态，正在重试…": "Could not check the connection. Retrying…",
  "正在获取{0}的二维码…": "Getting a QR code for {0}…",
  "请用飞书扫码绑定「{0}」": "Scan in Feishu to connect {0}",
  "解绑飞书应用": "Disconnect Feishu",
  "只断开连接，应用和班长身份都会保留。": "The app and your owner identity will be kept.",
  "确认新增班长身份": "Confirm another owner identity",
  "核对本次扫码": "Confirm the scanned account",
  "仅当本次扫码使用的是你本人的另一个飞书身份时确认。确认后将共用班长原对话，该身份原有的班友任务将暂停。": "Confirm only if you scanned with another Feishu account you own. It will share your existing owner chats. Any tasks this account started as a teammate will pause.",
  "确认身份": "Confirm account",
  "日期": "Date",
  "全部成员": "All agents",
  "全部类型": "All types",
  "任务": "Task",
  "复盘": "Review",
  "所有人": "Everyone",
  "委托人": "Requested by",
  "成员": "Agent",
  "类型": "Type",
  "工作摘要，按记录时间倒序": "Work log, newest first",
  "上一页": "Previous",
  "下一页": "Next",
  "共 {0} 条 · 第 {1} / {2} 页": "{0} total · Page {1} of {2}",
  "记录时间": "Recorded at",
  "这条记录只保留了日期": "Only the date was recorded",
  "归属日期 {0}": "Work date {0}",
  "当前筛选条件下，这位委托人没有工作摘要。": "No work matches these filters for this person.",
  "这个范围内还没有摘要。": "No entries match these filters.",
  "已离开": "Former agent",
  "姓名未同步": "Name unavailable",
  "记录时间 ↓": "Recorded at ↓",
  "牛马": "Agent",
  "招聘牛马": "Hire an agent",
  "找{0}招": "Ask {0} to hire",
  "推荐": "Recommended",
  "说说你要做什么，帮你定岗位、选牛马、配技能。": "Describe the work. Your deputy will choose a role, agent type and skills.",
  "我做的是【业务】，想招一位帮我【具体工作】的牛马，希望交付【成果】。请你帮我选类型、配技能。": "I work in [field]. Please hire an agent to [task] and deliver [outcome]. Choose the agent type and skills for me.",
  "插入招聘模板": "Insert hiring template",
  "自己招聘": "Hire manually",
  "牛 · 稳定执行": "Ox · Execution",
  "马 · 主动策划": "Horse · Planning",
  "业务 Skill（可多选）": "Skills (select any)",
  "搜索业务 Skill": "Search skills",
  "没有匹配的 Skill": "No matching skills",
  "已选 {0} 项": "{0} selected",
  "请重新选择可用的业务 Skill。": "Select currently available business skills.",
  "未找到指定技能。": "Unknown skill.",
  "招聘成功，已绑定 {0} 项业务 Skill。": "Agent hired. Skills assigned: {0}.",
  "已招聘，部分 Skill 未绑定，请核对名片。": "Agent hired. Some skills were not assigned. Check the profile.",
  "确认招聘": "Confirm hire",
  "招聘中…": "Hiring…",
  "选择类型": "Agent type",
  "请填写姓名、岗位和职责。": "Enter a name, a role and responsibilities.",
  "应用可见范围内通过飞书核验的班友可通过单聊发起任务，班长可查看这些会话。请确认应用的可见范围。": "Teammates with verified access can send tasks to this app in Feishu direct messages. The owner can read those chats. Check who can access the app before connecting.",
  "暂无可绑定的本地 Skill。": "No installed skills available to link.",
  "登录中…": "Verifying…",
  "请先登录": "Sign in first.",
  "未确认本机登录": "Sign-in not confirmed on this device.",
  "正在申请二维码": "Requesting QR code",
  "请扫码": "Ready to scan",
  "已扫码，正在核验所有者": "Scanned. Verifying the owner…",
  "飞书已创建应用，所有者核验未通过，请先核对已有应用": "Feishu created the app. Check it before trying again as owner verification failed.",
  "扫码或所有者核验未通过": "Scan or owner verification failed. Try again.",
  "请班长确认新增身份": "Waiting for the owner to confirm a new identity.",
  "确认已过期": "Confirmation expired.",
  "未绑定": "Not connected",
  "连接中": "Connecting",
  "已连接": "Connected",
  "缺少消息附件读取权限": "Permission to read attachments is missing.",
  "发送的附件超过 30 MB": "An outgoing attachment exceeds 30 MB.",
  "缺少附件上传权限": "Permission to upload attachments is missing.",
  "附件上传失败，请核对文件格式": "Attachment upload failed. Check the file format.",
  "接收的附件超过 100 MB": "An incoming attachment exceeds 100 MB.",
  "连接中断，离线消息可能不全": "Disconnected. Some offline messages may be missing.",
  "已连接，历史消息补收不完整": "Connected. Some past messages could not be recovered.",
  "收到未能核验的消息或附件": "Could not verify a message or attachment.",
  "连接失败，离线消息可能不全": "Connection failed. Some offline messages may be missing.",
  "消息待核验，请检查接入": "Verify the messaging connection.",
  "飞书已接受": "Accepted by Feishu",
  "已停止": "Stopped",
  "完成": "Done",
  "排队": "Queued",
  "飞书附件待核验，尚未提交": "Awaiting Feishu attachment verification, not submitted",
  "提交中": "Submitting",
  "交付中": "Delivering",
  "插话": "Steering",
  "已提交": "Submitted",
  "核实中": "Checking",
  "明确失败": "Failed",
  "回执不明": "Delivery unconfirmed",
  "发送失败": "Send failed",
  "附件无法访问": "Attachment unavailable",
  "已进入 Codex 队列，等待处理": "Queued in Codex",
  "已发送隐私提示": "Privacy notice sent",
  "发送回执不明": "Delivery unconfirmed",
  "已停止分享": "Sharing off",
  "已归档": "Archived",
  "班友": "Teammate",
  "班友 {0}（姓名未同步）": "Teammate {0} (name unavailable)",
  "班友（姓名未同步）": "Teammate (name unavailable)",
  "{0}（班长）": "{0} (owner)",
  "使用社区版独立的 Codex 工作区。": "Uses a dedicated Banzi Community workspace for Codex.",
  "仅使用演示数据。": "Only synthetic data is used in the demo.",
  "班友的会话仅供查看": "Teammates’ chats are read-only.",
  "操作未完成，请核对文件、连接及配置。": "Check the file, connection and settings, then try again.",
  "请核对身份、成员及工作范围": "Check your identity, agent and workspace.",
  "成员创建尚未完成": "This agent is still being created.",
  "会话不存在或已变更": "This chat was changed or removed.",
  "上传中断": "Upload interrupted.",
  "文件名或内容不可用": "Invalid filename or file contents.",
  "请先核对已有绑定": "Check the existing connection first.",
  "飞书未能核验当前状态": "Could not verify the current Feishu connection.",
  "飞书状态未知": "Feishu status unknown.",
  "无法连接本机服务，请检查班子是否运行。": "Can’t reach the local service. Check that Banzi is running.",
  "技能入口不可用": "Skill file unavailable.",
  "本地已有同名 Skill，请绑定本地版本": "A skill with this name is already installed. Link it instead.",
  "请核对 Skill 文件头和目录名": "Check the skill metadata and folder name.",
  "未知请求": "Unknown request.",
  "委托人已变更，请刷新": "The list of people has changed. Refresh the page.",
  "请填写不超过 32 个字的备注": "Enter an alias of up to 32 characters.",
  "请先选择班友的会话": "Select a teammate’s chat first.",
  "仅班长可按委托人筛选": "Only the owner can filter by requester.",
  "该操作仅限班长本人": "Only the owner can do this.",
  "模型或推理强度不可用": "Model or reasoning effort unavailable.",
  "头像或类型不可用": "Invalid avatar or type.",
  "不能访问这份文件": "File access denied.",
  "请选择可用的模型和推理强度。": "Select an available model and reasoning effort.",
  "招聘成功": "Agent hired",
  "招聘成功，可在名片中绑定业务 Skill 和飞书。": "Agent hired. Assign skills and connect Feishu in the agent’s profile.",
  "招聘成功，名片加载失败。请刷新页面查看。": "Agent hired. Refresh the page to load the profile.",
  "名字已使用。若上次招聘中断，请先核对原成员，避免重复招聘。": "Name already taken. If hiring was interrupted, check the existing agent before trying again.",
  "截图-": "Screenshot-",
  "附件-": "Attachment-"
});
const preferenceKey = 'banzi.community.language';
let language = 'zh';
function localPreference() {
  try { return localStorage.getItem(preferenceKey); } catch { return null; }
}
function setLanguage(lang, persist = false) {
  language = lang === 'en' ? 'en' : 'zh';
  if (persist) {
    try { localStorage.setItem(preferenceKey, language); } catch { /* This session still works. */ }
  }
  document.documentElement.lang = language === 'en' ? 'en' : 'zh-CN';
  document.title = language === 'en' ? 'Banzi · AI team' : '班子 · Banzi';
  const toggle = document.querySelector('#language');
  toggle.lang = language === 'en' ? 'zh-CN' : 'en';
  toggle.textContent = language === 'en' ? '中文' : 'English';
  document.querySelectorAll('[data-localized]').forEach(refreshLabels);
}
function msg(key, ...args) {
  return () => {
    const format = language === 'en' && Object.hasOwn(enText, key) ? enText[key] : key;
    if (!args.length) return String(format);
    return String(format).replace(/\{(\d+)\}/g, (_, i) => valueOfLabel(args[i]));
  };
}
function valueOfLabel(value) {
  return typeof value === 'function' ? value() : (value ?? '');
}
// Update text and accessible names in place. Rerendering the view would discard
// unsent drafts, queued uploads, selection, active QR dialogs and form values.
const labels = new WeakMap();
function refreshLabels(node) {
  for (const [prop, value] of labels.get(node) || []) {
    if (prop.startsWith('aria-')) node.setAttribute(prop, value());
    else node[prop] = value();
  }
}
function display(node, value, prop = 'textContent') {
  if (typeof value === 'function') {
    if (!labels.has(node)) labels.set(node, new Map());
    labels.get(node).set(prop, value);
    node.setAttribute('data-localized','');
    refreshLabels(node);
  } else {
    labels.get(node)?.delete(prop);
    node[prop] = value;
  }
  return node;
}
function statusLabel(value) {
  if (!value) return '';
  const parts = String(value).split(' · ');
  return () => parts.map(text => msg(text)()).join(' · ');
}
function userLabel(name) {
  const anon = /^(?:班友|同事)(?: (\d+))?（姓名未同步）$/.exec(name);
  if (anon) return anon[1] ? msg('班友 {0}（姓名未同步）',anon[1].padStart(2,'0')) : msg('班友（姓名未同步）');
  if (name === '班长') return msg(name);
  if (name.endsWith('（班长）')) return msg('{0}（班长）',name.slice(0,-4));
  return name;
}
function errorLabel(error) {
  if (error instanceof TypeError && /fetch|network|load failed/i.test(error.message)) return msg('无法连接本机服务，请检查班子是否运行。');
  return msg(error.message || '未能完成操作');
}
