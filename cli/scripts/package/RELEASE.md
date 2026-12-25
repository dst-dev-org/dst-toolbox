# DST Toolbox 0.6.0

用于饥荒联机版模组的资源转换、动画检查、Lua 引用检查及只读查询。只处理可信输入。无需安装 Python、编译器或 Steam Mod Tools。

## 开始使用

在 [v0.6.0 下载页](https://github.com/dst-dev-org/dst-toolbox/releases/tag/v0.6.0) 获取对应平台的运行包、安装脚本和 `SHA256SUMS`。把三个文件放在同一目录，按[安装说明](https://github.com/dst-dev-org/dst-toolbox/blob/v0.6.0/cli/install/README.md)操作。也可以解压后保留整个目录，在解压目录内运行。

- macOS arm64 使用 `./dst-toolbox --json selftest`。本版未使用 Developer ID 签名，未经公证。
- Windows x64 需要 x64 Visual C++ v14 运行库 14.44.35211.0 或更高版本。先在 64 位 PowerShell 执行 `.\check-vc.ps1`。检查通过后用 `.\dst-toolbox.exe --json selftest`。缺少运行库时参阅[微软安装说明](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)。本版未做发行签名。

如系统策略阻止执行，请停止并保留错误提示。文件摘要用于核对内容，不能证明发布者身份。

安装完成后重新打开终端，运行 `dst-toolbox --json capabilities` 查看可用命令。两个 Skill、知识库、源码索引与游戏素材需另行准备。

## 已知限制

SCML 反编译可能丢失原骨骼、曲线和事件。DXT5 重编码会产生像素误差。请保留源文件。本版未在无开发环境的独立机器或游戏客户端内验证。

## 许可证与对应源码

工具箱原创代码采用 AGPL-3.0-or-later。许可证、组件声明和构建输入见 `licenses/`，其中 `components.json` 标明各组件对应的文本。第三方组件保留各自许可。Klei 采样器、SCMLpp 及 ktools 包含修改，详见 `licenses/dst-toolbox-NOTICE.txt`。

从同一下载页免费获取 `dst-toolbox-0.6.0-source.zip`，内含匹配的源码、第三方源码、补丁和两端构建说明。GitHub 自动生成的仓库快照不包含完整依赖源码。
