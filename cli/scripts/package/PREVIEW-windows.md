# DST Toolbox · Windows x64 本地验证版

保留解压后的完整目录。内置 Python 和四个后端。需提前安装 x64 VC++ v14 运行库，本包不携带 VC DLL 或安装程序。

校验并解压后，在 64 位 Windows PowerShell 或 PowerShell 7 中执行随包的 `check-vc.ps1`。它只读检查系统目录的 `VCRUNTIME140.dll` 和 `VCRUNTIME140_1.dll`，要求 AMD64 且文件版本至少为本版验证基线 14.44.35211.0。退出码 0 表示预检通过，2 表示停止。若返回 `vc_missing` 或 `vc_outdated`，可按[微软官方指引](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist?view=msvc-170)安装或更新 x64 运行库后重试。脚本离线运行，不安装、不下载、不修改系统设置。若架构不符、无法读取或策略阻止脚本，停止并记录提示。无需安装编译器。

请先在归档所在目录核对 SHA256SUMS，再进入程序目录执行以下命令；目标文件和目录必须尚不存在。

```powershell
$zip = Get-ChildItem -Filter *.zip | Select-Object -First 1
$expected = ((Get-Content .\SHA256SUMS -Raw) -split '\s+')[0]
if ((Get-FileHash -LiteralPath $zip.FullName -Algorithm SHA256).Hash -ne $expected) { throw "Checksum mismatch" }
Expand-Archive -LiteralPath $zip.FullName -DestinationPath .
cd .\dst-toolbox
powershell.exe -NoProfile -NonInteractive -File .\check-vc.ps1
if ($LASTEXITCODE -ne 0) { throw "VC runtime check failed" }
.\dst-toolbox.exe --json --version
.\dst-toolbox.exe --json capabilities
.\dst-toolbox.exe --json doctor --for assets.audit
.\dst-toolbox.exe --json doctor --for assets.anim.unpack
$out = Join-Path ([IO.Path]::GetTempPath()) ("dst-toolbox-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $out | Out-Null
.\dst-toolbox.exe --json assets anim pack examples\scml\rig.scml --out "$out\rig.zip" --compression rgba
.\dst-toolbox.exe --json assets anim unpack "$out\rig.zip" --out "$out\edit" --strict
.\dst-toolbox.exe --json assets validate "$out\rig.zip"
.\dst-toolbox.exe --json selftest --out "$out\exchange"
```

跨端复测时使用同一修订的程序，在 Windows 上运行 `./dst-toolbox.exe --json selftest --compare <Mac 自检目录> --out <新目录>`，确认 `data.matched` 为 true 后将新目录完整传回 Mac 进行反向比对。仅使用可信自制样例。

成功检查的 `passed`、`warnings` 见 JSON；严格拆包应返回 `data.status` 为 `verified`。遇到 SmartScreen、杀毒软件或系统策略阻止运行，请记录系统版本和提示，保留隔离属性并停止测试。回退时改用原入口。

随包后端按 `manifest.json` 逐项检查，四个后端均为 x64 PE，只依赖 Windows 系统／UCRT DLL。显式 `--backend-root` 仅用于自行信任的外部后端。随包清单用于检查文件一致性，无法验证发布者身份。

仅供内部验证，未签名、未公证、未完成外发审核。`licenses/` 收录已取得的声明，组件清单和许可来源见 `licenses/components.json`，锁文件与补丁见 `licenses/inputs/`。Klei 采样器基于 ds_mod_tools 并有修改。ktech 和 krane 基于 ktools 8025732，应用了 mip 与低 Alpha 补丁，静态链接 ImageMagick 7.1.2-18、libpng 1.6.56 与 zlib 1.3.1。Rust 解析器依赖见 licenses/fullmoon-dst-Cargo.lock。Python、Pillow、defusedxml、PyYAML 与 PyInstaller 版本见清单。仅处理可信输入。请勿对外分发。
