# Origin 出图和两端处理

在安装技能后的目录运行，输入目录选含 `summary.csv` 的拟合结果目录。每批单独执行，目标目录必须尚不存在。

```powershell
python -B scripts/plot_origin.py "D:/XPS/fit" "D:/XPS/plot-check" --prepare-only
python -B scripts/plot_origin.py "D:/XPS/fit" "D:/XPS/plot-final"
```

- `--prepare-only` 只需 Python 3.9+ 标准库。输出 `Curves/*_curve.csv` 和 `Tail_parameters.csv`。可单独检查表格，不需要 Origin。
- 完整执行需 Windows、Windows PowerShell、已注册 `Origin.Application` 的 Origin 和内置 Python / `originpro`。脚本以新的 COM 实例执行，核对进程号与空白工程，保留用户当前工程。若无法确认独立实例就停止，勿关闭用户的 Origin 或清空项目。换新目录重试。绘图失败仍可取用已生成的曲线表。
- 输入为同目录的 `summary.csv`、每组 `S编号_N1s_main.csv`、`S编号_N1s_N400.csv` 以及 O1s 对应文件。只画 `model=main`，使用校准后的结合能。编号从正整数识别，允许不连续。保留分峰总表和样品编号对照。若更改过线形，先同步调整绘图模型，确保拟合区内总线及分量逐点一致。
- N 1s 默认从 406 到 394 eV，O 1s 从 538 到 526 eV，横坐标递减。保留完整拟合区，展示延长线限于实测范围。每侧至少 6 个窗外实测点时，固定峰参数，用扣除峰贡献后的实测点求经过端点的局部直线背景。点数不足则把相应图框缩至拟合端点。面积、比例、FWHM 和残差仍依据原拟合区。曲线表的 `Region` 列标明延长部分，勿把延长部分用于定量。
- 彩色实心填充采用酰胺蓝 `#AACEE9`、NH₂ 绿 `#95D6B7`、NH₃⁺ 和 COOH 橙 `#FFC48D`。灰点是实测谱，灰线是背景，红线是总拟合。四边宽度 3，右上仅写 N 1s 或 O 1s。按原图格式保留左上图例和组分占比。
- 完整输出为 `XPS_N400.opju`、`Figures` 中的单图以及每页最多三行两列的 PNG、PDF 组图，左 N 右 O。交付前检查图框四边、两端、颜色、标注遮挡、曲线与比例。只有实际生成并检查了工程才能声称已完成 Origin 出图。

