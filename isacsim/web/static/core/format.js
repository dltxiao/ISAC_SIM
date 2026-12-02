// 主页面/追踪页共享格式化工具（docs/17 §U9 第一步）
export const fmtInt = (n) => (n || 0).toLocaleString("zh-CN");

// 统一按 MiB 展示（1 MiB = 1048576 B），与清理弹窗口径一致
export const fmtMB = (b) => `${((b || 0) / 1048576).toFixed(2)} MiB`;

export const fmtBytes = (b) => {
  let v = Number(b) || 0;
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return i === 0 ? `${Math.round(v)} B` : `${v.toFixed(1)} ${units[i]}`;
};

export const fmtClock = (sec) => (sec
  ? new Date(sec * 1000).toLocaleString("zh-CN", { hour12: false }) : "—");

export const fmtTime = (t) => `${(t || 0).toFixed(1)} s`;

export const fmtNumber = (v, n = 2) => {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(n);
  return String(v);
};

export const escapeHtml = (v) => String(v ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
