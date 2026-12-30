import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { resetClient } from "../api/client";
import { createMockServer } from "../mocks/node";
import { NOTES_SEEN_KEY, RELEASES } from "../lib/releaseNotes";
import type { Scenario } from "../mocks/data";
import type { TestVersions, UpdateInfo, UpdateProgress } from "../shell/shell";
import { App } from "./App";
import { Providers } from "./Providers";
import { createQueryClient } from "./queryClient";

const shell = vi.hoisted(() => ({
  canUpdate: vi.fn(() => true),
  pendingUpdate: vi.fn<() => Promise<UpdateInfo | null>>(() =>
    Promise.resolve(null),
  ),
  checkForUpdate: vi.fn<() => Promise<UpdateInfo>>(),
  installUpdate: vi.fn<() => Promise<undefined>>(() =>
    Promise.resolve(undefined),
  ),
  getTestVersions: vi.fn<() => Promise<TestVersions>>(),
  setTestVersions: vi.fn<(on: boolean) => Promise<UpdateInfo | null>>(),
  onUpdateAvailable: vi.fn<
    (handler: (info: UpdateInfo) => void) => Promise<() => void>
  >(() => Promise.resolve(() => undefined)),
  progress: null as ((progress: UpdateProgress | null) => void) | null,
  onUpdateProgress: (handler: (progress: UpdateProgress | null) => void) => {
    shell.progress = handler;
    return Promise.resolve(() => {
      if (shell.progress === handler) shell.progress = null;
    });
  },
}));
vi.mock("../shell/shell", async (original) => ({
  ...(await original<typeof import("../shell/shell")>()),
  ...shell,
}));

const READY: UpdateInfo = {
  state: "available",
  current: "0.1.1",
  version: "0.1.2",
  notes: null,
};
const [NEWEST = "", BEFORE = "", EARLIER = ""] = RELEASES.map(
  (r) => r.version,
);
let stop: (() => void) | null = null;

beforeEach(() => {
  localStorage.setItem(NOTES_SEEN_KEY, NEWEST);
  shell.getTestVersions.mockResolvedValue({ on: false, current: "0.1.1" });
  shell.setTestVersions.mockResolvedValue(null);
});

afterEach(() => {
  stop?.();
  stop = null;
  window.location.hash = "";
  localStorage.clear();
  vi.clearAllMocks();
  shell.canUpdate.mockReturnValue(true);
  shell.pendingUpdate.mockResolvedValue(null);
});

function renderApp(hash = "#/", scenario: Scenario = "default") {
  const { server } = createMockServer(scenario);
  server.listen({ onUnhandledFrame: "error" });
  resetClient();
  window.location.hash = hash;
  const client = createQueryClient();
  const view = render(
    <Providers client={client}>
      <App />
    </Providers>,
  );
  stop = () => {
    view.unmount();
    client.clear();
    server.close();
  };
  return { server, user: userEvent.setup() };
}

const card = () => screen.findByRole("region", { name: "Update ready" });

describe("updates", () => {
  it("shows a ready update in the side menu and installs it when asked", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    const { user } = renderApp();
    const c = await card();
    expect(
      within(c).getByText(/AfterWords 0\.1\.2 is ready to install/),
    ).toBeInTheDocument();
    await user.click(
      within(c).getByRole("button", { name: "Restart and update" }),
    );
    expect(shell.installUpdate).toHaveBeenCalledTimes(1);
  });

  it("hides the card with Later", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    const { user } = renderApp();
    await user.click(
      within(await card()).getByRole("button", { name: "Later" }),
    );
    expect(
      screen.queryByRole("region", { name: "Update ready" }),
    ).not.toBeInTheDocument();
  });

  it("shows an update the shell announces while the app is open", async () => {
    let announce: (info: UpdateInfo) => void = () => undefined;
    shell.onUpdateAvailable.mockImplementation((handler) => {
      announce = handler;
      return Promise.resolve(() => undefined);
    });
    renderApp();
    await waitFor(() => expect(shell.onUpdateAvailable).toHaveBeenCalled());
    announce(READY);
    expect(await card()).toBeInTheDocument();
  });

  it("looks for updates from Settings and says what it found", async () => {
    shell.checkForUpdate.mockResolvedValueOnce({
      state: "up_to_date",
      current: "0.1.1",
    });
    shell.checkForUpdate.mockRejectedValueOnce(
      "Could not reach GitHub to look for updates.",
    );
    shell.checkForUpdate.mockResolvedValueOnce(READY);
    const { user } = renderApp("#/settings/updates");
    const s = await screen.findByRole("region", { name: "Updates" });
    const check = within(s).getByRole("button", { name: "Check for updates" });
    await user.click(check);
    expect(
      await within(s).findByText("AfterWords 0.1.1 is the latest version."),
    ).toBeInTheDocument();
    await user.click(check);
    expect(
      await within(s).findByText("Could not reach GitHub to look for updates."),
    ).toBeInTheDocument();
    await user.click(check);
    expect(
      await within(s).findByText(
        "AfterWords 0.1.2 is ready to install. You have 0.1.1.",
      ),
    ).toBeInTheDocument();
    await user.click(
      within(s).getByRole("button", { name: "Restart and update" }),
    );
    expect(shell.installUpdate).toHaveBeenCalledTimes(1);
  });

  it("shows the download from the press until the app closes", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    const { user } = renderApp();
    const c = await card();
    const button = within(c).getByRole("button", { name: "Restart and update" });
    await user.click(button);

    // Before the shell has said anything.
    await waitFor(() => expect(c).toHaveAccessibleName("Updating AfterWords"));
    const said = within(c).getByRole("status");
    const bar = within(c).getByRole("progressbar");
    const started =
      /^Downloading AfterWords 0\.1\.2\. You can go on working\. .* if you are recording or a backup is being made\.$/;
    expect(said).toHaveTextContent(started);
    expect(bar).toHaveAttribute("aria-valuenow", "0");
    expect(button).toHaveTextContent("Downloading…");
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).toHaveFocus();
    expect(
      within(c).queryByRole("button", { name: "Later" }),
    ).not.toBeInTheDocument();
    await user.click(button);
    expect(shell.installUpdate).toHaveBeenCalledTimes(1);

    act(() => shell.progress?.({ state: "downloading", percent: 42 }));
    expect(await within(c).findByText("42%")).toBeInTheDocument();
    expect(bar).toHaveAttribute("aria-valuenow", "42");
    // A screen reader is not told every percentage.
    expect(said).toHaveTextContent(started);
    expect(said).not.toHaveTextContent("42");

    act(() => shell.progress?.({ state: "closing" }));
    expect(await within(c).findByText("100%")).toBeInTheDocument();
    expect(said).toHaveTextContent(
      "AfterWords 0.1.2 is downloaded. AfterWords is about to restart.",
    );
  });

  it("shows a download started in Settings there and in the side menu", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    const { user } = renderApp("#/settings/updates");
    const s = await screen.findByRole("region", { name: "Updates" });
    const button = await within(s).findByRole("button", {
      name: "Restart and update",
    });
    await user.click(button);
    act(() => shell.progress?.({ state: "downloading", percent: 42 }));
    expect(await within(s).findByText("42%")).toBeInTheDocument();
    expect(within(s).getByRole("status")).toHaveTextContent(
      /^Downloading AfterWords 0\.1\.2\./,
    );
    expect(button).toHaveTextContent("Downloading…");
    expect(button).toHaveFocus();
    await user.click(button);
    await user.click(
      within(s).getByRole("button", { name: "Check for updates" }),
    );
    expect(shell.installUpdate).toHaveBeenCalledTimes(1);
    expect(shell.checkForUpdate).not.toHaveBeenCalled();

    act(() => {
      window.location.hash = "#/";
    });
    const c = await screen.findByRole("region", { name: "Updating AfterWords" });
    expect(within(c).getByText("42%")).toBeInTheDocument();
  });

  it("offers the update again when it was given up", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    const { user } = renderApp();
    await user.click(
      within(await card()).getByRole("button", { name: "Restart and update" }),
    );
    await screen.findByRole("region", { name: "Updating AfterWords" });
    act(() => shell.progress?.(null));
    await user.click(
      within(await card()).getByRole("button", { name: "Restart and update" }),
    );
    expect(shell.installUpdate).toHaveBeenCalledTimes(2);
  });

  it("offers the update again when it was given up on another page", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    const { user } = renderApp();
    await user.click(
      within(await card()).getByRole("button", { name: "Restart and update" }),
    );
    act(() => {
      window.location.hash = "#/settings/backup";
    });
    await screen.findByRole("heading", { name: "Backup" });
    expect(
      screen.queryByRole("region", { name: "Updating AfterWords" }),
    ).not.toBeInTheDocument();
    act(() => shell.progress?.(null));
    act(() => {
      window.location.hash = "#/";
    });
    await user.click(
      within(await card()).getByRole("button", { name: "Restart and update" }),
    );
    expect(shell.installUpdate).toHaveBeenCalledTimes(2);
  });

  it("offers the update again when the shell does not take it", async () => {
    shell.pendingUpdate.mockResolvedValue(READY);
    shell.installUpdate.mockRejectedValueOnce("not allowed");
    const { user } = renderApp();
    await user.click(
      within(await card()).getByRole("button", { name: "Restart and update" }),
    );
    await waitFor(() => expect(shell.installUpdate).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.queryByRole("progressbar", { name: "Download of the update" }),
      ).not.toBeInTheDocument(),
    );
    expect(
      within(await card()).getByRole("button", { name: "Restart and update" }),
    ).toBeInTheDocument();
  });

  it("says a browser tab does not update", async () => {
    shell.canUpdate.mockReturnValue(false);
    renderApp("#/settings/updates");
    const s = await screen.findByRole("region", { name: "Updates" });
    expect(
      within(s).getByText(/this browser tab does not/),
    ).toBeInTheDocument();
    expect(shell.pendingUpdate).not.toHaveBeenCalled();
  });
});

describe("test versions", () => {
  const TEST: UpdateInfo = { ...READY, version: "0.2.0-beta.1" };
  const open = async () => {
    const { user } = renderApp("#/settings/updates");
    const s = await screen.findByRole("region", { name: "Updates" });
    const choice = await within(s).findByRole("checkbox", {
      name: "Get test versions",
    });
    return { user, s, choice };
  };

  it("are off until the person chooses them, and are then looked for at once", async () => {
    shell.checkForUpdate.mockResolvedValue(TEST);
    const { user, s, choice } = await open();
    expect(choice).not.toBeChecked();
    expect(choice).toHaveAccessibleDescription(/can have faults.*copying your meetings/);
    expect(within(s).queryByRole("button", { name: "Go to Backup" })).not.toBeInTheDocument();

    await user.click(choice);
    expect(shell.setTestVersions).toHaveBeenCalledExactlyOnceWith(true);
    expect(choice).toBeChecked();
    expect(
      await within(s).findByText(
        "Test version 0.2.0-beta.1 is ready to install. You have 0.1.1.",
      ),
    ).toBeInTheDocument();
    await user.click(within(s).getByRole("button", { name: "Go to Backup" }));
    expect(window.location.hash).toBe("#/settings/backup");
  });

  it("are called that in the side menu", async () => {
    shell.pendingUpdate.mockResolvedValue(TEST);
    renderApp();
    expect(await card()).toHaveTextContent(
      "Test version 0.2.0-beta.1 is ready to install.",
    );
  });

  it("cannot be turned off while one is downloaded", async () => {
    shell.getTestVersions.mockResolvedValue({ on: true, current: "0.1.1" });
    shell.pendingUpdate.mockResolvedValue(TEST);
    const { user, s, choice } = await open();
    await user.click(
      await within(s).findByRole("button", { name: "Restart and update" }),
    );
    const said = within(s).getByRole("status");
    await waitFor(() =>
      expect(said).toHaveTextContent(/^Downloading test version 0\.2\.0-beta\.1\./),
    );
    expect(choice).toBeDisabled();
    // The app would close under a backup that is started now.
    expect(within(s).queryByRole("button", { name: "Go to Backup" })).not.toBeInTheDocument();

    act(() => shell.progress?.({ state: "closing" }));
    await waitFor(() =>
      expect(said).toHaveTextContent(/^Test version 0\.2\.0-beta\.1 is downloaded\./),
    );
    act(() => shell.progress?.(null));
    await waitFor(() => expect(choice).toBeEnabled());
  });

  it("are no longer offered once they are turned off", async () => {
    shell.getTestVersions.mockResolvedValue({ on: true, current: "0.1.1" });
    shell.pendingUpdate.mockResolvedValue(TEST);
    const { user, s, choice } = await open();
    await within(s).findByRole("button", { name: "Restart and update" });
    await user.click(choice);
    expect(shell.setTestVersions).toHaveBeenCalledExactlyOnceWith(false);
    await waitFor(() => expect(choice).not.toBeChecked());
    expect(
      within(s).queryByRole("button", { name: "Restart and update" }),
    ).not.toBeInTheDocument();
    expect(shell.checkForUpdate).not.toHaveBeenCalled();
  });

  it("says what happens when they are turned off in a test version", async () => {
    shell.getTestVersions.mockResolvedValue({
      on: true,
      current: "0.2.0-beta.1",
    });
    shell.checkForUpdate.mockResolvedValue({
      state: "up_to_date",
      current: "0.2.0-beta.1",
    });
    const { user, s, choice } = await open();
    await user.click(
      within(s).getByRole("button", { name: "Check for updates" }),
    );
    expect(
      await within(s).findByText(
        "You have test version 0.2.0-beta.1, and nothing newer is out.",
      ),
    ).toBeInTheDocument();
    await user.click(choice);
    expect(
      await within(s).findByText(
        "You have test version 0.2.0-beta.1. The next normal version comes here when it is out.",
      ),
    ).toBeInTheDocument();
    expect(within(s).getByRole("link", { name: /How to go back/ })).toHaveAttribute(
      "href",
      "https://github.com/miapb/afterwords/blob/v0.2.0-beta.1/GUIDE.md#go-back-from-a-test-version",
    );
  });

  it("says when the choice cannot be read", async () => {
    shell.getTestVersions.mockRejectedValue("Command test_versions not allowed by ACL");
    renderApp("#/settings/updates");
    const s = await screen.findByRole("region", { name: "Updates" });
    expect(await within(s).findByRole("alert")).toHaveTextContent(
      "AfterWords could not read whether you get test versions.",
    );
    expect(within(s).queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("stays as it was when the choice cannot be saved", async () => {
    shell.setTestVersions.mockRejectedValue("The choice could not be saved.");
    const { user, s, choice } = await open();
    await user.click(choice);
    expect(await within(s).findByRole("alert")).toHaveTextContent(
      "The choice could not be saved.",
    );
    expect(choice).not.toBeChecked();
    expect(shell.checkForUpdate).not.toHaveBeenCalled();
  });
});

describe("release notes", () => {
  const whatsNew = { name: "What’s new in AfterWords" };
  const versions = (dialog: HTMLElement) =>
    within(dialog)
      .getAllByRole("heading", { name: /^Version / })
      .map((h) => /[\d.]+/.exec(h.textContent)?.[0]);
  const settled = () => screen.findByRole("button", { name: "New recording" });

  it("shows what is new once after an update", async () => {
    localStorage.setItem(NOTES_SEEN_KEY, BEFORE);
    const { user } = renderApp();
    const dialog = await screen.findByRole("dialog", whatsNew);
    expect(versions(dialog)).toEqual([NEWEST]);
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", whatsNew)).not.toBeInTheDocument();

    stop?.();
    renderApp();
    await settled();
    expect(screen.queryByRole("dialog", whatsNew)).not.toBeInTheDocument();
  });

  it("comes back when the app was closed before the notes were", async () => {
    localStorage.setItem(NOTES_SEEN_KEY, BEFORE);
    renderApp();
    await screen.findByRole("dialog", whatsNew);
    stop?.();
    renderApp();
    expect(await screen.findByRole("dialog", whatsNew)).toBeInTheDocument();
  });

  it("shows the versions that were skipped too", async () => {
    localStorage.setItem(NOTES_SEEN_KEY, EARLIER);
    renderApp();
    expect(versions(await screen.findByRole("dialog", whatsNew))).toEqual([NEWEST, BEFORE]);
  });

  it("shows the newest after an update from a version that kept no track", async () => {
    localStorage.removeItem(NOTES_SEEN_KEY);
    renderApp();
    expect(versions(await screen.findByRole("dialog", whatsNew))).toEqual([NEWEST]);
  });

  it("is quiet in a new install, and remembers its version", async () => {
    localStorage.removeItem(NOTES_SEEN_KEY);
    renderApp("#/", "firstrun");
    await waitFor(() =>
      expect(localStorage.getItem(NOTES_SEEN_KEY)).toBe(NEWEST),
    );
    expect(screen.queryByRole("dialog", whatsNew)).not.toBeInTheDocument();
  });

  it("shows after an update also when the setup was put off", async () => {
    localStorage.setItem(NOTES_SEEN_KEY, BEFORE);
    renderApp("#/", "firstrun");
    expect(versions(await screen.findByRole("dialog", whatsNew))).toEqual([
      NEWEST,
    ]);
  });

  it("shows also when the service answers nothing in the first seconds", async () => {
    localStorage.setItem(NOTES_SEEN_KEY, BEFORE);
    const { server } = renderApp();
    let asked = 0;
    server.use(
      http.all("*", async ({ request }) => {
        if (request.url.endsWith("/setup")) asked++;
        await delay(30);
        return HttpResponse.error();
      }),
    );
    // The page has given up on asking whether the setup is done, and shows the home page.
    const home = await screen.findByRole("region", { name: "Start" });
    // It stays, also when the next question about the service's state goes out and fails.
    await new Promise((done) => setTimeout(done, 1500));
    expect(home).toBeInTheDocument();
    expect(asked).toBe(2);
    server.resetHandlers();
    expect(versions(await screen.findByRole("dialog", whatsNew))).toEqual([
      NEWEST,
    ]);
  });

  it("does not show by itself in a browser tab", async () => {
    shell.canUpdate.mockReturnValue(false);
    localStorage.removeItem(NOTES_SEEN_KEY);
    renderApp();
    await settled();
    expect(screen.queryByRole("dialog", whatsNew)).not.toBeInTheDocument();
    expect(localStorage.getItem(NOTES_SEEN_KEY)).toBeNull();
  });

  it("shows every version from Settings", async () => {
    const { user } = renderApp("#/settings/updates");
    await user.click(
      await screen.findByRole("button", { name: "Release notes" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Release notes" });
    expect(versions(dialog)).toEqual(RELEASES.map((r) => r.version));
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(
      screen.queryByRole("dialog", { name: "Release notes" }),
    ).not.toBeInTheDocument();
  });
});
