import { use, useState } from "react";
import { errorText } from "../../api/errors";
import { OpenSettingsContext } from "../../app/openSettings";
import { Button } from "../../components/Button";
import { Checkbox } from "../../components/Checkbox";
import { isTestVersion, RELEASES, versionName } from "../../lib/releaseNotes";
import type { TestVersions, UpdateInfo } from "../../shell/shell";
import { PageLink } from "../engines/ServiceGuide";
import styles from "../settings/SettingsPage.module.css";
import { ReleaseNotesDialog } from "./ReleaseNotes";
import { installLabel, progressText } from "./progressText";
import { UpdateProgress } from "./UpdateProgress";
import { useTestVersions, useUpdate } from "./useUpdate";

/** The shell answers a failed look with a plain sentence, not an Error. */
const shellErrorText = (error: unknown) =>
  typeof error === "string" ? error : errorText(error);

/** The guide of this version. The one on the download page is that of the last normal version. */
const goBackUrl = (version: string) =>
  `https://github.com/miapb/afterwords/blob/v${version}/GUIDE.md#go-back-from-a-test-version`;

/** What the person has, and what is ready. */
function stateText(info: UpdateInfo | null, choice: TestVersions | null) {
  const current = info?.current ?? choice?.current ?? "";
  const testing = isTestVersion(current);
  if (info?.state === "available")
    return `${versionName(info.version)} is ready to install. You have ${testing ? "test version " : ""}${current}.`;
  if (testing && !choice?.on)
    return `You have test version ${current}. The next normal version comes here when it is out.`;
  if (info?.state !== "up_to_date") return "";
  return testing
    ? `You have test version ${current}, and nothing newer is out.`
    : `AfterWords ${current} is the latest version.`;
}

export function UpdateSettings() {
  const { enabled, info, check, install, progress } = useUpdate();
  const { choice, failed, choose } = useTestVersions(check);
  const openSettings = use(OpenSettingsContext);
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
                : stateText(info, choice)}
          </p>
          {failed && (
            <p className={styles.error} role="alert">
              AfterWords could not read whether you get test versions. Quit it
              and open it again.
            </p>
          )}
          {choice && (
            <div className={styles.retentionRule}>
              <Checkbox
                label="Also get test versions"
                hint="Test versions come earlier and can have faults. The first one starts by copying your meetings, without the sound, so you can go back."
                checked={choice.on}
                disabled={choose.isPending || progress !== null}
                onChange={(on) => choose.mutate(on)}
              />
              {choose.isError && (
                <p className={styles.error} role="alert">
                  {shellErrorText(choose.error)}
                </p>
              )}
              {choice.on && !progress && !isTestVersion(choice.current) && (
                <div className={styles.formActions}>
                  <p className={styles.hint}>
                    For a copy with the sound, back up before you update.
                  </p>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => openSettings("backup")}
                  >
                    Go to Backup
                  </Button>
                </div>
              )}
              {!choice.on && isTestVersion(choice.current) && (
                <>
                  <p className={styles.hint}>
                    You can also go back to a normal version now. What you
                    recorded with the test version can be missing then, so read
                    how first.
                  </p>
                  <PageLink
                    page={{ label: "How to go back", url: goBackUrl(choice.current) }}
                  />
                </>
              )}
            </div>
          )}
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
