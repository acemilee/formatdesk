"""测试用最小 EPUB 生成器（标准库 + 固定图片字节）。"""

from __future__ import annotations

import base64
import zipfile
from pathlib import Path

# 1x1 透明 PNG
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

_CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

_OPF = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>测试书：从入门到跑通</dc:title>
    <dc:creator>张三</dc:creator>
    <dc:publisher>测试出版社</dc:publisher>
    <dc:identifier id="bookid">urn:uuid:12345678-1234-1234-1234-123456789012</dc:identifier>
    <dc:language>zh</dc:language>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="chapter2.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch3" href="cover.xhtml" media-type="application/xhtml+xml"/>
    <item id="pic" href="images/pic.png" media-type="image/png"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
    <itemref idref="ch3"/>
  </spine>
</package>
"""

_NCX = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:12345678-1234-1234-1234-123456789012"/></head>
  <docTitle><text>测试书：从入门到跑通</text></docTitle>
  <navMap>
    <navPoint id="np1" playOrder="1"><navLabel><text>第1章</text></navLabel><content src="chapter1.xhtml"/></navPoint>
    <navPoint id="np2" playOrder="2"><navLabel><text>第2章</text></navLabel><content src="chapter2.xhtml"/></navPoint>
  </navMap>
</ncx>
"""

_CHAPTER1 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>第1章</title></head>
  <body>
    <div class="calibre3">
      <h1><span><b>第</b><b>1</b><b>章</b></span></h1>
      <h4>2</h4>
      <h2><span class="calibre5"><b>1</b><b>.</b><b>1</b><b> </b><b>准备</b></span></h2>
      <p><span>这是正文，包含 <i>Ag</i><i>il</i><i>e</i> 与 <b>粗</b><b>体</b> 两种格式。<sup><a epub:type="noteref" href="#fn1"><img alt="脚注内容" class="epub-footnote" src="images/pic.png" zy-footnote="脚注内容"/></a></sup>句子结束。</span></p>
      <p>特殊字符：a_b *c* [d] &lt;tag&gt;</p>
    </div>
    <div class="calibre3"><img alt="示例图" src="images/pic.png"/></div>
    <div class="calibre3">
      <ul><li>第一项</li><li>第二项</li></ul>
      <ol><li>步骤一</li><li>步骤二</li></ol>
      <pre><code class="language-go">func main() {
    println("hi")
}</code></pre>
      <table>
        <tr><th>名称</th><th>值</th></tr>
        <tr><td>alpha</td><td>1</td></tr>
      </table>
      <blockquote><p>引用的内容</p></blockquote>
      <p><img alt="缺失图" src="images/missing.png"/></p>
    </div>
    <aside epub:type="footnote" id="fn1"><ol><li>脚注内容</li></ol></aside>
  </body>
</html>
"""

_CHAPTER2 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>第2章</title></head>
  <body>
    <h1>第2章</h1>
    <h2>标题二</h2>
    <p>第二章的正文，<a href="https://example.com/page">外部链接</a>。<sup><a epub:type="noteref" href="#fn2"><img alt="第二章脚注" class="epub-footnote" src="images/pic.png" zy-footnote="第二章脚注"/></a></sup></p>
    <aside epub:type="footnote" id="fn2"><ol><li>第二章脚注</li></ol></aside>
  </body>
</html>
"""

_COVER = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <head><title>封面</title></head>
  <body><img src="images/pic.png" alt="封面图"/></body>
</html>
"""


def build_epub(path: Path) -> Path:
    """生成一个可被 EbookLib 读取的最小 EPUB。"""
    path = Path(path)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", _CONTAINER)
        zf.writestr("OEBPS/content.opf", _OPF)
        zf.writestr("OEBPS/toc.ncx", _NCX)
        zf.writestr("OEBPS/chapter1.xhtml", _CHAPTER1)
        zf.writestr("OEBPS/chapter2.xhtml", _CHAPTER2)
        zf.writestr("OEBPS/cover.xhtml", _COVER)
        zf.writestr("OEBPS/images/pic.png", _PNG)
    return path
