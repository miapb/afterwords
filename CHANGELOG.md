# Changelog

What changed in each release of AfterWords, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). The section for a version is used as its release notes.
What is new since the last release is in [`changelog.d/`](changelog.d/), one file per change.

## [Unreleased]

## [0.5.0] - 2026-12-30

### Added

- When a call starts in Teams, Zoom, a browser or another program, AfterWords asks if you want to record it. It
  looks at which program uses the microphone, hears nothing until you record, and never starts by itself. A
  voice search or a voice message brings up the question too, and it then goes away by itself. When a call that
  you record is over, it asks if you want to stop, and goes on until you do. Turn it off in Settings >
  Recording.
- **Change the language** of a meeting that was written in the wrong one: click the language beside its date. The
  transcript and the summary are then written again. Your notes and ticked tasks stay, and names you gave stay
  with the same voice. It needs the recording; when that is already deleted, AfterWords can copy it back from
  one of your backups, without changing anything newer.
- Meetings in French and Dutch: the summary is written in the meeting's language, and AfterWords finds its
  decisions and action items. You can also choose French or Dutch as the language of your meetings in Settings.
- When a recording starts, a line on its page reminds you to tell the others, with the notice to copy. Turn it
  off in Settings > Recording.
- The search also finds meetings by their title, series and tags, and marks the words that match.
- Ctrl and + makes everything in the window bigger, Ctrl and - smaller, and Ctrl and 0 sets it back.
- A click outside a dialog closes it, unless you have typed or changed something in it.
- F6 goes from the list of meetings to the open meeting, and back.
- Right-click a meeting in the side menu to open, archive or delete it. Delete works at once, and you can choose
  Undo for a few seconds.
- **Get test versions**, in Settings > Updates, for people who want to try new versions early. It is off until
  you turn it on. Test versions can have faults, so the first one copies your meetings, without the sound, before it
  opens them.

### Changed

- The front page says what your latest meeting was about, and lists the open action items that are yours, with
  late ones marked, beside the decisions to go through.
- The side menu has one button to start from, **New recording**. The arrow beside it has notes without a
  recording, an audio file, and comparing notes. While a recording runs, the button is **Add notes or a file**.
  With five or more series, the arrow shows the three you used last, and a line that shows them all.
- **Notes**, **Ask** and **Transcript** stand at the top of a meeting with their names on them, and all three open
  in the panel on the right. Participants are listed in one place, under the title, where speakers are labelled
  again too.
- The **Combined summary** tab shows once someone else's notes are added to a meeting. Add them with
  **Add someone's notes**, below your own notes or in the ··· menu.
- The **Decisions** tab shows each decision once, so the ones that wait for your answer are easy to see. Repeats
  and lines you left out are at the bottom, with Undo.
- Action items due "Friday" or "next week" stand under "This week" or "Later" by the day they mean, until that day
  has passed. Before, they stood under "No date".
- **Redo summary** also gives the meeting a new title when the app wrote the one it has. A title that you typed
  stays, and so do all titles from before this version.
- A recording also gets a title when its summary says that the talk was unclear, as in "Conversation with Kari".
- On Windows, a plugged-in PC no longer falls asleep by itself while the transcript and the summary are being
  written. On battery it sleeps as before, and the work goes on when it wakes.
- Red is for what failed or can be lost. The reminder to back up is a quiet box.
- Every small window has Cancel first and one filled button to the right. It is red when something is deleted.
- Meeting types stand by name, and the meetings in the filter of **Action items** stand under their month. The ···
  menu of a meeting is in groups.
- In a low window, the top of a meeting takes less room, so the summary starts in view.
- **Restart and update** shows at once that it was pressed, and how much of the update has been downloaded.
- When you go back to an older version that can't read your meetings any more, AfterWords lists the copies it
  can go back to. That works from this version on.
- After a restore that brings back other settings, Settings > Backup says when new summaries go to another
  service than before.

### Removed

- The Code tab, code insights and their page in Settings > Advanced. What the app had saved for them is deleted
  from its database, but copies and backups made before the update still hold it. The linked folders themselves
  are not touched. To ask about a meeting and your code, choose Copy in the meeting's ··· menu and paste the
  text into a tool that can see the code.

### Fixed

Recording and transcript:

- The words of a person who says something short at the start of a call, or last before it ends, no longer get
  somebody else's name. What somebody says before and after another person's answer is now two lines, with the
  answer between them.
- Two people in a call are told apart more often when a headset or a busy PC cuts the sound off now and then.
- A word that the speech model writes over and over in a quiet moment no longer shows up as an extra person.
  When the sound there is very quiet, the word is left out of the transcript too.
- The transcript no longer loses up to half a minute when the speech model gets stuck on the same words.
- Sound that a busy PC delivers late is in the recording and in the transcript. Before, most of it could be
  lost.
- With live text on, a few words no longer stand twice, at the end of one line and the start of the next.
- A moment of sound, less than a tenth of a second, is no longer lost in the middle of a recording. When that
  happened, the words of the others could also be written as yours, mostly on calls through loudspeakers.
- When the microphone or headset you chose is connected again during a recording, AfterWords goes back to it
  within a few seconds.
- On Windows, the PC no longer falls asleep by itself during a recording when no microphone works and nothing
  plays for a while. On battery, some laptops still fall asleep a few minutes later than they are set to.
- When the graphics driver crashes while a meeting is being transcribed, the meeting is still finished, and
  later ones go on.
- **Quit** works during a recording when the disk is full. The recording is kept and finished the next time.
- **Quit** and **Restart and update** ask first when a backup is being made. Before, the backup was lost.
- A recording made right after another was deleted no longer waits for its live text, and shows nothing of the
  deleted one.
- On Linux, the small recording window is now a small bar, not a large dark shape.

Action items and decisions, also in meetings you already have unless it says otherwise:

- Action items are found under many more headings in all seven languages, also when the summary uses one of its own
  choice, such as "Points à faire", and in groups that come after "Follow-up" or "Next steps". Names and dates
  with other kinds of hyphens are read too. Renaming "Action items" in a summary no longer hides them;
  delete them in the list instead.
- More of them have the right owner and deadline: "Print the labels - Lena (Friday)", "Kari (with help from
  Ola)", "me (the one who recorded)" and, in Swedish, "Jag". "I want Lena to book it" is no longer given to the
  one who wants it done.
- "No action items were assigned" is no longer shown as an action item, nor "No decisions were made" as a
  decision.
- From now on, ticks stay with the right action item when the summary is redone or changed, also when a small
  word or the way a day is written is different, or the owner is unknown.
- From now on, an action item that you deleted stays away when you change something else in the summary.
- **Since last time** starts with what the latest meeting left, and says "Overdue" in words.
- The front page can show every meeting with decisions to go through, also older ones.

The rest of the app:

- The executive summary and the combined summary get files of their own when you export them. Before, they
  replaced the full summary in the same folder.
- A meeting shows which services its text was sent to, also after you choose another engine.
- With many meetings or on a slow PC, one slow answer no longer keeps the app busy for a long time.
- What you choose or correct for a summary service while something is still being saved is saved too. So are
  speaker labels when a title is saved at the same moment.
- A search with a tag chosen, or in the archive, says so, and "Search all meetings" searches the rest too. The
  front page stays in view while you search.
- The list of meetings has more room in the side menu, also in a low window. Long names are shown in full when
  there is room.
- A date has its year when it is from another year, and one such as "4. januar" at the start of a line in a
  summary is no longer shown as a numbered list.
- The cursor in your notes and in the combined summary no longer jumps to the end when they save.
- With the keyboard, your place is kept after you change a title, a name, a tag or a decision, and after Pause.
  Small boxes close when you go on with Tab, and Undo waits while the keyboard is on it.
- A screen reader says when the summary is ready or has failed, and reads a meeting with a voice for its own
  language. In a Windows contrast theme you can see what is open, chosen and ticked.
- A summary with a very long row of spaces in a heading no longer makes the app stop answering.

### Security

- The text of a meeting you delete is now overwritten in AfterWords' database file within about a minute. Earlier
  versions left it in the file, where special tools could still find it. The first start after this update cleans
  the file once; that needs free disk space of twice its size and 100 MB more. Backups, and the app's own copies
  made before the update, can still hold such text.
- A sound file that someone made on purpose to be slow is now refused. Before, importing one could keep AfterWords
  busy for a very long time. Nothing was lost by it, and ordinary recordings are not affected.

## [0.4.0] - 2026-12-27

### Added

- **Meeting types**: General, Standup, 1-1, Retro, Project status and Customer meeting. The type decides
  the sections of the summary. Pick it with the arrow beside **New recording**, when you import an audio
  file, or under a meeting's title. A series remembers its type. Settings > Meeting types changes the
  instructions of each and makes your own types.
- **Since last time**, at the top of a meeting in a series and while it is recorded: action items still
  open from its earlier meetings, to tick there, and decisions to go through. Nothing is sent for it.
- **From an audio file** also takes M4A and MP4: a recording from an iPhone or Android phone, or a call that
  was saved as a film. On Linux, that needs the program ffmpeg.
- The arrow beside **New recording** also records the next meeting straight into a series.
- Settings > **Series** renames and deletes meeting series. Deleting one keeps its meetings, but its
  decision log goes with it.
- After an update, AfterWords shows what is new. **Release notes** in Settings > Updates shows it again.

### Changed

- **Label speakers** is on from the start, so a meeting with several people shows who said what. After this
  update it is on for you too, also if you had turned it off. Turn it off in Settings > Speaker labels, or
  for one meeting beside its transcript.
- Speaker labels use a new voice model, NVIDIA Nemotron 3 Diarization. It is better at finding out how many
  people talked, also in one room, and takes about a tenth of the time. It runs on this PC and is downloaded
  once (120 MB), with the next meeting that gets labels. If that takes more than about 3 minutes, the summary
  comes without speakers and you can add them later. The earlier model is still used for more than eight
  people, or when you say there were more than were found.
- While you record, the words show up a few seconds after they are said, not half a minute. The newest ones
  are grey, as they can still change. A PC that is too slow for it works as before.
- The transcript comes in shorter pieces, about every 10 seconds, each with its own time.
- While you record, the top of the page says "After Stop, the text goes to" and the service you chose, not
  "Sent to", as nothing is sent before you stop.
- New summaries say "I" about you. Once you have typed your own name in a meeting, they use that name in
  every meeting, and the summary engine you chose gets it with the transcript.
- **This is me** beside a participant now adds that voice to yours, for when you were heard as two people. If
  someone else in the room was taken for you, choose **Not me** beside your name first.
- New summaries in a standup series use the sections of the Standup type. To go back, set the series to
  General in Settings > Series; its meetings then no longer go into the standup log.
- The instructions for the summary moved from Settings > Templates to Settings > Meeting types.
- With your own Claude key, a new install uses Claude Sonnet 5.6. If Sonnet 5.5 writes your summaries, the
  side menu offers the newer model once, at the same price per token. Nothing changes unless you say yes.
- After you change to another summary service outside your PC, the new one no longer gets earlier decisions
  from meetings that only the old one read. A new decision that may be about one of those waits on the
  Decisions tab.
- **Export several meetings** puts only the summary in each file, as when you export one meeting. Your notes
  and notes from others are only used for a meeting that has no summary.
- In meetings where you changed or deleted an action item before this update, the Summary tab can now also
  show the action items as the summary wrote them. Your changes to the list are kept.

### Removed

- faster-whisper for transcription and pyannote for speaker labels, which the installed app never included.
  If one of them was chosen, the built-in one is used, and a Hugging Face token saved for pyannote is deleted
  from the PC.

### Fixed

- In a call on loudspeakers, or with a headset that lets sound through, what the others say is no longer
  written a second time as your words.
- When two people speak right after each other, the line is cut where the voice changes, so each person's
  words have their own name. This goes for meetings transcribed from this version on.
- Two people in an imported file or a recording are told apart more often. Converting the sound no longer adds
  a little noise that could make two voices one.
- A meeting with poor sound is less often written in the wrong language, such as a Norwegian one in Swedish.
  The app listens for the language again while you record and when the recording ends, and writes the text
  again when its first guess was wrong. When it is hard to tell, it goes by the languages of your last
  meetings.
- The transcript misses much less of what somebody says when they sound as on a phone or a small headset.
- The transcript has far fewer lines that nobody said, such as "Thank you." at the end, only dots, or words
  from your word list during loud music.
- The transcript no longer has the same line many times in a row where something else was said.
- A line after a silence no longer stands some seconds too early in the transcript.
- When a headset is unplugged during a recording, nothing the others say is lost while AfterWords closes it.
- A transcript is now written on cloud PCs with the newest Intel Xeon processors.
- A model on your own PC now writes the summary in the language of the meeting. Small models often answered
  in English after a Norwegian meeting.
- Choosing another summary service no longer keeps the context size of the one before, which could make the
  summary of a long meeting fail or miss a part.
- Comparing long notes, and long answers under Ask or Code, stop with "cut off" far less often.
- **Quit** also saves a summary you are editing, and asks first when it could not be saved. The text also
  stays when you go to another meeting and come back.
- After you choose the latest version of a summary, an edit and **Redo summary** show the new text.
- Action items and decisions are found in German, Swedish and Danish summaries, and action items in Nynorsk
  ones and under more headings. Meetings you already have get theirs too.
- Action items keep shared owners and teams, such as Ola og Kari or the design team, and a deadline without
  a set day, such as Friday or week 2.
- When several action items have the same words, a tick stays with the right one after the summary is redone
  or changed. If the app can't tell which one it was, the ticked one stays in the list, marked "No longer in
  the summary".
- What you copy or export from a meeting lists its action items as the Action items tab has them, with your
  changes, the ones you added and a box that says which are done, not as the summary first wrote them.
- The standup log marks a line "Also said" only when the person said the same task or blocker on an earlier
  day. Before, nearly every line was marked.
- In a series with more than 60 decisions, a new meeting is compared with the newest decisions and those it
  is most likely about, not with the 60 oldest. New decisions go into the log by themselves again.
- With a summary service outside your PC, a decision you added to the log yourself no longer stops new ones
  from going in by themselves.
- When a recording is stopped while the disk is full, the app says so, and makes the transcript and the
  summary by itself once there is space. A note that can't be saved for the same reason says so too.
- AfterWords no longer hangs when you have about a hundred meetings or more. Before, the front page could stay
  half-empty for minutes, and again after each change.
- The rest of the app no longer waits while a search runs.
- **Test** for a summary service no longer says "Works" while a field shows a value that was not saved. A
  service you add yourself no longer gets the name of the one you clicked before it, and the model list
  stays open while the address is saved.
- An API key that the service refuses no longer counts as "Ready". The setup and the settings say that it was
  refused, until a new key is saved or **Test** works.
- Another speech model typed under Settings > Transcription > Advanced can be downloaded, and two downloads
  of the same model no longer get in each other's way on Windows.
- A participant's name that is corrected right after it was typed is kept, also on a slow PC.
- On Windows, "What's new" and the first setup also open when AfterWords needs a little longer to start.
- On Linux, the steps for Ollama are now those for Linux.
- Smaller things: Ctrl+K and / find the search box in a narrow window too. Tags in the search results can be
  read beside a full date. The button on the start page is easier to read in dark mode. Settings say what is
  still used when a tag's name is refused or instructions are emptied. The meeting page writes out every
  language, such as "Swedish" and not "sv".

### Security

- A key is only saved for the service you see when you save it.
- If the PC has a Claude key in `ANTHROPIC_API_KEY`, AfterWords writes summaries with it only after you have
  chosen Claude in the app. If a summary waits for that, open Settings > Engines, choose **Use as default**
  for Claude, and press **Retry** on the meeting.
- Ollama models that run on Ollama's own servers, with names that end in "-cloud" or ":cloud", are now
  refused, so that Ollama in AfterWords always means that the text stays on your PC. Choose a model that is
  downloaded instead.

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

[Unreleased]: https://github.com/miapb/afterwords/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/miapb/afterwords/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/miapb/afterwords/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/miapb/afterwords/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/miapb/afterwords/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/miapb/afterwords/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/miapb/afterwords/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/miapb/afterwords/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/miapb/afterwords/releases/tag/v0.1.0
