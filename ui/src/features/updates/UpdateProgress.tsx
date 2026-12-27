import { ProgressBar } from "../../components/ProgressBar";
import type { UpdateProgress as Progress } from "../../shell/shell";
import styles from "./UpdateProgress.module.css";

export function UpdateProgress({ progress }: { progress: Progress }) {
  const percent = progress.state === "closing" ? 100 : progress.percent;
  return (
    <div className={styles.progress}>
      <ProgressBar
        value={(percent ?? 0) / 100}
        label="Download of the update"
        working={percent === null}
      />
      {/* The bar says it to a screen reader. */}
      <span className={styles.percent} aria-hidden="true">
        {percent !== null && `${percent}%`}
      </span>
    </div>
  );
}
