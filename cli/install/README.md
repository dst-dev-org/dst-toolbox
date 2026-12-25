# 用户级安装

从 [v0.6.0 发行页](https://github.com/dst-dev-org/dst-toolbox/releases/tag/v0.6.0) 下载本机的安装脚本、运行包和 `SHA256SUMS`，保持文件原名并放在同一目录。在该目录执行对应的一条命令。无需克隆项目、安装 Python 或编译。

| 平台 | 安装脚本 | 运行包 |
|---|---|---|
| Apple Silicon Mac | `install.sh` | `dst-toolbox-0.6.0-macos-arm64.tar.gz` |
| Windows x64 | `install.ps1` | `dst-toolbox-0.6.0-windows-x64.zip` |

本版未做 Windows 发行签名、macOS Developer ID 签名或公证。若系统策略拦截，请停止并查看系统提示。无开发环境异机首启与游戏客户端显示尚未验证。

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

保留安装脚本供下次使用。请把脚本、下载包和自己的项目放在安装目录外。卸载只处理受管版本和安装器添加的 PATH 项，保留 Skill、知识库及用户配置。

### 出现提示时

- `path_not_registered` 表示当前 shell 不支持自动写入登录配置。macOS 仅为 zsh 和 Bash 写入 PATH，其他 shell 可直接使用下方绝对路径。卸载遇到 `path_registered` 时去掉 `--no-path` 或 `-NoPath`，允许移除安装时添加的条目。
- 若 Windows 策略阻止运行脚本，请使用所在环境批准的流程。更新或卸载前先关闭仍在运行的工具箱程序。PATH 变更通知失败时可在下次登录后再确认。
- macOS 更新中断后，可先运行 `status` 查看仍生效的版本。`interrupted_update` 表示有待处理的切换记录，下次变更操作会核对版本和清单并尝试恢复。
- 出现 `modified_install`、`unmanaged_root`、`recovery_required` 或 `restore_failed` 时保留安装目录和报告中的 `recovery` 目录，先核实文件归属并备份个人文件。不要批量删除暂存目录。若 `passed=true` 且有 `cleanup_pending`，操作已生效，仍有暂存内容待检查。

## 两个 Skill 如何找到工具箱

`dst-wiki-skill` 与 `dst-mod-dev-skill` 独立安装。支持探测的版本会按任务检查所需动作，默认路径不依赖终端 PATH。

- macOS 使用 `$HOME/.local/share/dst-toolbox/current/dst-toolbox`。
- Windows 使用 `%LOCALAPPDATA%\dst-toolbox\current\dst-toolbox.exe`。

自定义安装用 `--root` 或 `-Root` 传入独立目录的绝对路径，后续操作使用同一路径。可在 `~/.dst-wiki/config.json` 中添加 `toolbox_cli` 指向该目录下 `current` 内的可执行文件绝对路径。`toolbox_root` 仍表示源码仓。指定路径无效、缺少工具或动作不支持时，Skill 沿用人工流程，不自动安装。

## 维护者构建

默认生成 `local-preview`，仅供内部验证。准备发行候选时，先在独立构建会话设置 `export DST_PACKAGE_CHANNEL=release`（macOS）或 `$env:DST_PACKAGE_CHANNEL = 'release'`（PowerShell），再执行[完整构建](../README.md)或 Git 交接。两端使用同一提交。打包时保留所有许可复核标记，归档校验会重建运行库映射并核对发行说明。

发布前核对解压后的 `manifest.json` 中 `channel=release`，以及 `licenses/components.json` 中 `runtime.distribution=release`。按[对应源码说明](../scripts/package/corresponding/README.md)准备同提交源码，结合实际链接映射和声明完成核对。仅在双端验收通过后发布，使用同一发行页提供运行包、脚本、对应源码和校验值。

## Windows 隔离验收

维护者按任务指定的三个提交独立干净检出工具箱和两个 Skill，记录各自 HEAD。按 [Windows 构建与 Git 交接](../README.md) 准备 Python 3.13 和工具链。使用新的 PowerShell 7 会话，保持原有权限和执行策略，确保未设置 `DST_NATIVE_RUN`、`DST_TEST_BACKEND`、`DST_TEST_STUB` 和旧的 `DST_SCML_UPSTREAM`。

从工具箱仓根执行 `python -B cli/scripts/package/handoff.py status`，核对 `qa` 与任务一致、`task.phase=waiting_windows`、`integration` 和 `task.revision` 均等于本仓 HEAD。任一不符即停止。把 `$wiki`、`$mod` 设为两个 Skill 根的绝对路径，`$work` 设为可写工作区下尚不存在的短绝对路径，父目录已存在，路径不含空格或逗号。只构建一次，保留交接输出，两个宿主共用同一原包。

```powershell
$raw = python -B cli/scripts/package/handoff.py windows --work "$work"
$raw
if ($LASTEXITCODE -ne 0) { throw 'Windows handoff failed' }
$reply = $raw | ConvertFrom-Json
if ($reply.task.phase -ne 'waiting_mac' -or $reply.task.revision -ne (git rev-parse HEAD) -or
    $reply.task.windows.provenance -ne 'built') { throw 'Unexpected QA receipt' }
$sha = $reply.task.windows.archive
$packages = @(Get-ChildItem -LiteralPath (Join-Path $work 'build/output') -File -Filter '*-windows-x64.zip')
if ($packages.Count -ne 1) { throw 'Expected one Windows package' }
$zip = $packages[0].FullName
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sha) { throw 'Package mismatch' }
if ($env:DST_PACKAGE_CHANNEL -eq 'release') {
    $check = Join-Path $work 'release-check'
    if (Test-Path -LiteralPath $check) { throw 'Check directory already exists' }
    Expand-Archive -LiteralPath $zip -DestinationPath $check
    $manifest = Get-Content -Raw -LiteralPath "$check/dst-toolbox/manifest.json" | ConvertFrom-Json
    $components = Get-Content -Raw -LiteralPath "$check/dst-toolbox/licenses/components.json" | ConvertFrom-Json
    if ($manifest.channel -cne 'release' -or $components.runtime.distribution -cne 'release') {
        throw 'Expected a release package'
    }
}
python -B cli/install/verify_install.py --package "$zip" --sha256 $sha --wiki "$wiki" --mod "$mod" --shell powershell
python -B cli/install/verify_install.py --package "$zip" --sha256 $sha --wiki "$wiki" --mod "$mod" --shell pwsh
```

分别记录已安装的 64 位 PowerShell 版本、退出码及结果 JSON。若某个宿主不可用或策略禁止执行，报告具体限制。预期每个宿主退出 0、`passed=true`、`calls=25`。失败保留首个错误。不要修改真实 PATH、用户配置或原包。

另在两个宿主下跑隔离故障测试，报告每次通过、失败、跳过数及跳过原因。下面的环境变量只传给测试进程。

```powershell
python -B -c "import os, runpy; os.environ['DST_INSTALL_SHELL']='powershell'; runpy.run_path('cli/install/windows/test_install.py',run_name='__main__')" -v
python -B -c "import os, runpy; os.environ['DST_INSTALL_SHELL']='pwsh'; runpy.run_path('cli/install/windows/test_install.py',run_name='__main__')" -v
```

脚本在 `CREATE_NO_WINDOW` 下通过 `-File` 直接调用两个入口，不预设控制台编码。使用中文临时用户目录和 `-NoPath`，覆盖安装、重复安装、两个 Skill 自动发现、Wiki 读取、PNG 转 TEX 与校验、缺动作降级、摘要拒绝、两次连续换包、双向回退、自检、卸载和无工具降级。换包只改临时副本的归档元数据。真实注册表写入和在线下载需单独验收。

交接回传的 `waiting_mac` 仅覆盖构建与跨端自检。另报两个宿主的联测与故障测试结果，失败保留证据，不重建或覆盖原包。汇总 QA 提交、ZIP 摘要、mip、图集、CLI 通过与跳过、合成 QA、归档验证、跨端检查和告警。保留四份链接 map，报告实际参与链接的库名（排除仅 LOAD 项）和工具链版本，省略本地路径。

核对 ZIP 未附带 VC 运行库 DLL 或安装包，`licenses/CPython-incorporated.txt`、`licenses/inputs/scml/parser.patch` 与源码一致，旁边的 `upstream.lock.json` 中 `scmlpp.commit` 为 `57d49584d7d4b3687ef27154fe6d9df1321ee721`。检查 `licenses/components.json` 的 Pillow `_imaging` 和 `_imagingft` 均映射到 zlib-ng，许可来源版本为 2.3.3。

## macOS 隔离验收

在工具箱仓根设置 `archive`、`sha`、`wiki`、`mod`，分别指向可信归档、摘要及两个 Skill 根。安装器单测使用归档旁的 `SHA256SUMS`，联测使用显式摘要。

```bash
DST_MAC_PACKAGE="$archive" python3 -B cli/install/macos/test_install.py -v
python3 -B cli/install/verify_install.py --package "$archive" --sha256 "$sha" --wiki "$wiki" --mod "$mod"
```
