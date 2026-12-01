# Space-Feature-Extractor｜共享办公空间特征提取与聚类分析

本工具用于硕士论文《共享办公型室内空间陈设的脑认知与智能交互研究》。输入整理好的单元平面PNG、人视图和可用的分层DXF，输出空间特征、聚类结果及候选原型参数。

**阅读入口**：人工了解工具读本页；让Agent执行任务读[SKILL.md](SKILL.md)；从零安装、换电脑或排错读[DEPLOYMENT.md](DEPLOYMENT.md)。

**最近更新**：[2026-12-01更新记录](CHANGELOG.md)将现有input素材、108个单元结果、跨城市总表及复核图片一并纳入Git同步；此前2026-11-30提交仅包含代码和规范。换电脑克隆或拉取已提交数据后，仍须另行准备环境、模型及本机连接配置。

**历史输出已归档（2026-11-27）**：此前全部output及13轮验证已移入[正式处理前输出归档](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/归档说明.md)，原文件内容不变。当时output仅留`.gitkeep`，正式输出现按城市组织；下文历史样例按链接查阅，历史路径文字不作为当前执行位置。归档位于本仓库之外，单独克隆Skill不会包含这些本机样例；新素材处理不依赖它们。

## 1. 功能与交付

```text
平面PNG＋人视图＋可用DXF
    ↓ 多模态原始观察＋独立DXF复核 → OpenCV＋Mask2Former
单元44项＋来源记录＋过程数据＋过程图片
    ↓ 选择字段、聚类与评价
成员归属＋统计簇心＋评价图
    ↓ shell候选参数整理
prototype_parameters.json＋成员统计＋资料引用＋待确认项
    ↓ Skill交付结束
研究者与Codex讨论确认建模方案，再另行开展Blender建模
```

- **单元特征**：根`features.json`恰好44字段、`features_provenance.json`；过程数据归入`process_data/`，图片归入`processed_images/`，中文CSV按需导出。未知值为null，旧57列结果未迁移。
- **聚类分析**：新版显式读取同批数据集；修复国航01的数值接点和墙带解析后，已实测6个单元全部通过严格策略的shell聚类。缺失所选字段时默认报错，可明确排除并留记录。历史四模式仍保留，furnishing／function尚未实案验收，style含新版已移除字段时拒绝运行。
- **候选参数**：校验shell结果和成员特征，整理矩形推导建议、统计与资料引用；不自动确定门窗位置、材质或实验控制参数。

官网实景识别、初步转绘和Rhino人工划区在输入整理前完成，不属于本工具的自动编排范围。

历史单元结果可查阅[v03单元验证](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/verification.json)：根2份JSON、过程5份JSON、5张PNG，44键43项有值，与历史v02全部字段零差异；新运行本地Mask2Former与图像分析，LLM观察复用。准备数据、受保护原文件、汇总读取及防覆盖检查通过；未运行真实聚类或Blender。上列6单元及下游成果来自[历史v02验证](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_dxf_boundary_fix_v02/验证说明.md)，不能混为本轮执行。

## 2. 目录与文件用途

```text
space-feature-extractor/
├── README.md             唯一的人工总览、脚本分类与资料导航
├── SKILL.md              Agent执行步骤
├── DEPLOYMENT.md         完整部署、迁移与排错
├── requirements.txt      唯一的Python安装清单，文件内按用途分类
├── scripts/              主流程、复核绘图与项目环境脚本
├── references/           现行字段、模板、格式和接口规范
├── config/               配置模板与本机配置
├── tests/                现行流程与保留兼容接口的回归检查
├── input/                人工整理的案例资料
└── output/               按城市保存单元特征及整合数据，后续按需聚类与导出
```

本Skill内仅保留一份README。Python安装清单不变，不要求每次全量安装。12个主流程脚本、配置、Prompt模板及input／output根目录位置不变；旧工具与旧台账已归档，测试只移除对应退役实现的用例。

毕业论文项目内的Python环境位于项目根`.venv/`，模型及缓存位于项目根`models/`；它们不放在本Skill目录，不上传Git。独立使用本仓库时，按部署说明准备自己的环境。

输入单元使用`plan.png`、`unit.dxf`和`photo_编号.jpg/png`，当前按城市／项目／单元组织，北京项目编号统一为BJ01至BJ18；仍兼容原项目／单元两层布局。项目整体素材、AI源文件及来源记录已于2026-11-30迁入项目级[案例原始与编辑资料](../../素材库/案例原始与编辑资料/README.md)，上海待拆分整体素材也存于该处。该素材目录不随独立Skill仓库同步。正式结果直接按城市保存，去掉日期批次和`units/`外层；历史结果在归档中只读保留，详见[目录规范](references/输出文件与格式规范.md#2-输入目录与命名)。

```text
output/{城市}/
├── {项目}/{单元}/
│   ├── features.json、features_provenance.json
│   ├── process_data/
│   │   ├── llm_understanding.json
│   │   ├── dxf_review.json、dxf_geometry.json
│   │   └── photo_summary.json、pixel_summary.json
│   └── processed_images/
│       ├── dxf_review.png
│       └── photo_NN_analysis.png、photo_NN_overlay.png
├── batch_inputs.json、batch_summary.json
├── dataset/features_all.json、features_all.csv
├── cluster/{mode}/
└── prototypes/index.json、shell-编号/prototype_parameters.json
```

| 输出 | 用途／下游读取者 |
| --- | --- |
| 单元44项及来源记录 | `aggregate_features.py`校验汇总；候选导出核对成员 |
| 每单元一份过程数据 | `run_features.py`及子模块计算、校验；研究者追溯 |
| 过程图片 | 研究者／Agent复核，不直接用于聚类 |
| `features_all.json`／CSV | JSON交`cluster_spaces.py --dataset`；CSV供人工统计 |
| 聚类成员、簇心、摘要与图表 | 研究者审阅，`export_prototypes.py`读取同轮shell结果 |
| 候选参数与索引 | 研究者与Codex确认阶段二方案，不自动建模 |

默认照片图片仅为每张有效照片的analysis及overlay。overlay保持分析图尺寸与比例，右下角叠加半透明中文图例：简短类别、色块、该张照片有效像素占比；保留非零未映射类别。semantic／groups／valid_mask仅`--debug-images`输出；单元`features.csv`、`features_cn.json`、`features_cn.csv`默认均不生成，仅`--export-cn-csv`增加中文CSV。完整文件格式见[输出规范](references/输出文件与格式规范.md)。

图例支持`CJK_FONT_PATH`环境变量指定本地中文字体，无需安装新Python依赖。找不到中文字体时记录`overlay_failed`，该轮标为`partial_execution`，不静默输出方块。

## 3. 快速开始

### 3.1 安装所需依赖

使用已激活并核对过的项目虚拟环境。完整安装入口只有一份：

```bash
python -m pip install -r requirements.txt
```

仍可按需安装一个或多个包，例如仅聚类：

```bash
python -m pip install numpy pandas scipy scikit-learn matplotlib jsonschema
```

清单中的分类注释用于阅读，`-r`不会只安装某个注释下的分类。pip会复用已满足约束的包；安装方式、设备适配和检查见[部署说明](DEPLOYMENT.md)。清单不是已验证的跨平台版本锁。

单元提取另需可用的多模态观察、完整Mask2Former及本机`M2F_MODEL_DIR`。候选导出不加载图像模型；历史路径仅使用Python标准库及Git，新版44项路径另用`jsonschema`校验汇总数据与原始结果。

### 3.2 理解图像与特征提取

让当前多模态模型实际读取同一单元的平面和全部人视图，按[共享模板](references/llm_prompt_template.md)生成观察草稿。以下以真实input目录说明用法，不表示已完成该案例；草稿须实际读图后产生，输出批次替换为本次新目录：

```bash
source scripts/project_env.sh
U=output/北京/BJ01-北京盈科中心/北京盈科中心-05
python scripts/llm_phase_a.py --case-dir "input/北京/BJ01-北京盈科中心/北京盈科中心-05" --name "北京-盈科中心-05" --dry-run
python scripts/llm_phase_a.py --case-dir "input/北京/BJ01-北京盈科中心/北京盈科中心-05" --name "北京-盈科中心-05" --import-json "../../.venv/cache/space-feature-extractor/observations.draft.json" --out "$U/process_data/llm_understanding.json"
```

`--dry-run`只准备提示词；`--import-json`校验身份、全部照片及规则后另存，不读模型配置、不调用第二个模型、不覆盖旧文件。已有连接可选择辅助生成，详见部署附录。**新版可另行提取DXF，但不能进入旧阶段B**；旧编排仍阻止A/all串接。

DXF按[几何复核约定](references/DXF几何提取与复核.md)先发现候选，再确认图层、净面域和家具对象；复核及几何保存到同一`process_data/`，不改写观察。历史模块验证见[2026-11-26记录](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/验证说明.md)。

```bash
python scripts/dxf_parser.py --dxf "input/北京/BJ01-北京盈科中心/北京盈科中心-05/unit.dxf" --dry-run
# 按review_template及同版PNG复核，保存为$U/process_data/dxf_review.json。
python scripts/dxf_parser.py --dxf "input/北京/BJ01-北京盈科中心/北京盈科中心-05/unit.dxf" \
  --review "$U/process_data/dxf_review.json" --out "$U/process_data/dxf_geometry.json"
```

照片按[汇总约定](references/照片汇总与净高派生.md)另存12项子集。正常高度取同区域中位数，无有效高度时3m兜底并继续合法派生；原观察不回写。完整提取无需手工串接子模块，运行新版入口：

```bash
python scripts/run_features.py --understanding "$U/process_data/llm_understanding.json" \
  --dxf-geometry "$U/process_data/dxf_geometry.json" --out "$U"
```

路径替换为实际文件。输出可为尚不存在的目录，或仅有`process_data/`准备文件的未处理单元；无需独立`preparation/`，同目录几何不重复复制。原参数仍兼容历史外部观察／几何，导入新单元后只依赖归档过程数据及input素材校验，历史源保持不变。已完成或失败结果不覆盖。可加`--dry-run`只读预检；模型、算法参数、输出结构和分版本验收见[44项完整提取与验收](references/44项完整提取与验收.md)。

失败记录位于`$U/process_data/run_failure.json`。历史v03[已完成单元](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/extraction/units/北京/1-北京盈科中心/北京盈科中心-05/)位于`output/_validation/2026-11-27_unit_output_v03/extraction/units/北京/1-北京盈科中心/北京盈科中心-05/`；复用历史观察，只在新文件修正`source_unit`、核对当前`input/北京/...`素材哈希，并重新计算几何和像素。旧观察、旧batch JSON及历史输出不改动。[本轮验证说明](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/验证说明.md)记录247项回归通过、40.090秒，基线222项；第一张overlay人工查看无中文图例覆盖／裁切。

已完成单元按需导出中文表，无需观察／几何参数，不重跑模型，也不覆盖已有CSV：

```bash
python scripts/run_features.py --out "$U" --export-cn-csv --dry-run
python scripts/run_features.py --out "$U" --export-cn-csv
```

`--dry-run`只预检；也可在首次完整提取命令上添加`--export-cn-csv`同步导表。

### 3.3 聚类与候选参数

先在各单元`process_data/`准备观察和DXF记录，再按[批量执行约定](references/44项完整提取与验收.md#6-批量提取与下游衔接)填写清单。批处理默认支持`output/{城市}/{项目}/{单元}/`准备树；历史批次使用`--layout legacy`，完成／失败结果不覆盖；聚类与候选输出须使用尚不存在的目录：

```bash
python scripts/batch_features.py --manifest output/北京/batch_inputs.json --out output/北京
python scripts/cluster_spaces.py --mode shell --dataset output/北京/dataset/features_all.json --out output/北京/cluster
python scripts/export_prototypes.py --shape rectangle --cluster-dir output/北京/cluster/shell --features-root output/北京 --validate-only
python scripts/export_prototypes.py --shape rectangle --cluster-dir output/北京/cluster/shell --features-root output/北京 --out output/北京/prototypes
```

批处理串行复用一次加载的本地分割模型，不代替前置实际读图和DXF复核。已有单元结果可用`aggregate_features.py`单独汇总。聚类默认拒绝缺失所选字段；确认排除策略后加`--missing exclude`，摘要保留名单和原因。`rectangle`记录矩形简化假设；交付候选后另行确认建模方案。省略`--dataset`的聚类命令仍是历史入口，不用于新版数据。

接续准备的单元仅允许`process_data/`中观察、复核、几何3份JSON；发现候选只看stdout，不放`discovery.json`，最终几何不另传`--preview`到本单元。批处理`--out`内仅放本清单的准备units树及同级清单；已提取单元直接汇总，草稿和日志不放入该输出根。实案的批处理根为`.../2026-11-27_unit_output_v03/extraction/`。

## 4. 脚本与调用

| 环节 | 脚本 | 输入与输出 |
| --- | --- | --- |
| 环境 | [project_env.sh](scripts/project_env.sh) | 激活项目环境，设置模型与缓存；仅当前终端生效，不安装依赖 |
| 多模态观察 | [llm_phase_a.py](scripts/llm_phase_a.py) | 准备提示词、导入观察或可选生成；校验后保存原始观察 |
| DXF | [dxf_parser.py](scripts/dxf_parser.py) → [dxf_geometry.py](scripts/dxf_geometry.py) | 发现／复核单位、图层、面域与对象，另存12项几何 |
| DXF复核绘图 | [dxf_review_plot.py](scripts/dxf_review_plot.py)；[refresh_dxf_reviews.py](scripts/refresh_dxf_reviews.py) | 按最终分类着色、标号；可仅更新已完成批次的复核图及来源哈希 |
| 照片汇总 | [photo_summary.py](scripts/photo_summary.py) | 逐图观察＋几何 → 12项子集及净高依据 |
| 像素分析 | [photo_pixels.py](scripts/photo_pixels.py) | OpenCV＋本地Mask2Former → 18项子集及逐图统计 |
| 单元提取 | [run_features.py](scripts/run_features.py) | 观察＋复核几何 → 最终44项、来源及图片 |
| 批处理 | [batch_features.py](scripts/batch_features.py) | 显式清单 → 串行提取，复用一次模型加载并汇总 |
| 汇总 | [aggregate_features.py](scripts/aggregate_features.py) | 合格同版单元 → `features_all.json`／CSV |
| 聚类 | [cluster_spaces.py](scripts/cluster_spaces.py) | `--dataset`指定同批集合 → 成员、簇心、评价及图表 |
| 候选参数 | [export_prototypes.py](scripts/export_prototypes.py) | 同轮shell结果＋成员特征 → 候选参数与索引 |
| 规范校验 | [validate_contract.py](scripts/validate_contract.py) | Schema与规则校验；`--sync-views`同步字典的CSV／MD视图 |

现行链路为“观察＋独立DXF → 单元44项 → 同批数据集 → shell聚类 → 候选参数”。聚类、导出分别显式执行，单元提取不自动触发聚类或建模。

旧提取、目录迁移、固定汇报、卡片、拆图、Git辅助和Blender预览已移出Skill，见[结构整理归档](../历史归档/space-feature-extractor/2026-11-27_Skill结构整理/归档说明.md)。为避免整理影响接口，DXF的显式`--legacy`、聚类和导出内的兼容分支及对应测试暂时保留；现行44项流程不使用旧扫描入口。

## 5. 规范与资料

| 需要查什么 | 文档 |
| --- | --- |
| 从观察到44项，以及批量、聚类和候选衔接 | [完整提取与验收](references/44项完整提取与验收.md) |
| 实际读图与标签填写 | [共享模板](references/llm_prompt_template.md) |
| 字段定义／人工查阅 | [JSON字典](references/feature_dictionary.json)、[字段总表](references/特征字段总表.md)、[CSV视图](references/feature_dictionary.csv) |
| 观察JSON格式 | [Schema](references/llm_understanding.schema.json) |
| DXF单位、边界与对象复核 | [DXF约定](references/DXF几何提取与复核.md) |
| 多图汇总、净高与派生 | [照片汇总](references/照片汇总与净高派生.md) |
| 输入命名、输出位置和下游读取关系 | [输入输出规范](references/输出文件与格式规范.md) |
| shell结果转为候选参数 | [候选接口](references/原型参数导出与阶段二衔接.md) |

字典JSON是唯一规则来源，CSV和字段总表由程序生成。旧命名说明与多模态约定已分别并入输入输出规范、完整提取说明，不再维护重复文件。

历史资料只保留两个查阅入口，不混入现行命令：
- [输出归档](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/归档说明.md)：旧57列成果、44项验证、聚类、候选及环境记录。
- [结构整理归档](../历史归档/space-feature-extractor/2026-11-27_Skill结构整理/归档说明.md)：退役脚本、旧台账、合并前文档和整理核验。

归档位于本仓库之外，不随Skill单独推送；新案例执行不依赖归档。旧研究方法论属于历史讨论，不覆盖现行字段规则或研究框架。

## 6. 维护与验证

仓库：[everglowwwww/Space-Feature-Extractor](https://github.com/everglowwwww/Space-Feature-Extractor)。分析流程不自动暂存、提交或推送。input素材与正式output现已纳入版本管理；同步时显式检查并提交代码、素材和结果的实际改动，不仅提交脚本。新增数据先核对文件大小及敏感信息，不强制加入被忽略的缓存、环境、权重或真实配置；仓库外的论文文档、素材库及历史归档仍不在本仓库同步范围内。

```bash
python scripts/validate_contract.py --check --check-views
python -B -m unittest discover -s tests -v
```

`tests/`是可重复执行的检查程序，不是历史测试结果。覆盖字段、阶段A、DXF、照片、像素、单元、批处理、聚类和导出；保留仍有对应实现的兼容测试。测试通过不替代真实图像模型、照片估计和现场尺寸的验收。环境及实案验收按[部署说明](DEPLOYMENT.md)执行。
