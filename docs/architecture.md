# 嗅图的四层模型与分层落位

本文说明嗅图在「津觉四层模型」里的位置：每一层能存什么、字段怎么落、许可是谁的、入库时守什么规则。

> 这套分层是项目在讨论中整理出的内部架构术语，不是学界通行框架；引用时请注明来自本项目。

## 一、四层与可复现性

| 层 | 内容 | 客观性 | 本项目 |
| --- | --- | --- | --- |
| 1 分子层 | CAS 号、分子式、SMILES、InChIKey、浓度、GC-MS 谱 | 全局唯一、可复现 | **主干**，已建 |
| 2 受体层 | 嗅觉受体（OR）激活谱、味觉受体（TAS1R/TAS2R）响应 | 群体层面稳定 | **部分已建**：结合证据在库；激活谱未接入 |
| 3 感知层 | 描述词、愉悦度、强度、阈值 | 群体均值有意义，个体发散 | **只留入口**：现有描述词是上游标注，不是 panel 统计 |
| 4 个人层 | 记忆关联、偏好漂移、训练史 | 每人一份 | **不进本仓库** |

判断一段数据能不能进公共库，只问一句：**换一个实验室重做一遍，能不能得到同一个数？** 能有把握回答「能」的进 1–2 层，只能回答「群体平均能」的进 3 层并带来源，答不出的留在 4 层。

## 二、第 1 层：分子层

已落表：

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `molecules` | `cas`（唯一）、`preferred_name`、`iupac_name`、`formula`、`molecular_weight`、`smiles`、`inchi_key` | CAS 为主键，其余字段由 PubChem 按 CAS 补齐 |
| `molecule_cas_aliases` | `cas`、`molecule_id` | 同一物质的其他 CAS（合并后的重复登记） |
| `sources` / `source_records` | `slug`、`license`／`external_id`、`raw_name`、`raw_cas`、`match_method` | 每个上游行一行；`molecule_id` 为空即未对齐 |
| `name_resolutions` | `raw_name`、`source`、`cas`、`preferred_name` | 人工裁定表，处理「同名不同物」 |

入库规则：

- **CAS 必须过校验位**（`services/cas.py`），不过的不进库；
- 对齐顺序固定：CAS 精确 → 人工裁定表 → 同名精确匹配 → 未对齐留档，**不跨步猜测**；
- 同一物质多个 CAS 时**只按 InChIKey 合并**，InChIKey 不一致直接报错；没有 InChIKey 的永不合并；
- 上游缺字段就是 `NULL`，不用推算值填空。

## 三、第 2 层：受体层

已落表：

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `receptors` | `symbol`、`family`、`species`、`uniprot` | 受体本体，符号与物种来自上游 |
| `receptor_activities` | `molecule_id`、`receptor_id`、`assay`、`ec50_um`、`evidence` | 一条结合证据一行 |

入库规则：

- **只存上游写了的事实**。OlfactionBase 的 OR–气味物质对只说明「有响应」，没有剂量，所以 `ec50_um` 保持 `NULL`，界面显示 `—`，不用别的字段凑数；
- 证据引用（`olfactionbase:化学ID:受体ID`）必须可回溯到原表；
- 想补激活谱（DoOR 等）需要先确认许可与数据形态，属未完成项。

## 四、第 3 层：感知层（规划，未建表）

现有 `descriptors` / `descriptor_concepts` **不是**感知层数据：它们存的是上游库给的描述词文本（Flavornet 的 perception 字段等），没有人数、没有浓度、没有统计量。因此：

- 界面上说「某分子被描述为 vanilla」，意思是「某个上游库这么标注过」，**不是**「panel 测得愉悦度 X」。

若要正式建感知层，字段草案如下（**未建表**，等数据源）：

| 字段 | 类型 | 要求 |
| --- | --- | --- |
| `panel_size` | int | 必填，≥ 1 |
| `panel_source` | text | 必填，哪家 panel / 哪篇文献 |
| `method` | text | 必填，如 ASTM E679、动态稀释法 |
| `intensity_butanol_equiv` | float | 正丁醇当量强度 |
| `valence_mean` / `valence_std` | float | 愉悦度均值与离散度 |
| `descriptor_histogram` | JSON | ASTM DS-61 等词表的命中率分布 |
| `detection_threshold_ppb` | float | 检测阈 |
| `recognition_threshold_ppb` | float | 识别阈 |

入库校验（三条硬规则）：

1. **没有 panel 元数据（人数／来源／方法）的感知值一律不入库**——宁可缺，不可假；
2. 只收**群体统计**，不收个体判断；
3. 与分子层的连接只用 CAS，不引入新的匹配方式。

## 五、第 4 层：个人层

- 本仓库**不存**任何个人感知数据：记忆关联、条件性厌恶（CTA）、训练史、偏好漂移都不在这里。
- 任何「外婆院子里的茉莉」式的个人联想，都不能写进 `preferred_name` 或 `descriptors`。这与 `name_resolutions.csv` 防的是同一类错误：把主观解析伪装成客观事实，只是更隐蔽。
- 如果将来需要个人层，它应当留在客户端／本地，公共库最多持有匿名化的聚合结果。

## 六、四个查询轴与四层的对应

| 查询轴 | 表 | 在哪层 |
| --- | --- | --- |
| 分子 | `molecules`、`molecule_cas_aliases`、`source_records` | 1 |
| 受体 | `receptors`、`receptor_activities` | 2 |
| 传感器 | `sensors`、`sensor_response_points`、`sensor_response_curves` | 1 的仪器化测量（电子鼻测的是分子–响应曲线，不是人的感受） |
| 中英描述词 | `descriptors`、`descriptor_concepts`、`molecule_descriptors` | 3 的**入口**，内容是上游标注 |

传感器轴容易被误当成感知层：它测的是「浓度 → 电信号」，可复现，属于第 1 层；它的价值在于给分子层提供一个廉价、可重复的读数，而不是替代人的主观感受。

## 七、许可归属

| 内容 | 归属 | 说明 |
| --- | --- | --- |
| 代码 | Apache-2.0 | 本仓库 |
| 词表（`vocab_zh_en.json`、`name_resolutions.csv`） | 本项目编写 | 随仓库以 Apache-2.0 发布 |
| CAS 号 | 事实标识符 | CAS Registry Number 是 ACS 的注册商标，见 `NOTICE` |
| 上游描述词文本 | 各上游库 | 只存对齐所需的最小字段，逐源说明见 `GET /api/v1/sources/available` |
| PubChem 属性 | 见 PubChem 使用条款 | 通过 PUG REST 按 CAS 查询，带限速与本地缓存 |
| 结构式图 | **本项目生成** | 由库内 SMILES 用 RDKit（BSD-3）本地渲染，不经手任何第三方图片；不搬 ChemicalBook／维基的结构图 |
| 中文别名 | 事实性名称 | 只收能由两个独立来源对上或按构词法可推的名称；不整表照搬，来源记在 `provenance` 列 |
| 实物照片 | 未收录 | 照片是明确的摄影作品，嵌入须随图附作者与许可；目前只在页面给外链 |

本项目不整库复制上游内容；`export` 导出的 JSON 是派生数据库，不是上游数据的再发布。

**为什么图要自己画**：ChemicalBook 的结构图与维基的晶体照片都是各自的图形／摄影作品，站点条款也不允许转载。结构本身是事实（SMILES 已在库），渲染一次即得，全库样式还能统一——于是版权问题在源头消失，而不是靠「合理使用」去辩解。若将来要收实物照片，只能收共享资源上 CC0／CC BY／CC BY-SA 的图，并在 `images` 表里存作者、许可与来源链接。
