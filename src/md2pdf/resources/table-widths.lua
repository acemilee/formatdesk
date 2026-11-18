-- table-widths.lua  (pandoc 2.12 / Lua)
-- 目的（实验证据见 probe/PIPELINE_NOTES.md）：
--   1) pandoc 对 pipe table 的列宽取自表头分隔行中破折号的个数：等宽破折号 => 等宽列，
--      长文本列（如“必须选的规格”）被压到 1/6 宽，行高暴涨；
--   2) 内容短于页宽时 pandoc 用自然宽度（l/r/c），长单元格不换行，直接冲出页面右边界；
--   3) 写 LaTeX 时列宽按 2 位小数四舍五入，多处 0.16 相加可得到 1.01，右侧溢出 1~2pt。
-- 做法：
--   对每个表格按内容显示长度重算列宽（CJK 记 2 个显示宽度）：
--   每列先给保底宽度，其余宽度按内容长度的 0.6 次幂分配；
--   四舍五入到 2 位小数后把总和精确归一到 1.00；
--   内容总宽不足一行的短表不干预，保持 pandoc 自然列宽。
-- 用法：pandoc ... --lua-filter=table-widths.lua

local BASE = 0.08         -- 每列保底宽度（列数多时自动收紧）
local POW = 0.6           -- 内容长度压缩指数
local FULL_WIDTH_UNITS = 70  -- 估计“一行能放下多少显示宽度单位”；超过则需换行

local function disp_len(s)
  local w = 0
  for _, cp in utf8.codes(s) do
    if cp >= 0x2E80 or (cp >= 0xFF00 and cp <= 0xFFEF) then
      w = w + 2
    else
      w = w + 1
    end
  end
  return w
end

local function cell_width(cell)
  local best = 0
  local txt = pandoc.utils.stringify(cell.contents or {})
  for line in (txt .. "\n"):gmatch("(.-)\n") do
    local w = disp_len(line)
    if w > best then best = w end
  end
  return best
end

local function row_cells(row)
  -- pandoc 2.12: Row 以 {attr, cells} 位置数组表示；其它版本用 row.cells
  return row.cells or row[2] or {}
end

local function table_rows(t)
  local out = {}
  local head = t.head and (t.head.rows or t.head[2]) or {}
  for _, r in ipairs(head) do out[#out + 1] = r end
  for _, body in ipairs(t.bodies or {}) do
    for _, r in ipairs(body.head or {}) do out[#out + 1] = r end
    for _, r in ipairs(body.body or {}) do out[#out + 1] = r end
  end
  local foot = t.foot and (t.foot.rows or t.foot[2]) or {}
  for _, r in ipairs(foot) do out[#out + 1] = r end
  return out
end

function Table(t)
  local n = #t.colspecs
  if n == 0 then return t end

  local need = {}
  for i = 1, n do need[i] = 0 end
  local total_len = 0
  for _, row in ipairs(table_rows(t)) do
    local cells = row_cells(row)
    for i = 1, math.min(n, #cells) do
      local w = cell_width(cells[i])
      if w > need[i] then need[i] = w end
    end
  end
  for i = 1, n do total_len = total_len + need[i] end
  if total_len <= FULL_WIDTH_UNITS then return t end   -- 短表：保持自然列宽

  local base = math.min(BASE, 0.6 / n)
  local total_pow = 0
  for i = 1, n do
    need[i] = math.max(need[i], 2)
    total_pow = total_pow + need[i] ^ POW
  end
  if total_pow <= 0 then return t end

  local rem = 1 - base * n
  if rem < 0 then rem = 0 end
  local w, sum = {}, 0
  for i = 1, n do
    w[i] = base + rem * (need[i] ^ POW) / total_pow
    w[i] = math.floor(w[i] * 100 + 0.5) / 100
    sum = sum + w[i]
  end
  -- 把舍入误差从最大列扣掉，使 LaTeX 端 2 位小数之和恰好 1.00（否则右溢 1~2pt）
  local diff = sum - 1
  if math.abs(diff) >= 0.005 then
    local m = 1
    for i = 2, n do if w[i] > w[m] then m = i end end
    w[m] = math.floor((w[m] - diff) * 100 + 0.5) / 100
  end

  for i = 1, n do
    t.colspecs[i] = { t.colspecs[i][1], w[i] }   -- 保留原对齐方式
  end
  return t
end
