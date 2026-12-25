# 用户级安装

已有可信安装脚本、运行包和同目录的 `SHA256SUMS` 时，在运行包所在目录执行对应的一条命令。把脚本放在该目录，或将命令中的脚本名替换为实际路径。无需克隆项目、安装 Python 或编译。当前 `local-preview` 仅供内部验证，尚无公共下载地址。

**macOS arm64** 使用系统 Bash、Perl、tar 和 curl。

```bash
bash install.sh --package dst-toolbox-0.6.0-macos-arm64.tar.gz
```

**Windows x64** 使用 64 位 Windows PowerShell 5.1 或 PowerShell 7。包内检查要求系统已有 x64 VC 运行库 14.44.35211.0 或更高，缺失或过旧时会给出提示。脚本不代装运行库、不更改执行策略。

```powershell
.\install.ps1 -Package .\dst-toolbox-0.6.0-windows-x64.zip
```

也可用 `--sha256` 或 `-Sha256` 显式传入从可信渠道取得的 64 位十六进制摘要。用 HTTPS 地址替换包路径时必须显式传入摘要。摘要仅用于校验内容，脚本和摘要本身也要来自可信来源。

安装器先检查摘要、清单和文件，再运行 `capabilities`、`doctor`、`selftest`。成功返回单行 JSON，`passed=true`。默认在 macOS 登录配置（通常为 `~/.zprofile`）或 Windows 当前用户 PATH 中加入安装入口。开启新的登录会话后可用 `dst-toolbox --json doctor` 确认。首次安装加 `--no-path` 或 `-NoPath` 可省略此步骤，更新和回退保留该选择。

## 更新、回退与卸载

按需执行一行。更新时将示例文件名替换为新包，准备对应摘要。相同摘要重复安装不做更改，更新可替换同版本的不同构建，只保留一个上版。回退会重新检查上版。

| 操作 | macOS | Windows PowerShell |
|---|---|---|
| 查看当前和上版 | `bash install.sh status` | `.\install.ps1 -Action status` |
| 更新 | `bash install.sh update --package new.tar.gz` | `.\install.ps1 -Action update -Package .\new.zip` |
| 回退 | `bash install.sh rollback` | `.\install.ps1 -Action rollback` |
| 卸载 | `bash install.sh uninstall` | `.\install.ps1 -Action uninstall` |

保留安装脚本供下次使用。请把脚本、下载包和自己的项目放在安装目录外。出现 `modified_install` 或 `unmanaged_root` 时先检查目录归属并备份个人文件。卸载只处理受管版本和安装器添加的 PATH 项，保留 Skill、知识库及用户配置。

## 两个 Skill 如何找到工具箱

`dst-wiki-skill` 与 `dst-mod-dev-skill` 独立安装。支持探测的版本会按任务检查所需动作，默认路径不依赖终端 PATH。

- macOS 使用 `$HOME/.local/share/dst-toolbox/current/dst-toolbox`。
- Windows 使用 `%LOCALAPPDATA%\dst-toolbox\current\dst-toolbox.exe`。

自定义安装用 `--root` 或 `-Root` 传入独立目录的绝对路径，后续操作使用同一路径。可在 `~/.dst-wiki/config.json` 中添加 `toolbox_cli` 指向该目录下 `current` 内的可执行文件绝对路径。`toolbox_root` 仍表示源码仓。指定路径无效、缺少工具或动作不支持时，Skill 沿用人工流程，不自动安装。

## Windows 隔离验收

以下仅供维护者使用，需 Python 3.11+。检出三个仓本轮各自的 `feature/install-discovery` 到独立目录，记录各自 HEAD。复用已验收的 `6fdd59c` 原始 Windows x64 ZIP（QA `967f463`），无需重建或提交。把 `$zip`、`$wiki`、`$mod` 设为原 ZIP、Wiki Skill 根、模组开发 Skill 根的绝对路径，从工具箱仓根执行。使用已有可写的短临时路径，保持原有权限和执行策略。

```powershell
$sha = '94bd7f93c04f346662212fa9e6fd4afd3410486ba05e0f6fd1fa11813d3f2be9'
python -B cli/install/verify_install.py --package "$zip" --sha256 $sha --wiki "$wiki" --mod "$mod" --shell powershell
python -B cli/install/verify_install.py --package "$zip" --sha256 $sha --wiki "$wiki" --mod "$mod" --shell pwsh
```

分别记录已安装的 64 位 PowerShell 版本、退出码及结果 JSON。若某个宿主不可用或策略禁止执行，报告具体限制。预期每个宿主退出 0、`passed=true`、`calls=21`。失败保留首个错误。不要修改真实 PATH、用户配置或原包。

脚本使用临时用户目录和 `-NoPath`，覆盖安装、重复安装、两个 Skill 自动发现、Wiki 读取、PNG 转 TEX 与校验、缺动作降级、摘要拒绝、同版本换包、回退、自检、卸载和无工具降级。换包只改临时副本的归档元数据。真实注册表写入和在线下载需单独验收。
