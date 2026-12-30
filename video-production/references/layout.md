# 版式测量与复核

先按[商业版式设计](visual.md)选定对齐方式、必读区和本项目阈值。只检查相关项。数字来自委托或本次设计目标。未取到实际字形时，纸面预排与正式证据分开。只有文本工具时，可按[版式工作表](../assets/visual-brief.md)手算并记录证据。以下命令从技能目录运行。

## 1. 先验一个版面，再验每种状态

复制[版式计划](../assets/layout-plan.json)。这是相机卡片模拟数据。先运行第一行看结果，第二行可在本地文件上按第 2 节测量。

~~~sh
python3 -B scripts/layout.py assets/layout-plan.json
python3 -B scripts/layout.py my-plan.json --media card.png
~~~

第一行只验填入的坐标。示例的规格行比标题短，左缘均为 660，净距 70，预览约 23.33。按钮留白为 45、28、45、28。换长文案把 label 右边改成 1080，字形跑出容器，结果应为 FAIL。勿改安装目录内的模板。每个项目先删除示例专用的数值和模拟依据，再按委托逐项填回。

- 每个画布、文件各一份。size 为显示宽、高。layouts 中每种文案、裁切或关键状态单独命名，例如 start、peak、hold、last。提前在 expected_layouts 列出本文件应检的名称。缺少某一状态会单独列为 NOT_CHECKED。跨文件换价、换语言和横竖版各自绑定本版，不能复用同一帧的数值。
- 每项给出 frame（从 0 起，静图填 0）和 basis（版本、观测方法、目标出处）。width 是终端预览宽度。框为最终显示像素整数 [左,上,右,下)，下界和右界不计入。safe 为新增内容可用区域。protect 顺序对应 protected-1、protected-2 等，可框主体或平台控件。不规则主体可拆为多段小框，注明局限。阴影、透明留边与可见轮廓分开。text 填所有可见行的 box。确认有最低预览字高才填 min_px。缺框填 null，保留待验。
- buttons 每项指定完整底形 box 和唯一的文字 label。内边距 padding 顺序为左、上、右、下。min_pad 可设四边下限，max_offset 可设中心允许偏差 [横,纵]。offset 表示字形中心减容器中心，向右、下为正。center_shift 给出回到几何中心的位移。负留白表示文字越出底形。图标与文字组合时，把可见组合外框作为 label，内部字高、圆角处和光学平衡另验。
- groups 将若干已命名图层的最小外接矩形作为整组参考。gaps 按 from 到 to 测量 x 向右或 y 向下的轴向净距，min 为目标下限。负数表示投影重叠或顺序相反。shortfall 表示缺多少空间。整组与主体用框测量，斜边或错落结构要回原图分段核。容不下先算剩余空间，勿直接把整组推过安全线。
- align 用 left、right、top、bottom、cx、cy 指定对齐边或中轴。items 为待查对象。to 填固定坐标，或另一图层、组的名称，取其同名边或轴。tolerance 为允许的绝对偏差。逐项返回 offset 与建议平移 shift。移动组后复测所有相关图层，不叠加组与子项的位移。
- 除 min_px、preview_px、preview_padding、glyph_px 的预览换算外，阈值、偏差和修正量均用原画布像素。安全区、已声明的最低字高、文字越出容器、独立图层与保护区相交均属硬检查。只登记互相需要避让的图层，允许遮叠的装饰不算保护区。buttons 的留白与中心容差、gaps、align 默认 level 为 guide，仅记 advice。只有已确认的硬性约束设为 required。设计建议仍需实看和说明取舍。

## 2. 从局部原帧提取可见框

适用于已知区域、能用颜色分开的单个目标。先看原帧确定范围和阈值。取景框要留余量且排除邻近物。深底取外框，浅字在底形内部另取小框，避开外部亮背景。需要本地 FFmpeg 和 FFprobe。单独运行[取框工具](../scripts/inkbox.py)或将同一行参数填进计划。

~~~sh
python3 -B scripts/inkbox.py card.png --frame 0 --roi plate 640 550 1070 690 g dark 110 --roi ink 694 578 1016 660 g light 190
~~~

下例为模拟参数。将此字段加入一个 layout，buttons.cta.box 改为 "@plate"，text.label.box 改为 "@ink"。指定 --media 时每个布局都要有 probe。每条 probe 都要用 @名称 关联实际框。其他手填框仍按标注计算。每行依次为自定名、左上右下、通道 r/g/b/gray、dark 或 light、0–255 阈值。提取严格小于或大于阈值的像素。建议对照邻近阈值和原画面复核轮廓。

~~~json
"probe": [
  ["plate", 640, 550, 1070, 690, "g", "dark", 110],
  ["ink", 694, 578, 1016, 660, "g", "light", 190]
]
~~~

同一状态内仅解码一帧，结果保留文件摘要、帧号、选区、像素数与边界。无命中、触边或选区有透明像素时保持待验。复杂底纹、噪点、多物体、反光和渐变会干扰测量。回到原尺寸检查像素归属，必要时以实际合成图层和人工复测替换，不用阈值搜索凑结果。工具不能认字、判断按钮是否真能点击、预测审美或证明可读时长。

## 3. 从版式到交付

对真实视频，把 layouts 和 expected_layouts 放进[取证计划](../assets/proof-plan.json)，用[实帧取证](execution.md)第 2 节的 proof.py 执行。画幅由文件读取，去掉独立计划的 size。保留正确的帧数和帧率，删去示例字段。进场、动效最大外扩、回稳、末帧用实值分别检查。连续显示时间另用 coverage、regions 及实际观看核实。旧四字段版式仍可验标注，不能替代补充的状态检查。

硬失败记 issues，先修正并复测。advice 不直接阻断交付，逐片摘要 layout_advice 会带到整单结果。缺状态、缺观测、无法确定的像素记 unchecked，视频报告同步列入 review_regions。退出码 0 表示所列几何检查通过，1 表示失败或待查，2 表示输入或运行错误。不得用脚本成功替代内容验收。

需逐一落实的状态，在整单 order.json 对应影片增加 `"required_layouts":["peak","hold","last"]`，并在 required 中列 layout。程序检查同名证据。缺可用自动证据时，逐个补入 checks 的 verify.layout.状态名，写实际量取方式、实帧、四边值和结论。未验项保留待审，硬失败不可用人工通过覆盖。静态附件按清单、extras 和版式工作表独立验收，不能把独立几何报告冒充视频 proof.json。
