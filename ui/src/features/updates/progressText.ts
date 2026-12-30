import { versionName } from "../../lib/releaseNotes";
import type { UpdateProgress as Progress } from "../../shell/shell";

/** What the button says while the update is on its way. It stays in place, so the keyboard does too. */
export const installLabel = (progress: Progress | null) =>
  progress === null
    ? "Restart and update"
    : progress.state === "downloading"
      ? "Downloading…"
      : "Restarting…";

/** For a live region: said when the download starts, so it has no percentage. */
export const progressText = (progress: Progress, version: string) =>
  progress.state === "downloading"
    ? `Downloading ${versionName(version, "inside")}. You can go on working. AfterWords restarts when it is done, and asks first if you are recording or a backup is being made.`
    : `${versionName(version)} is downloaded. AfterWords is about to restart.`;
