# 离线专服测试 · 单 Master

[运行器](../scripts/tools/verify/run_dst_server.py) 需要 Python 3.10+ 标准库和已安装的 Steam AppID `343050` 专服。无需客户端、集群令牌、知识仓、Rust 或 Python 扩展。本轮在 Apple Silicon + Rosetta 2 上验通。Linux 和 Windows 已有候选路径与回收逻辑，尚未真机验收。

## 先跑一个原版对照

从工具箱根目录执行。把占位符换成安装根绝对路径。可在调用进程设置 `DST_SERVER_ROOT`，也可在已有的 `~/.dst-wiki/config.json` 中增加 `server_root`，后续就能省略该参数。

```text
python scripts/tools/verify/run_dst_server.py --server-root "<专服安装根绝对路径>" --lua "t.ok(TheWorld.ismastersim, 'master simulation')"
```

首次自动准备一份私有安装与无模组世界，再从复制的世界运行断言。建议预留至少一份安装加存档的空间。后续每轮只复制本轮模组与基础存档。需要测试地图、房间、初始资源或建世钩子时选 fresh。

```text
python scripts/tools/verify/run_dst_server.py --mod ./my_mod
python scripts/tools/verify/run_dst_server.py --mod ./base_mod --mod ./my_mod --config ./options.json --script ./checks.lua --keep failure
python scripts/tools/verify/run_dst_server.py --mod ./my_mod --world fresh --script ./world.lua
```

| 参数 | 约定 |
|---|---|
| `--server-root` | 显式绝对路径优先，之后为环境变量、用户配置。校验专服安装清单与可执行布局。不要传客户端或可执行文件 |
| `--work-root` | 专用绝对路径，之后为 `DST_SERVER_WORK_ROOT`、配置字段 `server_work_root`。默认在用户缓存目录的 `dst-server-test/runner-v1/`，macOS 为 Library/Caches，Linux 取 XDG_CACHE_HOME 或 ~/.cache，Windows 取 LOCALAPPDATA |
| `--mod DIR` | 重复提供每个本地模组和依赖。目录名作 ID，首字符用英文字母、数字或下划线，后续还允许点和连字符。要求 modinfo.lua，拒绝同名、嵌套与链接。加载顺序由引擎决定 |
| `--config FILE` | UTF-8 JSON，例如 `{"my_mod":{"capacity":12,"enabled_fx":false}}`。每项只用字符串、布尔或有限数。自动写隔离的 modoverrides 并逐项核对服务端读回值 |
| `--world cached\|fresh` | 默认 cached 核实读到模板快照。fresh 从空档启用模组，不用模板。两者都校验实际加载的模组，只有 fresh 覆盖新建世界 |
| `--lua CODE`、`--script FILE` | 互斥，UTF-8 最多 256 KiB，无任何脚本参数时只冒烟。文件参数相对调用者目录，复杂脚本优先用文件 |
| `--before FILE --after FILE` | 必须成对，不能与单段脚本参数混用。两份脚本均在启动前读取，各自遵守 256 KiB 和测试超时限制，共用总预算 |
| `--timeout SECONDS` | 默认总预算 300 秒，含等锁与准备。建世、读档、正常关服上限分别为 150、60、15 秒。强制回收和文件清理可能占用额外时间 |
| `--test-timeout SECONDS` | 从收到 BEGIN 起计的测试阶段墙钟预算，默认 20 秒，不能超过总预算剩余时间。两项超时均须为有限正数。测试 40 秒模拟计时可用 `--test-timeout 60 --timeout 300` |
| `--keep never\|failure\|always` | 默认清理。可保留本轮存档、模组配置与截短过滤的日志，位置见 artifacts。私有安装与基础模板跨轮复用，不受该参数影响 |

## 用例与证据

```lua
t.ok(ThePlayer == nil and #AllPlayers == 0, "empty world")
local actor = SpawnPrefab("wilson")
t.ok(actor ~= nil, "spawn")
t.wait(0, function()
    t.ok(actor:IsValid(), "next tick")
    t.ok(actor.components.inventory ~= nil, "inventory")
    t.ok(actor.components.combat ~= nil, "combat")
    t.ok(actor.components.debuffable ~= nil, "debuffable")
    actor:Remove()
    t.done()
end)
```

同步脚本至少调用一次 `t.ok(condition, name)` 或 `t.eq(actual, expected, name)`，成功返回自动完成。`t.shard` 为 Master。异步用 `t.wait(模拟秒数, 回调)`，0 为下一帧，同一时间只排一个，可在回调中继续排下一次。最后一个回调调用一次 `t.done()`。脚本出错、空断言、漏完成、超时均失败。自己直接排队的游戏任务不会延长测试。

冒烟只验证实际经过的加载与注册路径。检查指定 Prefab、配方、组件或状态图时，应对注册表、生成的实体和状态写正向断言。生成角色只证明服务端实体的行为。真实玩家、客户端 RPC、远端同步、UI、贴图、动画、键鼠、洞穴均未覆盖。单启不检查持久化。

## 同档二启

```text
python scripts/tools/verify/run_dst_server.py --mod ./my_mod --before before.lua --after after.lua
```

1. 首启可用 cached 或 fresh。before 必须断言一个可区分默认值的变更。成功才调用原版 `c_shutdown(true)`，等待保存回调关服。失败不继续二启。
2. 首进程须零退出。同 session 的快照编号必须超过发出关服命令前的最高编号，且新文件与 .meta 均非空。二启复用同一个集群、端口、模组副本和配置，重新核对加载日志、READY 快照和 session。读旧档、重建世界或加载证据缺失均失败。
3. after 在新进程中重新定位实体并断言值已恢复，结束用 `c_shutdown(false)`。两段各自至少一个断言，不共享 Lua 变量或运行期 GUID。关服时的序列化日志本身无法证明持久化。仅测试关服保存，不检查在线 `c_save()`、玩家重连或跨分片迁移。

`runs` 中 boot 0 为可选的原版制备，1 为 test 或 before，2 为 after。二启的 snapshot 应等于 world.saved，world.actual 描述首启。断言带 before／after 阶段，counts 合计两段。区分 before、save、reload、after 的失败，只有完整通过才从 not_checked 移除 save_load。不要拿首启成功代替二启结果。

## 读取结果

stdout 一行 JSON。调用方同时检查进程退出码、`report_version == 1` 与 `passed`。不要搜索日志中的 PASS。以下只列关键字段。

```json
{"report_version":1,"passed":false,"stage":"test","code":"assertion_failed","counts":{"assertions":1,"failed":1,"lua_errors":0},"assertions":[{"name":"capacity","passed":false,"expected":"12","actual":"8","at":"checks.lua:7"}]}
```

- 退出 0 表示内部探针、请求的断言、关服及清理完成。核对 world.actual、mods 和 not_checked 后再下结论。
- 退出 1 表示已观察到断言、配置、模组或 Lua 失败。先读 stage、code、detail、assertions、lua_errors，再看 log_tail。
- 退出 2 表示输入、环境、协议、超时或进程异常导致证据不足。无 JSON 也按未完成处理。不要由崩溃直接推定模组责任。
- runs 区分首次原版制备和正式测试。duration_s 包含排队时间，timings_s 分列等待、安装准备和各次启动到退出。counts 保留断言总数和失败总数，lua_errors 只记录首个错误块以避免重复栈刷屏，truncated 与 omitted 提示省略。server.buildid 只属于 343050，不能写进客户端 322330 使用的知识页版本。

## 隔离与故障恢复

只运行可信代码。离线模式下仍观察到引擎主动联网，严格断网须使用外部隔离环境。游戏端口绑定回环，按离线服允许区间选择并核对实际端口。不要将私有日志、存档或配置直接发布，过滤无法识别任意模组输出的敏感数据。

同一工作根独占排队。保留完整资源与私有 mods 的相对位置，禁止链接原 data，避免引擎切换工作目录后解析到原 mods。每轮使用独立存储根和随机密码，测试脚本只写到私有 mods，控制台用短命令触发。带随机标记的 READY、BEGIN、ASSERT、DONE 与异常事件由运行器校验。协议防止误判普通输出，不防恶意代码伪造。

缓存按平台、安装来源、专服 build、关键文件指纹及布局版本隔离。模板损坏时，先制备并核验替换模板，再将损坏的那份移至 `runner-v1/invalid-latest/`。每个工作根只轮换保留最近一份，旧版随机命名的隔离目录不自动清理。若遇 unclean_slot、dirty_mods 或无法确认进程已回收，先核对本轮进程，再选择空的工作根。不要对安装目录、玩家存档或其他任务执行清理。无任务运行时，可移走专用工作根下的 runner-v1，后续自动重建。

合成回归无需专服，执行 `python -m unittest discover -s scripts/tests/python -p test_dst_server.py`。
