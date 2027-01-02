const http = require("node:http");
const { Menu, nativeImage, Tray } = require("electron");

const PHASE_LABELS = {
  preparing_transfer: "Preparing source transfer",
  transferring_source: "Transferring source",
  selecting_worker: "Selecting worker",
  preparing_transcode: "Preparing transcode",
  reserving_device: "Waiting for a transcoding slot",
  transcoding: "Transcoding",
  preparing_result_transfer: "Preparing result transfer",
  transferring_result: "Transferring result",
  validating_result: "Validating result",
  publishing: "Saving output",
};

function readActivity(port, credential) {
  return new Promise((resolve, reject) => {
    const request = http.get({
      host: "127.0.0.1",
      port,
      path: "/api/desktop/transcode-activity",
      headers: { "X-MediaLyze-Desktop": credential },
    }, (response) => {
      if (response.statusCode !== 200) {
        response.resume();
        reject(new Error("Transcoding status is unavailable"));
        return;
      }
      response.setEncoding("utf8");
      let body = "";
      response.on("data", (chunk) => { body += chunk; });
      response.on("error", reject);
      response.on("end", () => {
        try {
          resolve(JSON.parse(body));
        } catch (error) {
          reject(error);
        }
      });
    });
    request.setTimeout(3000, () => request.destroy(new Error("Transcoding status timed out")));
    request.on("error", reject);
  });
}

function activityMenu(activity) {
  if (!activity) return [{ label: "Transcoding status unavailable", enabled: false }];
  const { running, waiting, items } = activity;
  const summary = running || waiting
    ? `${running} active · ${waiting} waiting`
    : "No active transcoding jobs";
  const details = items.map((item) => {
    const phase = PHASE_LABELS[item.phase] ?? (item.status === "queued" ? "Queued" : "Working");
    const progress = item.phase === "transcoding" ? ` (${Math.floor(item.progress_percent)}%)` : "";
    const filename = item.filename.replace(/[\x00-\x1f\x7f]/g, " ").replace(/&/g, "&&");
    const shortName = filename.length > 72 ? `${filename.slice(0, 69)}…` : filename;
    const source = item.remote_worker ? "Federation · " : "";
    return { label: `${source}${phase}${progress}: ${shortName}`, enabled: false };
  });
  const remaining = running + waiting - items.length;
  if (remaining > 0) details.push({ label: `And ${remaining} more`, enabled: false });
  return [{ label: summary, enabled: false }, ...details];
}

function createDesktopTray({ iconPath, port, credential, openWindow, quit }) {
  const size = process.platform === "darwin" ? 18 : 24;
  const image = nativeImage.createFromPath(iconPath);
  if (image.isEmpty()) throw new Error("MediaLyze tray icon could not be loaded");
  const tray = new Tray(image.resize({ width: size, height: size }));
  let stopped = false;
  let timeout;
  let lastMenu;

  const render = (activity) => {
    const status = activityMenu(activity);
    const menuKey = JSON.stringify(status);
    if (menuKey === lastMenu) return;
    tray.setToolTip(`MediaLyze · ${status[0].label}`);
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: "Open MediaLyze", click: openWindow },
      { type: "separator" },
      ...status,
      { type: "separator" },
      { label: "Quit MediaLyze", click: quit },
    ]));
    lastMenu = menuKey;
  };

  const refresh = async () => {
    const activity = await readActivity(port, credential).catch(() => null);
    if (stopped) return;
    render(activity);
    timeout = setTimeout(refresh, activity?.items.length ? 3000 : 10000);
    timeout.unref();
  };

  if (process.platform === "win32") tray.on("click", openWindow);
  render(null);
  void refresh();
  return () => {
    stopped = true;
    clearTimeout(timeout);
    tray.destroy();
  };
}

module.exports = { activityMenu, createDesktopTray };
