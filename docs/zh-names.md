# 中文名建议表（待校对）

索引里 859 个分子**全部只有英文名**（Flavornet 只给英文，OlfactionBase 连描述词都不给）。中文能检索，是因为中文词映射到了英文概念；但分子本身没有中文名可显示。

这份表是给校对用的草稿：**我没有把任何一个名字写进数据库。**

## 怎么用

1. 用 Excel 打开 [zh-names.csv](./zh-names.csv)（UTF-8 BOM，中文不会乱码）；
2. 只改 `suggested_zh` 一列：认可就保留，觉得不对就改成你认为对的名字，认不出来的留空；
3. `cas` 列别动（那是回填时的唯一键）；
4. 改完发回给我，我生成 `zh_names.csv` 数据文件并接入。

## 现在的覆盖情况

| 档位 | 数量 | 含义 |
| --- | --- | --- |
| `high`（人工拟定） | 147 | 香料香精行业的通用名，如 香兰素、柠檬烯、芳樟醇 |
| `medium`（规则推导，英文名可信） | 86 | 从英文商品名按规则读出，如 `(E)-2-decenal` → 反式-2-癸烯醛 |
| `low`（规则推导，英文名本身是系统名） | 217 | 从 IUPAC 名逐段翻译，如 `2,5-dimethylpyrazine` → 2,5-二甲基吡嗪 |
| 无建议 | 409 | 结构超出规则覆盖范围，**宁可留空也不猜** |

合计 450/859 有建议。分档是按**依据的可信度**排的，不是按重要性：`low` 只是说明“这个名字是机器拼出来的”，拼出来的内容仍可能是对的，需要你重点看。

## 三条生成规则

1. **先查通用名表**。有行业通用名的，一律用通用名（`vanillin` → 香兰素，不写 4-羟基-3-甲氧基苯甲醛）。
2. **再读规则**。直链醇／醛／酮／酸／酯按中文习惯写定位号在前（`hex-2-enal` → 2-己烯醛，`hex-3-en-1-ol` → 3-己烯-1-醇）；酯要重排（`butyl acetate` → 乙酸丁酯，`Z)-3-hexenyl butanoate` → 丁酸顺式-3-己烯酯）。
3. **最后按片段拼**，且**要么整句翻完，要么放弃**：只要还剩拉丁字母，就返回空。半个译名比没有更糟。

## 校对时请重点看这几类

- **位置异构体**：`2-hexenol` / `3-hexenol`、`2,5-dimethylpyrazine` / `2,6-dimethylpyrazine` 这类只差一个数字的，别串行；
- **立体标记**：`(E)` → 反式、`(Z)` → 顺式、`(R)/(S)` 保留原样，机器在 `(+)/(−)` 上只做保留不翻译；
- **同音异义**：`humus`（腐殖土）与 `hummus`（鹰嘴豆泥）是 `vocab-suggest --duplicates` 报出来的真实案例，分子名里同样要防；
- **俗名与系统名的取舍**：例如 `α-ionone` 通用名是 α-紫罗兰酮，系统名是 4-(2,6,6-三甲基-2-环己烯-1-基)-3-丁烯-2-酮。本表一律给通用名；如果你希望两者都存，告诉我，我加一列。

## 校对通过后怎么落地

计划（尚未实现）：

- 新增数据文件 `src/olfactory_map/data/zh_names.csv`（`cas,zh_name,note`），与 `name_resolutions.csv` 同级别、同样随仓库版本管理；
- 新增表 `molecule_names(molecule_id, lang, text, source, is_preferred)`，`zh_names.csv` 导入时写入；
- 页面显示「中文名（中文）＋英文名」，**不覆盖 `preferred_name`**——上游英文名保留可追溯，避免把我们的译名伪装成上游事实；
- `export`/`import` 带上这张表，双后端校验照旧。

## 重新生成

英文名或结构数据更新后重新跑一遍即可（不会改动任何已校对内容，因为校对结果在另一个文件里）：

```powershell
.\.venv\Scripts\python.exe -m olfactory_map.cli zh-names
```

实现见 [services/zh_names.py](../src/olfactory_map/services/zh_names.py)，行为由 [tests/test_zh_names.py](../tests/test_zh_names.py) 固定。
