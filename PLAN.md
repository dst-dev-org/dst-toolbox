# DST Toolbox 维护计划

最后更新于 2026-12-24。当前开放专服测试、美术 CLI 和只读查询接入。其他一般功能演进冻结，按明确任务补充必要检查或只读迁移预览。源码影响分析和自动语义迁移仍为后续候选。

本文件跟踪工具、契约、提取／索引、工程检查与类型库协作。内容扩库和 Skill 的 S01–S05 由对应仓维护。当前用法见 [README](README.md)，原工具边界见 [工具设计](docs/design.md)，执行规范见 [工程维护](references/project-maintenance.md)。

## 美术 CLI 专项

- [x] M0–M5 已归入 [cli/](cli/README.md)。版本 `0.6.0.dev1`，报告 v1。保留原有 `scripts/` 和独立 Skill 路径。仅纳入源码、构建脚本、补丁、锁文件、声明、测试与自制样例。
- [x] M6.1 macOS arm64 本机重建。候选树按锁获取源码，构建三个后端。196 组 mip 尺寸、91 项回归和 47 次归档调用通过。对照原预览版，10 个 ZIP 的 29 个成员、13 张 PNG 的解码像素一致。2 帧和 24 帧动画严格往返通过，换皮保留原 `anim.bin`，另核对 ktools 图集 135 个元素。结果限于测试样本，未验证游戏内显示或二进制逐字节复现。
- [x] 旧入口的 Wiki、源码索引和专服帮助检查通过。Rust 锁定构建通过，旧 Python 套件在 macOS 执行 332 项通过，跳过 Windows 跨盘用例。未启动真实专服。
- [x] A1–A8 美术扩展。动画预览、装备组合、调试标注、差异比较、ANIM/BILD 记录编辑、Build 组合、图集预览和批量静图转换已在 macOS arm64 通过 122 项回归和 65 次归档检查。复用 M6.1 原生后端。旧标签 `v0.6.0.dev1` 不含扩展，自动化按 `capabilities` 确认动作。
- [x] M6.2 Windows x64 旧基线（三后端）本机构建与回归。以锁源和现有补丁构建 klei-scml-stage、ktech、krane（WinLibs MinGW-w64 GCC 15.2.0 UCRT；ImageMagick 7.1.2-18、libpng 1.6.56、zlib 1.3.1 静态链接），通过 196 组 mip 尺寸、95 项回归（含 Windows junction 与进程树回收专项）、47 次隔离归档调用、31 次额外 QA、135 个上游图集元素和 2／24 帧 SCML 严格往返；换皮保留原 anim.bin 字节。中文、空格、逗号路径、目标拒绝覆盖及缺件／损坏／超时诊断均已实测。
- [ ] M6.2 集成验收。统一四后端构建、引用检查、只读查询和自检。Windows x64 须在同一修订重新编译、执行完整套件，并与 macOS arm64 双向交换 selftest 样例。另验干净主机、客户端显示及[对外发行条件](NOTICE)。
- [x] A9–A12 已在本机实现[引用检查、目录检索](cli/README.md#模组资源检查与检索)、[图片预设和动画编辑](cli/README.md#图片预处理与动画编辑)。新增 fullmoon-dst 后端，仅静态解析 Lua。新包由四个后端构建，196 组 mip、133 项回归、78 次归档检查通过。自制样例在源码与目录包之间双向自检通过，跨设备仍待 M6.2。
- [x] M7.1–3 已接入 [wiki read/search 与 source query](cli/README.md#只读-wiki-与源码查询)，保留旧脚本、原报告和原退出状态。回归覆盖缺页、索引过期与只读行为。普通 Skill 安装不依赖工具箱。
- [ ] M7.4 起另排提取、建索引、校验、专服与维护入口。逐项核对写入范围与旧入口兼容性。

## 专服测试专项

- [x] 2026-12-12 单 Master 首版。macOS Apple Silicon + Rosetta 2 验证私有安装、无模组模板、全新建世、配置与跨帧断言。详见[专服测试](references/server-test.md)。此次解封仅限专服测试，其余基线不变。
- [ ] Linux、Windows 真机验证进程回收、管道与资源布局。继续测量热启动耗时。
- [x] 2026-12-12 单 Master 同档二启。已验证模板和全新建世的保存退出、同会话新快照读回及故意漏存字段的失败定位。合成测试另覆盖未落盘、回退旧档、误建世与阶段失败。
- [ ] 后续按需评估洞穴互联。在线保存与真实玩家重连尚未验证。

## 已交付基线

- [x] W01：契约 1.0.0 区分 facts／candidates／reviews／resolved，保留版本、原字节区间／哈希、条件、未知／冲突和覆盖；Schema 与两份参考 bundle 通过结构／证据检查。
- [x] W02：5 个独立 Lua 输入与 8 个真实源码试点的人工基准；116/116 必要结构预期通过，不作为全库语义金标准。
- [x] W03：Lua 5.1／Full Moon 最小提取与有限定义／引用索引；LF／CRLF、trivia／WARNING、诊断与三态 resolution 已检视。4,030 个 Lua 中 complete 2,479／partial 1,549／failed 2，.po 排除。详见 [提取验收](docs/reports/w03/acceptance.md)。
- [x] W04：finiteuses／equippable 两份声明与 176 条正式 reviews 完成局部源码及 LuaLS 检查；固定 fork 版本可复现，详见 [类型试点验收](docs/reports/w04/acceptance.md)。不表示全 lsp-dst 已修正或游戏已测。
- [x] W05 工具部分：人工导航校验、可重建知识缓存、有限候选和真实章节读取；大小／标签／唯一登记／Top 30 与 stale／歧义／截断检查，见 [检索验收](docs/reports/w05/retrieval.md)。
- [x] 四仓迁移：原 scripts 布局与字节 fixtures 保留；知识／源码明确传参，生产页面格式通过 --format 指定。锁定 Cargo debug 构建和 134 项 Python 检查已通过（迁移时记录，非本轮重新执行）。

## 类型库现状

现行 pin 以 [lsp-dst.json](scripts/vendor/lsp-dst.json) 为准，正式覆盖以独立 fork 的 reviews/coverage.json 为准。当前只逐项核验 finiteuses／equippable，snapshot 为 dst-steam-25643519；其余上游声明仍是候选。全库 luals_checked 和 runtime_tested 均为 false。全库精审不作为 Skill 或知识扩库的前置，使用未核验类型时回查源码。

## 维护与分发

- [x] 2026-11-08 查名脚本接入知识仓两列 CSV，可单查或与 PO 合用。运行时清单对账增加精确的文件／注册筛选、快照匹配状态和 PO SHA-256，完整清单与名称表仍独立生成。26474873 同版全量及 B04-R 五个文件的定向对账已实跑。查名 8 项、覆盖 24 项回归通过。

- [x] 2026-11-08 将 [Prefab 注册表导出模组](scripts/tools/source/dst-prefab-export/README.md) 纳入工具箱。实测 Steam build 26474873 的导出含 8,053 个原版注册和 1 个模组资产标记，覆盖本机 `PREFABFILES` 全部 1,556 个文件。新增 `prepare_prefab_catalog.py` 处理 Klei 文件头，生成两列 CSV 和覆盖输入，可选输出译名差异、按加载文件对账及别名冲突。2,713 个同名键值与字节相同的简中 PO 一致。知识仓当前仍是 26335394，覆盖结果供跨版本分诊。模组修正实际世界名元数据并通过 Lua 5.1 语法检查，修订版待游戏内复验。

- [x] 2026-11-07 新增只读 Prefab 译名定位 `inspect_prefab_names.py`。按所选页的候选注册名或显式显示键查简中译文与物理行号，也可比对已核实的显示名。支持多页按页绑定名称证据、保存报告及基于同一快照的复审复用。六个定向回归及实际双页复审通过。用法见 [Wiki 校验工具](references/wiki-validation.md#prefab-译名定位)。

- [x] 2026-11-04 新增只读 `verify_page_coverage.py`：默认 `--scope prefab` 只报 Prefab 页的返回链、confirmed 别名归属与注册缺口；索引预算、非 Prefab 返回链、短语别名需 `--scope all`。支持 `--registrations` 清单、`--changed` 变更范围、`--fail-on` 分级、`--severity/--code/--page` 定向详情与 `--missing-scope`。24 项合成测试通过（含 confirmed 精确匹配、组件／归档页不算覆盖、HTML 注释不提供返回链、changed 冲突任一归属页保留）；全库 1096 页 validation／navigation 通过；说明见 references/wiki-validation.md，未改 K/wiki、未提交。

- [x] 2026-10-30 Wiki 引用／章节检视修复：链接校验纳入 .po、明确 skipped_unsupported，source_encodings 按文件报告编码与引用次数，legacy 回退为 info、二进制特征才 warning；wiki_text 共用物理分行与 normalize_anchor，页面／缓存／read 坐标一致，空 anchor 拒绝、重名歧义与后缀精确读取保留。Lua 引用迁移显式保持 .lua 范围。新增 12 项回归；discover 245 项为 244 通过＋1 跨盘目录权限受限跳过（未改断言），948 页格式／导航、20,525 引用 strict、5,294 来源比较通过；query_wiki 既有归一化改动一并补记，未提交或推送。完整记录在知识仓 docs/reports/w05/source-citation-review-20261030.md。

- [x] 2026-10-25 按用户要求支持源码知识页分档预算：validate_page 从 Skill 格式文件的独立四列表读取 size_class，保留旧式基础表及未标注页的标准预算；非法值／错误类别／坏策略拒用。Wiki 索引构建复用解析结果，章节查询保留原输出预算；旧页面／缓存格式不迁移。页面及 Wiki 共 52 项回归通过（19＋33，无跳过），覆盖 UTF-8／行数边界、CLI、策略兼容与复杂页索引／局部读取，测试临时知识库自动清理；未改正式知识页、源码、基线或正式缓存。阈值仍只在知识 Skill 的页面格式维护。

- [x] 2026-10-25 整理校验说明权威来源：新增 references/wiki-validation.md（页面／导航、源码链接、Lua 示例）与 references/source-baseline.md（范围、缓存、输出、record），承接 Skill 与 README 的详细工具说明；README 留导航，迁移工具沿用原说明。仅文档整理，脚本实现、参数、Schema 与产物格式未变。

- [x] 2026-10-25 调整调用边界：知识 Skill 已取消会话首次读写的默认哈希检查；普通查询不比较版本／哈希、不触发哈希缓存写入。源码哈希脚本本身和缓存实现不变，仅供明确维护／检查任务使用，局部任务传选中页；设计同步。下方早期“首次读写前调用”条目保留为当时实现记录，不作为当前使用规则。

- [x] 2026-10-25 测试口径及块注释修正：加入 Lua 长注释／字符串状态识别与两项新回归。当前套件在本机 Windows unrestricted 工具进程、PowerShell 7.6.5／Python 3.14.3 下分别实测：默认 47 通过＋1 可选跳过（新模块 23＋1）；进程内显式设置 DST_TEST_CODEX_BINARY 为现有原生 codex.exe 后 48 全执行通过（新模块 24）。历史 46／22 是此前已配置环境的结果。未声称 DSH sandbox 下默认命令可复现；临时目录 ACL 拒绝属于环境失败，TMPDIR 处理与可选集成命令见迁移预览说明。

- [x] 2026-10-25 修复后验收：当次 Windows 本机 PowerShell 7.6.5／Python 3.14.3 进程显式设置 `DST_TEST_CODEX_BINARY` 指向已有原生 codex.exe，46 项均实际执行通过；同版默认命令为 45 通过＋1 可选跳过；同一真实三页 85 引用现为 67 处位置沿用、17 处提议、1 处 socketable/constants 区间外上下文不足待判断，不应用补丁。CRLF boatdrag 30 引用保留 2 处行号建议，但 include-patch 返回 patch-line-endings 且不输出该页补丁；四页原字节保持不变。

- [x] 2026-10-25 迁移预览检视修复：引用区间外两侧须有相同上下文且至少一行有效内容，不把 A 删除／B 重现的唯一片段直接迁移；上下文不足转 review。CRLF／BOM／缺末尾换行页保留建议但拒绝文本补丁；补丁改为相对 patch_root（知识根）路径。当次在上述已配置补丁器的 Windows 本机环境为 22 项实际执行通过（含逐字节应用检查）；该版默认命令为 21 通过＋1 可选跳过，不将 Ran 总数当通过数。早期 85 引用／18 提议为修复前试点记录，不作为新匹配策略的当前结果。

- [x] 2026-10-25 按版本修补试点固化只读 `plan_source_link_updates.py`：显式旧新快照与所选页，完整相同区间／唯一上下文才给迁移预览，行为变化／重复块／旧错误定向返回；默认有限 JSON，显式可取 apply_patch，绝不写页面、元数据、源码或基线。16 项合成回归通过；真实待修 bedazzler／sewing／socketable 三页 85 引用，67 处位置沿用、18 处迁移提议，无机械待判断项，页面哈希保持；仅验证机械可用性，不批准语义或页面升版。说明见 [迁移预览](references/source-link-migration.md)。

- [x] 2026-10-14 兼容知识 Skill 新增 mechanism 类型：校验分类、知识 inventory／章节读取与 CLI --type 同步；类型筛选复用校验映射，42 项页面／Wiki 检查通过，新增覆盖子主题登记／错类拒用、stale 与 Prefab 关系不充当叶级登记／不跟读。未改 Schema、提取、reviews 或缓存格式，冻结范围保持。
- [x] 2026-10-17 按用户请求新增独立 `validate_source_links.py`：本地 Lua 链接文件可读／行号区间检查，空行／结构行警告、有限上下文与问题数、可选严格退出；仅 Python 标准库。16 项合成测试覆盖 LF／CRLF／BOM、历史链接、路径、区间、误报边界、输出截断与只读性；当前 71 页／1,890 处引用实跑 0 错误、17 警告（8 空行／9 结构行），默认退出 0、严格退出 1，218 个输入哈希保持。报告在知识根忽略目录 `output/source-links-20261017/`；警告待语义审阅，未修改知识页、源码、Skill 或现有校验器。
- [x] 2026-10-17 按检视补源码链接检查：终点空行独立警告、单行不重复，raw 外链接提示但继续核对；HTML 注释过滤保留 Wiki 物理行号，缩进代码仍检查并明确解析限制。新增有限问题页汇总及 current BUILD.txt 背景记录，不增加终点 end 警告或版本匹配结论。24 项针对性测试通过，全库复跑仍为 71 页／1,890 引用、0 错误／17 警告（9 个问题页），默认／严格退出码保持 0／1，218 个输入哈希保持，测试临时目录无残留；新增报告保存在 `output/source-links-review-20261017/`，初版报告保留。
- [x] 2026-10-24 按用户请求新增独立 `validate_source_hashes.py`，并按检视意见修正：基线集中存于知识仓 `wiki/source-baseline.json`（进 Git），页面 frontmatter 不含哈希以省 AI 读取 token；`status: archived` 页留原路径、不参与对比和清单。`check` 供会话开始调用且对受管文件只读：距上次干净检查不足 24 小时、BUILD 与快照指纹（路径／大小／mtime）未变直接跳过，缓存在知识根 `output/`；全量输出真变化、源码删除、仅行尾差异、未登记页、陈旧清单项与全库失配率，清单损坏明确报错。`record` 默认 dry-run，`--write` 传页面路径只刷新这些页条目（未复核页基线原样保留），不传路径才是显式全量重建；全量保留缺源码页旧条目并剥离遗留 frontmatter 块，幂等可重跑。15 项合成测试通过（既有 101 项套件中 PyYAML 相关失败为环境缺依赖，与本工具无关）；345 页 2,516 个文件引用记录与复检一致（2516／2516，二连跑命中缓存），页面字节与迁移前完全一致，报告在知识根 `output/source-hashes-20261024/`。检测不依赖历史快照；语义差异仍由 git diff 与人工审阅，知识 Skill 的 SKILL.md／ingest／版本维护／校验文档同批更新。由 Skill 在工具与解释器可用时于会话首次读写前调用，工具自身不挂接查询命令。
- [x] 2026-10-24 追加修正哈希基线的缓存与写入边界：缓存绑定知识页集合／字节及清单内容，损坏清单不命中缓存且禁止局部写入；清单顶层、页面条目、sources、files 和哈希结构异常均明确报告，坏缓存退回实检。归档转换不报页面消失，局部 record 可移除该页基线；格式错误阻止全部写入。新增 7 项回归，共 22 项通过，Skill 格式校验通过；同步 README、设计及 Skill 调用摘要。仅使用隔离临时输入，未改真实知识页／基线、未重建缓存或更新游戏快照。
- [x] 2026-10-24 首次真实跨版本验收（游戏 25643519→26148036）后按检视强化哈希基线：引用路径按快照大小写精确匹配，宽容文件系统上的大小写漂移单列 `case_mismatch`（真实库抓出 SGbeefalo.lua 两处错误大小写引用），record 拒绝把错误大小写写进清单；页 sources 变更从真变化中单列并不计入失配率；check 新增完整受影响页队列（每页各类计数，不受 --max-items 限制）作为版本维护工作清单。git diff --no-index 独立对账与工具判定完全一致（318 页／1043 真变化／59 增／5 删）。新增 2 项平台分支测试，共 24 项通过；同步 README、设计。归档旧快照与解压新 build 由 setup_raw.ps1 完成，raw 不入 Git。
- [x] 2026-10-25 第四轮检视修正：检查缓存绑定检查器规则版本（RULE_VERSION，写缓存时记录、命中校验时比对），升级检查语义（如新增 case_mismatch）后旧干净缓存自动失效重检，杜绝升级后旧缓存误报通过；新增回归测试共 25 项通过，README 缓存条件同步。
- [x] 2026-10-30 `validate_source_links.py` 编码契约与物理分行：源码按字节读取，utf-8-sig 失败回退 latin-1（锚点检查只需行结构），修复游戏源 easing.lua 等 latin-1 版权字符触发的 `source-read` 误报；源码与页面分行统一改为物理 CR／LF（新增 `physical_lines`，尾随换行语义与 splitlines 一致），避免 latin-1 回退后 0x85（U+0085）等 Unicode 分隔符被 `str.splitlines()` 当换行造成行号漂移；契约写入模块 docstring。`test_source_links.py` 旧“非法 UTF-8 报错”用例改为回退预期，新增 0x85／U+2028 双侧行号回归，25 项通过；检查仍只读，raw 未改，冰箱 FX 批 7 文件 163 处引用 strict 复验 0 错 0 警。

- [ ] 真实任务发现阻塞后才进行最小修复及相关回归；没有缺口时保持基线，不重复全量提取。
- [ ] 知识 Skill 的轻量 helper 变化时用现有同步工具更新开发 Skill 的副本／哈希；这是现有维护功能，不增加安装时依赖。
- [ ] 正式发行版本和发布渠道另行确定。Git 上的开发版本仅供源码协作。

## 暂缓候选

- [ ] W06 工具部分：新源码／注解版本的证据影响、失效提示和增量核验；覆盖方法变化、锚点移动、删除、冲突与人工补充保留。当前工具哈希检查不等于自动语义迁移。
- [ ] 精简工程 JSON 的 key／记录选择和输出评估：只在真实检索不足时扩展；版本、覆盖、歧义、截断／stale 必须保留。现有索引按有限记录查询，单行 JSON 不能当短输入。
- [ ] 全库类型精审与 LuaLS／运行覆盖、类型库正式 release／安装分发：独立需求驱动，formal reviews 仍维护在 fork，不在本仓复制。
- [ ] codegraph、复杂跨文件推断、向量检索及自动同步：轻量定位确有不足且有收益证据时再评估。

完整 AST 默认不落盘；facts／索引在知识根 output 重建，游戏源码、个人配置、完整 fork checkout 和构建／全量缓存不提交。旧报告保留历史路径，解释见 [报告说明](docs/reports/README.md)。
