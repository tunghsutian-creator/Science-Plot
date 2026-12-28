# 外部预处理与计算证据
在独立课题内把公共段和所需的一段顺序保存为 `scripts/process.py`，从课题根目录用 Python 和 NumPy 2 运行。SciPlot 只核验文件。按实测单位、仪器符号、窗口与试样尺寸修改示例参数。保留原件，输出到空的 prepared/，拒绝猜值或静默删点。
每个 raw/S*.csv 对应 Batch 的一根独立试样，首行必须与下列字段一致。辅助文件用同一试样编号。多样品各自分组计算，至少两个有效试样。用 [register](study-workflow.md#外部计算证据) 登记实际 inputs 和 outputs，原件 ID 取文件名去后缀，脚本 ID 取 process。每项汇总与同名 -values.csv 分别绑定 summary 和 replicates。
```python
import csv, json, hashlib
from pathlib import Path
import numpy as np
script, out = Path(__file__), Path("prepared")
specimens, inputs, excluded = sorted(Path("raw").glob("S*.csv")), {}, []
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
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
    with path.open("x", newline="") as f:
        csv.writer(f).writerows([header.split(","), *rows])
    return path
def write_derivation(name, unit, values, title, window=None, **parameters):
    n = len(values)
    require(n >= 2 and np.isfinite(list(values.values())).all())
    v = list(values.values())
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
单调加载，位移和力已调零。slip 为 0 或 1，1 表示夹具打滑。压缩若两通道均负，令 sign 为 −1。工程应变用无量纲值积分，MPa 相当于 J/cm³。线性段拟合须另验线性。
```python
L, A, rho, sign = 10., 2., 1., 1
require(min(L,A,rho)>0 and sign in (-1,1))
work, modulus = {}, {}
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
    work[p.stem] = np.trapezoid(y, x)/rho
    modulus[p.stem] = np.polyfit(x[linear], y[linear], 1)[0]
params = dict(length_mm=L, area_mm2=A, density_g_cm3=rho, sign=sign)
write_derivation("Specific toughness", "J/g", work, "Integral of engineering stress over strain / density", **params)
write_derivation("Modulus", "MPa", modulus, "Linear slope", (0, 1, "%"), **params)
```
## DSC
段号 −1 是首降温，2 为二次升温。吸热向上，恒速扫描，示例积分区间两端须有实测点。熔融焓按总样品质量计，无冷结晶时按聚合物质量分数 w 折算。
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
    write_derivation(name, unit, values, "Linear baseline, peak or integral", (100,140,"°C"), stage=-1 if name=="Tc" else 2, rate_K_min=rate, w=w, H0_J_g=h0)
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
    require((np.all(np.diff(x)>0) or np.all(np.diff(x)<0)) and np.allclose(fit,base+a+b))
    require(min(a)>=0 and min(b)>=0)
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

## 弛豫与衰减曲线的过零截止和分表
以下独立脚本只适用于已确认过零源于噪声底、且已人工核实有效段和参考时刻的实验。真实平台、反向载荷或未决状态不得套用。每行保留原始秒数、模量和状态码。review.csv 按样品给出 t0_s 和选择依据，例如阶跃结束后的首个稳定读数。WMa 等状态含义须核实并披露，不能据此自动删点。
在空 prepared/ 下运行外部 scripts/decay.py。trace 保留原始尾段。quantitative 保留未平滑比值（含首个非正实测值）。display 只在首个有效非正点给一个标记零端点，随后截止。三点轻平滑只适用于等距对数时间，保留首末实测正点。需披露权重、参考起点和有无平滑对结论的影响，展示线不能标成原始测点。
```python
import csv, math
from pathlib import Path
def rows(name, header):
    with Path("raw", name + ".csv").open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        if next(reader) != header.split(","): raise ValueError(name)
        return list(reader)
refs = rows("review", "Sample,t0_s,Basis")
ref = {s:(float(t), basis) for s,t,basis in refs if s.strip() and basis.strip()}
data = rows("decay", "Sample,s,Pa,Status")
if not data or len(ref)!=len(refs) or set(ref)!={r[0] for r in data}: raise ValueError("review")
trace, quant, display = [], [], []
for sample, (t0, basis) in ref.items():
    a = [(float(t),float(g),flag,i) for i,(s,t,g,flag) in enumerate(data,2) if s==sample]
    if not all(math.isfinite(t) and math.isfinite(g) for t,g,_,_ in a) or any(u[0]>=v[0] for u,v in zip(a,a[1:])): raise ValueError(sample)
    g0, = [g for t,g,_,_ in a if t==t0 and t>0 and g>0]
    cut, series = False, []
    for t,g,flag,i in a:
        why = "before_reference" if t<t0 else "after_zero_cutoff" if cut else "zero_endpoint" if g<=0 else "measured"
        trace.append([sample,i,t,g,flag,t0,basis,why])
        if cut or t<t0: continue
        y = g/g0
        if not math.isfinite(y): raise ValueError(sample)
        quant.append([sample,t,y,i])
        cut = g<=0
        series.append([sample,t,0 if cut else y,why])
    for j, point in enumerate(series):
        if 0<j<len(series)-1-int(cut):
            l,m,r = series[j-1:j+2]
            if not math.isclose(math.log(m[1]/l[1]),math.log(r[1]/m[1]),rel_tol=0.01): raise ValueError("log spacing")
            point = [sample,m[1],l[2]/4+m[2]/2+r[2]/4,"smoothed"]
        display.append(point)
for name, extra, values in [("trace","RawRow,s,Pa,Status,t0_s,Basis,Reason",trace),("quantitative","Time (s),G(t)/G(t₀) (1),RawRow",quant),("display","Time (s),G(t)/G(t₀) (1),Role",display)]:
    with Path("prepared", name+".csv").open("x",newline="") as f: csv.writer(f).writerows([["Sample",*extra.split(",")],*values])
```
登记两份原件、脚本及全部三张输出表与摘要。按样品核对行号、端点和不等长序列。定量比较用 quantitative，展示图只用 display 的线并在图注明示零端点为处理标记。
