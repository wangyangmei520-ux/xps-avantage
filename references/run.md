# 环境与命令

以下 PowerShell 示例中 `$S` 是技能目录，`$D` 是采集目录，`$R` 是工作区的新结果目录。一次调用只处理一组可比较样品。脚本不覆盖已有输出。可从任意目录使用脚本绝对路径。

```powershell
$S = Join-Path $HOME '.codex/skills/xps-avantage'
$D = 'D:/XPS/Batch'
$R = 'D:/Work/Results'
$P = (Get-Command python -ErrorAction Stop).Source
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
```

使用 Python 3.10 及以上。优先找已有 Python、Codex 随附运行时或工作区虚拟环境。拟合只需要 NumPy，HABD 和绘图准备使用标准库。Windows 工程写入还需 pywin32。若缺少依赖且允许本地安装，可让 uv 在工作区新建专用环境，不改系统 Python。下面替换 `$P` 指向该环境。

```powershell
uv venv --python 3.12 "$R/xps-env"
$P = "$R/xps-env/Scripts/python.exe"
uv pip install --python $P numpy pywin32 openpyxl
```

## 示例

```powershell
& $P -B "$S/scripts/analyze.py" "$R/Fit" "$D/1.DATA" "$D/2.DATA" "$D/3.DATA" --sensitivity
& $P -B "$S/scripts/habd.py" "$R/Fit" "$R/HABD" --monomer MPD-TMC
& $P -B "$S/scripts/plot_origin.py" "$R/Fit" "$R/Origin"
& $P -B "$S/scripts/export_avantage.py" "$R/Fit" "$R/Avantage" --tag B001
```

- 每条命令完成后先核对退出状态。只有 `manifest.json` 显示 verified 才继续导出。若只做来源核对，加 `--inspect-only` 并选其他新目录。默认 `--starts 48`，快速测试可调低，正式比较保留多起点。
- 文件名选择和粗对齐是两个独立参数。默认无后缀，`--use-0 1 2` 表示第 1、2 个目录选带 _0 的谱。`--aligned 1 2` 表示这些样品已经粗对齐，直接按初始结合能窗口截取，最后仍按拟合主峰校准。参数列表放在所有输入目录之后。每个目录使用同一个测点的相应文件。
- 只读单轴、Al Kα 1486.68 eV、已完成采集的兼容 VGD。按文件元数据把计数除以每点停留时间与扫描次数的乘积。如果原始谱与图形界面强度或轴不符，复查采集模式，勿套固定倍数。缺失原生布局时从 Avantage 导出结合能和 CPS，核对换算后可直接调用 `fit.fit_batch`。仅凭表格不要生成伪原始谱。
- 同级同名 .xls 核对测点，若表中有 N、O 采样列，还要按表内舍入精度与同测点原谱或处理谱逐点匹配。用来验证定量表的谱名另记在 manifest.json，不能据此更改指定的拟合版本。仅自动读取 Avantage 标准 Peak Table 的 C1s、N1s、O1s Atomic %，检查确属对应测点。其他定量格式按 [HABD 说明](habd.md)整理外部 CSV。没有 .xls 不影响分峰。
- `summary.csv`、`atomic.csv`、`shifts.csv` 和 `diagnostics.csv` 用组内编号关联，`manifest.json` 留作本机复核。对外比较记得把 S1 映射回来源，例如单独拟合 4–6 时 S1 是 4 号。重新拟合请指定新目录，不删除旧结果。

## 原测和复测的分组示例

下面的编号仅表示本次命令中的输入顺序。以测点和实验记录为准，避免重复计算同一样品。

| 选择 | 参数 |
|---|---|
| 整组使用无后缀的原测谱 | 不额外设置参数 |
| 第 1、2 个目录选用带 `_0` 的谱，第 3 个用原测谱 | `--use-0 1 2` |
| 三个样品均已粗对齐 | `--aligned 1 2 3` |

选谱和粗对齐可以分别指定。另一个批次应使用新的输出目录，导出工程时可用 `--tag B002 --first-id 4` 自定义批次标记和起始编号。

## 汇总

```powershell
& $P -B "$S/scripts/compare.py" "$R/Compare" --batch "A组" "$R/Fit" "$R/HABD" --xlsx
```

每个 `--batch` 后依次给出不重复的批次名称、拟合目录和 HABD 目录。追加更多 `--batch` 即可跨组汇总。没有 HABD 时用英文半角短横线 `-` 占据第三项。输出分峰对比、峰参数及可用的官能团与 HABD 表。CSV 不需附加依赖，加 `--xlsx` 使用 openpyxl 输出 Excel 数值快照。按原目录和测点显示，避免不同批次的 S1 混淆。若只交绘图数据，附带 Fit 中的 `*_N400.csv` 实测散点。

