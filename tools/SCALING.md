# 用户笔记 / 生词总表：当前构建模式与 Scaling 注意事项

对应脚本：`tools/build-user-index.py`
触发方式：`更新笔记索引.command`、`上传笔记.command`（后者会先跑该脚本再 git add/commit/push）。

## 现在的模式（全量扫描 + 内容没变就不写盘）

每次运行脚本时：

1. 遍历 `user/*/` 下所有学生文件夹。
2. 对每个学生：
   - 扫描该文件夹所有 `.html`（跳过 `index.html`、`vocab.html`）；
   - 逐篇读取整份笔记，解析：
     - 文件名里的标题/日期（`<title>-YYYYMMDD-HHMM.html`）；
     - `note-vocab-chip[data-word]` 里的生词与 `<rt>` 拼音；
     - `window.NOTE_VOCAB_INFO` 里的 HSK 等级 / 词性 / 英文释义；
     - `.line[data-text]` 里的正文（统计出现次数、找例句）。
   - 在内存里汇总所有笔记的单词（去重、合并释义、累计出现次数、记录来源笔记），拼出新的 `vocab.html` 字符串；
   - 把新字符串和磁盘上的旧 `vocab.html` 比较，**只有内容不同才写文件**（没生词的学生不会生成该文件）；
   - 重建 `index.html` 的 `AUTO:START … AUTO:END` 区块（包含「生词总表」入口卡片），同样**只有内容不同才写回**。
3. `--check` 模式只做对比，不写文件；有差异时退出码为 1。

因此：**只有一个学生新增/修改了笔记时，实际只会重写这个学生的 `vocab.html` 和 `index.html`；其他学生只是被读取、解析一遍，内容相同不会写盘。**

## 当前规模

- 目前 7 个学生、每人几篇笔记（每篇约 20–80 KB），一次全量运行不到 1 秒，完全够用。
- 笔记 HTML 里嵌了 `NOTE_VOCAB_INFO`（生词释义 + 例句 + 句子拼音），单篇体积会随生词数增加。
- `vocab.html` 里嵌了每个批次每个词的 `{w 词, p 拼音, en 英文, s 例句, sp 例句拼音, t 拼音声调}`，作为复习曲线图/游戏的运行时数据。

## 规模变大时哪里会慢

- **每次运行都会读取并解析所有学生的所有笔记**，耗时随「笔记总篇数 × 单篇大小」线性增长（这是当前最大的成本）。
- `vocab.html` 体积随「该学生笔记数 × 每篇生词数」增长（去重后的词条数增长较慢，但每批次的单词数据都会嵌进去）。
- 单篇笔记很大时（生词/例句特别多），`NOTE_VOCAB_INFO` 体积会明显变大，解析和生成的 JSON 也变大。
- 写盘本身已做「内容相同不写」，所以不会产生无意义的 git diff；但如果很多学生同时有新笔记，一次上传会提交多个学生的 `vocab.html`。

## 以后可选的优化（按需再做）

1. **只处理有变化的文件夹**（最省）：上传前用 `git status`/`git diff --name-only` 找出改动所在的学生目录，只解析这些目录；需要用 `--only <student>` 之类的参数或让上传脚本自动收集。
2. **按笔记缓存解析结果**（保持全自动）：以「文件名 + mtime/size」为 key 缓存每篇笔记提取出的词表，未修改的笔记直接复用；缓存目录不提交 git。
3. **拆分数据**：学生笔记很多时，把 `vocab.html` 里的批次词表拆成单独的 `vocab-data.js`/JSON，或让页面按需加载；必要时分页/分段展示生词总表。
4. **保留 `--check`**：可以在 CI 或上传前校验生成物是否最新（`python3 tools/build-user-index.py --check`）。
5. 如果未来真的要做「多设备实时同步」，再考虑云端后端；静态站点的「实时」= 上传脚本运行时自动重建。

## 管线契约（改笔记模板时必须同步）

`build-user-index.py` 依赖以下结构，改动下载笔记模板时不要破坏：

- 文件名：`<标题>-YYYYMMDD-HHMM.html`（日期部分用于排序和艾宾浩斯复习计划的 x 轴；标题不要含 `# % &`，开头不要有 `##`）。
- 生词表：`<span class="note-vocab-chip" data-word="词">` + 每字 `<ruby>…<rt class="tone-N">拼音</rt></ruby>`。
- 释义：`window.NOTE_VOCAB_INFO = {...};` 独占一行；解析 `.studio-vocab-pop-def` 里的
  `.studio-vocab-pop-level` / `.studio-vocab-pop-meta`（`拼音 · 词性`）/ `.studio-vocab-pop-en`。
- 正文：每行 `<div class="line …" data-text="…">`，用于出现次数统计和填空例句。
- 生成物：`user/<学生>/vocab.html`、`user/<学生>/index.html` 的 `AUTO` 区块都不要手改；改笔记后跑
  `python3 tools/build-user-index.py` 再检查 `--check`。
