# 一起改进班子 · Contributing to Banzi

感谢反馈！请在 Issues 选择问题或建议模板。用虚构例子说明平台、版本、复现步骤和影响。安全问题见 [SECURITY.md](SECURITY.md)。

欢迎小而独立的改动。更新中文和英文文案，保留模块边界，为问题添加回归测试。只提交本人有权贡献的代码和素材，按本仓库 MIT 协议贡献。添加依赖时同步更新锁文件和许可说明。

Choose the bug or idea template in Issues. Include the platform, version, reproduction steps and impact with fictional examples. Keep pull requests focused. Update both languages, add regression tests and submit only material you have the right to license under MIT. Document dependency changes.

## 本机检查 · Local checks

在全新目录运行。Use a fresh checkout. The tests use synthetic data and a local HTTP loopback connection. No account or model request is required.

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm test
python -B -X utf8 -m unittest discover -v
node --check ego.mjs
python -B -X utf8 release.py --check
```

macOS 先在独立 Python 环境安装 requirements-macos.txt。On macOS install requirements-macos.txt in a virtual environment first.

## 发布前 · Before release

只维护这个源码目录。新用户安装和既有桌面升级共用同一份源文件与测试。用 `python -B -X utf8 release.py` 从干净的源码目录构建到 `dist/`。新文件需要先审查再加入 `MANIFEST`。已运行的安装目录、业务扩展、数据库和工作区均不用于构建。打包检查不能替代人工审查。

Keep one source tree for new installations and desktop upgrades. Build with `python -B -X utf8 release.py` in a clean checkout. Review additions to `MANIFEST`. Inspect the archive under `dist/` before publishing. Keep installations, private adapters and local state outside the source tree.

- 在两种系统的干净环境验证安装、重启、恢复与回退。Test fresh install, restart, restore and rollback on both platforms.
- 测试账号验证飞书扫码、重复事件、回复和附件。Use test accounts for pairing, repeated events, replies and files.
- 仅用专属测试空间复测 Ego 及班友权限。Use dedicated fixtures for browser and teammate access.
- 逐项检查源文件、压缩包、第三方许可、链接和截图。Inspect source, archives, third-party licenses, links and screenshots.
- 配置 GitHub 私密报告渠道。Enable private vulnerability reports before public distribution.
