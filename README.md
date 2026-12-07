# 嗅图 · Olfactory Map

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24933606.svg)](https://doi.org/10.5281/zenodo.24933606)

**在线看：<https://jinnisense.github.io/olfactory-map/>** —— GitHub Pages 上的静态快照，由 `build-static` 生成，见[发布成静态站点](#发布成静态站点github-pages)。

跨库气味索引与规范化层。**不重复收录分子**，而是通过 CAS 号对齐 TGSC、Flavornet、OlfactionBase 等上游数据库，补上中文描述词表和嗅觉传感器响应曲线，形成「分子—受体—传感器—中英描述」的四元可查索引。上游天然香料库覆盖不到的卤代／含硒／含磷气味物质，由本项目自己整理一小份补录（见[卤代 / 含硒 / 含磷](#卤代--含硒--含磷为什么要自己补一份)）；**闻不到但会伤人的气体**另有一层（见[无味危险气体](#闻不到的那一类无味危险气体)），因为电子鼻的一半用途就是替人闻这些。

```text
TGSC ─┐
Flavornet ─┼─ CAS 对齐 ─→ 分子 (molecules)
OlfactionBase ─┘                │
                                ├─ 中英描述词表 (descriptors / concepts)
                                ├─ 受体活性 (receptor_activities)
                                └─ 传感器响应点 + 幂律拟合曲线
```

## 四层模型：本项目在哪一层

「闻到一个味道」可以拆成四层，每层的**可复现程度**不同，能进公共库的东西也就不同。这是本项目的顶层架构划分（项目内部也称「津觉四层模型」；是本项目在讨论中整理出的术语，不是学界通行框架）：

| 层 | 内容 | 客观性 | 嗅图的位置 |
| --- | --- | --- | --- |
| 1 分子层 | CAS 号、分子式、SMILES、InChIKey、浓度／GC-MS 谱 | 全局唯一，可复现 | **主干**：跨库按 CAS 对齐、去重、补齐属性 |
| 2 受体层 | 嗅觉受体（OR）激活谱、味觉受体（TAS1R/TAS2R）响应 | 群体层面稳定 | **已建一部分**：OR–气味物质结合证据；激活谱尚未接入（DoOR 等公开数据存在，需先确认许可与数据形态） |
| 3 感知层 | 描述词、愉悦度、强度、阈值 | 群体均值有意义，个体发散 | **只留位置**：现有描述词是上游库的标注，不是 panel 统计；没有 panel 元数据（人数／浓度／方法）的感知值一律不入库 |
| 4 个人层 | 记忆关联、偏好漂移、训练史 | 每人一份 | **不存在**：本仓库不存任何个人感知数据 |

四个查询轴落在哪一层（注意「传感器」不是一层）：

| 查询轴 | 落在哪层 |
| --- | --- |
| 分子（`molecules`） | 第 1 层 |
| 受体（`receptor_activities`） | 第 2 层 |
| 传感器（`sensors` / `sensor_response_curves`） | 第 1 层的仪器化测量：电子鼻测的是分子–响应曲线，不是人的感受 |
| 中英描述词（`descriptors` / `concepts`） | 第 3 层的**入口**，但内容只是上游标注，不是感知标准数据 |

一句话边界：**前两层的事实在嗅图里对齐并保持可复现；第三层只存带来源的群体统计；第四层永远留在用户自己那里。**

详细的分层落位（每层字段、许可归属、入库校验规则）见 [docs/architecture.md](docs/architecture.md)。

### 本项目不做什么

- **不做临床或个体预测**。比如「厌食症患者吃甜食没有食欲，是否源于嗅觉–味觉错配」是一个可以用这类数据去研究的假设，但答案需要人类被试数据；本仓库能提供的是分子—受体—描述词的可查底表。
- **不把某个人的主观描述当成事实**。任何「外婆院子里的茉莉」式的个人联想都不写进 `preferred_name`；这与 `name_resolutions.csv` 防的是同一类错误，只是更隐蔽。
- **不补数据空档**。没有剂量数据就返回 `null`，没有 panel 元数据的感知值就不入库。
- **不镜像上游库**。只存对齐键与事实字段，不整库复制上游内容。

## 为什么不用自己的分子表

同一个分子在各库里名称、拼写、描述词都不一致。项目把 **CAS 登记号作为唯一主键**（含校验位验证），每个上游行记录为 `source_records` 里的一行，通过 CAS 落到同一 `molecules` 行上。于是：

- 交叉验证：同一分子被几个库覆盖、各家描述词是否一致，一次查询即可看到；
- 责任边界清楚：我们不整库复制上游内容，只保留对齐所需的 CAS、原始名称和描述词，并保留各库的使用条款说明（见 `GET /api/v1/sources/available`）；
- 增量可扩展：新增上游库 = 新增一个 CSV 适配器 + 一轮 ingest。

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 建表 + 载入中英描述词表（幂等）
.\.venv\Scripts\python.exe -m olfactory_map init-db

# 没有导出格式的源：抓取 → 落成 TSV（默认前 30 条可先抽样验证）
.\.venv\Scripts\python.exe -m olfactory_map fetch flavornet --limit 30

# 导入上游数据（CSV/TSV，按表头别名自动识别列；HTML 页面也可直接丢进来）
.\.venv\Scripts\python.exe -m olfactory_map ingest flavornet data/raw/flavornet.tsv
.\.venv\Scripts\python.exe -m olfactory_map ingest tgsc data/tgsc_export.csv
.\.venv\Scripts\python.exe -m olfactory_map ingest zh_supplement data/zh_terms.csv
.\.venv\Scripts\python.exe -m olfactory_map ingest sensor_csv data/enose_run.csv --sensor

# 用 PubChem 按 CAS 补齐分子式 / SMILES / InChIKey / IUPAC 名（带限速与本地缓存）
.\.venv\Scripts\python.exe -m olfactory_map enrich --limit 50

# 覆盖率、对齐情况、词表缺口
.\.venv\Scripts\python.exe -m olfactory_map stats
.\.venv\Scripts\python.exe -m olfactory_map audit

# 启动 API 与检索界面（OpenAPI 文档在 /docs，界面在 /）
.\.venv\Scripts\python.exe -m olfactory_map serve --port 8000
```

打开 <http://127.0.0.1:8000/> 就是检索界面：

| 页面 | 作用 |
| --- | --- |
| `/` | 按 CAS／名称／气味词检索；`q` 若是词表里的词（`果香`、`roasted`）会连整个概念一起命中，也可按气味概念筛选（`?concept=花香`，可勾「含同类」扩到整类），可分页 |
| `/molecules/{cas}` | 分子详情：结构（2D/3D）、结构相近的分子、中英描述词（按概念分组）、上游来源、受体证据、传感器曲线；合并过的 CAS 也能打开 |
| `/receptors` · `/receptors/{symbol}` | 按受体浏览，`OR1G1` 这类受体点进去就是它响应的分子列表 |
| `/spectrum` | 受体气味谱：每个受体响应的分子闻起来像什么，按概念统计并与全库背景相比给出富集倍数 |
| `/vocabulary` | 中英词表与每个概念的覆盖分子数 |
| `/unworded` | 上游只说「有味」、没说是什么味的分子：按四类说法（只给强弱／只给好坏／有特征／像某个化合物）分组列出原文，解释为什么它们没有气味词 |
| `/contrasts` | 气味相投、结构不像：每个概念里共享一个描述词却最不相似的一对分子 |
| `/hazard` | 闻不到但会伤人的气体：无味却有害的那 26 个，以及为什么电子鼻得盯它们 |
| `/detection` | 怎么测：每类物质在工厂里用什么原理的传感器（11 类、165 条记录） |
| `/thresholds` | 阈值：多少浓度才闻得到，与职业接触限值差几个数量级 |
| `/recipes` | 配方：复合气味（咖啡、书香…）由哪些分子拼成 |
| `/industries` · `/industries/{slug}` | 按行业浏览：每个行业拆成工艺环节，环节下面是这一步会挥发的分子（矿业的硫化氢、机加工的胺、纸厂的还原硫化物…） |
| `/sources` | 数据来源与许可：每个来源的贡献行数、对齐数、许可限制；已注册但尚未导入的适配器也列出来 |
| `/status` | 索引规模、**每一层覆盖多少分子**（中文名／描述词／受体／阈值／检测／行业／实测 3D／危险／配方，逐层给分子数与占比）、属性完整度逐字段明细、描述词来源与语言分布、来源覆盖率、四项数据质量检查 |
| `/about` | 这是什么：对齐方式、四层模型、每一页回答什么问题、检索怎么工作、当前规模、引用（两个 DOI）与三块许可、不做什么。**页脚有入口**（顶栏放不下，也不占一个导航位） |

界面默认是 VS Code Dark+ 深色主题（`#1e1e1e` 背景、`#252526` 面板），顶栏按钮可切浅色，选择存在 `localStorage` 里、首屏不闪。样式表带 mtime 版本号，避免改样式后浏览器仍用缓存。Web 路由不进入 OpenAPI schema，`/docs` 仍是纯 API 文档。

**顶栏会说明你在哪。** 当前页对应的那一项加粗、压一道 2px 下划线，并带 `aria-current="page"`（读屏软件也读得出）。详情页亮的是它所属的列表：分子页亮「检索」、`/receptors/OR1G1` 亮「受体」、`/industries/pulp` 亮「行业」，`/contrasts`（气味相投）没有自己的入口，就跟着它挂靠的「词表」亮。映射在 `routes.py` 的 `nav_section()` 里，静态站预渲染时用的是同一条路径，所以 `file://` 下也照常亮。`/about` 只在页脚有入口，因此它不高亮任何一项——没有对应导航位承认这一点，比假装在「检索」更诚实。

**`/status` 不给总分。** 每一层对着同一个分母（全库分子数）报「覆盖分子数 + 占比」：中文名、描述词、
受体、阈值、检测、行业、实测 3D、危险、配方各一行。合成一个百分比会把「无味危险 26 个分子（1.3%）」
判成失败，可那一层本来就只收无味却有害的气体——小是它的设计。属性完整度也拆到字段级
（分子式／分子量／SMILES／InChIKey／IUPAC 名各有「有值」和「缺」两列），因为一句「98% 完整」既不
说明缺了什么，也不告诉下一次 `enrich` 该补哪些分子。层级统计在 `services/coverage.py`，测试锁住
「按分子计、不按行计」（862 条受体证据只对应 263 个分子）。

**纠错入口**：分子详情页右上的「纠错」直接打开本仓库的 New Issue，标题（`[数据纠错] CAS 中文名`）与正文（CAS、英文名、中文名、分子式、当前页面 URL）都已填好——报告的人只需要写清哪里不对，不用自己找 CAS；页脚另有一个不带预填的通用入口。换了 fork 或私有 tracker 时改一个环境变量即可：

```powershell
$env:OLFACTORY_MAP_ISSUE_URL = "https://github.com/<you>/<repo>/issues/new"
```

**结构相近的分子**：每个分子页列出按结构最接近的 8 个（Morgan 指纹 r=2／2048 位，Tanimoto 相似度），并在 `data/molecules.json` 里以 `neighbours` 字段给出同样的列表，方便第三方复用。算法在 `services/similarity.py`，整张 880×880 矩阵算一次约 0.5 秒，按数据库状态缓存在内存里，不落库。

**气味相近的分子**：紧挨着结构相似列表的那一块，按**上游给过的气味词**算相似度——两个分子各自带着哪些概念（香草、霉味、土质…），
共享的概念按稀有度加权（idf）后取余弦：「甜香」挂在几百个分子上，几乎不说明什么；「霉味」只有几十个，说中了就是重点。
每行同时给出结构相似度，两列并排看才是重点：2,4,6-三氯苯甲醚（软木塞味）与 2-甲基异冰片、bornyl methyl ether 的气味相似度是 100%，
结构相似度是 0–3%——同一件事、完全不同的化学，这就是这份索引存在的理由。没有气味词的分子在这一块显示「没有可比的对象」，
而不是按结构去猜它的味道。算法在 `services/odour_similarity.py`（1579 个有词的分子冷启动约 1.3 秒，按数据库状态缓存；
结构百分比由 `similarity.similarities()` 单对计算），API 是 `GET /api/v1/molecules/{cas}/odour-neighbours`。

**气味相投，结构不像**（`/contrasts`）：每个气味概念里，挑出**共享同一个描述词、结构却最不像**的一对分子并排画出来。要求「共享同一个词」而不是「同一个概念」，是因为要说明的正是「同一个词可以指向完全不同的化学」；相似度 0 的意思是两个指纹没有任何共同片段。57 个概念有可比较的一对，算法在 `services/contrast.py`（同样按输入缓存，不落库）。这一页是阅读清单而不是机理：受体认的是形状，气味却可以靠完全不同的化学达到。

> 指纹**关掉了立体化学**：`(R)`- 与 `(S)`-香芹酮一个像薄荷一个像葛缕子，但结构上是同一个分子，藏起一个反而是在撒谎。所以对映体的相似度是 100%，页面上也能看到它们并排列出。
>
> 它是**结构**相似度，不是气味相似度——香兰素最近的是乙基香兰素、异丁香酚、4-乙基愈创木酚（都对得上），但结构近而气味远、气味近而结构远的例子正是这份索引要记录的东西。

也可以直接用控制台脚本 `olfactory-map <command>`（安装后进入 PATH）。

数据库默认是本目录下的 `olfactory_map.db`，可用环境变量切换：

```powershell
$env:OLFACTORY_MAP_DATABASE_URL = "postgresql+psycopg://user:pass@localhost/olfactory_map"
```

生产部署请额外安装驱动：`pip install -e ".[postgres]"`。

## Postgres 与搬迁

生产用 Postgres（开发默认 SQLite），两者共用同一套模型和迁移：

```powershell
docker compose up -d db          # postgres:16，映射到本机 5433
$env:OLFACTORY_MAP_DATABASE_URL = "postgresql+psycopg://olfactory:olfactory@127.0.0.1:5433/olfactory_map"
.\.venv\Scripts\python.exe -m pip install -e ".[postgres]"
.\.venv\Scripts\python.exe -m olfactory_map db upgrade
.\.venv\Scripts\python.exe -m olfactory_map import data\export\olfactory-map.json   # 或重新抓取
```

> Docker Desktop 需要 WSL2（家庭版没有 Hyper-V）。若 `registry-1.docker.io` 不可达，用镜像源拉取后打个本地 tag：
>
> ```powershell
> docker pull docker.m.daocloud.io/library/postgres:16-alpine
> docker tag docker.m.daocloud.io/library/postgres:16-alpine postgres:16-alpine
> ```

整套服务也能容器化：`docker compose --profile app up -d`（构建 `Dockerfile`，起 API/界面在 8000）。

**JSON 导出/导入**用来搬库或备份 —— 重新抓取上游约需半小时（35 页 Flavornet + 约 894 次 PubChem），导出一次就能随时重建：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map export --out data\export\olfactory-map.json
.\.venv\Scripts\python.exe -m olfactory_map import data\export\olfactory-map.json
```

- 单文件 JSON，按 CAS 排序，可读可 diff；实测全量 859 分子约 1 MB。
- **未对齐的来源记录也会导出**（`unmatched_records`），否则导入后的索引会比实际的"干净"，审计就失真了。
- 导入按自然键 upsert，**可重复执行**：已存在的行跳过并计入 `skipped`。
- 导出文件属数据，`data/export/` 已在 `.gitignore` 中。

## 引用与数据包

上面的 JSON 是给机器搬库用的（含上游原始行）。要**让别人引用这份索引**，用另一个命令，它产出的是可发表的表格：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map dataset --out dist --author "Shi Jinghai"
# -> dist/olfactory-map-0.1.0/  （另打一个 dist/olfactory-map-0.1.0.zip，约 291 KB）
```

一个包里有**十二张 CSV**（`molecules` / `zh_names` / `odor_descriptors` / `concepts` /
`receptor_evidence` / `sources` / `source_records` / `industries` / `industry_links` /
`detection` / `thresholds` / `recipes`）、`README.md`（字段说明、来源与许可、
已知局限）、`CITATION.cff`，以及 `MANIFEST.json`——后者记版本、构建提交号、每个文件的行数
与 SHA-256，下载的人可以核对有没有被改动。同目录下还会打一个 `.zip`（条目时间戳固定，
同一份数据重建两次字节一致），发 Release 时上传它就够了。

包里的 `README.md` 是**双语**的：英文在前（国外读者先打开的就是它），中文原文在后面，中间一条
`---`。`CITATION.cff` 的标题、摘要、关键词都是英文，中文名写进 `abstract`；Zenodo 的元数据放在
仓库根目录的 `.zenodo.json`（标题、描述、关键词、许可证、关联链接），GitHub Release 触发归档时
不需要再手填一遍表单。

`source_records.csv` 是给「重建」用的：它记着每个分子是从上游哪一行对过来的（源、外部
ID、原始名、对齐方式），站点上「上游来源」那张表和目录页的来源标签都靠它。**原始行的内容
（`payload`）仍然不随包发布。**

这套表能**反向重建整个索引**，不需要联网也不需要抓取：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map dataset-import data\dataset
# imported sources=6 molecules=1989 cas_aliases=19 names=2692 en_names=136 concepts=78 descriptors=694
#          descriptor_links=3810 receptors=154 activities=862 records=2594
#          industries=12 industry_links=322
```

（`sources=6` 是新建的来源数；`curated`／`hazard_gas`／`flavornet`／`olfactionbase`／`pubchem_odor`／`fema` 几家最后都在库里。）

`data/dataset/` 里就存着一份（~1.0 MB），所以 clone 下来的人能直接跑起站点；GitHub Actions
的部署也是这么做的。往返有测试锁定：建包 → 导入空库 → 行数与抽查值必须一致。

**已归档到 Zenodo**（v0.1.0，2026-12-07）：**概念 DOI `10.5281/zenodo.24933606`**——永远指向
最新版，引用用这个；**版本 DOI `10.5281/zenodo.24933607`**——锁定 v0.1.0 那一份快照，复现用这个。
数据包里的 `CITATION.cff`、双语 `README.md` 与 Release 说明都写着这两个号。

几条刻意的规矩：

- **不带上游原始行**。`export` 里的 `payload` 原样来自 Flavornet 等站点，二次分发要
  各自授权；这里只留对齐后的标识、名字与逐行标了 `source` 的观测值。
- **行序稳定**：全部按 `cas` 排序，同一份数据重建两次字节一致（有测试锁定）。
- **中文名单独成表**，`kind` 分正名／别名，`note` 保留"待人工复核"这类存疑信息——名字
  是谁定的、可信到什么程度，读者自己判断。
- 版本号默认取包版本，发布时用 `--version 1.0.0` 覆盖；`CITATION.cff` 里的
  `version` / `date-released` 随之生成。

许可分三层：标识与结构（PubChem，化学事实）随包自由使用；**本项目整理的部分**（中文名、
对齐关系、词表）按 **CC BY 4.0**，引用即可；上游描述词与受体证据按各自原站条款，再分发前
请核对。仓库根的 `CITATION.cff` 供 GitHub 的 "Cite this repository" 使用。

想拿到 DOI：在 GitHub 上打 tag 发 Release，再到 Zenodo 打开该仓库的归档开关，第一次发布
会生成 DOI，把它补进 `CITATION.cff` 的 `doi:` 字段即可。发版时把 `dist\olfactory-map-<版本>.zip`
作为 Release 附件上传，引用的人就有稳定下载地址了。

**Postgres 兼容性检查**：`tests/test_postgres_compat.py` 用 PostgreSQL 方言编译全部建表 DDL 与应用查询（搜索、聚合、审计），在没有服务器的情况下也能发现 SQLite 专属写法。设置 `OLFACTORY_MAP_TEST_POSTGRES_URL` 后，**整个测试套件会跑在真实 Postgres 上**：

```powershell
$env:OLFACTORY_MAP_TEST_POSTGRES_URL = "postgresql+psycopg://olfactory:olfactory@127.0.0.1:5433/olfactory_map"
.\.venv\Scripts\pytest
```

这里填**开发库**的 URL 即可。测试会把库名换成 `<库名>_test`（上例 → `olfactory_map_test`），库不存在时自动创建（需要建库权限），因此开发库里的数据不会被清空。URL 已指向 `_test` 库时原样使用。

该变量没生效时测试会直接失败（`test_suite_engine_matches_the_requested_backend`），避免"以为跑了 PG 其实还是 SQLite"。

**已在 PostgreSQL 16.16 上实测**：迁移建出 14 张表；导入全量导出后 `stats` / `audit` / `conflicts` 与 SQLite 完全一致（859 分子、733 来源记录、862 受体证据、四项审计全零）；界面与 API 在同一套 PG 数据上正常；161 项测试在两个后端均通过。

### 数据库迁移

Schema 由 **Alembic** 管理，迁移脚本随包分发（`src/olfactory_map/migrations/`），所以装好的 wheel 也能升级：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map db current   # 当前版本
.\.venv\Scripts\python.exe -m olfactory_map db head      # 代码里的最新版本
.\.venv\Scripts\python.exe -m olfactory_map db upgrade   # 升到最新
```

启动时（`serve`、任何 CLI 命令、`create_app`）会自动 `ensure_schema`：

| 数据库状态 | 行为 |
| --- | --- |
| 空库 | 建全表，并标记为最新版本 |
| 旧版本建的库（无 `alembic_version`） | **原地认领**：建缺失表 + 标记最新，数据保留 |
| 已在 Alembic 管理下 | `upgrade head` 补齐缺失迁移 |
| 已标记最新但表被删（误删/半途恢复） | **自愈**：重建缺失的表并告警 |

改模型后生成新迁移：

```powershell
.\.venv\Scripts\python.exe -m alembic revision --autogenerate -m "add xxx"
# 检查生成的 versions/*.py，再 db upgrade
```

迁移跑在调用方自己的连接上，因此内存 SQLite（测试）也会被正确迁移，不会另开一个空库。`render_as_batch=True` 让 SQLite 也能做改列（重建表）操作。

## 发布成静态站点（GitHub Pages）

GitHub Pages **只提供静态文件，不跑 Python**。所以整站可以预渲染成一套 HTML，用同一个模板、同一份数据，只是把服务器去掉：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map build-static --out site --site-url "https://<user>.github.io/olfactory-map"
# wrote site: pages=2188 conformers=1972 size=95.0 MB
```

一次产出：首页 + 1989 个分子页 + 154 个受体页 + 12 个行业页 + 受体列表 + 词表 + 反差页 + 空描述页 + 无味危险页 + 怎么测页 + 阈值页 + 配方页 + 来源页 + 状态页 + 这是什么页 + 19 张「已合并 CAS」跳转页（共 2188 个 HTML）、1972 个 3D 构象 `.sdf`、`data/molecules.json`、`static/`（含 3Dmol），以及 `.nojekyll`（防止 Pages 走 Jekyll）。远低于 Pages 的 1 GB 上限。

构建时做的四件改写：

- **链接全部变成相对路径**。`url_for` 输出的是根绝对路径（`/molecules/...`），放到 `https://<user>.github.io/olfactory-map/` 下就全断了；每页按自己的深度重写成 `../../molecules/...`，于是同一份构建放在任意子路径、甚至 `file://` 下都能打开。
- **搜索改在浏览器里做**。首页一次带出全部 1989 张卡片（`data-keys` 里是名字、别名、分子式、InChIKey、气味词），`static/search.js` 按 `?q=`／`?concept=`／`?whole_family=`／`?lang=`／`?source=`／`?offset=` 隐藏不匹配的卡片并接管分页。URL 仍是状态，所以链接可以分享、前进后退照常。
- **3D 视图不再请求 API**。构象在构建时写成 `data/conformers/<cas>.sdf`，`data-conformer` 指向它。
- **被合并的 CAS 也有一张页**。`/molecules/4180-23-8` 这类别名 CAS 没有自己的分子页了，但链接在外面——构建时给每个别名写一张 `noindex` 的跳转页，指向保留那条。跳转目标写成 `.../index.html` 而不是目录：`file://` 下目录 URL 会报错，而这个构建要能在 `file://` 下打开。

代价也说清楚：线上没有 `/api/v1` 和 `/docs`（本地照旧）。替代品是 [`data/molecules.json`](./src/olfactory_map/web/static_site.py)（页脚有链接）——结构、中文名、英文名（本项目补的那部分）、别名、概念、气味词、来源、受体证据数、杂原子 `elements`、结构邻居 `neighbours`，外加详情页的相对地址，任何静态前端都能直接 fetch。

发布是**自动的**：`.github/workflows/pages.yml` 在每次 push `main` 时跑一遍

1. `pip install -e .`（装着 RDKit）
2. `dataset-import data/dataset` —— 用仓库里的 CSV 重建数据库，**不联网、不抓取**
3. `build-static --site-url <Pages 地址>` —— 渲染 2188 个页面 + 1972 个构象 + 1975 张预览图
4. 交给 `actions/deploy-pages` 发布

所以**你只需要 push `main`**，不需要第二个分支、不需要手动构建。切一次开关即可（只需一次）：

> 仓库 **Settings → Pages → Build and deployment → Source** 选 **GitHub Actions**
>（不再是 Deploy from a branch）

手动构建（本地预览、或想发一版而暂时不想改 `main`）仍然可以：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map build-static --out site --site-url "https://<user>.github.io/olfactory-map"
# wrote site: pages=2188 conformers=1972 previews=1975 size=95.0 MB
```

再用任意静态服务器看：`python -m http.server 8010 --directory site`。

> `--branch gh-pages` 那条老路还在（把构建结果做成一个提交推到 `gh-pages` 分支），但
> **不再需要**：Actions 接管之后那个分支可以删掉。留着它的唯一理由是你想同时保留一份
> 「构建产物分支」。注意别再在 GitHub Desktop 里 checkout 那个分支——它只装网站文件，切过去
> 会把项目文件当成「被删除」。

## 命令行

| 命令 | 作用 |
| --- | --- |
| `init-db` | 建表（必要时自动迁移）+ 载入词表、同名裁定表（幂等） |
| `db upgrade` / `db current` / `db head` | 应用迁移 / 查看当前版本 / 查看最新版本 |
| `export [--out PATH]` | 把整个索引导成一个 JSON（含未对齐记录） |
| `import <file>` | 把 JSON 导入当前数据库（可重复执行，已存在的跳过） |
| `dataset [--out DIR] [--version V] [--author NAME]` | 写可引用的数据包（十二张 CSV + `README.md` + `CITATION.cff` + `MANIFEST.json`），不含上游原始行 |
| `dataset-import <DIR>` | 从数据包重建数据库（不联网），站点部署与本地复现都走这条 |
| `pdb-structures [--cas ...] [--out DIR] [--cache-dir DIR] [--download-dictionary]` | 从 PDB 取实验构象（配体坐标），写到 `data/experimental/`；首次需下载约 120 MB 的配体字典 |
| `build-static [--out DIR] [--site-url URL] [--branch NAME]` | 把整站预渲染成静态文件（GitHub Pages 用），链接转相对路径、搜索转浏览器端；`--branch` 顺手把结果做成一个待推送的提交并打印推送命令 |
| `seed` | 重新载入描述词表（词表 JSON 更新后使用） |
| `ingest <source> <file> [--sensor] [--pairs] [--force] [--no-resolve]` | 导入上游导出文件；`--pairs` 导入受体–气味物质对 |
| `fetch flavornet [--limit N] [--delay S] [--out PATH]` | 抓取 Flavornet 索引页与详情页，落成本地 TSV |
| `fetch olfactionbase [--max-pages N] [--delay S] [--out PATH]` | 抓取 OlfactionBase 的 OR–气味物质对表 |
| `fetch pubchem-odor [--only I,Se] [--out PATH]` | 抓取 PubChem `Odor` 注释（HSDB，公有领域）成候选池；`--only` 只要含指定元素的、且气味文本能对上概念词的条目 |
| `fema-profiles [--out PATH] [--max-pages N] [--cache-dir PATH]` | 抓 FEMA 风味档案（经 PubChem 的 `FEMA Flavor Profile` 段），**只保留索引里已有的分子**，写 `data/fema-profiles.csv` 供 `ingest fema` 使用 |
| `industries <file>` | 载入 `data/industries.csv`：行业 → 工艺环节 → 分子的映射（幂等；库里没有的 CAS 会报出来并跳过） |
| `enrich [--limit N] [--cas ...] [--cache-dir PATH] [--refresh] [--names] [--from CSV]` | 用 PubChem 按 CAS 补齐分子式 / SMILES / InChIKey / IUPAC 名；`--names` 额外给上游没记名字的分子补英文名；`--from` 直接从抓好的候选池回填结构（一千个分子秒级完成，不再逐条请求） |
| `audit [--limit N]` | 未对齐记录、同名不同 CAS、未归类描述词、属性完整度 |
| `conflicts [--limit N] [--write PATH]` | 列出同名歧义，并可导出待人工填写的裁定表 |
| `vocab-suggest [--threshold S] [--top N] [--duplicates]` | 为未归类描述词提议概念；`--duplicates` 列出不同概念里的近似重复词 |
| `zh-names [--out PATH] [--reviewed PATH] [--force]` | 生成待校对的中文名建议表（CSV，默认 `docs/zh-names.csv`），不改数据库；`--reviewed` 带上已核定的格子（默认 `docs/zh-names-reviewed.csv`），重新生成不会冲掉校对结果；目标已存在时只写 `<name>.generated.csv`，除非加 `--force` |
| `zh-names-import <file> [--dry-run]` | 把校对后的表写进 `molecule_names`（只取有内容的中文名，可重复执行） |
| `zh-names-merge <file>` | 把返回表里**改动过的格子**折进 `docs/zh-names-reviewed.csv`，并重新生成 `docs/zh-names.csv` |
| `merge [--dry-run] [--keep CAS --drop CAS ...]` | 把 InChIKey 相同的重复 CAS 合并为一个分子（其余 CAS 记为别名） |
| `unmerge <alias-CAS> [--keep-structure]` | 撤销一次合并：让别名 CAS 重新成为独立分子（结构默认不继承） |

`enrich` 只接受 PubChem 的精确同义词匹配（`name_type=complete`），不用模糊名搜索，也不用 `RegistryID` 交叉引用 —— 原因见下文「InChIKey 从哪来」。

缓存带 `version` 字段：请求的字段增加、或匹配规则收紧时版本号随之提升，旧缓存条目会被自动重新抓取，而不是带着旧规则的结果继续复用。

`enrich --names` 补的是**上游没记名字**的那批分子（860 个里有 139 个 `preferred_name` 就是 CAS）。名字取自 PubChem 的同义词表，规则是：跳过 CAS 号与 `DTXSID`／`MFCD`／`CHEBI` 一类的登记码，优先取本项目自己的中文名表已经认定的那个英文拼写（苯甲醚 就是 anisole，而不是 PubChem 排在前面的 methoxybenzene），剩下的按 PubChem 的顺序取第一个，全大写的名字会转成化学惯用的写法（`METHYL HEPTANOATE` → `Methyl heptanoate`、`TRANS-2-OCTENOIC ACID` → `trans-2-Octenoic acid`）。写进的是 `molecule_names`（`lang=en`、`source=pubchem`），**不动 `preferred_name`** —— 那个字段是上游说的什么就留什么。
| `fit` | 对全部 `(传感器, 分子)` 组合重拟合响应曲线 |
| `stats` | 打印分子数、对齐率、描述词与曲线统计 |
| `serve [--host] [--port] [--reload]` | 启动 HTTP API |

可用适配器：`flavornet`、`tgsc`、`olfactionbase`、`zh_supplement`、`curated`（本项目自建的卤代／含硒／含磷补录）、`pubchem_odor`（PubChem「Odor」注释抓取，见上文）、`fema`（FEMA 风味档案，见[这一节](#第三个描述词来源fema-的风味档案)）、`sensor_csv`。

### 真实数据全量导入（2026-11-29）

Flavornet 全量 738 条（733 个 CAS）的链路与结果：

```text
fetch flavornet            → rows=738 detail_pages=733 failed=0
ingest flavornet ...       → seen=737 matched=737 unmatched=0，470 个不同描述词
enrich --refresh           → 721 补全 + 11 条 PubChem 无记录，属性完整度 98%
audit                      → 未对齐 0；同名歧义 0（27 组已裁定）；重复 CAS 13 组
merge                      → 13 组并入 720 个分子，13 个 CAS 记为别名
词表补全（按 audit 缺口）    → 75 个概念 / 601 条别名，未归类描述词 0
concept 检索               → floral=71、fruity=102、citrus=38、meaty=16（中文概念同结果）
受体轴：OlfactionBase       → 862 对 → 154 个受体、862 条证据，全部对齐
补充 enrich + merge         → 859 个分子，846 条属性完整（98%），16 个 CAS 别名
补齐 IUPAC 名               → 846 条系统名（843 补全 + 3 已有，13 条 PubChem 无记录）
撤销一组误合并（见下）       → 860 个分子，846 条属性完整（98%），15 个 CAS 别名
补录卤代／含硒／含磷（curated）→ 886 个分子，872 条属性完整，杂原子徽章第一次真的出现 Cl/Br/I/Se/P
抓取 PubChem「Odor」注释（pubchem_odor）→ 894 个分子，880 条属性完整；含碘 7 个、含硒 5 个
导入全量工业池 + 行业轴（industries）→ 1981 个分子（结构 1957 条），12 个行业、49 个工艺环节
```

这一轮暴露并修掉的四类真实问题：

1. **索引页把名字按逗号截断**：`2,5-dimethyl-3-ethylpyrazine` 变成 `2`（26 条分子受影响）。名字改用详情页标题（单一名），并允许同一来源重导时纠正自身旧名。
2. **PubChem 的 CAS 关联不可全信**：`RegistryID` 交叉引用里 103-26-4 指向顺式异构体；而默认的名搜索是模糊匹配，未知 CAS 会返回"最接近的东西"。最终只保留**精确同义词**匹配（`name_type=complete`），见下文「InChIKey 从哪来」。
3. **同名不等于同一物质，也不等于不同物质**：27 组是真异构体（顺反/位置异构，已写进裁定表）；另有 13 组合并后 InChIKey 完全相同 —— 同一物质登记了多个 CAS，已由 `merge` 合并，CAS 号保留为别名（其中 6 组名字相同、7 组名字不同，所以只看名字发现不了）。
4. **其中 1 组合并是错的**：`29354-98-1`（Flavornet 的 "hexadecanol"）在 PubChem 没有精确记录，靠模糊匹配拿到了鲸蜡醇的结构，于是把真正的鲸蜡醇 `36653-82-4` 并了进去。已用 `unmerge` 拆回两条记录，`29354-98-1` 的结构置空，并收紧 `enrich` 的匹配规则防止再犯。

## API 一览

所有业务接口挂在 `/api/v1` 下。

| 端点 | 说明 |
| --- | --- |
| `GET /molecules?q=&descriptor=&concept=&category=&lang=&source=` | `q` 为自由文本（CAS／名称／InChIKey／分子式／SMILES／描述词），按相关度排序；`concept` 按概念、`category` 按整类；其余为精确筛选。返回分页摘要 |
| `GET /molecules/{cas}` | 四元详情：描述词（含来源归属）、上游引用、受体活性、传感器曲线；合并过的 CAS 也能查到，并返回 `cas_aliases`；有中文名时带 `zh_name`，本项目补过英文名时带 `en_name` |
| `GET /molecules/{cas}/structure.svg` | 由库里存的 SMILES 现场绘制的结构式（RDKit），非第三方图片；无结构时 404 |
| `GET /molecules/{cas}/structure-3d.svg` | 同一个 SMILES 的低能构象（ETKDG + MMFF）投影成的球棍图，固定视角、可缓存；无构象时 404 |
| `GET /molecules/{cas}/structure.sdf` | 同一个构象的 mol 文件（含氢），给页面上的 3Dmol.js 做可旋转查看 |
| `GET /molecules/{cas}/structure-pdb.sdf` | 实验坐标（PDB 配体）的 mol 文件；只有 `pdb-structures` 取到过的分子才有，否则 404 |
| `GET /molecules/{cas}/odour-neighbours?limit=N` | 气味相近的分子：`score`（概念 idf 加权余弦）、`structure_similarity`（同一对的 Tanimoto）、`shared_concepts` |
| `GET /hazards` | 无味危险气体层，按危害分组（剧毒／有毒／易燃·窒息／窒息／放射性），每条带危害说明、职业限值、PubChem 链接与所在工艺环节——给电子鼻当目标清单 |
| `GET /detection` | 每个分子能用哪类仪器测：原理、典型器件、量程、分辨率、交叉干扰与来源链接；分子详情里对应 `detection` 字段 |
| `GET /thresholds` | 嗅觉阈值与职业限值（ppm）及两者的比值：`late`（闻到已超限）/ `borderline` / `warns` / `unpaired` 四组；分子详情里对应 `thresholds` 字段 |
| `GET /recipes` | 复合气味配方：每个气味的成分（按 `主调`/`和声`/`底色` 排）、每行说明与文献；分子详情里对应 `recipes` 字段 |
| `GET /descriptors?lang=&q=` | 描述词表查询（`zh` / `en`） |
| `GET /descriptors/concepts` | 中英概念分组（如 `floral` = 花香／floral） |
| `GET /receptors?q=` | 受体列表（家族、物种、活性条目数） |
| `GET /receptor-activities?receptor=&cas=` | 受体–分子证据，可按受体或分子过滤 |
| `GET /receptor-spectra?receptor=` | 每个受体的气味谱：配体涉及的概念计数、占比与相对全库的富集倍数（`lift`） |
| `GET /name-resolutions` | 同名歧义裁定表（`raw_name` → CAS + 统一首选名） |
| `GET /sensors` | 仪器/通道列表及点数、曲线数 |
| `GET /sensor-curves?cas=&device=` | 已拟合的响应曲线 |
| `GET /sources` / `GET /sources/available` | 已入库来源 / 可导入适配器（含许可说明） |
| `GET /stats` / `GET /stats/alignment` | 索引覆盖与按来源的 CAS 对齐情况 |
| `GET /health` | 存活探针 |

页面上的 3D 结构带**元素图例**（C 碳 / H 氢 / O 氧 …）。图例、可旋转的 3Dmol 视图与静态球棍图读同一张配色表 `structures._ATOM_COLORS`，所以色块和球永远是同一个颜色——3Dmol 的默认 Jmol 配色在这里被显式覆盖掉了。

**第二张 3D 图是实验坐标**：`pdb-structures` 会去 PDB 找同一个分子（按去质子化的 InChIKey 匹配配体条目，避免把羧酸和它的阴离子当成两种东西），把那条 X 射线结构里的原子取出来、用我们自己的 SMILES 补齐键级，写成 `data/experimental/<cas>.sdf`。1989 个分子里 **95 个**找到了，页面上单独一张图、单独一句说明，并链到具体的 PDB 条目——**这是分子结合在蛋白里的形状，不是纯物质的晶体结构**（后者只有 CSD 有，授权不允许转载）。找不到就只显示计算构象，不编造。条目本身给出的原子和坐标之外（比如「分子式是 C15H24」），一律不算数：原子数和我们的结构对不上时直接放弃。

**有实测坐标的分子挂「实测 3D」徽章**：检索卡片、结构相近列表、受体页的分子表、行业页的每一步、分子页标题栏都会标出来，点进去直达那张 X 射线图（`#measured` 锚点）。这件事列表页原本没法表达——同一张卡片上的 3D 图，一个是算出来的低能构象，一个是别人测出来的原子坐标，差别只在详情页的一行小字里。徽章的数据源就是 `data/experimental/INDEX.csv`（`services/experimental.index()` 按文件 mtime 缓存），所以一次渲染两千张卡片只读一次索引文件。

检索卡片、受体页的分子表、受体列表和词表的每个概念，都只标**杂原子**（N 氮 / S 硫 / O 氧 / P 磷 / F·Cl·Br·I 卤素 / Se 硒），不标 C 和 H。理由是闻起来像什么通常由杂原子决定：同一个碳骨架换成硫醇、醇或腈，气味可以毫不相干。纯碳氢的分子（如柠檬烯）因此一个徽章都没有——这本身就是信息。颜色依然取自 `_ATOM_COLORS`，`heteroatoms()` 负责挑出并排序（N→S→O→P→卤素→Se，其余按字母），词表和受体列表则按概念／受体把成员的杂原子并起来，一眼能看出差别：**meaty** 的 17 个分子里 11 个带 S、5 个带 N，而 **creamy** 的 13 个全部只含氧；152 个受体里只有 16 个有含硫配体，其余基本是「含氧受体」（OR1G1 的 57 个配体：51 个含 O、5 个含 N、3 个含 S）。`data/molecules.json` 的每条记录也带 `elements` 字段。

### 卤代 / 含硒 / 含磷：两层补法

两个上游都是**天然食品香料**库（Flavornet 的 737 行、OlfactionBase 的受体–配体对），自然界的
气味物质几乎只用 C/H/O/S/N——当时 846 个有结构的分子里，含氯、溴、碘、硒、磷的**一个都没有**。
不是抓漏了，是来源本身没有；所以 F·Cl·Br·I 和 Se 的徽章在页面上永远不出现，那块配色和排序
等于没被真数据走过一遍。

补法分两层：**手工补录**解决「代表性气味」，**系统抓取**回答「到底漏没漏」。

#### 第一层：手工补录 `curated`

另开一个来源 `curated`（显示名「嗅图补录」，CC BY 4.0），数据在仓库的
[`data/curated_odorants.csv`](data/curated_odorants.csv)：26 个有据可查的分子，每条带 CAS、气味词、
元素类、公开条目链接和一句中文备注。

- **卤代 22 个**：软木塞污染的三氯苯甲醚（TCA）与三溴苯甲醚、饮用水的氯代酚、海藻与甲壳类的
  溴代酚、三卤甲烷（氯仿／溴仿／碘仿）、樟脑丸（1,2-／1,4-二氯苯）、游泳池「氯味」的三氯化氮，
  以及碘单质 I₂ —— 碘酒挥发出来的那股味道就是它（碘仿 `CHI₃` 是医院里另一种「碘味」）
- **含硒 2 个**：二甲基硒醚、二甲基二硒醚（富硒植物与微生物的挥发物，蒜味）
- **含磷 2 个**：三甲基膦、磷化氢（熏蒸剂，蒜味／鱼腥）

气味词只取概念词表里已有的说法。为此给词表补了几个别名：`medicinal` 加 `iodine`／`iodoform`、
`chemical` 加 `chlorine`／`swimming pool`／`bleach`、`anise` 加 `anisic`、`moldy` 加
`moldy`／`mouldy`（后两个其实就是概念自己的名字，一直漏着）。中文名走同一套校对流程，`provenance`
写「构造」、`note` 记 PubChem CID 与命名依据（氯仿／溴仿／碘仿这类常用名留作别名）。

手工清单的死穴是「我不知道的东西」，所以要有个能证明漏没漏的来源。

#### 第二层：系统抓取 `pubchem_odor`

PubChem 有 **`Odor` 注释**（几乎全部来自 HSDB——美国国家医学图书馆的毒理库，**公有领域**，可再分发），
一次能拿全：

```powershell
# 全量候选池 -> data/odor-candidates.csv（1,314 行）
.\.venv\Scripts\python.exe -m olfactory_map fetch pubchem-odor
# 只要含碘/硒、且气味文本能对上概念词的子集 -> data/odor-element-gaps.csv
.\.venv\Scripts\python.exe -m olfactory_map fetch pubchem-odor --only I,Se --out data\odor-element-gaps.csv
.\.venv\Scripts\python.exe -m olfactory_map ingest pubchem_odor data\odor-element-gaps.csv
```

管道上每一步都写在输出里，不静默丢数据（2026-12 的一次实际运行）：

```text
pubchem-odor: annotations=2266 compounds=1314 odorless=824 salts=121 unparsable=3 no_cas=6 cas_by_name=6
candidates=1314 with_words=1020 selected=10 -> data\odor-element-gaps.csv
elements in selection: I 6, O 4, Se 4, N 3, Cl 1
```

- **无味去掉**：`ODORLESS`、`practically odorless`、`none` 之类不是气味（824 条）；HSDB 客气的
  写法也算：「NO APPRECIABLE / NOTICEABLE / OBVIOUS / PARTICULAR / CHARACTERISTIC ODOR」说的是
  同一件事，十个农药条目原本就靠这种措辞混了进来。而「no objectionable odor」是**有**味道、只是不难闻，
  照样留下
- **盐和多组分去掉**：SMILES 里有两个片段的（`[Na+].[I-]`）不是「一个气味分子」（121 条）
- **文本要能对上概念词**：`descriptor_terms()` 用我们自己的词表在自由文本里找词，`Pungent, ether-like odor.`
  → `pungent, ether`（连字符当空格，所以能击中 `ether`），复数找单数（`amines`→`amine`）。
  `Pleasant odor`、`MILD ODOR` 一个词都给不出：全量导入时这类条目照样入库（页面上有上游原文、
  没有描述词 chip，不假装知道味道），`--only` 子集则要求先对上词，免得挑出来的 10 条里有一半是空的
- **登记号要能认出来**：HSDB 与 DSSTox 常把 CAS 写成 `CAS-1400-61-9`，只认裸号码会让制霉菌素
  这类条目的号码全部漏掉；同一个 CID 的登记号与名字现在从同一次同义词请求里取
- **一个物质一个名字**：PubChem 的 `Title` 是提交者写的，可能是 224 字的系统名，也可能是
  `Schembl27414419` 这种供应商代码。名字不可用时退回同义词表里第一个像名字的；共享同一个 CAS
  的一批记录再按多数统一（制霉菌素的 30 条记录里 24 条就叫 `Nystatin`），免得页面上出现
  「同一物质九种写法」
- **没有号码但有名字的，按同名补齐**：6 条记录列了 `nystatin` 却没有登记号，而同名的其它记录
  只有 1400-61-9 一个号码——这是个答案，就补上；同名对应两个号码的是个问题，就留着 `cid<CID>`
- **一次 502 不该报废整轮**：抓取是一千多个请求，瞬时错误（429/5xx）按指数退避重试，404 立刻报错

这条路给出的答案很干脆：**PubChem 记录过气味的含碘化合物一共 10 个**（另有 19 个是「无味」的碘盐、
造影剂），其中 6 个的文本能对上词，加上手工补的碘仿（HSDB 只写「Characteristic, disagreeable」）。
全量池导入之后，库里含碘分子 **17 个**（含碘仿、碘单质与造影剂里真有气味的那几个），含硒 **6 个**——
原来一个都没有，因为上游全是天然食品香料库。

**那批「有原文、没词」的页面**（2026-12 过了一遍）：1,314 条 PubChem 记录里原本有 451 个分子的描述
一个概念词都挂不上。把它们的原文按词频排出来看，缺的是两类东西，不是缺页面：

- **真缺词**（已补）：`aromatic`（88 条，全是苯系／甲苯味的工业溶剂，单独建了「芳香族」概念）、
  `penetrating` 14、`sweetish` 13、`chloroform` 13、`terpene`、`acetic`、`aniline`、`mousy`、
  `heliotrope`、`empyreumatic`、`sassafras`、`herring`、`sulfidic`、`halogen`、`hydrocarbon`……
  加上复数与拼写变体（`amines`、`esters`、`mercaptans`、`ammonical`、`spicey`）
- **本来就不是味道**：剩下 264 条的原文是 `Characteristic odor`(35)、`Mild odor`(30)、
  `Pleasant odor`(21)、`Slight odor`(21)……HSDB 在这里记录的是**评价**（好闻／淡／有特征），
  不是**知觉**。这些话不能说成「甜香」或「刺鼻」，所以它们保持没有词、只留原文——
  这正是「上游说了什么」和「我们怎么归类」两件事要分开看的地方。逐条列在 **`/unworded`**
  那一页，按四类说法分组：只给强弱 111、只给好坏 83、说了「有味」没说是什么味 45、
  像某个具体化合物 25

结果：78 个概念、688 条中英别名，1,314 条记录里 1,020 条能挂上词（原来 792），
挂不上的从 451 降到 264。

**碘补齐了吗？** 按「有文字记录的气味物质」这个可核的标准，是；按「世界上所有含碘的气味物」，
没人能证明——这份索引只承诺前者，并把候选池原样留在仓库里，谁都可以接着往下挑。

`curated` 与 `pubchem_odor` 是两个来源：前者是香料语境里挑出来的代表，后者是工业／毒理语境里的
全量记录。首页的来源筛选、详情页的「上游来源」表都能看出一个分子来自哪一层。

#### 维护

补一个手工分子就是往 `curated_odorants.csv` 加一行（CAS 必填，否则会以名字为键、和 PubChem 对不上）。
测试盯着这几件事：`curated` CSV 要能解析成 26 条带 CAS 的记录、每个气味词都要能被
`build_term_index()` 归到某个概念（否则页面上会出现不属于任何概念的孤儿词）、每个
`element_class` 都要有配色和中文名（不然硒会掉进「未知元素」的灰球）、HSDB 的自由文本要被正确
翻译成概念词（`tests/test_pubchem_odor.py`，用注入的假响应，不联网）。

### 按行业闻：行业是一条轴，不是一个数据源

食品、化妆品之外的味道（矿井、喷漆房、电路板车间、纸厂）**没有任何数据库按行业整理过**。行业
气味本质上是「某工艺环节会挥发出哪些化合物」，所以它是数据之上的一条**轴**，不是又一个来源：

- `data/industries.csv`：本项目整理，每个行业拆成工艺环节，每行写清「环节 → CAS → 一句为什么」，
  并给行业一级的依据（NIOSH Pocket Guide、OSHA 标准、国标等）
- 载入后 `/industries` 列出 12 个行业，`/industries/<slug>` 按环节展开分子，分子页反过来显示它出现在哪些行业；
  每个环节都是「这个工艺为什么会挥发出它」的一句话，而不是一张分子清单
- 气味词与气味原文仍来自上游（HSDB／Flavornet），这一层只回答「在哪里会闻到」

```powershell
.\.venv\Scripts\python.exe -m olfactory_map industries data\industries.csv
# industries: rows=322 industries=12 links_created=1 links_updated=321 missing=0
```

覆盖（12 个行业、50 个工艺环节、322 条「分子 × 行业」关联、147 个分子，每个环节 3–8 个）：矿业与冶金、化工与石化、机加工与
金属加工液、纺织与印染、PCB 与电子、涂装与印刷、造纸与制浆、污水处理、农药与农化、制药、食品
加工、烟草与香精。举几个「同一个分子两种读法」的例子：

| 分子 | 在香料库里 | 在车间里 |
| --- | --- | --- |
| 硫化氢 | 臭鸡蛋（低阈值，天然存在于熟肉香） | 矿井、污水厌氧段、纸厂蒸煮——同时是中毒风险 |
| 三甲胺 | 鱼腥（海鲜的「不新鲜」） | 化工胺装置、污水、鱼粉厂 |
| 丁酸 | 黄油酸败（干酪风味的一部分） | 切削液细菌腐败、污水酸化段 |
| 乙酸丁酯 | 果香（香蕉／梨） | 喷漆房稀释剂 |

映射只指向**索引里已有的**分子：`industries` 命令遇到库里没有的 CAS 会报 `missing` 并跳过，绝不
凭空造分子。行业页上的中文名、气味词、气味原文、元素徽章全部沿用分子页那一套，所以不会出现
「行业页说香、分子页说臭」。

维护方式是改 `data/industries.csv` 再跑一次命令（幂等：同样的三元组只更新注释，不会重复插入）。
测试（`tests/test_industries.py`）锁住：缺分子要报告而不是创造、重复载入不翻倍、行文本要带到行业页、
未知行业返回 404。数据包里的 `industries.csv` / `industry_links.csv` 与 `molecules.csv` 一起发布，
所以 GitHub Actions 用数据集重建的站点也有行业页。

示例：

```text
GET /api/v1/molecules?descriptor=vanilla&lang=en        # 精确描述词（只匹配该词条）
GET /api/v1/molecules?concept=花香&lang=zh              # 概念检索：花香/floral/rose/violet… 全命中
GET /api/v1/molecules?concept=floral                    # 中文名与英文概念等价
GET /api/v1/molecules?category=花香                     # 整类检索：连单独成概念的 violet 一起返回
GET /api/v1/molecules?category=violet                   # 任一概念都能扩到它所属的分类
GET /api/v1/molecules?q=121-33-5                      # CAS 精确检索（合并过的旧 CAS 同样命中）
GET /api/v1/molecules?q=C8H8O3                        # 分子式
GET /api/v1/molecules?q=MWOOGOJBHIARFG                # InChIKey（可只用前 14 位骨架）
GET /api/v1/molecules?q=ccc1O                         # SMILES 片段
GET /api/v1/molecules?q=rose                          # 描述词文本：不必知道名字也能找味道
GET /api/v1/molecules?source=flavornet                # 仅看某来源覆盖的分子
```

`q` 里的 `%`、`_` 按字面处理，不会被当成通配符。分子式与 InChIKey 只做前缀匹配（两者本身就唯一定位一个分子），SMILES 与名称做包含匹配。

带 `q` 时结果按相关度排序，而不是按字母：

1. CAS 号（含合并前的旧号）——精确定位一个分子，排最前
2. InChIKey 前缀——同样唯一
3. 名称完全等于关键词
4. 名称以关键词开头
5. 分子式前缀
6. 名称包含关键词
7. IUPAC 名 / SMILES 包含关键词
8. 只有描述词命中（如搜 `rose` 命中气味为玫瑰的分子）

同一档内先看**被几个来源共同收录**（跨库一致的数据更可信），最后才按名称字母序。不带 `q` 的筛选（`concept=floral` 等）保持名称字母序，翻页稳定。

### 闻不到的那一类：无味危险气体

电子鼻的一半用途是替人闻**闻不到**的东西。但如果库只收「有气味词」的分子，一氧化碳、氮气、
六氟化硫这些最需要监测的气体一个都进不来——HSDB 对它们的记录就是一句 `Odorless`，抓取管线按
「无味不是气味」把整批丢掉（见上一节）。所以另开一层 `hazard_gas`（显示名「无味危险气体」），
数据在 [`data/hazardous_gases.csv`](data/hazardous_gases.csv)：26 条，每条带 PubChem 条目链接、
一句危害说明和职业限值，按危害分五组呈现在 **`/hazard`** 页上（`GET /api/v1/hazards` 给程序用）。

- **气味词固定写「无味」**：词表为此新增 `odorless` 概念（无味／无臭／无气味；`odorless` /
  `odourless` / `no odor` / `inodorous`），并在 `term_zh` 里给出中文。描述词列同时写
  `odorless, 无味`，因为库里所有分子都是中英两枚词条并列——只有英文那一枚会让中文读者以为漏了
- **危险写在数据里，不是写在文案里**：CSV 多一列 `hazard`（有毒／剧毒／窒息／易燃·窒息／放射性），
  载入后进 `source_records.payload`。检索卡片上是徽章，分子页标题栏也是，分子页正文再展开一整句
  （「NIOSH REL TWA 25 ppm，IDLH 1200 ppm。电子鼻靠电化学或 NDIR 通道识别」这种）
- **「无味」不参与气味相似计算**：`odour_similarity` 把 `odorless` 从余弦里排除。留着它，这批
  气体彼此就是「气味 100% 相同、结构 0%」——恰是它们最不该被比较的地方。它们的「气味相近」一栏
  改写一句：这一条记录为「无味」，没有气味可比，正是它需要电子鼻的理由
- **端上元素要有配色**：氦、氡、氩、汞是这套表里后来才出现的元素，`_ATOM_COLORS` /
  `_ELEMENT_NAMES_ZH` 各补一行，否则页面上是「未知元素」的灰球。`tests/test_structures.py` 现在
  同时检查这两份 CSV 的每个 `element_class`
- **没有重原子的分子也要能出坐标**：氢气是 `[HH]`，`conformer_mol_block()` 原来在找视图主轴时
  除以零，整站构建会在这里停下

收的 26 个分五类危害，覆盖五个真实场景：

| 组 | 分子 | 典型场景 |
| --- | --- | --- |
| 剧毒 2 | 全氟异丁烯、汞（蒸气） | 含氟材料过热分解；汞法氯碱与含汞仪表 |
| 有毒 6 | 一氧化碳、硫化羰、溴甲烷、硫酰氟、四氟乙烯、六氟丙烯 | 燃烧与合成气；粮食与土壤熏蒸；含氟单体 |
| 易燃·窒息 5 | 甲烷、乙烷、丙烷、氢气、1,1-二氟乙烷（R152a） | 燃气、合成氨、焊接与制冷剂 |
| 窒息 12 | 二氧化碳、氮气、氦气、氩气、六氟化硫、四氟化碳、二氟二氯甲烷（氟利昂 12）、二氟一氯甲烷（氟利昂 22）、三氟甲烷（R23）、三氯三氟乙烷（CFC-113）、哈龙 1301、哈龙 1211 | 密闭空间惰性气体、制冷与空调、灭火剂、精密清洗 |
| 放射性 1 | 氡 | 井下与地下空间 |

**不追求「所有无味气体」**，只收有公开危害记录与职业限值的，且气味必须真被记作无味（HSDB 原文，
或全氟代饱和物这类无官能团、文献一致记作无味的物质）。氡是反例——它无味、致癌，但只能靠氡探测器
测，常规气体传感器对它无能为力；列在这里是为了把这一层的边界说清楚，而不是凑数。

行业轴接上 21 条关联：一氧化碳进矿业「爆破与柴油设备」、化工「合成气与羰基化」和烟草「烟叶调制
与发酵」（烤房燃煤）；甲烷与二氧化碳进污水「厌氧与腐败」与食品「发酵」；含氟气体进 PCB「气体与
化学品」与「焊接与助焊剂」；溴甲烷与硫酰氟进农药「熏蒸」；汞与氟利昂进化工「卤素与无机酸」；
四氟乙烯与六氟丙烯进「环氧与单体」；CFC-113 进机加工「清洗与脱脂」；哈龙 1301 进 PCB「气体与
化学品」；氡进矿业「硫化矿采掘与坑道」。

```powershell
.\.venv\Scripts\python.exe -m olfactory_map ingest hazard_gas data\hazardous_gases.csv
.\.venv\Scripts\python.exe -m olfactory_map enrich --cas 630-08-0 74-82-8 ... --names
```

**每条都要写中文名**（走 `docs/zh-names-reviewed.csv` 同一套流程）：一氧化碳、二氧化碳、甲烷……这些
名字本身没有争议，但没有中文名的分子在页面上只剩英文，行业页也就没法读。

### 怎么测：仪器知识，不是标定数据

「四元索引」里的传感器那一元一直是空的（`sensors=0`、`sensor_response_curves=0`），而且应该继续空着——
响应曲线要拿器件和标气在实验室里跑出来，本库没有条件，编一条就是造假。但**另一半问题**可以如实回答，
而且不需要任何硬件：某个分子**能用哪一类仪器测**、量程到哪、分辨率多少、什么东西会干扰它。

[`data/detection.csv`](data/detection.csv)：165 条 / 159 个分子 / 11 类仪器，每条带厂商数据手册或标准方法的链接。

| 类别 | 条数 | 它能回答什么 |
| --- | --- | --- |
| 电化学 | 34 | 单个气体浓度（ppm 级），现场报警的主流 |
| 催化燃烧（LEL） | 6 | 可燃总量，不分是哪一种碳氢 |
| NDIR（红外吸收） | 9 | 有特征吸收峰的气体（CO₂／CO／CH₄／制冷剂），可到分子级 |
| 半导体（MOS） | 8 | 广谱 VOC 的相对变化：便宜、灵敏、选择性差 |
| PID（光离子） | 45 | TVOC 总量，按电离能一刀切 |
| 比色管／纸带 | 31 | 半定量单次测量，不需要电源 |
| 卤素检漏（加热二极管） | 1 | 「有卤代物」，不问是哪一种 |
| 金膜富集（CVAAS） | 1 | 汞蒸气，元素专一 |
| 间接（氧/热导） | 3 | 惰性气体的真正指标是氧含量 |
| 非化学传感（α 谱） | 1 | 氡：放射性，不是化学传感 |
| 实验室方法（GC-MS／FTIR） | 26 | 分子级定性定量，但只能在实验室 |

几个刻意的取舍：

- **每行先写干扰，再写量程**。量程好看，干扰才决定能不能用：PID 对苯与甲苯给的是同一个数，
  催化燃烧对甲烷与丙烷一视同仁。
- **把「PID 照不到」写进去**：10.6 eV 的灯点不着电离能更高的分子——二氯甲烷 11.3 eV、
  三氯甲烷 11.4、四氯化碳 11.5、氯甲烷 11.3，读数是零不等于没有泄漏。这四条用的是比色管／GC
  与红外通道，页面上单列成「三个最常见的误判」之一。
- **区分「现场能测」与「只能送实验室」**：159 个分子里 132 个有现场通道，27 个只能靠
  GC-MS 或放射性测量（氡、香兰素、全氟异丁烯等）。这个分界是仪器物理极限，不是数据缺口，
  `/detection` 页开头就把它算给你看。
- **明确标出不存在的通道**：氡没有化学传感；氮气、氦气、氩气只能测氧间接判断；全氟异丁烯的
  TLV 是 0.01 ppm，只有实验室方法够得着；香兰素的蒸气压太低，只能采样＋色谱（或人）。
- **全部 26 个无味危险气体都有对应的测法**，`tests/test_detection.py` 用测试锁住这条——
  危险层里出现一个「不知道怎么测」的气体，就是这一层的洞。
- **行业轴是完整性的准绳**：`data/industries.csv` 里出现的每一个分子（147 个）都必须有一条检测
  记录——要么写清怎么测，要么写清为什么只能送实验室（马拉硫磷、苯并[a]芘这类非挥发物）。
  这条同样是测试锁住的：新增一个行业环节却没说它怎么测，CI 会红。
- **数字给量级，不装作精确**：量程写「典型 0–500 至 0–2000 ppm」，分辨率写「1 ppm 量级」，
  因为具体型号之间本来就有差别，读者按链接去查数据手册即可。

呈现：`/detection` 页按仪器类别分组列出全部条目；分子页标题下挂一行「怎么测」小标签（悬浮显示
器件、量程、干扰）；`GET /api/v1/detection` 与分子详情的 `detection` 字段给程序用。
这张表不进数据库——它是关于仪器的知识，不是对某台仪器的测量，`build-static` 与 API 直接读仓库里
这份 CSV，也随数据包一起发布。

### 鼻子能不能当报警器：阈值 vs 限值

有了「该测什么」（无味危险层）和「用什么测」（检测方法层），还差最后一个数：**灵敏度要到多少**。
挥发性物质有两个关键时刻——**闻得到**的浓度（HSDB 的 `Odor Threshold`，嗅觉阈值）和**允许吸入**的
浓度（ACGIH 的 8 小时 TWA 限值）。两者相除，就是鼻子能不能当报警器的答案。

`olfactory-map thresholds` 把 PubChem 上这两组 HSDB 注释抓下来（公有领域），统一换算成 ppm：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map thresholds
# thresholds: annotations=4843 rows=755 odour=286 tlv=469 paired=213 -> data\thresholds.csv
```

换算规则写在 [limits.py](src/olfactory_map/ingest/limits.py) 里，都是被真实数据逼出来的：

- **质量浓度按 25 °C 的摩尔体积折算**：`ppm = mg/m³ × 24.45 / 分子量`（分子量来自库里的 PubChem 补齐）
- **范围取低端**：「29 to 300 ppm」取 29（最敏感的鼻子；限值同理取最严的那个）
- **水和空气分开写时只取空气**：`Water: 20 mg/L; air: 13 ppm` 取 13，因为呼吸的是空气
- **科学计数法、千分位、括号指数都要认**：`2.90x10-5 mg/l`、`5,000-20,000 PPM`、`2.49 X 10(4) ppb`
- **百分比不是浓度**：HCN 的原文里有「20% 的人闻不到」，第一版把它当成了 200000 ppm——这类
  句子直接不给数，而不是给个错的
- **「no odor up to 250 ppm」是下界不是阈值**：记为 `gt`，页面上显示 `250+`，判断时按最坏情况算
- **mg/L 是水里的浓度**：肼的原文是「160 mg/L」，当作空气读会变成 122075 ppm——除非句子明说 air，
  否则这条阈值直接不给数
- **分子量是前提**：质量浓度换算全靠它，所以先把全库 1989 个分子的 PubChem 属性补齐
  （有没有分子量的分子从 907 涨到 1976），覆盖率因此从 436 个分子涨到 542 个

结果（2026-12 一次实际运行）：**542 个分子拿到至少一个数，213 个两个数都有**——

| 判断 | 数量 | 含义 |
| --- | --- | --- |
| 闻到时已经超限 | 63 | 阈值高于限值 3 倍以上，闻到时已经该戴面具了（TDI 差 2100 倍、2-甲氧基乙醇 600 倍） |
| 阈值与限值同级 | 47 | 相差不到 3 倍，能闻但余量很小 |
| 闻得到就还安全 | 103 | 阈值低于限值 3 倍以上，鼻子是有效的早期预警 |

3 倍是刻意的宽容：这些数字来自不同实验室和不同受试人群，本来就在一个量级内浮动。散在
`/thresholds` 页（按失败优先排序，每条带原文与 HSDB 链接）、分子页的一行「阈值／限值」标签，
以及 `GET /api/v1/thresholds` 与分子详情的 `thresholds` 字段。

**和危险层的关系**：一氧化碳、汞蒸气这类**完全无味**的物质根本没有阈值可谈，它们不在这一页，
在 [`/hazard`](#闻不到的那一类无味危险气体) 那一页——两页合起来才覆盖「鼻子失灵」的两种情况：
闻得到但太晚，以及根本闻不到。

### 第三个描述词来源：FEMA 的风味档案

上游三家各缺一角：Flavornet 只写一个词（`roast`），HSDB 写的是工业化学品的散文，OlfactionBase
只有受体配对。于是焙烤食品那一支——吡嗪、呋喃、硫醇——长期只有一两个词可用。**FEMA**（美国香料与
萃取物制造商协会）给每种食用香料一份标准化短描述，「Cocoa, Coffee, Green, Mocha, Roast」，
PubChem 把它放在自己的 `FEMA Flavor Profile` 段里。

```powershell
.\.venv\Scripts\python.exe -m olfactory_map fema-profiles
# fema-profiles: profiles=1982 not_in_index=1455 no_words=30 rows=492 terms=160 -> data\fema-profiles.csv
.\.venv\Scripts\python.exe -m olfactory_map ingest fema data\fema-profiles.csv
# [fema] seen=492 created=492 descriptors_linked=1113
```

四条规矩：

- **只给库里已有的分子加词，不偷偷扩库**：FEMA 的 1,982 条里有 1,455 条是索引里没有的物质，
  直接丢弃并计数。放进来会凭空多出上千个没有结构、没有中文名的分子，把
  「全库每个分子都有中文名」这条不变式一下打破
- **词表仍然是闸门**：`FEMA Flavor Profile` 是短词表，但 `Mocha` 这类词不在我们的概念词表里，
  过滤掉——原句完整留在 CSV 的 `profile` 列，谁想加这个概念，改词表后重新 `ingest` 即可
  （adapter 每次从原句重算词，不读预先算好的列）
- **CID → CAS 走两条路**：先查 `enrich` 留下的本地缓存（1,269 个 CID），剩下的批量问 PubChem
  的同义词表，答案缓存在 `data/cache/fema/cid-cas.json`——第二次运行零请求
- **整份索引只要两页 JSON**：PubChem 的 heading 索引接口本身就带文本，不必逐个化合物去抓

效果：**有描述词的分子 1,608 → 1,689，描述词链接 2,697 → 3,810**。`?source=fema` 可以只看这一层
（分子页的标签会标 `fema`），和「气味配方」那一层也不冲突：配方回答「一起是什么味」，这一层回答
「单独是什么味」。

### 中文名补到最后一个：1,989 个分子全都有中文名

原先有 10 个分子刻意留空（冷门农药、香料商品名、行业里提过的物质）。现在**全部补上**，分三档做法：

- **有中文通用名的直接用**：活化酯（acibenzolar-S-methyl）、乙嘧硫磷（etrimfos）、茵草敌（EPTC）——`confidence=high`
- **商品名音译**：特拉赛麝香（Traseolide），中文调香文献的通用译法，系统名放别名位
- **没有通行名的按结构命名**：ethoate-methyl、fosthietan、piperalin、dimethoxane、苯亚氨基碳酰氯、
  2,3:4,5-二(2-丁烯基)四氢糠醛——`provenance=构造`、`confidence=medium`，`note` 写明「中文无通行名，
  按 SMILES 结构系统命名」；可核的系统名或译名放别名位（例如「伐线丹」未经权威表核对，只作别名不作正名）

**查证过程值得记一笔**：PubChem 的同义词表里这 10 个一个中文都没有（`compound/cid/*/synonyms`
过滤 CJK 全空），中文站点按 CAS 拼 URL 抓下来也不稳定，所以没有「抄一个现成的」这条路。名字是从结构
推出来的，可信度写在表里——谁不同意，改 `docs/zh-names-reviewed.csv` 一行就行。

### 行业里提到、但库里没有的那些物质

上一轮整理行业轴时，有 10 个物质因为在库里查不到 CAS 而被跳过。现在逐条结清：

| 物质 | 决定 | 理由 |
| --- | --- | --- |
| 一氧化碳、溴甲烷 | **已入库** | 两个都在 `hazard_gas` 层（见上一节） |
| 乳酸（50-21-5） | **补入 `curated`** | HSDB 主记录写 `Odorless`，同组记录还有 `Weak unpleasant odor` 与 `very slightly acrid odor`；食品发酵环节原本缺一个酸味代表 |
| 丙烯腈 | 不入 | HSDB 的记录互相矛盾（`practically odorless` ↔ `irritating`）；更要紧的是 TLV 2 ppm 低于嗅觉阈值，它属于「嗅觉不报警」的问题，不属于气味层 |
| 硫酸、硫磺 | 不入 | 纯品无味；车间里闻到的酸雾与臭鸡蛋味来自 SO₂／H₂S，两者都已在库 |
| 松节油、混合二甲苯、混合甲酚 | 不入 | 是混合物（UVCB），本库以单个分子为单位；组分（α-蒎烯、二甲苯异构体、甲酚异构体）本来各自在库 |
| 2,4-癸二烯醛 | 暂不入 | 气味确凿（油炸／油脂氧化），但 PubChem 没有它的 `Odor` 注释，手上没有能点开的来源；油脂氧化环节已有己醛、壬醛、辛醛，不缺口 |

结论：**10 个里 3 个进了库**（2 个在危险层、1 个在气味层），**7 个有明确的不入库理由**——不留悬案。

### 复合气味：为什么「书香」不是一个分子

有人问「书香有吗？书香是纸张和墨的混合吗？」——**不混合，是四组反应同时在跑**：

| 来源 | 分子 | 闻起来 |
| --- | --- | --- |
| 木质素缓慢氧化 | 香兰素、苯甲醛、愈创木酚 | 甜香、杏仁、烟熏药味 |
| 纤维素／半纤维素水解 | 糠醛 | 面包与坚果 |
| 酸性纸水解、胶料老化 | 乙酸 | 酸味 |
| 潮气带来的霉菌 | 1-辛烯-3-醇、己醛 | 蘑菇的「闷」、油脂的青 |

旧书库里这 8 个分子一直都在，缺的是「它们一起才叫书香」这句话。所以加一层
`data/recipes.csv`：**复合气味不是一个分子，是一组角色**。

- `recipe_slug` / `recipe_zh`：气味本身（旧书味、雨后土味、爆米花、烤面包皮、烘焙咖啡、
  割草、海边空气、新轮胎、皮革、泳池的氯味——**10 个**）
- `role`：`主调` / `和声` / `底色`，按「这个味道靠谁立住」排，不是按含量
- `cas` + `name` + `note`：**每行都必须指向库里已有的分子**，`note` 说明它在这个气味里干什么
- `summary` + `reference`：整段解释与文献，每行重复（CSV 得能独立读一行）

**43 行，30 个不同的分子**。几条值得单说的结论：

- **书香不是墨**：墨（炭黑）几乎不挥发，闻到的甜来自纸里的木质素，酸来自纸和胶料
- **雨后土味（petrichor）** 是放线菌的代谢物（土臭素、2-甲基异冰片）＋植物旱季油脂，不是「泥土」
- **泳池的「氯味」不是氯气**：是三氯化氮，氯与汗、尿里的含氮物反应生成——越脏越呛
- **新轮胎的味来自配方**：噻唑类硫化促进剂残留的苯并噻唑，不是橡胶本身
- **皮革的味是工艺的味**：鞣制与防腐残留的甲酚、苯酚，加植物鞣剂的烟熏

**这里没有比例。** CSV 不是调香配方，`主调/和声/底色` 也不是配比——真实浓度无从取得（同一本书
在不同湿度下挥发谱就不一样），编一个比例只会让人当真。这一层回答的是「这个气味由什么组成」，
不是「怎么复刻」。

**缺口怎么结清的**：烘焙咖啡的核心 2-呋喃甲硫醇（糠基硫醇）其实一直在库里，只是上游 Flavornet 把
英文名拼成了 `fufuryl mercaptan`，搜 `furfuryl` 搜不到。现在在 `name_resolutions.csv` 里把它裁定成
`furfuryl mercaptan`——**上游原拼写仍留在 `source_records.raw_name`**，要核对的随时能看到，页面上
不再带错字；同时把它接进咖啡配方当主调。烤面包皮的 2,3,5,6-四甲基吡嗪补进库（描述词取 PubChem 里的
**FEMA Flavor Profile** 段：`Cocoa, Coffee, Green, Mocha, Roast`），接进吐司配方。皮革那句「喹啉类为
特征组分」查不到出处——PubChem 对异喹啉没有 `Odor` 注解，只有维基百科的 `penetrating, unpleasant
odor`——所以**异喹啉照样入库，但那句话从皮革的 `summary` 里删掉了**：宁可少一个成分，不留一句没有
来源的断言。

呈现：`/recipes` 页每个气味一块（按角色顺序列成分，链到分子页）、分子页挂「出现在配方」标签
（`#slug` 直达）、`GET /api/v1/recipes` 给程序用。这张表和检测层、阈值层一样不进数据库，
`build-static` 与 API 直接读仓库里这份 CSV，也随数据包一起发布。

## 数据模型

| 表 | 作用 |
| --- | --- |
| `molecules` | CAS 唯一主键的分子；名称、IUPAC 名、分子式、SMILES、InChIKey 等可从上游补齐 |
| `molecule_cas_aliases` | 同一物质的其他 CAS 号（合并后的重复登记），按任一 CAS 均可查到该分子 |
| `sources` / `source_records` | 上游来源与其原始行；`(source_id, external_id)` 唯一，`molecule_id` 为空即未对齐 |
| `descriptor_concepts` / `descriptors` / `molecule_descriptors` | 语言无关概念 → 具体语言词条 → 分子关联（含来源与排序） |
| `name_resolutions` | 人工裁定的同名歧义表：`(raw_name, source)` → CAS + 统一首选名 |
| `molecule_names` | 本项目补的名字，与上游 `preferred_name` 分开存放：中文名（`lang=zh`，经校对）、英文名（`lang=en`，`source=pubchem`，只给上游没记名字的分子）；同一分子同语言可多条，其中一条为 `preferred` |
| `receptors` / `receptor_activities` | 嗅觉受体与活性证据；OlfactionBase 的 OR–气味物质对只给"是否结合"，`ec50_um` 留空 |
| `sensors` / `sensor_response_points` / `sensor_response_curves` | 仪器通道、浓度–响应点、幂律拟合结果 `response = a * concentration_ppm ** b` |

对齐规则（严格按顺序，绝不跨步合并）：

1. **CAS 校验通过** → 按 CAS 命中或新建分子（`match_method=cas`）；
2. **人工裁定表命中且该名称在此来源下唯一** → 用表里的 CAS（`match_method=resolution`）；
3. **同名精确匹配** → 回退到已有分子（`match_method=name`）；
4. **都不中** → 保留记录、计入 `unmatched`，绝不猜测。

名称修复：同一来源重复导入时，若分子名仍等于该记录上一次的原始名，则允许用新记录的解析结果纠正（例如索引页把 `2,5-dimethyl-3-ethylpyrazine` 按逗号截成 `2` 这类历史错误）。其他来源或人工整理过的名称永不被覆盖。

## 导入文件格式

适配器按表头别名识别列，`CAS No.`、`cas_no`、`CAS号` 都认；描述词按 `, ; 、 / |` 与 `and` 切分。`flavornet` 适配器还能直接读它的 HTML 页面（索引页或详情页），因此 `fetch` 抓下来的文件、手工另存的页面都能 `ingest`。最小可用 odor 文件：

```csv
cas,name,odor_descriptors
121-33-5,Vanillin,"vanilla, balsamic"
```

中文补充词表（独立来源，避免覆盖上游同 CAS 记录）：

```csv
cas,名称,气味
121-33-5,香兰素,香草，甜香
```

传感器数据（一行一个浓度台阶）：

```csv
device,channel,sensor_type,cas,concentration_ppm,response
MOS-8,1,MOS,121-33-5,1,0.40
MOS-8,1,MOS,121-33-5,10,1.27
```

## 数据使用与免责

**本项目索引什么、不索引什么**

嗅图只做一层「对齐索引」：以 CAS 号为键，记录某个分子在哪些上游库出现过、这些库用什么词描述它、以及（有实验数据时）它的受体与传感器响应。它不是一个重新发布的化学数据库 —— 不镜像上游、不整库复制、不提供上游内容的全量导出。

**CAS 号与商标**

- CAS Registry Number（CAS RN）是化学物质的事实性标识符，ACS 不对单个号码主张著作权，可自由用于索引与引用。
- `CAS`、`CAS Registry Number` 是美国化学会（American Chemical Society）的注册商标。本项目仅在“标识符”含义上使用该名称，与 ACS 无隶属、赞助或背书关系。
- 请勿用本项目批量抓取或再分发 CAS REGISTRY 数据库；需要批量号码时使用官方免费入口 <https://commonchemistry.cas.org>。

**分子与结构数据**

- 分子式、SMILES、InChIKey、分子量取自 PubChem 的公开条目，属于化学事实，不做版权主张；`data/curated_odorants.csv` 里每行都带对应的 PubChem 条目链接。
- **PubChem `Odor` 注释**（`data/odor-candidates.csv`、`data/odor-element-gaps.csv`）几乎全部来自 HSDB——美国国家医学图书馆的公有领域资料，可再分发；每行仍带 PubChem 条目链接与 CID，查得到原始出处。
- **本项目自建的部分**（`data/curated_odorants.csv`、`data/industries.csv`、中文名、对齐关系、中英词表）按 **CC BY 4.0** 发布，署名即可再用。气味描述是常识性的感官结论（如「三氯苯甲醚＝霉味」），不转载任何站点的词表原文；行业映射的工艺环节是我们的整理，行业一级的依据（NIOSH／OSHA／国标）逐条写在 `reference` 列。

**第三方上游数据**

- TGSC、Flavornet、OlfactionBase 等上游库的内容版权归各站点所有，其使用条款（Terms of Use）对导入、缓存、再分发有约束。
- 本项目不附带任何上游原始数据。`.gitignore` 排除了 `data/raw/`（上游导出）与 `data/cache/`（API 响应缓存），请把上游导出文件放在该目录且不要提交。
- 各适配器的来源与许可说明记录在代码的 `url` / `license_note` 字段中，也可通过 `GET /api/v1/sources/available` 查询；导入前请自行确认站点现行条款。
- 对外发布基于上游的数据集前，请评估是否构成“实质性提取”：少量事实性字段（CAS、名称、数个描述词）用于索引通常风险较低；整库导出、公开镜像或商业再分发需取得授权。为便于追溯，每条上游行都保留在 `source_records` 中（含来源、外部 ID、对齐方式）。

**仓库内自建数据**

- `src/olfactory_map/data/vocab_zh_en.json`（75 个气味概念、601 条中英别名）由本项目编写，随仓库以 Apache-2.0 发布。
- `tests/data/` 下的样例文件为手写示例，不对应任何上游导出。

**免责**

本项目按“现状”提供，不对索引数据的完整性、准确性或特定用途适用性作任何担保；因使用本项目或第三方数据产生的合规责任由使用者自行承担。本节不构成法律意见，涉及商业发布请咨询专业律师。

第三方名称与归属汇总见仓库根目录的 [NOTICE](./NOTICE)。

## 同名歧义裁定

不同库对同一名称的颗粒度不同：Flavornet 把 71-36-3（1-丁醇）和 78-92-2（2-丁醇）都叫 `butanol`。**自动合并会把两种物质写成一个分子，错误隐蔽且难以追溯**，所以歧义一律交给人：

`src/olfactory_map/data/name_resolutions.csv`（随仓库版本管理，导入时自动生效）：

```csv
raw_name,source_db,cas_number,preferred_name
butanol,flavornet,71-36-3,1-butanol
butanol,flavornet,78-92-2,2-butanol
```

规则：

- `source_db` 填适配器 slug 或站点显示名（`flavornet` / `Flavornet` 都认）；留空表示对所有来源生效，来源级条目优先。
- 同一 `raw_name` + 同一 `cas_number` 的重复行保留更完整的 `preferred_name`。
- **同一名称在同一来源下对应多个 CAS 时，该名称不会被自动指派 CAS**：只有记录自带 CAS 才能落库，否则保持 `unmatched`。
- **拼写错误也走这张表**：Flavornet 的 `fufuryl mercaptan`（98-02-2）在这里裁定为 `furfuryl mercaptan`——上游原拼写留在 `source_records.raw_name` 里不动，页面上不再出现错字，检索 `furfuryl` 也能命中。
- 同一名称在不同来源指向同一 CAS 无需入表 —— 索引本来就以 CAS 为键，自动合并。
- 若冲突各条目的 **InChIKey 完全相同**，那不是一个名称对应多种物质，而是同一物质登记了多个 CAS（重复登记），`conflicts` 会标注 `[same substance, duplicate CAS]` 并跳过导出 —— 这类问题需要的是**合并策略**，不是改名。

裁定流程：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map conflicts                     # 查看当前冲突
.\.venv\Scripts\python.exe -m olfactory_map conflicts --write stub.csv   # 导出待填表
# 人工补 preferred_name（必要时调整 cas_number），把行合并进 name_resolutions.csv
.\.venv\Scripts\python.exe -m olfactory_map seed                         # 载入裁定表
.\.venv\Scripts\python.exe -m olfactory_map ingest flavornet data/raw/flavornet.tsv --force
.\.venv\Scripts\python.exe -m olfactory_map audit                        # 冲突应为 0
```

`ingest` 默认应用裁定表（导入即规范化）；需要看原始名称时加 `--no-resolve`。

## 一物多号：重复 CAS 的合并

同一物质有时被登记成多个 CAS（例如肉桂酸甲酯 103-26-4 与 1754-62-7），于是同一分子会被拆成两条记录，描述词证据也被拆散。合并**只依据 InChIKey**，绝不按名字：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map merge --dry-run   # 先看会发生什么
.\.venv\Scripts\python.exe -m olfactory_map merge             # 执行
```

- 保留哪条：**上游记录最多者优先**；打平时取 CAS 号最小者（CAS 按注册先后分配，最小号通常是最早的登记）。
- 被合并的 CAS 写入 `molecule_cas_aliases`，`GET /api/v1/molecules/{任何别名}` 与检索都仍能命中同一分子，详情里返回 `cas_aliases`；静态站没有后端，所以构建时给每个别名写一张 `noindex` 跳转页（见[发布成静态站点](#发布成静态站点github-pages)），旧链接不会 404。
- 子表（来源记录、描述词、分子名、传感器点/曲线、受体活性）整体迁移；与主记录冲突的重叠项去重后丢弃，计数会打印出来。
- **分子名也一起搬**：中文名是人工核过的，跟着重复记录删掉等于白做一遍——主记录已有的同名不重复，同语言只能有一个 `preferred`，所以被并那侧的 `preferred` 降为别名而不是丢弃（2026-12 补的，之前这一步会静默丢名字）。
- 两个分子 InChIKey 不同时**拒绝合并**并抛错 —— 宁可不合并，也不能错合并。
- 合并是幂等的，重复导入也不会把别名 CAS 重新建成分子（`match_method=cas_alias`）。

2026-12-07 把最后 4 组重复登记并掉了：`106-28-5 → 4602-84-0`（金合欢醇）、`14371-10-9 → 104-55-2`（肉桂醛）、`4170-30-3 → 123-73-9`（巴豆醛）、`4180-23-8 → 104-46-1`（茴香脑）。四个号在 PubChem 上是同一个 CID 的同义词，分子数 1993 → 1989，`audit` 的「重复登记」从此归零；茴香脑也一次拿到原本只挂在别名号上的 2 条受体证据。

### InChIKey 从哪来，决定了它有多可信

合并的全部风险集中在一点：**InChIKey 错了，合并就错**。所以 `enrich` 只接受 PubChem 的**精确同义词匹配**（`name_type=complete`），既不用模糊名搜索，也不用 `RegistryID` 交叉引用：

| 途径 | 问题 | 现在的用法 |
| --- | --- | --- |
| 模糊名搜索 | PubChem 默认会返回"最接近的东西"，未知 CAS 也拿得到结构 | **不用** |
| `RegistryID` 交叉引用 | 由提交方填写，身份关联已知有错（103-26-4 指向顺式异构体） | **不用** |
| 精确同义词 | CAS 必须作为该 CID 的同义词存在 | **唯一来源** |

这条是实测之后收紧的：索引里 859 个 CAS 中，**只有 1 个**只因 xref/模糊匹配才拿到结构（`29354-98-1`），而它正是唯一一次错误合并的来源 —— 它被当成鲸蜡醇，随后把真正的鲸蜡醇记录（`36653-82-4`）并了进去。少这一个分子的结构，换来的是"合并建立在精确匹配之上"。

### 合并错了怎么退回

```powershell
.\.venv\Scripts\python.exe -m olfactory_map unmerge 36653-82-4                  # 拆回独立记录，不带结构
.\.venv\Scripts\python.exe -m olfactory_map unmerge 36653-82-4 --keep-structure # 结构已为该 CAS 核实过时才用
```

`unmerge` 会把别名 CAS 恢复成独立分子、把属于它的来源记录迁回去、复制描述词证据，然后删掉别名行。上面那次误合并就是这么修的：`36653-82-4` 带着核实过的结构拆出来，`29354-98-1` 的结构被清空（因为它本来就没有精确匹配）。

## 中英描述词表与概念检索

`src/olfactory_map/data/vocab_zh_en.json` 是词表源文件（78 个概念、693 条中英别名：311 中文 + 382 英文），`seed`/`init-db` 会把它写进 `descriptor_concepts` + `descriptors`：

- 导入时，描述词按 `(语言, 归一化文本)` 归到概念上（`sweet`、`甜香`、`honeyed` → `sweet`）；词表里没有的词照样入库，只是没有概念，`audit` 会把它们列出来，作为下一轮补词表的依据。
- 检索时是**三层**粒度，从窄到宽：
  - `?descriptor=vanilla` —— **精确**匹配该词条；
  - `?concept=花香` —— **概念**匹配，`花香` / `floral` / `rose` / `lilac` 属于同一概念，返回同一批分子（实测 71 个）；
  - `?category=花香` —— **整类**匹配，概念之上还有一层分类（花香、果香、木质……），所以 `?category=花香` 会连 `violet`（紫罗兰，单列为一个概念）一起返回（实测 72 个）。`category` 既接受分类名，也接受该分类里任一概念 slug（`?category=violet` 等价于整类）。网页上对应「含同类」勾选框。
- **自由文本也能说中文**：搜索框里的词如果正是词表里的某条别名（`果香`、`花香`、`霉味`、`roasted`），除了照字面匹配，还会按**它指向的概念**再匹配一遍——所以 `q=果香` 返回 245 个分子（整个 `fruity` 概念），页面顶部会写明「关键词按概念 果香 匹配」，免得 245 个不含这两个字的卡片看起来像 bug。静态站没有后端，这份「别名 → 概念」映射随首页一次性下发，由 `search.js` 在浏览器里做同样的展开。概念下拉框的选项现在写作「果香 · fruity」——值仍是 slug（它是 URL 参数），标签给人看。
- 词表只增不改语义：加载时会检查同一别名是否被两个概念同时占用，冲突直接报错（`build_term_index`），避免导入时静默取最后一个。

### 中文别名是哪来的：查过、数过，不是估的

中文别名全部是本项目自己写的。**没有可直接引用的中文气味词表**：ISO 5492《感官分析 词汇》与等同采用的 GB/T 10221 都要购买/仅限阅读，白酒、茶叶、咖啡的「风味轮」是有版权的图，公开的中文气味词表没有一个给出可再分发的许可。所以这一层是自建，跟着仓库按 CC BY 4.0 发布，`vocab_zh_en.json` 的 `note` 里也这么写。

既然是自建，缺口就不靠猜，而是**从我们自己的中文语料里数**：把 `recipes.csv` / `industries.csv` / `hazardous_gases.csv` / `curated_odorants.csv` 的中文按标点切段，取「以 香/味/臭/气/腥/膻/骚 结尾」或「以 焦/霉/腐/酸/潮… 开头」的 2–6 字片段，减去词表已知的，剩下的就是语料在用、词表不认识的词。第一次跑出来 21 个候选，其中 6 个确实是气味词，补进词表：

| 词 | 出现次数 | 归到 |
| --- | --- | --- |
| 溶剂味 | 38 | `ethereal`（本来就有「溶剂感」） |
| 烟气 | 6 | `smoky` |
| 土壤 | 3 | `earthy` |
| 馊味 | 2 | `sour` |
| 仓库味 | 1 | `moldy` |
| 胺味 | 1 | `pungent`（本来就有「氨味」） |

其余候选（书香、旧书味、泳池味、海边空气、熏蒸、烟碱…）不是气味概念：有的是复合气味（属于配方那一层），有的是动词或物质名。**宁可少补，也不把「旧书味」硬塞进某个概念**——那会让检索给出看似合理的错结果。

### 词表缺口与近似重复

新来源会带来词表里没有的描述词。`vocab-suggest` 用字符串相似度**提议**该归到哪个概念，而不是自动归并：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map.cli vocab-suggest --duplicates
```

实测（把 `citrussy`/`rosey`/`vanila`/`zzzz` 临时放进库里）：

```text
[en] 'citrussy'   -> citrus 0.86
[en] 'rosey'      -> floral 0.89      # rose 是 floral 的别名，所以指向的是概念
[en] 'vanila'     -> vanilla 0.92
                                      # 'zzzz' 没有提议：宁可不提，也不猜错
```

`--duplicates` 列出"不同概念里读起来几乎一样"的词对，用来发现同一概念被拆成两个 slug 的情况。真实词表里曾有一对：`hummus`（豆香）≈ `humus`（土质，腐殖土）——发音相同、意思无关，**这正是不能自动合并的原因**。后来 `hummus`（鹰嘴豆泥）被删掉了：它是食物名而不是气味词，英文母语者描述豆香也不会用它。删掉后 `seed` 会把库里那条没有分子引用的别名一并清掉（`descriptors +0 -3`），而**有分子在用的别名永远不删**。提议由人裁定，改 `vocab_zh_en.json` 后 `seed` 生效。

### 词表是两层：概念归并 + 单词翻译

- **概念层**（`concepts`）：`paint`、`chlorine`、`chemical` 都归到 `chemical`（化学）。检索按概念合并——搜「化学」和搜 `paint` 命中同一批分子。
- **单词层**（`term_zh`）：`paint` → 油漆味、`chlorine` → 氯味、`pungency` → 刺激感。

两层分开是因为**概念名不是翻译**：把 `paint` 显示成「化学」等于告诉读者 paint = 化学，而它真正的意思是油漆味。页面上因此显示「油漆味 paint」——中文是这个词本身的译法，英文原词留着，概念名只在悬停提示里（`paint（归在「化学」）`）。

约 140 条 `term_zh` 覆盖了行业页与分子页实际出现的词；没收录的词就只显示英文，不拿概念名凑数。测试锁住两件事：`term_zh("paint") == "油漆味"`（不是概念名）；**每条翻译的键都必须是某个概念的别名**——否则这个翻译永远到不了页面（`test_every_translated_term_is_a_word_some_concept_knows`）。

### 已知缺口：中文描述词还没有真实数据

种子词表里 601 条别名中有一半是中文，但真实索引的 1238 条分子–描述词关联**全部是英文**：Flavornet 只给英文，OlfactionBase 不提供描述词。也就是说中文能检索（靠概念映射），但分子详情页上还没有中文词可显示。补上这一条需要引入一个中文描述词来源。

### 已知缺口：中文描述词还没有真实数据

种子词表里 601 条别名中有一半是中文，但真实索引的 1238 条分子–描述词关联**全部是英文**：Flavornet 只给英文，OlfactionBase 不提供描述词。也就是说中文能检索（靠概念映射），但分子详情页上还没有中文词可显示。补上这一条需要引入一个中文描述词来源。

## 受体数据（分子—受体轴）

来源是 **OlfactionBase** 的 OR–Odorant Pairs 表：它的"气味物质"列就是 **CAS 号**，与本项目的索引键天然对齐，不需要任何模糊匹配。

```powershell
.\.venv\Scripts\python.exe -m olfactory_map fetch olfactionbase          # 35 页，约 860 对
.\.venv\Scripts\python.exe -m olfactory_map ingest olfactionbase data/raw/olfactionbase_pairs.csv --pairs
```

- 只存事实：`CAS + 受体 + 物种 + UniProt + GenBank + 证据引用`（`olfactionbase:化学ID:受体ID`），不复制站点的描述性文字。
- **不给 EC50**：该表只说明"这个受体对这个分子有响应"，没有剂量数据，所以 `ec50_um` 保持 `NULL`，API 里如实返回 `null`，不用别的字段凑数。
- 受体条目少而准：`symbol` 来自上游（如 `OR1G1`、`MOR261-1`），`family` 取字母前缀（`OR`/`MOR`），`species` 用上游的物种名。
- 表里出现但索引里没有的分子会**按 CAS 建桩**，随后 `enrich` 会用 PubChem 补齐属性；桩同样参与 `merge`（本次就因此在合并后少了 3 条重复登记）。

实测：862 对 → 154 个受体、862 条证据，全部对齐；OR1G1 的配体包括苯甲醇、苯甲醛、2-乙基己醇、十三醛、丁酸乙酯。

### 受体气味谱：受体自己没有味道，配体有

受体不产生气味，能说的只有一件事：**让它响应的那些分子闻起来像什么**。`/spectrum` 把每个受体的配体
按气味概念统计，再和整个索引的背景比例相除，得到**富集倍数**——不这么做的话每个受体都会显得「果香」，
因为果香本来就是全库最常见的词。

```powershell
GET /api/v1/receptor-spectra?receptor=OR52D1
# symbol=OR52D1 ligands=43 described=39
# 发酵 cheesy 7/39 ×18.9 · 动物 animal 5 ×9.0 · 奶香 creamy 5 ×8.3 · 酸 sour 7 ×8.0
```

两条规矩，写进页面也写进代码：

- **只算至少 2 个配体共有的概念**（`MINIMUM_READING`）：单个配体带来的一票，按富集倍数排会在每个
  受体上占第一（50 个配体里出现 1 个太容易跑赢背景），那是巧合不是谱
- **少于 3 个有气味词的配体就不给谱**（`MINIMUM_LIGANDS`）：66 个受体有人看，其余 88 个只留配体表

页面本身也把限制写在开头：配体是某些实验室**选择去测**的那批分子，不是受体的完整感受范围；气味属于
配体、来自上游描述词，不是对受体「检测什么」的测量。分子页与受体页互相跳转，每个概念链接到
`?concept=` 检索。

## 开发

```powershell
.\.venv\Scripts\pytest.exe                    # 测试（默认 SQLite；与 CI 相同的入口）
.\.venv\Scripts\python.exe -m ruff check .    # 静态检查
.\.venv\Scripts\python.exe -m ruff format .   # 格式化
.\.venv\Scripts\python.exe -m mypy            # 类型检查
```

> 用 `pytest` 入口而不是 `python -m pytest`：后者会把当前目录塞进 `sys.path`，
> 于是 `from tests.conftest import ...` 这类跨模块引用在本地能过、在 CI 上直接
> `ModuleNotFoundError`。测试之间共享的东西请用 `conftest.py` 里的 fixture。

### 持续集成

`.github/workflows/ci.yml` 三个任务：

| 任务 | 内容 |
| --- | --- |
| `quality` | ruff / ruff format / mypy + 构建 wheel 并校验运行时数据（模板、样式、词表、裁定表、迁移脚本）确实被打进包里 |
| `test-sqlite` | Python 3.11 / 3.12 / 3.13 三档跑全套测试 |
| `test-postgres` | 起 `postgres:16` service，验证 `db upgrade` → `seed` → `alembic check`（模型与迁移不漂移）→ `stats`/`audit` → 导出导入幂等 → 全套测试跑在真实 PG 上 |

`alembic check` 是关键一环：改了模型却忘了写迁移时它会直接失败，否则线上库会悄悄缺列。

目录结构：

```text
src/olfactory_map/
  api/            FastAPI 应用、JSON 路由、响应模型
  web/            服务端渲染的检索界面（Jinja2 模板 + 一份 CSS，无构建步骤）
  ingest/         上游适配器、Flavornet/OlfactionBase 抓取、PubChem 补全、同名裁定 + CAS 对齐导入管线
  services/       CAS 校验、描述词规范化、词表、曲线拟合、检索、统计、审计
  models.py       SQLAlchemy 模型（全部表定义）
  db.py           引擎/会话
  cli.py          命令行入口
  data/           中英描述词表种子 + 同名歧义裁定表
tests/            单元测试与 fixture 导出样例
```

## 路线图

- [x] Flavornet 抽样链路（30 条）打通：抓取 → 导入 → PubChem 补全 → 审计
- [x] Flavornet 全量 738 条导入：未对齐 0，属性完整度 98%
- [x] 同名歧义裁定表：27 组异构体已裁定（`butanol`、顺反异构、位置异构）
- [x] 重复 CAS 合并：13 组按 InChIKey 合并，别名 CAS 可查
- [x] 词表补全：108 个缺口全部归并（新增 17 个概念），未归类描述词降到 0
- [x] 概念检索（`?concept=`）：`花香` 与 `floral` 命中同一批分子
- [x] 受体活性数据源适配：OlfactionBase OR–气味物质对（862 对 / 154 受体）
- [x] 受体气味谱：`/spectrum` 把每个受体的配体按气味概念统计，并与全库背景相比给出富集倍数；只算 ≥2 个配体共有的概念，<3 个有气味配体的受体不给谱（66 个受体有谱）
- [ ] 受体剂量数据（EC50）：OlfactionBase 只给结合证据，需另找带剂量表的来源
- [ ] 受体激活谱（第 2 层完整化）：OR 组合编码数据（如 DoOR）可补，但需先确认许可与数据形态
- [ ] 感知层（第 3 层）：要求带 panel 元数据的群体统计（检测阈值／愉悦度／ASTM DS-61 词表命中率），目前无公开数据源
- [x] 前端检索界面：服务端渲染（Jinja2），按概念/受体/CAS 检索，详情展示三条轴
- [x] Alembic 迁移：初始基线 + 启动时自动 `ensure_schema`（空库建表 / 旧库认领 / 已管理库升级）
- [x] JSON 导出/导入：全量搬库与备份（含未对齐记录），可重复执行
- [x] Postgres 兼容：方言编译测试 + 全套测试可跑在真实 PG 上
- [x] 真实 Postgres 16.16 实测：迁移 / 全量导入 / 审计 / 界面 / 全套 171 项测试在两个后端均通过
- [x] CI：GitHub Actions 加入 postgres service，双后端测试 + 迁移漂移检查 + wheel 数据校验
- [x] 检索增强：`q` 覆盖 CAS／名称／InChIKey／分子式／SMILES／描述词，并按相关度排序
- [x] IUPAC 名：PubChem 补全 846 条（与分子式同覆盖率），系统名可直接检索
- [x] 身份来源收紧：`enrich` 只接受 PubChem 精确同义词匹配（去掉模糊名与 xref 兜底），并加 `unmerge` 撤销错误合并；实测修掉 1 组误合并（`29354-98-1` / `36653-82-4`）
- [x] 词表相似度：整类检索（`?category=`）+ `vocab-suggest` 提议缺口与近似重复（只提议，不自动合并）
- [x] 中文名建议表：`zh-names` 生成 860 行待校稿，471 条有建议（162 通用名 / 309 规则推导），见 [docs/zh-names.md](docs/zh-names.md)
- [x] 中文名落地：`zh-names-import` 写入 `molecule_names`（不覆盖上游英文名，中文可检索，详情页并排显示）
- [x] 一名多称：同一 CAS 可存多个中文名，同语言仅一个是 `preferred`（页面/API 用它，其余作别名照样能搜到）
- [x] 结构式：按库内 SMILES 用 RDKit 本地绘制（846/860），详情页内嵌、API 出 SVG；不搬用 ChemicalBook／维基的图片，避免再发布他人作品
- [x] 中文别名：以 ChemicalBook／盖德／化源网的中文别名为线索逐条核对后写入 `alias_zh`（已入 35 条）
- [ ] 实物照片：暂不做，详情页只给维基共享资源的外链（嵌入需随图附作者与许可）
- [x] 中文名校对与导入：860 行全部过目，504 条中文名已写入 `molecule_names`（含 35 条别名），`未核` 归零；校对结果记在 `docs/zh-names-reviewed.csv`，重新生成不会丢
- [x] 英文名补齐：上游只记 CAS 的 139 个分子，用 `enrich --names` 从 PubChem 取回名字写进 `molecule_names`（`source=pubchem`），页面与检索从此按英文名行走
- [x] 中文名补齐：最后 51 个分子也落了名（860/860）。这批化合物（少见倍半萜、氢过氧化物）在 ChemicalBook／化源网／ChemBK／维基都没有中文名——它们的「中文名」框里装的是英文，百度百科的同名词条指向别的化合物——所以名字由本项目的规则与 `_DERIVED_NAMES` 按结构推导，表里标「规则推导」并在 `note` 写明「无源站可核」；其中 4955-29-7 上游称 pinocarveol、结构实为乙酸酯，按结构取名并在注里说明
- [x] 实验构象：`pdb-structures` 从 PDB 取回 95 个分子的 X 射线配体坐标，页面单独一张 3D 图并链到 PDB 条目（说明清楚「结合在蛋白里的构象 ≠ 纯物质晶体结构」）
- [x] 气味相投、结构不像：`/contrasts` 给 57 个概念各挑一对「共享描述词、结构最不像」的分子，并排画出结构（`services/contrast.py`）
- [x] 元素缺口（卤素／硒／磷）：上游香料库本来就没有这些元素，改用两层补法——手工补录 26 个代表性分子（`curated`），再用 `fetch pubchem-odor` 系统抓取 PubChem `Odor` 注释（HSDB，公有领域）做成候选池，`--only I,Se` 选出 10 条入库；含碘分子从 0 到 7、含硒到 5
- [x] 全量导入 PubChem `Odor` 候选池：1,324 条（含 7 条无 CAS 的，用 `cid<CID>` 临时标识入库并在页面上标「CAS 待补」），分子数 894 → 1981
- [x] 行业轴：`data/industries.csv` + `/industries`，12 个行业、49 个工艺环节、111 条「分子 × 行业」关联；行业页按环节展开，分子页反向显示所属行业
- [x] 复合气味层：`data/recipes.csv` + `/recipes`，10 个气味（旧书味、雨后土味、爆米花、割草、海边空气、新轮胎、皮革、泳池氯味…）共 43 行成分，按 `主调`/`和声`/`底色` 排；只回答「由什么组成」，不给比例
- [x] 中文名补齐：1,989 个分子全部有中文名（含 10 个规则推导的农药与商品名，以及后补的异喹啉、2,3,5,6-四甲基吡嗪）
- [ ] 中文描述词来源：种子词表有中文别名，但真实索引目前全部是英文描述词
- [x] 描述词的第二来源：`fema-profiles` 抓 PubChem 的「FEMA Flavor Profile」段（整份索引两页 JSON），只给已入库的分子加词；有描述词的分子 1,608 → 1,689
- [ ] 传感器真实数据导入（模型与幂律拟合已就绪，等待 e-nose 记录）
- [ ] Docker Compose（Postgres + 服务）与发布流水线
