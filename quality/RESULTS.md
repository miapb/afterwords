# Quality results

Newest first. Transcripts are measured with `run.py` and the shipped speech model on a processor, not on
built-in graphics. Each sample is one five-minute recording, so a difference of a few words means nothing.

## 2026-12-25, words from the word list that nobody said

Measured with `music.py` (#110): three English meetings, 75 pieces of 12 seconds, under invented music 15
decibels louder than the talk. The word list is "Kari Nordmann, RINF, KPI". The app checks a line of only listed
words by asking once more with the list turned around and the word "umbrella" at its end.

| | Without the check | In the app |
| --- | --- | --- |
| Pieces with a line of only listed words | 28 of 75 | 0 |
| Words said between other talk that are written | 27 of 72 | 26 |
| Words said alone that are written | 59 of 72 | 54 |

**The talk comes back.** In 13 of the 28 pieces the app now writes the talk under the music, which was lost under
the listed words. In the other 15 it writes a word or two, such as "so", "Thank you." or only dots (#255), and
at least seven of those nobody said. The model writes them without a word list too.

**Words that were said stay, nearly all.** Said alone, five of 59 are lost, four of them where the line without
the check was partly made up too ("KPI, cause"). Without any list the model writes 47. Between other talk one
is lost, and there and in two other places the talk around the word came back. Without any list the model writes
34 of those, so the list costs more words there than the check does. Each number of that row is one too high,
since "know" is also in the talk itself. The words are one-word utterances from the AMI headsets, many of them
hard to hear.

**What was tried first.** Asking again without the list lost words that were said ("done", "open"). The same list
with only one more word at its end let 13 of the 28 pieces through. For a list of one word, which can't be turned
around, that word at the end was enough in the 19 pieces tried.

Voice detection stops most such sound before the model, and these pieces went past it, so 28 of 75 is not how
often it happens in a meeting.

## 2026-12-25, summaries of qwen3:14b

Measured with [`summaries/`](summaries/README.md) on GitHub's processors, `dev` at fc1f319. "Redo" is the same
meetings once more with another seed, as **Redo summary** does.

| | Invented (9) | Redo (9) | AMI (7) |
| --- | --- | --- | --- |
| Decisions found | 24 of 29 | 26 of 29 | 9 of 38 |
| Tasks found | 38 of 44 | 37 of 44 | 10 of 27 |
| Not in its list, but a word of it in the text | 11 | 7 | 31 |
| Items not on the list | 1 | 0 | 18 |
| Items in the other list | 16 | 20 | 3 |
| Fell for a trap | 0 of 36 | 1 of 36 | |
| Owner right in the app | 29 of 38 | 26 of 37 | |
| Owner in its place, elsewhere, wrong in the model's line | 33, 4, 1 | 31, 5, 1 | |
| Deadline right in the app | 15 of 32 | 15 of 30 | |
| Deadline in its place, elsewhere, wrong in the model's line | 26, 6, 0 | 24, 1, 2 | |
| Owner or deadline wrong in the app | 0 | 0 | |
| In the meeting's language | 3 of 9 | 3 of 9 | 7 of 7 |
| Ticks kept after Redo summary | 6 of 34 | | |
| Minutes for each | 6 | 4 | 52 |
| Tokens in, out for each | 1,760, 600 | 1,760, 660 | 11,160, 3,490 |

**The language is wrong (#228).** Each meeting that is only in Norwegian, German, Swedish or Danish got an
English summary. The two English ones and the one that mixes Norwegian and English were right.

**The app loses owners and deadlines (#219).** It showed three of four owners and half of the deadlines, and
never a wrong one. Of the 17 deadlines missing in the first run, the model had written 11 where they belong
("before Christmas", "tonight", "week 2"), and 6 inside the task with "not stated" after it. Of the 9 missing
owners, 4 were two people who share a task, 4 stood first in the line, and one was wrong in the line. In Redo
the model also gave one task to the wrong person, and two deadlines in the wrong year: 2026-01-08 for a
meeting in December 2026.

**Redo summary loses the ticks (#222).** 28 of 34 ticked action items came back as new ones, nearly all
because the model words them in another way each time.

**Long meetings are thin.** In the AMI meetings a quarter of the decisions and a third of the tasks that
people noted are in the lists. How much of the rest the text says was not read by hand. Many of AMI's
decisions are facts from the start of the project, such as the price, so read these numbers against another
run and not as a mark. In one meeting the model found no action items and wrote that in a sentence, which the
app shows as an action item (#246). The eighth meeting, ES2008b, has no number: Ollama stopped with an error
after two hours.

**Tasks are also listed as decisions.** That is most of "in the other list". Nearly all of them are in the
right list too.

**Not seen here:** what #217 mended, German, Swedish and Danish headings, because the model wrote those
summaries in English. The code before it reads these answers the same.

**How sure it is.** The same code and the same seed gave other words in 5 of the 9 meetings in another run,
since GitHub's machines differ, and one more or fewer found in most rows. Every item of two runs was read by
hand. In the first the count was wrong for 6 of 160 items of the invented meetings and 6 of 32 of AMI, and the
patterns were mended. In the answers that were new in the next run it was wrong for 1 of 85 and 5 of 30,
mended too. A review then found one decision in the wrong year that had counted as right. So trust the
invented meetings more.

**Temperature 0 was tried first**, to get the same answer each time. One long meeting then ended without a
summary ("did not shorten the text"), with answers of 3,700 tokens. With the model's own temperature it went
well.

## 2026-12-24, telling voices apart

`voices.py` with Nemotron 3 Diarization and OpenVINO 2026.5.1, 263 recordings (13 hours), nobody saying
how many people there were:

| Recordings | Right number of people | Too few | Too many | Right person | Worst |
| --- | --- | --- | --- | --- | --- |
| English, group | 8 of 16 | 8 | 0 | 91.0% | 78% |
| English, one person | 31 of 31 | 0 | 0 | 100.0% | 100% |
| English, two people | 23 of 25 | 0 | 2 | 96.5% | 83% |
| English, two people, 2 min | 14 of 17 | 0 | 3 | 94.9% | 84% |
| Norwegian, group | 12 of 12 | 0 | 0 | 100.0% | 100% |
| Norwegian, one person | 37 of 37 | 0 | 0 | 100.0% | 100% |
| Norwegian, two people | 49 of 49 | 0 | 0 | 100.0% | 98% |
| Norwegian, two people, 2 min | 28 of 28 | 0 | 0 | 100.0% | 100% |
| Norwegian, two people, one far away, 2 min | 48 of 48 | 0 | 0 | 100.0% | 99% |

**Two people are never taken for one** in the 167 recordings of two. In English meetings with a group the
app shows too few in half: mostly its own rule, which hides who says less than a tenth of what the longest
speaker says. Without that rule, recordings of one or two people get voices too many.

**With the number filled in** (`--given`) all recordings of one and two people have the right number, and
the right person is as often or more often on a line. In 3 of the 16 English groups the count differs,
each time over someone who spoke for less than five seconds in ten minutes.

**Against the earlier model**, on 97 recordings made the same way, before this script (it takes about ten
times as long, so not on all):

| Recordings | Earlier, right number | Nemotron 3, right number | Earlier, right person | Nemotron 3, right person |
| --- | --- | --- | --- | --- |
| English, group | 0 of 4 | 0 of 4 | 93.8% | 95.6% |
| English, one person | 11 of 14 | 14 of 14 | 94.2% | 100.0% |
| English, two people | 15 of 22 | 19 of 22 | 91.4% | 94.6% |
| Norwegian, group | 4 of 5 | 5 of 5 | 90.3% | 100.0% |
| Norwegian, one person | 14 of 14 | 14 of 14 | 100.0% | 100.0% |
| Norwegian, two people | 35 of 38 | 38 of 38 | 97.4% | 100.0% |

No kind of recording got worse, with or without the number given.

**Short recordings.** The same recordings in pieces of one minute, no number given, where the second person
says at least a tenth: all 188 Norwegian pieces with two people had two. Of 77 English ones 65 had two, 5 had
one and 7 had three. All 175 pieces of one person had one. The same pieces with a quarter to three quarters of
a second of silence in front gave other answers now and then, but as many had too few people, so hearing a
recording twice does not help.

**How much the model hears at a time.** Two invented voices of the test rig, one right after the other in a
recording of a minute, were taken for one in 12 of 60 tries. With half as much at a time (170 steps instead of
340) that never happened, and with twice as much always. But with 170 steps 3 of 105 English pieces with one
person got two, against none, and the pieces with two real people were not better. So it stays at 340.

**Watch out.** OpenVINO 2026.5.1 reads the published ONNX graph without an error, and then only about 80 %
of the moments agree with ONNX Runtime. With the graph that ships in the app it is over 99.9 %. Run this again
with every new version of OpenVINO or the model.

**Not covered:** more than six people, and laptop microphones. The recordings of two are cut from longer
ones, "far away" is made by editing the sound, and the model was trained on other meetings of the same
English collection.

## 2026-12-24, the call in the microphone

Measured with `echo.py --every 8`: 23 loudspeakers and microphones of the AEC Challenge. The others speak
first, then the person and the others at once. The person's words are compared with what the model writes
of the person alone.

| | Before | With the call taken out |
| --- | --- | --- |
| Words of the others written as the person's | 506 | 12 |
| The person's words wrong while both talk | 54.7 % | 13.8 % |

The same with `--slips`, where the two tracks slip against each other twice:

| | One delay per half minute | With each slip found |
| --- | --- | --- |
| Words of the others written as the person's | 286 | 14 |
| The person's words wrong while both talk | 51.2 % | 15.3 % |

The first column depends much on where the slips fall. Other slips gave 102 words and 18.8 %, and one device,
where the model wrote the same words again and again, gave 71 of the 286. The second column had 13 and 17.7 %
with the other slips.

Most devices leave nothing of the others. The rest have a loudspeaker that distorts, or a delay that
changes all the time. A person much quieter than the loudspeakers loses more words.

## 2026-12-23, first run

| Sample | Wrong words | Largest reasons |
| --- | --- | --- |
| Norwegian parliament, 20170207 | 14.2 % of 635 | misheard, left out |
| English meeting ES2004a | 20.7 % of 381 | cut away, two people at once, misheard |
| English meeting IS1009b | 16.1 % of 735 | left out, misheard, two people at once |
| English meeting TS3003c | 9.6 % of 450 | misheard, left out, added |

Many of these are harmless: "going to" for "gonna", "25" for "twenty five", and half words nobody would
want in a transcript.

**Quiet recordings (fixed).** Voice detection misses quiet speech. ES2004a lowered by 30 dB lost every
word; with the track raised before voice detection it had 30.7 % wrong. Recordings at an ordinary level
are not touched. Raised white noise, hum and the room sound between words gave no false speech. A
microphone that picks up the other side of a call: see 2026-12-24.

**Invented subtitle credit (fixed).** The Norwegian sample ended with "Teksting av Nicolai Winther", which
nobody said. Such lines are now left out: 14.2 % became 13.5 %.

**Not worth changing now.** At an ordinary level voice detection cuts away 0.8 % of the words in 20
minutes of each English meeting. A lower threshold saves some of them but gives the model more silence, in
which it invents text.

## Next

1. Words lost when two people talk at once, and people far from the microphone.
2. The word list: whether names come out right more often with it, on samples with many names.
3. A larger model for the hard parts only, weighed against the time it takes.
4. More samples, real Norwegian meetings above all.
