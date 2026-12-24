# DST Toolbox 美术资源 CLI

以下命令在仓库的 `cli/` 下执行。版本 `0.6.0.dev1`，JSON 报告主版本为 1。仅用可信素材和后端。转换写入新目标，父目录须已存在。运行时无需 Steam Mod Tools，也不会自动下载后端。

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

从完整仓库检出构建。需要 Xcode Command Line Tools、可用的 macOS SDK、CMake、uv、CPython 3.13 和网络。本机验证使用 CMake 3.31.10。构建目录使用新的绝对路径，不含空白或逗号。有多套工具时可通过 `PYTHON`、`CMAKE` 指定绝对路径。

```sh
work="$(mktemp -d /tmp/dst-toolbox.XXXXXXXX)"
run="$work/build"
scripts/package/build-macos.sh "$run"
(cd "$run/output" && shasum -a 256 -c SHA256SUMS)
```

[构建入口](scripts/package/build-macos.sh) 在 `$run` 下新建环境，按[依赖锁](scripts/package/requirements-macos.txt)安装 wheel。[采样器](native/scml/)核对 Klei 文件的 Git 对象和 SHA-256，再在临时副本上应用补丁。[原生工具](scripts/ktech/)共用一次编译的 ImageMagick、libpng 和 ktools 源码。可用 `DST_SOURCE_CACHE` 指向仅含 `ktools.tar.gz`、`ImageMagick.tar.gz`、`libpng.tar.gz` 的本地目录，仍校验摘要。获取失败时检查来源、网络和校验值，换新目录重试。

构建依次运行 196 组 mip 尺寸检查、[测试套件](tests/)和[归档验证](scripts/package/verify.py)。`$run/backend/` 放置三个原生程序，`$run/output/` 包含本地预览归档和校验文件，`$run/verify/verified.json` 记录归档调用。失败时保留构建目录，原生编译日志在其顶层。预览包解压后保留整个目录，按[随包说明](scripts/package/PREVIEW.md)使用。尚未完成异机、跨端互换、签名公证或对外分发审核，详见[第三方声明](../NOTICE)。

## 在 Windows x64 独立重建

需要 Windows x64、Git for Windows、WinLibs MinGW-w64 GCC 15.2.0（UCRT posix-seh，地址和 SHA-256 见 [Windows 源码锁](scripts/ktech/windows-sources.lock.json)）、CMake 3.31.10、Ninja、uv、CPython 3.13 和网络。构建目录使用新的绝对路径，不含空白或逗号；最终运行包还会单独解压到中文和空格路径验收。原生脚本接受 `MINGW_ROOT`、`GIT_BASH`、`CMAKE`、`NINJA`、`DST_PYTHON` 环境变量或 `-MingwRoot`、`-GitBash`、`-Cmake`、`-Ninja`、`-Python` 参数；打包脚本另有 `-Uv`、`-SourceCache`。

```powershell
$env:MINGW_ROOT = 'C:\tools\winlibs\mingw64'
$env:GIT_BASH = 'C:\Program Files\Git\bin\bash.exe'
$env:CMAKE = 'C:\tools\python313\Scripts\cmake.exe'
$env:NINJA = 'C:\tools\python313\Scripts\ninja.exe'
$env:DST_SOURCE_CACHE = 'D:\dst-cache'   # 可选：ktools/libpng/ImageMagick/zlib 四个 .tar.gz
$native = 'D:\dst-build\native'
$package = 'D:\dst-build\package'
New-Item -ItemType Directory -Force -Path $native | Out-Null
uv venv --python 3.13 "$native\env"
scripts/ktech/build-windows.ps1 -Run $native
native/scml/build-windows.ps1 -Run $native
scripts/package/build-windows.ps1 -Run $package -NativeRun $native
scripts/package/test-windows.ps1 -Backend "$native\backend" -Python "$package\env\Scripts\python.exe" -Gxx "$env:MINGW_ROOT\bin\g++.exe"
```

`scripts/ktech/build-windows.ps1` 用锁获取四个源档，构建 zlib 1.3.1、libpng 1.6.56、ImageMagick 7.1.2-18（Q16 HDRI、zero-configuration、静态 PNG/zlib）和 ktools；`native/scml/build-windows.ps1` 用现有锁文件获取三个补丁所需的上游片段并构建采样器。Windows 专属修补只在临时构建副本中处理 GNU sed 生成的内嵌字符串与 libtool 归档命令截断，所有原始补丁仍按原字节校验后应用；产物路径经 `-ffile-prefix-map` 脱敏。`scripts/package/build-windows.ps1` 新建隔离环境、按[依赖锁](scripts/package/requirements-windows.txt)安装并运行 [归档验证](scripts/package/verify.py)，结果在 `$package\output\dst-toolbox-0.6.0.dev1-windows-x64.zip` 和 `$package\verify\verified.json`。

`test-windows.ps1` 编译原生测试替身并运行完整 CLI 套件（含独立的 Windows junction 与进程回收测试）。[qa_windows.py](scripts/package/qa_windows.py) 提供 31 次额外合成 QA 并测量纹理损失；[make_exchange.py](scripts/package/make_exchange.py) 用自制样例生成 Windows 侧跨端交换包。两者可分别用 `$package\env\Scripts\python.exe -B scripts/package/qa_windows.py $native\backend <new-report.json>` 和 `--cli <解压目录>\dst-toolbox\dst-toolbox.exe --output-root <new-dir>` 调用。跨端互换仍需在 macOS 上比对，不因 Windows 自身往返通过而视为完成。

## 用自制样例验证转换

继续在同一个 shell 内执行。源码入口通过绝对路径选择后端，归档入口自动检查随包清单。Python 安装入口也在 [pyproject.toml](pyproject.toml) 中，`assets` 额外依赖只包含 Pillow 和 defusedxml。安装 Python 包不会附带原生工具。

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
| TEX 和单页图集 | Pillow 与 ktech。XML 检查需 defusedxml，读取同目录的 TEX。UV 不确定时先查看候选，再用 `--uv-policy klei-half` 或 `edges`。默认 DXT5 和 mipmaps，`--compression rgba` 仍可能有预乘取整误差 |
| 换皮 | Pillow 与 ktech。编辑 `skin/` 中的 Symbol PNG，按 `build.json` 重建。保留原 `anim.bin`。图片尺寸或枢轴改变会影响显示，`--strict` 阻止有包围盒风险的重建 |
| PNG 加 JSON | Pillow 与 ktech。参照[独立 Symbol](examples/animation/swap_crystal.json)和[单层动画](examples/animation/crystal.json)。`pivot_px` 从左上边界向右、向下计像素，可在图外。帧时长为 `duration_ticks / fps` 秒，`facing` 省略时匹配全部方向 |
| SCML | 另需 defusedxml 和 klei-scml-stage，反编译还需 krane。读取 `data.project` 定位 SCML。`--strict` 仅交付 `data.status` 为 `verified` 的工程。核对采样帧和解码图像，仍须检查警告，无法保证恢复原始骨骼、曲线和事件 |

## 单独复测

```sh
python3 -I -S -B -m unittest discover -s tests -p test_cli.py
DST_TEST_BACKEND="$run/backend" "$run/env/bin/python" -B -m unittest discover -s tests
"$run/env/bin/python" -B scripts/ktech/check_atlas.py "$run"
```

最后一项利用构建目录内的 ktools 测试图集对照 135 个元素。仅运行 Python 套件时若缺少 `DST_TEST_BACKEND`，原生集成用例会跳过。旧脚本与 Rust 工程的检查见[仓库说明](../README.md)。
