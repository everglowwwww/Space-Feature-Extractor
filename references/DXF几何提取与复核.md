# DXF几何提取与复核

复核结构版本：`dxf-44-2`；计算修订：`dxf-topology-2026-11-27`；对应44项字典`44-2026-11-26`。本模块只产出几何中间记录，不产生完整44项特征，不改写多模态观察或原图。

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
| 复核图 | `$U/processed_images/dxf_review.png` | 完整单元入口默认生成；独立解析可用`--preview`另存。绿线为候选面域、蓝色为玻璃、红色为未定围护段；图纸尺度不是测绘成果 |

输出只允许写到Skill的`output/`内新文件。正式结果与测试批次分开；已有文件、外部路径与逃逸链接拒绝覆盖。`--dry-run`只打印，不保存。

## 2. 执行方式

在Skill根目录、项目Python环境内执行；`U`为尚未处理的单元目录，实际input可保留已有项目／单元两层或城市／项目／单元三层布局：

```bash
U=output/新批次/units/北京/项目/单元
python scripts/dxf_parser.py --dxf "input/北京/项目/单元/unit.dxf" --dry-run

# 对照DXF及完整PNG填写review_template，保存为$U/process_data/dxf_review.json。
# 尚不能确认的内容保持false/null，不为让计算成功而全部设为true。
python scripts/dxf_parser.py --dxf "input/北京/项目/单元/unit.dxf" \
  --review "$U/process_data/dxf_review.json" \
  --out "$U/process_data/dxf_geometry.json"
```

完整流程随后以`run_features.py --understanding "$U/process_data/llm_understanding.json" --dxf-geometry "$U/process_data/dxf_geometry.json" --out "$U"`继续，由单元入口生成正式复核图。无需独立`preparation/`。准备目录只允许观察、复核、几何3份JSON；发现命令不带`--out`即可看stdout候选，不在`process_data/`保存额外`discovery.json`。最终几何生成时不要另传`--preview`到本单元，`processed_images/`统一由单元入口生成。

确认可以由研究者或实际核对素材的Agent记录；歧义必须交研究者澄清，不能仅凭图层名或候选大小自动确认。当前v03示例：[复核输入](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/extraction/units/北京/1-北京盈科中心/北京盈科中心-05/process_data/dxf_review.json)、[重新计算的几何](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/extraction/units/北京/1-北京盈科中心/北京盈科中心-05/process_data/dxf_geometry.json)。历史`dxf44_step2`的[复核输入](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/yingke05/dxf_review.json)与[几何结果](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/yingke05/dxf_geometry.json)保留版本回查，均不是可复制到其他单元的通用确认配置。

## 3. 复核结构

机器约束在`dxf_geometry.py`的`REVIEW_SCHEMA`与`validate_review()`，拒绝未知键、重复JSON键、非有限值、过期DXF哈希及不存在的图元引用。无需另建一套字段标签文件。

| 位置 | 内容 | 如何填写 |
| --- | --- | --- |
| `schema_version`、`dxf_sha256` | 版本和源文件指纹 | 保留发现记录的值；图纸变更后重新发现、复核 |
| `unit` | `insunits`、`basis`，或`null` | 已确认图纸单位及依据；6=m、4=mm，支持ezdxf可换算单位。文件头只提供候选，不证明实际比例 |
| `curve_tolerance_m` | 曲线离散参数 | 初始0.001m，测试参数而非实测误差承诺；修改后重新复核候选。不做自动补缝 |
| `layers` | 每个实际使用图层的一条记录 | 不得遗漏；块内实际图层也需列出 |
| `boundary` | `candidate_id`、`fixed_exclusions_complete`、`basis`，或`null` | 指向已核对的净面域候选；确认墙柱扣除范围，不能自动选最大面域 |
| `objects` | 可选对象分组列表 | 每项含`id`、`handles`、`role`、`seats`、`basis`；多线组成一件家具时显式分组，引用不得重复 |
| `boundary_bands` | 可选墙／玻璃／虚线窄带分组列表 | 每项含`id`、`handles`、`basis`；仅对已核对的零散线段墙带分组，不能把整个房间轮廓标为墙带。须属同一已确认边界角色、形成一个无孔闭合投影，不含剩余线段；引用不得重复或与家具分组交叉 |
| `role_overrides` | 可选逐图元角色覆盖表 | 以顶层handle为键，值含`role`、`basis`；例如内隔断与外墙同层时，将已核对的内部固定构件标为`fixed`，不得把内隔断边缘计入外周长 |
| `furniture_complete`、`seats_complete` | `confirmed`、`basis` | 分别确认完整家具覆盖和完整座位覆盖；无歧义时才能置true |

每条图层记录：

| 键 | 含义 |
| --- | --- |
| `role` | `wall`实体墙、`glass`玻璃、`column`柱、`fixed`其他固定不可用部分；`table/chair/sofa/bench/cabinet`家具；`virtual`项目虚线非围护边界、`open_boundary`已确认开放边界、`boundary`仅确定轮廓而未分类围护属性；`ignore`已确认非统计对象、`unknown`未分类 |
| `confirmed`、`basis` | 图层映射是否核对，以及依据。项目虚线映射为`virtual`后不再追问物理属性，采用已确认的“无实体墙分隔”约定；任意图元使用虚线线型，不等于已确认其属于项目虚线边界 |
| `objects_confirmed` | 该家具层是否每个图元／块就是一个完整对象；不能用于零碎线条、混合容量或阵列座椅的盲目计数 |
| `seats_per_object` | 仅已确认完整座椅对象时填写整数；容量不明为`null`，不会按长度推算 |

`objects`可覆盖家具层的个别对象分类、分组及明确座位数，但不能消费墙体／边界图元。忽略装饰线需明确依据，不允许自动跳过失败对象后报完整统计。

## 4. 计算与限制

- **净面域**：以图示边界线网形成候选，扣除闭合墙柱及已确认`boundary_bands`等不可用面域；不做栅格闭运算、真实缺口补线或外包矩形面积兜底。虚线窄带按其内缘形成候选，是否代表所需单元界线必须复核。整圈墙线也能围成房间，不因其闭合就自动填成实体墙。
- **尺度和形态**：最小旋转矩形长短边、真实外周长、净面积及F06–F09公式；外周界与净面域分别保存，内部`fixed`构件造成孔洞、凹口或分隔时只扣面积，不累加到外周长。混在墙层中的内隔断需用`role_overrides`确认后重新发现候选；不凭形状猜其归属。扣除范围不明时暂停面积及相关派生量，不影响已确认的外周界尺度。
- **物理围合**：外周界上墙／玻璃的去重长度÷完整外周长；内部隔断不计。项目虚线段（`virtual`）不计入分子、仍计入分母，无需区分门或开放出口，不推算门窗数量。`open_length_m`记录非围护段总长，不代表门宽统计。未分类段或物理／非围护属性冲突仍令F11为`null`。
- **家具和座位**：完整投影裁剪到净面域后取并集；座位按已确认对象或显式分组统计。部分座位单独保存；沙发容量未知时总座位、座位密度暂空，但完整家具占地仍可计算。
- **支持图元**：LINE、二维POLYLINE／LWPOLYLINE（含bulge）、CIRCLE、ARC、ELLIPSE、SPLINE；INSERT递归变换、0层继承。曲线为离散近似；闭合轮廓和明确分组的闭合线网可恢复投影，断线不自动当家具面域。
- **保守停止**：无闭合面域、多候选未确认、宽多段线、非z=0几何、失效轮廓、递归／裁剪块、块变换丢失等保留复核事项。阵列INSERT不自动作为一个座位；本版需显式确认对象或进一步适配，不宣称任意CAD均可无人工处理。
- **数值接点**：已知图纸单位换算为米后，仅在边界与固定构件间对齐不超过`1e-9m`的接点，并为近乎共线的接点补拓扑节点；家具不能吸引边界移动。不使用全图坐标网格舍入、不按曲线离散参数扩大容差，也不沿一串近邻累积移动。无单位时禁用；发生失效／坍缩或超界位移则保留失败，不强行修复。参数与逐图元几何位移记录在`_meta.numerical_noding`。
- **结果精度**：JSON不按显示精度舍入。仅数学上应≤1的比值发生≤1e-12浮点越界时校正为1，原值记录在`_meta.numerical_adjustments`；真实异常不截断。数值容差不是测量精度承诺，图纸尺度不等于现场尺度。

`dxf_geometry.json`内的`features`为12键子集，不能单独充当最终44键`features.json`。`field_status`区分已计算与待复核；`review_required`保存问题；`entities`、`boundary_band_objects`、`boundary_candidates`、`net_polygon`、`furniture_objects`及`enclosure`保留复核几何。坐标单位以`_meta.geometry_coordinate_unit`为准；无单位时为原图单位，不伪装成米。

## 5. 兼容与下一步

`--legacy`才进入旧解析／融合入口，保留对应兼容测试；旧算法并未升级为新口径，新版观察JSON被旧融合明确拒绝。旧阶段B编排已归档；当前只通过`run_features.py`汇总44项。

数值接点或墙带恢复会改变候选指纹。旧复核结构仍可读取，但不能只把旧`candidate_id`替换成最大候选；需重新发现并对照原已复核边界及同版PNG选择，另存几何记录。旧中间结果不会在最终提取时被静默更新；计算修订或重算内容不同将被拒绝，须先更新中间记录。原DXF和历史结果不覆盖。

本轮单元布局每单元只保存一份复核输入与几何结果。同目录运行只重算核对，不重复复制几何；兼容从历史外部几何导入新单元`process_data/`，历史源不改。后续校验以本次归档的复核／几何和input DXF为依据，不把历史外部文件设为持续运行依赖。[v03核验](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_unit_output_v03/verification.json)确认3份准备JSON在提取前后字节不变，26个受保护原文件哈希未变；完整范围见[完整提取与验收](44项完整提取与验收.md)。

初始验收见[DXF模块测试](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-26_dxf44_step2/验证说明.md)；数值接点、墙带恢复及6单元完整复跑见[国航01修复记录](../../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_validation/2026-11-27_dxf_boundary_fix_v02/验证说明.md)。后续44项汇总、批处理、shell聚类与候选导出已接通，入口见[完整提取与验收](44项完整提取与验收.md)。
