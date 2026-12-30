# Changelog entries

Each change that people using the app will notice gets a file of its own here, not a line in `CHANGELOG.md`.
Pull requests then don't conflict over the changelog. The release gathers the files.

- Name: `<issue number>-<a few words>.<kind>.md`, such as `88-rename-series.added.md`. Leave the number out
  when there is no issue.
- Kinds: `added`, `changed`, `deprecated`, `removed`, `fixed`, `security`.
- Content: one entry, in plain words for someone who uses the app, without a dash or a heading in front.
  Two entries are two files.
- Length: one or two short sentences. Say what is new or mended and where to find it, not how it was before or
  why. Add a third only for something people must know, such as data that is deleted.
  Start with the feature's name in bold when that helps, such as `**Search** also finds tags.`
- A `security` entry would tell about a hole before the fix is out, so the maintainer adds those at the release.

Example, `88-rename-series.added.md`:

```
A series can be renamed in Settings > Series. Its meetings follow along.
```

`node packaging/changelog.mjs check` checks the files, and CI runs it. A change that nobody using the app
notices needs no file.
