# 第三方组件 · Third-party components

班子提供程序源码和原创示例头像，合成测试保留在 GitHub 源码中。第三方客户端、运行时、依赖包、用户资料与私有业务技能均未随附。MIT 许可只覆盖本项目有权授权的内容。重新分发依赖或制作内置运行时的安装包前，请核实对应版本的许可和通知要求。

This source archive does not bundle clients, runtimes, third-party dependency trees, personal data or private skills. Review the licenses and notices for each exact version before distributing binaries that include dependencies.

| Component | Where to check |
| --- | --- |
| @larksuite/channel, @larksuiteoapi/node-sdk, qrcode and transitive modules | [npm lockfile](package-lock.json) and the respective installed LICENSE files |
| Windows shared launch, psutil 7.1.3, pywin32 311, websockets 15.0.1 | [Pinned wheel hashes](shared_install.py) and installed package metadata |
| macOS keyring, cryptography, psutil 7.1.3 and websockets 15.0.1 | [Python dependencies](requirements-macos.txt), [wheel hashes for older launch environments](mac_dependencies.py) and installed package metadata |
| Codex, Feishu, Ego | Installed independently and subject to each provider’s terms |

官方服务名称只用于说明兼容性。Banzi is an independent project. Product names describe interoperability.
