import { skipToken, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  canUpdate,
  checkForUpdate,
  getTestVersions,
  installUpdate,
  onUpdateAvailable,
  onUpdateProgress,
  pendingUpdate,
  setTestVersions,
  type TestVersions,
  type UpdateInfo,
  type UpdateProgress,
} from "../../shell/shell";

const KEY = ["app-update"] as const;
const TEST_KEY = ["app-test-versions"] as const;
const PROGRESS_KEY = ["app-update-progress"] as const;

/**
 * Once, for as long as the app is open: the person can be on a page without the button when an update is given up,
 * and that is only said once.
 */
export function useUpdateProgressEvents() {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (!canUpdate()) return;
    const stop = onUpdateProgress((progress) =>
      queryClient.setQueryData<UpdateProgress | null>(PROGRESS_KEY, progress),
    );
    return () => void stop.then((unlisten) => unlisten());
  }, [queryClient]);
}

/** What the shell knows about a newer release: from its daily look, a look asked for here, or its event. */
export function useUpdate() {
  const queryClient = useQueryClient();
  const enabled = canUpdate();
  const known = useQuery({
    queryKey: KEY,
    queryFn: pendingUpdate,
    enabled,
    staleTime: Infinity,
  });
  useEffect(() => {
    if (!enabled) return;
    const stop = onUpdateAvailable((info) =>
      queryClient.setQueryData<UpdateInfo | null>(KEY, info),
    );
    return () => void stop.then((unlisten) => unlisten());
  }, [enabled, queryClient]);
  const check = useMutation({
    mutationFn: checkForUpdate,
    onSuccess: (info) => queryClient.setQueryData<UpdateInfo | null>(KEY, info),
  });
  // Shared by the side menu and Settings: each shows an update that was started in the other.
  const progress =
    useQuery<UpdateProgress | null>({
      queryKey: PROGRESS_KEY,
      queryFn: skipToken,
      staleTime: Infinity,
      gcTime: Infinity,
    }).data ?? null;
  const setProgress = (next: UpdateProgress | null) =>
    queryClient.setQueryData(PROGRESS_KEY, next);
  const start = useMutation({
    mutationFn: installUpdate,
    // Shown at the press; the shell tells the rest.
    onMutate: () => setProgress({ state: "downloading", percent: null }),
    onError: () => setProgress(null),
  });
  const install = () => {
    if (!progress) start.mutate();
  };
  return { enabled, info: known.data ?? null, check, install, progress };
}

/** The choice to get test versions too. Turned on, `check` looks for one at once. */
export function useTestVersions(check: { mutate: () => void; reset: () => void }) {
  const queryClient = useQueryClient();
  const known = useQuery({
    queryKey: TEST_KEY,
    queryFn: getTestVersions,
    enabled: canUpdate(),
    staleTime: Infinity,
  });
  const choose = useMutation({
    mutationFn: (on: boolean) => setTestVersions(on),
    onSuccess: (waiting, on) => {
      queryClient.setQueryData<TestVersions>(TEST_KEY, (old) => old && { ...old, on });
      queryClient.setQueryData<UpdateInfo | null>(KEY, waiting);
      check.reset();
      if (on) check.mutate();
    },
  });
  return { choice: known.data ?? null, failed: known.isError, choose };
}
