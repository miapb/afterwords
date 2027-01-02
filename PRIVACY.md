# What leaves your PC

AfterWords has no server, no accounts and no usage reporting. The people who make the app receive
nothing from it: no meetings, no statistics, no crash reports.

## Stays on your PC

- The recording (your microphone and the computer's audio), until it is deleted. By default that is
  24 hours after it has been transcribed. If you change the language of a meeting whose recording is
  deleted, that recording is copied back from your backup, and deleted again after the same time.
- Turning speech into text, unless you choose a transcription service (see below).
- Telling speakers apart ("Label speakers"). This runs on your PC. It only separates the voices in one
  meeting into "Speaker 1", "Speaker 2" and so on. No voice profile is kept, and nothing about a voice
  is carried from one meeting to the next.
- Writing the summary, when you choose "On this PC". AfterWords runs the model itself, and neither the transcript nor
  your questions leave the PC.
- Your notes, transcripts, summaries, action items, the search index and the settings, in one folder
  (`%LOCALAPPDATA%\MeetingNotes`, on Linux `~/.local/share/MeetingNotes`).
- What each answer from a summary engine used: the time, the model, where the text went, the number of tokens
  and the cost. For a transcription service, the length of the sound instead of tokens. It holds no meeting text. It stays when a meeting is deleted, no longer linked to it, so the totals stay
  right.
- Which program uses the microphone. To notice a call, the app looks at that several times a second: only the
  program's name, such as Zoom, and whether it still plays sound when it lets go of the microphone. It opens
  no microphone for this, never reads the title of a window or a page, and saves nothing except the list of
  programs you leave alone. Settings > Recording turns it off, and then nothing is looked at.
- Your calendar, if you connect one in Settings > Calendar, with a link or from classic Outlook on this PC. The app reads the title and the time of your
  meetings from it, whether you said no to one, and the names of the people who are invited. It uses nothing else, such
  as descriptions and places, and keeps what it read only in memory, until you disconnect or close the app.
  When you record a meeting from the calendar, it saves two things. The title becomes the title of the recording, and
  goes to your summary engine like one you type. The names, without addresses, stand under Participants to choose
  from. When the invitation has only an address like kim.berg@example.com, the app makes the name Kim Berg of it.
  They are used for nothing and sent nowhere until you press one; then it is like a name you typed. The names you
  don't choose are removed when every speaker has a name, with the meeting, or after 30 days, while the app is open.
  A backup made before that still has them. The private link to the calendar is kept with your keys, see below, and
  is not in backups. The small window about a call or a meeting that starts, which can show the title, is left
  out when you share your screen on Windows; on Linux others can see it.
- Keys, in Windows Credential Manager, or on Linux in the desktop's password store. They stay there after
  uninstalling: remove them in Settings first, or delete the `MeetingNotes` entries there.

The app does not encrypt these files itself. Anyone who can sign in to your Windows account, or who
gets hold of the disk, can read them. Turn on device encryption (Settings > Privacy & security >
Device encryption) or, on Windows Pro, BitLocker (Control Panel > BitLocker Drive Encryption), so a
lost or stolen PC does not expose your meetings. On Linux, disk encryption is chosen when the system is
installed.

## Leaves your PC, and when

| What | Goes to | When |
| --- | --- | --- |
| The transcript with the names you gave the speakers, the meeting's title, date, length and language, your notes and notes you added from others, as text. Once you have typed your own name in a meeting, new summaries of all your meetings are written from a transcript with your name in it, until you clear it in every meeting that has it | The summary engine you chose | When a summary or a comparison is written |
| The transcript once more, as text, in a meeting of a standup series | The summary engine you chose | Right after its summary is written, to find each person's update |
| The new summary, as text, and the meeting's language | The summary engine you chose | Right after it is written, to give a recording you have not named a title |
| The decisions in the new summary, and the earlier ones in the decision log of its meeting series | The summary engine you chose | Right after the summary is written, to see which decisions are new. A service outside your PC only gets earlier decisions from meetings that the same service (the same host name) already got for a summary or a comparison. After a change of service, the new one does not get those that only the old one had |
| Your question, earlier questions and answers, your notes, the summary and the transcript (or parts of it), as text | The summary engine you chose | When you ask a question about a meeting |
| The parts of the recording in which somebody speaks, from your microphone and from the call, with your word list and the languages you usually speak | The transcription service, Soniox (api.soniox.com) | Only when you have chosen it in Settings > Transcription: after a recording or an import, when you try a failed one again, and when you change the language of a meeting |
| Your key for the transcription service, with no sound or text | Soniox (api.soniox.com) | When you save the key, to ask whether it is right |
| Your engine key, to ask which models it can use, with no meeting text | The summary engine you chose | When you save the key, and when you open the list of models |
| A request for the speech model files | Hugging Face | Once, when you choose Download now in the setup, when you press Download for the engine "On this PC", or the first time a meeting is transcribed |
| A request for the summary model file (10 GB), with no meeting text | Hugging Face | Only when you press Download for the engine "On this PC", and again after a break in the download, also at the next start of the app |
| A request for the speaker model file | Hugging Face | Once, when the first meeting with speaker labels is transcribed; they are on unless you turn them off |
| A request for a second speaker model | GitHub | Once, the first time the number of people you give is more than eight, or more than the first model finds |
| A request for the latest version number, and the installer when you choose Restart and update | GitHub | Once a day while the app runs, and when you press Check for updates or turn on Get test versions |
| A request for the list of versions, and for the newest test version | GitHub | Only while **Get test versions** in Settings > Updates is on: when you turn it on, and together with the look above. It is off until you turn it on |
| A request for your calendar, with its private link | The address in that link, such as Google's or Microsoft's | Only when you have connected a calendar: when you connect it, when the app starts, every 15 minutes while it is open (every 2 minutes after a failure), and when you choose Read now. Nothing about your recordings is sent. Classic Outlook is read on your PC, and AfterWords sends nothing for it |
| Pages you export, and backups (which include the audio) | The folder or Logseq graph you chose, which may be a shared or synced drive | When you export or back up, and by itself on the backup schedule (weekly unless you change it) |

**Sound stays on your PC unless you choose a transcription service.** The app turns speech into text on your
PC. In Settings > Transcription you can choose a service on the internet instead. Then the parts of the
recording in which somebody speaks are sent to that service with your own key, after the meeting. The app asks
before you turn it on, and the yes then holds for all your meetings. As soon as the app has the text, it
deletes the sound and the text at the service. When that fails, as without a network, it tries again while the
app is open, and Settings > Transcription says that something is still there. If you remove or change the key
meanwhile, the app keeps the old one on your PC until the sound is deleted, for about 30 days at most, and
uses it for nothing else. If the connection breaks just as the sound arrives, the app may not learn that it is
there; Soniox says it deletes what is left after 30 days. When the service fails, the app sends the sound
nowhere else, and you choose: try again, or use this PC. Once you choose this PC again, no more sound is sent,
also of a meeting that is on its way. Going back to a backup never turns the service on. What the service does
with the sound is set by its own terms. Tell the others in the meeting before you use it: the recording notice
to copy then names the service.

With an engine on this PC ("On this PC" or Ollama) the text of a meeting is not sent anywhere for its summary.

A meeting shows which services have had its text or its sound, whatever you choose later, and where they
go while a recording, a transcription or a summary is under way. For questions and comparisons the app also asks you
once before text goes to an address you have not agreed to before. The yes then holds for all your meetings,
also for those an engine on your PC has read so far. Retry on a failed summary or comparison does not ask: its
button names the service when the address has changed. What the service at that address does with the text is set by that
service's own terms and by your agreement with it, not by this app.

## Your part

You decide what is recorded and where the text is sent. Before you record, tell the other participants
and ask if it is OK. A line on the page of a running recording reminds you. It, Settings > Recording and
"Copy recording notice" in a meeting's ··· menu give you a sentence to paste into the invitation or the
call chat. For work meetings, and for meetings
with people outside your organisation, follow your employer's rules, both for recording and for
sending text to a service outside your PC. The people
you record can ask you what you hold about them and ask you to delete it; deleting a meeting in the app
removes its recording, transcript, notes and summaries from the app. Within about a minute their text is
overwritten in the database file too. If the app is stopped before that, it happens after the next start.
Versions before 0.5.0 left the text in the file, so a newer version cleans the file once, when it first
starts. That needs free disk space of twice the size of the database and 100 MB more; without it, the app
tries again at a later start. What was in a deleted meeting can still be in these places:

- **The app's own copies of the database**, in its data folder. They hold transcripts, notes and
  summaries, but no recordings. One is made on each day that something changed, and the newest five are
  kept, so a deleted meeting stays in them until five newer ones have replaced them. A few more are made
  before an upgrade and before the rules for old meetings delete something; those stay until newer ones
  replace them. If you try test versions, there is also one from before the first of them. It stays while you
  use test versions, and is deleted 30 days after you are back on a normal version. Versions before 0.5.0 don't
  delete it; the next one does.
- **What a restore set aside**, recordings included. It is deleted after 30 days, while the app is open.
- **The decision log of its meeting series**, if the meeting was in one. Its decisions stay there, with
  the names of the people in them, marked "added by hand" because the meeting they came from is gone. Remove
  them with the bin on each decision, or delete the series, which deletes its whole log.
- **Backups and exports you made.** Restoring a backup also brings back meetings you deleted after it was
  made. Delete them again if they should be gone.
- **Your system's list of notifications.** It can still show the title of a meeting; clear it there.
- **The disk itself.** As with any deleted file, special tools can sometimes find old contents until the
  space is used again. Disk encryption, as described above, protects them.

Copies and backups made before the file was cleaned can also hold text of meetings that were deleted even
earlier. So can the copy that the update to 0.5.0 makes, and what a restore set aside.

To remove a meeting from the app's own copies at once, close the app and delete the `backups` and
`before-restore` folders in `%LOCALAPPDATA%\MeetingNotes`.

This page describes what the app does. It is not legal advice.
