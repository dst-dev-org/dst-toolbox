# DST Toolbox CLI

以下命令在仓库的 `cli/` 下执行。版本 `0.6.0`，JSON 报告主版本为 1。仅用可信素材和后端。转换写入新目标，父目录须已存在。Windows 资源输入和输出路径请使用不带 `..` 的路径。运行时无需 Steam Mod Tools，也不会自动下载后端。

## 只读检查

Python 3.11+ 标准库即可读取 ZIP、ANIM、BILD、KTEX。源码入口不扫描相邻的游戏安装、知识仓或其他资源包。

```sh
python3 -B bin/dst-toolbox --json capabilities
python3 -B bin/dst-toolbox --json doctor --for assets.validate
python3 -B bin/dst-toolbox --json assets inspect sword.zip --details
python3 -B bin/dst-toolbox --json assets validate anim.bin --build actor_build.zip
```

Skill 把 `--json` 放在首位。stdout 输出一行 UTF-8 JSON，按 `report_version`、`command`、退出码、`passed` 和 `code` 判断结果。检查 `warnings`，只读校验另看 `data.checks` 与 `data.not_checked`，写出路径见 `artifacts`。

| 退出码 | 如何处理 |
|---|---|
| 0 | 请求完成。`inspect` 能读取头部时仍可能缺少完整验证，检查结构和引用请用 `validate` |
| 1 | 已确认输入格式、成员或引用问题，按 `code` 和 `data` 定位 |
| 2 | 检查参数、目标冲突、缺件、依赖、读取上限、版本或证据不足 |

## 在 macOS arm64 独立重建

从完整仓库检出构建。需要 Xcode Command Line Tools、可用的 macOS SDK、CMake、uv、CPython 3.13、Cargo 和网络。本机验证使用 CMake 3.31.10。Rust 版本由[工具链文件](../scripts/fullmoon-dst/rust-toolchain.toml)锁定。构建目录使用新的绝对路径，不含空白或逗号。有多套工具时可通过 `PYTHON`、`CMAKE` 指定绝对路径。

```sh
work="$(mktemp -d /tmp/dst-toolbox.XXXXXXXX)"
run="$work/build"
scripts/package/build-macos.sh "$run"
(cd "$run/output" && shasum -a 256 -c SHA256SUMS)
```

[构建入口](scripts/package/build-macos.sh) 在 `$run` 下新建环境，按[依赖锁](scripts/package/requirements-macos.txt)安装 wheel。[采样器](native/scml/)核对 Klei 文件的 Git 对象和 SHA-256，再在临时副本上应用补丁。[原生工具](scripts/ktech/)共用一次编译的 ImageMagick、libpng 和 ktools 源码。可用 `DST_SOURCE_CACHE` 指向仅含 `ktools.tar.gz`、`ImageMagick.tar.gz`、`libpng.tar.gz` 的本地目录，仍校验摘要。获取失败时检查来源、网络和校验值，换新目录重试。

构建依次运行 196 组 mip 尺寸检查、135 个图集元素检查、[测试套件](tests/)和[归档验证](scripts/package/verify.py)。`$run/backend/` 放置 ktech、krane、klei-scml-stage 和 fullmoon-dst，`$run/output/` 包含本地预览归档和校验文件，`$run/verify/verified.json` 记录归档调用。失败时保留构建目录，原生编译日志在其顶层。预览包解压后保留整个目录，按[随包说明](scripts/package/PREVIEW.md)使用。每个新候选均需同提交双向验收。干净异机、签名公证和对外分发审核仍需单独完成，详见[第三方声明](../NOTICE)。

两端完整构建先用本机 Python 3.13 和 uv 预检，再从[锁定的 CPython 归档](scripts/package/python-sources.lock.json)建立打包环境。可用 `DST_PYTHON_ARCHIVE` 指定本地原始 tar.gz，摘要不匹配会停止。未指定时下载锁定版本。`DST_SCML_UPSTREAM` 可指向经过原始锁或过滤锁校验的采样器上游目录。macOS 完整包无需另装 Python 或原生后端。[对应源码](scripts/package/corresponding/README.md)单独制备和校验。

## 在 Windows x64 独立重建

需要 Windows x64、PowerShell 7、rustup、Git for Windows、WinLibs MinGW-w64 GCC 15.2.0（UCRT posix-seh，地址和 SHA-256 见 [Windows 源码锁](scripts/ktech/windows-sources.lock.json)）、CMake 3.31.10、Ninja、uv、CPython 3.13 和网络。构建目录使用新的绝对路径，不含空白或逗号；最终运行包还会单独解压到中文和空格路径验收。原生脚本接受 `MINGW_ROOT`、`GIT_BASH`、`CMAKE`、`NINJA`、`DST_PYTHON` 环境变量或 `-MingwRoot`、`-GitBash`、`-Cmake`、`-Ninja`、`-Python` 参数；打包脚本另有 `-Uv`、`-SourceCache`。

```powershell
$env:MINGW_ROOT = 'C:\tools\winlibs\mingw64'
$env:GIT_BASH = 'C:\Program Files\Git\bin\bash.exe'
$env:CMAKE = 'C:\tools\python313\Scripts\cmake.exe'
$env:NINJA = 'C:\tools\python313\Scripts\ninja.exe'
$env:DST_SOURCE_CACHE = 'D:\dst-cache'   # 可选：ktools/libpng/ImageMagick/zlib 四个 .tar.gz
$run = Join-Path (Get-Location) ('build-' + [guid]::NewGuid().ToString('N').Substring(0,8))
rustup toolchain install 1.99.0-x86_64-pc-windows-gnu --profile minimal
.\scripts\package\build-windows.ps1 -Run $run
```

清空旧的 `DST_NATIVE_RUN` 后在新的 PowerShell 进程内构建。默认执行 [ktech 和 krane](scripts/ktech/build-windows.ps1)、[SCML](native/scml/build-windows.ps1) 与[锁定的 Rust 解析器](scripts/package/build_fullmoon.py)构建。前两步使用 WinLibs 和固定上游源码，Rust 使用 GNU 主机工具链，四个后端均检查 x64 PE 和 DLL 导入。`MINGW_ROOT` 不得包含空白或逗号。`GIT_BASH` 可指向 Git 的 `bin/bash.exe` 或 `usr/bin/bash.exe`，两者都使用 `usr/bin/sh.exe`。完整构建先用锁定的 Rust 工具链和选定的 GCC 链接探测程序。

仅限可信本地复用。干净检出或 Git 交接的完整源码构建会生成 `native-receipt.json`。可在同一提交的干净检出中加 `-NativeRun <原构建目录>`，核对提交、Git 树、三个 C++ 后端、图集样本及许可来源文件的摘要。保留原目录和源码缓存。缺少收据或内容不符时使用新目录从零构建。Rust 后端始终重新构建，Git 交接禁用原生复用。

[打包脚本](scripts/package/build-windows.ps1)按[依赖锁](scripts/package/requirements-windows.txt)安装，执行 196 组 mip、135 个图集元素、[完整测试](scripts/package/test-windows.ps1)、[合成 QA](scripts/package/qa_windows.py)和[归档验证](scripts/package/verify.py)。运行包在 `$run\output`，另查 `$run\qa.json` 和 `$run\verify\verified.json`。超时会终止 Windows Job 内的后端和子进程，无法绑定时返回 `backend_job_unavailable`，退出 2。

Windows 运行包内置 Python 和四个后端，VC 运行库由系统提供。启动前先按[随包说明](scripts/package/PREVIEW-windows.md)运行 `check-vc.ps1`，只读检查系统里的两个 AMD64 VC DLL，最低文件版本为 14.44.35211.0。缺件时按提示从微软获取 x64 VC++ v14 运行库。检查通过后再执行双向 `selftest`。指定外部后端时，`doctor --for` 会检查所需程序的 Windows x64 PE 文件头。

两端预览包的 `manifest.json` 分别记录构建环境 `build_packages` 和随包相关的 `packages`。`licenses/components.json` 的 `runtime` 按实际文件映射声明，未识别组件会中止打包。标有 `review_required` 的参考声明与未决条款需在分发前复核，预览包请勿外发。

## 通过 Git 做跨端验收

在可信工具仓的 `cli/` 目录执行，使用 Python 3.11 以上版本。需有 `origin` 和 Git 提交身份。先把待测提交推到 `integration/cross-platform`。脚本从该分支固定源码，构建目录选工作区内已有可写父目录下的新路径，不含空白和逗号。

```sh
python3 scripts/package/handoff.py mac --work /absolute/path/mac-run
python3 scripts/package/handoff.py status
```

```powershell
python scripts/package/handoff.py windows --work D:\Code\qa-run
```

```sh
python3 scripts/package/handoff.py finish --completed /absolute/path/mac-run
```

每次命令主动同步一次。Mac 发布任务后 Windows 才执行，状态为 `waiting_mac` 时用原 Mac 目录反向比对，只有 `matched` 表示双向通过。独立的 `qa/cross-platform` 分支只保存任务摘要和自制样本。不会切换当前分支、强推或上传运行包与原始日志。并发推送被拒时重新查状态。

- `mac` 默认使用远端集成分支最新提交，也可用 `--revision` 指定完整祖先提交。替换未结束的任务需要显式传 `--replace` 和当前 QA 提交号。
- 复用已完成的交接构建时，将 `--work` 换为 `--completed`，指向保留原始 `src/` 和 `build/` 的验收目录。须有交接脚本生成的 `build/handoff.json` 收据，提交号和归档摘要均须匹配。脚本核对源码、归档与安装目录后重新运行自检。
- 含 `legacy` 来源的未完成任务只能用 `status` 查看，或在 Mac 上用 `mac --replace <当前 QA OID> --work <新目录>` 替换。提交号取自 `status` 的 `qa` 字段。
- 本地参数、路径、收据、启动、Job 绑定或预检失败不会更新远端任务。Windows 构建或自检、Mac 反向自检运行失败或超时时，脚本尝试回传阶段和错误码。回传失败时保留原始错误，并在 stderr 提示 `failure_report_not_sent`。
- 两端构建入口先测试目录读写、改名和删除（退出 71，`preflight_directory_failed`），再用 uv 创建并启动虚拟环境（退出 72，`preflight_uv_failed`）。单独预检可用 `scripts/package/build-macos.sh "$probe" --preflight-only` 或 `.\scripts\package\build-windows.ps1 -Run $probe -PreflightOnly`。探测目录保留，正式构建另选新路径。
- Windows 单独预检和完整构建都由 `pwsh` 与虚拟环境中的 Python 分别创建、读取并删除目录联接点（Junction）。任一探测失败即退出 73（`preflight_junction_failed`）。探测日志只记录能力结果和各自 `whoami` 子进程报告的完整性 SID，SID 仅供诊断。
- Windows 完整构建另查工具链（退出 74，`preflight_toolchain_failed`）。从源码构建 ktools 时会实际运行 MinGW Make，确认其使用选定的 Git `sh.exe`（退出 75，`preflight_shell_failed`），不再创建 `gitbin` 联接点。Windows 还会在预检阶段检查外部 VC 运行库（退出 76，`preflight_vc_failed`）。以上 71–76 均为构建脚本的失败退出码。`handoff.py` 遇到这些预检失败时退出 1，在 JSON 的 `error` 字段返回对应错误码，不更新远端 QA 任务。

本轮 Windows 验收用集成分支任务指定的干净提交。先核对 `status` 的 revision、QA 和 `waiting_windows`，用新工作目录执行 `windows`，不复用后端。保留原日志、四份链接 map、解释器来源、归档 SHA-256 和调用统计。确认 ZIP 不含 VC DLL 或安装包，核对随包 `check-vc.ps1` 结果、系统 DLL 版本及隔离自检。缺件或受系统策略限制时原样回报，勿更改系统。成功后回报 QA、`waiting_mac` 与上述结果。

## 用自制样例验证转换

继续在同一个 shell 内执行。源码入口通过绝对路径选择后端，归档入口自动检查随包清单。Python 安装入口也在 [pyproject.toml](pyproject.toml) 中，`assets` 额外依赖只包含 Pillow 和 defusedxml。Wiki 额外依赖 `wiki` 提供 PyYAML。仅安装 Python 包不会附带原生工具、旧查询脚本和自检样例。

```sh
run_dst_assets() {
  "$run/env/bin/python" -B bin/dst-toolbox --json --backend-root "$run/backend" "$@"
}
run_dst_assets doctor --for assets.anim.pack --input-format scml
run_dst_assets doctor --for assets.anim.unpack
run_dst_assets assets tex pack examples/scml/art/body.png --out "$work/icon.tex" --compression rgba
run_dst_assets assets tex unpack "$work/icon.tex" --out "$work/icon.png"
run_dst_assets assets atlas pack examples/scml/art --name icons --out "$work/atlas"
run_dst_assets assets atlas inspect "$work/atlas/icons.xml"
run_dst_assets assets atlas unpack "$work/atlas/icons.xml" --out "$work/images"
run_dst_assets assets anim pack examples/animation/swap_crystal.json --out "$work/swap.zip"
run_dst_assets assets anim pack examples/animation/crystal.json --out "$work/crystal.zip"
run_dst_assets assets build unpack "$work/crystal.zip" --out "$work/skin"
run_dst_assets assets build pack "$work/skin/build.json" --out "$work/new.zip" --strict
run_dst_assets assets anim pack examples/scml/rig.scml --out "$work/rig.zip" --compression rgba
run_dst_assets assets anim unpack "$work/rig.zip" --out "$work/edit" --strict
run_dst_assets assets anim pack "$work/edit/rig.scml" --out "$work/back.zip" --compression rgba
run_dst_assets assets validate "$work/back.zip"
```

| 任务 | 依赖与边界 |
|---|---|
| TEX 和单页图集 | Pillow 与 ktech。XML 检查需 defusedxml，读取同目录的 TEX。UV 不确定时先查看候选，再用 `--uv-policy klei-half` 或 `edges`。DXT1/3 只读。图集可用 `--isolate-mips` 隔离首层 mip 色块，更低层仍可混色。默认 DXT5 和 mipmaps，`--compression rgba` 仍可能有预乘取整误差 |
| 换皮 | Pillow 与 ktech。编辑 `skin/` 中的 Symbol PNG，按 `build.json` 重建。保留原 `anim.bin`。图片尺寸或枢轴改变会影响显示，`--strict` 阻止新增或加剧的越界及明显偏移，已有越界报 `bbox_preexisting` |
| PNG 加 JSON | Pillow 与 ktech。参照[独立 Symbol](examples/animation/swap_crystal.json)和[单层动画](examples/animation/crystal.json)。`pivot_px` 从左上边界向右、向下计像素，可在图外。帧时长为 `duration_ticks / fps` 秒，`facing` 省略时匹配全部方向 |
| SCML | 另需 defusedxml 和 klei-scml-stage，反编译还需 krane。编译中文文件名可用 `--build-name` 指定 ASCII 名。读取 `data.project` 定位 SCML。`--strict` 仅交付 `data.status` 为 `verified` 的工程。核对采样帧和解码图像，仍须检查警告，无法保证恢复原始骨骼、曲线和事件 |

## 动画预览与比较

源码样例沿用上面的 `run_dst_assets`。归档用户将它替换为 `./dst-toolbox --json`。先查 `capabilities` 和 `assets inspect`，按 `data.anim.animations` 的 `bank`、`name`、`directions` 选轨。名称区分大小写，方向筛选轨道，不额外镜像。

```sh
run_dst_assets assets inspect "$work/rig.zip"
preview_rig() {
  run_dst_assets assets anim render "$work/rig.zip" --bank demo_bank --animation swing --facing right "$@"
}
preview_rig --frame 12 --out "$work/frame.png"
preview_rig --out "$work/frames"
preview_rig --out "$work/swing.gif"
preview_rig --sheet --out "$work/sheet.png"
run_dst_assets assets anim render "$work/rig.zip" --sheet --out "$work/actions.png"
preview_rig --frame 0 --override "body=$work/swap.zip:swap_crystal" --out "$work/equipped.png"
preview_rig --frame 12 --show-bounds --show-pivots --show-layers --out "$work/debug.png"
run_dst_assets assets anim diff "$work/rig.zip" "$work/back.zip" --out "$work/delta"
```

- 帧号从 0 起。省略帧号时，无扩展名的新目录输出 `0000.png` 起的完整透明序列，GIF 循环播放，帧延时按累计时间取整至 10 ms，最多 100 fps。GIF 每帧最多 255 个可见色，Alpha 小于 128 变透明，其他像素全不透明。检查颜色请使用 PNG。序列和 GIF 最多 2048 帧，累计画布上限 64 Mi 像素。缩略图每轨最多等距抽取 16 帧，无选择条件时列出最多 64 条轨道的首个非空帧。
- 可输入自含 ZIP，或使用 `anim.bin`、纯动作 ZIP 并追加多个 `--build FILE.zip`。来源按主输入、追加包、替换包顺序从 0 编号，见 `data.sources`。同一 Symbol 有多个来源时需用 `--override 目标名=来源.zip:源名` 指定。替换保留原矩阵，使用新图尺寸与枢轴，按原图片编号匹配新帧区间。整包所有引用都要能解析。旧网格可核实为一比一像素且需向右或下扩展时给出 `canvas_expanded`。
- 同动作固定画布，`origin_px` 是动画原点相对左上角的位置，向右、向下为正。小 z 在前，同 z 文件先出现者在前。单帧调试可扩大画布。红框为原始范围，绿框为重算范围，十字为挂点，彩色框和编号对应 `layers`。报告中的包围盒用世界坐标中心和宽高表示，未模拟游戏着色器与客户端选择行为。
- `diff` 需要两个自含动画 ZIP。成功完成比较即退出 0，`equal` 比较解压后的成员内容，不受 ZIP 压缩与顺序影响。检查 `changed_members`、`anim_preserved` 和 `tracks`。按 Bank ID、动作、方向掩码对齐轨道，再按播放帧比较，帧率改变不重采样。按世界原点对齐后比较 Alpha 与黑白背景上的 RGB，差异像素在掩码中标红。报告与掩码平铺在新目录。只有未引用的贴图或文件编码发生变化时，可能成员不同但没有变化帧。帧数上限 2048，轨道上限 256。

## 编辑 ANIM、BILD 和组合 Build

以下命令延用上面的样例。二进制记录和 Build 组合仅需 Python 标准库。旧标签与本地开发版可能同号，自动化先核对 `capabilities` 的 `data.actions`。

```sh
run_dst_assets assets binary export "$work/rig.zip" --kind anim --out "$work/motion.json"
run_dst_assets assets binary import "$work/motion.json" --base "$work/rig.zip" --out "$work/patched.zip"
run_dst_assets assets binary export "$work/rig.zip" --kind build --out "$work/geometry.json"
run_dst_assets assets binary import "$work/geometry.json" --out "$work/build.bin"
run_dst_assets assets binary export "$work/build.bin" --out "$work/records.json"
run_dst_assets assets build split "$work/crystal.zip" --symbol body --out "$work/body.zip"
run_dst_assets assets build merge "$work/body.zip" "$work/swap.zip" --name joined --out "$work/joined.zip"
run_dst_assets assets build replace "$work/rig.zip" --override "body=$work/swap.zip:swap_crystal" --out "$work/replaced.zip"
run_dst_assets assets anim diff "$work/rig.zip" "$work/replaced.zip" --out "$work/skin-diff"
```

- `binary export` 从独立文件识别 ANIM v4 或 BILD v6，读取 ZIP 要指定 `--kind anim|build`。编辑导出的记录 JSON，保留数字 ID、事件、方向位、矩阵、深度、顶点、UV 和数组次序。`names: null` 表示原文件省略名称表，空数组表示显式空表。计数自动生成。导出时回编核对原字节。这里的 JSON 与 `anim pack` 创作清单及 `build unpack` 工程清单分别使用。
- `binary import` 生成独立二进制。加 `--base` 会替换基础 ZIP 中已有的对应成员，回读其他成员并校验可解析的引用。仅有 ANIM 时无法验证配套 Build。修改数字 ID 时同步维护名称表和引用。工具不会推算新包围盒或重写事件。
- `build split` 可重复 `--symbol`，仅输出所选 Symbol 的 Build，不带动作。`merge` 要求 `--name`，冲突即停止。`replace` 可重复 `--override`，保留目标 Symbol 的 ID 与名称，替换完整帧记录。合并和替换仅保留首包的 `anim.bin`，缺帧会失败。替换后的 `bounds_not_recomputed` 提醒核对原动作包围盒。
- 每次最多 8 个来源，输出最多 16 张纹理页。按引用复制整张 TEX 页并重排页号，不重复压缩。**共享页仍可能包含未选图片的像素**，拆分不能用于清除素材。需要独立裁图或重排像素时使用 `build unpack` 和 `build pack`。

## 图集预览和批量静图转换

```sh
run_dst_assets assets atlas preview "$work/atlas/icons.xml" --out "$work/atlas.png"
run_dst_assets assets batch examples/scml/art --to tex --compression rgba --out "$work/pages"
run_dst_assets assets batch "$work/pages" --to png --out "$work/restored"
```

- 预览读取 XML 同目录的 TEX，绘制元素编号、名称和左上原点的半开像素框。图例中的非 ASCII 字符转义，长名截短，完整名称在 `data.elements`。UV 不确定时自动并列可用候选，返回 `uv_policy_unknown` 警告。可指定 `--uv-policy klei-half` 或 `edges`，预览不改变拆图策略。
- 批量转换只读一层目录，按规范化输出名排序，忽略无关扩展名。仅 `--to tex` 接受 `--compression` 和 `--no-mipmaps`。上限为 256 个文件、128 MiB 总输入、64 Mi 总像素。目标重名在转换前拒绝。单项错误继续收集，超出总预算后剩余项标为 `skipped`。检查 `data.items` 和 `data.published`，只有整批成功才写出新目录。

## 模组资源检查与检索

```sh
run_dst_assets doctor --for assets.audit
run_dst_assets assets catalog "$work/atlas" --query body
run_dst_assets assets catalog "$work/atlas" --kind atlas --offset 0 --limit 20
run_dst_assets assets audit /absolute/path/to/mod
```

- 两个命令都只读，按规范化路径递归扫描，忽略点开头的文件和目录，拒绝链接、联接点和跨平台重名。扫描前选定资源或模组根，排除无关工程和不可信压缩包。最多 5 万个目录项、1 GiB 静图和动画包、10 万条动作、Symbol 与元素记录。仅解析受支持的 ZIP、XML 和 TEX。XML 按单页 Atlas 检查，其他用途 XML 需甄别。
- `catalog` 按路径、Bank、动作、Build、Symbol 或图集元素名做不区分大小写的子串搜索。`--kind` 可选 `combined`、`build`、`anim`、`atlas`、`texture`。默认每页 100 项，上限 500，用 `next_offset` 续查。发现损坏文件仍可查其余条目，`issues` 最多列出前 200 项，另看 `issue_count`。不生成磁盘索引。
- `audit` 额外调用 fullmoon-dst 静态解析 Lua，不执行模组代码。检查直接 `Asset` 声明、`SetBank`、`SetBuild`、`PlayAnimation`、`PushAnimation`、`OverrideSymbol` 的来源和 Symbol、图集注册与同一函数中明确的物品栏图集和图名赋值。最多 2000 个 Lua 文件，每个 2 MiB，总计 64 MiB。返回相对路径、行号和问题码。有已识别的本地错误时退出 1，`data.issues` 优先列出错误，最多 500 项。
- 只在同一函数和接收者上关联明确的 Bank 与播放调用。部分解析保留可定位的静态事实并提示 `lua_partial`。外部 Build、动态值和重名需人工消歧。检查 `warnings` 和 `not_checked`，即使退出 0 也不能保证运行时正确。`unused_candidates` 仅表示静态扫描未发现引用，切勿据此直接删除资源。
- 默认只查指定目录，未确认的外部引用报 `external_or_unknown`。按需加 `--extra-mod DIR`（可重复）与 `--vanilla-manifest FILE`。清单示例为 `{"version":1,"paths":["anim/base.zip"],"banks":{"hero":["idle"]},"builds":{"hat":["swap"]},"atlases":{"images/icons.xml":["hat.tex"]}}`。`--strict-local` 要求引用在本地或指定来源中可解析。

## 图片预处理与动画编辑

```sh
run_dst_assets assets image examples/scml/art/body.png --preset inventory --padding 2 --out "$work/inventory.png"
run_dst_assets assets image examples/scml/art/spark.png --size 96x64 --trim --flip-x --fit cover --out "$work/spark.png"
run_dst_assets assets anim edit "$work/rig.zip" --bank demo_bank --animation swing --facing right --rename wave --fps 30 --scale 1.25 --translate 3 -4 --out "$work/wave.zip"
run_dst_assets assets anim edit "$work/crystal.zip" --pivot body 16 52 --out "$work/anchor.zip"
run_dst_assets assets anim diff "$work/crystal.zip" "$work/anchor.zip" --out "$work/anchor-delta"
```

- `image` 只需 Pillow。`--preset inventory`、`map`、`portrait` 分别为 64、32、256 像素的正方形工作画布，可按项目用 `--size WxH` 替换。先按需裁掉透明边和水平或垂直镜像（`--flip-x`、`--flip-y`），再等比缩放居中。默认 `contain` 全部容纳，`cover` 居中裁切。`--padding` 在四边保留透明像素。默认 Lanczos，像素画可选 `--nearest`。
- `anim edit` 使用标准库处理包含 BILD 和纹理页的 ZIP。按名称选唯一动作，Bank、方向用于消歧，方向位共享的轨道一起变化。帧率只改播放速度。矩阵先绕世界原点等比缩放再平移，向右、向下为正。重复 `--hide-layer 名称` 从新包移除指定层的元素。事件、剩余层的深度与 TEX 原样保留，受影响的帧重新计算包围盒。
- `--pivot SYMBOL X Y` 按每张图左上角的像素坐标调整该 Symbol 的全部帧。各入口的枢轴坐标绝对值上限为 131072 像素，超出网格容差的取整报 `pivot_rounded`。即使同时选了动作，其他引用该 Symbol 的动作也会更新。纯 Build 仅支持枢轴编辑。拒绝与目标帧重叠的顶点区间，未重采样动画或生成新纹理。发布前用 `validate`、`anim diff` 和客户端分别核对。

## 本机自检与两端交换

```sh
run_dst_assets selftest
run_dst_assets selftest --out "$work/exchange"
run_dst_assets selftest --compare "$work/exchange" --out "$work/repeated"
```

自检需要四个后端，覆盖 DXT5 和 Lua。默认只用临时目录。加 `--out` 写出 7 个自制样本和 `report.json`。将整个目录传给同一修订的另一台机器，用 `--compare` 指向收到的目录，另选新目录输出并传回。先校验收到的文件清单与摘要，再解码对照图标、图集、动画和装备，严格拆包回编 2 帧与 24 帧 SCML，检查轨道、矩阵和可见像素。比较成功时 `matched` 为 true，未比较时为 null。摘要只校验传输完整性。限定可信样本，静态自检不覆盖游戏显示、签名或实际跨机运行。

## 只读 Wiki 与源码查询

使用完整源码仓或独立运行目录。以下路径为占位符。知识根 K 须包含 wiki 和导航。未传 `--knowledge-root` 时沿用 `~/.dst-wiki/config.json` 的 `knowledge_root`。不扫描邻仓、修改配置、生成索引或切换快照。

```sh
run_dst_assets wiki read "reference/components/finiteuses#典型接入" --knowledge-root "$K"
run_dst_assets wiki search "工具耐久" --knowledge-root "$K" --limit 5
run_dst_assets source query definition DoDelta --snapshot-root "$SNAPSHOT" --source-root "$SCRIPTS" --limit 5
```

- `wiki read` 直接读 1–5 个章节，不依赖缓存。`wiki search` 读取 K/output/wiki/index.json 或 `--index`，可选 `--type`、`--path`、`--history`。两个命令均支持 `--build` 和 `--max-bytes`，需要 PyYAML。
- `source query` 需要已有源码索引快照及对应的 scripts 目录。可显式指定历史目录，缺省时用 K/raw/current/scripts。分类支持 `definition`、`call`、`component`、`event`、`prefab`、`target`。可选 `--path`、`--kind`、`--limit`、`--max-bytes`。只查已有索引无需 Rust 编译器。
- 保留 `data.native_report` 和 `data.native_exit`。字节预算作用于原报告。索引过期返回 `index_stale` 和退出码 2，原退出码 1。缺索引返回 `index_missing`，按需回到 Markdown 或源码。无匹配、截断、旧快照和有限覆盖都不足以证明某个机制不存在。

## 单独复测

```sh
python3 -I -S -B -m unittest discover -s tests -p test_cli.py
DST_TEST_BACKEND="$run/backend" "$run/env/bin/python" -B -m unittest discover -s tests
"$run/env/bin/python" -B scripts/ktech/check_atlas.py "$run"
```

Windows 单独跑测试时，未配置后端和测试替身且缺 MinGW Make 或 Git 的 `usr/bin/sh.exe`，相关 Shell 测试会跳过。完整构建缺少工具仍会失败。Junction 探针可由 Python 3.11+ 独立执行，打包环境仍固定为 3.13。

完整构建的原始链接映射留在构建目录。ktech 和 krane 分别写入 `build/*.map`（Mac）或 `ktools-build/*.map`（Windows），另有 `scml-build/klei-scml-stage.map` 与 `cargo/fullmoon-dst.map`。这些文件含本地路径，仅供内部核对。复用原生构建时，前三份映射留在原目录。

最后一项利用构建目录内的 ktools 测试图集对照 135 个元素。仅运行 Python 套件时若缺少 `DST_TEST_BACKEND`，原生集成用例会跳过。旧脚本与 Rust 工程的检查见[仓库说明](../README.md)。
