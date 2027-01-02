# Using AfterWords

A short tour of what the app does and where to find it. For installing, engines and where your data is
kept, see `README.md`. For what leaves your PC and when, see `PRIVACY.md`. The pictures show
invented sample meetings.

## The window

- **Side menu** on the left: New recording, Meetings, Action items, the list of recent
  meetings, tags, and Settings at the bottom. Decision log joins it once you have a meeting series, and Standup log
  once a series is a standup. The button beside New recording hides the menu.
- **Front page**: shown when no meeting is open. It says what your latest meeting was about, and has your
  own open action items and the decisions to go through. Earlier meetings are there too while the side menu
  is hidden. To have your action items found, give yourself your name under **Participants**.
- **Meeting page**: one meeting, with tabs for its summary, action items, combined summary and
  decisions. Under the title are its tags, its series, its type and who took part.
- **Size**: press Ctrl and + to make everything in the window bigger, Ctrl and - to make it smaller, and
  Ctrl and 0 for the normal size. AfterWords remembers the size. In a narrow window it only gets as big as there
  is room for. Choose light or dark in Settings > **Appearance**.

![The front page with the latest meeting, your open action items and decisions to go through](docs/images/front-page.png)

## Before the first meeting: a summary engine

The app transcribes on your PC by itself, but it needs a summary engine to write summaries and answer
questions. The first screen asks you to choose one, shows the steps for it and opens each page you need
in your browser. You can change it later in Settings.

**On this PC** (free, and the text never leaves the PC): AfterWords runs the model itself, so you need no
account, no key and no other program. It works best for short, clear meetings. In long ones it can miss decisions and
action items, so read those through.

1. You need a PC with 24 GB of memory and about 13 GB of free disk space. The app says so when the PC is too small.
2. Choose **On this PC** and then **Download (10 GB)**. You can finish the setup, record, and use the app
   meanwhile. A meeting you record waits for the model, and gets its summary by itself afterwards.
3. The download goes on by itself after a lost connection, and the next time you open the app. If you press **Stop**
   or it fails, choose **Go on with the download** in Settings > Engines: it goes on where it was. A meeting that
   waited then says that the model is not here. Press **Retry** there when it is, or choose another engine beside it.

A short meeting takes about a minute on a newer PC, and longer on an older one. While it writes, the model uses up to
12 GB of memory. The model lies in the app's data folder and stays there when you uninstall AfterWords, like your
meetings. To free the space, choose **Remove the model** in Settings > Engines before you uninstall.

**Claude with your own API key** (quick to set up, paid per use):

1. Sign in to the Claude Console at [platform.claude.com](https://platform.claude.com), or make an
   account. Summaries are paid for with credit there, also when you have a Claude
   subscription.
2. Get credit. How depends on your Claude subscription:
   - **Max or Ultra**: the plan has monthly API credits. On claude.ai, under
     [Billing](https://claude.ai/settings/billing), find **API credits** and link your Console
     organization. You can do it once you have had the plan for 7 days.
   - **Team**: the plan has them too. An owner of the team links them for everyone.
   - **Free, Pro, Enterprise or no subscription**: under
     [Billing](https://platform.claude.com/spending/billing), buy credits, from 5 US dollars.
3. Under [Spend limits](https://platform.claude.com/spending/spend-limits), set a monthly limit, so a
   leaked key costs no more than that.
4. Under [API keys](https://platform.claude.com/keys/api-keys), choose **Create key**, and
   **Somewhere else** if you are asked where you will use it. You need a personal API key, not an Admin
   key, so fill in:
   - **Name**: AfterWords.
   - **Expires**: Never, or a date. It cannot be changed later, and after the date you need a new key.
   - **Linked account**: your own name, marked (you).
   - **Scope**: a workspace, such as the default one. A key for the whole Organization does not work in
     AfterWords.

   Copy the key at once, since it is shown only this one time.
5. In AfterWords, choose **Claude (API key)**, paste the key and choose **Save key**. The app checks
   that the key works. It is kept in Windows Credential Manager (on Linux, the desktop's
   password store), and the app never shows it again.

**OpenAI or another service** (paid per use, some have a small free plan): choose the service's button,
OpenAI, OpenRouter, Groq or Mistral, and follow its steps to a key. When the key is saved, the app picks
a model that suits. **Another service** takes the address of any service that answers like OpenAI.
**LM Studio** runs on your own PC and needs no key.

**Ollama on this PC** (also free, and the text never leaves the PC; for those who want to pick the model
themselves):

1. Install Ollama from its download page for [Windows](https://ollama.com/download/windows) or
   [Linux](https://ollama.com/download/linux). On Windows, open it.
2. Download the model `qwen3:14b`, about 9 GB. On Windows, choose it in Ollama in the list next to the
   message field and send it any message. On Linux, run `ollama pull qwen3:14b` in a terminal, which works
   on Windows too.
3. In AfterWords, choose **Ollama on this PC**, then **Check again**, and pick the model.

**The model** is chosen from a list of what the service offers: click the field, or type to search.
**Test** asks the model for one word, to check the key, the model and your credit.

The first screen can also download the speech model (about 830 MB), so your first meeting does not have
to wait for it. The first meeting also downloads the speaker model (about 120 MB), unless you turn off
**Label speakers**. On a slow connection the summary comes without the names, and you can choose
**Label speakers** beside **Participants** on the meeting later, and then **Add speaker labels**.

## Record a meeting

1. Choose **New recording** in the side menu. When the side menu is hidden, the button is at the top of
   the window. The arrow beside it starts the next meeting of a series, or a meeting of one type, see
   "Meeting types" below.
   Tell the others that you record. A line on the page reminds you, and **Copy notice** there gives you a
   sentence for the call's chat. The line goes away when you press that or close it. To turn it off,
   use **Remind me to tell the others** in Settings > Recording. The same sentence is there too, for the
   invitation, and under **Copy recording notice** in a recorded meeting's ··· menu.
2. Type notes while the meeting runs if you want. They are saved as you type. Paste a screenshot
   to keep a picture with them.
3. Read along in the transcript panel if you want. The words show up a few seconds after they are said,
   written on your PC. The newest ones are grey, as they can still change. When the app finds that it took
   the language for another one, it writes all of the text again. On a PC without fast graphics
   the text comes about half a minute behind instead, and a PC that cannot keep up stops trying and writes
   the rest after the meeting. To save power, or if your calls stutter, turn off **Transcribe while
   recording** in Settings > Transcription. Until the speech model is on your PC there is no live text, so
   download it during the setup.
4. Stop the recording. The app transcribes what is left on your PC and then asks your summary engine for a
   summary. The status line shows which step it is on. A recording you have not named gets a title
   from its summary, or from the names of the people you talked with when the summary is unclear; click the
   title to change it.

### When a call starts

When a program such as Teams, Zoom or a browser starts to use the microphone, a small window comes up in the corner
within a second or two, with **Start recording**. The cross means not now. It asks once for each call, and goes away
when the call ends. AfterWords never starts a recording by itself. The window does not take the keyboard from your call:
Alt+Tab reaches it.

Behind the three dots, **Copy recording notice** copies a sentence for the call chat, so the others know, and **Never
ask for ...** leaves that program alone from then on.

To notice a call, the app looks at which program uses the microphone, and whether it still plays sound afterwards. It
does not listen, never reads the title of a window or a page, and saves nothing about it. It does not notice a meeting
in a room, or a call that you join without a microphone: start those yourself. Something else that uses the
microphone, such as a voice search or a voice message, brings up the question too. It goes away by itself a few seconds
after a short use.

**Ask when a call starts or ends** in Settings > Recording turns it off, and then nothing is looked at. The programs
it never asks for are listed there too, and you can take them off the list.

### When the call ends

When the call that you record is over, the same window asks **Call over?** Choose **Stop recording**, or the cross to go on.
It comes about 15 seconds after the program lets go of the microphone and goes silent, or when nothing has been heard
from the computer for a minute. It does not come when you only mute yourself while others talk, and it goes away when the
program uses the microphone again. After the cross, it does not ask about that call again. AfterWords never
stops the recording because a call ended without asking you, and does not ask this when you record a meeting in a room
and no program uses the microphone.
To stop a forgotten recording by itself, use **Stop when the computer has been silent** in Settings > Recording.

### Your calendar

Connect a calendar in Settings > Calendar, and the front page shows your next meetings. The one that is on now has a
**Record** button. When a call starts, the small window shows the title of the meeting that is on, and the recording
gets that title. When two meetings are on at the same time, it shows no title. Whole days, cancelled meetings and, where
the calendar says so, meetings you said no to are left out.

The people who are invited then stand under **Participants** in that recording. Press a name to give it to a speaker
without one: the first in the list, or the one whose clip you just played. Before the voices are told
apart, it adds the person; type the name to give it to a voice later. A name you don't press is not used. Outlook's
links have no names, and some calendars leave them out.

For meetings in a room, turn on **Ask to record when a meeting starts** in Settings > Calendar. The small window then
comes when a meeting in your calendar starts and you are not on a call. It leaves after five minutes. **Not now** holds
for the whole meeting, also for a call in it.

You paste a private link that your calendar has for this. **Where do I find the link?** has the steps for Google,
Outlook, iCloud and Nextcloud. Some employers turn these links off. For iCloud you have to make the calendar public:
anyone who has the link can read it.

With classic Outlook on Windows you need no link: press **Connect Outlook** while Outlook is open. AfterWords reads your
own calendar in it, only while Outlook is open, and never opens it by itself. The new Outlook can't be read this way. If
Outlook asks whether a program may read your contacts, AfterWords leaves out the names from then on. To try again,
disconnect and connect Outlook again. Names are also left out while Windows says that the antivirus is off or out of
date.

AfterWords only reads the calendar, never changes it, and reads it again every 15 minutes while it is open. A change
made a moment ago may not show yet: **Read now** in Settings > Calendar reads it at once. Some calendars, such as
Google's, can take hours to put a change behind the link. **Disconnect** removes the link and the
meetings; recordings keep their titles.

### After the recording

Transcribing uses the PC's Intel graphics when it has them. Without, it can take as long as the meeting
or longer, more so while other heavy programs run. **Stop transcribing** on the meeting's page puts it
off: the recording is kept, and **Transcribe now** starts it again. In Settings > Transcription you can
choose a faster speech model, which makes more mistakes, clearly more in Norwegian.

The first recording downloads the speech model (about 830 MB) if you have not done it during the setup.

The arrow beside **New recording** also has **Notes without a recording** and **From an audio file**: a WAV,
MP3, FLAC, OGG, M4A or MP4 file, such as a recording from your phone or a call that was saved as a film.
While a recording runs, they are under **Add notes or a file** in the side menu. On Linux, M4A and MP4
need the program ffmpeg (`sudo apt install ffmpeg` on Ubuntu).

The same arrow starts the next meeting of a series, or a recording as one type of meeting. With five or more
series it shows the three you used last, and a line that shows them all.

While you record, the bar at the bottom shows the time and has Pause and Stop. When you work in
another program, a small recording window stays on top of the screen with the same buttons. Drag it
where you want it.

![A meeting being recorded, with the recording bar at the bottom](docs/images/recording.png)

#### Let a service turn speech into text

A service on the internet, Soniox, can do it instead of your PC. That helps on a slow PC. It is off until you
choose it, and then **the sound of your meetings leaves your PC**: the parts in which somebody speaks are sent
there after each meeting, and deleted there as soon as the app has the text. It costs about 10 US cents for
an hour of sound, and a call is often two sounds, yours and the others'.

1. Go to Settings > Transcription and choose **Soniox, a service on the internet**.
2. Follow the steps there to get a key, paste it and choose **Save key**.
3. Read what happens with the sound, and choose **Send to Soniox**.

Tell the others in the meeting. **Copy notice** then names Soniox. There is no text while you record, and
telling speakers apart still happens on your PC. If Soniox fails, nothing is sent anywhere else: choose
**Retry with Soniox**, or **Transcribe on this PC** for that meeting. To stop using it, choose **This PC** on
the same page: no more sound is sent, also of a meeting that is on its way. What it cost is in Settings >
Usage and cost.

## Read a meeting

| Tab or button | What it holds |
| --- | --- |
| Summary | The summary. The pencil beside its date lets you correct it; earlier versions are kept. |
| Action items | The meeting's action items, to tick, edit or add to. |
| Combined summary | Your notes and notes from others, combined into one text. Shows once someone's notes are added, see "Compare notes with others" below. |
| Decisions | The decisions found in the summary, to put in the decision log. |
| Standup | For a standup series: each person's done, next and blockers, see "Standup log" below. |
| Differences | Where the notes disagree, once notes have been compared. |
| Notes | Opens your own notes beside the page, in the place of the transcript. Paste a screenshot to keep a picture with them, and click a picture to see it large. |
| Ask | Ask a question about this meeting. The answer points to the lines it builds on. |
| Transcript | Opens the transcript beside the page. A time chip in an answer or a search hit jumps to its line. |

Right-click a meeting in the side menu to open, archive or delete it. **Delete** there works at once;
you can choose **Undo** for a few seconds.

**Redo summary** in the ··· menu writes a new summary, with the same or another type and engine. When the app
writes a new summary, here or elsewhere, it also writes a new title if the app wrote the one that is there. A
title that you typed stays, and so does every title from before version 0.5.0.

If a meeting was written in the wrong language, click the language beside the date, or choose **Change
language** in the ··· menu, and pick the one that was spoken. The transcript and the summary are written
again, and so is a title that the app wrote. Your notes, a title you typed, the tags and the tasks you ticked
or changed stay, names you gave stay with the same voice, and the summary you had is kept as an earlier
version. What the meeting has in the decision log or the standup log stays as it is: correct that on its
Decisions or Standup tab. Voices you made one can become separate again. This needs the recording, which is
deleted 24 hours after the meeting was first transcribed, or sooner if you chose so in Settings > Audio retention.

If the recording is already deleted, AfterWords looks for it in your backups, and you can choose **Look in
another folder** when the backup is somewhere else. Only that recording is copied back, so everything newer
than the backup stays as it is. It is deleted again after 24 hours, or sooner if you chose so.

When the PC slept for a minute or more during a recording, for example because the lid was closed, that part was not
recorded. The meeting's page says from when to when, and the transcript shows where the part is missing.

When a part of a meeting seems to be in another language, its page says so under the title. The whole meeting
is still written in one language, so read that part with care. A shorter part can be missed, above all in
a long meeting, and languages that are close to each other, such as Norwegian and Swedish, count as one here.

Beside the date is what the summary cost, for example "About $0.08". Click it to see the tokens and the
model. Settings > **Usage and cost** has the totals for this month, last month, this year and in all.
"About" means an estimate from the service's public prices, before tax; the service's own bill is what
you pay. For a service whose price AfterWords does not know, you see the tokens only.

**Since last time** shows above the tabs when the meeting is in a series and its earlier meetings left
something: action items that are still open, to tick there, and decisions to go through. What the latest
meeting left comes first. It is open while you record, and folded when you open a meeting that has a
summary. Nothing is sent to an engine for it.

**Participants** under the title shows who took part. Open it to give each speaker a name; a speaker
still called "Speaker 1" shows as needing a name. The plus adds someone. The name then shows in the
summary, action items and decisions too. Give two speakers the same name to make them one. If the
summary still says "Speaker 9" for someone who is not in the list, the list asks who it was. This is also
where you label the speakers again, or remove the labels.
Type your own name in one meeting, and new summaries call you by it in every meeting; the summary engine
gets it with the transcript. A meeting where you typed your name uses that one, and the others use the
one from your latest meeting that has it. Without a name the summaries say "I". To go back to that, clear
your name in every meeting that has it.

![A meeting with its summary and the transcript beside it](docs/images/meeting.png)

![Your notes beside the summary, with two pasted pictures](docs/images/notes-pictures.png)

## Meeting types

The type of a meeting decides the sections of its summary. There are six to start with: General, Standup,
1-1, Retro, Project status and Customer meeting. All of them keep the decisions and the action items, so
those tabs work for every type.

- **Before the meeting**: the arrow beside **New recording** has your series and the types. A meeting
  recorded in a series gets the type of the series.
- **Afterwards**: change **Type** under the meeting's title. When the summary was written as another type,
  a line above it offers to write it again. That sends the transcript to your summary engine once more.
- **For a series**: choose its type when you make it, or later in Settings > **Series**. It counts for
  meetings to come; meetings that already have a summary keep theirs.
- **Your own types**: Settings > **Meeting types** > **New type** starts with a copy of the instructions
  you are looking at. Keep the headings "Decisions" and "Action items" in them, since the tabs read those.
  You can change the built-in types too, and set them back to the default.

A meeting without a type is General.

## Compare notes with others

1. Choose **Add someone's notes** in the meeting's ··· menu or below your own notes, and paste the notes
   someone else took, or open them from a Markdown or text file. They get a tab of their own,
   **Combined summary**, where **Add notes** adds more.
2. Choose **Compare and combine**. You get one combined summary and a list of differences.
3. Under **Differences**, pick which version is right where the notes disagree. The recording's own
   words are shown beside each one when there is a recording.
4. Choose **Update combined summary with your choices**.

**Compare notes** behind the arrow beside **New recording** does the same without a recording, for two or more sets of
pasted notes.

![The combined summary of a meeting](docs/images/combined-summary.png)

## Action items

Action items from a summary are listed on the meeting's own tab and on the **Action items** page in
the side menu, grouped as overdue, this week, later and no date. When a deadline was said in words, such as
"Friday" or "next week", the item stands under this week or later by the day it means, and shows the words; point at
them to see the day.
Once that day has passed, it stands under no date, and is never called overdue. Tick an item when it is done. Owner,
deadline and text can be edited, and you can add items by hand. Drag the edge of a column heading to
make the column wider or narrower.

The page can be filtered by owner and by meeting. The owner list of an item holds the people of its own
meeting; type a name to find someone from another meeting, or to write a new one. When several people
share an item, write their names with a comma between; it is then found under each of them.
**Reset filters** shows everything open again. To delete several items at once, pick **Select** in the menu at the end of a row.

![The action items page](docs/images/action-items.png)

## Decision log

A decision log follows a meeting series, such as a weekly meeting with the same customer.

1. Put the meeting in a series with **Series** under its title, then open its **Decisions** tab.
2. New decisions go into the log by themselves when a meeting in a series is processed. Lines
   that change or drop an earlier decision wait for you: confirm them on the **Decisions** tab. A new one
   waits too when it may be about a decision that the summary engine did not get, and the tab says so.
   That can happen in a series with more than 60 decisions, and with a service outside your PC. Such a
   service only gets decisions from meetings it has read itself, so never one that you added without a
   meeting. Repeats, and lines you marked as not a decision, stand at the bottom of the tab under
   **Not added to the log**, where **Undo** asks about them again.
3. **Decision log** in the side menu shows each decision of the series as it stands now. Open one to
   see its history: when it was agreed, changed or dropped, and in which meeting. **By meeting** shows
   the same log meeting by meeting, newest first.
4. If a line got the wrong label, click its label (Agreed, Changed, Dropped) to correct it or to take
   the line out of the log. The bin on a decision deletes the whole decision with its history.
   **Add decision** adds one that no meeting stands behind, with its date.

**Export** on that page writes the log as a Word or Markdown file, or prints it (choose "Save as PDF"
in the print dialog for a PDF). The file holds only the decisions, their dates and the series name,
plus who decided if you choose that. Your choices are remembered. It never holds anything from a transcript.

![The decision log of a meeting series](docs/images/decision-log.png)

To rename or delete a series, open Settings > **Series**. Its meetings are kept, but its decision log is
deleted with it, so export the log first if you want to keep it.

## Standup log

A series of the type **Standup** has a standup log. Choose the type when you make the series (one with
"standup" or "daily" in its name gets it by itself), or in Settings > **Series**. Its meetings get a **Standup** tab with each person's done, next and blockers.
They go into the **Standup log** in the side menu by themselves when the meeting is processed;
untick what was misheard on the Standup tab and choose **Update the log**. The log shows the series
day by day, with the plans and blockers that keep coming back.

## Search

The search box at the top of the window (Ctrl+K) searches transcripts, summaries and notes in all
meetings. A hit opens the meeting at that place. It also finds meetings by their title, series and tags.

With a tag chosen in the side menu, or the archive open, only those meetings are searched. The field says so,
and **Search all meetings** under the results looks in the rest too, with the same words.

**With the keyboard:** F6 goes from the list of meetings to the open meeting, and back. The arrow keys move in
the list, and Enter opens a meeting.

## Share a meeting

The meeting's ··· menu has:

- **Copy**: pick the parts and copy them as one text, for pasting into a chat or a notes app. Your
  choice is remembered.
- **Export**: choose what the file contains (executive summary, full summary or combined summary)
  and where it goes: Markdown file, Word file, Print or PDF, Obsidian or Logseq. A file asks which
  folder to save in. Obsidian and Logseq can be used once they are set up in Settings > Export, which
  lists the steps. The transcript goes along only to Logseq, and only when you choose
  **Everything: summary, notes and transcript** in its settings. As a Markdown
  file, Word file or in Obsidian, the executive and the combined summary each get a file of their own beside
  the full one.
  Exporting the same contents again updates the file, unless you changed it.

Once you have ticked, changed, added or deleted an action item, what you copy or export lists the
action items as the meeting's **Action items** tab has them, with a box for each that says whether it is done.

Settings > Export has the usual folder and can export many meetings at once.

![The ··· menu of a meeting, with Copy and Export](docs/images/share-menu.png)

## Keep things tidy

- **Tags** group meetings, for example work and private. Pick a tag in the side menu to see only
  its meetings.
- **Archive** in the ··· menu hides a meeting from the list without deleting it; choose
  **Archived** in the **Recent meetings** menu above the list to see them. Settings > Old meetings
  can archive or delete old meetings by age; both rules are off until you turn them on.
- **Backup** in Settings copies your meetings, settings and audio to a folder you choose. Once a
  folder is chosen, a backup is made by itself every week while the app is open (you can pick every
  day or off), and the newest four of those are kept. If no backup has been made for 7 days, the side
  menu reminds you.
- **Restore**, below it in the same place, goes back to a backup. Pick one from the list, or choose
  **Look in another folder** when it is somewhere else, then **Restore**. AfterWords checks the backup
  first and reloads when it is done. What you had is kept for 30 days: **Undo the restore** brings it
  back. The list also has copies AfterWords makes by itself: once a day, before an upgrade and before
  your first test version. Those hold your meetings but no audio, and they are on the same drive, so make
  backups too.
- **Updates:** AfterWords looks for a new version once a day. When one is ready, the side menu says
  **Update ready**; choose **Restart and update** when it suits you. Settings > Updates can look now.
  You can go on working while the update is downloaded. AfterWords then closes, installs it and opens again.
  After an update, AfterWords shows what is new. **Release notes** in Settings > Updates shows it again.
- **Test versions** come earlier than a normal version and can have faults. To help to try them, turn on
  **Get test versions** in Settings > Updates. They come through the same **Restart and update**. The
  first one starts by copying your meetings, without the sound, so back up before it if you want a copy of
  everything. When the normal version is out, you get that one too.
- **To stop with test versions,** turn the choice off. You keep the version you have, with all your meetings,
  until the next normal one is out. If you can't wait for that, see
  [Go back from a test version](#go-back-from-a-test-version).

## Go back from a test version

What you recorded with the test version can be missing afterwards. If you can, turn **Get test versions**
off and wait for the next normal version: then nothing is lost.

1. Choose **Quit** in the tray menu.
2. Install the normal version from the [download page](https://miapb.github.io/afterwords/) and open it.

If your meetings are there, you are done. If not, the test version changed how they are stored. From version
0.5.0 on, AfterWords then lists the copies it can go back to: choose **Restore** beside **Copy from before the
first test version**. An older AfterWords only says that a newer version wrote the database. Put the copy back
by hand then:

1. Choose **Quit** in the tray menu.
2. Open the folder `%LOCALAPPDATA%\MeetingNotes` (on Linux `~/.local/share/MeetingNotes`). On Windows, turn on
   **File name extensions** under **View** (in Windows 11 under **View** > **Show**), so that you see the whole
   names.
3. Move `test-version.json`, and every file whose name begins with `meetingnotes.db`, to a new folder on your
   desktop. They hold what you did with the test version, so keep them until you are sure.
4. In the folder `backups` there, find the file whose name begins with `meetingnotes.before-test`. Copy it to the
   folder from step 2, and call that copy `meetingnotes.db`.
5. Open AfterWords.

## If your meetings cannot be opened

If the file that holds your meetings is damaged or gone, AfterWords opens a page that says so and lists
the copies it can find. Restore the newest one; if that does not work, try the one after it. If your
backups are in another folder or on another drive, choose that folder. **Start without meetings** is for
when there is no copy at all. The damaged file is kept for 30 days either way.

The page also opens when you install an older version than the one you had, and that one cannot read your
meetings. Install the newer version again to go on with everything, or restore a copy from before it. What you
had in the newer version is then kept for 30 days: install that version again and choose **Undo the restore**
in Settings > Backup.

If a restore does not work, AfterWords says why and leaves everything as it was.

## Good to know

- A transcript has mistakes. Read a summary before you send it to others. A (?) in it stands after a name, a term,
  a number or a date that was perhaps misheard.
- When names or special words keep coming out wrong, write them in Settings > **Word list**, one on each line.
  New transcripts then get them right more often. Keep it short: only about the first 75 ordinary words are used.
- **Label speakers** tells the other participants apart, on the call and in the room with you. It is on
  from the start, takes a little extra time and can mix people up. To turn it off for new meetings, use
  Settings > **Speaker labels**. It finds out how many people there were, up to
  eight. If someone was missed, or there were more, fill in **People in the room besides you** or the
  number in the call and label again. The loudest voice at your microphone is taken to be you; if that is
  wrong, open **Participants** and choose **Not me** beside your name first, then **This is me** beside
  your own voice, and redo the summary to correct it too. If you were heard as two people, **This is me**
  alone makes them one. Labelling again can tell voices you made one apart again.
- Pictures in notes stay in the app for now. They are not part of exported files.
- The audio is deleted 24 hours after it is transcribed unless you change that in Settings > Audio
  retention.
