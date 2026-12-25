# DST Toolbox · 对应源码

供核对和重建指定提交的本地候选。源码包不表示审核通过或已经发布。项目许可见 `project/LICENSE`、`project/NOTICE` 和 `project/cli/licenses/`，第三方文件按各自原许可使用。

- `sources.json` 绑定 Git 修订、树与文件 SHA-256。`project/` 保留该提交完整文件、模式、修改说明、补丁及两端构建脚本。
- `native/` 含 ktools、ImageMagick、libpng、zlib 的未打补丁源码。`scml/upstream/` 保留 Klei 采样器、TinyXML 和 [SCMLpp MIT 解析器](https://github.com/qaze/scml-pp/tree/57d49584d7d4b3687ef27154fe6d9df1321ee721)。已移除旧 MSVC 兼容分支和未用渲染器。原始来源和过滤摘要见 `project/cli/native/scml/` 下的 `upstream.lock.json`、`upstream.sha256` 和 `filtered.sha256`。CMake 只在构建副本应用补丁。首次切换时请取消旧 `DST_SCML_UPSTREAM` 缓存，运行 `python3 -B cli/native/scml/fetch.py "$inputs/scml/upstream"` 准备空缺的目录。
- Pillow 13.0.0 使用 zlib-ng 2.3.3。Windows CPython 3.13 与 ktools 分别使用 zlib 1.3.2 和 1.3.1。CPython 引入的第三方声明另见 `project/cli/licenses/CPython-incorporated.txt`。
- `cargo/` 按 Cargo.lock 包含所有锁定的 .crate。含 MPL-2.0 的 full_moon 和 full_moon_derive 源码，可按 tar.gz 解包。
- `python/` 和 `sdist/` 提供两版 CPython、对应 python-build-standalone 构建配方、libyaml、Pillow、PyYAML、defusedxml、PyInstaller 和运行钩子来源。另附构建参考用的 OpenSSL、libffi、xz、bzip2、mpdecimal、SQLite、zlib-ng 和 Windows 的 zlib。Windows libffi 3.4.2 按 PBS 20260728 的 [build_libffi](https://github.com/astral-sh/python-build-standalone/blob/20260728/cpython-windows/build.py#L984-L1009) 取克隆后检出的 `16fad485`，验包时核对配方、修订和许可原文。Windows CPython 自带的 Expat 见 Modules/expat。原始 URL、摘要和清理后 tar 摘要见 `project/cli/scripts/package/corresponding/sources.lock.json`。清理范围包括第三方图像、部分测试和示例、预编译程序、嵌套二进制包及链接。归档是源码参考，不能直接当作原版发行包安装。工具链、系统库、外部 VC 运行库、Python 二进制和 wheels 需另备。

## 维护者打包与验包

使用同提交干净 Git 检出及 Python 3.13，从仓根运行。两个输入目录只需按 sources.lock.json 的 cache、path 备好指定文件，ktools 另传原始 tar.gz。inputs 下另放 `cargo/*.crate` 和 `scml/upstream/`，后者接受原锁或过滤后的精确文件集。输出在仓外，目标必须尚不存在。

```sh
python3 -B cli/scripts/package/corresponding_source.py create --inputs "$inputs" --supplement "$supplement" --ktools "$ktools" --output "$out"
python3 -B cli/scripts/package/corresponding_source.py verify "$out"
```

接收方可在独立可信的同提交检出执行 verify，无需输入缓存。核对下载页摘要及来源后再解压。注意换行转换或不保留 Unix 文件模式的解压器。

## 从源码包重建

完整打包和验收沿用 `project/cli/README.md` 及 `project/cli/scripts/package/build-*`。在原样解压的 project/cli 目录运行，可联网取回原锁定输入。完整验收包含上游图集样本检查，相关素材不随源码包分发。

仅用随附原生源码重建四个后端时，从解压根目录运行以下命令。先按 CLI 说明准备编译器、锁定 Rust 工具链、Python 3.13 及对应平台 requirements 文件中的依赖。工作目录为解压目录以外的新绝对路径，不含空白和逗号。prepare.py 创建一次性副本，校验源码、重新压缩随附原生 tar，只对副本更新这四份压缩包的构建摘要，并准备离线 Cargo 目录。不要把副本用作正式打包或验收输入。

macOS arm64（PYTHON 指向已有虚拟环境的 python，CMake、pkg-config 可用）：

```sh
"$PYTHON" -B project/cli/scripts/package/corresponding/prepare.py "$work"
export DST_SOURCE_CACHE="$work/native" DST_SCML_UPSTREAM="$work/scml/upstream"
export CARGO_HOME="$work/cargo" CARGO_NET_OFFLINE=true
export CMAKE="${CMAKE:-cmake}" MACOSX_DEPLOYMENT_TARGET=11.0
SDKROOT="$(xcrun --show-sdk-path)" && export SDKROOT
mkdir "$work/backend" "$work/tmp"
ln -s "$(dirname "$(dirname "$PYTHON")")" "$work/env"
cd "$work/project/cli"
bash scripts/ktech/build-macos.sh "$work"
bash native/scml/build-macos.sh "$work"
"$PYTHON" -B scripts/package/build_fullmoon.py "$work"
"$PYTHON" -B bin/dst-toolbox --json --backend-root "$work/backend" selftest
```

Windows x64（PowerShell 7，$python 指向已有虚拟环境的 python.exe，按 CLI 说明配置 MinGW、Git Bash、CMake 和 Ninja）：

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
& $python -B project/cli/scripts/package/corresponding/prepare.py $work
$env:DST_SOURCE_CACHE = "$work/native"
$env:DST_SCML_UPSTREAM = "$work/scml/upstream"
$env:CARGO_HOME = "$work/cargo"
$env:CARGO_NET_OFFLINE = "true"
Set-Location "$work/project/cli"
./scripts/ktech/build-windows.ps1 -Run $work -Python $python
./native/scml/build-windows.ps1 -Run $work -Python $python
& $python -B scripts/package/build_fullmoon.py $work
& $python -B bin/dst-toolbox --json --backend-root "$work/backend" selftest
```

只在新终端中设置这些临时变量。源码重建检查不代替正式归档验收、实际发布物审查或异机测试。
