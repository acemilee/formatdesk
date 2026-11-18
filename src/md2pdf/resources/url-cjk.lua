-- 自动链接过滤器：把 target 含非 ASCII 字符的链接还原为纯文本。
-- 原因：pandoc 的 autolink_bare_uris 会把含中文的 URL 变成 \url{...}，
--       而 \url 内部的 CJK 字符在 XeLaTeX 下会变成缺字形（方框）。
-- 用法：-f markdown+autolink_bare_uris --lua-filter=probe\tools\url-cjk.lua
function Link(el)
  if el.target:find("[\128-\255]") then
    return el.content
  end
end
