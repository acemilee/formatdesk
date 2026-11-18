# 《孟子》两页小米 OCR 对照实测

2026-11-18。选取中华书局方勇译注本中已确认有 OCR 错漏的两页。把项目保留的第 229、237 页扫描图封装为两页纯图像 PDF，以 150 DPI 栅格化后逐像素等同于原扫描图，两套引擎使用同一份测试 PDF。[测试 PDF](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/sample.pdf) · [原核查记录](孟子OCR核查.md)

## 结果

| 原 PDF 页 / 印刷页 | RapidOCR（当前转换程序） | Xiaomi-OCR-0 0.8B（官方权重） |
| --- | --- | --- |
| 229 / 217，《告子上》第 5 章 | 原图的 19 字一整行再次被识别成 `交，，，`。139 字正文需 19 次编辑。1.25 秒。 | 完整恢复该行，139 字正文的归一化比对为 0 处差异。45.23 秒。 |
| 237 / 225，《告子上》第 10 章 | `嘑尔而与之` 被识别成 `噱尔而与之`。320 字正文需 1 次编辑。1.31 秒。 | 正确识别 `嘑尔而与之`，320 字正文的归一化比对为 0 处差异。59.05 秒。 |

按扫描图逐字转写 459 个古文正文汉字，比较时去除标点、页眉页码和注码，计数时统一「辨／辩」。题解、注释、白话译文及标点没有纳入这项计数。小米两页分别输出 362、490 个 token，均正常结束。结果限于所选的两个已知问题页。[比对数据和人工参考](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/comparison.json) · [小米第 229 页](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/xiaomi-page-1.md) · [小米第 237 页](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/xiaomi-page-2.md) · [RapidOCR 两页输出](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/rapidocr.md)

## 本机运行

小米复用项目中的官方权重和本机 Python 3.13，CPU FP32、8 线程。权重装载 3.03 秒，进程峰值工作集约 5.46 GiB，两个引擎的 Python 网络连接探针均未记录尝试。两个页面的小米识别共 104.28 秒，RapidOCR 共 2.56 秒。约 41 倍用时超过用户给出的 10 倍上限，小米退出本项目方案。[局部重识别评估](OCR修补与RAG质量评估.md) · [小米运行指标](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/xiaomi.json) · [RapidOCR 运行指标](../验证/PDF转Markdown/xiaomi-evaluations/mengzi-229-237/rapidocr.json) · [小米官方模型说明](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/README.md)

权重与 Python 覆盖依赖放在 `验证/PDF转Markdown/xiaomi-assets/`。两页样本、输出与缓存位于 `验证/PDF转Markdown/xiaomi-evaluations/`，两个目录均已收入 `.gitignore`。从项目根目录复跑样本时使用一个新的回执文件名。

```powershell
& 'F:\python313\python.exe' -I -B -S '验证\PDF转Markdown\xiaomi_model_probe.py' cpu xiaomi-retest.json --pdf '验证\PDF转Markdown\xiaomi-evaluations\mengzi-229-237\sample.pdf' --max-new-tokens 1536
```
