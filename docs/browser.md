# 班友如何读取共享网页

### 固定空间丢失时

班子在启动和使用时检查固定空间，不定时轮询。原空间仍在时按登记全名接续，编号变化不影响使用。确认原浏览器实例、有效绑定和稳定清单后，才会补建同名空白空间。升级后首次登记需要至少一个可核验的原空间。重名、实例变化或上次补建结果不明时停止。

补建不会还原标签页、登录或上次操作。请在该空间重新打开需要分享的页面。班友工具不会代为打开链接、登录或提交表单。

### Missing spaces

Banzi checks at launch and on use without periodic scans. It matches the registered full name even when IDs change. It can recreate a blank space only after verifying the browser instance, binding and stable inventory. Initial enrollment after an upgrade requires at least one verifiable existing space. Ambiguity, a different installation or an uncertain creation result stops recovery.

Reopen the approved tab in the replacement space. Recovery cannot restore tabs, sign-in or previous actions. The shared reader never navigates to a site, signs in or submits a form.

班长选择要共享的页面和数据区域。班友在飞书提问时，成员可用 `banzi_page` 从自己的固定 Ego 空间读取指定内容。配置一次即可查询，工具不会弹出逐次批准请求。演示模式使用模拟数据，没有真实浏览器连接。

1. 只从可信来源安装 Skill，检查文件中是否包含凭据或不应共享的资料。将 Skill 绑定给需要它的成员。
2. 在社区版数据目录 `BanziCommunity/.private/` 下新建 `banzi-pages.json`，保存为 UTF-8。第一层键是绑定的 Skill 名，第二层是页面名。下方为示例，请替换地址和选择器。
3. 在该成员专属的 Ego 空间中登录，打开所配页面，保持一个匹配的标签。确认该区域全部文字都可以分享。启动或重启社区版，确保班友已能正常对话且通过隔离检查。
4. 请班友提问，例如“读取 brief.daily 里的订单数”。工具以 `{}` 列出可用名称，以 `{"page":"brief.daily"}` 读取指定页面。数据来自当前标签，若网页需要手动刷新，请先在 Ego 刷新。

```json
{
  "brief": {
    "daily": {
      "url": "https://reports.example.org/team",
      "selector": "#orders"
    }
  }
}
```

**共享范围**　所有绑定这个 Skill 的成员都适用，每个成员仅访问自己的固定空间。能与该成员对话的班友可以获得该区域的数据。请勿共享包含私人资料、口令或凭据的区域。共享文字会进入模型和会话。班长能查看会话记录。

**支持范围**　页面使用公网 HTTPS 地址，采用小写域名，地址必须包含路径或末尾斜杠，不支持端口、参数、片段、编码路径或内网地址。只支持唯一匹配的 `#id` 或 `.class`，最多配置 32 页。每次最多读取 16,384 个字符的可见文本。空间占用、页面地址变化、元素缺失、结果过长或匹配不唯一时不返回内容。工具不打开链接、不刷新、不操作表单、不读取跨框架内容，不接受自定义脚本。它不会代替班长执行登录、发布或付款。

**关闭**　删除或修改配置条目后，原授权在下次读取时失效。新增或更新的配置需重启后启用。导入 Skill 本身不会开启浏览器共享。配置只存于本机，无需提交给项目。

# Shared page access for teammates

The owner can share a selected section of an existing Ego tab. A member can then answer Feishu questions using `banzi_page` without a per-query approval prompt. Demo mode uses simulated data and never connects to Ego.

1. Import only trusted Skills. Check that their files contain no credentials or private material, then bind the desired Skill to a member.
2. Create `BanziCommunity/.private/banzi-pages.json` under the local data directory. Use UTF-8 and the example above. The keys identify the bound Skill and page. Replace the sample address and selector.
3. In the member’s assigned Ego space, sign in and leave exactly one matching tab open. Check that all text in that section can be shared. Restart Banzi Community and check that teammate chat and isolation checks work.
4. A teammate can ask “How many orders are shown in brief.daily?” The tool accepts `{}` to list available names and `{"page":"brief.daily"}` to read the matching section. It reads the current tab. Refresh in Ego first if the page is stale.

**Scope** applies to all members with this Skill, each in their own space. Anyone with access to that agent can receive the shared data. Keep credentials and private information outside the selected area. Shared text can reach the model and conversation history. The owner can review conversations.

**Limits** include public HTTPS addresses with lowercase domains and an explicit path or trailing slash. Ports, queries, fragments, encoded paths and private addresses are excluded. Use a unique `#id` or `.class`. Configure up to 32 pages. Each read supports up to 16,384 characters of visible text. Mismatched addresses, busy spaces, duplicate matches and missing or oversized results fail closed. The tool never navigates, refreshes, operates forms, reads child frames or accepts scripts. It cannot sign in, publish or pay.

**Revocation** takes effect on the next read when you edit or remove an entry. Restart after adding or changing a grant. Importing a Skill alone grants no browser access. Keep this file local.
