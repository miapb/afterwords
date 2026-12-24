# Transcript quality results

Newest first. Measured with `run.py` and the shipped speech model on a processor, not on built-in
graphics. Each sample is one five-minute recording, so a difference of a few words means nothing.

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
