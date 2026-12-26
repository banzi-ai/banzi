# 一起改进班子 · Contributing to Banzi

感谢反馈！请在 Issues 选择问题或建议模板。用虚构例子说明平台、版本、复现步骤和影响。安全问题见 [SECURITY.md](SECURITY.md)。

欢迎小而独立的改动。更新中文和英文文案，保留模块边界，为问题添加回归测试。只提交本人有权贡献的代码和素材，按本仓库 MIT 协议贡献。添加依赖时同步更新锁文件和许可说明。

Choose the bug or idea template in Issues. Include the platform, version, reproduction steps and impact with fictional examples. Keep pull requests focused. Update both languages, add regression tests and submit only material you have the right to license under MIT. Document dependency changes.

## 赞助入口（仅维护者） · Sponsorship for maintainers

官方版本的「社区」菜单、README 和 GitHub 赞助按钮都指向[班子爱发电主页](https://afdian.com/a/banziai)。赞助完全自愿，不影响使用。网页只在点击后打开爱发电。

维护分支时，改用其他 BANZI_REPOSITORY 会隐藏网页的默认赞助链接。将 BANZI_SPONSOR 设为空字符串也可隐藏它。要使用自己的链接，请先核实爱发电主页归属，再更新该变量、两份 README 和 [.github/FUNDING.yml](https://github.com/banzi-ai/banzi/blob/main/.github/FUNDING.yml)。

The official Community menu, READMEs and GitHub Sponsor button link to [Banzi on Afdian](https://afdian.com/a/banziai). Support is optional. The local app contacts Afdian only when you follow the link.

For forks, changing BANZI_REPOSITORY disables the default in-app sponsor link. Set BANZI_SPONSOR to an empty string to hide it explicitly. To use another Afdian page, verify ownership and update that variable, both READMEs and the repository funding file.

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

通用组件、加载入口与测试在同一源码目录维护。新增运行组件要同时核对全新安装和原工作区升级，不能依赖安装包外的脚本。运营方登记文件、凭据、业务规则和数据保存在安装包外。部署后运行 `python -B -X utf8 tools/release.py --check-install <安装目录>`，逐个比对应用文件，并检查是否多出未打包的运行脚本。

Keep shared behavior in one source tree and exercise both a clean install and an upgrade. Only operator-specific registrations, providers and data live outside the release. After deployment run `python -B -X utf8 tools/release.py --check-install <directory>` to verify the installed files and catch extra runtime scripts.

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
