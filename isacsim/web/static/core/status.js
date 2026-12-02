// 运行状态徽标：主页面与追踪页共用（docs/17 §U9）
export const STATE_LABELS = {
  idle: ["未启动", "idle"],
  running: ["运行中", "running"],
  paused: ["已暂停", "paused"],
  stopped: ["已停止", "idle"],
  starting: ["启动中", "starting"],
  error: ["错误", "error"],
};

export function stateLabel(state) {
  return STATE_LABELS[state] || [state || "未知", "idle"];
}
