import { useId, useState } from "react";
import { Button } from "../../components/Button";
import { versionName } from "../../lib/releaseNotes";
import styles from "./UpdateReady.module.css";
import { useUpdate } from "./useUpdate";

/** In the side menu when a newer release is ready. Later hides it for this version until the app starts again. */
export function UpdateReady() {
  const { info, install } = useUpdate();
  const titleId = useId();
  const [later, setLater] = useState<string | null>(null);
  if (info?.state !== "available" || later === info.version) return null;
  return (
    <section className={styles.card} aria-labelledby={titleId}>
      <p id={titleId} className={styles.title}>
        Update ready
      </p>
      <p className={styles.text}>
        {versionName(info.version)} is ready to install. Your typed notes are
        saved first, and AfterWords asks before it stops a recording.
      </p>
      <div className={styles.actions}>
        <Button
          size="sm"
          aria-disabled={install.isPending}
          onClick={() => !install.isPending && install.mutate()}
        >
          Restart and update
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setLater(info.version)}
        >
          Later
        </Button>
      </div>
    </section>
  );
}
