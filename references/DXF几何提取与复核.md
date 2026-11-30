# DXF几何提取与复核

复核结构版本：`dxf-44-5`；计算修订：`dxf-seating-binary-2026-11-30-ignore-fix`；对应44项字典`44-2026-11-30`。本模块只产出几何中间记录，不产生完整44项特征，不改写多模态观察或原图。

2026-11-30正式北京预检修复：明确标为`ignore`的图形细节与辅助点不再进入未知家具列表；未确认图层仍阻断相关字段。每个忽略决定仍需复核依据，不能用此规则跳过真实座具。

2026-11-30起，F12为椅子数量、F14为沙发数量，按完整家具计件，不统计可坐人数，不再采用0.6m/座估算。旧观察、旧复核与旧结果保持原样；新版必须对照原素材重新分类后另存，不得仅改键名或版本号。

本版按2026-11-26用户确认，统一将项目虚线边界视为非围护边界。旧`dxf-44-1`复核记录不自动套用新含义；另存新记录，更新版本和虚线图层依据后复算，保留旧结果。

## 1. 输入与输出

```text
unit.dxf
    ↓ ezdxf读取坐标、单位、图层和块变换
候选面域＋图元清单＋待复核项
    ↓ 对照同版本完整PNG，确认图纸单位、边界和对象
dxf_review.json
    ↓ Shapely面域、裁剪、并集、最小旋转矩形与公式
dxf_geometry.json
    └── 12项几何字段＋来源＋对象＋复核状态

llm_understanding.json保持原样；后续汇总器另行读取两份记录。
```

| 内容 | 文件／入口 | 作用 |
| --- | --- | --- |
| 完整平面 | `unit.dxf`＋同版`plan.png` | DXF计算，PNG辅助识别；局部照片不补齐平面 |
| 发现与计算 | [dxf_parser.py](../scripts/dxf_parser.py) → [dxf_geometry.py](../scripts/dxf_geometry.py) | 默认新版；不调用多模态模型或Mask2Former |
| 复核输入 | `$U/process_data/dxf_review.json` | 从发现结果的`review_template`开始，保留未知，填写确认依据；绑定DXF的SHA256 |
| 几何输出 | `$U/process_data/dxf_geometry.json` | `features`只含F02–F09、F11–F14；单元入口重算核对，照片汇总读取面积与宽度 |
| 复核图 | `$U/processed_images/dxf_review.png` | 由[dxf_review_plot.py](../scripts/dxf_review_plot.py)绘制；绿色为椅子、青绿色为沙发、蓝色为玻璃、橙色虚线为非实体边界、红色为待确认对象或边界。附中文图例、坐标网格及对象编号；图纸尺度不是测绘成果 |

复核图使用保存的最终对象分类，组合对象只标一次`G01`等编号，图下注明对应DXF图元。浅青填色仅表示已确认净区，未确认时不填色；面积孔洞保留。坐标已换算时显示米，否则明确显示未换算图纸单位。

输出只允许写到Skill的`output/`内新文件。正式结果与测试批次分开；已有文件、外部路径与逃逸链接拒绝覆盖。`--dry-run`只打印，不保存。

## 2. 执行方式

在Skill根目录、项目Python环境内执行；`U`为尚未处理的单元目录，实际input可保留已有项目／单元两层或城市／项目／单元三层布局：

```bash
U=output/北京/项目/单元
python scripts/dxf_parser.py --dxf "input/北京/项目/单元/unit.dxf" --dry-run

# 对照DXF及完整PNG填写review_template，保存为$U/process_data/dxf_review.json。
# 尚不能确认的内容保持false/null，不为让计算成功而全部设为true。
python scripts/dxf_parser.py --dxf "input/北京/项目/单元/unit.dxf" \
  --review "$U/process_data/dxf_review.json" \
  --out "$U/process_data/dxf_geometry.json"
```

完整流程随后以`run_features.py --understanding "$U/process_data/llm_understanding.json" --dxf-geometry "$U/process_data/dxf_geometry.json" --out "$U"`继续，由单元入口生成正式复核图。无需独立`preparation/`。准备目录只允许观察、复核、几何3份JSON；发现命令不带`--out`即可看stdout候选，不在`process_data/`保存额外`discovery.json`。最终几何生成时不要另传`--preview`到本单元，`processed_images/`统一由单元入口生成。

确认可以由研究者或实际核对素材的Agent记录；歧义必须交研究者澄清，不能仅凭图层名或候选大小自动确认。历史v03示例（旧结构，仅回查）：[复核输入](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/extraction/units/北京/1-北京盈科中心/北京盈科中心-05/process_data/dxf_review.json)、[重新计算的几何](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/extraction/units/北京/1-北京盈科中心/北京盈科中心-05/process_data/dxf_geometry.json)。历史`dxf44_step2`的[复核输入](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/yingke05/dxf_review.json)与[几何结果](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/yingke05/dxf_geometry.json)保留版本回查，均不是可复制到其他单元的通用确认配置。

## 3. 复核结构

机器约束在`dxf_geometry.py`的`REVIEW_SCHEMA`与`validate_review()`，拒绝未知键、重复JSON键、非有限值、过期DXF哈希及不存在的图元引用。无需另建一套字段标签文件。

| 位置 | 内容 | 如何填写 |
| --- | --- | --- |
| `schema_version`、`dxf_sha256` | 版本和源文件指纹 | 保留发现记录的值；图纸变更后重新发现、复核 |
| `unit` | `insunits`、`basis`，或`null` | 已确认图纸单位及依据；6=m、4=mm，支持ezdxf可换算单位。文件头只提供候选，不证明实际比例 |
| `curve_tolerance_m` | 曲线离散参数 | 初始0.001m，测试参数而非实测误差承诺；修改后重新复核候选。不做自动补缝 |
| `layers` | 每个实际使用图层的一条记录 | 不得遗漏；块内实际图层也需列出 |
| `boundary` | `candidate_id`、`fixed_exclusions_complete`、`basis`，或`null` | 指向已核对的净面域候选；确认墙柱扣除范围，不能自动选最大面域 |
| `objects` | 可选对象分组列表 | 每项含`id`、`handles`、`role`、`basis`；一组代表一件完整家具，图元引用不得重复。混合层须逐件分类；尚不能区分的座具用`role=seating`，可加`possible_types`（仅`chair/sofa`两类均有可能时），不写容量或座长 |
| `boundary_bands` | 可选墙／玻璃／虚线窄带分组列表 | 每项含`id`、`handles`、`basis`；仅对已核对的零散线段墙带分组，不能把整个房间轮廓标为墙带。须属同一已确认边界角色、形成一个无孔闭合投影，不含剩余线段；引用不得重复或与家具分组交叉 |
| `role_overrides` | 可选逐图元角色覆盖表 | 以顶层handle为键，值含`role`、`basis`；例如内隔断与外墙同层时，将已核对的内部固定构件标为`fixed`，不得把内隔断边缘计入外周长 |
| `furniture_complete`、`seating_complete` | `confirmed`、`basis` | 分别确认完整家具覆盖及完整座具覆盖。覆盖完整不表示类别全已确定：未分类座具仍保留，按可能类别阻断相关总数 |

每条图层记录：

| 键 | 含义 |
| --- | --- |
| `role` | `wall`实体墙、`glass`玻璃、`column`柱、`fixed`其他固定不可用部分；`table/chair/sofa/seating/cabinet`家具；`seating`表示混合或待分类座具；`virtual`项目虚线非围护边界、`open_boundary`已确认开放边界、`boundary`仅确定轮廓而未分类围护属性；`ignore`已确认非统计对象、`unknown`未分类 |
| `confirmed`、`basis` | 图层映射是否核对，以及依据。项目虚线映射为`virtual`后不再追问物理属性，采用已确认的“无实体墙分隔”约定；任意图元使用虚线线型，不等于已确认其属于项目虚线边界 |
| `objects_confirmed` | 该家具层是否每个图元／块就是一个完整对象；不能用于零碎线条或阵列座具的盲目计数 |

`objects`可覆盖家具层的个别对象分类与完整对象分组，但不能消费墙体／边界图元。忽略装饰线需明确依据，不允许自动跳过失败对象后报完整统计。

### 座具分类与计件

- “椅子”图层只提供座具候选，可能同时包含椅子和沙发；发现阶段推荐`seating`，不能直接按图层名整层计为椅子。
- 对照DXF几何和同版完整PNG，逐件确定`chair`或`sofa`并记录依据。尺寸辅助判断，但没有“超过某长度就是沙发”的自动阈值；局部照片不补全平面分类。
- 一件完整椅子计1件，一整件U形／转角沙发计1件；多条线或多个座垫不额外计件。重复描线须明确分组；越界、失效投影或阵列不能冒充一件。
- 座具只分两类：普通椅子记`chair`，其余座具（含长椅、连排及U形座具）统一记`sofa`，不另设长椅类别，也不要求确认软包构造。此归类仅针对座具，桌、柜等非座具不计沙发。只有无法判断椅子或非椅子时才用`seating`及`possible_types=["chair","sofa"]`保留待分类，不再因沙发／长椅之别暂停计数。
- 各类别只有在完整覆盖、全部可能相关对象已分类且无计数冲突时才报总数，确认不存在可为0。已确认部分与未分类清单保存在`seating_summary`，未知不填0。此计件无需面积或米制尺度，但须确认对象完整及单元范围。
- PNG观察在`plan.seating_review`按`chair_count`、`sofa_count`分别记录候选，`confirmed_partial`保存各类部分数；`unresolved_objects`记录对象引用、可能类别与原因。与DXF冲突时只暂停冲突类别，并保存双方数值。

## 4. 计算与限制

- **净面域**：以图示边界线网形成候选，扣除闭合墙柱及已确认`boundary_bands`等不可用面域；不做栅格闭运算、真实缺口补线或外包矩形面积兜底。虚线窄带按其内缘形成候选，是否代表所需单元界线必须复核。整圈墙线也能围成房间，不因其闭合就自动填成实体墙。
- **尺度和形态**：最小旋转矩形长短边、真实外周长、净面积及F06–F09公式；外周界与净面域分别保存，内部`fixed`构件造成孔洞、凹口或分隔时只扣面积，不累加到外周长。混在墙层中的内隔断需用`role_overrides`确认后重新发现候选；不凭形状猜其归属。扣除范围不明时暂停面积及相关派生量，不影响已确认的外周界尺度。
- **物理围合**：外周界上墙／玻璃的去重长度÷完整外周长；内部隔断不计。项目虚线段（`virtual`）不计入分子、仍计入分母，无需区分门或开放出口，不推算门窗数量。`open_length_m`记录非围护段总长，不代表门宽统计。未分类段或物理／非围护属性冲突仍令F11为`null`。
- **家具与计件**：完整投影裁剪到净面域后取并集，F13口径不变；F12和F14按上述分类分别计件，不派生人数或座位密度。`seating_summary.categories`保存各类已确认部分及完整性，`unclassified_objects`保存待分类对象。
- **支持图元**：LINE、二维POLYLINE／LWPOLYLINE（含bulge）、CIRCLE、ARC、ELLIPSE、SPLINE；INSERT递归变换、0层继承。曲线为离散近似；闭合轮廓和明确分组的闭合线网可恢复投影，断线不自动当家具面域。
- **保守停止**：无闭合面域、多候选未确认、宽多段线、非z=0几何、失效轮廓、递归／裁剪块、块变换丢失等保留复核事项。阵列INSERT不自动作为一件家具；本版需显式确认对象或进一步适配，不宣称任意CAD均可无人工处理。
- **数值接点**：已知图纸单位换算为米后，仅在边界与固定构件间对齐不超过`1e-9m`的接点，并为近乎共线的接点补拓扑节点；家具不能吸引边界移动。不使用全图坐标网格舍入、不按曲线离散参数扩大容差，也不沿一串近邻累积移动。无单位时禁用；发生失效／坍缩或超界位移则保留失败，不强行修复。参数与逐图元几何位移记录在`_meta.numerical_noding`。
- **结果精度**：JSON不按显示精度舍入。仅数学上应≤1的比值发生≤1e-12浮点越界时校正为1，原值记录在`_meta.numerical_adjustments`；真实异常不截断。数值容差不是测量精度承诺，图纸尺度不等于现场尺度。

`dxf_geometry.json`内的`features`为12键子集，不能单独充当最终44键`features.json`。`field_status`区分`computed`和`needs_review`；`review_required`保存问题；`entities`、`boundary_band_objects`、`boundary_candidates`、`net_polygon`、`furniture_objects`及`enclosure`保留复核几何。坐标单位以`_meta.geometry_coordinate_unit`为准；无单位时为原图单位，不伪装成米。

## 5. 兼容与下一步

`--legacy`才进入旧解析／融合入口，保留对应兼容测试；旧算法并未升级为新口径，新版观察JSON被旧融合明确拒绝。旧阶段B编排已归档；当前只通过`run_features.py`汇总44项。

数值接点或墙带恢复会改变候选指纹。旧版复核结构被拒绝，不能只把旧`candidate_id`替换成最大候选；需重新发现并对照原已复核边界及同版PNG选择，另存几何记录。旧中间结果不会在最终提取时被静默更新；计算修订或重算内容不同将被拒绝，须先更新中间记录。原DXF和历史结果不覆盖。

本轮单元布局每单元只保存一份复核输入与几何结果。同目录运行只重算核对，不重复复制几何；兼容从历史外部几何导入新单元`process_data/`，历史源不改。后续校验以本次归档的复核／几何和input DXF为依据，不把历史外部文件设为持续运行依赖。[v03核验](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/verification.json)确认3份准备JSON在提取前后字节不变，26个受保护原文件哈希未变；完整范围见[完整提取与验收](44项完整提取与验收.md)。

初始验收见[DXF模块测试](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/验证说明.md)；数值接点、墙带恢复及6单元完整复跑见[国航01修复记录](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_dxf_boundary_fix_v02/验证说明.md)。后续44项汇总、批处理、shell聚类与候选导出已接通，入口见[完整提取与验收](44项完整提取与验收.md)。
