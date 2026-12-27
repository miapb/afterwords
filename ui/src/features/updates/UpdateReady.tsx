import { useId, useState } from "react";
import { Button } from "../../components/Button";
import { versionName } from "../../lib/releaseNotes";
import { installLabel, progressText } from "./progressText";
import { UpdateProgress } from "./UpdateProgress";
import styles from "./UpdateReady.module.css";
import { useUpdate } from "./useUpdate";

/** In the side menu when a newer release is ready. Later hides it for this version until the app starts again. */
export function UpdateReady() {
  const { info, install, progress } = useUpdate();
  const titleId = useId();
  const [later, setLater] = useState<string | null>(null);
  if (info?.state !== "available" || (later === info.version && !progress))
    return null;
  return (
    <section className={styles.card} aria-labelledby={titleId}>
      <p id={titleId} className={styles.title}>
        {progress ? "Updating AfterWords" : "Update ready"}
      </p>
      <p className={styles.text} role="status">
        {progress
          ? progressText(progress, info.version)
          : `${versionName(info.version)} is ready to install. Your typed notes are saved first, and AfterWords asks before it stops a recording or a backup.`}
      </p>
      {progress && <UpdateProgress progress={progress} />}
      <div className={styles.actions}>
        <Button
          size="sm"
          aria-disabled={progress !== null}
          onClick={install}
        >
          {installLabel(progress)}
        </Button>
        {!progress && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setLater(info.version)}
          >
            Later
          </Button>
        )}
      </div>
    </section>
  );
}
