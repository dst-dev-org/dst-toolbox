# DST Toolbox · macOS arm64 本地验证版

保留解压后的完整目录。请先在归档所在目录运行 `shasum -a 256 -c SHA256SUMS`。进入程序目录执行以下命令，目标文件和目录必须尚不存在。

```sh
./dst-toolbox --json --version
./dst-toolbox --json doctor --for assets.anim.unpack
out="$(mktemp -d)"
./dst-toolbox --json capabilities
./dst-toolbox --json selftest --out "$out/exchange"
./dst-toolbox --json assets image examples/scml/art/body.png --preset inventory --out "$out/icon.png"
./dst-toolbox --json assets anim pack examples/scml/rig.scml --out "$out/rig.zip" --compression rgba
./dst-toolbox --json assets anim unpack "$out/rig.zip" --out "$out/edit" --strict
./dst-toolbox --json assets validate "$out/rig.zip"
./dst-toolbox --json assets anim render "$out/rig.zip" --bank demo_bank --animation swing --facing right --frame 12 --out "$out/frame.png"
./dst-toolbox --json assets anim render "$out/rig.zip" --bank demo_bank --animation swing --facing right --out "$out/swing.gif"
./dst-toolbox --json assets anim render "$out/rig.zip" --sheet --out "$out/actions.png"
./dst-toolbox --json assets binary export "$out/rig.zip" --kind anim --out "$out/motion.json"
./dst-toolbox --json assets binary import "$out/motion.json" --base "$out/rig.zip" --out "$out/back.zip"
./dst-toolbox --json assets anim diff "$out/rig.zip" "$out/back.zip" --out "$out/comparison"
./dst-toolbox --json assets build split "$out/rig.zip" --symbol body --out "$out/body.zip"
./dst-toolbox --json assets atlas pack examples/scml/art --name icons --out "$out/atlas"
./dst-toolbox --json assets atlas preview "$out/atlas/icons.xml" --out "$out/preview.png"
./dst-toolbox --json assets batch examples/scml/art --to tex --out "$out/pages"
```

交换测试时，把整个 exchange 目录复制到另一台使用相同修订的机器，执行 `./dst-toolbox --json selftest --compare <收到的目录> --out <新的目录>`。检查 `data.matched`，然后将新目录传回原机反向复核。仅使用可信自检样本。

- 用 `assets catalog <资源目录> --query <关键词>` 查找动作和 Symbol。`assets audit <模组目录>` 随包调用 Full Moon，只检查静态引用。动态值、外部资源与未用候选需要人工核对。
- 用 `wiki read <页面#锚点> --knowledge-root <绝对路径>`、`wiki search <关键词> --knowledge-root <绝对路径>` 和 `source query definition <标识符> --snapshot-root <快照目录> --source-root <对应脚本目录>` 只读查询。索引缺失或过期会提示，程序不会创建索引。
- 检查 `passed` 和 `warnings`，严格拆包应返回 data.status 为 verified。遇到系统阻止运行，请记录系统版本和提示，保留隔离属性并停止测试。回退时改用原入口。

随包后端按 manifest.json 逐项检查。显式 --backend-root 只用于自行信任的外部后端。随包清单用于检查文件一致性，无法验证发布者身份。

仅供内部验证，未使用 Developer ID，未公证，未完成外发审核。licenses/ 收录已取得的声明，组件清单和许可来源见 `licenses/components.json`，锁文件与补丁见 `licenses/inputs/`。Klei 采样器基于 ds_mod_tools 并有修改。ktech 和 krane 基于 ktools 8025732，应用了 mip 与低 Alpha 补丁，静态链接 ImageMagick 7.1.2-18 和 libpng 1.6.56。Rust 解析器 fullmoon-dst 使用仓库锁定的 full_moon，依赖版本见 licenses/fullmoon-dst-Cargo.lock。Python、Pillow、defusedxml、PyYAML 与 PyInstaller 版本见清单。仅处理可信输入。请勿对外分发。
