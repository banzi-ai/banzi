# <img src="app/banzi.png" alt="" width="44" height="44" align="absmiddle"> Banzi

**No Banzi, no work.**  
Let every worker share in the benefits of AI.

[简体中文](README.md) · [MIT License](LICENSE) · [Issues and ideas](https://github.com/banzi-ai/banzi/issues/new/choose) · [Contributing](docs/CONTRIBUTING.md) · [Security](docs/SECURITY.md) · [Sponsor Banzi](https://afdian.com/a/banziai)

Run an AI team on your computer. As the **owner**, you lead the team, and **Old Ox** helps you hire AI agents. Assign tasks, exchange files and check the work log in your browser.

**Connect Feishu to assign tasks and get reports on your phone.** Keep Banzi running on your computer so you and your **teammates** can message your agents directly in Feishu. When the work is done, the agent reports back in the same chat.

> **Banzi currently supports only Codex, Ego Browser and Feishu.** Agents run tasks in Codex and use Ego Browser to interact with websites. Feishu is optional. You can assign tasks and read reports directly in the Banzi web app.
>
> We plan to support more AI agents, browsers and messaging apps in future releases.

## Install or update with one prompt

Open **Codex** on your computer and send this message. (Rumor has it the install goes more smoothly if you give Banzi a ⭐ first.)

```text
Install and open Banzi for me from https://github.com/banzi-ai/banzi
```

Already installed? Tell Codex “Update Banzi for me”. Keep the original team and Feishu connections. Wait for active work to finish before switching. See the [installation and upgrade guide](https://github.com/banzi-ai/banzi/blob/main/INSTALL.md).

Banzi automatically uses your local Codex ChatGPT sign-in or a compatible Responses API configuration. No additional Banzi sign-in is needed. The six digits on the web page only confirm that you’re opening Banzi on this computer.

### Continue the same task in Feishu and on the desktop

Standalone setup and updates prepare a shared connection by default on supported Macs and x64 Windows PCs. Both ChatGPT sign-in and compatible APIs work. Once connected, the owner can add a follow-up from a Feishu DM or the web while a task runs on the desktop, or add instructions in the original desktop conversation while a Feishu task runs. This applies to each agent’s existing owner chats. No special prefix is needed. Teammate DMs and groups keep their own isolated sessions.

**Keep working in your open window.** Leave Banzi running. Once you quit the desktop app normally and Banzi is idle, Banzi tries to open the official app once. It reuses an existing verified connection. The web app may be ready while desktop setup is still waiting.

- **macOS** needs one official ChatGPT or Codex app with compatible Codex features in `/Applications` or `~/Applications`. Closing a window can leave the app running. Once connected, use the same app as usual. After a full quit, starting the app directly from the Dock may use an independent connection. To reconnect, wait for work to finish and restart Banzi with its existing launcher.
- **Windows** users can launch **ChatGPT（班子共享）** for later sessions and optionally pin that shortcut. A cold launch from the original Store pin may use an independent connection.

If your API key is available only in a particular terminal, start Banzi from that terminal. A desktop shortcut might not inherit those variables. You can continue working in Banzi if desktop sharing is unavailable. Set `BANZI_SHARED_DESKTOP=0` before launch to disable automatic connection. See [Security](docs/SECURITY.md).

### Choose who can work with Feishu groups

Select a member under **My team** and open **Feishu group permissions**. Check the app’s Feishu permissions. Grant only the capabilities the member needs and save. Creating and renaming groups, inviting members, sending proactive group messages, and linking groups to tasks are separate options. All start off. Each member uses its own app. New tasks can use newly granted capabilities. Revocation takes effect immediately. Rebinding requires fresh authorization.

To route a final reply to a group, enable proactive messages and linking, then specify the requester, task and group. Automatic routing accepts only a final plain-text answer to one identifiable text request. It excludes merged requests, mixed follow-ups, files and internal collaboration records. Check the activity log in the permissions panel. Feishu acceptance confirms delivery to the service. Check the task separately for completion. If a receipt is unclear, check the original group before taking further action.

## Give Old Ox a first task

When Banzi opens in your browser, go to **Chats**, select **Old Ox** and try this message.

> Help me prioritize three tasks. I have a meeting at 2 pm, a customer is waiting for a quote and my weekly report is due tomorrow.

You start with Old Ox as your only agent. Here's how to ask for a team. The screenshots show demo data. In your own team, names and roles depend on what you ask for.

### 1. Click Hire an agent

In the **Chats** sidebar, click **Hire an agent** below Old Ox.

![The Hire an agent button in the Chats sidebar](docs/step-en-1.png)

### 2. Ask Old Ox to hire for you

Click **Ask Old Ox to hire**. You can skip the manual form. In chat, replace the template with this example and press Enter.

> I run a cross-border e-commerce business. Build an operations team for me.

![The recommended Ask Old Ox to hire option at the top of the form](docs/step-en-2.png)

### 3. Give a new agent a task

Select one of the new agents in the sidebar and send the message below. The example uses **Atlas**. Open **Work log** to see who worked on what.

> Please prioritize these tasks for today: reply to customers, check inventory and review orders.

![Select Atlas, enter the task and click Send](docs/step-en-3.png)

## Building your team

**Refer an agent.** In **My team**, select an agent you hired and choose **Refer to a teammate**. Review the suggested practices, including tips distilled from your recent chats. You can edit the preview. Changes apply only to this referral. Select the skills to recommend and download the `.banzi.zip` file.

You can also tell Old Ox “I'd like to refer Alex” or “Export a referral for Alex” in a Feishu direct message or the web chat.

Reply “Change role to Editor” or “Clear experience” to update the referral. Each change gives you a new preview and leaves the original agent unchanged. Say “Show referral” to review it again. **Reply “Confirm export” in the same chat within 30 minutes.** Only you receive the file. You decide who to share it with.

The package includes shareable `SKILL.md` instructions and referenced Markdown guides for selected skills. The preview flags filtered content, local dependencies and skills included by name only. Review the documents under `skills/` before forwarding the archive. Chat histories, attachments, scripts, device settings, permissions and account sessions stay on your computer.

**Send the file to your own Old Ox and reply “Confirm hire” after reviewing the preview.** To pick a different name in Feishu, reply “Rename to Echo and confirm hire”. You can also select **Hire an agent → Use a referral**. Accept files only from trusted sources. The new agent gets a fresh conversation, workspace and Ego space.

Banzi installs bundled skills for the new agent only. The preview shows the same short agent ID on each skill, such as `notes-a7c2f4` and `charts-a7c2f4`. Banzi starts with the first six characters of the agent ID and uses a longer prefix for the whole group if a name is taken. Existing skills and assignments stay unchanged. Set up required tools, scripts and accounts locally.

Recipients should use 0.2.0-alpha.43 or later. Packages that already include skill documents work as they are. Skills listed by name only must already be installed or exported again by the sender.

**Install a skill from GitHub.** The owner can send Old Ox a Feishu DM like “Install this skill [link] and bind to Echo”. Use the URL of a trusted public repository, skill folder or `SKILL.md` and the name of an active agent. Check the source, skill and agent in the preview and reply “Confirm” within 30 minutes. Banzi installs the reviewed version, preserves existing skills and leaves scripts unexecuted during installation.

You can also send the link alone and reply “Confirm and bind to Echo” after the preview. If the repository contains multiple skills, link to one skill directory.

**Import from a file.** The owner can send Old Ox a trusted single-skill ZIP or standalone `SKILL.md` in a Feishu DM. For a skill on the computer running Banzi, send “Import skill” followed by its absolute directory path. Review the preview and reply within 30 minutes with “Confirm import and bind to Echo” using an active agent’s name, or “Confirm import” to install only. Existing skills are preserved.

**Team members can ask each other for help by default.** For example, an agent drafting your weekly report can ask an analyst to check the figures and then reply to you. Existing and new agents can coordinate without asking for permission each time. They share only what the task needs and keep the original requester's permissions and chat boundaries.

**Helpers can work on several requests at once.** Each independent request opens its own chat while the main conversation continues. You get the answer in the chat where you asked. Banzi tries to stagger changes to the same item.

**Change an instruction in the same chat.** Try “For that report you asked the analyst to check, review just the first two pages.” Pending requests start with the update included. For work in progress, Banzi sends the change to the original turn. If the desktop app controls the chat, the helper checks for updates before the next step. A receipt confirms delivery. Check the final reply for what changed. Actions already submitted are not automatically reversed.

**We recommend asking Old Ox.** Select **Hire an agent** in the sidebar, then **Ask Old Ox to hire**. Fill in the field, task and outcome in the editable template before sending. Old Ox will choose a role, agent type and skills. If you have an unsent draft, **Insert hiring template** keeps your original text.

**Hire manually.** In the same dialog, enter the name, role and responsibilities. Choose Ox for execution or Horse for planning. Pick the avatar, model and reasoning effort. Select any installed skills before clicking **Confirm hire** to make them available in the first conversation. You can change the selection later in the profile.

Hover over a skill to see its Chinese title and description when the author provides them. Missing fields stay blank.

The demo uses a preset e-commerce team. In live mode Codex plans roles for your request. Try “Hire a data analyst to verify daily reports and assign the data-analysis skill.” Use each agent’s actual name to change a role or assign skills. Only the verified owner can request changes by sending a text message to Old Ox. Banzi checks assignments and creates a workspace, a Codex conversation and an Ego space for each new agent. Review the result in **My team** and open **Chats** to give the new agent a task. If hiring is interrupted, check the existing agents before retrying with the same name and role.

Ask Old Ox to “Write a report-check skill to verify weekly totals.” Written skills use Markdown and retain one previous revision. Only unchanged skills authored here can be revised in chat. Bundled skills, manually edited guides and imported folders stay untouched.

Select an agent in Chats to review a teammate’s conversation in read-only mode. You can paste or drop files in your own chat. The work log shows recent entries first and supports date, agent, requester and type filters.

**Horses follow up on goals every day.** Tell a Horse your goal and what it can do in your original owner chat. While Banzi is running, the Horse checks progress, plans today and tomorrow, and takes an authorized step. It updates the weekly plan on its first review of the week and can schedule a check later in the day. After downtime, it picks up today’s work only. Paused activities stay paused.

Choose a Horse in **My team** to see its **Autonomous work** status and next check. This feature is on by default in live mode and uses your Codex quota. You can pause future checks without interrupting work in progress. Results appear in your original chat. Ox agents continue to work on request.

**What will today’s work achieve?** Horses work back from the deadline, estimate each action’s contribution and forecast how close they will get to the goal. They explain their assumptions, propose ways to close the gap and compare actual results with the forecast at the next review.

**Receive plans in Feishu.** Each Horse reports from its own bot to the owner account used for pairing. From that account, message the Horse “Send plans to Alex” to redirect its plans to a teammate. Use a unique alias or Feishu name for someone with a verified direct chat with that Horse. Say “Send plans to owner” to switch back or “Disable plan reports” to stop receiving updates from this Horse without pausing its work.

**Continue in Codex.** With a local Codex login, compatible desktop versions group chats under **Banzi → Owner, teammate alias or group name → agent**. Banzi keeps existing threads and respects manual placements. Each chat has its own workspace. If an old window still reports a missing profile after an upgrade, let the current reply finish, then close and reopen the conversation.

If Codex says the chat is open in another app, check whether Banzi is still working on that turn. Send follow-ups in the original web or Feishu chat. Once Banzi confirms the turn has ended and releases the chat, select **Retry** in Codex to continue in the same thread without creating a branch.

### One group per project

Invite the same agent to two Feishu groups. In Spring Campaign, @mention the agent and ask for a launch checklist. In Weekly Meeting, @mention it to prepare an agenda. Each group has its own conversation with the agent. Both can run at the same time. Replies and files go back to the original post.

- **Mention the agents you need.** Select a bot from Feishu's @ list and send the mention on its own to get a response. To ask about an earlier question, reply to that message and @mention the bot. You can mention several agents at once. Mention them again on follow-ups. Ordinary conversation and @everyone do not trigger replies. Include a picture and the mention in the same rich-text message.
- **Share a file.** Reply directly to the original file and @mention the agent, or send a file first and say “@Atlas, check the ZIP I just uploaded.” Without a quote, Banzi looks for matching files, images or videos in the last 30 minutes of this group. Quote the original when several files could match.
- **Ask an agent to use a website.** Send a link by DM or @mention the agent in a group and ask for three key points. In owner chats, teammate DMs and groups, Codex runs `ego-browser` directly. Opening a page, clicking, filling in forms and uploading files require no site registration in Banzi. See the [browser guide](docs/browser.md).
- **Discuss first, then ask.** Once the group has agreed on dates and responsibilities, try “@Old Ox, turn our decisions into a checklist.” With permission to read group messages, the agent can use ordinary text from the last 50 messages in that group before each mention, regardless of age. Each message contributes up to 1,000 characters. Those messages provide context and never start work on their own.
- **Share context within a group.** People in the same group can continue the conversation. DMs and other groups have separate histories. The owner can review group conversations in the web app. Manage your team in an owner DM or in the web app.
- **DMs stay in the current chat.** Banzi no longer guesses when to create a chat. Quote a previous message to follow up. On the web, choose an agent, then use **Chat with** at the top right to switch between your own chat, teammates and Feishu groups. The menu appears when there’s more than one conversation.

Each agent uses separate Ego spaces for the owner, each teammate and each group. Spaces keep tabs separate but may share sign-ins in the same browser. Check the account before editing and avoid duplicate submissions. Everyone in a group can see its replies and files. Creating a referral summary may use your configured Codex quota.

### Optional messaging with Feishu in China

Skip this section if you only use the web interface. To connect an agent, open its profile in **My team** and select **Connect Feishu**. Scan the QR code with your Feishu account to create an app. Check its avatar and permissions, then wait for the connected status. You can reopen a valid code or request a new one after expiry. Each agent you choose to connect needs its own app. Your organization may require approval.

**Group permissions.** New connections request three app permissions by default. These cover mentions (`im:message.group_at_msg:readonly`), group names (`im:chat:read`) and group messages (`im:message.group_msg`). For existing apps, enable any missing permissions in the Feishu Developer Console and check that the receive-message event is active. If access to group messages is unavailable, @mentions still work. Include the background in the same message.

Send a direct message without sensitive information. Check the acknowledgment, the full answer in Feishu and the conversation history on the web. Keep Banzi running to receive messages. Chats, the work log and the original desktop installation’s Codex sidebar use the teammate alias you set. Without an alias, they use the Feishu name or nickname, or a label such as “Teammate 01” until the name syncs.

## Other installation options

[Installation and upgrades](https://github.com/banzi-ai/banzi/blob/main/INSTALL.md) · [API setup and troubleshooting](https://github.com/banzi-ai/banzi/blob/main/docs/SECURITY.md#using-codex-with-an-api-key)

<details>
<summary>Manual installation and offline demo</summary>

### [Download preview](https://github.com/banzi-ai/banzi/releases/download/v0.2.0-alpha.107/Banzi-Community-0.2.0-alpha.107.zip)

Extract the preview ZIP into an empty folder and use the launchers below. Choose **Demo** to explore the interface or **Standalone setup** for real tasks. If you downloaded the GitHub source, open `app/` first.

### Offline demo

Use Python 3.12 or 3.13. No account, npm install or external service is needed.

| Platform | Demo | Standalone setup |
| --- | --- | --- |
| Windows | `.\Demo-Windows.cmd --lang en` | `.\Start-Windows.cmd --lang en` |
| macOS | `sh Demo-Mac.command --lang en` | `sh Start-Mac.command --lang en` |

Run the command in the extracted folder. On Windows you can also double-click either script to use your system’s default language. Switch between English and Chinese at any time. Names, messages and records keep their original language.

Demo mode uses simulated replies and disposable local storage. It cannot upload files, import external skills, connect Feishu, use a real model or control the browser. Avoid real data. Press Ctrl+C to exit.

![Banzi demo in English](docs/en.png)

### First standalone setup

Shared execution on macOS is a preview feature. Availability depends on the desktop version, code signature and local permissions. Review provider permissions, costs and data handling before connecting accounts.

1. Install Python 3.12, Node.js 22 with npm and a Codex CLI that supports app-server. Run the standalone setup command above in a fresh extraction. The Mac script installs keyring and cryptography inside a local `.venv`.
2. Setup checks for Ego. If its CLI is missing, finish the installer from the [official download page](https://lite.ego.app/download), complete onboarding, reopen the terminal and run setup again.
3. Setup installs the locked Node dependencies, including the Feishu SDK and QR code library. If Codex is not ready, sign in to ChatGPT or configure a compatible API in local Codex first, then start Banzi again. Banzi creates a workspace, a conversation and an Ego space for Old Ox. When you first open the local web page, check that the six digits in the system prompt match the ones on the page before approving.

The default is automatic. To choose explicitly, `--auth login` uses only your existing local Codex ChatGPT sign-in and `--auth api` selects your local API configuration.
4. Open **Chats**, select **Old Ox** and send a first task. Try “Prioritize these tasks and explain your choices. Reply to a customer today, submit a report tomorrow and organize files next week.” Add a follow-up in the same chat or hire another agent. You can do all of this in your browser.

### CLI

Pick one command at a time. On macOS use the startup script for initial live setup and .venv/bin/python afterwards.

```sh
python -B -X utf8 launch.py demo --lang en
python -B -X utf8 launch.py check
python -B -X utf8 launch.py setup --lang en
python -B -X utf8 launch.py run --lang en
```

`check` inspects local dependencies. `setup` prepares a standalone installation. `run` starts a configured standalone installation. Add `--no-open` to skip opening the local UI. The service listens only on loopback. Use `--lang zh` or `--lang en` for server prompts and initial member setup. The browser remembers its own display language.

</details>

<details>
<summary>Existing installations, upgrades and recovery</summary>

| Your setup | How to start |
| --- | --- |
| Official ZIP | Keep the extracted folder and use its launcher. If automatic updates are enabled and compatible, the new version prepares sharing when it starts. If it cannot update automatically, tell Codex “Update Banzi for me” to follow the [upgrade guide](https://github.com/banzi-ai/banzi/blob/main/INSTALL.md) when idle. |
| Source checkout or offline demo | Automatic updates are off. |
| Original desktop installation | Keep your existing launcher, workspace, sign-in, Feishu bindings, Codex projects and Ego spaces. The standalone wizard exits when it detects the original installation marker and database. |

**Never copy a live workspace or database into an extracted release or unpack this archive over an original desktop installation.** Database records can still point to the original files. This package excludes private team data, credentials, custom skills and local business extensions. Before upgrading a desktop installation, check dependencies and extensions, back up your data and keep the previous version for recovery. Use only one active receiver per Feishu app.

### Read older messages

Chats show the latest 40 messages first. Scroll to the top or use the button there to load earlier messages. Your older messages stay in the original chat.

Work summaries show 40 entries per page, newest first. Filters apply to the entire history.

Owners can see dates, versions and progress such as “3/5 completed” in task summaries. If an entry appears to contain a password, contact details or a file path, the work log hides its text but keeps the time, agent and requester visible. The original log and chat messages stay unchanged.

### How Banzi updates itself

The official standalone launcher checks [GitHub releases](https://github.com/banzi-ai/banzi/releases) at startup and every six hours while running, including alpha previews. Banzi verifies the archive’s SHA-256 and keeps the launcher folder intact.

**Routine updates can go live while agents are busy.** Once the new version passes its checks, it takes new work. An ongoing request, its corrections and its final reply stay on the original version. Another conversation with the same agent can use the new version right away. Refresh the web page to see interface changes.

This covers compatible updates to the web app, Feishu message handling, collaboration, planning and business tools. Installing this update mechanism for the first time or changing the database, permission boundaries, connection protocols or runtime dependencies still requires a backup after all work has finished and the service has been idle for about 30 seconds.

If the new version fails its startup checks, Banzi rolls back automatically. Once the new version accepts work, Banzi keeps the current data and skips restoring the old backup. Updates, failures and rollbacks are silent. Open Settings at the top right to see the running version and the automatic update switch.

### Add a follow-up while work is underway

Send a follow-up in the same web chat or Feishu DM. In a group, the original sender can mention the same agent again. Different groups and senders keep separate permissions.

If Codex holds an idle conversation open, Banzi retries and checks the workspace, permissions and queue before asking the desktop to handle the message in place. A queued message can move to a branch only after Banzi verifies it has not run, withdraws it and checks the original conversation again. If delivery is uncertain, check progress before sending again.

Keep using the same web or Feishu chat. In Codex, use the latest conversation marked “Continued”. Changes do not sync between branches. Banzi records the reason for new continuations. It gradually archives redundant intermediate branches after verifying that the next branch contains their full history, the related work is complete and both chats are idle. The original and latest conversations stay available.

If the owner's composer is locked, open another Codex chat in the same agent workspace and say “Steer the current task. Send me the first draft first.” This works only for one verified, active owner task. A turn running in a separate desktop process may still have to finish before it can accept input.

### After updating Codex

All members use a verified local Codex installation. On Windows, Banzi prefers the registered app and checks its companion tools, even when an old executable remains on the search path. A missing companion triggers immediate discovery. If the old package is still intact, detection of a replacement can take about twenty seconds. Active tasks stay on their original process. Idle readers and new tasks can switch without changing existing chats, permissions, sign-in or system settings.

Banzi does not download Codex or replay requests whose delivery is uncertain. If a query failed during an upgrade, retry it in the original chat after installation finishes. Run `python -B -X utf8 launch.py check` if Banzi cannot locate a complete installation.

</details>

## Standalone data and controls

The standalone installer creates a SQLite database in the current OS user’s local `BanziCommunity` application data directory. New installations use the local Codex session directory for ChatGPT and API access. Agents have their own work files. Their new chats may appear in Codex. ChatGPT uses the account’s quota and API use can incur provider charges. Banzi does not copy sign-in credentials or write plaintext API keys to disk.

Upgrades leave history in place. If an earlier API installation stored conversations in `BanziCommunity/.codex-community`, the shared desktop continues to load them from there. Ordinary desktop history stays in the original Codex directory. The two histories remain separate.

Keep the original `CODEX_HOME`. Older separate sign-in data stays in place. Banzi now checks only local Codex sign-in or API settings. If Banzi cannot verify the original environment, check local Codex before changing accounts, moving data or recreating the team. Banzi leaves unrelated chats alone and does not automatically grant system permissions. Running tasks can receive follow-ups through app-server. Tool permissions and browser access depend on local settings.

Banzi includes brief, operations, content-planning and data-analysis. It discovers skills under `.codex-community/skills` and copies chosen skills to `imported-skills`. Import only reviewed, trusted folders without secrets.

**Feishu teammate access is on by default. Only connect trusted teammates and groups.** Teammate DMs and groups use the owner's Codex execution settings and may access data available to the local OS account and browser. The owner can review their history and work logs. Inform participants and check app visibility before binding. Set `BANZI_ALLOW_GUESTS=0` before startup for owner-only use. See [security notes](docs/SECURITY.md) and the [browser guide](docs/browser.md).

Automatic updates back up `BanziCommunity` to a folder beside it called `BanziUpdates`. With local sign-in, this backup excludes the native chat history stored in your local Codex directory. Both folders can contain private data. Keep them out of GitHub.

### Optional settings for standalone installations

The defaults work for everyday use. Set these environment variables only if you want to customize your installation.

| Variable | Purpose |
| --- | --- |
| BANZI_AUTO_UPDATE | Set to `0` before launch to turn off future updates and keep the active version. |
| BANZI_REPOSITORY | Defaults to `banzi-ai/banzi`. Forks can supply another `owner/repository` or set an empty string to hide the links |
| BANZI_FEISHU_AVATAR_BASE_URL | Optional HTTPS directory with 01.png through 64.png. By default new Feishu apps use the public images for the 64 bundled portraits. Old Ox wears a yellow hard hat |
| BANZI_MODEL | An available Codex model for initial setup. Defaults to a model returned by Codex |
| BANZI_DISCOVER_DESKTOP_SKILLS | Set to `1` to list installed skills from `.codex/skills` and `.agents/skills`. Binding uses a copy. |

## Help improve Banzi

If Banzi saves you time, give it a **star** on GitHub. What else would you like your agents to do? [Share an idea or report a bug](https://github.com/banzi-ai/banzi/issues/new/choose), or [see what's new](https://github.com/banzi-ai/banzi/releases).

Banzi is free and open source. If it saves you time, you can [buy us a coffee on Afdian](https://afdian.com/a/banziai) to support development.

Use fictional examples in reports. Never post real conversations, account details, workspace data or credentials.
