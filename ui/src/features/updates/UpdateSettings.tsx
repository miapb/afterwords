import { useState } from "react";
import { errorText } from "../../api/errors";
import { Button } from "../../components/Button";
import { RELEASES } from "../../lib/releaseNotes";
import styles from "../settings/SettingsPage.module.css";
import { ReleaseNotesDialog } from "./ReleaseNotes";
import { installLabel, progressText } from "./progressText";
import { UpdateProgress } from "./UpdateProgress";
import { useUpdate } from "./useUpdate";

/** The shell answers a failed look with a plain sentence, not an Error. */
const shellErrorText = (error: unknown) =>
  typeof error === "string" ? error : errorText(error);

export function UpdateSettings() {
  const { enabled, info, check, install, progress } = useUpdate();
  const [notesOpen, setNotesOpen] = useState(false);
  const notesButton = (
    <Button variant="secondary" onClick={() => setNotesOpen(true)}>
      Release notes
    </Button>
  );
  return (
    <section
      id="updates"
      className={styles.section}
      aria-labelledby="updates-title"
    >
      <h2 id="updates-title" className={styles.sectionTitle} tabIndex={-1}>
        Updates
      </h2>
      {!enabled ? (
        <>
          <p className={styles.sectionText}>
            The desktop app looks for updates; this browser tab does not.
          </p>
          <div className={styles.formActions}>{notesButton}</div>
        </>
      ) : (
        <>
          <p className={styles.sectionText}>
            AfterWords looks for a new version on GitHub once a day and tells
            you when one is ready. Nothing is installed until you choose Restart
            and update.
          </p>
          <div className={styles.formActions}>
            <Button
              variant="secondary"
              aria-disabled={check.isPending || progress !== null}
              onClick={() => !check.isPending && !progress && check.mutate()}
            >
              {check.isPending ? "Looking…" : "Check for updates"}
            </Button>
            {info?.state === "available" && (
              <Button
                variant="primary"
                aria-disabled={progress !== null}
                onClick={install}
              >
                {installLabel(progress)}
              </Button>
            )}
            {notesButton}
          </div>
          {progress && <UpdateProgress progress={progress} />}
          <p className={styles.hint} role="status">
            {info?.state === "available" && progress
              ? progressText(progress, info.version)
              : check.isError
                ? shellErrorText(check.error)
                : info?.state === "available"
                  ? `AfterWords ${info.version} is ready to install. You have ${info.current}.`
                : info?.state === "up_to_date"
                  ? `AfterWords ${info.current} is the latest version.`
                  : ""}
          </p>
        </>
      )}
      <ReleaseNotesDialog
        open={notesOpen}
        title="Release notes"
        releases={RELEASES}
        onClose={() => setNotesOpen(false)}
      />
    </section>
  );
}
