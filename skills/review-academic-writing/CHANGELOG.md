# 变更说明

## 0.22.0（2026-12-12）

- **读者派发脚本可以发送图片，新增 `visual` 子命令。** 之后要做的版面检查需要让模型看稿件渲染出来的页面。以前 `dispatch_reader.py` 在三种运行方式下都只发文字。这次只加发图的能力和一个通用子命令，版面检查本身不在这次改动里。
  - **三种运行方式的 `call` 多了一个可选参数 `images`（图片路径列表）。** 不带图片时，三种运行方式的行为和以前一样：命令行、请求体、写出的文件都不变，只有来源记录多了一个空的 `images` 列表。原有测试一条没改，全部通过。
  - **`claude`：** 带图片时，命令行用 `--input-format stream-json --output-format stream-json --verbose` 代替 `--output-format json`，标准输入是一行 JSON：一条用户消息，内容先是文字块，再按顺序每张图片一个 base64 图片块。输出按行解析，取 `type` 为 `result` 的事件当作信封（按类型找，不按位置）。`<label>.cli.json` 是这个事件，另加 `stream_events`，只记其余事件的 `type` 和 `subtype`，不记正文。没有 result 事件、`is_error` 为真、`subtype` 不是 `success`、或结果文字里有 `Image could not be processed`（命令行以此表示模型没看到图片），都算调用失败，和退出码非零一样进入纠错。
  - **`codex`：** 每张图片加一个 `-i FILE`，放在固定参数之后、其他选项之前；命令行结尾由 `-` 改成 `-- -`。`codex exec` 的 `--image` 可以接任意多个文件，不加 `--` 的话，表示“从标准输入读提示”的 `-` 会被当成又一张图片。
  - **`http`：** 用户消息的 `content` 变成列表：一个 `text` 部分，再每张图片一个 `image_url` 部分，地址是 `data:<媒体类型>;base64,<数据>`。控制标记的替换只作用于文字部分。`server/llm.py` 的编辑运行时覆盖了三个参数的 `request_body`，所以第四个参数只在有图片时才传，服务器那条线不受影响。
  - **图片的检查：** 媒体类型看文件开头的字节，不看文件名，只收 PNG、JPEG、GIF、WebP。一次调用最多 20 张，每张最大 10 MB。类型不对、超过大小、读不了、超过张数，都在调用之前拒绝，报错里写明限制。
  - **来源记录：** 每次调用的 `<label>.provenance.json` 多一个 `images` 列表，每张图片记 `path`、`sha256`、`bytes`、`media_type`；没有图片时是空列表。图片不复制到事件目录。`<label>.prompt.txt` 和 `prompt_sha256` 仍然只是文字提示。纠错时重发同样的图片。
  - **新增 `dispatch_reader.py visual --events DIR --prompt-file PROMPT.txt --packet PACKET.json --image FILE [FILE ...] --out ANSWER.json [--label L] [--require KEY ...] [--schema SCHEMA.json]`：** 发送提示文件、空行、读者包，再加图片。回答必须是一个 JSON 对象，并且含有 `--require` 列出的每个键；缺键、不是 JSON、或输入只有拉丁字母文字而回答用了别的语言，都按其他子命令的办法纠错，最多两次。通过后写入 `--out`，文件已存在时在调用之前拒绝。`--schema` 的传法和 `challenge` 一样，只有配置了 `json_schema` 的 http 运行方式会发出去。默认标签 `V01`。系统提示新增 `visual` 角色：仔细看图，只根据图片和读者包里看得到的内容回答。
  - **测试：** 包内 416 个（原 397 个，新增 19 个；没有 spaCy 时 `OK (skipped=1)`），在 Python 3.15 和 `/usr/bin/python3`（3.9.6）上都通过；`evals/tests` 16 个在 3.15 上通过。测试用的 PNG 在测试里用 `zlib` 和 `struct` 生成，仓库里没有加二进制文件。三个读者脚本单独复制出去后 `visual` 也能跑，有一条测试覆盖。
  - **哪些对着真实服务验证过，哪些没有：** `claude` 的发图形式在 2026-12-12 用一次真实调用核对过（模型看到了图片，输出流里有上面说的 result 事件），代码按那次观察到的格式写。合入的代码之后又对真实的 `claude` 跑了一次 `visual`（同一天，`claude-opus-5-5`，一张测试图）：回答被接受并写入 `--out`，回执里记下了图片的 sha256 和模型名。`codex` 的 `-i` 和 `-- -` 只依据 `codex exec --help` 的说明，`http` 的 `image_url` 形式只依据通用的接口约定；两者都只对着测试替身跑过，没有对真实的 `codex` 命令或真实端点验证。
- **仓库迁到 `rka-project` 组织。** 2026-12-12 起仓库地址是 `https://github.com/rka-project/review-academic-writing`，旧地址自动跳转。安装说明和 `plugin.json` 里的地址已改。市场名仍是 `infinitywings`，所以已安装的插件标识 `review-academic-writing@infinitywings` 不变。
- **三档深度：快速、标准、深入，默认快速（改造计划 R5）。** 以前每次评审都做全套：每条保留的问题都写改稿并做保真审计，再加一轮遮罩阅读。现在分三档，由使用者在开始前选定，报告里写明用的是哪一档、没做什么。日志 schema 仍是 7，0.21.0 写出的日志和评审照旧通过。
  - **三档各做什么。** 快速（`quick`，默认）：阅读笔记和编辑检查；每节末尾一个前缀读者；独立质疑；决定；修改只记做法，不写改稿，不做保真审计；不做遮罩阅读。标准（`standard`）：在快速的基础上，为每条接受的问题写改稿，并逐条做保真审计。深入（`deep`）：在标准的基础上加一轮带回忆题的遮罩阅读，读者意见不一致的地方加分支提问。
  - **深度记在最终评审里，不记在范围记录里。** `corrected-run` 逐字节复制开始回执，深度写在那里的话以后就升不了档。要把做完的评审升档，开一个更正运行：升到标准用 `review_steps.py corrected-run --restart-at repairs`，升到深入用 `--restart-at reconcile`（要补回忆题时用 `--restart-at checks`）。
  - **`review_steps.py`：** 新增常量 `DEPTHS`（每一档省去什么）、`derived_depth(notes)` 和 `check_depth(review, notes)`。`derived_depth`：reconcile 里记录了 `masked-sequential` 检查点就是 `deep`；否则有修改带 `proposed_wording` 或 `audit_path` 就是 `standard`；否则是 `quick`。`check_depth`：`quick` 不能有带改稿的修改，也不能有遮罩检查点；`standard` 不能有遮罩检查点；`deep` 必须有遮罩检查点；拒绝时写明记录支持哪一档。`check-final` 在评审带 `depth` 字段时检查，不带这个字段的评审（0.21.0 写出的）照旧通过。
  - **`notes_build.py review`：** 生成的评审一定带 `depth`。片段给了就用片段的，没给就用 `derived_depth` 的结果，生成时就按 `check_depth` 检查。
  - **新增 `notes_build.py repairs --no-wording`：** 用于快速档。每条 `edit` 类修改的 `proposed_wording` 记为 null；片段没给 `wording_withheld_reason` 时填入固定的一句（`Not written: this is a quick review. A standard review adds the wording and its fidelity audit.`）。不读 `--audits` 和 `--compare`。片段里给了 `proposed_wording` 的条目会被拒绝，并指出是哪条候选。
  - **新增 `notes_build.py section-ends --journal J --index I --out FRAGMENT.json [--max-level N] [--mode fresh-prefix|bounded-request]`：** 生成固定的前缀检查点计划，写成一个 checks 片段。范围内每一节的最后一个正文块（文字或表格）各一个条目，编号 `S01`、`S02`……，锚点引文取该块结尾的若干词，保证在块内只出现一次，`reason` 写明是哪一节的结尾。`--max-level 2` 表示只有 `#` 和 `##` 标题才算一节的开头，适合小节很多的稿件。只需要开始回执；checks 已入库时拒绝；`--out` 已存在时拒绝。输出每个条目的编号、块号、标题和读者读到该处时已读的词数。编辑可以在 checks 入库前删掉片段里的条目，但要在范围说明里写清测了哪些节末。
  - **报告多一行深度。** 位置在 "Not assessed" 一行之后：`Depth: quick. Not done at this depth: proposed wording and its fidelity audit; masked reading.`、`Depth: standard. Not done at this depth: masked reading.` 或 `Depth: deep.`。文字取自 `DEPTHS`。评审不带 `depth` 时没有这一行。
  - **`server/orchestrator.py`：** `--masked-windows` 默认值由 4 改为 0，默认不跑遮罩读者，要跑须显式给出；`--masked-budget` 默认值由 250 改为 500。评审里写入 `derived_depth` 算出的深度。这是不兼容改动：依赖旧默认值的调用要补上 `--masked-windows 4`。
  - **节末规则共用一处。** `review_packets.py` 新增 `heading_level`、`section_ends`、`closing_quote`。`evals/run.py` 原来自带的节末规则删除，改调 `section_ends`。
  - **文档：** `SKILL.md` 的"选择任务和执行模式"一节加了深度表和升档办法；原来的 quick review 改称抽样评审（范围记录里的 `quick_review`），抽样说的是范围，深度另选；第 3、6、7 节相应修改。`staged-review.md` 新增 "Depth" 一节和字段表的一行；`workflow.md` 的"检查点设计"改为先讲固定计划；`output-contract.md`、`assets/review-report.md`、包内 README 同步更新。
  - **没有测过的：** 快速档做一次评审要多长时间，没有量过。遮罩读者和前缀读者在测试集（`evals/`）上的对比没有跑。把遮罩阅读移出默认流程，依据是它的调用只能一个接一个地跑，决定了一次运行的时长；不是因为测出了两者效果上的差别。
- **前缀读者批量并行（改造计划 R6）。** 以前每个前缀检查点要单独生成读者包、单独派发。现在一条命令派发计划里的全部前缀读者，同时跑几个。
  - **新增 `dispatch_reader.py prefix-batch --events run/events --journal run/journal --index run/index.json --model MODEL [--jobs 4] [--only S01,S03]`**，另有各子命令共用的运行时选项。它读日志：checks 必须已入库，reconcile 必须还没入库，否则报错并说明是哪一种。"先把 checks 入库再派发读者"这条规则由此写进了命令。
  - 派发的是已入库的 `checkpoint_plan` 里模式为 `fresh-prefix` 或 `bounded-request` 的条目，按计划顺序。读者画像取日志开始回执里的 `profile`。每个读者包恰好在该条目的锚点引文之后结束，所以引文要落在读者该停下的位置，并且在所在块里只出现一次。
  - **先全部生成，再派发。** 所有读者包都生成成功之后才发第一个调用。有一条引文在块里出现多次或不在块里时，命令直接停下并指出是哪个计划条目，一个调用都不发。
  - **并行。** 用线程池同时跑 `--jobs` 个（默认 4，至少 1）。一个条目失败（更正两次仍不合格、读写出错等）只把这一条标为失败，其余照常跑完。有条目失败时退出码为 1。
  - **重跑不重复调用，也不覆盖文件。** 某个条目已有通过检查的观察、且保存的读者包与这次生成的相同时，标为 `kept`，不再调用。上次失败的条目用 `<编号>r1`、`<编号>r2`……作新标签重跑。两个条目不会用到同一个标签，计划编号像 `P03` 和 `P03b` 这样与更正标签相撞时也是如此。
  - **输出。** 照常写 `summary.json`，调用按标签排序。另写 `<events>/prefix-batch.json`，每次运行整体重写：`journal`、`snapshot_id`，以及每个前缀条目一行（`plan_id`、`label`、`status`、`packet_path`、`observation_path`、`checkpoint_id`、`issue_count`、`outcome`）。`status` 是 `ok`、`kept`、`failed`；没被 `--only` 选中的条目沿用上次那一行，条件是那一行的读者包仍与当前计划条目生成的一致；不一致或从没跑过的记 `not_run`。这个文件是从各次调用的文件汇总出来的索引，可以重写；各次调用的文件仍然只写一次。
  - **`notes_build.py reconcile`：** 检查点写成 `{id, plan_id, events_dir, limitation}` 时，如果该目录有 `prefix-batch.json`，且其中这个计划编号的状态是 `ok` 或 `kept`，读者包和观察的文件名取自那一行。
  - **修了一个旧问题：** 单个 `prefix` 命令在更正一次后写出的是 `P01.packet.json` 和 `P01b.observation.json`，而上面的简写只找 `P01.observation.json`，找不到就报缺文件。现在依次找 `<标签>`、`<标签>b`、`<标签>c` 的观察文件。
  - **`review_packets.py` 新增 `anchor_stop_offset(block, quote)`：** 返回引文结束处在全文中的位置；引文不在块里或出现多次时报错，提示把引文加长到只指向一处。`server/orchestrator.py` 原来自带的 `anchor_offsets` 删除，改调它；编辑模型给出的计划锚点在块里出现多次时，现在会被退回重写。
  - **线程安全。** claude、codex、http 三个运行时的 `call` 只用调用内的局部变量和构造时定下的只读设置。`Events.dispatch` 里各线程共用的只有调用列表，已加锁。同一秒内重跑时，`summary-<时间>.json` 不再重名。
  - `prefix` 命令照旧可用，派发单个读者包。
- **遮罩窗口放宽（改造计划 R7）。** 遮罩阅读改为只在深入档做（见 R5），同时把每个窗口放大，减少调用次数。
  - `extract_pdf.py case` 的 `--budget` 由必填改为可选，默认 `DEFAULT_WINDOW_WORDS = 500` 词，约 650 个 token。建议范围是每窗 500 到 1000 个 token，约 400 到 750 词。`server/orchestrator.py` 的 `--masked-budget` 默认值用同一个常量。
  - `assets/prompts/masked.txt` 在讲 `carry_memory` 的一段加了一句要求：每条笔记要脱离原文也能读懂，写明代词和 "the X" 指什么，缩写在笔记里第一次出现时写出全称。笔记上限不变，`memory_limit` 仍是 180。读者包自带的 `instructions` 字段没有改，以前保存的读者包照旧能重放。
  - `masked-reading.md`：开头写明只用于深入档、须由使用者提出；窗口一段改为每窗约 400 到 750 词；示例命令去掉 `--budget 250`。
  - **没有测过的：** 新旧窗口大小在测试集（`evals/`）上的对比没有跑，窗口放宽后读者的发现有没有变化，目前不知道。放宽后一次深入档运行能省多少时间也没有量过。
- **读者脚本不依赖日志，也能在 Python 3.9 上运行。** 读者这一套（索引、前缀读者包、派发、遮罩读者）要按固定提交复制到另一个插件里。那个插件没有评审日志，测试跑在 Python 3.9 和 3.15 上。复制的是三个脚本加提示词：`scripts/review_packets.py`、`scripts/dispatch_reader.py`、`scripts/masked_reader.py`、`assets/prompts/`。以前这一套不能单独用：`dispatch_reader.py` 一加载就导入 `review_steps`，`prefix-batch` 只能从日志读计划，还有一行要 Python 3.10。
  - **`dispatch_reader.py` 只在用到日志时才导入 `review_steps`。** 导入从文件开头移到 `prefix-batch --journal` 这一条路径里，其余子命令在没有 `review_steps.py` 的目录里都能运行。没有 `review_steps.py` 时给了 `--journal`，命令报错并说明改用 `--plan`。
  - **`prefix-batch` 的计划可以来自日志，也可以来自文件。** 两种写法只能选一种：`--journal J --index I`（行为与以前相同），或 `--plan PLAN.json --profile PROFILE.json --index I`。两种都给、都不给、给了 `--plan` 没给 `--profile`、给了 `--journal` 又给 `--profile`，都报错并列出这两种写法。
  - **计划文件的格式。** 一个 JSON 数组，或带 `checkpoint_plan` 的对象，所以 checks 笔记文件可以直接用。每个条目要有字符串 `id`（不能重复）和 `anchor: {block_id, quote}`，`block_id` 必须是索引里的块。`mode` 可以不写；写了但不是 `fresh-prefix` 或 `bounded-request` 的条目不派发，和日志那条路径的筛选相同。`reason` 等其他字段不读。计划有错时一个调用都不发，报错指出是哪个条目。读者画像不是非空的 JSON 对象时同样在调用之前报错。
  - **计划读进来之后是同一段代码。** 先生成全部读者包再派发、标签、`kept` 和重跑、`--only` 留下的旧行的核对、并行、汇总，两种写法共用。
  - **输出。** `prefix-batch.json` 和汇总在 `journal` 旁边多一个 `plan`：用哪种写法，哪个就是路径，另一个是 null。`snapshot_id` 两种写法都取自索引；日志那条路径原来取自开始回执，两者本来就必须相等。
  - **`PREFIX_MODES` 移到 `review_packets.py`。** `review_steps.PREFIX_MODES` 仍在，是同一个对象。
  - **Python 3.9。** `Runtime = ClaudeRuntime | CodexRuntime | HttpRuntime` 改为 `typing.Union`，原来的写法在 3.9 上导入时就报错。在本机的 Python 3.9.6 上跑测试时还发现一处行为不同：`--hedge-list` 的模式里带内联标志（如 `(?i)`、`(?m)`）时，3.11 起 `re` 直接报错，脚本靠这个报错拒绝；3.9 和 3.10 只给警告，标志会作用到内置的限定词模式上。现在把这个警告当作错误，各版本都拒绝。
  - **测试：** 包内 386 个增加到 397 个，都在 `tests/test_dispatch_reader.py`。把三个脚本和 `assets/prompts/` 复制到临时目录，用 `python -I` 作为子进程对假端点运行 `prefix-batch --plan` 和 `prefix`，目录里没有 `review_steps.py`，两个命令都成功，`prefix-batch.json` 里每一行指向的文件都存在。`--plan` 写法：每个前缀条目都调用读者，非前缀模式的条目跳过，纯数组可用，重跑保留已通过的读者，`--only` 可用。各种拒绝情形都不发调用。另有一个语法检查：用 `ast` 解析三个脚本，遇到 `match` 语句、模块或类里值为名字之间用 `|` 连接的赋值、`isinstance(x, A | B)`、`zip(..., strict=...)`、`itertools.pairwise` 就失败，并指出文件和行号。日志写法原有的测试断言没有改；测试里建日志的辅助函数原来通过 `dr.rs` 取 `review_steps`，现在自己加载。
  - **在哪些版本上跑过：** 包内测试在 Python 3.9.6、3.11.9、3.12.9、3.15.2 上都是 397 个通过（没有 spaCy，`OK (skipped=1)`）。`evals/tests` 在 3.15.2 上 16 个通过；在 3.9 上不通过，因为 `evals/planted.py` 用了 `Path.write_text(newline=...)`（3.10 起才有）。`evals/` 不在复制范围内，没有改。
  - **没有验证的：** 没有对真实模型运行。语法检查只认上面列的五种写法，别的 3.10 以后才有的写法（比如新的标准库函数）要靠在 3.9 上实际跑测试才能发现。

### 并入服务器分支 `server-openai-endpoint`（原 0.21.0+server.1 至 server.4）

2026-11-19 把服务器那条线并回主线。那条线 11 月 16 日从 0.21.0 拉出，共 18 个提交，这里压成一个提交并入，原分支保留在远端。主线不采用 `+server.N` 的版本号，`VERSION` 仍是 0.21.0，随下次发版一起定。下面四节是分支上的变更说明，原样保留，只把标题降了两级；其中的测试数是分支当时的数字。

- **对所有运行方式都生效的四项修复：** 审计的 `notes` 为空时当场纠错；前缀读者和分支读者引文不准时给纠错机会；纠错说明里写出原文对应的那一段；遮罩读者笔记的 `since` 写错时可以纠错。前缀读者的纠错和上面 R6 的 `prefix-batch` 共用一段代码，批量派发时同样生效。
- **与 R5 至 R7 合并时的取舍：** 编排器的 `--masked-windows` 默认值按主线，是 0，遮罩读者默认不跑；`--masked-budget` 默认 500。下面 server.1 一节里提到遮罩读者的地方，以这两个默认值为准。`--batch-blocks` 默认 20、`--checks-passes` 默认 3、`--challenge-batch` 默认 10 按分支。编排器现在跑独立质疑，0.21.0 条目里"编排器暂不跑质疑、只记理由"的说法不再成立。
- **改了一句测试注释：** 分支的 `tests/test_orchestrator.py` 有一句注释提到了一份未公开稿件的类别，并入时改成不指明的说法。远端分支的历史里仍有原句。
- **测试：** 合并后包内 386 个（没有 spaCy 时 `OK (skipped=1)`），`evals/tests` 16 个。主线这次新增的测试替身补上了运行时 `call` 的第三个参数（`schema`），一个编排器测试的期望值补上了分支新增的选项和质疑调用计数。
- **没有验证的：** 合并后的代码没有在真实端点上跑过。分支记录的真实运行都是合并之前的代码。

#### 0.21.0+server.4（2026-11-16）

- **审计的 `notes` 为空时给纠错，不再等到记录时才被拒（修复）。** 11-16 经插件审一篇 8 页稿件（作业 `20261116-160647-37ae11`），39 分钟后停在 repairs："The helper rejected it: audit.notes must be a nonempty string."。审计员判 C02 的改写 `preserved`，两轮都把 `notes` 写成空字符串；`dispatch_reader.py` 只检查它是不是字符串，照单收下，到 `review_steps.py` 记录修改时才按"非空"拒收，而这时已经没有纠错机会，整篇作废。提示词原来也只要求有 changed 或 undetermined 时写 notes。现在 `check_audit_shape` 要求 notes 非空，空的当场按格式错误纠错（同一份材料最多两次）；提示词要求 `preserved` 时也用一句话说明改了什么、为什么意思不变。JSON Schema 仍不给字符串设 `minLength`（xgrammar 设了长度就写不出反斜杠）。
- 测试：355 个增加到 356 个：`preserved` 审计的 notes 只有空白时，第二次请求带着 "notes must be a nonempty string" 的说明，第二次的 notes 被记录。去掉这次的改动，这个测试失败。

#### 0.21.0+server.3（2026-11-16）

- **推理漏进回答时的两道补救（新，做法同 paper-review 2026-11-01）。** server.2 把字面的 `<think>` 换成形近字符之后，在真实端点上重跑 arXiv 2502.12202（讲推理模型的"不思考"漏洞）的引言加附录 B.1，仍停在 checks。原文还有 HTML 实体写法 `&lt;/think&gt;`，模型思考时把它还原成真的 `</think>`，vLLM 在那里结束推理，剩下的推理落进回答：4 次回答里 3 次不是 JSON，其中一次 `content` 为空。现在请求要求 JSON（带 `response_format`）、回答又带着模型的推理（`reasoning` 或 `reasoning_content` 不为空）时，http 运行时这样处理：
  - 回答本身不是一个 JSON 对象，但末尾是一个完整的 JSON 对象：取这个对象作为回答，`<label>.response.raw` 只存它。`<label>.cli.json` 保留完整回答，`provenance.json` 的 `leaked_reasoning_chars` 记前面漏进来的字符数。
  - 回答为空，或找不到 JSON：同一请求关掉思考（`chat_template_kwargs.enable_thinking: false`）立刻再发一次。没有推理时，响应格式约束每一个 token。新回答是 JSON 就用它；不是，或者端点拒绝这个参数，就仍返回第一次的结果，照旧走纠错。`provenance.json` 的 `thinking_off_retry` 记原因、是否采用、另一次回答的状态码、传输重试和完整响应；`input_tokens`、`output_tokens`、`cost_usd` 是两次之和，`usage` 是被采用那次的原始值。
  - 回答不带推理时（claude、codex 运行时，或不思考的端点）行为不变，普通的格式错误仍由纠错说明处理。
- 传输层（429、5xx、连接失败的重试）从 `HttpRuntime.call` 拆成 `HttpRuntime.exchange`，`call` 在它之上做上面两道补救。
- **读者纠错给出原文那一段（新）。** 引文不是原文时，纠错说明现在逐条写出原文里对应的那一段：把引号、破折号、空白和 LaTeX 标记放在一边后，引文恰好对上块里一处，就写"B0014 has "56-layer “plain” networks" where you wrote …"。以前只说"不是原文子串"：11-16 经插件跑 ResNet 前 4 页时，前缀读者 P01 三次都把原文的弯引号 “plain” 写成直引号，纠错两次仍失败。用这次的代码重放那三次回答，三条说明都给出了原文。读者回答仍是模型原话，不做事后规范化。`fold`、`block_span` 从 `server/orchestrator.py` 移到 `dispatch_reader.py`，编辑的引文规范化和读者纠错共用。
- **遮罩读者的笔记 `since` 写错时给纠错机会（新）。** 以前助手报 "Carried note n5 must keep since=1" 这类错误时判为不可纠错，整个遮罩运行停止（同一次插件运行里的 E04）。现在和引文一样，同一份材料最多纠错两次，说明是 "Memory note from the controller"：沿用的笔记保持原来的 id 和 `since`，新加的笔记用报错里写明的值。两个本意测"引用了还没看到的块"的测试，原来的新笔记 `since` 也写错了；改成只剩那一处错误。
- 测试：包内 350 个增加到 355 个，都按读者的调用方式运行（http 运行时、假端点）：推理漏在 JSON 前面时取末尾的 JSON，只发一次请求；回答里没有 JSON 时第二次请求带 `enable_thinking: false`、消息不变，采用它，两次的 token 相加；回答为空且端点拒绝关思考的参数时，退回纠错（`P1b`）；直引号写错时纠错说明给出原文那一段，第二次通过；沿用笔记改了 `since` 时得到 Memory note，第二次通过。去掉这次的改动，这五个测试都失败。
- **真实端点重跑**（server3，Flash-Next，前两项改动，读者纠错之前的代码）：同一份 arXiv 2502.12202 摘录（35 块，原文 7 个 `<think>`、2 个 `</think>`）server.2 停在 checks，这次跑完：27 次调用、13 分钟、2 次重提，报告 2 条问题。取末尾 JSON 用了 6 次（3 个前缀读者、遮罩读者 1 次、复查 1 次、质疑者 1 批，漏进来 3,002 到 16,810 个字符），关思考重问没有用上。

#### 0.21.0+server.2（2026-11-16）

- **模型的控制标记换成形近字符再发出（新）。** 研究推理模型的论文原文里就有 `<think>`、`</think>`。原样发给 Flash-Next，模型把它们当成标记；引用时写出 `</think>`，vLLM 的推理解析器就在那里结束推理，回答被截成两半，不是 JSON（paper-review 2026-11-01 踩到过）。现在 http 运行时（读者、审计、质疑者和编辑的调用都经过它）在发出前把 `<think>`、`<tool_call>`、`<tool_response>` 及其结束标记，以及 `<|…|>` 形式的标记换成 `‹think›`、`‹|…|›` 这类形近字符；回答在任何步骤读取之前换回，`\u2039`…`\u203a` 转义写法也换回，所以引文仍与原文逐字一致。`<label>.cli.json` 保留模型原话；`<label>.prompt.txt` 和 `prompt_sha256` 仍是换字符之前的提示；`provenance.json` 新增 `control_tokens`（`shielded` 发出时换掉几处，`restored` 回答里换回几处）。claude、codex 运行时不变。
- 测试：包内 349 个增加到 350 个。新测试按前缀读者的调用方式运行：稿件含 `</think>`，请求里只有形近字符；假端点的回答一处直接写形近字符、一处写 `\u` 转义；换回后通过 check-observation，观察记录与原文一致，`cli.json` 是模型原话。去掉这次的改动，这个测试失败。

#### 0.21.0+server.1（2026-11-16）

分支 `server-openai-endpoint` 改从 main 的 0.21.0 拉出。服务器这条线 0.14.1+server.1 和 0.14.1+server.2 的修复（`ce8ab26..50a8be2` 的 11 个提交，让编排器在 vLLM 0.31 + xgrammar 上的 Qwen3.8-Flash-Next 上跑通）按 0.21.0 的布局（`skills/review-academic-writing/`）和记录格式（日志 schema 7、英文记录、三级严重程度、`close_criterion`、脚本生成的报告）重做；编排器开始跑 0.21.0 新增的独立质疑。每项修复的依据和重放实验见仓库根目录的 `docs/server-deployment.md`。2026-11-16 在 server3 上用真实端点（Flash-Next）跑通一次 ResNet 前 4 页：35 次调用、21 分钟、4 次重提；结果质量的观察见下面最后一条。三个核心助手和 `notes_build.py` 的校验规则不变。

- **独立质疑（新）。** 以前编排器在决定记录里写 `no_challenge_reason`（"does not run the independent challenge yet"）。现在 reconcile 记录之后，`review_steps.challenge_inputs` 把已记录的候选（编号、锚点、读者的问题，不含编辑的诊断和证据）按 `--challenge-batch`（默认 10）分批写成输入文件，`dispatch_reader.py challenge` 用读者配置逐批调用，与读者和审计一样；文件在 `<out>/challenges/`。
  - decisions 的输入多了每条候选的质疑结论（`stands`、`answered`、`not_material`、`duplicate`）、回答原文和 `answer_position`、是否构成否定（`disputed`），以及 `challenge-input` 算出的 `support`（几个读者检查点提出过它），供定级时用。
  - 控制器给每条决定写上 `challenge_path`，模型不写；保留被否定的候选时，模型在 `challenge_response` 里说明理由，没有就由助手退回重写。决定记录不再有 `no_challenge_reason`，报告的计数行写 "run on all N candidates"。
  - 某一批在 `dispatch_reader.py` 的两次纠错后仍不合格时，整轮都不记质疑（schema 7 要求全有或全无）：`no_challenge_reason` 写明是哪一批，`stages.challenge.status` 为 `failed`，`log.jsonl` 记 `challenge_failed`，运行继续，和读者失败时一样。没有候选时不派发质疑者，也不需要理由。
  - `summary.json` 多了 `stages.challenge`（状态、批数、各结论条数、被否定的候选）、`options.challenge_batch`，读者调用按类型计数时多了 `challenge`。
- **引文规范化（server.1、server.2）。** 回答交给助手之前，任何带字符串 `block_id` 和 `quote` 的对象（含 0.21.0 观察记录的 `resolved_by`），`quote` 不是块原文子串时，两边都把弯引号、各种连字符和破折号折成 ASCII，逐字符 NFKC，去掉空白和 LaTeX 标记（`$ _ ^ { }`、反斜杠命令，以及制表符、退格、换页连同其后的字母）；恰好对上一处就换成块原文的那一段，并扩到相邻的 `$` 和 `}`，零处或多处原样交给助手。每次替换记 `anchor_canonicalized`，`totals.anchors_canonicalized` 计数，`editor/<label>.response.json` 仍是模型原话。
- **重提时补齐顶层字段（server.1）。** 重提的回答缺了的顶层字段从上一次回答带过来，记 `fields_carried`。
- **缺数组字段时点名（server.1）。** 消息为 "`<字段> is missing; give it as an array, [] when there are none.`"；现在覆盖 reading、checks（含 0.21.0 的 `no_candidate`）、reconcile、decisions、repairs、review 的全部数组字段。
- **模板（server.1、server.2）。** checks 示例把 `checkpoint_plan`、`candidates`、`no_candidate`、`branch_question` 放在 `concepts` 和 `passages` 之前；reading、checks、recheck、reconcile、decisions、repairs 要求引文保留弯引号；checks 和 recheck 不把抽取造成的拆词（"as sume"）列为候选，decisions 驳回这类候选；未完成的占位符（TODO、TBD、XX、[citation needed]）一律列为候选，decisions 判为 needs_author、category other、severity `hinders`（0.14 的四级里是 major）。
- **`--batch-blocks` 默认 20（server.1）。** 40 块一批时 Flash-Next 的 checks 输出曾陷入重复直到写满上下文。
- **checks 默认三遍（server.2）。** `--checks-passes`（默认 3）。第 2 遍起用 `server/prompts/recheck.txt` 逐批重读，输入列出到目前为止的全部候选，只要求补出漏掉的问题；新候选接着编号，重复的留给 decisions 合并。某一批四次都不合格就跳过（`recheck_skipped`），运行继续。`stages.checks` 记 `passes`、`candidates_by_pass`、`rechecks_skipped`。按 0.21.0 调整：模板引用与 checks 相同的规则（含 4b 论断强度一节）；复查候选的问题若逐字包含第一遍已在 `no_candidate` 里说明不立为候选的阅读开放问题，会与记录矛盾，所以每一遍也过开放问题核算，不合格就退回，提示换成自己的话。
- **每一步的 JSON Schema（server.2）。** 配置新键 `json_schema`（默认 false）为 true 时，编辑调用带 `response_format: {"type": "json_schema", ...}`，Schema 存为 `editor/<label>.schema.json`，`provenance.json` 只记名字和 sha256。`server/schemas.py` 按 0.21.0 的记录重写：scope、reading、checks、recheck、reconcile、decisions、repairs、review 各一份（报告由脚本生成，不需要）；必填字段按模板示例的顺序；类别、三级严重程度、观察分类、状态、修改类型和范围、句子功能用枚举；`claim_check` 和可选的 `proposition_checks`；候选的 `open_questions` 和 `no_candidate` 只能取本批阅读笔记提出的开放问题原文；`resolved_by`，以及只能取冻结读者画像原文的 `background`；保留的决定带 `close_criterion`；评审带 `scope_note`。助手允许缺省的字段在 Schema 里也可缺省，测试逐个核对每个被接收的回答符合它那次调用发出的 Schema。
- **字符串不设 `minLength`、`maxLength`、`pattern`（server.2）。** xgrammar 把有长度限制的字符串编译成不含反斜杠的字符集，同一 Schema 多处用 `pattern` 会触发内部断言；靠配置的 `max_tokens` 兜住失控的字符串（Flash-Next 上 32768）。server.2 的候选编号还用着 `pattern`，这次去掉了。新增两个测试：一次开启 `json_schema` 的运行里发出的每一份 Schema（编辑、遮罩读者、审计、质疑者），以及 `server/schemas.py` 里每个步骤的生成函数，出现这三个关键字之一就失败。
- **遮罩读者、保真审计和质疑者也带 Schema（server.2，质疑者为新）。** 遮罩读者引用文字段落时只能取该段的整句之一或空串；审计要抄回的 `candidate_id`、`proposed_wording`、`original` 定为输入原值（`const`），并按 0.20.0 的逐处限定语报告给每一处 `hedges_in_original` 固定 `id` 和 `term`；质疑者每条候选一项，结论与字段绑定（`answered` 带回答、`duplicate` 带 `duplicate_of`），回答只能是某一块的整句。前缀读者和分支读者仍按 `json_mode`。和 server.2 不同，只有配置了 `json_schema` 的 http 运行时才写 `<label>.schema.json` 并发送；claude、codex 运行时的文件集不变。
- **`parse_result` 用 `json.loads(strict=False)`（server.2）。** 约束解码会让模型少写一个反斜杠时出现的原始制表符进入字符串。
- **`server/review-paper.sh`（server.1）。** 从 PDF 一条命令跑完整篇（启动 MinerU 本地服务、extract、postprocess、run），后台运行，每次一个目录 `$REVIEW_RUNS/<日期-时间>-<文件名>/`。按 0.21.0 调整：有 `pdftotext` 时给 `postprocess` 加 `--pdf`，用 PDF 文字层修复拆词（`PDFTOTEXT` 设为空则跳过）；没有 `setsid` 时只用 `nohup`；空参数数组在任何 bash 的 `set -u` 下都能展开。
- **不再移植：报告必须提到每个问题编号（server.2）。** 0.21.0 的报告由 `notes_build.py report` 从通过 `check-final` 的评审生成，不调用模型。
- **前缀读者和分支读者的引文不准时也给纠错机会（新）。** 以前只有遮罩读者和质疑者在引文不是块原文时收到 anchor note 重试，前缀读者和分支读者直接判为 rejected。首次真实运行里 3 个前缀读者有 2 个因此失败：0.19.0 新增的 `cannot_place` 引用原文 “plain” 时写成了直引号。现在这两种读者的助手报错也按 `classify_helper_error` 分类，引文不准算 anchor，同一份材料最多纠错两次；读者回答仍是模型原话，不做事后规范化。
- **首次真实运行的观察（ResNet 前 4 页，一次）。** 质疑跑完 3 批，22 条候选里 20 条判 `not_material`、2 条 `answered`，decisions 只保留 1 条（0.14.1+server.2 同一份材料是 25 条候选、保留 9 条）。被判 `not_material` 的包括论断强度一类（“expect … applicable to non-vision problems”、对 highway networks 的否定说法没有引文），理由多是“读者仍能看懂这段的主张”；编辑没有用 `challenge_response` 推翻。一次运行不足以下结论。
- 仓库根目录的 `docs/server-deployment.md` 换成服务器线的版本（首次真实端点运行、各修复的重放依据），并加一节说明这次移植。
- 测试：包内 312 个增加到 349 个（没有 spaCy 时 `OK (skipped=1)`），`evals/tests` 16 个不变。新增的测试按用户的调用方式运行：假端点全流程里核对质疑的派发参数、输入文件、各条结论和位置、每条决定的 `challenge_path` 和 `challenge_response`、决定回执的附件、报告的计数行；分批质疑；质疑者始终不合格时的理由；没有候选时的路径；规范化的各种情形；补齐字段；缺数组字段的消息；三遍 checks、跳过的复查批次和开放问题冲突；开启与不开启 `json_schema` 时各类请求的 `response_format` 和保存的 Schema；`review-paper.sh` 的前台流程（假的 mineru 和 pdftotext，拆词被修复）和用法提示。

## 0.21.0（2026-11-16）

- **报告：三级严重程度，最多十条的优先清单，每条问题只出现一次（改造计划 R4）。** 以前的报告太长，小问题太多。这次把报告的形状交给脚本生成和检查，不再靠提示词要求模型。只对 schema 7 日志生效。R4b、R2、R3、R4 四项的新要求都并入还没发布的 schema 7，不另升版本：用此前未发布版本写出的 schema 7 日志在新规则下不能重放，schema 4 到 6 的日志不受影响。
  - **严重程度改为三级，按读者的后果定义。** `misleads`：读者很可能带着错误的理解离开（对某个论断、术语、条件或结果），或者分不清一句核心表述是两种意思中的哪一种。`hinders`：读者能弄懂，但要停下来、回头找或重读。`minor`：不妨碍理解。读者自己的观察记录仍用原来的四级，那是读者当时的印象，不进报告。独立运行的 `check-review` 不知道日志版本，两套取值都接受。
  - **定级时用两个记录在案的事实作依据：** 这个问题在几个读者检查点被独立提出；质疑者的结论。`review_steps.candidate_support` 从记录里算出这两项；`challenge-input` 的输出多了一个 `support` 列表，给出每条候选被几个读者提出，供编辑定级时看，质疑者的输入文件里没有这一项。等所有质疑结果都回来之后，对保留的候选一次定完，不要逐条边决定边定。
  - **结构化评审新增三个顶层字段，由 `check-final` 检查。** `scope_note`：读了什么（哪个版本、哪些章节或块、跑了哪些读者），没读什么。`not_assessed`：必须包含"论断是否为真""证据是否充分""工作是否新颖"三项，可以再加。`priority_list`：候选编号，只能是状态为 `accepted` 且严重程度不是 `minor` 的条目；不重复；最多十条；够十条就列十条，不够就全列；`misleads` 排在 `hinders` 前面；没列进去的条目不能比列进去的更严重。次要条目和要问作者的条目不能进清单。
  - 每条问题另带 `reader_sources` 和 `challenge`，`check-final` 重新计算，对不上就拒绝。
  - **`notes_build.py review`：** 片段里必须给 `scope_note`。脚本填入固定的三项 `not_assessed`（片段可以追加）、每条问题的 `close_criterion`、`reader_sources`、`challenge`、`initial_reader_question`（候选最初的问题）和 `priority_list`。片段没给清单时按严重程度、再按在稿件里的位置排，取前十条；片段给了就用片段的，并在生成时按规则检查。
  - **新增 `notes_build.py report --journal J --index I --review review.json --out report.md [--appendix PATH]`：** 先再跑一遍 `check-final`，不通过就不生成。生成过程是确定的，不调用模型。报告依次是：读了什么和不评估什么；一行取自记录的计数（读了几块、各类读者检查点几个、候选接受/问作者/合并/驳回各几条、质疑有没有跑、附了几份保真审计）；优先清单；要问作者的问题；所有 `misleads` 和 `hinders` 的问题各出现一次，带读者最初的问题、诊断、做法、改稿（有才列）、含义核对、改好的判断条件和依据。次要条目只写进附录文件，默认是 `--out` 旁边的 `<名字>-minor.md`，没有次要条目就不写。输出文件已存在时拒绝。只支持 schema 7 日志。
  - "要问作者的问题"一节列出全部作者问题，包括严重程度为 `minor` 的（它们的完整条目在附录）。条目带有作者问题时，条目里也多一行"Question for the author"。没有读者提出、只由编辑检查发现的条目，支持一行写明"raised by the editor's check, by no reader"。
  - 报告里"读者的问题"取自日志里候选最初记录的问题，不取评审文件里的同名字段，所以事后改不了。
  - **`server/orchestrator.py`：** 报告改由上面的脚本生成，不再让模型写，每次运行少一次编辑调用。删除 `server/prompts/report.txt`。评审步骤的模型多返回一个 `scope_note`，优先清单用默认排序。决定步骤的提示词改用三级严重程度。
  - **文档：** `assets/review-report.md` 改写为新报告的版式说明，供不能运行脚本的环境照着手工填写；`SKILL.md` 第 7 节改为"生成评审、`check-final`、用脚本生成报告"三步，不许往报告里加章节，用使用者的语言告诉对方报告和记录在哪里；`review-rubric.md` 第 7 节、`staged-review.md` 第 5、7 节和字段表、`output-contract.md`、`workflow.md`、包内 README 同步更新。
  - 不评估论断真假、证据是否充分、工作是否新颖，这三项写进每份评审的 `not_assessed`。
- **每条保留的诊断写明"怎样算改好了"（改造计划 R3）。** 以后的复测（R14）要问一位新读者"问题还在不在"，需要一个事先写好的判断条件。这个条件也迫使诊断落到读者能做什么上。只对 schema 7 日志生效。
  - 决定记录里，状态为 `accepted` 或 `needs_author` 的条目必须带 `close_criterion`：一句话，说明改好之后目标读者能说出什么、找到什么。缺了拒绝入库；与 `diagnosis` 相同也拒绝。`rejected` 和 `merged` 的条目不能带这个字段。
  - 结构化评审的每条问题带同一句 `close_criterion`，`check-final` 要求它与已入库的决定一字不差。
  - `assets/notes/decisions.json` 加了这个字段；`notes_build.py decisions` 把它列入必填项，`notes_build.py review` 把它抄进每条问题；`server/prompts/decisions.txt` 的返回格式和规则加了这个字段，`server/orchestrator.py` 汇编评审时照抄。
  - `staged-review.md` 第 5 节和字段表、`output-contract.md`、`workflow.md` 补了说明。
  - schema 6 及更早的日志不要求。
- **"后文已解决"和"原文够用"要引出原文作证（改造计划 R2）。** 一次真实运行里，编辑把读者提的一个有效问题归为已解决，却没说在哪里解决的。现在这两种归类必须指出回答问题的那句话，脚本核对引文和位置。只对 schema 7 日志生效。
  - reconcile 的观察记录新增两个可选字段：`resolved_by`（锚点 `{block_id, quote}` 或 null）和 `background`（字符串或 null）。
  - `resolved_later`：必须给 `resolved_by`，引文要从该检查点锚点结束之后开始。引文落在读者已经读过的位置时拒绝入库，提示这种情况应归为 `adequate` 或 `needed_again`。
  - `adequate`：`resolved_by` 和 `background` 必须给且只给一个。`resolved_by` 要在检查点锚点结束之前结束，也就是读者当时已经读到的文字；`background` 要逐字出自日志里冻结的读者画像，引的是覆盖这个问题的那一条。
  - 其他归类不能带这两个字段。
  - 观察来自分支时，记录里没有锚点可比，只核对引文确实是原文。
  - `assets/notes/reconcile.json` 加了这两个字段；`notes_build.py reconcile` 默认填 null；`server/prompts/reconcile.txt` 的返回格式和规则加了这两个字段，编辑的输入里加了读者画像；`staged-review.md` 第 4 节和字段表、`masked-reading.md` 第 6 节的表补了说明。
  - schema 6 及更早的日志不要求。
- **校验脚本检查记录的语言（改造计划 R4b）。** "记录一律用英文"原来只写在规则和提示词里，现在由脚本执行。判断依据是文字系统，不是语言：记录里出现西里尔、希伯来、阿拉伯、天城、泰文、假名、谚文或汉字就算非英文；希腊字母不算，因为公式要用。
  - 不检查的字段：`quote`、`proposed_wording`、`kept_as`、`in_context`、`term`，以及名字以 `_path` 或 `_dir` 结尾的字段。引文和改稿保持稿件原文，路径里可以有任何文字。
  - 稿件本身含有这些文字时整项检查跳过，因为记录的任何位置都可能在引用它。
  - `review_steps.py`：schema 7 日志的五个阶段入库时检查，`check-final` 检查结构化评审。拒绝时列出字段路径（如 `decisions[2].verification`）和开头的一段文字，最多列五处。schema 6 及更早的日志不检查，已入库的非英文读者回答照旧能重放。
  - `review_packets.py`：命令行的 `check-observation` 和 `check-review` 检查；作为库调用时默认不检查，传 `english=True` 才检查。
  - `dispatch_reader.py`：前缀、遮蔽、分支、审计、质疑五种调用共用一处检查。发给读者的输入里没有这些文字、回答里却有时，按更正流程退回重答，附一句语言说明，最多两次。`masked --until-complete` 把它和格式错误同样对待。
  - 检查不出用拉丁字母写的其他语言（法语、德语等）。
- **候选的独立质疑（改造计划 R1）。** 三次真实运行里，决定阶段几乎不驳回候选（4/46、0/65、0/52），因为反证是提出候选的编辑自己写的。新增一步：决定之前，把候选交给一个新开上下文、没有工具的质疑者。它能看到整篇稿件和读者画像，对每条候选只看到锚点和读者的问题，看不到编辑的诊断和证据。
  - `dispatch_reader.py challenge --input --index --profile --out`：一次调用可带多条候选。质疑者对每条给一个结论和理由：`stands`（成立）；`answered`（稿件已回答，必须逐字引出回答它的那句话）；`not_material`（不妨碍理解）；`duplicate`（与同一批里另一条重复）。脚本核对引文，并算出回答在锚点之前、之后还是重叠（`answer_position`）。回答格式不对或引文不在原文时，按现有的更正流程退回重答。
  - `review_steps.py` 的决定阶段：决定可以带 `challenge_path`。质疑的结论是"不妨碍理解""重复"或"读者已经读到的文字回答了它"时算否定；编辑仍要保留这条候选的话，必须在 `challenge_response` 里写明理由，否则拒绝入库。回答只出现在锚点之后的不算否定，那说明的是顺序问题。质疑文件记入决定阶段回执的附件，事后改动会被发现。
  - **默认开启，日志升到 schema 7**：每条决定都必须带 `challenge_path`，缺了就拒绝入库。当前环境确实无法运行质疑者时，在决定记录顶层写 `no_challenge_reason` 说明原因，并且一条都不附。schema 6 及更早的日志照旧能读：有质疑就核对，没有不要求。
  - `review_steps.py challenge-input --journal --index --out [--batch 10]`：reconcile 记录之后，由已记录的候选生成质疑者的输入文件，每个文件一批。`notes_build.py decisions --challenge FILE`（可重复）按候选自动填每条决定的 `challenge_path`。
  - `server/orchestrator.py` 还不运行质疑，它记录的日志里写明这一原因；等固定流程成为主干（R11）时补上。
  - 默认开启前，在植入缺陷测试集上量过误否定和误放过两个数（`evals/run.py challenge`，做法见 `evals/README.md`）。测试结果不随仓库发布。这类数字来自一篇约 700 词的虚构短文，不代表真实稿件上的表现。
  - 新增 `assets/prompts/challenge.txt`、`assets/notes/challenge.json`；`decisions.json` 模板加两个可选字段；`staged-review.md` 第 5 节、`SKILL.md` 第 4 节、包内 README 补了说明。
  - 质疑者是读同一份稿件的模型，它的结论是供决定参考的证据，不代表真人读者。
- **报告和所有中间记录一律用英文。** 包括各阶段的笔记、读者的回答、审计备注、结构化评审和最终报告；引文和建议的改稿保持稿件原文的语言。不论使用者用什么语言对话都如此；智能体可以用使用者的语言交谈，但不把保存的文件写成那种语言，也不另出第二种语言的报告，除非使用者要求。原因：技能要交给不同的智能体用，两种语言的记录无法跨运行、跨智能体比较（10 月 27 日的对照里，一边的读者用中文作答）。
  - `SKILL.md` 第 7 节和第 3 节、`references/workflow.md`、`assets/reader-profile.json`（`response_language` 改为 English）、`assets/prompts/fidelity-audit.txt`（备注用英文）。
  - `server/orchestrator.py` 去掉 `--language` 选项，`server/prompts/report.txt` 固定为英文。这是不兼容改动：传 `--language` 会报错。
  - 这一条只改了规则和提示词；脚本的检查见上面的 R4b。

## 0.20.0（2026-10-28）

三处不兼容改动：读者和审计的模型改为使用时询问；保真审计改为逐处报告限定语；记录特征比较时要核对被替换的原文。日志 schema 升到 6。

### 读者模型由使用者指定

技能可能交给不同的智能体使用，所以不再把读者和审计的模型固定为 `claude-opus-5-5`，改为使用时询问。claude 和 codex 运行时不给 `--model` 会报错。

- `dispatch_reader.py`：删除常量 `CLAUDE_DEFAULT_MODEL`。`--runtime claude` 和 `--runtime codex` 必须给 `--model`：给模型名就原样传入；给 `default` 就不传 `--model`，由该命令自己配置的默认模型回答（claude 的出处记录里 `model_usage` 显示实际模型）。不给时在任何调用之前以退出码 2 停下，提示先问用户用哪个模型。`--runtime http` 不变，模型仍来自配置文件，`--model default` 等于不覆盖。
- `SKILL.md`：第一次调用读者或审计之前，先问用户读者和审计用什么运行时和模型（用户已经说过就不再问），不替用户选；同一次运行里所有读者和审计用同一个模型，写进 scope 记录（例如 `reader_model`）和调用记录。
- 文档里 claude 和 codex 的命令示例都加上 `--model MODEL`（`SKILL.md`、包内 README、`references/masked-reading.md`、`references/staged-review.md`）；仓库首页 README 改为说明会询问模型。
- 测试：原来检查默认 Opus 5.5 的一个测试换成四个（claude 不给模型时报错且不发调用、`--model default` 不传 `--model`、指定模型原样传入并记录、codex 不给模型时报错）；测试辅助函数在没给 `--model` 时补 `--model default`。

### 限定语逐处核对（2026-10-28 诊断 P0-A）

原来的检查对同一个词只列一次，并且改稿里只要还剩任何一个限定语，就接受审计员报的 kept。诊断给出的三个反例都能通过：两个 may 删了一个；may 删了但 "under these conditions" 还在；may 从一个命题换到了另一个命题上。

- `review_packets.py`：新增 `find_hedge_occurrences`，原文里每出现一次限定语就列一项，编号 H1、H2……，带上它所在的分句（限定语用 [[ ]] 标出）。新增 `check_hedge_report`：每一处按 id 报告一次；报 kept 的必须在 `kept_as` 里逐字引用改稿中承载它的词，这些词要含有可识别的限定语或原词；两处 kept 不能落在同一段词上。`dispatch_reader.py audit` 和 `review_steps.py` 共用这套规则。
- `dispatch_reader.py audit`：发给审计员的 `hedges_in_original` 改为逐处列出；输入里列出的短语加进匹配模式，原文里找不到就在调用前报错。审计文件由调度端写入 `hedges_in_original` 和 `hedge_patterns`。
- `review_steps.py`：日志 schema 6。审计必须带这两个字段，`review_steps.py` 会根据 `original` 重新找一遍限定语，结果必须与记录一致。schema 5 日志仍接受原来按词报告的格式。
- 审计提示词：kept 的意思是同一个限定语仍然修饰同一个命题（谁对谁做什么、肯定还是否定、范围不变）。条件要整句保留，只留下 "if" 不算。换到另一个命题上的限定语，在原命题上算 removed，在新命题上算 added_qualification。
- 边界：第三个反例（限定语换了命题）程序看不出来，仍靠审计员判断。`test_a_hedge_moved_to_another_claim_is_left_to_the_auditor` 把这个边界写成了测试。

### 特征比较绑定被审计的原文（P0-B）

原来 `feature_comparison` 只核对 candidate_id 和改稿，不核对 original，也不重算比例。把 original 换成改稿本身，比例就变成 0、light，heavy 的修改也就不需要给理由了。`--repairs` 批量模式还会拿候选里的短锚点引文当原文。

- `review_steps.py`：用比较结果里的两段文本重新计算 `edit_ratio` 和 `edit_weight`，与报告不符就拒绝；在 schema 6 日志里，比较的原文还必须是审计 `original` 用空格连起来的文本。
- `difficulty_features.py compare --repairs`：原文改为从每条修改的 `audit_path` 读取，不再需要 `--checks`；没有审计的修改标为 skipped。
- heavy 不等于改变了意思：给出理由仍然可以保留。

- 测试：新增 schema 6 的逐处报告测试、诊断反例的回归测试、比较绑定原文和重算比例的测试；原来按词报告的测试改在 schema 5 日志上运行。

### 读起来顺、实际没说什么的句子（P1-B）

- `review-rubric.md` 新增 3b 节：对可疑的核心句（方法、贡献、目标、意义），写下它从可见文本里实际表达的命题，列出编辑自己补上的关系及其来源，说明这句话在这里起什么作用，以及缺的关系此处是否必需。不编造机制、例子、输入或评价标准；预告、对比、提醒、导航句先看作用再决定是否删。沿用现有类别，不另设"空泛"总分。
- checks 记录里每个 passage 可选 `proposition_checks`（`anchor`、`proposition`、`supplied_relations`、`function`、`needed_here`）。`function` 取值：fact、definition、premise、comparison、preview、reminder、navigation、other。`review_steps.py` 只核对字段是否齐全、锚点是否引自该段。
- 这段要求只写给编辑（rubric、`staged-review.md`、`wording-and-sentences.md`），不放进 prefix 读者的提示词，以免预先告诉读者该找什么。

### 其他

- `difficulty_features.py`：输出的 scope 说明和文档都注明：z-score 在每篇稿子内部分别标准化，只能用来给同一版本里的段落排序，不能比较两个版本，也不能说明分数降了文本就变好了（诊断里的"特征层限制"）。
- `review_steps.py ready` 的输出新增 `overlapping_wordings`：列出两条以上带改稿的修改同时涉及的段落。`staged-review.md` 要求在副本上把这些改稿合起来读一遍，检查定义、指代、例子和提醒有没有丢；合起来出问题的，改为互斥的备选方案。这一项只提示，不拦截（P2-B 的轻量部分）。
- `staged-review.md`：保持原文（KEEP）或退回早先的写法（REVERT）都算成功的结果；只有仍存在定位明确、有证据的问题时才继续改，不因为"还能更 polished"而开新一轮。

共 280 个测试。

## 0.19.2（2026-10-27）

包内 README 改为英文。命令行、文件格式、日志 schema、脚本和测试都不变。

- `README.md`（包内）整篇译成英文：安装、MinerU 本地抽取与降级、spaCy 句法特征、一次审稿的命令顺序、服务器运行时、Codex 运行时、服务器全自动运行、测试、兼容性、目录各节内容与 0.19.1 一致，所有命令行逐条保留。开头加一句指向仓库首页的概览和图。
- 去掉对一个项目私有目录（不在公开仓库里）的引用，改为说明那次 PDF 抽取对比不在本仓库。
- 目录一节更正：测试文件是九个（之前写八个）；`difficulty_features.py` 单列为可选助手（词级比较不需要 spaCy）；列出 `assets/excess-vocabulary.json`；注明 CHANGELOG 用中文写。
- 仓库首页 README 已在 960f409 改为英文并加了三张图（`docs/figures/`），不在包内。
- 测试数不变，仍是 268 个。

## 0.19.1（2026-10-27）

计划第四节 #20：三次完整运行里每次都要重写一遍的 builder 脚本整理成 `scripts/notes_build.py`。标准库，不调用模型；命令行、运行格式和日志 schema 不变。

- `notes_build.py reading|checks|reconcile|decisions|repairs|review --journal <日志> --index <index.json> --source <片段>… --out <文件> [--audits <目录>] [--compare <目录>]`：从片段生成六个记录。片段是一个 JSON 对象文件、定义 `FRAGMENT` 或 `build(ctx)` 的 Python 模块，或装着它们的目录（按文件名顺序读）；`--source` 可重复，按顺序合并——`paragraphs`、`passages`、`decisions`、`repairs` 按块 id 或候选 id 合并（同一 id 出现两次拒绝），`concepts`、`checkpoint_plan`、`candidates`、`no_candidate`、`checkpoints`、`branches`、`observations` 追加，`summary` 等标量后者覆盖。模块里 `ctx.q(block_id, quote)` 返回锚点并记下不精确的引文，`ctx.text`、`ctx.included`、`ctx.opening(block_id, n)` 可用。
- 内置检查，写文件之前全部报告：输出里任何 `{block_id, quote}` 对象的引文按 index.json 逐字校验（列出路径和引文）；reading 和 checks 必须恰好覆盖每个纳入块（列出缺的和不在范围的 id）；记录再过一遍 `review_steps.validate_notes`（和 `record` 同一套：字段词表、候选与阅读问题账目、审计绑定），review 过 `check_review`；needs_author 的候选自动成为 `author_question` 且问句必须以问号结尾；edit 没给措辞时由 `--audits` 下该候选的审计决定——按 `audit_round` 取最新一轮，preserved 且无 changed 才把它的 `proposed_wording` 和路径写进修改，否则 `proposed_wording` 为 null、`wording_withheld_reason` 写明轮次、文件、结论和改变的属性（早先某轮 preserved 不能复活被后一轮替换的措辞）；给了措辞没给 `audit_path` 时绑定审计过同一措辞的那份，否则拒绝；`<cid>.features.json` 自动成为 `compare_path`。结果里 `audit_selection` 列出每条的选择。
- 各阶段的填充：reading 缺 `anchor` 用块开头；checks 的 passage 没引自己块的 evidence 时补块开头，concepts、plan、candidates 缺 id 时按 `K01`、`P01`、`C01` 编号；reconcile 的前缀检查点可写成 `{id, plan_id, events_dir, limitation}`，由 `dispatch_reader.py` 的 `<label>.packet.json`、`<label>.observation.json` 展开（锚点和模式取自计划项，`result` 按 issue 数、`cannot_place` 数和 understanding 概括），观察按 `O01` 编号，新候选 id 不得重复 checks 的；decisions 每个候选恰好一条，accepted/needs_author 必须有 category、diagnosis、severity、confidence；review 的 issues 按候选顺序从已记录的 decisions 和 repairs 生成（证据合并候选与决定的锚点并去重，needs_author 带 `author_question`），概念表来自已记录的 concepts，片段只需给 `summary` 和 `coverage` 之类的额外顶层字段。
- 日志门槛：生成某阶段要求之前的阶段都已记录、该阶段尚未记录；review 要求五个阶段齐全。输出路径已存在时拒绝（`output_exists`）。
- 文档：`references/workflow.md` 新增"Building the stage notes with notes_build.py"一节；SKILL.md 第 7 节和包 README 提到该脚本。
- 测试：新增 `tests/test_notes_build.py` 14 个，共 268 个；用编造的句子。

## 0.19.0（2026-10-27）

读者设计的三项（计划第三节 #12–#14）和三次完整运行记下的运行层待改项（第四节 #15–#19）。依据是 KnowledgeGain（预印本，有受控人类实验）：模拟读者只凭自己的笔记作答并给"不知道"选项时，答题分布更接近真人；本版把这个记忆瓶颈做成可记录的 recall 事件，并给前缀读者一个"说不出来"的出口。命令行只增不改；运行格式 5 和日志 schema 5 不变（recall 记录是运行目录下的新子目录，主路径从不读取；`recall_questions`、`recall_sequences`、`cannot_place` 都是可选字段）。

- 遮罩阅读的 recall 事件：`dispatch_reader.py masked --recall-every N --recall-questions FILE`（默认 0 关闭；FILE 是题目数组，或 checks 笔记文件，取其 `checkpoint_plan` 里带 `recall_questions` 的 masked-sequential 条目，`--recall-plan-id` 可指定一条）。每记录 N 个窗口（查阅不计），把 `after_block` 已显示且未问过的题连同 carry_memory 发给一个新上下文，包里没有任何窗口文本，也没有答案；运行结束时补问剩下的题。每题 `id`、`after_block`、`question`、`options`（至少两项，恰好一个逐字的 `I don't know`）、`answer`。读者逐题抄一个选项进 `choice` 并列出依据的笔记 id；`masked_reader.py` 新增 `recall`/`recall-record`，把包、回答、带答案的题目和回执写到 `<run>/recalls/NNNNNN/`，回执记每题 `correct`/`wrong`/`idk` 并绑定到它跟随的显示事件回执；`load_recalls` 重放校验，主路径的下一个包有无 recall 都一样。summary 多 `recalls`（每次的 wrong 和 idk 题号）。`assets/prompts/masked.txt` 加 recall 包的作答要求（只凭笔记、不会就选不知道、不从背景知识重建）；`review_steps.py` 在 checks 阶段校验计划项的 `recall_questions`（块在纳入范围、选项与答案的形状），reconcile 阶段的 masked 检查点可带 `recall_sequences` 绑定 recall 记录文件；`references/masked-reading.md` 新增 5b 节写依据和限制（题目是编辑看着全文选的；答错只说明笔记没带上，不说明人会忘；按回执里的 `notes_dropped`、`since`、`sources` 判定后才记 `lost_in_notes`），`staged-review.md` 第 3、4 节和词表写明怎么记。
- 前缀读者的 `cannot_place`：`assets/prompts/prefix.txt`（和 workflow.md 里的同一段）要求读者把读到这里安放不了的名词、缩写和指代单独列出（`anchor` 为可见原文，`note` 一句），不要求成为 issue，宁可说不知道也不要推出答案；`review_packets.py check-observation` 接受该可选字段，校验引文为可见文本，返回 `cannot_place_count`；`output-contract.md` 写明。
- 报告模板的"验证"一节加两条：读者模型及其在本次运行中的提问倾向（为换模型比较而记，不是模型属性）；recall 事件的数量、答错和答不知道的题数及其中成为 `lost_in_notes` 的项。
- `review_steps.py corrected-run --from <journal> --index <index> --out <journal-2> --restart-at <stage> [--reason]`：把源日志的 00-start 和 `--restart-at` 之前各阶段的笔记与回执逐字节复制到新目录（链两端都重放校验），写封印的 `supersedes.json`（被取代的日志、重录起点、复制的回执哈希、源日志已记录的阶段、源是否已 ready、理由，连带更早的 supersedes 链），从该阶段起重新记录；`ready` 回执带 `supersedes`、`restart_at`、`supersedes_sha256`，`load_run` 遇到被改动的 `supersedes.json` 拒绝。`staged-review.md` 的"Correct"一条改为引用该命令，并说明换读者画像、版本或范围仍要 `start` 新运行。之前只能手工开 journal-2。
- `dispatch_reader.py masked --until-complete [--max-restarts N]`（默认 5）：格式、预算或引文更正用尽后的停止在同一进程内自动续跑（重试事件标 `E06r1`、`E06r2`），直到 `Run complete`、`--max-events` 或重启次数用尽；助手直接拒绝的回答不续跑。summary 多 `restarts`，loop 里记每次 restart。运行目录写 `dispatch.pid`（进程号、开始时间、events 目录），另一个活着的进程持有时拒绝启动，陈旧文件覆盖，结束时删除；完成与否看 summary 的 outcome 和 pid 文件是否还在，不再用 `pgrep -f`。
- `extract_pdf.py case --include FILE`：只含纳入块（FILE 是 scope.json、块 id 的 JSON 数组或每行一个 id 的文本），窗口按纳入块划分，资产的 `referenced_by` 去掉被排除的块，`encountered_by` 落到被排除块时改为同页最近的纳入块，同页没有则取后面第一个纳入块；报告多 `excluded_blocks` 和 `references_only_from_excluded_blocks`。
- `case` 把被页断开的段落并入同一窗口：sidecar 里相邻、都是 paragraph、后块页码更大、前块不以句末标点（`.!?:;…。！？` 及其后的引号或括号）结尾的两块不再被窗口边界分开；报告多 `page_joined_pairs` 供编辑核对。
- `postprocess` 的行号栏删除扩展到 1–2 位数字：至少 5 个逐一递增的整数（1–4 位）组成的行整行丢弃（ACL 前几页的 `1 2 3 …`）；三个数的行和非连续的数列仍保留。
- 模板：`assets/notes/checks.json` 的计划项加 `recall_questions`，`reconcile.json` 的 masked 检查点加 `recall_sequences`。SKILL.md、两份 README 和 evidence-and-tools.md 的 KnowledgeGain 一行同步。
- 测试：新加 25 个（dispatch_reader 8、review_steps 5、extract_pdf 7、masked_reader 4、review_packets 1），共 254 个。#12 用假读者跑 3 窗 + 2 次 recall 的端到端用例，#16 用失败三次再成功的假 `claude`。测试里只用编造的句子。

## 0.18.0（2026-10-27）

依据 2026-10-27 的文献梳理把保真审计和改写规则收紧：改写模型把"可能"改成"是"的概率是反向的 1.5–2 倍且多轮累积（Nature Human Behaviour 2026；arXiv 2606.07951），被要求"检查主张"时又会加无依据的限定语（arXiv 2610.11355），自评自改没有外部信号时更差（Huang 等 ICLR 2024；Kamoi 等 TACL 2024），LLM 判官的偏好判断一致性低且受顺序影响（Jourdan 等），通用模型过度编辑（CoEdIT、FineEdit），超额词表只给下界（Kobak 等 Science Advances 2025）。日志 schema 升到 5：新字段对新日志必填，0.17 的 schema 4 日志仍可用本版脚本重放（审计文件可以没有 `hedges`、`added_qualification`、`audit_round`，repairs 可以没有 `edit_scope`，action 和作者问题不查格式）。

- 保真审计逐个 hedge 比对：`dispatch_reader.py audit` 组装输入时从 `original` 抽出限定词和条件短语（may、might、could、suggest、appear to、associated with、under … conditions、in N of M、if、approximately 等，正则列表 `HEDGE_PATTERNS` 放在 `review_packets.py`，`find_hedges` 按首次出现去重；`--hedge-list` 可加本领域的写法），写成 `hedges_in_original` 随输入送审；`assets/prompts/fidelity-audit.txt` 要求审计员对每一项报 kept / strengthened / removed 写进 `checks.hedges`，任一项不是 kept 就把 `claim_strength` 或 `uncertainty` 记为 changed。脚本的形状检查和 `review_steps.py` 的记录校验要求一致：每个由脚本从原文抽出的 hedge 都有报告（自定义模式吞掉内置词时按子串放过）、同一词不重复、不是 kept 的项必须伴随 changed、报 kept 的项必须在替换句里还留有词表里的某个限定词或该词本身（词表里的同义替换算 kept，直接断言不算；词表外的同义词要么改用词表里的写法，要么报 removed）；派发脚本先按同样规则要求审计员更正，记录时不会再因同一原因失败。`--hedge-list` 的模式不得匹配空串、不得带内联标志，装入时与内置列表合编检查。
- 审计第十项 `added_qualification`：改写新增而原文没有的限定语、让步、免责短语，basis 里没有对应块就是 changed；`assets/notes/fidelity-audit.json` 的 `checks` 多这一项和 `hedges` 数组，顶层多 `audit_round`。schema 5 的审计 `checks` 必须正好是十项加 `hedges`，schema 4 的审计可以是原来的九项。
- 多轮措辞每轮对照原文：审计文件记 `audit_round`（`dispatch_reader.py audit --round N`，编排器第二版传 2）；`review_steps.py`（schema 5）要求审计的 `original` 至少一条与候选锚点、候选证据锚点或决定证据锚点同块且引文相互包含，所以第二版、第三版措辞只能对照稿件原文，不能对照上一版（上一版的句子不是稿件文字，锚点校验本来就拒绝；与候选无关的另一段稿件文字现在也拒绝；在术语首次出现处加同位说明的修改引证据锚点即可）。编排器在预检时做同样的锚点检查。
- 改写指令任务化带范围：repairs 的 edit 项必填 `edit_scope`（pointer、apposition、term、reorder、split、sentence 之一；move 和 author_question 不得带）；`references/wording-and-sentences.md` 的"Output exact improvements"和 `staged-review.md` 第 6 节写明生成措辞的指令必须是"只改 X，不改数字、条件、因果词"，不是"润色这段"；服务器 repairs 提示词同步。
- 改动量阈值：`difficulty_features.py compare` 新增不依赖 spaCy 的 `lexical` 一组——改动词数与原句词数之比 `edit_ratio`（difflib 词级对齐，替换段按较长一侧计）、`edit_weight`（0.2 以内 light、0.5 以内 medium、超过 0.5 heavy）、type-token 比、平均词长，替换句词汇更单一或词更长时给 `advisory_flags`；比较结果现在带 `original` 和 `proposed_wording` 原文；`--lexical-only` 只算这些，没有 spaCy 也能运行。repairs 项新增 `compare_path` 和 `heavy_edit_reason`：`edit_scope` 为 `sentence` 且有措辞时必须附 compare 结果，附上的结果 `edit_weight` 为 heavy 时 edit 项必须写 `heavy_edit_reason`，否则拆成多条。改动词数把插入也算在内，所以纯增写（例如给 20 词的句子加 12 词的同位说明）也可能到 heavy，这时理由一句即可。编排器对每条带措辞的修改在 `audits/<id>.features.json` 写词级比较并填 `compare_path`；heavy 又没理由的 edit（包括同时没过审计的）作为 `edit_feedback` 回传重写一次，仍如此就撤回措辞（`wording_withheld_reason` 写明比值），`summary.json` 的 `stages.repairs` 多 `withheld_heavy_edits`。
- 评审与改写分调用：`references/workflow.md` 新增"Diagnosis and wording in separate calls"，规定 decisions、repairs、审计是三次没有共享上下文的调用，不在一次调用里既选优又改写；`fidelity-audit.txt` 首句改为被审文本是"他人提交的改写"，审计员未参与编辑。
- 成对比较换序：`staged-review.md` 第 5 节规定任何"哪版更好"的成对判断两种顺序各跑一次、不一致记 undetermined，第 6 节对两条都通过审计的措辞沿用同一规则，第 7 节和 `assets/review-report.md` 规定报告只写可描述的差异（更短、更早、少一个未定义词、条件已写明），不写"更好"，并在验证一节列出成对判断和审计轮次、hedge 计数、被撤回的措辞。
- 超额词提名：新增 `assets/excess-vocabulary.json`——Kobak 等（Science Advances 2025，DOI 10.1126/sciadv.adt3813）公开的 900 个超额词标注表（MIT 许可，出处、数据文件、检索日期写在文件里）中标为风格词、且 2024 年频率超过 2021–2022 线性外推（差 > 0.01 或比 > 1.5，用作者的逐年计数矩阵算）的 366 个词，按词性分组（动词 245、形容词 51、副词 19、名词 38 等），每个词带 2024 年的频率比和频率差；论文自己报 379 个，边缘有出入，文件里写明。`difficulty_features.py nominate` 对每个块多一列 `excess_vocabulary` 计数（默认读该文件，`--excess-vocabulary` 换文件，`--no-excess-vocabulary` 关闭），不进 z 分数排名；`wording-and-sentences.md` 新增"Excess-vocabulary nomination"一段：只提名不定罪，三条限制（词表是下界、分不清作者风格与机器风格、作者回避致过时），不得把计数当"这句是机器写的"证据，也不把"去 AI 腔"当审稿目标。
- `check-final` 校验每条 issue 的 `action` 非空且含本稿的块 id（块 id 前后紧贴中文也认），`needs_author` 项的 `author_question` 必须以问号结尾（英文或中文问号，后面可跟引号或括号）；repairs 记录时做同样两项校验（schema 5），`references/output-contract.md` 写明。
- `references/evidence-and-tools.md` 新增两个表，按现有"借什么 / 不能支撑什么"格式：已评审条目 18 条（Nature HB 2026、Nature MI 2026、NEJM AI 2024、Findings of ACL 2024 SWIF²T、Findings of EMNLP 2025 ClaimCheck 与 FineEdit、Science Advances 2025 与 2024、Scientometrics 2026、CoEdIT、XtraGPT、Du & Hashimoto 2025、TACL 2024 Kamoi、ICLR 2024 Huang、Findings of EMNLP 2023 Oh & Schuler、CoNLL 2024、PLoS Comput Biol 2024、J Biomed Inform 2024），预印本另列一表标"not peer reviewed"13 条。每条链接 2026-10-27 打开过（三个出版社页面拒绝命令行抓取，用浏览器确认）；J Biomed Inform 一篇用 PMC 链接。TAACO 一行补一句期刊证据。
- SKILL.md 第 5–7 节和两份 README 同步；`difficulty_features.py` 版本 0.13.0。
- 测试：三个已有文件的夹具按新字段更新（审计加 `hedges`、`added_qualification`、`audit_round`，edit 加 `edit_scope`，action 加块 id，schema 5），新加 39 个（review_steps 14、dispatch_reader 11、review_packets 3、difficulty_features 9、orchestrator 2 并扩展端到端用例），共 229 个。测试里只用编造的句子。

## 0.17.0（2026-10-27）

同一稿件、同一技能的两套运行（Claude：11 个短前缀读者加遮罩阅读，侧重首读阻碍和术语；Codex：4 个长前缀读者，侧重主张强度、公式反例和引文核对）出入很大，原因是技能没有规定检查阶段的最低清单、阅读笔记里的问题可以无声丢失、接受项不带措辞没有后果、读者设计没有最低要求、抽取断字没有复原、引文核查没有触发条件。这一版把这六处写进校验或文档。日志 schema 升到 4：checks 笔记多了必填字段，repairs 笔记多了条件必填字段，0.16 的日志用 0.16.3 的脚本重放。

- checks 阶段：每个纳入块的 passage 新增必填 `claim_check`，是三个非空字符串的对象——`claim_strength`（绝对或比较性主张的强度与依据）、`counterexample`（对该块每个公式、指标、判定规则的一次反例尝试）、`citation_check`（承担比较或新颖性的引文是否需要查原文）；没有可查内容时也要写明"本块无"及理由。`record` 和 `check-final`（经 `load_run` 重放各阶段）都校验字段存在且非空。`references/review-rubric.md` 新增 4b 节说明三类检查，`staged-review.md` 第 3 节写入字段要求，服务器 checks 提示词引用该节并要求返回该字段。
- 阅读→检查的账目：`record --stage checks` 校验 reading 笔记里每条 `open_questions` 都被某个候选引用（候选的 `question` 原样包含该问题，或候选可选的 `open_questions` 数组按 `block_id`、`question` 列出），否则必须出现在 checks 笔记新增的必填 `no_candidate` 数组里（`block_id`、`question`、`reason`）。没列、列了阅读没提的问题、同一问题列两次、候选已引用又列进 `no_candidate`，都拒绝。编排器按批把本批块的 open questions 交给编辑并逐批做同样的账目，合并后写进 `no_candidate`。
- repairs 阶段：`kind` 为 `edit` 而 `proposed_wording` 为 null 的修改必须给非空的 `wording_withheld_reason`；带措辞的修改、`move`、`author_question` 不得带这个字段。`ready` 和 `check-final` 重放时同样校验。编排器预检时对待审计的 edit 填临时理由，审计两次不过转为作者问题时清掉该字段，repairs 提示词写明规则。
- `references/workflow.md` 新增"检查点设计的最低要求"：至少一个引言内的短前缀、至少一个节末的长前缀；记录读者模型、effort 和作答语言；写明不同模型的提问倾向不同（一个只问逻辑，一个只问首读阻碍），某个检查点"没提问"只是弱证据；遮罩阅读对约 13,000 词以下的稿件可选。SKILL.md 第 3 节加同样的最低要求。
- `extract_pdf.py postprocess` 新增 `--pdf`（用 `pdftotext` 取文字层，另存为 `<out>.text-layer.txt`）或 `--text-layer`（现成文件）：以文字层的词为词表，只处理不在词表里的 token，且只改成文字层确有的文本——连写拆开（两半都是词且在文字层里相邻）、断开合上（合并后是词）、多余连字符去掉（文字层里有不带连字符的整词）、缺的连字符补回（文字层里另有带连字符的写法）、多了或错了一两个字母的词按前后各两个已知词在文字层里定位改回；行尾连字符两种读法都可能时不动；行内公式、行内代码、URL、LaTeX 命令、链接不碰；表格、公式块、代码块不碰。每处改动写进抽取说明（`ordinal N: 'blie' -> 'lie'`），未能确认的 token 列为 Uncertain，page sidecar 的 sha256 按改后的段落计算。没给文字层时说明里写明未检查断字。`postprocess` 新增 `--pdftotext`、`--timeout`。
- 引文抽查：`workflow.md` 新增"Citation spot-check"一节，定义承担比较或新颖性的引文要核对原文摘要或引言，记录到运行目录的 `citation-checks.json`（字段 `citation`、`claim`、`source_checked`、`verdict`、`note`；模板 `assets/notes/citation-checks.json`）；SKILL.md 规定研究提案默认做，稿件审稿按需做。
- 最终报告：`assets/review-report.md` 的验证一节加候选计数（接受、作者问题、合并、驳回），0 驳回要写一句解释；`staged-review.md` 第 7 节、SKILL.md 第 7 节和服务器 report 提示词同样要求，编排器把 `decision_counts` 交给报告步骤。
- `scripts/setup_mineru.sh`：先 `mineru server start`（服务未运行时）再 `telemetry disable` 和 `config set parse_server.local.mode managed`，改了模式后 `server restart`；之前这两条在服务未启动时都报 `Local mineru server is not running`。`--check` 行为不变。两份 README 的手动命令顺序同步。
- 小修：SKILL.md 的 `extract` 命令写出 `--timeout`（传给 `mineru parse --wait`），`postprocess` 命令带 `--pdf`；`staged-review.md` 末尾新增"Field vocabularies"表，列出 `scope.task`、checkpoint 的 `mode` 和 `figure_policy`、`record_sequence` 的取值范围、`observation.classification`、`decision.status`、`category`、`severity`、`confidence`、`repair.kind`、audit 的 verdict 和 checks 取值；`masked-reading.md` 第 2 节说明 `case` 按纳入块过滤后资产的 `encountered_by` 和 `referenced_by` 必须指向案例里的块。
- 测试：三个已有文件的夹具按新字段更新（checks 的 `claim_check` 与 `no_candidate`、repairs 的 `wording_withheld_reason`、schema 4、安装脚本的新顺序），新加 23 个（claim_check 缺失、缺键、空值与非对象；open question 的覆盖、`no_candidate` 的各种拒绝；edit 无措辞无理由、理由为空、措辞与理由并存；schema 3 拒绝；断字复原的每条规则、保护区、sidecar 哈希、说明文本、命令行；安装脚本先启动服务再改遥测与配置），共 190 个。

## 0.16.3（2026-10-26）

一键安装本地 MinerU，让只有 Claude Code 的使用者把 GitHub 链接交给宿主就能装完整套环境。已有脚本的命令行、文件格式不变。

- 新增 `scripts/setup_mineru.sh`：幂等地检查并完成 MinerU 的安装与启动。步骤：`uv` 缺失时退出码 2 并给提示（不替使用者装 `uv`）；`mineru` 不在 PATH 时 `uv tool install "mineru==4.0.12" --python 3.12`（已装其他版本时只报告，不替换）；`mineru-kit models verify --tier standard` 失败时才下载模型；telemetry 未关时关闭；`parse_server.local.mode` 不是 managed 时设置并标记需要重启；服务未运行时 `server start`，模式改过时 `server restart`；然后轮询 `server status --json` 直到 `running`、`local.healthy`、非 `starting`、`mode` 非 off，默认最多等 180 秒。退出码 0 就绪、1 未就绪、2 缺前提。`--check` 只报告每一步会做什么，不改任何东西；`--version`、`--tier`、`--python`、`--wait` 可改默认值。脚本把 `~/.local/bin` 临时加进 PATH，从不使用 `--remote`。
- `extract_pdf.py`：找不到 MinerU 和解析服务未就绪两处提示都先指向 `scripts/setup_mineru.sh`，手动命令列表保留在后面。
- SKILL.md 第 1 节第 4 步、包 README 的 MinerU 一节和根 README 的安装步骤改为先运行脚本；根 README 加一段可直接贴给 Claude Code 的安装请求（一步 `claude plugin install --marketplace <链接>` 加运行脚本）。
- 测试加 7 个（`tests/test_setup_mineru.py`，用临时目录里的假 `uv`、`mineru`、`mineru-kit` 记录调用并模拟状态：缺 uv 退出 2 且不跑任何命令；全新机器按顺序安装、下载、关遥测、设模式、启动；已就绪时只执行只读命令；改模式后重启而非启动；`--check` 不改状态；`--check` 就绪时退出 0；其他版本只报告不替换），共 167 个。

## 0.16.2（2026-10-26）

在一次完整的七阶段审稿（28 页 ACL 投稿，8 个前缀检查点、29 窗遮罩阅读、45 次保真审计）里发现的四处修补。命令行、文件格式、日志 schema 不变。

- `extract_pdf.py extract` 给 `mineru parse` 传 `--wait <timeout>`：之前 MinerU 的默认等待是 60 秒，28 页的稿件会被当作解析失败报告。等待时长取自 `--timeout`（整数秒）。
- `extract_pdf.py postprocess` 删除被抽成文字的投稿行号栏：连续 5 个以上 3–4 位整数组成的行（ACL/EMNLP 模板的行号，如 `001 002 003 …`）整行丢弃，并在抽取说明里记 `Dropped N line-number gutter line(s)` 和各段范围。之前这些行会被 `index` 当成正文块，使检查点前缀包和遮罩窗口里出现数字串。
- `dispatch_reader.py`：读者回答里的锚点引文与原文不完全一致（`check-observation` 报 `quote is not exact text` / `not an exact substring`，多见于抽取把一个词断成两半的位置）现在按可更正失败处理（anchor 提示，带原回答重提一次），不再直接拒绝整次调用。
- `dispatch_reader.py masked`：一次运行在某个序号被拒绝停止后再续跑，重试的序号标为 `E06r1`（再失败 `E06r1b`…），不再因为 `events/E06.packet.json` 已存在而拒绝续跑。
- 测试加 3 个（行号栏删除与说明；不精确锚点第二次更正通过；续跑使用 r1 标签），`--wait` 由已有的 extract 测试覆盖，共 160 个。

## 0.16.1（2026-10-26）

- `dispatch_reader.py` 的 claude 运行时不给 `--model` 时默认 `claude-opus-5-5`（常量 `CLAUDE_DEFAULT_MODEL`）；`--model` 仍可覆盖。codex 和 http 运行时不变。本机实测 `claude -p --model claude-opus-5-5` 在受限模式下可用。
- 测试加 1 个（默认模型出现在命令行和出处记录），共 157 个。

## 0.16.0（2026-10-26）

打包为插件：同一个 skill 目录可以从 Claude Code、Claude Desktop 的 Code 标签和 OpenAI Codex 直接安装；MinerU 不可用时可以显式降级为纯文本抽取。脚本的命令行只增不改，文件格式不变。

- 仓库布局：包目录从 `review-academic-writing/` 移到 `skills/review-academic-writing/`（git mv，历史保留）。仓库根新增 `.claude-plugin/plugin.json`（name `review-academic-writing`，version 与 VERSION 同步，Apache-2.0）和 `.claude-plugin/marketplace.json`（marketplace 名 `infinitywings`，一个条目，source `./`，即仓库本身就是插件）；`.agents/skills/review-academic-writing` 是指向同一目录的符号链接，供 Codex 在仓库内发现（Codex 跟随符号链接；没有符号链接支持的 Windows 检出会得到一个文本文件，这时改用 `$skill-installer` 或复制）。`agents/openai.yaml` 在包内的位置不变。`claude plugin validate .` 对仓库根通过，`claude --plugin-dir . plugin details review-academic-writing` 列出一个 skill。
- SKILL.md、`references/masked-reading.md`、`references/staged-review.md` 里给宿主模型执行的命令，路径从 `<skill-dir>` 改为 `${CLAUDE_SKILL_DIR}`；Claude Code 加载 SKILL.md 时替换成实际目录。SKILL.md 加一句：在 Codex、手动安装或 references 里未展开时，用包含 SKILL.md 的目录代替。frontmatter 仍只有 name 和 description。
- `extract_pdf.py extract` 新增 `--fallback pdftotext|pdfplumber` 和 `--pdftotext`：找不到 MinerU 可执行文件、无法运行，或 `server status --json` 判断未就绪时，用 poppler 的 pdftotext（按换页符分页）或 pdfplumber 做纯文本抽取，写出带 `<!-- page N of M -->` 的 Markdown，首行 `<!-- extraction: ... -->` 注释写明是低保真抽取（双栏顺序、上下标、公式、表格、图注可能丢失或并入，没有 OCR）；`extract.json` 记 `extractor`、`fidelity: low`、`fidelity_note`、`mineru_unavailable`、`pages`，`tier` 为 null。`postprocess` 把这条注释从稿件里去掉、抄到抽取说明开头（即 scope 的 `extraction_notes`）；`postprocess` 的响应和 MinerU 路径的 `extract.json` 都多 `fidelity` 字段（MinerU 为 `standard`）。默认不降级：行为与之前一致，退出码 2 并打印启动命令，只在末尾多一句提示 `--fallback`。MinerU 就绪时忽略 `--fallback`；没有文字层的 PDF 拒绝写出稿件。找不到 MinerU 的提示改为 `uv tool install` 的安装命令。
- README：安装一节改为三种方式（Claude Code / Desktop 经 marketplace 安装、`claude --plugin-dir` 本地测试、Codex 的 `.agents/skills` 与 `$skill-installer`、手动复制），MinerU 一节补降级说明；根 README 同步。`references/plugin-extension.md` 开头注明插件清单已存在、服务组件仍未实现。
- 测试加 8 个（降级 Markdown 与说明传递 2 个；extract 命令 6 个：无可执行文件时退出 2、服务未就绪走 pdftotext 并经 postprocess、无可执行文件走 pdftotext、假 pdfplumber 模块、MinerU 就绪时忽略降级、无文字拒绝），共 156 个。

### 兼容性

已复制到 `~/.claude/skills/` 的旧副本不受影响；重新复制时源路径改为 `skills/review-academic-writing/`。六个脚本已有的命令行、运行格式、日志 schema 不变。

## 0.15.0（2026-10-26）

本地部署整理：读者派发可走 Codex 订阅，MinerU 就绪判断改读结构化状态。命令行、文件格式和已有运行时的行为不变。

- `dispatch_reader.py` 新增 `--runtime codex`：调用 `codex exec --ignore-user-config --ephemeral --sandbox read-only --skip-git-repo-check --json -`，提示从 stdin 读入，角色句前置在提示开头并写进出处记录（Codex 没有 system prompt 开关）。解析 `--json` 事件流取线程 id、最后一条 agent_message、用量和命令执行记录；出现任何 `command_execution` 事件，这一次调用按"被拒绝"处理，不进入更正协议。`--model` 透传，`--effort` 设为 `model_reasoning_effort`，`--codex` 指定可执行文件，默认超时 900 秒。`--effort` 的拒绝信息改为"claude 和 codex 运行时"。实测：`--ignore-user-config` 把 Codex 的固定上下文从 24k 降到 18k token；一次审计调用 7.4 秒，verdict preserved，事件流无命令执行。
- `extract_pdf.py` 改用 `mineru server status --json` 判断就绪：`running`、`parse_server.local.healthy`、`starting`、`mode`、`managed_running` 五个字段，错误汇总里的历史计数不再影响判断。之前的文本正则在子进程里被表格截断（`runni…`）、又被 `engine_unavailable` 里的 `unavailable` 误判为未就绪。无 `--json` 的旧版 MinerU 退回文本判断。`extract.json` 的 `server_status` 改为本地解析服务的精简字段，不再存整张状态表。
- README：MinerU 改为 `uv tool install` 安装（可执行文件进 `~/.local/bin`，不再放在项目目录 `tools/mineru-env`，那个目录在清理时丢过一次）；说明 MinerU 不是语言模型，编辑和读者仍由订阅的 Claude Code 或 Codex 担任；新增"读者运行时（Codex 订阅）"一节。SKILL.md 和根 README 的派发说明补上 codex 运行时。
- 测试加 8 个（codex 运行时 4 个：审计经 codex、命令执行被拒且不重发、config 与可执行文件校验、事件流解析；MinerU 就绪判断 4 个：JSON 优先、本地服务缺失、文本回退、状态摘要），共 148 个。

## 0.14.1（2026-10-26）

编排器的一处文件名收紧，其余不变。

- reconcile 阶段模型新增的候选 id 之后会成为审计文件名（`audits/<id>.audit.json`）：现在只接受字母、数字、`_`、`-`（最长 32 个字符），不合规的回答带原话重提；审计前再核对一次文件名并确认路径仍在 `--out` 目录内。checks 阶段的 id 本来就由控制器重编号，不受影响。
- 测试加 1 个（id 为 `../C05` 的回答被拒并重提），共 140 个。

## 0.14.0（2026-10-26）

新增 `server/`：在只有 OpenAI 兼容接口的服务器上全自动跑完整个审稿流程，编辑角色由模型按模板逐步扮演（`docs/server-deployment.md` 实施顺序第 2 步）。三个核心脚本和 `dispatch_reader.py` 只作为库导入，行为、命令行和文件格式都不变。

### 新增

- `server/orchestrator.py run --manuscript --out --config [--reader-config] [--masked-windows N] [--masked-budget N] [--prefix-checkpoints N] [--batch-blocks N] [--task] [--profile] [--masked-profile] [--extraction-notes] [--language]`。顺序：index → scope → start → reading（分批）→ checks（分批）→ 派发读者（checks 计划里的前缀检查点、首几窗的一次遮罩运行、一个分支）→ reconcile → decisions → repairs（每条替换句经独立审计，不通过回传重写一次，再不通过转为作者提问）→ ready → review.json（check-review、check-final）→ report.md → summary.json。
- reading 和 checks 按 `--batch-blocks` 个块分批调用，每批只看本批全文和其余块的一行摘要；控制器合并数组、重编号概念（K01）、计划（P01）、候选（C01），每批先用 `review_steps` 的校验函数预检再 `record`。
- 助手拒绝时同一步带原话重新提问，最多三次；仍失败就停下，日志保持原样，`summary.json` 的 `failure` 写阶段、错误和该查看的文件，退出码 1。reconcile、decisions、repairs 三步和读者派发之前都断言 `02-checks.receipt.json` 存在；`log.jsonl` 按时间记录 `checks_frozen`、`reader_dispatch`、`stage_recorded` 等事件。
- `server/llm.py`：编辑端客户端，复用 `dispatch_reader.py` 的 `HttpRuntime`（同一配置文件、同样的 429/5xx 重试和拒绝重定向），只换系统提示；每次调用写 `<label>.prompt.txt`、`.cli.json`、`.response.raw`、`.response.json`、`.provenance.json`，密钥只从环境变量读、不进任何文件。
- `server/prompts/`：scope、reading、checks、reconcile、decisions、repairs、review、report 八个模板，用 `{{section:文件|## 标题}}` 和 `{{file:路径}}` 在渲染时原文装入 references 的对应小节和 `assets/notes/` 的空白模板，并写明要返回的 JSON。review 模板只给总述和问题顺序，`review.json` 的字段由记录拷贝。
- `review.json` 多带 `initial_reader_question`、`affected_locations`、`concept_ledger`（checks 的概念记录）、`execution_mode`、`coverage`；`check-review` 和 `check-final` 对这些附加字段的态度不变。

### 文档

README 新增"服务器全自动运行"一节（命令、顺序、重试、目录、模板机制、假端点测试的边界）；`docs/server-deployment.md` 实施顺序第 2 步标为已完成（假端点全流程测试通过，真实端点待跑）。

### 测试

新增 `tests/test_orchestrator.py`（5 个）：线程里的标准库 `http.server` 假端点按提示内容扮演编辑、读者和审计，在四块小稿件上跑完整个流程（两批 reading/checks、一个前缀检查点、两窗遮罩、一个分支、三次审计），断言日志文件清单、checks 回执早于任何读者文件（mtime 和 `log.jsonl` 顺序）、reading 第一次回答不是 JSON 和第二次漏一块时下一条提示带控制器更正说明和助手原话、审计两次不通过的修改转成作者提问、`summary.json` 的字面计数（13 次编辑调用、7 次读者调用、2 次重试）；另外测一步四次都失败时停在 decisions 且日志完整、模板渲染原文引用小节、输出目录已存在或密钥变量缺失时不发任何请求。共 139 个。

### 兼容性

运行格式、日志 schema、六个已有脚本的命令行均不变。`server/` 需要 Python 3.10 以上（与脚本相同）和 `scripts/` 在同一包目录内。

## 0.13.1（2026-10-26）

http 运行时的两处传输安全收紧，其余不变。

- 重定向一律拒绝：3xx 响应算这一次调用失败（`parse_error` 为 `HTTP 302 (redirect refused: ...)`），请求不会带着 Authorization 头发到另一个地址。
- `base_url` 用 `http://` 且主机不是回环地址（localhost、127.0.0.1、::1）而又配置了 `api_key_env` 时，stderr 打一行明文传输警告，并写进 `provenance.json` 的 `transport_warning`；不阻止，因为设计文档里的内网端点就是 `http://host:8000/v1`。
- 测试加 2 个（拒绝重定向、警告判断），共 134 个。

## 0.13.0（2026-10-26）

`dispatch_reader.py` 新增 `http` 运行时：把同一份通用提示和 packet 发到 OpenAI 兼容的 `POST /v1/chat/completions` 端点，供没有 Claude Code 的服务器使用（`docs/server-deployment.md` 实施顺序第 1 步）。默认运行时仍是 `claude -p`，其他脚本不变。

### 新增

- `--runtime claude|http`（默认 claude）和 `--config PATH`。配置是一个 JSON 文件：`base_url`、`model`、`api_key_env`、`temperature`（默认 0）、`max_tokens`、`json_mode`、`timeout_seconds`（默认 300）、`extra_headers`，可选 `retry_backoff_seconds`、`price_per_token`、`ca_file`。未知键、文件里的 `api_key`、`extra_headers` 里的 `Authorization` 都拒绝。
- 密钥只从 `api_key_env` 指定的环境变量读取；变量未设置时以退出码 2 结束并说明变量名。密钥不进任何输出文件，`provenance.json` 只记录变量名。
- 请求：system 消息与 claude 运行时相同，user 消息是通用提示加 packet，`temperature`、`max_tokens` 来自配置，`json_mode` 为 true 时带 `response_format: {"type": "json_object"}`。结果取 `choices[0].message.content`，代码围栏照旧剥掉。`--model` 覆盖配置的 model，`--timeout` 覆盖 `timeout_seconds`，`--effort` 对 http 运行时报错。
- 重试：HTTP 429、5xx 和连接失败在同一次调用内按 1 秒、2 秒退避重试，最多三次，`Retry-After`（秒数或日期）优先，上限 60 秒；每次尝试的时间、秒数、状态码、错误、等待记录在 `provenance.json` 的 `attempts`。三次失败或 4xx 时这一次调用算解析失败，进入原有的更正协议。
- 出处记录：`runtime: "http"`、`base_url`、`url`、`model`、`api_key_env`、`request`、`http_status`、`attempt_count`、`attempts`、`response_id`、`response_model`、`finish_reason`、`usage`、`input_tokens`、`output_tokens`、`cost_usd`（null，除非配置给出 `price_per_token`）、`error`，隔离说明为 `bare chat-completions request with no tools; isolation by request content, not by sandbox`。`session_id` 是响应的 id，写进遮罩回执的 `agent_id`；审计文件的 `auditor.agent_id` 为 `http-` 加 id 去掉 `chatcmpl-` 前缀后的前 12 个字符。

### 调整

- 两个运行时的 `provenance.json` 都多一个 `runtime` 字段（`claude` 或 `http`）。claude 运行时的其他字段、文件集、命令行参数和更正协议不变；`--timeout` 不给时仍为 900 秒。
- 运行时失败（claude 非零退出，或 http 传输失败）时，`parse_error` 写运行时的失败原因（如 `HTTP 503 after 3 attempts`），不再先写对失败输出的 JSON 解析错误；更正说明里的原因随之更清楚。

### 文档

README 新增"服务器运行时（OpenAI 兼容接口）"一节（配置示例、环境变量、重试、出处字段），第 4 步一句指引；SKILL.md 第 3 步一句指引；仓库根目录 `docs/server-deployment.md` 实施顺序第 1 步标为已完成（假端点测试通过，真实端点待在服务器上跑）。

### 测试

`tests/test_dispatch_reader.py` 新增 18 个用例：线程里的标准库 `http.server` 假端点按请求计数返回预设的 chat-completions 响应，覆盖前缀派发通过 check-observation、两窗遮罩循环、预算更正、500 后 200 的重试、带 `Retry-After` 的 429、三次失败后进入更正协议、4xx 不重试、非 JSON 内容在第二次更正、环境变量缺失时退出码 2、任何输出文件不含密钥、无 `api_key_env` 时不发 Authorization 头、价格表填 `cost_usd`、审计的 `auditor`、缺 `--config` 或带 `--effort` 时报错、未知配置键、`Retry-After` 解析，以及 claude 运行时带 `--config` 时报错。共 132 个。

### 兼容性

运行格式、日志 schema、五个已有脚本的命令行均不变。`dispatch_reader.py` 旧命令行（不带 `--runtime`）行为不变。

## 0.12.0（2026-10-26）

新增一个可选的句法特征助手，用于提名待查段落和核对替换句。五个已有脚本的行为不变。

### 新增

- `scripts/difficulty_features.py`，两个子命令，依据 Clark、Martin 和 Mahowald（2026，arXiv:2610.29162）第 3.1 节列出的八个与人类加工困难相关的特征：带关系词的宾语关系从句、不带关系词的宾语关系从句、名词转动词、无生命主语配只接有生命主语的动词、按参考语料句长分箱标准化的依存长度、名词堆叠（三个及以上相邻名词）、参考语料中未见的词对、add-k 三元语法意外度（标准库实现，不用 KenLM）。
  - `nominate`：输入 `review_packets.py index` 的 `index.json` 或 Markdown，逐块给出各特征的计数、每千词率、依存长度和意外度，在文档内按 z 分数之和排名，打印前 N 个块和驱动排名的特征，写出 JSON。只排名词数不少于 `--min-words`（默认 20）的正文块。
  - `compare`：输入 `--original` 与 `--proposed`、审计输入文件 `--input`（`candidate_id`、`original` 锚点、`proposed_wording`），或 `--repairs` 加 `--checks`（原句取候选的 anchor 引文），并排列出原句和替换句的各项计数，替换句任一特征更多就标记。标记只是提醒，不是门槛，不代替保真审计。
  - spaCy 延迟导入；没有时以退出码 2 结束并打印安装命令（`uv venv tools/nlp-env`、`uv pip install --python tools/nlp-env/bin/python spacy`、`VIRTUAL_ENV=... python -m spacy download en_core_web_sm`）。`--model auto` 优先 `en_core_web_trf`，否则 `en_core_web_sm`。
  - 输出 JSON 固定带 `scope` 字段：这些是模型侧的候选提名启发式，不是发现，也不测量人类阅读困难。名词转动词（动词词元在同一文本中也作名词出现，或在内置词表中；轻动词除外）和主语有生性（内置动词表和名词表）两项标为 heuristic；依存长度标准化、未见词对和意外度依赖 `--reference`，没有时为 null。

### 文档

SKILL.md 第 5 步（nominate 提名待查段落，compare 作提醒性检查）、staged-review.md 第 6 节（compare 不是门槛，不入日志）、wording-and-sentences.md（八个特征作为提名启发式的一段）、evidence-and-tools.md（该文的借用与未验证之处：没有真人阅读数据，体裁是对话、代码和作文而非学术散文）、README（`tools/nlp-env` 的安装、两个命令、测试计数）。

### 测试

新增 `tests/test_difficulty_features.py`（36 个）：用手工构造的假 token 测试名词堆叠、关系从句、名词转动词、主语有生性、依存长度与标准化、词对表、三元语法模型、z 分数排名、比较标记、输入解析和缺少 spaCy 时的退出码；一个集成用例在 spaCy 和 `en_core_web_sm` 缺失时跳过。共 114 个。

### 兼容性

运行格式、日志 schema、五个已有脚本的命令行均不变。新脚本不写日志，不参与回执链。

## 0.11.0（2026-10-21）

把 2026-10-20 试跑中只存在于临时目录的两段工具整理成脚本。三个已有脚本的行为不变。

### 新增

- `scripts/extract_pdf.py`，三个子命令。
  - `extract`：用本地 MinerU 的 standard 层级解析 PDF。先运行 `mineru server status`，解析服务未就绪时以退出码 2 结束并打印启动命令；拒绝 `--remote`。MinerU 可执行文件来自 `--mineru` 或环境变量 `MINERU`，命令、退出码和服务状态写入 `extract.json`。
  - `postprocess`：清理 MinerU 的 Markdown，供 `review_packets.py index` 使用。合并碎片化粗体（`** 0/42 **` 改为 `**0/42**`，整段加粗被短间隔切开的合并为一段）；段落之间恰好一个空行、段内没有空行；HTML 表格、管道表格、`$$` 公式和代码块各保持一个块，LaTeX 不改；删除在三页以上页首或页尾重复的短行和页码。写出页码对照（每段一条：序号、类型、页码、文本哈希），页码来自 MinerU 的页码注释，没有注释时来自 `--layout` 给出的 `middle.json` 或 `content_list.json`。写出抽取说明，列出删除了什么、哪些段落没有页码、哪些地方没有检查，供 scope 的 `extraction_notes` 使用。
  - `case`：从 `index.json`、页码对照和每窗词数生成 `masked_reader` 的 case。窗口不跨标题，每个块恰好出现一次；图表来自用户给出的列表（编号、页码、路径、标题），`referenced_by` 是正文中提到 `Figure N`、`Fig. N`、`Table N` 的块，`encountered_by` 是该页的第一个块；`--asset-policy` 必填。页码对照与索引的文本哈希不一致时拒绝。输出列出正文提到但列表里没有的图表。
- `scripts/dispatch_reader.py`，四个子命令：`prefix`（生成或读取前缀 packet，派发，运行 `check-observation`）、`masked`（驱动一次遮罩阅读直到完成）、`branch`（从已记录的展示事件发一个追问并记录答案）、`audit`（独立保真审计，写出 `assets/notes/fidelity-audit.json` 形状的文件，`auditor` 由脚本填写）。
  - 唯一的运行时是 `claude -p --restricted --strict-mcp-config --tools "" --setting-sources "" --no-session-persistence --permission-prompts none --output-format json`，`--model`、`--effort` 原样传入。
  - 每次调用在事件目录写 `<label>.prompt.txt`、`.cli.json`、`.response.raw`、`.response.json`（可解析时）、`.provenance.json`（时间、秒数、退出码、命令、packet 哈希、模型、session_id、token、费用、permission_denials、解析错误、隔离说明）。
  - 更正协议：助手拒绝并指明笔记预算，或返回内容不是一个 JSON 对象时，保留原文件，写 `<label>.invalid-reason.txt`，用同一 packet 加一句说明重发。预算说明写出限额、计数方法和"限额的 85%"目标。重发标为 b、c，两次更正后仍失败就停止并说明原因。其他拒绝不重发。
  - 遮罩循环在连续三次查阅没有带来新来源 id 时停止；`--max-events` 限制本次调用次数（含更正）。
  - 结束时打印并写出 `summary.json`：调用数、秒数、费用、每个标签的状态。

### 调整

- 通用提示移到 `assets/prompts/`：`prefix.txt`、`masked.txt`、`branch.txt` 来自 2026-10-20 试跑目录，`fidelity-audit.txt` 由 `assets/fidelity-audit-prompt.txt` 改名而来，内容不变。

### 文档

SKILL.md 第 1 步（PDF 抽取）、第 3 步（读者派发）和第 6 步（审计提示路径），staged-review.md 第 6 节，masked-reading.md 第 2 至 4 节（case 生成、派发循环、预算更正写法），workflow.md 前缀提示的位置，README（MinerU 环境 `tools/mineru-env` 的安装与启动、两个脚本的命令、目录）。

### 测试

新增 `tests/test_extract_pdf.py`（21 个）和 `tests/test_dispatch_reader.py`（13 个），共 78 个。测试只用 Markdown 和 JSON 夹具，不调用 MinerU；`claude` 由放在 PATH 最前面的假程序代替，按计数文件返回预设结果。

### 兼容性

- 运行格式、日志 schema 不变：`masked_reader.py` 仍为格式 5，`review_steps.py` 仍为 schema 3。
- 引用旧路径 `assets/fidelity-audit-prompt.txt` 的说明改为 `assets/prompts/fidelity-audit.txt`。

## 0.10.0（2026-10-21）

依据用户 2026-10-21 的文献调研报告（八篇核心文献）和 2026-10-20 的试跑可用性报告做的三处改动。

### 新增

- 主路径读者响应的 `understood[].basis` 从两值改为三值：`explicit`（原文直述）、`inferred`（由原文短推断）、`background`（依赖声明的读者背景）。分支答案的 `support` 不变。运行格式升到 5。
- 遮罩 case 必须声明 `asset_policy`：`strict-prefix`（图表只在版面位置到达时开放）或 `reference-jump`（正文明确引用也开放）。packet 带 `asset_policy`。reconcile 阶段每个 checkpoint 必须写 `figure_policy`：前缀模式只能是 `text-only`，遮罩模式必须等于运行的 `asset_policy`。不同政策的运行不得报告为同一条件。
- 独立保真审计。每条带 `proposed_wording` 的修改必须附 `audit_path`，指向一个无工具、无状态审计者按 `assets/fidelity-audit-prompt.txt` 产出的 JSON（模板 `assets/notes/fidelity-audit.json`）：九项属性（主张强度、量词、假设、对象、测量结果、时间范围、数值、不确定性、因果与相关）逐项 same / changed / not_applicable，加 verdict。只有 verdict 为 `preserved` 且无一项 `changed` 时，repairs 阶段才接受该修改；否则改写后重审，或把 wording 置空转为作者问题。审计文件哈希进回执。日志 schema 升到 3。

### 文档

SKILL.md 阶段表与第 6 步、staged-review.md 第 4 和第 6 节、masked-reading.md 第 2 和第 4 节、output-contract.md、pilot-results.md 版本说明、README 兼容性。

### 兼容性

- `scripts/masked_reader.py` 只读写运行格式 5。格式 4 的运行（2026-10-20 试跑）用 0.9.0 的脚本重放；格式 2 用 `scripts/legacy/masked_reader_v2.py`。
- `scripts/review_steps.py` 只读 `schema_version` 3 的日志；2026-10-20 试跑的日志是 schema 2，用 0.9.0 的脚本读。

## 0.9.0（2026-10-20）

基线是 0.8，原件保存为项目目录下的 `file.tar`（按路径顺序拼接的纯文本，不是 tar 归档）。逐文件 diff 见项目目录下的 `changes-2026-10-20.diff`。

### 修复

- `scripts/masked_reader.py`：读者引用文本块时，`quote` 必须是该块的原文子串；引用图表时不检查。此前只检查来源 id。
- `scripts/review_steps.py`：导入 `review_packets` 和 `masked_reader` 前先把脚本所在目录加入 `sys.path`。此前在 `python3 -I` 和符号链接安装下报 `ModuleNotFoundError`。
- `assets/notes/*.json`：每个数组补一条空白条目，显示必填字段。此前 concepts、candidates、decisions、repairs 都是空数组。

### 新增

- 遮罩阅读运行和分支可以挂接到审稿日志。`reconcile` 阶段的 checkpoint 支持 `mode: masked-sequential`，用 `run_path` 和 `record_sequence` 指向一个展示事件；`branches` 用 `run_path` 和 `branch_sequence` 指向一个分支。助手重放运行、要求 case 的每个块都是本稿件的文本、要求 anchor 引文位于读者在该事件前看过的块内，并把文件哈希写进回执。
- 新阶段 `reconcile`。阶段顺序改为 reading、checks、reconcile、decisions、repairs，就绪回执改名 `06-ready.json`，日志 `schema_version` 升到 2。checks 阶段只记录编辑自己的检查和 `checkpoint_plan`，出现 `checkpoints`、`branches` 或 `observations` 键即拒绝。reconcile 阶段记录读者观察、八类分类和新增候选；decisions 和 check-final 覆盖两阶段候选。
- 结构化笔记。`carry_memory` 改为 `gist` 加 `notes`，每条笔记有 `id`、`kind`、`text`、`sources`、`since`；带入的笔记必须保留或列入 `dropped`；来源只能是已看过的 id；回执记录 `notes_added`、`notes_dropped`、`notes_revised`。预算字段改为 `memory_limit` 和 `memory_unit`（`words` 或 `characters`），旧字段 `memory_word_limit` 仍可用。运行格式升到 4。
- 分支。`masked_reader.py branch` 从已记录的展示事件发出一个只含当时材料、当时笔记和一个问题的 packet；`branch-record` 把答案存到 `branches/`，回执绑定该事件的回执哈希并记录当时的主路径事件数。主路径不读 `branches/`。

### 文档

SKILL.md 的阶段表和模式表，`references/staged-review.md`（新增第 4 节）、`masked-reading.md`（笔记形状、分支、对账）、`workflow.md`、`output-contract.md`、`review-rubric.md`、`pilot-results.md`（版本说明），`assets/review-report.md`。

### 测试

`tests/test_masked_reader.py`（14 个）、`tests/test_review_steps.py`（13 个）、`tests/test_review_packets.py`（9 个）。从包目录运行 `python3 -m unittest discover -s tests`。

### 交付

`VERSION`、`CHANGELOG.md`、`README.md`、`SHA256SUMS`，以及 `scripts/legacy/masked_reader_v2.py`（0.8 的遮罩控制器，只读写运行格式 2）。`agents/openai.yaml` 顶部注明它只供 OpenAI Codex 宿主使用。

### 兼容性

- `scripts/masked_reader.py` 只读写运行格式 4。2026-10-20 试验产生的格式 2 运行用 `scripts/legacy/masked_reader_v2.py` 重放。格式 3 只存在于本次修改过程中，没有需要保留的运行。
- `scripts/review_steps.py` 只读 `schema_version` 2 的日志。0.8 产生的日志用 0.8 的脚本读。
