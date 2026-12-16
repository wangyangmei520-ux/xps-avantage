# xps-avantage · 聚酰胺膜 XPS 分峰

用 Thermo Avantage 的 `.VGD` 原始谱对一批聚酰胺膜样品做 N 1s 和 O 1s 联合拟合。可作为 Codex 技能调用，也可直接运行 Python 脚本。

默认模型针对 **MPD–TMC 聚酰胺**。以 N–CONH 峰心 400.00 eV 为参考，采用 Shirley 背景和 L/G 30% Product 峰形。同批样品的对应组分共享峰宽参数，峰位和峰高按样品拟合。

| 谱区 | 默认组分 | 主要输出 |
| --- | --- | --- |
| N 1s | NH₂、N–CONH、NH₃⁺ | 峰位、FWHM、面积、谱内占比 |
| O 1s | O–CONH、COOH | 峰位、FWHM、面积、谱内占比 |

## 作为 Codex 技能使用

将仓库克隆到技能目录。已有同名技能时请先备份，避免覆盖本地修改。以下命令使用 PowerShell。

```powershell
git clone https://github.com/wangyangmei520-ux/xps-avantage.git "$HOME/.codex/skills/xps-avantage"
```

让运行脚本的 Python 环境具备下方依赖。重新打开 Codex 会话后，可以这样提出请求。

> 用 $xps-avantage 检查 D:/XPS/Batch 下的 1.DATA 和 2.DATA。确认测点、版本和仪器设置可比后，拟合氮三峰和氧两峰，比较各组分占比，并列出需要复核的样品。

## 直接运行 Python

使用 Python 3.10 或更高版本。在仓库根目录运行以下命令，把样品路径换成实际目录。每个目录至少需要同一测点的 `N1s Scan.VGD` 和 `O1s Scan.VGD`。脚本只读原谱，输出目录须尚未创建且位于采集目录之外。

```powershell
python -m pip install numpy
python -B scripts/analyze.py --help

# 先核对输入和测点
python -B scripts/analyze.py "D:/Work/Check" "D:/XPS/Batch/1.DATA" "D:/XPS/Batch/2.DATA" --inspect-only

# 确认数据可以合并后，再执行联合拟合和敏感性分析
python -B scripts/analyze.py "D:/Work/Fit" "D:/XPS/Batch/1.DATA" "D:/XPS/Batch/2.DATA" --sensitivity
```

先看 `summary.csv` 中 `model=main` 的结果，再结合 `checks.csv`、`diagnostics.csv`、残差和 `sensitivity.csv` 复核异常峰。N、O 占比分别在各自谱区内归一化。HABD 的单位是 mmol/g。该校准方法固定了参考峰位置，不能用于研究这一峰的真实位移。

## 使用说明

| 任务 | 文档与条件 |
| --- | --- |
| 数据选择、复测、跨组汇总 | [运行示例](references/run.md) · 导出 Excel 另需 openpyxl |
| 拟合边界、峰形、质量检查 | [拟合约定](references/fitting.md) · 其他材料须重新核对峰归属 |
| 计算调和酰胺键密度 | [HABD 计算](references/habd.md) · 仅用于确认的 MPD–TMC 体系 |
| 绘图并导出 OPJU、PNG、PDF | [Origin 出图](references/origin.md) · 完整出图需要 Windows 和 Origin |
| 导出可编辑工程或独立曲线 | [Avantage 导出](references/avantage.md) · 需要 Windows 和 pywin32，完整工程还需要兼容的原始 VGP 与 DATA 目录 |

完整的技能操作流程见 [SKILL.md](SKILL.md)。仓库不含实测谱和分析结果。分析清单 `manifest.json` 会记录本地样品路径，分享结果前请检查文件内容。
