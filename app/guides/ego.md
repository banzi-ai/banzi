# Ego 固定空间 · Dedicated browser space

仅供班长会话使用。班友会话只用已分配的工具。用户明确要求只读检查或禁止新建时，只报告核对结果，不触发补建。

1. 每次接续前用 `listTaskSpaces()` 唯一匹配当前 AGENTS.md 里的完整登记名（含尾码）。使用本次查到的编号，包括 0。旧编号、简称或尾码不能单独认领。
2. 仅在确认查到清单且完整名称缺失时，从当前会话工作目录执行 AGENTS.md 的 `space_guard.py` 命令一次。若旧会话未列命令，用班子启动所用的 Python 加 `-I -B -X utf8` 运行本指南上一级程序目录的 `space_guard.py`，不传参数。出现 `BANZI_SPACE=` 后重新读取清单并核对全名及编号。命令失败、清单异常、重名、编号重复、占用或交接中均停止。不要自行创建或接管别的空间。
3. 用 `claimTaskSpace(id)` 接续，复核返回的 spaceId 和 name，再读 `await task.tabs()`。补建只保留空白页。重新核对站点、登录和任务进度。不要重放点击、上传、发布或支付。登录、验证码与平台审批由用户本人完成。
4. 不关闭最后一页。接续成功后无论业务是否完成，都在 finally 里 `await task.finish({keep:"all"})`，保留原有标签页。

Owner chats only. Teammates use assigned tools. For a read-only check or an instruction against creation, report the result without recovery.

1. Before every claim, use `listTaskSpaces()` to find the unique full name in AGENTS.md, including its suffix. Use the current ID, even 0. Never claim by old ID, short name or suffix alone.
2. Only if the inventory succeeds and the full name is absent, run the AGENTS.md `space_guard.py` command once from this chat's working directory. For older chats, use the Banzi interpreter with `-I -B -X utf8` and the script one directory above this guide, with no arguments. After `BANZI_SPACE=`, list again and verify both name and ID. Stop on failure, invalid inventory, duplicate, busy or delegated ownership. Never create manually or substitute another space.
3. Use `claimTaskSpace(id)`, verify spaceId and name, then inspect `await task.tabs()`. A replacement starts blank. Recheck the site, active account and progress. Never replay clicks, uploads, publishing or payments. Leave sign-in, verification codes and approvals to the user.
4. Do not close the last tab. After a successful claim always call `await task.finish({keep:"all"})` in finally, even on failure.
