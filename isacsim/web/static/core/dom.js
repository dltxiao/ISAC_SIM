// 差量渲染基础件：文本只在变化时写、行按 key 复用（docs/17 §U5）
export const setText = (el, text) => {
  if (el && el.textContent !== String(text)) el.textContent = String(text);
};

export function patchRows(tbody, rows, keyOf, createRow, updateRow) {
  const existing = new Map();
  for (const tr of Array.from(tbody.children)) {
    if (tr.dataset && tr.dataset.key) existing.set(tr.dataset.key, tr);
  }
  const seen = new Set();
  rows.forEach((row, idx) => {
    const key = String(keyOf(row));
    let tr = existing.get(key);
    if (!tr) {
      tr = document.createElement("tr");
      tr.dataset.key = key;
      createRow(tr);
    }
    updateRow(tr, row);
    seen.add(key);
    const at = tbody.children[idx] || null;
    if (at !== tr) tbody.insertBefore(tr, at);
  });
  for (const [key, tr] of existing) if (!seen.has(key)) tr.remove();
}
