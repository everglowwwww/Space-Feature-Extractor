---
name: space-feature-extractor
description: >
  共享办公空间特征提取、空间聚类与候选原型参数整理。
  当用户要求分析平面图和人视图、结合DXF提取空间特征、批量分析单元、
  进行空间原型或陈设等维度聚类、导出prototype_parameters.json时使用。
  输出单元特征、复核图、聚类结果或候选参数；后续建模由研究者与Codex另行确认。
---

# 共享办公空间特征提取与聚类

本Skill从已整理的单元资料开始，完成“特征提取→聚类→候选参数交付”。单元特征包含几何量、图像指标、分类与模型估计。候选参数交付后，另行讨论建模方案，不自动运行Blender。

**2026-11-27历史输出归档**：此前全部output已移至[归档说明与验证索引](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/归档说明.md)，当时output只留`.gitkeep`；正式输出现按下文城市直达结构组织。归档仅供回查，不默认执行其中旧清单／测试脚本；历史JSON路径和哈希保持原文，复用须在新副本适配并核验。归档不随Skill仓库单独推送，新案例执行不依赖历史样例。

**输出约定**：正式结果直接存于`output/{城市}/{项目}/{单元}/`，无日期批次或`units/`外层；单元根目录保存44项及来源记录，过程数据放入`process_data/`，图片放入`processed_images/`。overlay保持分析图尺寸，在右下角叠加半透明中文图例；完整命令见[提取与验收](references/44项完整提取与验收.md)。

**跨城市整合**：当前已完成城市的统一总表位于`output/dataset/features_all.json`，由`aggregate_features.py --features-root output --out output/dataset`生成；分城dataset可保留。补充单元或分城重绘后需重新整合，已有总表先归档，不直接覆盖。上海未单元化时暂不纳入，不因此启动聚类。版本变化与本地批次结果见[更新记录](CHANGELOG.md)。

**验证入口**：[结构整理后6单元全链复测](../历史归档/space-feature-extractor/2026-11-27_Skill结构整理/归档说明.md)；[既有v05单元输出与图例](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v05/验证说明.md)。整理复测复用LLM观察，重新执行几何、本地图像分析、汇总、shell及候选导出；未重新调用多模态模型或建模，历史结果不覆盖。

- 新版格式与规则：[字段字典／最终JSON Schema](references/feature_dictionary.json)、[理解JSON Schema](references/llm_understanding.schema.json)、[人工字段总表](references/特征字段总表.md)。两个JSON内的`examples`是虚构格式演示，不是案例输出。
- 新版只读校验：`python scripts/validate_contract.py --check --check-views`；单文件使用`--kind features|understanding --json 路径`。需要`requirements.txt`中的`jsonschema`，不加载图像模型。
- 原始观察与汇总分开：理解JSON的`plan`只含平面观察，`photos`只含逐图观察，`unit_assessments`保存集合判断；原观察的`height_resolution`保持`null`，`photo_summary.py`在新文件中记录正常汇总或3m兜底及原因，不回写原观察。
- F10用途规则（2026-11-27）：有可读完整平面或人工确认用途时，必须选择一个最有依据的主要用途。`needs_review`保留标签及复核状态，不再清空；缺少判断则拒绝最终输出，不默认填“其他”。现有五类标签不变，照片不补平面用途。
- F30照度规则（2026-11-27）：照片可判读且能说明光源、活动面及假设时，LLM给出主观粗估；不因缺曝光参数或灯数未知而直接留空。有依据的有效图估计取中位数，来源记录标`subjective_estimate`、非实测／未经校准；无合理依据仍为null，不设默认值，详见[模板4.3](references/llm_prompt_template.md#43-照度估计口径)。
- 下文3.1是阶段A入口，3.1.1为DXF，3.1.3为完整44项输出。使用`run_features.py`，不覆盖input或历史结果，不使用`dxf_parser.py --legacy`处理新版观察。旧提取入口与manifest已归档，见[结构整理说明](../历史归档/space-feature-extractor/2026-11-27_Skill结构整理/归档说明.md)。

以下路径均相对于含本文件的仓库根目录。按当前任务阅读所需规范，不要求每次加载全部文档。

## 1. 判断任务与执行范围

| 用户任务 | 输入 | 执行入口与主要交付 | 需要阅读 |
| --- | --- | --- | --- |
| 提取或更新单元特征 | 同一单元PNG、人视图及经复核DXF | 观察JSON＋独立几何→`run_features.py`→44项与复核图 | [完整提取](references/44项完整提取与验收.md)、[共享模板](references/llm_prompt_template.md) |
| 仅更新DXF复核图 | 已完成批次及保存的几何JSON | `refresh_dxf_reviews.py --features-root ... --apply`；备份后重绘并同步来源哈希，不重算特征 | [输出规范](references/输出文件与格式规范.md#仅更新dxf复核图) |
| 批量提取与汇总 | 每个单元的观察JSON、独立DXF记录及批次清单 | `batch_features.py`→单元结果＋`features_all.json`；已有结果可用`aggregate_features.py`单独汇总 | [批量执行约定](references/44项完整提取与验收.md#6-批量提取与下游衔接) |
| 开展聚类 | 已复核的同版本`features_all.json`、研究维度 | `cluster_spaces.py --dataset ...`；交付成员归属、簇心、评价与图表 | [特征字段总表](references/特征字段总表.md)、脚本`MODES`配置 |
| 整理候选原型参数 | 同一轮shell结果、成员特征及参考资料 | `export_prototypes.py`；交付候选JSON与索引 | [参数导出接口](references/原型参数导出与阶段二衔接.md) |
| 部署、迁移或维护 | 当前机器环境、原目录与版本状态 | 按需准备环境或使用维护工具 | [部署说明](DEPLOYMENT.md)、[脚本用途与调用](README.md#4-脚本与调用) |

只请求其中一项时，复用合格上游产物，先核对其对应关系；不为重新聚类或导出而默认重跑图像模型。完整空间原型任务在shell聚类复核后继续整理候选参数，但两个脚本仍须分别执行。

## 2. 检查资料、环境和已有结果

- 标准输入：`input/{城市}/{城市代码NN-项目}/{项目-单元号}/`中的`plan.png`、`unit.dxf`及`photo_编号.jpg/png`，仍兼容原项目／单元两层布局。2026-11-30北京项目统一为BJ01至BJ18，其他城市保留既定编号；见[输入命名](references/输出文件与格式规范.md#2-输入目录与命名)。项目总图、AI及扫描层移入项目级[案例原始与编辑资料](../../素材库/案例原始与编辑资料/README.md)。上海整体素材也在该处，尚未单元化，不在input中参与提取。运行只用新路径建立清单，不修改历史观察及归档。
- 单元结果：`output/{城市}/{项目}/{单元}/`；观察／复核／几何直接准备在该单元`process_data/`，不写入input，不需要独立`preparation/`。历史批次布局由`--layout legacy`兼容；历史成果已归档，后续运行不回写原记录。
- 运行前检查对应解释器与所需依赖；阶段B另需完整Mask2Former及本机`M2F_MODEL_DIR`。安装和模型复用按部署说明执行。
- 查看已有结果是否对应本轮输入。汇总、聚类与导出校验原特征和输入哈希；变更后须重跑相应上游并使用新目录，不能仅凭文件存在认定有效。
- 批处理用`batch_inputs.json`显式列出单元及观察／几何路径，默认以`--out output/{城市}`处理已准备的项目／单元树，不覆盖完成／失败结果。执行状态读`batch_summary.json`，不使用已归档的旧台账。
- 按观察JSON核对完整照片清单；缺资料时补齐输入或如实记录缺失，不将别的单元照片用于补全。

已符合标准的新单元直接进入提取流程；不自动改名、迁移或重新创建旧台账。

## 3. 执行所选流程

### 3.1 新版多模态理解（阶段A）

1. 核实单元标识与完整图像清单。按[共享模板](references/llm_prompt_template.md)及JSON规范，实际读取平面和全部人视图；平面观察与逐图观察分开，不用局部照片补全几何、家具数量或用途。
2. 按字典标签与量表记录观察、依据和限制。照片净高正常估计优先，失败或明显异常时保留未知／待复核；不在逐图值中填3m。`height_resolution`保持`null`，最终汇总及兜底由后续程序完成。
3. 草稿保存在项目缓存（如`../../.venv/cache/space-feature-extractor/`），正式观察导入对应单元的`process_data/`，用下列导入入口检查身份、逐图完整性、Schema及规则后另存正式观察记录。任何未知模型都不猜测品牌；本路径不读取连接配置、不调用第二个模型。

以下是真实目录的调用示例，不代表本轮已完成该单元识别；草稿须先由模型实际读图生成：

```bash
source scripts/project_env.sh
U=output/北京/BJ01-北京盈科中心/北京盈科中心-05
python scripts/llm_phase_a.py --case-dir "input/北京/BJ01-北京盈科中心/北京盈科中心-05" --name "北京-盈科中心-05" --dry-run
python scripts/llm_phase_a.py --case-dir "input/北京/BJ01-北京盈科中心/北京盈科中心-05" --name "北京-盈科中心-05" --import-json "../../.venv/cache/space-feature-extractor/observations.draft.json" --out "$U/process_data/llm_understanding.json"
```

`--dry-run`只打印提示词与清单，不读配置、不写文件，不代表已读取图像。导入必须指定尚不存在的output路径；校验失败不覆盖旧数据。已有配置的模型调用仍可选择同一脚本，见[部署附录](DEPLOYMENT.md#附录已有模型调用辅助工具)。

阶段A观察和DXF复核就绪后，进入3.1.3新版入口；不进入旧阶段B，不用旧算法补齐新版记录。

#### 3.1.1 新版DXF几何

按[DXF几何提取与复核](references/DXF几何提取与复核.md)执行`dxf_parser.py --dxf ... --dry-run`发现候选，将确认记录存为`$U/process_data/dxf_review.json`，再以`--review ... --out "$U/process_data/dxf_geometry.json"`计算已核对字段。几何含12项字段、对象与待复核项，不改写阶段A观察。只有明确的图纸单位、净面域、图层含义及完整对象才能确认，不自动取最大面域。F12统计椅子件数、F14统计沙发件数，不计算可坐人数；混合“椅子”层作为座具候选，须结合完整PNG逐件分类，不按尺寸阈值强分。座具只分椅子／沙发：普通椅子记chair，其他座具（含长椅、连排及U形座具）统一记sofa，不另设长椅类别；桌柜不计沙发。一整件U形座具计1件；只有椅子与非椅子仍无法判断时才另记可能类别，仅暂停受影响类别，已确定另一类继续输出。F13家具占地口径不变，不以局部照片补数量。现行复核结构`dxf-44-5`；旧记录另存复核后重算，不静默升级。本项目虚线边界统一不计入围护长度、仍计入完整外周长，无需再次确认其物理属性，也不据此推算门窗数量；未分类或冲突边界仍待复核。其余字段留待后续汇总，保持编排保护。

边界数值接点仅按`1e-9m`容差对齐，不补真实缺口。多条独立线表示墙带时，按前述DXF复核约定填写`boundary_bands`；不要把整个房间闭合墙线自动填成墙。更新计算修订后须重新发现候选并另存几何记录，不能静默沿用旧结果。

初始发现不带`--out`即可看stdout候选，不在单元`process_data/`新增`discovery.json`；接续提取只允许观察／复核／几何3份准备JSON。最终几何命令不要另传`--preview`到本单元，正式图片由`run_features.py`统一生成。

#### 3.1.2 新版照片汇总

按[照片汇总与净高派生](references/照片汇总与净高派生.md)处理；完整提取时由单元入口内部调用，保存`$U/process_data/photo_summary.json`，无需提前另跑。使用当前输入清单和有效逐图观察，输出F15–F21、F28–F32共12项子集；独立汇总无DXF时，体积／高宽比不能补造。原始观察、净高参照和未知原因保留；不同高度区域需明确代表区域，不跨区混算。无有效净高时单元级3m兜底，并继续有合法面积／宽度的派生计算。文件来源和状态通过不证明模型估计准确。

#### 3.1.3 最终44项输出

按[完整提取与验收](references/44项完整提取与验收.md)执行：

```bash
python scripts/run_features.py \
  --understanding "$U/process_data/llm_understanding.json" \
  --dxf-geometry "$U/process_data/dxf_geometry.json" --out "$U"
```

`U`可为尚不存在的目录，或仅含`process_data/`准备文件的未处理单元；可先加`--dry-run`只读预检。已完成或失败结果不覆盖。同目录几何重算核对但不重复复制；原参数兼容历史外部观察／几何，导入全新单元后以归档过程数据和input素材校验，历史源不改。默认离线加载完整本地分割模型、CPU运行，不调用连接配置或第二个多模态模型。

| 保存位置 | 内容 | 用途／读取者 |
| --- | --- | --- |
| 单元根目录 | `features.json`恰好44键；`features_provenance.json` | 汇总器校验并生成同批数据集，候选导出核对成员 |
| `process_data/` | `llm_understanding.json`、`dxf_review.json`、`dxf_geometry.json`、`photo_summary.json`、`pixel_summary.json`，每单元各一份 | 单元计算、来源校验、人工追溯 |
| `processed_images/` | 默认`dxf_review.png`，每张有效照片`photo_NN_analysis.png`及`photo_NN_overlay.png` | 研究者／Agent复核 |

overlay保持分析图尺寸与比例；右下角叠加半透明中文图例，显示简短类别、色块及该张照片有效像素占比，非零未映射类别保留。默认不输出semantic／groups／valid_mask；仅`--debug-images`显式增加调试图。默认不生成单元`features.csv`、`features_cn.json`或`features_cn.csv`；仅`--export-cn-csv`按需导出中文CSV。

已完成单元可用`python scripts/run_features.py --out "$U" --export-cn-csv`独立导表，不带观察／几何参数，只读既有`features.json`，不重跑模型、不覆盖已有CSV；加`--dry-run`只预检。首次提取也可带该开关。图例可用`CJK_FONT_PATH`指定本地中文字体，无需新增Python依赖；字体缺失记录`overlay_failed`及`partial_execution`，不得静默生成方块或当作成功。

保留逐图值、有效图数、模型／输入／代码哈希；失败不得充当0，正常未知值不等于模块未接通。检查返回状态、空值原因及图像，不把44键或Schema通过当作44项实测准确。

失败记录保存为`process_data/run_failure.json`，不放在单元根目录。本项目input已迁到`input/北京/...`；历史观察或batch清单中的`input/{项目}/{单元}`路径不回写。本轮复用旧观察时，只在新归档文件修正`source_unit`并核对素材哈希，再重新计算几何及像素，不能描述为本轮重新完成多模态读图。

### 3.2 聚类分析

先核对样本范围、特征版本和分析维度。新版先用`batch_features.py`批量提取并汇总，或用`aggregate_features.py`汇总既有44项结果，再向聚类脚本显式传入`--dataset`；只读取该批次，不扫描历史样本。命令与清单格式见[批量执行约定](references/44项完整提取与验收.md#6-批量提取与下游衔接)。

| 模式 | 分析目的 | 字段组 |
| --- | --- | --- |
| `shell` | 空间壳体原型 | 净面积、净高、长宽比、高宽比、围合度 |
| `furnishing` | 陈设配置比较 | 家具占地率、椅子数量、沙发数量、可见要素及主色占比 |
| `function` | 可见要素构成比较 | 座椅、台面、储物、植物、照明、门窗占比及家具密度 |
| `style` | 视觉风格比较 | 色材、光环境、感知与图像指标 |

```bash
python scripts/cluster_spaces.py --mode shell --dataset output/北京/dataset/features_all.json --out output/北京/cluster
```

新版结果保存在`--out/{mode}/`新目录，包含JSON、CSV和复核图。`--k`可指定簇数，否则按轮廓系数扫描候选；至少需3个合格单元。所选字段缺失或未复核时默认报错；只有明确允许排除才加`--missing exclude`，排除名单和原因写入摘要，不以0或均值填补。非所选字段的null不阻断聚类。

历史v02只实测shell；furnishing／function尚未实案验收，style含已移除字段时会拒绝运行，不自动映射旧字段。省略`--dataset`仍为历史扫描入口，shell旧默认3簇，不用于新版批次。复核簇规模、单例和类别解释，不将小样本分组当作正式空间类型。

### 3.3 候选参数整理

按[参数导出接口](references/原型参数导出与阶段二衔接.md)核对同一轮的聚类三份数据文件、成员特征及资料引用，再校验并导出：

```bash
python scripts/export_prototypes.py --shape rectangle --cluster-dir output/北京/cluster/shell --features-root output/北京 --validate-only
python scripts/export_prototypes.py --shape rectangle --cluster-dir output/北京/cluster/shell --features-root output/北京 --out output/北京/prototypes
```

输出目录须尚不存在，`--features-root`必须对应同轮数据集，不能指向历史output。`rectangle`表示明确采用矩形简化，不还原真实案例轮廓。参数包保留成员统计、代表案例候选、资料引用、来源哈希及待确认项；新版同时带入所选字段状态、净高来源及复核记录。保持`draft`与`ready_for_stage2=false`，不得仅改状态标记就视为建模方案已确认。

## 4. 检查结果与记录问题

- 检查资料对应、单位、尺度及几何来源；DXF数值取决于图纸、比例与解析口径，无DXF时标明估计依据，不承诺统一误差率。
- 新版查看`net_polygon`、`review`、`field_status`、`review_required`及可选复核PNG；历史记录才使用`_meta.area_method`。JSON存在不代表边界、围合或家具识别已经验收。
- 区分图像语义像素占比、平面几何量与模型估计；照度等图像估计不当作实测。
- 阶段A允许逐图净高未知，照片汇总提供有原因的单元级3m兜底及派生来源标注。兼容读取旧数据不等于历史净高已经认证，不将旧净高规则用于新版JSON。
- 聚类与导出需核对成员、统计和版本一致性；单例不自动认定为稳定类型，失败不得通过手填簇心绕过检查。
- 字段、单位、未知值和真实样例统一见[输出格式规范](references/输出文件与格式规范.md)。`validate_contract.py`已接入阶段A与最终44项输出；通过不证明实际读图、几何恢复或估计准确。
- 记录缺失、失败、已完成范围和需要复核的项目；局部成功不报告为全链完成。

## 5. 交付与资料查阅

交付本次任务的实际文件路径、处理范围与版本依据，说明复核结果、估计项和未解决问题。完整原型任务交付候选`prototype_parameters.json`、索引及其中的成员统计、参考资料和待确认项，随后由研究者与Codex讨论建模方案。

| 需要查什么 | 入口 |
| --- | --- |
| 人工快速开始与目录用途 | [README.md](README.md) |
| 安装、模型、迁移、排错与验收 | [DEPLOYMENT.md](DEPLOYMENT.md) |
| 脚本分类、调用关系与维护操作 | [README脚本部分](README.md#4-脚本与调用) |
| 现行规范、字段与资料入口 | [README资料部分](README.md#5-规范与资料) |
| 已有北京30单元结果，供回查 | [聚类汇报](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/cluster/report/聚类分析汇报.md)；数值以对应模式原始结果为准 |

版本同步仅在用户请求时显式进行，分析流程不触发暂存、提交或推送。自2026-12-01起，input素材与正式output均纳入Git；同步时检查素材、单元JSON、过程记录、图片及整合表，不得将仅推送代码表述为数据已同步。缓存、虚拟环境、模型及真实密钥不上传。历史空壳预览、旧批量入口及目录迁移工具已归档，不作为标准分析流程的附加步骤。
