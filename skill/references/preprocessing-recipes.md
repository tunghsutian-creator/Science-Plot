# 从仪器原件计算指标

`sciplot_raw_inspect` 和 `sciplot_table_inspect` 可用 `sources` 列 1–8 个相对路径看摘要。各文件、各页分开核对，勿混用读数。遇截断或需试绑，改用 `source` 和具体 `sheet`。异常行只是原文证据，先确认处理办法。

已有逐件数值可直接用[单表统计](figure-authoring.md)，无需运行下面的脚本。需要外部计算时，只读所需实验小节和公共段。完整保留原件、单位、状态码和处理依据。

- 用 sciplot_raw_inspect 逐文件查原件，登记原件、脚本和所有输出。每种指标的逐件数值只绑定一次 replicates，保留试样号，单位写入列头。未证实断裂时，注明韧性积分只到实测末点，不把末点称作断裂点。
- 单调拉伸比较先看代表曲线和全体试样的积分韧性 Toughness (MJ m⁻³)。根据试验依据，另选强度 Tensile strength、初始拉伸模量或断裂伸长率。泡孔优先比较独立试样的平均等效孔径分布与体积泡孔密度。同一视场内的对象不能当作独立试样。
- DSC 核对程序、单向温区和放热方向。比较结晶峰时取完整稳定降温段，常用默认单图尺寸和 `waterfall={}` 错开展示并在基线旁标样品。流变和热分析保留 Status。TruStrain、Dy_auto、AR+ 为控制或量程状态。用 table_inspect 核实 instrument_status，WMa 等警告与控制码分开，未知码查仪器说明。
- 松弛保存有符号全程。比较单阶跃衰减速率时，另制平台归一化对比图，核实原点与显示截止规则，见下文。

## 可选的统计旁证

以下例子演示怎样同时保存外部计算和复核证据。把公共段和一个实验段依次存为 scripts/process.py，在课题根目录用 Python 和 NumPy 2 执行。按实际仪器和试样修改示例参数，用空的 prepared/ 接收输出。

示例中每个 raw/S*.csv 对应 Batch 的一根试样。多组独立计算。用 [register](study-workflow.md#外部计算证据) 登记 inputs 和 outputs，原件 ID 为去后缀的文件名，脚本 ID 为 process。只需画图时绑定 -values.csv 即可。需复核外部汇总时可同时传 summary 和 replicates。
```python
import csv, json, hashlib
from pathlib import Path
import numpy as np
script, out = Path(__file__), Path("prepared")
specimens, inputs, excluded = sorted(Path("raw").glob("S*.csv")), {}, []
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def require(ok):
    if not ok: raise ValueError("复核列、窗口、单位、采集顺序与试样")
def read(p, header):
    raw = p.read_bytes()
    lines = raw.decode("utf-8-sig").splitlines()
    require(len(lines)>1 and lines[0] == header and all(row.strip() for row in lines))
    a = np.loadtxt(lines[1:], delimiter=",", comments=None, ndmin=2)
    require(a.shape[1] == len(header.split(",")) and np.isfinite(a).all())
    inputs[p.stem] = dict(raw_id=p.stem, path=p.as_posix(), sha256=hashlib.sha256(raw).hexdigest())
    return a.T
def table(name, header, rows):
    path = out / (name + ".csv")
    with path.open("x", newline="") as f: csv.writer(f).writerows([header.split(","), *rows])
    return path
def write_derivation(name, unit, values, title, window=None, **parameters):
    n, v = len(values), list(values.values())
    require(n >= 2 and np.isfinite(v).all())
    mean, sd = float(np.mean(v)), float(np.std(v, ddof=1))
    stats = dict(sample_id="Batch", n=n, mean=mean, sd=sd, sem=sd/n**0.5, error_definition="SD")
    path = table(name, f"Sample,Mean ({unit}),SD ({unit}),n", [["Batch", mean, sd, n]])
    table(name+"-values", f"Sample,Specimen,Value ({unit})", (["Batch", k, v] for k,v in values.items()))
    rows = [dict(sample_id="Batch", specimen_id=k, value=float(v), included=True) for k,v in values.items()]
    if window:
        for r in rows: r["window"] = dict(x_min=window[0], x_max=window[1], x_unit=window[2])
    data = dict(schema_version=1, quantity=name, unit=unit, script_id=script.stem, script_sha256=sha(script),
                output_sha256=sha(path), raw_inputs=list(inputs.values()), method=dict(title=title, parameters=parameters),
                specimens=rows, excluded=excluded, summaries=[stats])
    with path.with_suffix(".derivation.json").open("x") as f: json.dump(data, f, allow_nan=False)
```
## 拉伸或压缩
单调加载至断裂，已调零且末点为断裂点。按实际量程选线性段并核验。原表若已是应力应变，直接令 x=strain_pct/100、y=stress_MPa。压缩两通道均负用 sign=−1。无实测密度令 rho=None。每组按中位韧性选最近实测曲线，标明试样号，各配方共轴对比，全部试样及排除理由进入统计证据，勿逐根拆图。
```python
L, A, rho, sign = 10., 2., 1., 1
require(min(L,A)>0 and (rho is None or rho>0) and sign in (-1,1))
work, modulus, strength, end = {}, {}, {}, {}
for p in specimens:
    d, force, slip = read(p, "mm,N,slip")
    require(np.isin(slip, [0,1]).all())
    if slip.any():
        excluded.append(dict(sample_id="Batch", specimen_id=p.stem, reason="grip slip"))
        continue
    x, y = sign*d/L, sign*force/A
    linear = (x >= 0) & (x <= .01)
    require(np.all(np.diff(x)>0) and linear.sum() >= 3 and x[0] == 0)
    table(p.stem+"-curve", "Strain (%),Stress (MPa)", zip(x*100, y))
    work[p.stem], strength[p.stem], end[p.stem] = np.trapezoid(y,x), max(y), 100*x[-1]
    modulus[p.stem] = np.polyfit(x[linear], y[linear], 1)[0]
require(len(work)>=2)
median = np.median(list(work.values()))
params = dict(length_mm=L,area_mm2=A,sign=sign,representative=min(work,key=lambda s:abs(work[s]-median)))
write_derivation("Toughness","MJ m⁻³",work,"Trapezoids, MPa × (%/100) = MJ m⁻³",**params)
if rho: write_derivation("Specific toughness","J/g",{s:u/rho for s,u in work.items()},"MJ m⁻³ / (g cm⁻³) = J g⁻¹",density_g_cm3=rho,**params)
write_derivation("Strength","MPa",strength,"Maximum stress",**params)
write_derivation("Break strain","%",end,"Strain at rupture × 100",**params)
write_derivation("Tensile modulus","MPa",modulus,"Linear slope",(0,1,"%"),**params)
```
## DSC
先看 domain_window_hint 分离平衡与折返段，limits.x 聚焦相变。示例 −1 为首降温，2 为二次升温。仪器确认放热向下，图上注明 Exo down。恒速扫描，积分区间两端须有实测点。熔融焓按总样品质量计，无冷结晶时按聚合物质量分数 w 折算。
```python
rate, w, h0 = 10., .8, 200.
require(rate>0 and 0<w<=1 and h0>0)
tc, tm, heat, xc = {}, {}, {}, {}
for p in specimens:
    stage, t, q = read(p, "stage,degC,W_g")
    for step, peaks in [(-1,tc),(2,tm)]:
        mask = (stage == step) & (t >= 100) & (t <= 140)
        require(np.all(np.diff(np.flatnonzero(mask))==1))
        x, y = t[mask], q[mask]
        require(len(x)>=3 and min(x)==100 and max(x)==140 and np.all(step*np.diff(x)>0))
        y = y - (y[0]+(y[-1]-y[0])*(x-x[0])/(x[-1]-x[0]))
        require(max(step*y)>0 and (step*y == max(step*y)).sum()==1)
        peaks[p.stem] = x[np.argmax(step*y)]
        table(p.stem+("-cool" if step<0 else "-heat"), "Temperature (°C),Heat flow (W/g)", zip(x,y))
        if step == 2:
            heat[p.stem] = np.trapezoid(y,x)*60/rate
            xc[p.stem] = 100*heat[p.stem]/(w*h0)
for name, unit, values in [("Tc","°C",tc),("Tm","°C",tm),("Fusion enthalpy","J/g",heat),("Crystallinity","%",xc)]:
    write_derivation(name, unit, values, "Linear baseline, peak or integral", (100,140,"°C"), stage=-1 if name=="Tc" else 2, exotherm='down', rate_K_min=rate, w=w, H0_J_g=h0)
```
## 流变与 DMA
每根配一份频扫 raw/freq-S1.csv。温扫中用实测损耗角正切最大值对应温度报告 Tg，峰在边界或不唯一须复核。
```python
tg = {}
for p in specimens:
    f, gp, gpp = read(p.with_name("freq-"+p.name), "Hz,Gp_Pa,Gpp_Pa")
    t, ep, epp = read(p, "degC,Ep_MPa,Epp_MPa")
    require(min(f)>0 and min(ep)>0 and np.all(np.diff(t)>0))
    loss = epp/ep
    require(0 < loss.argmax() < len(t)-1 and (loss==loss.max()).sum()==1)
    tg[p.stem] = t[loss.argmax()]
    table(p.stem+"-frequency", "Angular frequency (rad/s),Gp (Pa),Gpp (Pa)", zip(2*np.pi*f,gp,gpp))
    table(p.stem+"-dma", "Temperature (°C),tan delta", zip(t,loss))
write_derivation("Tg", "°C", tg, "Temperature at max(Epp/Ep)")
```
## XPS、Raman 或 FTIR 分峰
外部拟合已完成。下例为 XPS，Raman 或 FTIR 换用对应横轴与单位。分峰均已扣基线，宽表按 data、baseline、fit、fit_component、fit_component 绑定。保留原始轴方向。长表按能量、角色、分峰名和强度逐列展开，每个能量点对应五行。
```python
fraction, second = {}, {}
for p in specimens:
    x, y, base, fit, a, b = read(p, "eV,data,baseline,fit,A,B")
    require(np.all(np.diff(x)>0) or np.all(np.diff(x)<0))
    require(np.allclose(fit,base+a+b) and min(a)>=0 and min(b)>=0)
    aa, ab = (abs(np.trapezoid(v,x)) for v in (a,b))
    require(aa+ab>0)
    fraction[p.stem], second[p.stem] = 100*aa/(aa+ab), 100*ab/(aa+ab)
    table(p.stem+"-fit", "Binding energy (eV),Intensity (a.u.),baseline,fit,A,B", zip(x,y,base,fit,a,b))
for state, values in [("A",fraction),("B",second)]:
    write_derivation(state+" area fraction", "%", values, "100 × component area / total peak area", component=state)
```
## 电化学
每根另配 raw/eis-S1.csv。每圈只有一段连续负电流放电，时间以秒计，活性物质量以克计。选同一圈跨试样汇总。仪器若已输出负虚部则不要再次取反。
```python
mass, selected, capacity = .01, 2, {}
for p in specimens:
    cycle, t, current, v = read(p, "cycle,s,mA,V")
    require(mass>0 and selected in cycle and np.all(np.diff(cycle)>=0) and np.all(cycle==cycle.astype(int)))
    rows = []
    for c in np.unique(cycle):
        idx = np.flatnonzero((cycle==c) & (current<0))
        require(len(idx)>=2 and np.all(np.diff(idx)==1) and np.all(np.diff(t[idx])>0))
        q = -np.trapezoid(current[idx],t[idx])/(3600*mass)
        rows.append([int(c), q])
        if c==selected: capacity[p.stem] = q
    table(p.stem+"-gcd", "cycle,Time (s),Current (mA),Voltage (V)", zip(cycle.astype(int),t,current,v))
    table(p.stem+"-cycles", "Cycle number,Specific capacity (mAh/g)", rows)
    f, re, im = read(p.with_name("eis-"+p.name), "Hz,Re_ohm,Im_ohm")
    require(min(f)>0)
    table(p.stem+"-eis", "Frequency (Hz),Z' (ohm),-Z'' (ohm)", zip(f,re,-im))
write_derivation("Specific capacity", "mAh/g", capacity, "Discharge integral", cycle=selected, mass_g=mass)
```
## 显微泡孔或颗粒
每个独立试样用一张有标定且计数完整的视场，逐孔记录面积 A (µm²)。多个视场先按试样合并计数和视场面积，勿把孔数当 n。直径分布用箱线与试样点表示，按每个独立试样的平均直径计算箱线摘要，保留逐孔明细。仅有 A 也须换算等效圆直径。示例视场面积和实心、发泡密度改用实测值，未知项填 None。三维估算仅用于适用该模型的泡孔。
```python
frame, solid, foam = 1e6, 1., .25
diam, areal, volume = {}, {}, {}
for p in specimens:
    a, = read(p,"Area_um2")
    require(min(a)>0)
    d = 2*np.sqrt(a/np.pi)
    table(p.stem+"-diameters","Area (µm²),Diameter (µm)",zip(a,d))
    diam[p.stem] = d.mean()
    if frame is not None:
        require(frame>0)
        areal[p.stem] = len(a)/(frame*1e-8)
        if None not in (solid,foam):
            require(min(solid,foam)>0)
            volume[p.stem] = areal[p.stem]**1.5*solid/foam
write_derivation("Cell diameter","µm",diam,"Mean of 2 sqrt(A/π), A in µm²")
if areal: write_derivation("Area density","cells cm⁻²",areal,"n/(frame_um2 × 1e-8)",frame_um2=frame)
if volume: write_derivation("Cell density","cells cm⁻³",volume,"(n/A_cm2)^1.5 × ρs/ρf",frame_um2=frame,rho_s=solid,rho_f=foam)
```
## 阶跃应变松弛
先保留原始时间和有符号读数。按作者指定口径处理，不擅自平滑或选点。在清楚标出加载、有效性和单一恒定应变平台的衰减实验中，若目标是跨样品对比，建议把各自平台起始峰值作为参考，按下例提交待审归一化曲线。用正 Δt 对数横轴和线性比值纵轴，首个有效非正值只在显示表记一个零点并结束，原件和追踪表保留带符号全程。说明这些选择，请作者确认。若平台、通道、反向载荷或截止依据不明，先核对原图并询问作者。

应力比用应力参考值，模量比用模量参考值，不借用其他体系的时刻。下例演示单阶跃松弛模量的相对衰减，目标应变示例 1%，容差 0.02 个百分点。valid 按仪器说明映射为 1 有效、0 无效。取首次连续三点达平台中的模量峰值为 t₀、G₀，核对加载及过冲。若无应变通道，仅可用已逐行确认状态有效的 decay.csv 及 review.csv 给出参考实测时刻和依据。
```python
series, ref, initial, trace, quant, display = {}, {}, {}, [], [], []
target, tol = 1., .02
for p in specimens:
    t,e,g,valid = read(p,"s,strain_pct,Pa,valid")
    require(np.isin(valid,[0,1]).all() and e[0]<target-tol)
    plateau = (abs(e-target)<=tol) & (valid==1)
    k = next((i for i in range(len(t)-2) if plateau[i:i+3].all()),None)
    require(k is not None)
    j = k+int(np.argmax(g[k:k+3]))
    ref[p.stem] = (t[j],"plateau peak")
    series[p.stem] = [(a,b,v,i,v==1) for i,(a,b,v) in enumerate(zip(t,g,valid),2)]
if not specimens:
    def rows(name, header):
        with Path("raw",name+".csv").open(encoding="utf-8-sig",newline="") as f:
            reader=csv.reader(f)
            require(next(reader)==header.split(","))
            return list(reader)
    refs = rows("review","Sample,t0_s,Basis")
    ref = {s:(float(t),b) for s,t,b in refs if s.strip() and b.strip()}
    for i,(s,t,g,status) in enumerate(rows("decay","Sample,s,Pa,Status"),2):
        series.setdefault(s,[]).append((float(t),float(g),status,i,True))
    require(series and len(ref)==len(refs) and ref.keys()==series.keys())
for s, a in series.items():
    t0,basis = ref[s]
    require(np.isfinite([r[:2] for r in a]).all() and all(u[0]<v[0] for u,v in zip(a,a[1:])))
    g0, = [g for t,g,_,_,ok in a if ok and t==t0 and g>0]
    initial[s], cut = g0, False
    require(any(t>t0 and ok for t,_,_,_,ok in a))
    for t,g,status,i,ok in a:
        why = "after_zero_cutoff" if cut else "invalid" if not ok else "loading" if t<t0 else "reference" if t==t0 else "zero_endpoint" if g<=0 else "measured"
        trace.append([s,i,t,g,status,t0,g0,basis,why])
        if cut or not ok or t<=t0: continue
        cut = g<=0
        quant.append([s,t-t0,g/g0,i])
        display.append([s,t-t0,0 if cut else g/g0,why])
table("trace","Sample,RawRow,s,Pa,Status,t0_s,G0_Pa,Basis,Reason",trace)
table("quantitative","Sample,Time (s),G(t)/G(t₀) (1),RawRow",quant)
table("display","Sample,Time (s),G(t)/G(t₀) (1),Role",display)
if len(specimens)>=2: write_derivation("Initial modulus","Pa",initial,"G0 at plateau peak. Δt=t−t0>0, G/G0. Stop at first valid G≤0.",reference=ref,target_pct=target,tolerance_pct=tol)
```
登记原件、脚本、trace 和全部输出，按试样核对端点。在横轴标明 Δt (s)，对数时间仅用正值。本例经确认的归一化衰减对比图用 display，在线性纵轴上于首个有效非正值的实测时刻记一个零点并截止。注明这是显示截止，不能据此推断过零原因。quantitative 单独保留带符号的端点用于定量核查，trace 中 after_zero_cutoff 保留后续原始正负值。真实平台或反向载荷另行分析，不能人为截断。

## .derivation.json

- 记录 schema_version=1、quantity、unit、script_id、script_sha256、raw_inputs、method、specimens、excluded 和 summaries。未报单位写 unit_unreported=true 和空字符串 unit。
- 每件给 sample_id、specimen_id、value、included。剔除给 reason。按纳入试样核对 n、mean、sd、sem。点柱或箱体查试样卡。
- 发现 derivation_stale 或 upstream_drift 时核源、重算和重新登记。statistics_pending 独立复核并留存方法。
