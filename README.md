# 嗅图 · Olfactory Map

跨库气味索引与规范化层。**不重复收录分子**，而是通过 CAS 号对齐 TGSC、Flavornet、OlfactionBase 等上游数据库，补上中文描述词表和嗅觉传感器响应曲线，形成「分子—受体—传感器—中英描述」的四元可查索引。

```text
TGSC ─┐
Flavornet ─┼─ CAS 对齐 ─→ 分子 (molecules)
OlfactionBase ─┘                │
                                ├─ 中英描述词表 (descriptors / concepts)
                                ├─ 受体活性 (receptor_activities)
                                └─ 传感器响应点 + 幂律拟合曲线
```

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

# 用 PubChem 按 CAS 补齐分子式 / SMILES / InChIKey（带限速与本地缓存）
.\.venv\Scripts\python.exe -m olfactory_map enrich --limit 50

# 覆盖率、对齐情况、词表缺口
.\.venv\Scripts\python.exe -m olfactory_map stats
.\.venv\Scripts\python.exe -m olfactory_map audit

# 启动 API（OpenAPI 文档在 /docs）
.\.venv\Scripts\python.exe -m olfactory_map serve --port 8000
```

也可以直接用控制台脚本 `olfactory-map <command>`（安装后进入 PATH）。

数据库默认是本目录下的 `olfactory_map.db`，可用环境变量切换：

```powershell
$env:OLFACTORY_MAP_DATABASE_URL = "postgresql+psycopg://user:pass@localhost/olfactory_map"
```

生产部署请额外安装驱动：`pip install -e ".[postgres]"`。

## 命令行

| 命令 | 作用 |
| --- | --- |
| `init-db` | 建缺失的表，并载入中英描述词表（幂等） |
| `seed` | 重新载入描述词表（词表 JSON 更新后使用） |
| `ingest <source> <file> [--sensor] [--force] [--no-resolve]` | 导入上游导出文件；`--no-resolve` 关闭同名裁定 |
| `fetch flavornet [--limit N] [--delay S] [--out PATH]` | 抓取 Flavornet 索引页与详情页，落成本地 TSV |
| `enrich [--limit N] [--cas ...] [--cache-dir PATH]` | 用 PubChem 按 CAS 补齐分子式 / SMILES / InChIKey |
| `audit [--limit N]` | 未对齐记录、同名不同 CAS、未归类描述词、属性完整度 |
| `conflicts [--limit N] [--write PATH]` | 列出同名歧义，并可导出待人工填写的裁定表 |
| `fit` | 对全部 `(传感器, 分子)` 组合重拟合响应曲线 |
| `stats` | 打印分子数、对齐率、描述词与曲线统计 |
| `serve [--host] [--port] [--reload]` | 启动 HTTP API |

可用适配器：`flavornet`、`tgsc`、`olfactionbase`、`zh_supplement`、`sensor_csv`。

### 真实数据抽样（2026-11-29）

Flavornet 前 30 条跑通的链路与结果：

```text
fetch flavornet --limit 30   → rows=30 detail_pages=30 failed=0
ingest flavornet ...         → seen=30 matched=30 unmatched=0, 61 条描述词
enrich --limit 40            → enriched=30 not_found=0 failed=0
audit                        → 属性完整度 100%，未对齐 0，未归类描述词 0（补词表后）
```

过程中发现并修掉的两个真实问题：PubChem 的 `RegistryID` 交叉引用并不覆盖全部 CAS 号（约六分之一要回退到 `compound/name/<CAS>` 同义词查询）；Flavornet 的详情页 `title2` 是别名列表而非 IUPAC 名，故该字段命名为 `synonyms`。审计发现的 `butanol` 歧义（71-36-3 正丁醇 / 78-92-2 仲丁醇）已通过同名裁定表消除，复跑 `conflicts` 为 0。

## API 一览

所有业务接口挂在 `/api/v1` 下。

| 端点 | 说明 |
| --- | --- |
| `GET /molecules?q=&descriptor=&lang=&source=` | 按 CAS／名称／描述词／来源检索，返回分页摘要 |
| `GET /molecules/{cas}` | 四元详情：描述词（含来源归属）、上游引用、受体活性、传感器曲线 |
| `GET /descriptors?lang=&q=` | 描述词表查询（`zh` / `en`） |
| `GET /descriptors/concepts` | 中英概念分组（如 `floral` = 花香／floral） |
| `GET /name-resolutions` | 同名歧义裁定表（`raw_name` → CAS + 统一首选名） |
| `GET /sensors` | 仪器/通道列表及点数、曲线数 |
| `GET /sensor-curves?cas=&device=` | 已拟合的响应曲线 |
| `GET /sources` / `GET /sources/available` | 已入库来源 / 可导入适配器（含许可说明） |
| `GET /stats` / `GET /stats/alignment` | 索引覆盖与按来源的 CAS 对齐情况 |
| `GET /health` | 存活探针 |

示例：

```text
GET /api/v1/molecules?descriptor=花香&lang=zh          # 中文描述词检索
GET /api/v1/molecules?q=121-33-5                      # CAS 精确检索
GET /api/v1/molecules?source=flavornet                # 仅看某来源覆盖的分子
```

## 数据模型

| 表 | 作用 |
| --- | --- |
| `molecules` | CAS 唯一主键的分子；名称、分子式、SMILES、InChIKey 等可从上游补齐 |
| `sources` / `source_records` | 上游来源与其原始行；`(source_id, external_id)` 唯一，`molecule_id` 为空即未对齐 |
| `descriptor_concepts` / `descriptors` / `molecule_descriptors` | 语言无关概念 → 具体语言词条 → 分子关联（含来源与排序） |
| `name_resolutions` | 人工裁定的同名歧义表：`(raw_name, source)` → CAS + 统一首选名 |
| `receptors` / `receptor_activities` | 嗅觉受体与 EC50／效能测量 |
| `sensors` / `sensor_response_points` / `sensor_response_curves` | 仪器通道、浓度–响应点、幂律拟合结果 `response = a * concentration_ppm ** b` |

对齐规则（严格按顺序，绝不跨步合并）：

1. **CAS 校验通过** → 按 CAS 命中或新建分子（`match_method=cas`）；
2. **人工裁定表命中且该名称在此来源下唯一** → 用表里的 CAS（`match_method=resolution`）；
3. **同名精确匹配** → 回退到已有分子（`match_method=name`）；
4. **都不中** → 保留记录、计入 `unmatched`，绝不猜测。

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

**第三方上游数据**

- TGSC、Flavornet、OlfactionBase 等上游库的内容版权归各站点所有，其使用条款（Terms of Use）对导入、缓存、再分发有约束。
- 本项目不附带任何上游原始数据。`.gitignore` 排除了 `data/raw/`（上游导出）与 `data/cache/`（API 响应缓存），请把上游导出文件放在该目录且不要提交。
- 各适配器的来源与许可说明记录在代码的 `url` / `license_note` 字段中，也可通过 `GET /api/v1/sources/available` 查询；导入前请自行确认站点现行条款。
- 对外发布基于上游的数据集前，请评估是否构成“实质性提取”：少量事实性字段（CAS、名称、数个描述词）用于索引通常风险较低；整库导出、公开镜像或商业再分发需取得授权。为便于追溯，每条上游行都保留在 `source_records` 中（含来源、外部 ID、对齐方式）。

**仓库内自建数据**

- `src/olfactory_map/data/vocab_zh_en.json`（58 个气味概念、362 条中英别名）由本项目编写，随仓库以 Apache-2.0 发布。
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
- 同一名称在不同来源指向同一 CAS 无需入表 —— 索引本来就以 CAS 为键，自动合并。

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

## 开发

```powershell
.\.venv\Scripts\python.exe -m pytest          # 测试
.\.venv\Scripts\python.exe -m ruff check .    # 静态检查
.\.venv\Scripts\python.exe -m ruff format .   # 格式化
.\.venv\Scripts\python.exe -m mypy            # 类型检查
```

目录结构：

```text
src/olfactory_map/
  api/            FastAPI 应用、路由、响应模型
  ingest/         上游适配器、Flavornet 抓取、PubChem 补全、同名裁定 + CAS 对齐导入管线
  services/       CAS 校验、描述词规范化、词表、曲线拟合、检索、统计、审计
  models.py       SQLAlchemy 模型（全部表定义）
  db.py           引擎/会话
  cli.py          命令行入口
  data/           中英描述词表种子 + 同名歧义裁定表
tests/            单元测试与 fixture 导出样例
```

## 路线图

- [x] Flavornet 抽样链路（30 条）打通：抓取 → 导入 → PubChem 补全 → 审计
- [x] 同名歧义裁定表（`butanol` → 1-/2-butanol），冲突 1 → 0
- [ ] Flavornet 全量 738 条 + TGSC 精选集导入，并做一次人工抽查
- [ ] 受体活性数据源适配（如 OlfactionBase 的 OR 响应数据）
- [ ] 描述词相似度 / 同义合并（当前只在种子词表内做别名归一）
- [ ] 引入 Alembic 迁移，替代 `create_all`
- [ ] 前端检索界面（按描述词反查分子、按分子看曲线）
