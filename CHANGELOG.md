# Changelog

What changed in each release of AfterWords, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). The section for a version is used as its release notes.
What is new since the last release is in [`changelog.d/`](changelog.d/), one file per change.

## [Unreleased]

## [0.3.97] - 2026-12-26

### Fixed

- A meeting with poor sound is less often written in the wrong language, such as a Norwegian one in Swedish or Icelandic. The app listens for the language again while you record and once more when the recording ends, and writes the text again when its first guess was wrong. When it is hard to tell, it goes by the languages of your last meetings.
- When a recording is stopped while the disk is full, the app says so, and makes the transcript and the summary by itself once there is space. Before, the meeting stayed on "Recording now" until the app was restarted.
- A note or another change that can't be saved because the disk is full now says so, instead of that the service could not be reached.
- What you copy or export from a meeting (Markdown and Word files, the print, Obsidian and Logseq) lists its action items as the Action items tab has them: with the owner and deadline you set and the ones you added, without the ones you deleted, and with a box that says which are done (TODO and DONE in Logseq). Before, it listed the action items as the summary first wrote them.
- The standup log marks a line "Also said" only when the person said the same task or blocker on an earlier day. Before, lines that shared small words such as "go on with the" counted as the same, so nearly every line was marked.
- An API key that the service refuses no longer counts as "Ready": the setup and the settings say that it was refused, until a new key is saved or Test works.
- AfterWords misses much less of what somebody says when they sound as on a phone or a small headset.
- The transcript no longer has the same line many times in a row where something else was said.

## [0.3.96] - 2026-12-26

### Changed

- **This is me** beside a participant now adds that voice to yours, for when you were heard as two people. If someone else in the room was taken for you, choose **Not me** beside your name first.

### Fixed

- The meeting page shows the name of every language, such as "Swedish" and not "sv", also for meetings you already have.
- A Norwegian meeting with poor sound is less often written as Swedish or Icelandic. The app listens for the language again while you record and once more when the recording ends, and writes the text again when its first guess was wrong. When it is hard to tell, it goes by the languages of your last meetings.

## [0.3.95] - 2026-12-26

### Fixed

- On Windows, "What's new" after an update and the first setup in a new install also open when AfterWords needs a little longer to start.
- Two people in an imported file or a recording are told apart more often. Before, sound with a higher rate than the app keeps got a little noise when it was converted, and two voices could become one person.

## [0.3.94] - 2026-12-26

### Changed

- In meetings where you changed or deleted an action item before this update, the Summary tab can now also show the action items as the summary wrote them. Your changes to the list are kept.
- **Label speakers** is on from the start, so a meeting with several people shows who said what. The next meeting downloads the voice model for it once (120 MB). After the update it is on for you too, also if you had turned it off before. Turn it off in Settings > Speaker labels, or for one meeting beside its transcript.
- The transcript comes in shorter pieces, each with its own time: about every 10 seconds, at the end of a sentence. That makes it easier to follow while you record, and to find your place afterwards.
- Once you have typed your own name in a meeting, new summaries call you by it in every meeting. The summary engine you chose gets the name with the transcript.

### Fixed

- When you empty the instructions of a meeting type or a template, the page now says that nothing is saved and that the last saved text is still used.
- In the transcript, a line after a silence no longer stands some seconds too early, before a line of somebody else that was said first.
- The first summary no longer waits long for the voice model. If its download takes more than about 3 minutes, the summary comes without speakers, the download goes on, and the meeting says that you can add the labels later.
- Ctrl+K and / now also go to the search box in a narrow window, where it is in the side menu. Only the settings have no search box there.
- The summary says "I" about you, or your name once you have typed it, and no longer "the person who recorded the meeting".
- Meetings with their tasks under "Handlingar", "Opfølgende opgaver" or "Handlungsaufgaben" show their action items, also those from before.

## [0.3.93] - 2026-12-25

### Added

- Settings > **Series** renames and deletes meeting series. Deleting one keeps its meetings; its decision log goes with it, and the question says how many decisions that is.
- **Since last time**, at the top of a meeting in a series and while it is recorded: the action items still open from its earlier meetings, to tick there, and the earlier meetings with decisions to go through. It is read from what is already on the PC, so nothing is sent.
- **Meeting types**: General, Standup, 1-1, Retro, Project status and Customer meeting. The type decides the sections of the summary. Pick it with the arrow beside New recording, when you import an audio file, or with **Type** under a meeting's title. A series remembers its type, so its next meetings get it by themselves. Settings > Meeting types changes the instructions of each and makes your own types.
- **New recording** has an arrow that records the next meeting straight into a series.
- **From an audio file** also takes M4A and MP4: a recording from an iPhone or Android phone, or a call that was
  saved as a film. Windows decodes them itself; on Linux the program ffmpeg has to be installed.
- After an update, AfterWords shows what is new. **Release notes** in Settings > Updates shows the notes for every version.

### Changed

- Summaries with your own Claude key use Claude Sonnet 5.6 on a new install. If Sonnet 5.5 writes your summaries, the
  side menu offers the newer model once. The price per token is the same, and nothing changes unless you say yes.
- New summaries in a standup series use the sections of the Standup type. Before, they used the same sections as every other meeting. To go back, set the series to General in Settings > Series; its meetings then no longer go into the standup log.
- The instructions for the summary moved from Settings > Templates to Settings > Meeting types.
- While you record, the words show up a few seconds after they are said, not half a minute. The newest ones are
  grey, as they can still change. The first words no longer wait for the language, nor for a quiet microphone when
  nothing is heard from the PC. A PC that is too slow for it works as before.
- **Label speakers** uses a new voice model, NVIDIA Nemotron 3 Diarization. It is better at finding out how many people talked, so two people in one room are told apart without filling in the number, and it takes about a tenth of the time. It is downloaded once (120 MB) the next time you label a meeting, and runs on this PC like the one before. The earlier model is still used when you say there were more than eight people, or more than were found.
- After you change to another summary service outside your PC, the new one no longer gets earlier decisions from meetings that only the old one read. A new decision that may be about one of those waits on the Decisions tab until you add it.

### Removed

- Settings no longer offers faster-whisper for transcription and pyannote for speaker labels. The installed app
  never included either. If one of them was chosen, the built-in one is used from now on, and a Hugging Face
  token saved for pyannote is deleted from the PC.

### Fixed

- A line with only words from your word list is no longer written when nobody said them, which could happen while loud music played. Often you now get what was said under the music instead. This goes for the text while you record too.
- The rest of the app no longer waits while a search runs, such as opening a meeting or starting a recording. With many meetings that could take a second or more.
- The model list stays open when you click it while a new service address is being saved.
- Choosing another summary service no longer keeps the context size of the one before. A long meeting could be sent in pieces that were too big for the new model, so the summary failed or missed part of the meeting.
- On Linux, the steps for Ollama open its page for Linux and give the command that downloads the model. They were the steps for Windows.
- In a call on loudspeakers, or with a headset that lets sound through, what the others say is no longer written a second time as your words. Nearly all of what you say yourself stays, also when you all talk at once. This goes for the text while you record too.
- Tags in the search results can be read beside a full date: they get a line of their own when there is no room.
- Test no longer says "Works" while a field shows a value that was not saved, or while a new key is being saved.
- The button on the start page is easier to read in dark mode while the pointer is on it.
- On some cloud PCs, with the newest Intel Xeon processors, no transcript was written. It is now.
- When a headset is unplugged during a recording, no moment of what the others say is lost while AfterWords closes it.
- When two people speak right after each other and the transcript puts them in one line, the line is now cut where the voice changes, so each person's words have their own name. This works for meetings transcribed from this version on.
- On Windows, two downloads of the same model can now finish even if one briefly keeps the file busy.
- A name corrected or taken away right after it was typed is kept now, also on a slow PC. Before, the first name could come back.
- Quit now also saves a summary you are editing, and asks first when it could not be saved. Such a text also stays when you go to another meeting and come back.
- After you choose the latest version of a summary in its version menu, an edit and Redo summary show the new text, not the one from before.
- Action items and decisions are now found in German, Swedish and Danish summaries too. Meetings you already have get theirs the first time you start this version.
- Action items keep shared owners and teams, such as Ola og Kari or the design team, and the owner can come last on the line. A deadline without a set day, such as Friday or week 2, shows in the words of the meeting. When a line says more than the list can hold, the summary shows it as it was written.
- When several action items have the same words, a tick stays with the right one after a summary is redone or changed. If the app can't tell which one it was, the new one is open and the ticked one stays in the list, marked "No longer in the summary".
- In a meeting series with more than 60 decisions, a new meeting is now compared with the decisions it is most likely about and the newest ones, not with the 60 oldest. Changes to newer decisions are found, and new decisions go into the log by themselves again. When a new line waits for you because it was not compared with all of them, the Decisions tab says so.
- With a summary service outside your PC, one decision that you added to the log yourself no longer stops new ones from going in by themselves. A new one that may be about it waits, and the Decisions tab says so.
- Comparing long notes, updating the combined notes with your choices, and long answers under Ask or Code now use the room the model has, so they stop with "cut off" far less often. When notes are too long for the engine, the message says what you can do.
- A summary service you add yourself no longer gets the name of a service you clicked just before it.
- A model on your own PC now writes the summary in the language of the meeting. Small models often answered in English after a Norwegian meeting.
- Another speech model typed under Settings > Transcription > Advanced now starts at its latest version. It kept the version of the model before it, and could not be downloaded.
- A tag name that is refused or left empty in Settings gives way to the name the tag still has, and when a tag cannot be deleted, the question says why.
- The Decisions tab no longer says nothing enters the log until you add it; it now explains that new decisions go in after a summary while changes wait for you.
- Lines with no letters or numbers, such as `...`, are no longer written to the transcript.
- Meetings with a summary in Nynorsk show their action items, also those from before.
- At the end of a long stretch of talk without a pause, the transcript far less often gets a last line, such as "Thank you.", that nobody said.

## [0.3.1] - 2026-12-24

### Fixed

- AfterWords keeps working when the PC loses its network while it is open. Before, the window stopped:
  pages did not load, and **Record**, **Pause**, **Stop** and changes waited until the network was back. A
  recording that was running went on and was saved, and so were typed notes.
- Pressing **Record** in the first seconds after opening AfterWords could stop the app's service, and nothing
  was recorded. Recording now starts as it should.
- An English meeting could get a Spanish title. The automatic title is now asked for more clearly in the
  language of the summary.
- Search results show the title of every meeting again, with the day, time and tags on their own line
  under it.
- **Test** for a summary engine waits until what you just chose is saved, and its result is no longer
  replaced by "Saved." right after.
- Closing or updating AfterWords no longer takes 5 seconds longer now and then.

## [0.3.0] - 2026-12-23

### Added

- The transcript is written while you record, about half a minute behind, once the speech model is on the
  PC. It stays on the PC. A PC that cannot keep up stops trying and writes the rest afterwards. Settings >
  Transcription turns it off.
- **Stop transcribing** on a meeting that is being transcribed or waits for it. The recording is kept, and
  **Transcribe now** starts it again later.
- While transcribing, the meeting page says about how long is left.
- Settings > Transcription has two speech models to choose from: best quality, and a faster one for PCs
  that are slow at it. The model's full name is under Advanced.
- Setting up a summary engine shows the steps for each service: where to make an account, add credit, set
  a spend limit and create a key, with a button that opens each page in your browser. They also
  say which kind of key to make, what to choose for each of its settings, and what a Claude or ChatGPT
  subscription pays for.
- The model is picked from a list of what the service offers, with a recommended one, instead of typed.
  With a new key for OpenAI, OpenRouter, Groq or Mistral, the recommended model is chosen by itself.
- Saving a key checks that it works.
- The first screen can download the speech model, so the first meeting does not have to wait for it.
- Each new summary shows what it cost, or its tokens when the engine runs on your PC. Settings > Usage and
  cost has the totals for this month, last month, this year and in all, by model and by what it was for.
  Costs marked "About" are estimates from the services' public prices; a service whose price AfterWords
  does not know shows its tokens. Summaries made before this version are not counted.
- People in the same room are told apart too. With **Label speakers** on, your microphone is split by
  voice as the call is, so someone beside you becomes "Speaker 1" instead of being taken for you.
  Before, everything the microphone heard counted as you.
- **People in the room besides you** tells the labelling how many to look for. It is the surest way to
  get the right number; empty finds out by itself, and 0 leaves your microphone as only you.
- **This is me** beside a participant, for when someone else in the room was taken for you.
- Action items have a Reset filters button while the list is filtered.
- A test version for Linux: one file (AppImage) to download and open, for systems as new as Ubuntu 24.04.
  It records through PipeWire or PulseAudio and updates itself like the Windows app.

### Changed

- Transcribing starts sooner, most of all on a PC without Intel graphics: finding out the language took
  up to six rounds of the speech model, and now takes two when they agree.
- The progress counts transcribing as most of the work, so it no longer stays near 0 %. Before the first
  percent it says that it is getting ready.
- The download of the speech model shows its progress from the start, and every second.
- No credit left, a reached spend limit and a key of the wrong kind each say so, with what to do.
- "Select several" is gone from the top of Action items. Select, in the menu at the end of a row, starts
  selecting items to delete.
- The Transcript and Ask panels move out as smoothly as they move in.
- Quit closes the window at once, and the rest shuts down in the background. Before, a closing message
  with grey placeholder lines showed over the page. Installing an update and other waits show the logo.

### Fixed

- With many meetings in the side menu, the whole window could be scrolled, which cut off the top and left
  an empty strip below. Only the page and the lists scroll now.
- A meeting recorded with a very quiet microphone could lose many of its words, or come out as having no
  speech at all. AfterWords now looks for speech in quiet recordings at a higher level too.
- In Norwegian, the transcript could end with "Teksting av" and a name that nobody said. Such invented
  subtitle credits are left out.
- A name changed under Participants is saved when you click outside the list to close it. Before, only
  Enter or moving to another field saved it.
- With Ollama, a summary or an answer that stopped at the length limit was shown as if it were whole. It
  now says that it was cut off, as with the other engines.
- Correcting a meeting's date also moves its decisions in the decision log and its updates in the standup
  log. Before, they kept the old date, and a decision could show the wrong status.
- A recording without a name gets its title from the summary also with models that think before they
  answer, such as OpenAI's reasoning models. Before, those recordings often kept the date as their title.
- With the same models, a meeting in a series now gets suggestions for which decisions repeat or
  change earlier ones. Before, these could be missing without a word.
- When a summary fails, the reason no longer starts with a code word such as "EngineError:".
- In a narrow window, the heading of a summary no longer breaks into pieces beside its date, versions and
  cost.

## [0.2.0] - 2026-12-22

### Added

- Action items can be filtered by meeting, together with the owner.
- Settings > Backup can restore a backup or one of the app's own copies of your meetings. Everything is
  checked before anything changes, and what you had is kept for 30 days, so a restore can be undone.
- When the file that holds your meetings is damaged or gone, AfterWords says so and offers the copies it
  has, instead of not starting.
- AfterWords copies its database once a day when something changed, and keeps the newest five copies.
  They hold no audio and are on the same drive, so they do not replace a backup.
- When the disk is almost full, starting a recording says about how many minutes fit. It still records.

### Changed

- New recording is in the side menu, under New meeting, and no longer lies over the page. When the side
  menu is hidden, it is at the top of the window. The bar with Pause and Stop still floats over the
  page while you record.
- The meetings in the side menu are easier to tell apart: each day is a clear heading, and a meeting is
  one line with its time, its title and a dot for each tag.
- The line between the meetings and the tags in the side menu can be dragged, to give either more room.
  A small grip shows where the side menu can be dragged, also its width.
- The backup reminder has an x that hides it until tomorrow.
- The owner list of an action item holds the people of its own meeting. People from other meetings are
  found by typing, with the meeting they come from under the name. "Speaker 1" and other voices without
  a name are no longer offered, and are one choice, "Unnamed speakers", in the owner filter.
- Your own name, given in one meeting, is also shown as the owner of your action items in the
  meetings where you are still called "me".
- The Code tab on meetings is off until you turn it on under Settings > Advanced > Code, also when you
  had it before. Linked folders are kept.
- A participant in the transcript panel takes one line, and so do "Speakers labelled" and
  "Remove labels".

### Removed

- The link to all action items on a meeting's Action items tab. Action items is still in the side menu.

### Fixed

- The downloaded installer has the AfterWords icon in Chrome's list of downloads, instead of a general one.
- The time of a meeting is written the same way in lists as on the meeting page.
- The length of the latest meeting on the front page no longer breaks between the number and its unit.
- A link to a part of a meeting no longer hides the part's heading under the tabs.
- Voice control finds buttons by the text on them, such as the tags in the side menu, and small
  buttons and checkboxes are easier to hit.
- Audio of a meeting that the database does not know, for example after a backup was put back by hand,
  is set aside for 30 days instead of deleted at the start.
- When the PC sleeps during a recording, the time it slept is left out. It used to be written as silence
  when the PC woke, which could be gigabytes after a night.
- After a crash during a recording, one damaged sound track no longer costs the whole meeting: the other
  one is processed. A recording of more than 12 hours can be recovered too.
- A crash at the moment a recording stops can no longer leave a meeting that waits forever.
- Audio is not deleted while speaker labels still have to be made from it.

### Security

- Exported files show a picture address or HTML in a summary, a transcript or other people's notes as
  text, so opening the file in Obsidian or another editor does not contact a website.

## [0.1.2] - 2026-12-22

### Added

- A recording you have not named gets a title from its summary. A title you typed is never changed.

### Changed

- Summaries start with what came out of the meeting, then give the details of every topic in short
  bullets, and mark words that look wrong as unclear. The engine now also gets the meeting's title,
  date and length, so "by Friday" can become a date. A summary template you edited is not changed;
  Reset to default in Settings gives the new one.
- Export on the Decision log page opens the same dialog as a meeting's Export, and remembers what you
  chose last.
- The Differences tab is a plain list: each disagreement shows what the recording says first, then one
  row per answer to choose from.
- Text is larger and a little heavier, most of all in summaries, notes and other reading text.
- Choosing who has an action item lists everyone in the meeting, not only the name it has now.
- Code is under Advanced in the settings, with a switch that hides the Code tab on meetings.
- Light mode is white, black and blue: no grey side menu, black for what is switched on and for the
  recording bar, and no orange. In both light and dark mode, a small red dot marks what is overdue or
  failed, and tags show their colour as a dot.
- Buttons, fields, menu rows and list items all have the same corners.

### Fixed

- A name given to a speaker shows everywhere at once: in the summary, action items, decisions, answers
  and exports, also when they were written before the speaker had a name. When two speakers are made
  one, the old "Speaker 9" becomes that person too.
- A "Speaker 9" left over from speakers made one in an earlier version can be given to the right person
  under Participants.
- Labelling the speakers again never gives a new voice a number that the summary uses for someone else.
- The names of a meeting's tabs are no longer covered or cut off when the page is narrow.
- A recording goes on when saving the audio fails for a moment, for example because the disk is full.
  Before, it stopped without saying so while the clock kept running. The recording bar and the small
  recording window now say when the audio is not being saved, and Stop keeps what was saved.
- The panel beside a meeting being recorded is called Transcript, not Live transcript: the text is
  written after you stop.
- A very long line of brackets in notes or a summary no longer slows the app down.

## [0.1.1] - 2026-12-21

### Added

- Backups run by themselves every week to the backup folder you chose, or every day if you prefer.
  The newest four scheduled backups are kept; backups you make with Back up now are never removed.
  A scheduled backup does not start while a meeting records.
- A reminder in the side menu when no backup has been made for 7 days.
- AfterWords updates itself from GitHub releases. It looks once a day and shows "Update ready" in the
  side menu; nothing is installed until you choose Restart and update. Settings > Updates can look
  right away. Updates are signed, and an installer with a wrong signature is refused. If you have
  0.1.0, install this version by hand once; later versions arrive by themselves.

### Changed

- The installer writes far fewer files and shows one status line instead of every file name.
- Buttons fill in the address of OpenAI, OpenRouter, Groq, Mistral or LM Studio for the
  OpenAI-compatible engine.
- The API key field says where the key is kept and where it is sent.
- New decisions in a series meeting go into the decision log by themselves, and repeats are
  marked. Changed and dropped decisions still wait for you to confirm.
- "Add tags" is a pill, like the series and participants pills beside it.

## [0.1.0]

The first public release.

### Added

- Record a meeting from your microphone and the computer's audio, with no meeting bot. Pause, stop,
  and a small recording window that stays on top while you work in other programs.
- Transcription on your own PC with Whisper large-v3-turbo through OpenVINO, in English, Norwegian,
  Swedish, Danish and German. Optional speaker labels, also on the PC.
- Summaries with action items, decisions and open questions from your choice of engine: Claude with
  your own API key, an OpenAI-compatible service, or Ollama on your PC.
- Notes during or without a recording, with pictures pasted in.
- Compare your notes with notes from others, and a combined summary that shows where they disagree.
- Ask questions about a meeting, with answers that point to the transcript lines they build on.
- Action items across meetings, a decision log per meeting series, tags, and search across all
  meetings.
- Share a meeting as Markdown, Word or PDF, or send it to Obsidian or Logseq. Backups, and rules for
  deleting old meetings.
- A per-user Windows installer that needs no administrator rights and nothing installed first.

[Unreleased]: https://github.com/miapb/afterwords/compare/v0.3.97...HEAD
[0.3.97]: https://github.com/miapb/afterwords/compare/v0.3.96...v0.3.97
[0.3.96]: https://github.com/miapb/afterwords/compare/v0.3.95...v0.3.96
[0.3.95]: https://github.com/miapb/afterwords/compare/v0.3.94...v0.3.95
[0.3.94]: https://github.com/miapb/afterwords/compare/v0.3.93...v0.3.94
[0.3.93]: https://github.com/miapb/afterwords/compare/v0.3.1...v0.3.93
[0.3.1]: https://github.com/miapb/afterwords/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/miapb/afterwords/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/miapb/afterwords/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/miapb/afterwords/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/miapb/afterwords/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/miapb/afterwords/releases/tag/v0.1.0
