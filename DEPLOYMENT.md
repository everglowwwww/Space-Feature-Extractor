# Space-Feature-Extractor｜全环境部署与跨电脑使用说明

**历史输出归档（2026-11-27）**：此前output中的案例结果、环境记录及开发验证已整体移至[正式处理前输出归档](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/归档说明.md)，原文件内容保留，现行output只留`.gitkeep`。下文历史命令／路径是当时记录，不可在空output中直接复跑；新案例按当前44项入口另建批次。环境和模型本身没有移动，完整部署步骤仍保留。

更新日期：2026-11-27。

**现行入口**：观察导入、独立DXF、照片汇总、像素计算和最终44项已接通；批处理、汇总、shell聚类及候选导出已有6单元隔离验证。第七章统一使用当前入口；旧提取、台账和辅助工具已[归档](../历史归档/space-feature-extractor/2026-11-27_Skill结构整理/归档说明.md)，不再列为部署步骤。完整命令与限制见[提取与验收](references/44项完整提取与验收.md)，有限样本通过不代表全库或现场准确性验收。

本文件沿用原版的十章结构，说明从零准备环境、配置模型、运行案例、检查结果及换电脑复用的方法。主要面向Windows与macOS，Linux可参考通用命令。

**使用约定**：

- 下文以包含`SKILL.md`的Skill仓库为工作目录。在毕业论文项目中，对应`代码与工具/space-feature-extractor/`，无需保持当前电脑的用户名或盘符。
- 第一次使用按第七章顺序执行；工作电脑已有环境时，先看第八章，优先复用已有解释器与模型。
- 在毕业论文项目内使用时，以项目根`AGENTS.md`的专用环境约定为准：`.venv/`及`models/`位于毕业论文根目录；不要在Skill子目录再建第二套环境。下文Skill根目录中的环境／模型位置示例适用于独立使用本仓库。
- 本文根据现有脚本整理操作方法；依赖清单尚未锁定为跨平台验证版本，工作电脑的最终路径和可用版本以单例运行结果为准。
- Skill交付到候选`prototype_parameters.json`；之后由研究者与Codex讨论建模方案。Blender属于后续任务，不是本Skill的安装依赖。

| 查阅目的 | 位置 |
| --- | --- |
| 了解工具、模型及依赖 | 第一至六章 |
| 从零部署并首次运行 | 第七章 |
| 复用工作电脑已有环境 | 第八章 |
| 处理报错与判断是否部署完成 | 第九、十章 |
| 查看已有模型调用辅助工具配置 | 文末附录 |
| 查看字段规范与真实输出 | [输出文件与格式规范](references/输出文件与格式规范.md) |

## 一、工具范围与部署总览

### 1.1 完整处理链

```text
平面PNG＋分图层DXF＋全部人视图
    ↓ 多模态模型理解
llm_understanding.json
    ↓ 独立DXF复核＋OpenCV＋Mask2Former，不回写观察
44项features.json＋来源记录＋过程数据及复核图
    ↓ 聚类分析
成员归属＋簇心＋评价结果
    ↓ 候选参数导出
prototype_parameters.json＋成员统计＋资料引用＋待确认项
    ↓ Skill交付结束
研究者与Codex确认建模方案
```

| 环节 | 执行者／脚本 | 所需资源 | 主要输出 |
| --- | --- | --- | --- |
| 多模态空间理解（内部阶段A视觉） | 可用多模态模型，按共享模板实际读取图像 | 图像理解能力、JSON保存能力；具体运行条件由所用环境准备 | `llm_understanding.json` |
| DXF几何（独立模块） | `dxf_parser.py` → `dxf_geometry.py` | 经核对的DXF、`ezdxf`、`shapely`、`jsonschema` | 新版另存`dxf_geometry.json`，不改写理解JSON；旧融合仅限`--legacy` |
| 新版单元计算 | `run_features.py`调用`photo_summary.py`和`photo_pixels.py` | OpenCV、scikit-learn、PyTorch、Transformers、本地Mask2Former | 44项特征、来源及复核图 |
| 聚类与评价 | `cluster_spaces.py` | 聚类依赖、已检查的成员特征及标准输入目录 | 成员归属、簇心、评价与图表 |
| 候选参数整理 | `export_prototypes.py` | Python标准库、jsonschema、Git、同轮shell结果与成员来源 | 候选参数及索引 |

A／B是Skill内部步骤，与论文的“阶段一／阶段二”不同。最终单元特征共44项，包含案例标识；来源元数据另存，不增加业务字段。

### 1.2 根据任务准备环境

| 这次要做什么 | 必须准备 |
| --- | --- |
| 从原始图像提取特征并聚类、导出 | Python、Git、全部依赖、可用多模态模型、本地分割模型、输入资料 |
| 只用既有特征重新聚类 | Python、聚类依赖、对应input、单元来源／过程记录及同版`features_all.json`；无需重跑视觉模型 |
| 只导出已有shell结果的候选参数 | Python、jsonschema、Git、聚类三份数据文件、同批数据集、成员特征与来源资料；无需加载视觉模型 |

## 二、前置环境

### 2.1 Python与Git

| 工具 | 准备方式 | 检查 |
| --- | --- | --- |
| Python | 建议使用3.10—3.12的独立环境；从[Python官网](https://www.python.org/downloads/)安装，或复用已有可用环境 | `python --version` |
| Git | 从[Git官网](https://git-scm.com/downloads)安装，用于取得代码、版本管理及导出来源记录 | `git --version` |

Windows安装Python时确认解释器已加入PATH；若`python`不可用，可尝试`py -3.12`。macOS可使用`python3`。以下`python`均指所选环境的解释器，不要求系统默认Python与其相同。

不把Python 3.8列为全脚本兼容版本；其他版本若已经跑通可继续保留，并记录其依赖版本，不必为了文档更换现有环境。

### 2.2 新建或复用虚拟环境

**毕业论文项目内使用**：在包含`AGENTS.md`的毕业论文根目录创建`.venv`，从该环境解释器安装及运行Skill；工作目录随后可切换到Skill根目录。macOS／Linux解释器为项目根`.venv/bin/python`，Windows为项目根`.venv/Scripts/python.exe`。模型保存到项目根`models/`，按第四章设置实际绝对路径；下载时同步设置`HF_HOME`为项目根`models/huggingface-cache/`。本项目不使用全局包环境，旧外部环境先作为迁移参考。

本项目的macOS／Linux环境可在Skill根目录执行：

```bash
source scripts/project_env.sh
python -c "import sys, os; print(sys.executable); print(os.environ['M2F_MODEL_DIR'])"
```

该脚本支持bash／zsh，按自身位置定位毕业论文根目录，不写死用户名；激活项目`.venv`并设置模型、HuggingFace、PyTorch及绘图／pip缓存路径，仅影响当前终端。它默认启用离线模型加载；首次下载前按4.2清除离线变量。独立使用Skill或Windows环境仍按对应部署步骤配置，不调用这个毕业论文目录专用脚本。换电脑后需先在新位置重建虚拟环境。

**独立使用Skill**时，采用以下默认示例：

**新机器**：先进入Skill目录，再创建环境。

```bash
python -m venv .venv
```

按实际终端选择一种激活命令：

| 终端 | 激活命令 |
| --- | --- |
| macOS／Linux shell | `source .venv/bin/activate` |
| Windows PowerShell | `.venv\Scripts\Activate.ps1` |
| Windows cmd | `.venv\Scripts\activate.bat` |
| Windows Git Bash | `source .venv/Scripts/activate` |

激活后检查实际解释器及pip，不能只看终端前缀：

```bash
python -c "import sys; print(sys.executable); print(sys.prefix)"
python -m pip --version
```

**已有工作环境**：可直接激活原环境，或用其解释器完整路径运行脚本，无需新建`.venv`。查找方法见第八章。虚拟环境通常包含绝对路径，不建议跨电脑直接复制后使用。

### 2.3 网络与计算设备

| 用途 | 要求 |
| --- | --- |
| 安装Python包、取得代码 | 能访问所用软件源与Git服务 |
| 首次下载Mask2Former | 能访问模型仓库；模型已完整保存在本机时可离线加载 |
| 多模态空间理解 | 按当前模型环境准备；输出符合统一JSON约定即可 |
| 本地分割计算 | 可使用CUDA、Apple Silicon MPS或CPU；GPU不是必需条件 |

`run_features.py`及`batch_features.py`默认CPU，可用`--device`显式选择MPS／CUDA。跨设备一致性未验证，先用一个单元核对，不预设统一耗时。

## 三、Python依赖

### 3.1 完整依赖与用途

| 安装包 | 用途 | 主要使用位置 | 何时需要 |
| --- | --- | --- | --- |
| `ezdxf` | DXF坐标、图层与几何解析 | `dxf_parser.py` | 使用DXF时 |
| `shapely>=2.0,<3` | 面域、最小旋转矩形、裁剪和并集 | `dxf_geometry.py` | 新版DXF必需；本机验证2.2.0 |
| `numpy` | 数值与图像矩阵 | 几何、像素与聚类模块 | 多数计算任务 |
| `jsonschema` | 字段Schema及引用解析 | 观察、汇总、聚类与候选导出校验 | 现行流程必需 |
| `threadpoolctl` | 固定主色聚类线程配置 | `photo_pixels.py` | 像素分析 |
| `opencv-python-headless` | 主色及画面指标 | `photo_pixels.py` | 图像处理 |
| `Pillow` | 图像读写、绘图与字体渲染 | `photo_pixels.py` | 图像处理 |
| `torch` | 分割模型推理 | `photo_pixels.py` | 本地分割 |
| `torchvision` | 配套视觉运行依赖 | 本地视觉环境 | 本地分割 |
| `transformers` | Mask2Former及预处理器加载 | `photo_pixels.py` | 本地分割 |
| `huggingface-hub` | 模型快照下载与管理 | 首次模型准备 | 下载模型时 |
| `pandas` | 特征表与分类字段处理 | `cluster_spaces.py` | 聚类 |
| `scipy` | 层次聚类等计算 | `cluster_spaces.py` | 聚类 |
| `scikit-learn` | 标准化、编码、聚类、评价与降维 | 聚类与汇报 | 聚类／汇报 |
| `matplotlib` | 聚类图表 | 聚类与汇报 | 聚类／汇报 |

`llm_phase_a.py`使用标准库及`jsonschema`校验依赖；导入当前多模态模型的观察无需连接配置，可选生成调用另需可用连接。格式校验无需加载Mask2Former。

### 3.2 安装命令

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip check
```

唯一安装清单为[requirements.txt](requirements.txt)，文件内按几何／图像、本地视觉、聚类／汇报分类。它不包含宿主Agent、模型权重或Blender，也不是已验证的跨平台版本锁。

2026-11-24本机部署验证将`transformers`固定为`4.57.6`：实际测试的`5.24.0`加载本项目原始Mask2Former权重时出现缺失参数，不能作为合格加载。`4.57.6`严格检查的缺失、额外及形状不匹配键均为空，并已通过真实照片推理。原模型使用`.bin`权重，清单同时要求`torch>=2.6`以满足该加载器的安全检查；`torchvision`由安装器解析匹配版本。其余依赖的本机实际版本见10.3，不将该结果视为所有系统已验证。

| 任务范围 | 需要的Python包 |
| --- | --- |
| 几何及基础图像处理 | `numpy opencv-python-headless Pillow ezdxf 'shapely>=2.0,<3'`；新版DXF另需JSON校验组，可选复核图需matplotlib |
| 本地视觉分析 | 上述几何／图像包，加`torch torchvision transformers huggingface-hub` |
| 聚类与汇报 | `numpy pandas scipy scikit-learn matplotlib` |
| 仅候选参数导出 | Python标准库；另需Git，无需额外Python包 |

按需选择一个或多个包安装，例如仅做聚类：

```bash
python -m pip install numpy pandas scipy scikit-learn matplotlib
```

`pip install -r requirements.txt`会处理整份清单，不能按分类注释自动筛选。AI应根据任务和实际依赖选择所需包，pip负责解析它们的传递依赖。已满足约束的包通常直接复用；依赖约束变化或显式升级时可能调整版本，安装后执行`python -m pip check`。

### 3.3 PyTorch与设备适配

| 设备 | 安装与检查重点 |
| --- | --- |
| Apple Silicon macOS | 安装匹配的torch／torchvision，检查`torch.backends.mps.is_available()` |
| Windows／Linux NVIDIA | 按[PyTorch官方选择器](https://pytorch.org/get-started/locally/)选择匹配驱动的安装命令，检查CUDA |
| CPU | 使用系统支持的CPU环境，可完成计算，速度需实测 |

如需指定CUDA版本，先按官方命令安装配套torch／torchvision，再安装其余依赖。不要把历史CUDA下载地址作为所有机器的默认值。

```bash
python -c "import torch; print('torch:', torch.__version__); print('CUDA:', torch.cuda.is_available()); print('MPS:', torch.backends.mps.is_available())"
```

检测到设备不代表所有算子已经验证；单例推理仍是最终检查。

### 3.4 中文字体

字体是绘图所用的系统资源，不是额外的Pillow安装包。

| 系统 | 常见字体位置 |
| --- | --- |
| Windows | `C:\Windows\Fonts\msyh.ttc`、`simhei.ttf` |
| macOS | `/System/Library/Fonts/PingFang.ttc`、STHeiti系列 |
| Linux | 安装可用中文字体，例如Noto CJK，并确认实际字体路径 |

卡片脚本有字体候选路径；Matplotlib有自己的字体配置。出现方框或缺字时，分别检查卡片脚本与聚类／汇报脚本，不能只检查系统是否存在中文字体。

新版照片叠加图的中文图例由`photo_pixels.py`绘制，可设置`CJK_FONT_PATH`指向本机中文字体文件。找不到字体时记录`overlay_failed`并标记`partial_execution`，不静默生成缺字图；该配置不影响特征字段的计算公式。

## 四、本地分割模型

### 4.1 模型与位置

| 项目 | 说明 |
| --- | --- |
| 用途 | 人视图语义分割，生成可见要素占比与复核图 |
| 模型 | [facebook/mask2former-swin-tiny-ade-semantic](https://huggingface.co/facebook/mask2former-swin-tiny-ade-semantic) |
| 推荐下载目录 | `models/mask2former-swin-tiny-ade-semantic/`，也可复用其他磁盘的完整模型目录 |
| 必须内容 | 配置、图像预处理配置、权重及其依赖文件；目录存在不代表下载完整 |
| 路径变量 | `M2F_MODEL_DIR`，指向本机可被`from_pretrained`直接读取的目录 |
| Git同步 | `models/`已忽略；权重不随仓库上传，换电脑另行准备或复用 |

### 4.2 首次下载

先安装视觉依赖。下载时需要联网，清除当前终端可能已有的离线设置：

```bash
# macOS／Linux／Git Bash
unset HF_HUB_OFFLINE TRANSFORMERS_OFFLINE
```

```powershell
# Windows PowerShell
Remove-Item Env:HF_HUB_OFFLINE -ErrorAction SilentlyContinue
Remove-Item Env:TRANSFORMERS_OFFLINE -ErrorAction SilentlyContinue
```

在Skill目录下载完整快照：

```bash
python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='facebook/mask2former-swin-tiny-ade-semantic', local_dir='models/mask2former-swin-tiny-ade-semantic')"
```

如网络不可达，可使用当前环境可用的网络配置、模型镜像，或从已有机器复制完整快照。无需将第三方镜像设为所有机器的固定默认源。

### 4.3 配置路径与离线运行

模型下载完成后，在运行脚本的同一终端设置：

```bash
# macOS／Linux／Git Bash；在Skill根目录执行
export M2F_MODEL_DIR="$PWD/models/mask2former-swin-tiny-ade-semantic"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
```

```powershell
# Windows PowerShell；在Skill根目录执行
$env:M2F_MODEL_DIR = (Resolve-Path "models/mask2former-swin-tiny-ade-semantic").Path
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
```

使用已有模型时，将`M2F_MODEL_DIR`改为其真实绝对路径即可。以上变量只在当前终端会话有效；新开终端需重新设置，或在本机启动配置中保存。

项目终端通过`project_env.sh`设置模型与离线变量；单元和批量入口可用`--model-dir`或`M2F_MODEL_DIR`指定模型，缺省定位项目models目录。独立克隆时应显式指定本机模型位置，不依赖旧Windows路径。离线变量只针对本地模型，不规定多模态理解的调用方式。

### 4.4 加载检查与旧模型复用

```bash
python -c "import os; from transformers import AutoImageProcessor, Mask2FormerForUniversalSegmentation; p=os.environ['M2F_MODEL_DIR']; AutoImageProcessor.from_pretrained(p, local_files_only=True); Mask2FormerForUniversalSegmentation.from_pretrained(p, local_files_only=True); print('local model load OK')"
```

成功标准是出现`local model load OK`，而不仅是缓存目录存在。该命令不分析案例，但会加载模型占用内存。

从旧机器复制HuggingFace缓存时，要保留快照、权重实体及链接关系；若使用`snapshots/版本号/`目录，应指向该模型快照，而非整个缓存根目录。优先复用已有可加载目录，不要求所有电脑使用相同磁盘位置。

## 五、多模态模型与输出配置

### 5.1 输入与处理要求

| 项目 | 要求 |
| --- | --- |
| 输入 | 同一空间单元的平面图、全部人视图、可确认的尺度依据 |
| 处理 | 实际查看图像，识别空间用途、家具、色彩材质、可见环境及相关估计 |
| 格式依据 | [共享Prompt与JSON模板](references/llm_prompt_template.md) |
| 输出 | `output/{城市}/{项目}/{单元}/process_data/llm_understanding.json`；不回写input |
| 后续 | 复核独立DXF后，用`run_features.py`完成照片／像素计算与最终44项输出，保留原观察JSON |

主流程不按模型品牌或调用方式分支。使用当前可用的多模态模型，由执行者按模板保存JSON即可；只有路径或文件名而未读取图像，不算完成识别。

### 5.2 JSON检查与尺度依据

- 保持模板中的对象名、英文子字段、单位和数组结构，不另写自由文本替代。
- 新版未知值为`null`，保留`usable`／`unknown`／`needs_review`和依据；不把失败写为0或-1。净高逐图观察与后续3m兜底分开。
- DXF的单位、比例与图层需先核对。几何解析能提高计算一致性，但不会自动证明图纸与真实场地尺寸一致。
- 照片判读与家具尺度推估不等于实测，不预先承诺统一误差范围。
- 语法检查可使用`python -m json.tool "输出路径/llm_understanding.json"`；字段和识别质量仍需复核。

格式说明、历史样例及校验范围见[输出文件与格式规范](references/输出文件与格式规范.md)。新版保存入口强制执行Schema及可检查规则，还会核对本次单元身份和完整图像清单；不证明实际看图或估计准确。

### 5.3 现有辅助工具

仓库保留了可选调用脚本及配置模板，详细方法见[附录](#附录已有模型调用辅助工具)。它是已有实现之一，不是统一JSON流程的必选模型。

当前模型生成观察后，用`llm_phase_a.py --import-json`校验另存，无需再次调用模型。DXF按专页另存独立几何记录，再用`run_features.py`合并44项，不依赖旧编排。

## 六、脚本与依赖对应表

### 6.1 主流程脚本

以下路径均相对于Skill根目录，依赖按任务选择安装；不要求每次全量重装。

| 脚本 | 输入／作用 | 输出 | 主要依赖 |
| --- | --- | --- | --- |
| [llm_phase_a.py](scripts/llm_phase_a.py) | 模板准备、观察生成／导入及对应校验 | 原始观察JSON | 标准库、jsonschema；仅可选生成需连接 |
| [dxf_parser.py](scripts/dxf_parser.py)＋[dxf_geometry.py](scripts/dxf_geometry.py) | DXF发现、复核与计算 | 几何JSON | ezdxf、shapely、jsonschema；复核PNG另需matplotlib |
| [photo_summary.py](scripts/photo_summary.py) | 观察＋几何 | 12项子集及净高依据 | jsonschema、ezdxf、shapely |
| [photo_pixels.py](scripts/photo_pixels.py) | 人视图 | 18项子集、逐图指标和图片 | NumPy、OpenCV、Pillow、scikit-learn、threadpoolctl、PyTorch、Transformers、本地模型 |
| [run_features.py](scripts/run_features.py) | 观察＋已复核几何 | 44项、来源和过程数据 | 上述模块依赖、matplotlib |
| [batch_features.py](scripts/batch_features.py) | 显式批次清单 | 各单元、执行记录和汇总 | 同单元提取，共用一次模型加载 |
| [aggregate_features.py](scripts/aggregate_features.py) | 已有同版单元及来源 | 汇总JSON／CSV | 标准库、jsonschema，不加载模型 |
| [cluster_spaces.py](scripts/cluster_spaces.py) | 同批数据集 | 归属、簇心、评价与图表 | NumPy、pandas、scipy、scikit-learn、matplotlib、jsonschema |
| [export_prototypes.py](scripts/export_prototypes.py) | shell结果、数据集及成员来源 | 候选JSON与索引 | 标准库、jsonschema；Git用于版本来源 |

### 6.2 环境与校验

| 入口 | 用途 | 注意 |
| --- | --- | --- |
| [project_env.sh](scripts/project_env.sh) | 激活毕业论文项目环境、设置本机模型路径 | bash／zsh使用source；独立仓库和Windows按本文件配置 |
| [validate_contract.py](scripts/validate_contract.py) | 字段校验、字典人工视图同步 | 只校验时不写文件、不加载图像模型 |
| `python -B -m unittest discover -s tests -v` | 回归测试 | 不等于真实模型／现场量测验收 |

批量提取、聚类和候选导出分别显式执行；后续Blender建模不是Skill部署步骤。旧脚本和整理前说明只在归档中回查，不复制回主目录作为默认入口。

## 七、从零部署与首次运行

以下按“取得代码→准备环境→单例提取→聚类→候选参数”顺序执行。命令中的`1-示例项目/示例项目-01`必须替换为真实项目与单元名；多行命令以bash书写，PowerShell可合并为一行执行。

### 7.1 获取代码与资料

**前置条件**：Python与Git已安装。

若本机尚无仓库：

```bash
git clone https://github.com/everglowwwww/Space-Feature-Extractor.git
cd Space-Feature-Extractor
```

若已位于毕业论文项目中，直接进入`代码与工具/space-feature-extractor/`，无需再克隆一份。

```bash
git rev-parse --show-toplevel
git status --short
```

**成功标准**：当前目录包含`SKILL.md`、`scripts/`及所需安装清单。换电脑前确认所需本地修订已提交同步；未提交的文件不会随克隆出现。

自2026-12-01起，input素材与正式output纳入Git同步，包含已提交的108个单元结果及跨城市总表。克隆或拉取后核对`input/`、`output/`；另一台电脑尚未提交／推送的新资料不会自动出现。仓库外素材库、历史归档、虚拟环境、模型及真实配置仍需另行准备。

### 7.2 准备环境、依赖与模型

**执行操作**：

1. 按第二章激活已有环境，或新建`.venv`。
2. 按第三章安装完整依赖并执行`python -m pip check`。
3. 按第四章准备Mask2Former，设置模型路径并通过本地加载检查。
4. 确认当前多模态模型具备实际读图能力。

**成功标准**：解释器路径正确、所需包可导入、模型可加载。只复跑聚类或候选导出时，可按1.2跳过不需要的模型与依赖。

### 7.3 整理标准单元资料

```text
input/北京/BJ01-示例项目/示例项目-01/
├── plan.png
├── unit.dxf
├── photo_01.jpg
└── photo_02.jpg
```

| 资料 | 检查要求 |
| --- | --- |
| PNG与DXF | 同一完整单元；DXF需核对单位、比例、图层与净面域 |
| 人视图 | 完整提供同单元全部照片；只反映可见局部，不补平面几何或数量 |
| 单元标识 | 明确城市、项目、单元号，不依赖旧台账 |
| 保存位置 | input只保留单元平面、DXF及人视图；整体素材和AI源文件放项目素材库；观察、复核与结果统一写`output/{城市}/{项目}/{单元}/` |

当前完整入口要求独立DXF记录；未确认几何保持未知，不用旧PNG算法补造。目录及命名见[输入规范](references/输出文件与格式规范.md#2-输入目录与命名)。下列是命令模板，替换示例名、实际路径和批次；Windows可直接填写完整路径，或用PowerShell变量代替bash的`U=...`。

### 7.4 多模态理解与校验保存

实际读图前可用`--dry-run`准备身份、提示词与清单。当前多模态模型打开所有图像后按模板生成草稿，保存为`../../.venv/cache/space-feature-extractor/observations.draft.json`，再导入：

```bash
U=output/北京/BJ01-示例项目/示例项目-01
python scripts/llm_phase_a.py --case-dir "input/北京/BJ01-示例项目/示例项目-01" --name "北京-示例项目-01" --dry-run
python scripts/llm_phase_a.py --case-dir "input/北京/BJ01-示例项目/示例项目-01" --name "北京-示例项目-01" --import-json "../../.venv/cache/space-feature-extractor/observations.draft.json" --out "$U/process_data/llm_understanding.json"
```

导入不调用第二个模型，不需要连接配置；可选生成仍见附录。检查身份、完整照片对应、标签和Schema，保留原始依据。详细结构见[观察与保存](references/44项完整提取与验收.md#11-多模态观察与保存)。

### 7.5 单例特征提取与复核

先发现DXF候选，对照同版PNG确认单位、图层、净面域与对象，按模板保存`$U/process_data/dxf_review.json`，再计算：

```bash
python scripts/dxf_parser.py --dxf "input/北京/BJ01-示例项目/示例项目-01/unit.dxf" --dry-run
python scripts/dxf_parser.py --dxf "input/北京/BJ01-示例项目/示例项目-01/unit.dxf" --review "$U/process_data/dxf_review.json" --out "$U/process_data/dxf_geometry.json"
python scripts/run_features.py --understanding "$U/process_data/llm_understanding.json" --dxf-geometry "$U/process_data/dxf_geometry.json" --out "$U" --dry-run
python scripts/run_features.py --understanding "$U/process_data/llm_understanding.json" --dxf-geometry "$U/process_data/dxf_geometry.json" --out "$U"
```

`--dry-run`只预检，不加载分割模型或写结果。完整运行默认CPU、离线读取本地模型；按需要显式指定`--model-dir`和`--device`。

**成功标准**：单元根两份JSON，process_data中5份过程JSON，processed_images中DXF图及每张有效照片的analysis／overlay。最终恰好44键，来源状态合格，复核未知项及图像；44键不等于44项全部非空或实测准确。详细范围见[完整验收](references/44项完整提取与验收.md#5-验收与范围)。

准备目录只含观察、复核、几何3份JSON时可继续；已完成或失败结果不能覆盖，重跑前按项目归档约定保留旧结果再准备正式目录。中文表使用`--export-cn-csv`，调试遮罩使用`--debug-images`，默认不增加这些文件。语义像素比例不等于平面功能面积，照度估计不是实测。

### 7.6 批量处理

为每个待提取单元准备观察和独立几何，按[批次清单格式](references/44项完整提取与验收.md#6-批量提取与下游衔接)填写`batch_inputs.json`：

```bash
python scripts/batch_features.py --manifest output/北京/batch_inputs.json --out output/北京 --dry-run
python scripts/batch_features.py --manifest output/北京/batch_inputs.json --out output/北京
```

默认`--layout city`：城市目录只能有清单及对应项目／单元的准备树，不放草稿、日志或其他已完成结果。先预检全部单元，再串行共用模型；默认输出单元结果、`batch_summary.json`及`dataset/features_all.json`／CSV。只在全部合格后发布整批汇总。

**已有单元不重新提取**，直接另存汇总：

```bash
python scripts/aggregate_features.py --features-root output/北京 --out output/北京/dataset
```

检查执行状态、样本数、版本、来源哈希和未知原因；历史批次命令显式加`--layout legacy`。城市整合读取本城市，其他城市不混入。

### 7.7 聚类分析

前置条件是同版、已复核的汇总JSON及其来源文件。至少3个合格单元；只读取显式指定批次，不扫描历史output。

```bash
python scripts/cluster_spaces.py --mode shell --dataset output/北京/dataset/features_all.json --out output/北京/cluster
```

当前入口未指定`--k`时按轮廓系数选择候选簇数；所选字段缺失或待复核时默认拒绝。仅经确认允许排除时加`--missing exclude`，摘要保留名单与原因，不自动填零或均值。

结果位于`cluster/shell/`，包括成员CSV、簇心CSV、摘要JSON、机器结果JSON及评价图。核对样本、簇规模与类别解释；已有目录不覆盖。其他模式仍可按研究目的指定，但furnishing／function尚未实案验收，style含已移除字段时会拒绝，不能宣称所有模式已完成新版适配。旧固定汇报脚本已归档，不作为该步骤的后续命令。

### 7.8 候选原型参数导出与交付

同轮shell结果、数据集、成员特征和来源齐全后，显式接受矩形简化；不还原真实轮廓或自动设计开口：

```bash
python scripts/export_prototypes.py --cluster-dir output/北京/cluster/shell --features-root output/北京 --shape rectangle --validate-only
python scripts/export_prototypes.py --cluster-dir output/北京/cluster/shell --features-root output/北京 --shape rectangle --out output/北京/prototypes
```

输出目录必须尚不存在，产出`prototypes/index.json`及各`shell-编号/prototype_parameters.json`。核对成员统计、资料引用、假设与待确认项；保持`status=draft`及`ready_for_stage2=false`，交研究者与Codex讨论，不自动启动Blender。格式与限制见[候选接口](references/原型参数导出与阶段二衔接.md)。

## 八、系统差异与换电脑迁移

### 8.1 Windows／macOS速查

| 项目 | Windows | macOS |
| --- | --- | --- |
| Python入口 | `python`或`py -3.12` | `python3`，激活后可使用`python` |
| venv解释器 | `.venv\Scripts\python.exe` | `.venv/bin/python` |
| 激活 | PowerShell／cmd／Git Bash分别见2.2 | `source .venv/bin/activate` |
| 环境变量 | PowerShell用`$env:名称 = "值"` | shell用`export 名称="值"` |
| 计算设备 | CUDA可用时使用，否则CPU | Apple Silicon且MPS可用时使用，否则CPU |
| 路径 | 采用本机实际磁盘路径，含空格加引号 | 采用本机实际目录，含空格加引号 |

多行命令的bash续行符`\`不能直接用作PowerShell续行符；最简单的跨终端方式是将同一命令合并成一行。

### 8.2 查找并复用已有环境

先在原来能够运行项目的终端执行：

```bash
python -c "import sys; print(sys.executable); print(sys.prefix)"
python -m pip --version
```

| 查找内容 | 可用方法 |
| --- | --- |
| 当前命令位置 | Windows：`where.exe python`；macOS／Linux：`command -v python`、`command -v python3` |
| Conda环境 | 若已安装Conda，执行`conda env list` |
| venv目录 | 在旧项目和常用环境目录中查找`pyvenv.cfg`，确认对应解释器 |
| 模型目录 | 查看原终端的`M2F_MODEL_DIR`、旧启动命令、模型配置与权重所在目录 |

当前终端的解释器不一定就是旧项目原来使用的环境，需结合包导入与旧运行记录确认。工作电脑上的AI可协助定位，不要求事先记住路径。

### 8.3 迁移步骤与保存内容

```text
新目录取得已同步项目
    ↓
对照旧项目，定位已有解释器、模型与资料
    ↓
复用环境，补齐本机路径与配置
    ↓
单例验证 → 聚类／导出验证
    ↓
确认后使用新目录
```

| 内容 | 如何处理 |
| --- | --- |
| 代码、说明、已选定资料与结果 | 按仓库实际跟踪内容同步，保持项目内相对目录关系 |
| 虚拟环境 | 同一电脑优先原地复用；必须搬迁或跨系统时，按依赖重建 |
| 模型权重 | 原地复用或复制完整模型，更新`M2F_MODEL_DIR` |
| 本机连接配置／真实密钥 | 本机保留，按实际环境准备，不上传真实配置 |
| 参数中的参考资料路径 | 核对相对目录关系，搬迁资料时同步更新引用 |
| 新增input／output | 随仓库显式提交和推送；拉取后核对素材、单元JSON、过程记录、图片和整合表均已取得 |

换电脑不只是修改模型路径，还要确认解释器、数据位置、配置和资料引用。迁移时先保留旧目录，完成验证后再自行决定是否清理。

目标机器跑通后，可记录其包版本供后续排查：

```bash
python -m pip freeze > environment.local.txt
```

该文件已默认忽略，不是项目的跨平台版本锁；模型位置和解释器路径可按本机需要另行记录，避免将敏感配置混入版本清单。

## 九、常见问题排查

| 现象 | 检查与处理 |
| --- | --- |
| Python／Git命令不存在 | 检查安装与PATH；Windows尝试`py`，macOS尝试`python3`；安装后重新打开终端 |
| 激活环境失败 | 对照2.2选择当前终端命令；也可直接使用虚拟环境解释器完整路径执行脚本 |
| 安装成功但仍提示缺包 | 对比`sys.executable`与`python -m pip --version`，确认安装和运行使用同一环境 |
| torch／torchvision导入报错 | 检查二者版本、Python架构和设备安装方式；按官方命令安装配套版本 |
| 模型无法下载 | 确认安装视觉依赖、网络可达，并在首次下载前清除离线变量；也可复用完整模型目录 |
| 模型本地加载失败 | 检查`M2F_MODEL_DIR`是否指向实际模型快照、文件是否完整、链接是否有效；执行4.4检查 |
| 阶段B耗时很长 | 查看卡在下载／加载还是推理；核对设备与内存、图片数量及离线配置，不将所有慢速都归因于联网 |
| 理解JSON全为未知或解析失败 | 检查模型是否真实获得图像、输出是否完整、是否遵循模板；具体模型参数按所用环境处理 |
| 尺度异常／没有DXF | 检查单位、比例、图层、净面域和独立复核记录；当前完整入口需要DXF记录，无DXF不能用照片补造几何 |
| 未发现单元／没有照片 | 核对清单的`source_unit`、城市／项目／单元层级、`plan.png`及`photo_*.jpg`实际格式 |
| 修改资料后结果没有更新 | 现行入口不覆盖完成或失败结果；重新核验观察与DXF，按项目归档约定保留旧结果后重算，不使用旧`--force`命令 |
| 聚类缺文件／字段或样本不足 | 核对显式`--dataset`中的版本、来源及所选字段，至少3个合格单元；缺失默认拒绝，允许排除须显式指定 |
| 候选导出一致性检查失败 | 聚类结果可能与成员特征不属同一轮；对照原文件与批次修正，不用手填簇心绕过校验 |
| 中文图表方框／图例失败 | 检查Matplotlib中文字体；照片图例可设`CJK_FONT_PATH`，缺字体或overlay失败不能视为整轮成功 |
| 路径含空格／中文时报错 | 路径加引号，核对当前工作目录和终端语法；无需默认把所有资料改成英文路径 |
| 新电脑克隆后缺资料 | 检查源电脑的input／output是否实际提交并推送、目标电脑是否拉取到对应提交；仓库外素材库及历史归档另行同步 |

## 十、部署验收清单

按本次使用范围检查；仅聚类／仅导出任务可跳过不适用的视觉项。

### 10.1 环境检查

```bash
python -c "import sys; print(sys.executable)"
python -m pip check
python -c "import ezdxf, shapely, numpy, cv2, PIL; print('geometry/image imports OK')"
python -c "import torch, torchvision, transformers; print('vision imports OK')"
python -c "import pandas, scipy, sklearn, matplotlib; print('clustering imports OK')"
```

- [ ] Python、Git和当前工作目录正确。
- [ ] 安装与运行使用同一个解释器，所需依赖可导入。
- [ ] 需要阶段B时，本地模型已通过4.4加载检查。
- [ ] 工作电脑的模型路径已显式配置，不依赖历史默认路径。

### 10.2 数据与流程检查

- [ ] 标准input目录、单元命名和人视图格式符合入口要求。
- [ ] 多模态模型实际读图，理解JSON已保存并核对。
- [ ] DXF单位、比例、图层与净面域已复核，独立几何记录与同单元对应，未改写原观察。
- [ ] 一个单元的特征和复核图已生成并人工检查。
- [ ] 批量日志、失败记录与实际输出已核对。
- [ ] 聚类成员、簇心和评价属于本轮有效样本。
- [ ] 候选参数通过一致性检查，保留待确认项与资料引用。
- [ ] 交付停在候选参数，后续建模另行讨论。

以上清单按每台机器分别验收；本机结果见下节，不代替其他电脑的运行检查。

### 10.3 本机部署记录（2026-11-24）

本机为macOS arm64，复用毕业论文根`.venv`的Python 3.12.14。12项直接依赖均可从项目环境导入，`pip check`通过；Mask2Former固定来源版本为`c8cf1b5e823aee214d937d0d001c1850ba44ef6a`，已完成离线加载与MPS推理。图像处理器显式使用`use_fast=False`；聚类及汇报脚本补充了macOS／Linux中文字体候选。

| 验证项 | 结果与范围 |
| --- | --- |
| 单例提取 | 北京盈科中心-05，DXF、PNG及2张人视图；复用已有理解JSON，输出旧版完整57键及复核图 |
| 聚类 | 读取既有30单元特征，shell模式3簇，轮廓系数约0.467；输出到独立测试目录 |
| 候选导出 | 由测试聚类结果生成3份候选参数包；未执行Blender |
| 图面检查 | 分割叠加图非空、中文图例可见；修复后聚类图中文正常，运行日志无缺字警告 |
| 原文件保护 | 输入、原单例输出及30份既有特征共43个文件的校验值未变 |

部署记录原位于`output/_environment/2026-11-24/`，现见[归档中的环境记录](../历史归档/space-feature-extractor/2026-11-27_正式处理前输出归档/output/_environment/2026-11-24/)：`environment-check.json`保存环境及严格加载结果，`requirements-macos-arm64-py312.snapshot.txt`保存当时安装版本，`model-download.json`保存模型来源及文件校验值，`smoke-test.json`保存测试范围；最终样例位于`smoke-verified/`。该目录是本机历史记录，不是环境或模型本身，不随Skill单独克隆。

**历史验证边界**：上述11月24日记录未重新开展多模态读图、验证连接或核定现场误差，仅是旧格式环境基线。现行44项及6单元下游链路的验证另见[整理核验](../历史归档/space-feature-extractor/2026-11-27_Skill结构整理/归档说明.md)，不能将不同批次范围混用；工作电脑仍需独立配置和验收。

## 附录：已有模型调用辅助工具

本节仅供已有接入环境使用。仓库保留`scripts/llm_phase_a.py`，默认读取`config/deepseek.json`；具体模型由本机可用环境决定，主流程仍使用统一JSON接口。

### A.1 配置文件

模板：[config/deepseek.example.json](config/deepseek.example.json)。需要使用辅助工具且本机尚无真实配置时，将模板复制为`config/deepseek.json`并填写连接信息；已有配置直接保留。

| 配置项 | 说明 |
| --- | --- |
| `api_key`、`base_url` | 本机可用连接的认证与地址；真实配置不上传Git |
| `model` | 账号实际可用、支持图像输入的模型标识；占位值不能直接运行 |
| `temperature`、`max_tokens`、`timeout_s`、`max_retries` | 根据模型支持情况与输出长度设置，不将历史取值作为通用要求 |
| `image_detail`、`thinking_disabled`、`reasoning_effort` | 与服务及模型实现有关，使用前核对兼容性 |

宿主Agent自身的模型设置由其环境管理，无需为了生成同格式JSON而照搬本脚本配置或历史客户端路径。

### A.2 调用与检查

仅选择已有连接生成路线时执行以下命令；脚本要求新的output路径，不存在默认写回input的行为：

```bash
python scripts/llm_phase_a.py --case-dir "input/1-示例项目/示例项目-01" --out "output/_validation/新批次/llm_understanding.json" --name "示例市-示例项目-01"
```

该命令会调用配置中的模型；使用前确认资料、配置及预期输出。与导入路线使用相同的保存校验；新版可另行计算独立DXF记录，但不继续旧融合／阶段B。

- `--ping`仅发送文本请求，不证明模型能读图。
- `--dry-run`打印完整提示词与输入清单，不读配置、不调用模型、不写文件；执行者仍须实际打开图像。
- `--import-json`导入当前模型的观察，不读连接配置、不调用第二个模型；保存前核对全部输入照片、身份及规则。
- 旧编排已经归档；观察导入后按第七章运行独立DXF和44项入口。

脚本或依赖发生变化时，应同步修订对应章节、安装清单与验收步骤。
