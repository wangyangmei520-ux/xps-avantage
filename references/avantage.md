# 在 Avantage 中继续编辑

```powershell
python -B scripts/export_avantage.py "D:/Work/Fit" "D:/Work/Avantage" --tag B001 --first-id 1
python -B scripts/export_avantage.py "D:/Work/Fit" "D:/Work/CurvesOnly" --curves-only
```

完整模式在输出目录旁生成同名 ZIP，并保留解压目录。tag 为四个英文字母或数字，样品号为 01–99。输出的工程前缀始终为 12 个 ASCII 字符。用 `Peak_parameters.csv` 和 `Sources.csv` 核对样品映射。不要把一次生成的工程改名后与另一批 .DATA 混用。

- 适用范围为本项目已验证的 Thermo Avantage 8 数据空间布局。原始 .vgp 与同名 .DATA 同级，按 C1s、N1s、O1s、XPS Survey 排列，先无后缀再 _0。对应高分辨谱点数为 191、181、201，步长 0.1 eV，全谱 1361 点。原工程的两套 Survey 含 C、O、N 全谱记录。需保留真实源文件，不从旧样品补齐。
- `assets/grid-v2.layout` 仅含去掉原样品参数和标识的布局。导出器恢复该样品自己的六条全谱记录，再写入 N 三峰与 O 两峰。原生峰名、交叉引用、背景编号、图格布局、记录长度和约束结构保持一致。若更换模板应先独立验证这些条件，不能通过更名 CSV 文件生成 VGD。
- 支持的完整输出中，无后缀谱是原测副本，_0 是此次按 N 400 平移后的谱。输入版本以 Sources.csv 为准。N 各组分的宽度固定到联合拟合值，O 两峰沿用原生可调宽度。Avantage 若重新计算背景或优化参数，结果可能变化。原拟合主值以分峰表和单独导出的曲线为准。
- 只需 VGD 或布局不兼容时，使用新目录加 `--curves-only`，取得校准过的 N、O 实测谱和独立计算曲线。每个样品提供 9 条计算曲线，N 五条、O 四条。Fit_total 含背景，Shirley 是背景，net 是净峰。只导出实际拟合窗口，标题带 CALC，不能把它们作为新增实测谱。

| Peak Fit 行 | 对应组分 |
|---|---|
| N1s | N–CONH |
| N1s Scan A | NH₃⁺ |
| N1s Scan B | NH₂ |
| O1s | O–CONH |
| O1s Scan A | COOH |

## 验证与恢复

1. 不覆盖原始文件或已打开工程。先核对哈希、每条谱的 GUID 和相对路径，确保分峰记录与峰表的峰位、峰宽和面积相符。脚本会回读复合文档，并对 ZIP 完整性及引用做检查。VGD 的计数按各自曝光换算。请勿传入来源不可信的分析清单。
2. 用解压后的 .vgp 试开代表样品，选择 N、O 图格看 Peak Fit，确认无警告、N 三峰和 O 两峰均在，并核对主峰及比例。单条 VGD 不会显示完整分峰表。仅通过文件检查就报告文件检查，不能声称完成界面验证。
3. 若提示 “Fitted peaks have all been removed”，不要保存被清峰的文档。确认 .DATA 整体解压且工程与目录同名，确认打开的是新版。检查全谱六条、背景序号 6/7、拟合条目 6–10 和 .DATA 相对引用。用新目录重新生成，避免把简化后的空峰表覆盖回原文件。若仍失败，保留独立曲线、峰表和原始数据并说明限制。

