# 建图语法与图元
本页的分图对象放进 [Study 提案](study-workflow.md) 的 figures。只用已核验的表、原始单位和样品身份。具体字段以本机 `sciplot_rules_catalog` 为准。先按 query 找图种，再按 rule_id 取契约。任一入口都生成 FigureSpec v4。 扫描全部文件后先建 paper.samples 配方字典，统一名称与顺序。新建明确绑定 sample_id，首次出现按主题分配色形，后续乱序与分批仍继承。仅归一空白，不猜测别名。
- 每种配方和条件用全部平行试样统计 mean ± SD。外部脚本附 .derivation.json 和排除理由。按中位韧性或最近均值选一条带试样号的实测曲线，配方同轴对比，避免逐根拆图。完整力学曲线须给韧性、模量、强度、断裂应变。单孔面积换等效圆直径，有视场和密度再算泡孔密度。粒径、孔径等分布用箱线图叠加观测点，同一视场的对象不能当作独立试样。松弛先保留原图。收到 relaxation_review 时，询问是否需要归一化、平滑或选点、首个有效读数 ≤0 时截止。应力比与模量比分开，按同一试样同一通道确认分母、参考时刻或区间与 Δt 原点。见[外部脚本](preprocessing-recipes.md)。
- 默认单图 60 × 55 mm，方便三列排入 180 mm。至少六簇分组柱或全景谱确需时才用 85–120 mm。拉伸、弯曲、压缩、松弛、热分析、光谱、衍射和色谱等连续轨迹默认纯实线，交叉也保持纯线。流变和 DMA 频扫、温扫默认 point_line，默认标记 3.8 pt。常规离散段不超过 20 点且同系列间距足够时保留全部标记，密集段按物理弧长抽稀并优先标出显著峰谷。仅按明确要求覆盖规则的 marks。同实验、同量纲且量程相近的图可用 scale_groups。看到 scale_group_compression 时核对有效高度，必要时解除共轴。
## 选规则与读表
无参调用 `sciplot_rules_catalog` 可查看领域概览。传 domain 查包，query 支持 Raman、XPS、NMR、EIS、CV、GCD 和 BET 等关键词。XPS、NMR 横轴降序，Nyquist 的阻抗单位一致且固定等比例。循环加卸载、循环伏安、充放电和吸脱附表保留行序，series 或 mappings 可指定 cycle 和 branch 列，分支间不连线。相对压力必须在 0 到 1 之间。
用户明确要求安装实验室包时才用 `sciplot_domain_save`。传入 domain，含唯一 domain_id、quantities 和 rules。只为新物理量指定 label、内置 dimension 和规范 unit。表头已识别的量沿用 rules_catalog 中的 ID（如 Stress 用 stress），不要另起同义 ID。规则指定 x、y，网格另给 z。保存后不可覆盖，先确认全部标识。文件保存在 `~/.sciplot/domains/`，使用过的包按 SHA-256 随工程冻结。
- 有专用测量规则时使用它。例如拉伸用 tensile_curve，广角衍射用 xrd_pattern。ordinary_xy 适合一般二维测量。物理量有歧义时核实试验类型。应力不能靠改标签换成另一种应力，频率与角频率须先换算。
- 数值列给唯一表头或从零开始的列号。表头可附括号单位，Excel 明确 sheet。需要时指定 x_unit、y_unit、unit_row 和 sample_row。按本体或已激活领域包声明单位，不填 source units、unknown 等占位词。普通 XY、分类和统计图保留通用量名。按 table_inspect 的 unit_candidates 核实质量、应力、模量、强度、韧性、长度、比热容等歧义量的单位。拉伸斜率用 Tensile modulus。按 unresolved_units 核实表头缺失的单位，包括 inferred_default。源表确未报告时，保留真实受控量名（如 Density），在普通 XY、分类或统计绑定上设 unit_unreported=true（响应轴），分轴用 x_unit_unreported 或 y_unit_unreported。不得同时指定单位或填 (1)。核对回执 reason=unreported，提案注明待核。单位转换要同时处理区间和统计，保留脚本。
- series 中每条曲线可有独立 source、x、y、label、sample_id。简写 series 用 label 标出代表试样号，specimen_id 用于显式绑定和复测表。额外 low、high 是绝对上下界，连续区间可用 interval_style=band。扫描曲线先核对各轴范围。频扫等响应全为正且跨多个数量级时，线性轴会挤压低值和异常点。若规则允许，给分图加 `{"y_scale":"log"}` 并预检低值区的可读性。要显示零或负值时用线性轴，不能为取对数删点或改值。遇 post_failure_zero_tail 或 boundary_zero_jump，核对 turn、band_entry 或 endpoint、neighbor（index 从 0 起，row 从 1 起含表头）。确认后按 series_x_limits 逐条登记显示表，披露范围，保留全程和倒轴。共轴 suggested_x_limits 取并集，只改 limits.x 会隐去观测。
- 实测层与拟合层显式区分。拟合线用 series_role=fit，分峰用 fit_component，基线用 baseline。单独提供的离散标注层可用 flagged 或 masked。外部脚本整理仪器数据时，逐行状态码随实测序列原样保留，禁止拆出标记行另建一条曲线或跨过它们连线。Status 列自动识别，非标准列名给 quality_flag 指定列。预检核对 display_gaps，按分图 quality_notes 在图注中说明空心点或浅虚线对应的仪器状态码。保持断点和测量顺序。不要从列名、颜色或峰数猜角色。
- DSC / TGA 先看 domain_window_hint。按仪器程序在外部表选取完整单向扫描阶段，保留去除平衡、折返的依据。多样品热流曲线重叠时用 waterfall={} 比较峰位，保留原始幅值。需要限定温区时先在外部表选段，避免只用 limits.x 隐去观测。DSC 根据仪器注明 Exo down / Exo up，可给 exotherm="down" 或 "up"，也可用轴标题或角标。偏移 DSC 的 offset_heat_flow 需另绑同单位未平移 Heat flow 观测列 raw_y。核对正负方向、常量平移和端点，无法验证时停下源数据导出。
```json
{"name":"Fig1a","rule_id":"tensile_curve","source":"prepared/strain.csv","x":"Strain (%)","y":"Tensile stress (MPa)","sample_id":"A","panel_size":"90x55"}
```
具名表在 paper.tables 中声明路径和读取方式。records 布局按 Sample 和可选 Condition、Component 选择行，paired 布局按配对列。显式 paper.samples 给 color、marker，可选 label。新稿优先选用整篇内置 palette，给出样品 ID 即可继承色形。自定配色时将色值按样品顺序一并登记为论文色板，避免 off_palette_color。使用默认配色时可省略整个样品表。全稿复用 ID，区分样品与试样。
例如长表表头为 Sample、Angular frequency (rad/s)、G′ (Pa)、G″ (Pa)。省略 samples 时按首次出现继承主题色形，局部覆盖放在分图 samples。用量 ID、列名或零基列号选列。下例两图的样品、色形和顺序一致，拼版共用首图图例。独立交付时各自开图例。
```json
{"op":"propose","kind":"create","paper":{"tables":{"sweep":{"source":"prepared/sweep.csv","layout":"records"}}},"figures":[{"name":"Fig1a","rule_id":"rheology_frequency_sweep","table":"sweep","x":"omega","y":"g1","marks":"point_line","panel_size":"90x55","legend":{"columns":2}},{"name":"Fig1b","rule_id":"rheology_frequency_sweep","table":"sweep","x":1,"y":"G″ (Pa)","marks":"point_line","panel_size":"90x55","legend":false}]}
```
多指标只对所选列检验单位，无量纲列用 (1) 或显式 y_unit="1"，轴标题不印 (1)。保留 G(t)/G(t₀) 等函数参数。顶层可给 limits、x_label、y_label 和 legend 对象（visible、location、columns、frame_visible）。优先用内置色板。实测曲线默认实线，切换色板不改变实测线型。只有作者明确要求时才通过图层 line_style 指定虚线。拟合、基线和异常段保留各自线型。soft_warnings 分列色觉模拟和灰度印刷建议，供作者审图。不要为消除提示自行加点或改线型。平滑展示线不能冒充实测点。
记录表统计用 Statistic 列给出 value、mean、sd，review_with 指向同样品同条件的代表曲线。分类柱图和箱线图需有可核对的汇总数据。多条件图明确样品和条件次序。雷达图使用 performance_radar 时列出各物理轴的 name、unit、direction、scale_min、scale_max，缺测不能补零或强行闭合。
## 规格、领域与局部操作
paper.journal 可选 house、nature、wiley、acs、elsevier。先按目标栏宽选规格，再选 v5 样式。投稿前核对目标期刊当前指南。内置领域为 general、mechanics、rheology_dma、thermal、spectroscopy_scattering、cellular_spatial、electrochemistry_porosity。实验室包按摘要随工程冻结。
用 `aspect:"equal"` 保证直角坐标每单位等长，轨迹保留分支顺序。adjust 中 set 可改 placement.box_mm、limits 或样式。已有曲线用 add_view 的 view={id,zoom:{view,x,y,callout},placement:{parent_view,box}} 直接复用冻结数据。用 data_box.x/y 给放大域，view_relative_box.box 给父视图相对位置，box_mm 是整图毫米框。结构操作有 add_binding、add_view、remove_view、add_layer、remove_layer、add_decoration、update_decoration、remove_decoration。检查 modified、preserved 和非空的 unexpected_drift，工作台从完整审定记录读取 highlight_boxes_mm。拼版后从工程导出分层 SVG 或 PDF，改图回到 Study 提案。
## 组合视图
堆叠柱用 categorical 等分类规则，视图给 `"stack_bars":{"enabled":true,"ribbons":true,"composition_100":true,"segment_labels":"auto"}`。多视图每个组分独立绑定相同的 x 和单列 y，按堆叠顺序列出绑定 ID。仅在无 views 的顶层宽表可给 y 列数组或 series。records 表用 Component 与可选 components 顺序。只接受同单位非负值。百分比由外部算好，每组须在 99.85–100.15%。总误差范围用末组分的绝对 low/high 列。
复杂图查 multi_view。用 bindings、views 和 panel_size 声明图，省略顶层 rule_id。主视图统一用 id=main（含仅有一张分类柱图时），让试样卡与编辑地址跨图稳定。每个绑定有独立 ID，给 source 或已核验的 table，二选一。实测曲线和散点在绑定上显式写 sample_id，单点也要从原表或用户说明核对样品名。图层 ID、text 和 label 不登记样品。只有原始试样身份明确时再给 specimen_id，不能把点数当成独立重复数。按编号画散点时，按源表或文件名的明确文本标签分系列，保留原编号、颜色、形状和图例。未标注单列，核对每个编号只出现一次，不按数值高低或编号区间猜组。
同一数据在不同视图复用 ID。普通规则视图写 rule_id 和 bindings 数组。专用规则优先沿用识别出的轴标题和单位，避免用缩写替代物理量。普通视图 legend 仅传布尔值，zoom 视图省略 legend。自由图层在 bindings 中给 source，x 和 y 列只写在 layers 各项的 mappings 中。视图级可设 x_scale、y_scale（linear 或 log）、x_label、y_label 和 limits，axes 只管轴的呈现和方向。显式 ID 以字母开头，只用字母、数字、下划线、连字符，最多 31 个字符。
```json
{"name":"Fig2a","panel_size":"120x55","bindings":{"signal":{"source":"prepared/signal.csv","x":0,"y":1}},
  "views":[{"id":"main","rule_id":"ordinary_xy","bindings":["signal"],"marks":"line"},
    {"id":"detail","zoom":{"view":"main","x":[1,2],"y":[2,3]},"placement":{"parent_view":"main","anchor":"auto","size_mm":[32,18],"margins_mm":[9,2,3,6]},
     "axis_layout":{"x":{"label_visible":false},"y":{"label_visible":false}}}]}
```
- 格子用 placement.row、column，均从零起算。grid 可设 row_weights、column_weights、gap_x_mm、gap_y_mm。stack.share 取 x 或 y，weights 控制净绘图区比例。axis_break 在一个视图内指明 axis、range 和可选 weights。
- 内嵌相对父图净绘图区，非直角坐标相对整格。选 parent_view 加 box、box_mm 或 size_mm 之一。size_mm 可配 anchor（top-right、top-left、bottom-right、bottom-left 或 auto）和 padding_mm。margins_mm 依次为左、上、右、下。自动位置以原生测量结果为准，检查最终预览与净距。
- `"share_scales":[{"axis":"x","views":["map","top"],"align":true}]` 对齐净轴框。相同物理量、单位、方向与范围方可共轴。热图与边际图共用空间轴，连续色阶可指定相同 color_scale_id。
- 原位伴随曲线在视图给 orientation=vertical，原表 x 自变量沿纸面 y，响应 y 及 low/high 沿纸面 x，可设 axes.x.direction=descending。与热图按 y 共享并对齐，单位须一致。
- 单列分类点图和柱图按横轴类别匹配 paper.samples 的 ID，继承颜色和点形。未匹配的类别仍需确认身份。同图 samples 可设 legend_label、category_label、color、bar_fill。显式颜色优先，其余继承 paper.samples 或主题色板。shared_legend 在 anchor_view 指定角落 location 或占用独立 cell，order 每个样品恰好一次。
- paper_config.palette 可传 2–16 个 #RRGGBB 或分类色板 refined_bright_8、nature_npg、science_aaas、acs_vivid、wiley_clean、lancet_clinical、paired_10、warm_cool_6、control_first_bright、tol_bright、okabe_ito。有序色板 control_plus_cobalt、control_plus_crimson、macromolecules_ordered 首项为对照，viridis_discrete_7 逐级变亮。按实际顺序传入系列。显式图层色优先，其次样品色，均随工程冻结。场色板另用 field_palette。
- axes 或 axis_layout 可整体或逐轴写 tick_direction=in/out、grid_lines=true。折线用 interpolation=linear/step-pre/step-post/step-mid，area_fill=true 或 {"baseline":"axis_min","opacity":0.18}，也可指定基线 0。只变显示几何。zoom.callout 用 box 框选、corners 加双引线，默认 none。放大视图沿用父图色条，省略 colorbar_visible。
- container 控制 background 与 frame_sides。axis_layout 逐轴管 visible、label_visible、ticks_visible、tick_labels_visible。隐藏类别时保证共享图例完整同序。单视图 5–10 条曲线的图例默认按实测净距择优排一列或两列。可设 legend_columns="auto" 或用 1、2、3 固定列数。自动择位用 legend_location="inside-best"，手动定位用 top-right、top-left、top-center、bottom-right、bottom-left、top、bottom、left、right。用 limits 给升序端点，ticks 给刻度，下降方向单独声明。
- 物理顶轴 coupled_x 只换算主 X，transform 可选 arrhenius_celsius、arrhenius_kelvin（1000/T 或 1/T，K⁻¹）、scattering_d_spacing、photon_energy_ev、wavenumber_wavelength_um、affine（给 scale、offset、label）。ticks 用顶轴单位，调整目标 axis:main:top。先预检上下轴的标签净距。双刻度密集时按实测结果拓宽，避免裁掉端点。Use two stacked views sharing the x axis (stack.share='x') instead of dual y-axes.
- 分类簇图用 categorical 加 marks=grouped_bars、grouped_boxes 或 grouped_points。可用宽表 y 列数组、多 series、多个绑定或长表 x、condition、y。统计绑定两表都用 condition 选列，按列值分组，省略 conditions。簇图上方有括号与图例时，避免居中重叠。优先让上限自动留白，手动给 limits.y 时要同时容纳最高误差棒、括号与图例。括号 x1、x2 可写样品名、["样品","条件"] 或 "样品:条件"。
- 区间用 marks=span_bar 和 low、high，endpoint_labels=auto。绑定只给 source、x、low、high，量与单位写入视图 y_label。哑铃用 dumbbell 和 before、after，可加 arrow=true 和 delta_labels=auto。棒棒糖用 lollipop 和 y、base（默认 0）。这些图与普通、簇状或堆叠柱可设 orientation=horizontal_bars。
## 连续物理量
- ordinary_xy 的 marks=point、组合图 scatter 或原语 point 的 mappings 可绑 color、size。色条用 field_palette、color_range、color_scale_id、colorbar_visible，跨图同步用 paper_config.color_groups。size 须非负，面积按 size_domain 线性映射到 size_range_pt 两端直径的面积，直径两端均须大于 0，通常省略该项。size_zero_based 只控制数据域，size_ticks 标定图例。
- marks=line 用 parameter 列分线，或 cycle 配 color_by=cycle。宽表可用含参数数值的 y 列数组，或在 series 中逐项给 color_value，同时给视图 color_quantity、color_unit 及响应量 y_quantity、y_unit。单条轨迹改绑逐行 color。正值可设 color_scale=log。
- marks=quiver 用 x、y、dx、dy，vector_scale 指每单位分量对应的坐标增量。直接给终点时换成 x1、y1。两种方式都可加实测 color 和 vector_key，例如 {"length":10,"label":"10 mm/s","location":"top-right"}。保持两坐标轴单位相同。
## 统计与原始观测
ordinary_xy 权衡图用 marks=point，或给 errorbar 图层的 mappings 绑定 x、y 和两轴误差。每轴可选绝对界 x_low、x_high 或非负半宽 x_err，纵轴同理。x_error_definition、y_error_definition 各选 SD、SEM、min_max、explicit_bounds。单有误差列不能认定 n。
联合复测用单个具名绑定。给 x_quantity、x_unit、x_summary、x_replicates，再给对应的 y_ 四项。两维各按下方 summary 和 replicates 示例选列，可共享文件。按样品、条件和组分核验各自 n、均值及 SD 或 SEM。连续 color、size 可选 X 汇总表的附加列。
分类点与复测点可设 point_dodge=none、beeswarm 或 beeswarm_right。按标记外径和净框毫米排点，过密时压缩横向步长。外部 boxes 按样品 ID 逐一写入 whisker_low、q1、median、q3、whisker_high 数值，不传列号。复测与 boxes 可直接用 half_box_beeswarm。raincloud_distribution 另接外部 density 表，列为 sample_id、value、density，derived.inputs 指向复测绑定。轮廓只用于显示。
识别截图画法后用 sciplot_rules_catalog 的 archetype 或 query 查列与模板。按实际数据替换示例列、摘要、放大范围与插图位置。
克隆插图更换量纲或标题时，先核对纵向标题能否放入插图高度。按需一起增大 placement.size_mm、margins_mm 和主图高度。分类插图优先保留样品名，省略重复类别轴标题（axis_layout.x.label_visible=false）。留足左、下边距，若已有同序共享图例可同时隐藏重复的类别刻度。用一个绑定连接 summary 和 replicates。指定 quantity、unit、order。summary 绑定 sample_id、mean、n 及 sd 或 sem，replicates 绑定 sample_id、specimen_id、value。复测必须能核对样本量、均值及相应的样本 SD 或 SEM，试样 ID 唯一。紧区间平行试样汇总默认只画柱＋误差棒，省略 projection 即可。无论 n 多少都保留 replicates，供 .derivation.json 验算、柱子溯源卡与 Source Data.xlsx 使用。仅当用户明确要求在柱上叠散点时开启 projection.points。非负均值和复测的对称下误差跨零时，自动零基线将下帽截在零处，回执 nonnegative_error_clipped 保留原下界。误差下界低于零不代表负实测。非负量不必为露出下帽专门扩负轴，有符号读数、同尺对比或用户指定时可保留合理负轴。
```json
{"name":"Fig2b","panel_size":"90x55","bindings":{"strength":{"quantity":"Strength","unit":"MPa","order":["A","B"],"summary":{"source":"prepared/summary.csv","sample_id":0,"mean":1,"sd":2,"n":3},
    "replicates":{"source":"prepared/raw.csv","sample_id":0,"specimen_id":1,"value":2}}},
  "views":[{"id":"main","rule_id":"categorical","bindings":["strength"]}]}
```
非负复本中任一组 mean − SD < 0 或 n ≥ 3 且 mean > 0、SD/mean > 0.5，预检和提案会给出 skewed_nonnegative_dispersion 与触发组。它只提示离散，不能推断偏态。此时、有明确双峰或长尾证据、或需展示分布时，优先建议箱线＋实测点。用户要求摘要时保留柱图，注明误差定义。没有复本或外部五数时不猜分位数。在统计绑定中与 summary、replicates 并列提供 boxes，每组含 mean、whisker_low、q1、median、q3、whisker_high。按同一批观测在外部计算分位数，保留须线定义。视图设 `projection={"bar":false,"errorbar":false,"box":true,"points":true}`。新图的 marks=grouped_boxes 和 projection.box=true 默认叠加与箱框同色的 2.4 pt 观测点。新图大样本组或纵向压扁的密集箱体优先把点分到箱体两侧，保留逐点纵值与规格，中位线和须线最后绘制。显式 point_dodge 保留指定排法。若四分位与中位线在实尺下过近，可另提同表局部放大，勿移动统计位置。显式设置 projection.points=false 可隐藏。换表时同时提交汇总与复测，外部箱线摘要随数据一起重新核验。Source Data.xlsx 保留试样观测，同一数据的缩放不重复。各独立视图并排，块间空列。检查表头、试样数、单位、边界值与缺失值。
## 空间图、分面和独立标尺
先从 sciplot_rules_catalog 概览读取画法 ID，未知名称用 query 搜索，再按原样传 archetype 查短模板。按实际原表改列，保持量纲。
- scatter_3d、line_3d、waterfall_3d、bar_3d 和 surface_3d 以 x、y、z 绑定物理列。相机 camera、box_aspect 可选。散点可映射 color、size，wall_projections 的 xy、xz、yz、drop_lines 均为布尔开关。瀑布谱按 y 分组，各组 x 有序。color_by="y" 可配 field_palette。
- surface_3d 输入完整矩形网格。floor_contour={"enabled":true} 可选 levels。另附 points={"source":"prepared/samples.csv","x":0,"y":1,"z":2,"drop_lines":"floor"}，垂线也可落到 surface。所有曲面高度均由外部给出。
- energy_pathway 宽表用 x 指步骤名，kind_column 指 state 或 ts，y 列数组为各路径。barriers 数组每项含 series（完整能量列表头）、from、to（步骤名）、text（含数值和单位时核对终态减初态）。取向角中心与强度用 orientation_rose 的 theta、r，角度范围由 coordinate={"kind":"polar","span_deg":360} 指定（也支持 180），默认按面积编码。
- matrix_plot 直接读首列和首行同序标名的完整方阵，长表才指定 row_var、col_var、value。triangle 可选 split、upper、lower、full，diagonal 选 labels、cells 或 none。split 自带上三角面积气泡、下三角反白数值和 coolwarm 双极色阶，无需另外设置 upper、lower 或 field_palette。按物理值设 color_range，相关性由外部计算。
- joint_plot 是分图顶层对象，main、top、right 分别绑定原始点、外部横轴汇总、外部纵轴汇总。边际表按物理量 x、计数或密度 y 绑定，标注 derived.inputs 和 method，右图自动旋转，密度填充用 area_fill=true。填充为纯色，透明度由主题限制，opacity 不得超过 0.45。
- facet_grid 模板给 ordinary_xy 分图加 facet，长表用 rows、cols 列名或 by 加 ncol。strip="bar" 显示条带，context_traces=true 加浅灰参照。mirror_plot 模板用顶层 mirror 对象，axis="y" 配 top、bottom，保持原始正值。普通图多段断轴用 axis_break={"axis":"y","ranges":[[1,2],[6,8]]}，跨轴用 axis_breaks 数组。
- alluvial_flow 用 source_node、target_node、value 列和可选阶段或分组列。中间节点默认严格守恒。node_labels 默认 value，也可用 percent。仅对已声明的开放流可设 allow_unbalanced_nodes。parallel_coordinates 的 axes 每项含 column、name 和 unit，按需提供 limits、scale、direction。highlight_samples 给样品名数组。多轴图建议沿用默认 180×100 mm，自动范围省略 limits。
- 局部冲突只对自动端点和未固定边距尝试有限的原生重测。已指定 limits、固定尺寸或 100% 堆叠遇到冲突时，先复查测量回执和锁定范围。
## 二维图元与视图装饰
- line、point、text 绑定 x、y，逐行文字再绑 text。bar、box 用明确的类别位置。band 需有 y_low 与 y_high。z_order 从低到高绘制，overlay_of 指向同视图下方可见层。
- 样式放在单个 mark 内，如 `{"binding_id":"points","mappings":{"x":0,"y":1},"marks":[{"type":"point","style":{"marker":"circle","marker_color":"#3568C0"}}]}`。新建图时线宽和点外径沿用整篇论文的样式。线条用 line_color，多边形用 fill_color、border_color。Ashby 对比用 star 或 hexagon，绑定设 series_role=literature 可附 reference 列，文献对照单列且不计入实验 n。包络顶点和性能比值均由外部脚本提供，polygon 绑定附 derived。绑定 text 列自动排点标，图层可用 `"point_labels":{"mode":"leader","font_size_pt":6}` 强制引线。Pin 的 label_row 从 0 起，调整 layer:main:lab.label_offsets.0 为 [右移,上移] 毫米。
- 线性或双对数等值辅助线用 `{"type":"iso_line","through":[1,10],"slope":1,"text":"E/ρ = 10 GPa cm³ g⁻¹","text_position":0.68}`。也可用 p1、p2 两点取代 through 与 slope。
- polygon 的 group_id 区分多边形，ring_id 区分外环和孔，order 排顶点。每组首环为外边界，余环为孔。单环和单组可省对应列，省略 order 时沿用行序。默认描边与填充同色，style.fill_opacity 默认 0.34，范围 0 至 0.45。
- segment 映射 x0、y0、x1、y1。arrow 可为 none、start、end、both，head_length_mm 和 head_width_mm 是毫米。布局坐标 space=layout 无量纲。
- waterfall 在同一线性 Y 轴上至少两条可见线。默认 labels="inside_baseline" 在框内平坦端上方直标，放不下回退框内图例。显式 right 预留右栏，inline 保留端点直标。offset_fraction、reverse 仅改变显示。
- contour 是 marks 条目。矩形网格绑定 x、y、z，三元网格绑定 a、b、c、z 并给 triangles 的零基顶点三元组。levels 为升序内部等值，color_range 覆盖实测范围，z_label 标明量与单位。每个视图给自己的色条留位。
- decorations 用数据坐标。region 标区间，rule 标参考值，annotation 给文字和可选箭头，bracket 标显著性。单图 reference_lines 采用同一套 rule 语义。括号文字和显著性由已复核结果提供。
```json
{"id":"field","layers":[{"binding_id":"grid","mappings":{"x":0,"y":1,"z":2},"marks":[{"type":"contour","levels":[1,2,3],"color_range":[0,4],"z_label":"Signal (V)"}]}]}
```
```json
{"decorations":[{"type":"region","axis":"x","range":[1,2]},
  {"type":"rule","axis":"y","value":0,"line_style":"dashed"},{"type":"annotation","text":"Peak","at":[3,4],"arrow_to":[2,3]},
  {"type":"bracket","x1":1,"x2":4,"y":8,"text":"***","tip_mm":1.1,"derived":{"inputs":["raw_stats"],"method":"Welch t-test","params":{"sides":2}}}
]}
```
- 参考卡设 series_role=reference，从实验试样与 Source Data 排除。reference_tracks（或 reference_sticks）在主谱下共享 X，给绑定 ID 数组或含 source、x、y、label 的对象数组。独立条码 marks 用 {"type":"stick","base":0}。峰标 decoration 用 type=peak_callout、id、x、text、target_layer 或显示 y、guide=tick/drop_dashed/arrow、offset_mm=[右移,上移]。先省略位移，使用默认 [0,3.5] mm 自动避让。错位谱的纵轴留白须包含叠加后的最高峰及文字高度，提交前用 measure=true 核对。按净距回执再调，不改峰位。从显示曲线拾取，按 decoration:main:峰标ID 微调。
## 特殊坐标与媒体
- coordinate.kind=ternary 绑定 a、b、c，三者同单位、非负且和为正。给三项 labels。polar 绑定 theta、r，给 unit=deg 或 rad、radius，跨缝连接需明确 wrap 方向。radar 绑定 spoke、value 和有序 axes，逐轴指定单位、量程和优劣方向。兼容的分量尺度用 coordinate.scale_id 关联。
- 在 assets 中声明 source、provenance 和可选 sha256。支持灰度或 RGB 的 PNG、JPEG、单页 TIFF，以及有 viewBox 的静态 SVG。手机 MPO JPEG 保留原件，按 EXIF 方向显示第 0 帧，按转正后的宽高选择画幅。避开外链、脚本、字体依赖和嵌套图像。
- 视图用 kind=media_view 和 asset_id，可给 width_mm 或 height_mm，按原比例排版。核对 effective_dpi，低于 300 dpi 需说明。实体标尺依赖 calibration 的 units_per_pixel、unit 与 evidence，不能从印刷 DPI 推算。
- 例如资产有 `"calibration":{"units_per_pixel":0.05,"unit":"µm","evidence":"Calibration record 1"}`，视图可放 `"scale_bar":{"length":10,"unit":"µm","at":[675,690],"color":"#ffffff"}`。锚点从定向后图像左上角算，SVG 使用 viewBox 单位。
## 派生结果复核
派生图层的 derived.inputs 写上游绑定 ID，method 写方法，params 写真实参数。用 visible=false 保留不直接展示的观测层。KDE、拟合、外部汇总和显著性结果要保留输入与输出证据。禁止把推导结果当成原始观测。
外部派生数据遇到 statistics_pending，先按 issues 定位变化，再复算并用一次 revise 更新上游和结果绑定。具名表 review_with 的独立复核按工作流分步进行。保留原输入 ID 和单位。仅在确已核对时，按返回的装饰 ID 显式确认方法和参数。下例适用于已有 main 视图且第一项装饰是该括号的情形。
```json
{"op":"propose","kind":"revise","panel":"Fig3a","prepared":{"bindings":{"raw_stats":{"source":"prepared/updated.csv"}},"derived":{"view:main:decoration:0":{"inputs":["raw_stats"],"method":"Welch t-test","params":{"sides":2}}}}}
```
## 图层简写
单个坐标系叠层可用 rule_id=composite_plot 和 layers。scatter、line、fit、polygon、bar、box、band、errorbar、contour 是数据层。region、rule、annotation、bracket 为装饰。inset 声明 x、y 放大范围。stack.facets[].layers 里的数字从 1 开始，仅计数据层。入口会将其转成相同的绑定和视图。需要多个独立坐标系、内嵌统计、共享图例或多条色条时，直接声明 views。
