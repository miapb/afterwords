import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  canUpdate,
  checkForUpdate,
  getTestVersions,
  installUpdate,
  onUpdateAvailable,
  pendingUpdate,
  setTestVersions,
  type TestVersions,
  type UpdateInfo,
} from "../../shell/shell";

const KEY = ["app-update"] as const;
const TEST_KEY = ["app-test-versions"] as const;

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
  const install = useMutation({ mutationFn: installUpdate });
  return { enabled, info: known.data ?? null, check, install };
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
