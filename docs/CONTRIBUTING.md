# 一起改进班子 · Contributing to Banzi

感谢反馈！请在 Issues 选择问题或建议模板。用虚构例子说明平台、版本、复现步骤和影响。安全问题见 [SECURITY.md](SECURITY.md)。

欢迎小而独立的改动。更新中文和英文文案，保留模块边界，为问题添加回归测试。只提交本人有权贡献的代码和素材，按本仓库 MIT 协议贡献。添加依赖时同步更新锁文件和许可说明。

Choose the bug or idea template in Issues. Include the platform, version, reproduction steps and impact with fictional examples. Keep pull requests focused. Update both languages, add regression tests and submit only material you have the right to license under MIT. Document dependency changes.

## 赞助入口（仅维护者） · Sponsorship for maintainers

普通用户无需配置赞助。维护者需先核实爱发电主页的归属，再分别设置以下入口。

- 本机网页的「社区」菜单读取 `BANZI_SPONSOR`。只有填写有效格式的爱发电主页链接才会显示赞助入口，留空时隐藏。程序只检查网址格式，无法核实账号归属。
- GitHub 仓库的赞助按钮单独配置。可参考 [FUNDING.yml 示例](https://github.com/banzi-ai/banzi/blob/main/.github/FUNDING.yml.example)，用已核实的链接创建 `.github/FUNDING.yml`。请勿发布占位地址。

Users do not need to configure sponsorship. Maintainers should verify who owns the Afdian page before setting up either link.

- The local **Community** menu reads `BANZI_SPONSOR`. Leave it empty to hide the link. Banzi checks the URL format only. It cannot verify account ownership.
- Configure the GitHub **Sponsor** button separately. Use the [funding example](https://github.com/banzi-ai/banzi/blob/main/.github/FUNDING.yml.example) to create `.github/FUNDING.yml` with the verified URL. Never publish the placeholder.

## 本机检查 · Local checks

请在 GitHub 源码根目录运行。公开测试集中在 `app/tests/`，只用虚构数据和本机连接。真实账号、聊天导出、业务样本和现场排障脚本请留在仓库外。

Run these commands from a fresh source checkout. The tests in `app/tests/` use synthetic data and local loopback connections. Keep real accounts, chat exports, business data and one-off diagnostic scripts outside the repository.

```sh
npm --prefix app ci --ignore-scripts --no-audit --no-fund
npm --prefix app test
python -B -X utf8 -m unittest discover -s app -v
node --check app/ego.mjs
python -B -X utf8 tools/release.py --check
```

macOS 先在独立 Python 环境安装 app/requirements-macos.txt。On macOS install app/requirements-macos.txt in a virtual environment first.

## 发布前 · Before release

先看[发布检查清单](verification.md)，确认各版本已验证的功能和仍需实机核对的项目。

Review the [release checklist](verification.md) for verified features and outstanding device checks.

打包工具会检查源码和测试，只将清单中的文件写入安装包。`app/` 下的程序和启动文件直接放在解压目录。测试、GitHub 工作流和构建脚本留在源码仓库。

The builder checks both the application and its tests. The installation ZIP includes only reviewed files and puts the contents of `app/` at the top level. Tests, GitHub workflows and the build script stay in the source repository.

只维护这个源码目录。新用户安装和既有桌面升级共用同一份源文件与测试。用 `python -B -X utf8 tools/release.py` 从干净的源码目录构建到 `dist/`。请先审查新增文件，再把运行文件列入 `APP_FILES`，把测试列入 `TEST_FILES`。已运行的安装目录、业务扩展、数据库和工作区均不用于构建。打包检查不能替代人工审查。

Keep one source tree for new installations and desktop upgrades. Build with `python -B -X utf8 tools/release.py` in a clean checkout. Review changes to `MANIFEST`, `APP_FILES` and `TEST_FILES`. Inspect the archive under `dist/` before publishing. Keep installations, private adapters and local state outside the source tree.

- 在两种系统的干净环境验证安装、重启、恢复与回退。Test fresh install, restart, restore and rollback on both platforms.
- 测试账号验证飞书扫码、重复事件、回复和附件。Use test accounts for pairing, repeated events, replies and files.
- 仅用专属测试空间复测 Ego 及班友权限。Use dedicated fixtures for browser and teammate access.
- 逐项检查源文件、压缩包、第三方许可、链接和截图。Inspect source, archives, third-party licenses, links and screenshots.
- 配置 GitHub 私密报告渠道。Enable private vulnerability reports before public distribution.
