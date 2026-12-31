# Quality results

Newest first. Transcripts are measured with `run.py` and the shipped speech model on a processor, not on
built-in graphics. Each sample is one five-minute recording, so a difference of a few words means nothing.

## 2026-12-31, talk that the speech model leaves out

**Up to half a minute of talk was missing, and nothing showed it (#715).** For a piece of up to 30 seconds the model can
write one short line and then nothing more, or only dots. The app now looks for speech without a word and hears it again
from up to four starting points. What comes twice alike goes into the transcript. Half an hour in each language, put
together from recordings of real people: speeches in parliaments (VoxPopuli, RixVox, FT Speech), in Norwegian
conversations (NB Samtale). On a processor:

| Language | Missing stretches | Longest | Missing in all | Words lost before | Words lost now |
| --- | --- | --- | --- | --- | --- |
| Dutch | 7 | 30 s | 124 s | 15.3 % | 9.0 % |
| French | 3 | 27 s | 55 s | 11.2 % | 8.2 % |
| Danish | 2 | 12 s | 16 s | 11.2 % | 10.7 % |
| German | 3 | 5 s | 12 s | 7.5 % | 7.0 % |
| Swedish | no whole sentence | | | 13.8 % | 13.7 % |
| Norwegian | no whole sentence | | | 26.2 % | 26.2 % |
| English | none | | | 6.5 % | 6.5 % |

A stretch is 2.5 seconds or more of speech in which somebody says a sentence and no word is written. The transcripts of
the parliaments are tidied, so many of the words that count as lost were never said.

- **Not all of it comes back.** Two of the Dutch stretches, of 3 seconds each, stay lost: there are fewer than five
  words in them, and so few can be made up twice.
- **One time more is not enough.** From where the words stop, nine seconds of Dutch talk gave "Dank u wel." once more,
  and French that was hard to hear gave words that nobody said. Started some seconds earlier, the same talk came.
- **No made-up words in noise.** Sentences of each language with 50 kinds of noise between them (ESC-50, ten seconds
  each), 14 minutes in each language: the words written in the noise are the same with and without the change, 0 to 2 in
  each language. The 13 noises that voice detection takes for talk, such as a crying baby and a siren, were also given to
  the model alone. It writes 0 to 58 words in them, and the change adds none.
- **Singing.** Ten clips of songs, half a minute each, in which voice detection finds talk: 0 to 16 more words in each
  language, all of them sung. For singing the model also made up the credits of subtitles, in Swedish and Danish twice
  alike. Those lines are now left out, also where the model writes them at once.
- **It takes longer where talk is missing.** Per ten minutes of sound, of which writing takes 60 to 130 seconds: Dutch 14
  to 33 seconds more, Norwegian 4 to 31, French 0 to 18, Danish 0 to 13, Swedish 0 to 8, German 0 to 6, English none.
  Sound that is taken for talk and has no words costs two short pieces or more each time. At most four pieces are heard
  again, and one more for each half minute of talk, so in a recording full of noise a stretch can miss its turn.
- **When the words were said** is how two answers are compared. The times of 3,067 words in the seven languages, heard
  from different starting points: 99 % less than 0.2 seconds apart, 0.5 % more than half a second.
- **Read sentences had none.** FLEURS, ten to thirty minutes each in French, Dutch, Swedish and Danish.

**Not measured:** ordinary meetings, and how long it takes on a graphics chip, also for live text.

## 2026-12-30, two languages in one meeting

**A meeting that changes language half-way says so (#568).** Before the words, one stretch of at most 30 seconds of each
quarter of the recording is heard once more, and what is beside one in another language. Two side by side, or three
anywhere, make a second language. Recordings of 4 to 6 minutes, put together from the test rig's invented lines in seven
languages, on a processor:

| Recordings | Right |
| --- | --- |
| Two languages, half each: English and Norwegian both ways, German and English, French and Dutch, one where nobody pauses, one with two tracks | 6 of 6 |
| The same without the one where nobody pauses, other lines | 5 of 5 |
| Two languages, the second for one minute of six | 2 of 4, the others say nothing |
| One language, clean: English, Norwegian, Swedish | 3 of 3 say nothing |
| One language, seven of them, only 300 to 2,600 Hz and noise a little louder than the voice | 7 of 7 say nothing |
| The same with noise twice as loud as the voice, seven of them | 6 of 7, Danish was heard as English and gets a wrong note |
| English and Norwegian with noise a little louder than the voice, somebody with Norwegian meetings | 1 of 1 |
| The same with noise twice as loud | Heard as Swedish |

- **Passes.** Four for one language, four to six for two.
- **Neighbours.** With noise, Norwegian was heard as Swedish. The language of the person's other meetings now decides
  between neighbours, unless three stretches say the same.
- **Not measured:** real meetings, people who mix two languages in one sentence, and neighbours other than the Nordic ones.

## 2026-12-28, silence around a call

**A late line with the wrong name, and still an early one now and then (#542).** The voice model gets the recording
without the silence before the call since #524, but that was cut off in whole tenths of a second. What was left of it,
70 to 100 ms, could still give the early line the wrong name. And after a silence behind the call, one of its last
lines could get the other person's name. Now both are left out to the hundredth of a second (`core/gaps.py`).

The invented call of the test rig in seven languages, each with 50 different lengths of silence before it (up to 2.5
seconds) and after it (up to 2.5 seconds). Calls with a wrong name:

| | Norwegian | English | Swedish | Danish | German | French | Dutch |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Before | 2 of 50 | 14 | 0 | 1 | 0 | 0 | 0 |
| Now | 0 of 50 | 0 | 0 | 0 | 0 | 0 | 0 |

- **The calls of #524 with a beep before them, and with silences in them** (252 calls): right in all but 7, the same ones
  as before. The test rig's call begins with a second of silence since #530, so a beep is now followed by a second
  more than in the table below.
- **A room after noise removal** (`one-room-far-cleaned`), with ten lengths of silence before it: all names right. With
  only 20 to 90 % of its pauses silent, 2 of 30 recordings have a wrong name or one person too few, as before.
- **Real recordings as they are** (all 263 of `voices.py`): 116, all Norwegian, begin or end with some silence that is now
  cut off differently. All have the right number of people. In one, 2 % of the speech has a wrong name that it did not
  have before. In the other 115 nothing changes.
- **Real recordings with silence put before and after them** (every fourth, 66): the number of people is right in 64, as
  before, and 98.7 instead of 98.9 % of the speech has the right name. One English recording makes the difference, where
  the model hears a third person who isn't there, before and now. Made to sound as on a phone, the names are right for
  97.6 instead of 97.2 %, and the number of people in 62, as before.
- **Real recordings with silent pauses** (66, everything 30 or 40 dB below the loud parts made silent): as before, and one
  recording has 6 % more right names.
- **The installed Windows app**, which records the call itself: 41 of 42 calls in seven languages are right. In the
  other, an early French line got the wrong name; its sound was not kept. The sound of 35 of these calls was put through
  both versions again: 3 calls with a wrong name before, 0 now. With 20 to 110 ms lost somewhere in the French one
  (#576), 4 of 36 before and 0 now.
- **A recording without silence** at its start or its end is not touched.

## 2026-12-27, silence before a call

**An early short line with the wrong name (#524).** Before a call begins there is often complete silence in the
recording, far quieter than the hiss of the call itself. After it, also when it lasts only 0.2 seconds, the voice
model gives somebody who says little in the first half minute the name of whoever spoke before. Now it begins to
listen where the sound begins, and a later silence of about half a second or more is filled with the longest quiet
moment of the recording itself (`core/gaps.py`). A recording without such a moment, where the pauses are all silent,
keeps its later silences, and there the wrong name can still come. One where more pauses are silent than not keeps them
too, with the same risk.

The invented call of the test rig in 35 versions: with 0 to 60 seconds of silence before it (23), with a beep and 0.6
to 8 seconds of silence before it (8), and with 0.4 to 3 seconds of silence after its first line (4). Right means that
every line has the name of the person who said it:

| Call | Silence, before | now | Beep and silence, before | now | Silence later, before | now |
| --- | --- | --- | --- | --- | --- | --- |
| Norwegian | 7 of 23 | 23 | 1 of 8 | 8 | 1 of 4 | 4 |
| English | 9 of 23 | 23 | 2 of 8 | 8 | 1 of 4 | 4 |
| Swedish | 8 of 23 | 23 | 1 of 8 | 8 | 1 of 4 | 4 |
| Danish | 12 of 23 | 23 | 1 of 8 | 8 | 1 of 4 | 4 |
| German | 8 of 23 | 23 | 3 of 8 | 8 | 1 of 4 | 4 |
| French | 6 of 23 | 23 | 2 of 8 | 8 | 1 of 4 | 4 |
| Dutch | 9 of 23 | 23 | 2 of 8 | 8 | 1 of 4 | 4 |

- **Many silences at once.** The same call with 0.3 seconds of silence before it and 1 to 11 silences of 10 ms to 1.5
  seconds at any place, 12 calls in each language (84): before, every one had a line with the wrong name or only one
  person. Now none has.
- **Where most pauses are silent (#549),** as when a program removes noise, noise in them did harm. In
  `one-room-far-cleaned`, with ten lengths of silence before it, 20 of 160 lines got the other person's name. Now none
  does, as before #524. With only 20 to 90 % of its pauses silent (30 recordings), 15 had a line with the wrong name or
  only one person. Now 2 have, before #524 it was 1. Real recordings (every third of `voices.py`, 88) with everything
  30 dB below their loud parts made silent: 13 are now as before #524, with the right number of people in all. With the
  noise it was right in 12 of them, but 99.3 % of the speech had the right name, now 97.5 %. Calls with a few silences
  are as good as in the table. So are calls after 2, 5 or 9 ringing tones with silence between them, in all seven
  languages, but for one case: after 9 tones, a call of half a minute has more silent pauses than others, and gets a
  wrong name as before #524.
- **In the installed Windows app** (`test (phone)`), 93 to 100 % of what is said has the right name in 14 calls in two
  runs, in seven languages, and the early line is right in all 14. Before it was 86 to 93 % in 25 calls, and the early
  line was wrong in all 25. A later line can still get the wrong name now and then: in 2 of the 14 calls, before in 8 of
  25. The voice model alone does not show it with the same call, so something in how the sound reaches the app does it.
- **Real recordings with 3 seconds of silence before them.** Every fourth recording of `voices.py` (66), made to sound
  as on a phone. The number of people is the same in all of them. Speech with the right name, before and now: English
  with two people 97.4 and 97.2 %, English groups 80.8 and 81.6 %, Norwegian with two people 98.5 and 99.2 %, Norwegian
  groups 95.0 and 99.9 %. They now get exactly what they get without that silence, so a single recording can also be a
  little worse than before: three English ones and one Norwegian one are, by 1 to 3 %.
- **The 263 recordings as they are:** 114 of them, all Norwegian, have such silences, most only at the start. All
  have the right number of people, and as many right names as before. The others are not touched.
- **Gaps of half a second inside speech (#461)** in the five invented calls: two people in all five, before in two.
- **Time:** nothing is heard twice, so it takes as long as before.
- **Tried and not used:** letting the model hear further ahead in the first piece, up to a minute, which changed
  nothing, and noise that is only made to be like the recording's own, which did not help after the first line.

## 2026-12-27, a pause inside a line

The speech model can write what somebody says before and after another person's answer as one line, mostly when it
writes no full stops. The answer then stood after all of it (#527). Now a line is cut where 2 seconds or more pass
between two of its words (`cut_at_pauses` in `core/word_times.py`). Finished transcripts from the same answers of the
speech model, before and after the cut. "In the wrong place" are words that stand before a line of the other track which
was over when they were said:

| | Lines before | Lines now | Words in the wrong place, before | Now |
| --- | --- | --- | --- | --- |
| The test rig's call over a phone line, seven languages, four starts each | 410 | 424 | 288 of 5,356 | 0 |
| 36 invented calls of a minute that break off in the middle of a sentence | 586 | 773 | 270 of 4,032 | 69 |
| Other talk in nine languages, 85 minutes | 815 | 817 | | |

- **The call over a phone line.** English had 6 such lines, German and French 4 each, and Dutch, Norwegian, Swedish and
  Danish none. The words were 4.6 to 5.6 seconds apart there, and in no other line more than 0.7.
- **Ordinary pauses cut next to nothing.** The other talk is three English meetings (AMI), Norwegian parliament (NPSC)
  and read sentences (FLEURS), with good sound and over a poor line. Two lines were cut: one where somebody hesitates
  for 3 seconds, and one where the model had left out a whole sentence in the middle.
- **What stays.** An answer in a shorter pause than 2 seconds still stands after the line around it. A line in a language
  that is written without spaces, such as Japanese, is not cut.
- **Live text** leaves out the same words that were heard twice as before, in all 859 parts of its recordings (#399).

## 2026-12-27, a stuck speech model, and silent gaps in the sound

**Stuck inside a line (#466).** The speech model can write a syllable or a few words over and over within one line
until it may write no more. What was said meanwhile was lost, and hundreds of letters stood there. Now that part is
heard again (`core/loops.py`). 60 invented phone calls, 12 in each language, with holes as from noise removal, so that
the model gets stuck often. Wrong words were never more than before:

| Calls | Stuck before | Stuck now | Words too many before | Words too many now |
| --- | --- | --- | --- | --- |
| Norwegian | 0 | 0 | 49 | 49 |
| Swedish | 3 | 0 | 281 | 15 |
| Danish | 1 | 0 | 108 | 14 |
| German | 2 | 0 | 464 | 17 |
| English | 3 | 0 | 1,627 | 27 |

The calls are so poor that most words are lost either way (5,171 of 6,684 before, 5,129 now). In two better recordings
that get stuck every time, 26 seconds of speech are back. In 24 recordings of invented voices who really say a word
many times, only lines of more than 800 letters changed. In the test rig's calls nothing changed (97 stretches).

**Silent gaps (#461).** With complete silence inside speech now and then, the voice model takes two people for one, but
only when the sound is as on a phone. The gaps, 10 ms to half a second, are now filled with the sound around them
(`core/gaps.py`). Every fourth recording of `voices.py` (66), made to sound as on a phone (300 to 3,400 Hz, 8 bits, a
hiss), with a gap about every 4 seconds, nobody saying how many people there were:

| Recordings, right number of people | No gaps | 50 ms, before | 50 ms, now | 200 ms, before | 200 ms, now |
| --- | --- | --- | --- | --- | --- |
| English, two people | 13 of 13 | 8 | 13 | 4 | 13 |
| English, group | 1 of 2 | 1 | 1 | 0 | 1 |
| Norwegian, two people | 33 of 33 | 6 | 33 | 1 | 33 |
| Norwegian, group | 4 of 4 | 0 | 4 | 0 | 4 |
| One person | 14 of 14 | 14 | 14 | 14 | 13 |

- **With good sound** the same gaps of 50 ms do no harm: the number is right in 64 of 66, without them in 63.
- **How often real recordings have such gaps.** None of the 263 recordings of `voices.py` (13 hours) is completely
  silent for 10 ms to a second, and the 141 minutes of NB Samtale are once. The recordings that people made with their
  own devices for Microsoft's echo challenge often are: every 4 seconds or more often in 81 of 1,015 from the
  microphone, from 47 of 259 devices, and in 59 of 770 of what came over the call.
- **A gap need not be quite silent.** A phone line leaves a few steps of 16 bits in it, so it counts as one when it is
  57 dB below the loud parts and 12 dB below the quiet moments of the recording. That finds the gaps in the calls of
  #461 too, and two people in all five languages, before one.
- **The other recordings are no worse.** 89 of the 263, all Norwegian, have pauses so quiet that they are filled too.
  All 89 have the right number of people, as before, and as many right persons.
- **Tried and not used:** a faint hiss under everything the voice model hears. It mended all invented calls, but made
  real recordings worse: English with two people 32 of 42 right, before 37.

**A word over and over where nobody talks (#352).** Such a row of lines gives no extra person any more, and is left out
when it is far quieter than the rest (16 dB). In `one-room-far` and `one-room-far-cleaned` the person who sits far
from the microphone is still found, with every line. The model writes such rows rarely: a voice far away after noise
removal gave them in 3 of 43 made-up sounds, such as "I'm sorry." six times, but not as part of a whole recording. The
tests hold the row itself.

## 2026-12-27, summaries in French and Dutch

Measured with [`summaries/`](summaries/README.md) for #218: qwen3:14b on GitHub's processors, on two new invented
meetings, one in French and one in Dutch. They are the bakery meeting that German, Swedish and Danish have too, so
those are beside them, from the run of 2026-12-25, read with the same code. "Redo" is the same meetings once more.

| | French and Dutch (2) | Redo (2) | German, Swedish and Danish (3) |
| --- | --- | --- | --- |
| Decisions found | 4 of 4 | 4 of 4 | 6 of 6 |
| Tasks found | 6 of 8 | 6 of 8 | 9 of 12 |
| Owner right in the app | 6 of 6 | 6 of 6 | 5 of 9 |
| Deadline right in the app | 6 of 6 | 6 of 6 | 6 of 9 |
| Owner or deadline wrong in the app | 0 | 0 | 0 |
| In the meeting's language | 2 of 2 | 2 of 2 | 3 of 3 |

**The task that is missing** is the same one everywhere: two people who take the till together. The model writes it
among the decisions, in French and Dutch both times.

**One heading was not known.** One of the two French answers has its tasks under "Éléments à traiter", and "dès
demain" got no date. Both are mended, and the numbers are from after that. Two meetings are few, so other models can
write headings that are not known yet.

A smaller model, qwen3 with 4 billion parameters, also gave each meeting a title and wrote a standup log in the right
language. Its action items were poor: a deadline within the task, and in Dutch tasks given to the wrong person.

## 2026-12-27, words that come twice where live text is cut

While somebody talks on, live text writes the recording in parts, and the next part starts where the speech model says
that a line began. When that is too early, the end of the line before it was written once more (#399). Now a word that
both lines have, from the same moment, stands there once.

Longer talk: three real English meetings (AMI), Norwegian parliament (NPSC) and read sentences in nine languages (FLEURS)
one after another, with good sound and over a poor line. And the 36 invented calls of a minute described below, with
short turns that break off in the middle of a sentence. All were cut as live text does it, from one to five starts.

| | Cuts | The same sound twice, before | Now | Changed where nothing was twice |
| --- | --- | --- | --- | --- |
| Longer talk | 507 | 12 | 0 | 0 |
| Invented calls | 147 | 1 | 0 | 0 |

- **Where it happens.** 8 of the 12 are at three places in one lively English meeting. One each is in another meeting, and
  in French, Danish and Swedish read sentences. The one in the calls is Danish. It was one word to five words, such as
  "the things we thought of." and then "thought of so maybe".
- **At all 13 those words stand there once now, as they were said** by the reference.
- **Also where the recording ends.** In the English call over a poor line, played through the whole of live text, the rest
  written after the recording began with "speak Catalan," once more. The app could not tell: the model gives "and..." at
  the end of one line and "...then" at the start of the next as one word, and from there on no line of that stretch had
  the times of its words. Such a word is now parted. In the calls 129 of 1,518 lines had no times, and now 4.
- **Finished transcripts keep every line.** The 72 tracks of the calls have the same 586 lines, before and now. 14 that
  begin with three dots start nearer to when they were said: 0.4 seconds off, it was 2.1.
- **Words that are said again stay.** "Okay." at the end of one line and the start of the next, 48 seconds later, is
  still there twice.
- The model gives the last word of a line the same end in both parts, or 180 to 200 ms apart. The same word of another
  sound ended at least 700 ms apart. The limit is 250 ms, and the word has to begin before the first one ended.

**What stays:** when somebody stops in the middle of a sentence, the model can also write the next word before it is said,
or the last one once more after the pause. That is so at 12 of the 147 cuts in the calls, and was the Danish case in #399.
In the longer talk it is one "the". It is not the same sound, so nothing tells it from a word that was said twice. Two
short lines that are both heard twice stay twice as well; there were none.

## 2026-12-26, speech that sounds as on a phone

Voice detection missed much of a voice without its bass, as on a phone or a small headset (#394). Now it listens a
second time, to a copy with the bass made again (`core/speech_bass.py`). How sure it has to be, 50 %, is as before.

36 invented calls of a minute between two people with short turns: 12 talks, each with headsets, over a loudspeaker
and over a poor line. They are people talking from NB Samtale (CC0), and read sentences from FLEURS (CC BY 4.0). The
poor line lets through only 300 to 3,400 Hz, from an echoing room, with hiss 15 dB below the speech. The shipped speech
model ran on a processor. "Found" is the share of the speech that reaches the speech model.

| The other person over a poor line | Calls | Found before | Found now | Wrong words before | Wrong words now |
| --- | --- | --- | --- | --- | --- |
| Norwegian, people talking | 4 | 58 % | 100 % | 64 % | 40 % |
| Norwegian, read | 1 | 83 % | 100 % | 41 % | 15 % |
| Swedish, read | 2 | 88 % | 100 % | 44 % | 32 % |
| Danish, read | 2 | 61 % | 99 % | 75 % | 70 % |
| Icelandic, read | 1 | 89 % | 100 % | 100 % | 100 % |
| German, read | 1 | 31 % | 99 % | 82 % | 28 % |
| English, read | 1 | 90 % | 100 % | 50 % | 43 % |
| All | 12 | 68 % | 100 % | 64 % | 45 % |

- **It is the same for more languages.** 25 read sentences each in Norwegian, Swedish, Danish, Icelandic, Finnish,
  English, German, Dutch and French, with only 300 to 3,400 Hz: 86 to 100 % found before, 100 % now. The worst
  recording of each language was at 0 to 100 % before, and at 94 % or more now.
- **It is better while recording too.** Six of these calls with live text, wrong words of the other person before the
  stop, words not written yet counted as wrong: 74 % before, 56 % now (German 88 and 50 %, Norwegian 83 and 51 %, Danish
  78 and 59 %, English 62 and 55 %, Swedish 42 and 36 %, Icelandic 85 and 89 %, 2 words). The own words: 43 and 43 %.
- **With good sound there are as many wrong words as before.** Headsets: 24 % of the own words and 27 % of the other
  person's. Over a loudspeaker: 27 % and 26 %. Single calls go up or down by at most 4 words. In five minutes each of
  three real meetings, a speech in parliament and read sentences the same stretches are found, but for 0.2 seconds.
- **Silence, hiss, a fan, typing and music gave no words,** before and now: 8 pieces of music without a singer, as they
  are, 20 dB lower and with only 300 to 3,400 Hz. A song with a singer gave
  36 words before and 40 now, all sung. With only 300 to 3,400 Hz it gave three that nobody sang, before and now.
- **Other sounds give a few more words that nobody said.** 25 kinds of real noise (ESC-50, two minutes each), a bird, a
  whale and a dog, as they are and 20 dB lower, nearly two hours in all: 27 words before, 35 now. Eight pieces went from no
  word to one: a sneeze (twice), a sip, pouring water, snoring, a crying baby, the bird and the whale. A siren gave 4
  words and now 6, laughing 13 and now 11. A clock gave 6 and a vacuum cleaner 1, before and now. With only 300 to
  3,400 Hz, one hour: none before, 5 now (a cough, a siren and a crying baby).
- **A lower limit was no good.** Counted in moments of 32 ms, in ten of the calls: 30 % found before, 77 % with a limit
  of 20 % instead of 50 % (18 % in the worst call), and 88 % in the copy with bass alone (73 % in the worst). Of the
  noise and music, 20, 54 and 5 seconds were taken for speech.
- It takes about 2 seconds more for half an hour of sound, twice that for a quiet track, and for three hours 0.2 GB
  more memory.

**Not measured:** a real call over a phone or a small headset. With such sound the speech model still mishears many
words.

## 2026-12-26, the language of a meeting with poor sound

Two Norwegian calls came out as Swedish and Icelandic (#353). The language was decided once, from the first 15
seconds of speech. Now it is heard in stretches from all of the recording, and their halves when they differ. The
speech model mixes up Norwegian, Swedish, Danish, Icelandic and Faroese, so one of these that is new to the person
counts only when three votes and three fifths of the sound heard as one of the five agree on it. That holds in the
same way for each of the five. The finished transcript goes by the whole recording, also when there was live text in
another language.

200 invented meetings of 90 seconds: read sentences from FLEURS and, for Faroese, from Ravnursson (both CC BY 4.0),
and for 34 of the 54 Norwegian ones people talking, from NB Samtale (CC0). They sound as over loudspeakers: only
300 to 3,400 Hz, a room, noise 5 dB below the speech, and moments that drop out. The shipped speech model on a
processor heard stretches of 15 or 30 seconds, and the app's own rule read its answers. The table is for the finished
transcript, where the same rule holds with and without live text.

| Right with poor sound | Before: the first 15 seconds | Now, meetings in Norwegian and English before | Now, no meetings before | Now, meetings in the same language before |
| --- | --- | --- | --- | --- |
| Norwegian | 46 of 54 | 52 of 54 | 51 of 54 | 52 of 54 |
| Swedish | 21 of 27 | 26 of 27 | 26 of 27 | 27 of 27 |
| Danish | 22 of 28 | 25 of 28 | 27 of 28 | 28 of 28 |
| Icelandic | 20 of 22 | 22 of 22 | 22 of 22 | 22 of 22 |
| Finnish | 10 of 10 | 10 of 10 | 10 of 10 | 10 of 10 |
| English | 15 of 15 | 15 of 15 | 15 of 15 | 15 of 15 |
| German | 9 of 14 | 14 of 14 | 14 of 14 | 14 of 14 |
| Dutch | 7 of 10 | 10 of 10 | 10 of 10 | 10 of 10 |
| French | 8 of 10 | 10 of 10 | 10 of 10 | 10 of 10 |
| Faroese | 0 of 10 | 0 of 10 | 0 of 10 | 2 of 10 |

- **With poor sound the model guesses, and it shows.** With good sound a stretch and each half of it get the same
  language. With poor sound the halves of a Norwegian stretch are heard as Swedish, English or Icelandic.
- **No Norwegian meeting comes out as Icelandic** in the finished transcript for somebody with Norwegian meetings, not
  one of the 54. With two votes instead of three, 1 of 29 recordings of only 30 seconds did.
- **What is new to somebody is a little harder.** For somebody with only Swedish meetings, 49 of 54 Norwegian ones
  are right. For somebody with only Danish or Icelandic ones, 26 of 27 Swedish ones are. The three Danish meetings that
  went wrong were heard in stretches of 15 seconds, and had no three votes for Danish.
- **The rule was checked on meetings it was not made from.** It was chosen on 151 of these, and then tried on the
  other 49, in Norwegian (19), Swedish, Danish and Icelandic (10 each). Each was tried for people who have meetings only
  in the other languages. An earlier rule of the same day let Icelandic count only for somebody with Icelandic meetings
  or with none in the five, asked for two thirds of the sound, and kept the language of the live text more easily.
  With live text, 32 of 40 tries in Swedish were right with it and 40 of 40 now, in Danish also 32 and 40, in Icelandic
  0 and 40, and in Norwegian 54 of 57 both times. Two of the ten Swedish meetings have just enough votes, three fifths.
  The step from two votes to three, for the short recordings, came after these 49 had been looked at.
- **Faroese is never heard.** The speech model takes it for Icelandic, English or German.
- **A model made only for languages did not help.** SpeechBrain's (ECAPA-TDNN, VoxLingua107, Apache 2.0, 85 MB) was
  right for 218 of 220 stretches with good sound. With this poor sound it called most of them Norwegian: right were 0 of
  30 German stretches, 1 of 30 French and 12 of 30 Swedish ones.

Measuring also found a crash (#357): asked for one token with word times, the engine ended the process on one of
these stretches.

**Not measured:** real calls, meetings in two languages, and calls with only short, single words. The stretches were
cut at fixed times, so speech that voice detection misses with such sound (#394) is not in these numbers.

## 2026-12-26, voices after the sound is converted to 16 kHz

The app keeps sound at 16 kHz. Until now it converted 48 kHz without removing the tones above 8 kHz, which then fold
back into the speech as noise (#349). The earlier measurements of the voice model used recordings that came at 16 kHz,
so they did not show it. "Now" is with the `LowPass` in `recorder/core.py`.

Real voices: 15 people from VCTK (48 kHz, read sentences, CC BY 4.0), put together by a one-off script as talks of up
to 75 seconds, two people taking turns, every one with every other.

| | Before | Now |
| --- | --- | --- |
| Two people found, of 105 pairs | 99 | 105 |
| Two found, and over 90 % of the speech with the right one | 96 | 104 |
| Speech with the right person | 96.9 % | 99.8 % |
| One person found, of 15 who talk alone | 15 | 15 |
| Wrong words of 1,814, ten of the people | 25 | 27 |

- A film with two invented voices, as Windows reads it and started at 36 slightly different moments: both people in
  1 before, in 36 now.
- In ten made-up calls through loudspeakers, the others' voices in the microphone became 57 dB weaker, before 51 dB.
- An hour of a 48 kHz stereo device takes about 10 s of one processor core for a track, before 7.5 s. The slowest
  block of 50 ms took a few milliseconds.
- Two wrong words more of 1,814 mean nothing: with a slightly weaker filter it was one fewer.
- Read sentences in a quiet room are easier than a meeting. Nothing here says how much a real call gains.

## 2026-12-26, summaries that say "I"

The app now asks for the first person about whoever recorded, after the transcript (#328). qwen3:14b wrote every
meeting on GitHub's processors, first at f4c5f0a (run 51925246551) and then with other words at b8d10c4 (run
51934515689). "Before" is the same meetings in the sections below. The two runs of each meeting are taken together.

| | Before | First words | Words now |
| --- | --- | --- | --- |
| Decisions found, invented and long | 92 of 114 | 88 of 114 | 91 of 114 |
| Tasks found | 118 of 152 | 116 of 152 | 113 of 152 |
| Owner right in the app | 99 of 118 | 90 of 116 | 93 of 113 |
| Tasks given to "me", AMI, one run | 1 | 17 | 9 |

- **No summary says "the person who recorded" now.** 25 of 34 say "I", "jeg", "jag" or "ich". Most of the others don't
  mention the person or use the passive, and one calls them by the name that was said. Three have "me" in the middle of
  one sentence. Before, that was common.
- **The first words gave "me" the tasks of others.** They ended with 'write "me"' about the owner, and the model did so
  for tasks that were for everyone or for nobody. One summary also copied the example "I suggested moving the date".
  Now "me" is right in the invented meetings, but for two things that nobody took, and in six of the nine AMI tasks.
  The other three, in one meeting, were for everyone.
- **As many tasks as before, but for chance.** They are counted with the headings of #334. Without those, four of the 52
  summaries lost their whole list.

No paid service has written summaries with these words yet.

## 2026-12-25, seven languages

Measured with `run.py` and `languages.py` (#218): read sentences from FLEURS, 20 minutes in each language, on a
processor. The bar in #218 is Norwegian: no more wrong words than that.

| | Best quality | Range | Faster | Range |
| --- | --- | --- | --- | --- |
| German | 4.1 % | 3.0 to 5.2 | 11.0 % | 8.7 to 13.6 |
| Dutch | 6.3 % | 5.3 to 7.5 | 20.2 % | 16.2 to 25.3 |
| French | 6.6 % | 4.6 to 9.2 | 15.4 % | 12.0 to 19.5 |
| Norwegian | 8.4 % | 6.9 to 10.0 | 25.8 % | 23.3 to 28.6 |
| Swedish | 8.4 % | 6.7 to 10.3 | 22.7 % | 19.8 to 25.6 |
| Danish | 12.2 % | 10.1 to 14.6 | 34.5 % | 31.5 to 37.8 |
| English | 13.8 % | 8.1 to 21.1 | 26.7 % | 17.3 to 37.1 |

The range is where 95 of 100 results fall when the sentences are drawn again by chance, 2,000 times. A one-off
script did that from the `results.json` of the runs.

**German, French and Dutch are below Norwegian with both models, and Danish is above it.** Swedish is about equal.
French is the least sure of the three: its range with the best model reaches past Norwegian's result.

**The language was right every time:** in all 28 samples, and in all 252 stretches of 20 seconds with the best
model (every second stretch for Norwegian, English, Swedish and Danish) and 359 with the faster one. Dutch and
German were never mixed up. Stretches with too little speech, where the app waits for more, are not counted: 19 of
the 56 German ones, five Dutch and one French.

**English and French lose sentences to the loudness, not to the language.** FLEURS has very quiet and loud
sentences next to each other, 40 decibels apart in English, and then quiet or loud ones go missing. With each
sentence equally loud (`--level`) English has 6.3 % wrong. French goes from 7.6 to 5.0 % in three of its four
samples; the fourth crashed the speech engine (#278).

**Many wrong words are harmless:** "19" for "neunzehn", "Leighton" for "Layton", "wild card" in one word. Danish
has more that change the meaning: "førte" became "fødte", "planter" became "planeter".

**Speeches are harder.** Ten minutes in each language from the European Parliament (VoxPopuli, CC0) and the
Norwegian one (`prepare_npsc.py 20170207 20171122`). A one-off script joined the European ones, drawn by chance from
the test part, into two samples a language:

| | Best quality | Faster |
| --- | --- | --- |
| French | 9.8 % | 13.8 % |
| Norwegian | 14.4 % | 33.6 % |
| German | 15.5 % | 19.1 % |
| Dutch | 19.9 % | 27.8 % |

These say less. The European transcripts are tidied, so words that were said are often missing or changed in them,
and the clips are single sentences by many people. But in Dutch and German the best model also lost or garbled
whole sentences: 8.8 and 4.8 of the points are places with eight or more wrong words in a row, against 0.6 in
Norwegian.

**Not measured:** real meetings in these languages, and built-in graphics.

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

## 2026-12-25, summaries of OpenAI's models

Measured with [`summaries/`](summaries/README.md), once at `dev` 080aa3f, for at most 0.67 dollars in all (#305).
GPT-6.2 Sol is what the app suggests with a key from OpenAI, and GPT-6 Luna is their cheap one. Claude Sonnet 5.6 is
beside them, from the run further down, read with the same code. "Redo" is the same meetings once more.

| | GPT-6 Luna, invented (9) | Redo (9) | GPT-6.2 Sol, invented (9) | Redo (9) | Claude, invented (9) | Redo (9) |
| --- | --- | --- | --- | --- | --- | --- |
| Decisions found | 29 of 29 | 28 of 29 | 29 of 29 | 29 of 29 | 29 of 29 | 29 of 29 |
| Tasks found | 43 of 44 | 43 of 44 | 41 of 44 | 42 of 44 | 44 of 44 | 43 of 44 |
| Fell for a trap, of 36 | 0 | 0 | 0 | 0 | 0 | 0 |
| Owner right in the app | 43 of 43 | 43 of 43 | 41 of 41 | 42 of 42 | 43 of 44 | 42 of 43 |
| Deadline right in the app | 33 of 33 | 32 of 32 | 33 of 33 | 32 of 33 | 33 of 33 | 32 of 32 |
| Owner or deadline wrong in the app | 0 | 0 | 0 | 0 | 0 | 0 |
| In the meeting's language | 9 of 9 | 9 of 9 | 9 of 9 | 9 of 9 | 9 of 9 | 9 of 9 |
| Headings in the language of the text | 3 of 9 | 3 of 9 | 9 of 9 | 9 of 9 | 9 of 9 | 9 of 9 |
| Ticks kept after Redo summary | 18 of 42 | | 22 of 41 | | 25 of 43 | |
| Seconds for each | 12 | 11 | 9 | 10 | 14 | 15 |
| Cents for each | 0.1 | 0.1 | 1.2 | 0.8 | 2.7 | 2.7 |

| | GPT-6 Luna, long (4) | GPT-6.2 Sol, long (4) | qwen3:14b, long (4) |
| --- | --- | --- | --- |
| Decisions found | 26 of 28 | 28 of 28 | 20 of 28 |
| Tasks found | 32 of 32 | 32 of 32 | 24 of 32 |
| Fell for a trap, of 35 | 0 | 0 | 2 |
| Owner right in the app | 32 of 32 | 32 of 32 | 19 of 24 |
| Deadline right in the app | 24 of 28 | 23 of 28 | 9 of 20 |
| Owner, deadline wrong in the app | 0, 0 | 0, 0 | 3, 1 |
| Cents for each | 0.2 | 2.9 | 0 |

| | GPT-6 Luna, AMI (8) | GPT-6.2 Sol, AMI (8) | Claude, AMI (8) |
| --- | --- | --- | --- |
| Decisions found | 31 of 48 | 31 of 48 | 28 of 48 |
| Tasks found | 25 of 34 | 27 of 34 | 30 of 34 |
| Items not on the list | 12 | 17 | 18 |
| Cents for each | 0.2 | 3.4 | 8.0 |

- **All three find nearly everything in the invented meetings.** One to three more or fewer means nothing. Both of
  OpenAI's models give every task that changes hands in the long meetings to the right person. In the AMI meetings
  Claude finds five tasks more than GPT-6 Luna and three more than GPT-6.2 Sol, but AMI's notes are not a mark.
- **GPT-6 Luna finds as much as GPT-6.2 Sol for about a tenth of the price or less, but writes worse.** Over most
  summaries that are not in English it puts English headings (#308), also over the two long Norwegian ones, and in one
  it wrote "ikke stated". In the first run it made "say no to Nordkart, but keep the door open" into "contact Nordkart
  and keep the door open", which the count takes as found.
- **The meetings are clean text**, and the longest AMI one is under 13,000 tokens, so this says little about long
  meetings with many misheard words.
- **What they miss is mostly in another list.** The missing task is mostly the one where two people take the till
  together, written as a decision, and in one Redo a task stands in one line with another. The three decisions that
  GPT-6 Luna misses, two in the long meetings and one in Redo, are all among its tasks.
- **Every deadline that is missing was written where it belongs**, nearly all in words the app doesn't read, such as
  "next Wednesday" and "first half of May" (#306).
- Redo costs less, since OpenAI remembers the same text from the first run.
- **Redo summary loses about half of the ticks** with these models too (#222).
- Every action item stands on one line with its owner and deadline, in all 60 answers.
- Every item was read by hand, and the headings were counted by hand. The count called some right
  answers wrong, and that is mended: a shared task written once for each person, which GPT-6.2 Sol does often, a no to
  Saturday opening, a question about a student for the summer, and "rotated", taken for "rota". The numbers of the
  older runs stay the same.

**The meetings kept apart, before 0.4.0.** qwen3:14b at d7d1397, and the first time at 35919ed. Only the totals are
looked at, so that nothing is made to fit these three.

| | Before 0.4.0 | First time |
| --- | --- | --- |
| Decisions found | 11 of 13 | 12 of 13 |
| Tasks found | 11 of 17 | 12 of 17 |
| Owner right in the app | 8 of 11 | 5 of 12 |
| Deadline right in the app | 5 of 10 | 2 of 11 |
| Owner, deadline wrong in the app | 1, 1 | 0, 1 |
| In the meeting's language | 3 of 3 | 2 of 3 |

## 2026-12-25, summaries as 0.4.0 reads them, and four longer meetings

The same saved answers as in the next section, read again with `dev` at 77eefb2 (#219, #269). No model was asked, so
only what the app makes of the answers is new.

| | Claude, invented (9) | Redo (9) | qwen3:14b, invented (9) | Redo (9) |
| --- | --- | --- | --- | --- |
| Tasks found | 44 of 44, was 40 | 43 of 44, was 39 | 35 of 44, was 35 | 37 of 44, was 36 |
| Owner right in the app | 43 of 44, was 32 of 40 | 42 of 43, was 31 of 39 | 28 of 35, was 17 | 32 of 37, was 18 of 36 |
| Deadline right in the app | 33 of 33, was 19 of 29 | 32 of 32, was 19 of 28 | 15 of 29, was 8 | 19 of 30, was 9 of 29 |
| Owner or deadline wrong in the app | 0 | 0 | 1 | 0 |
| Ticks kept after Redo summary | 25 of 43, was 23 of 39 | | 7 of 35, was 7 of 34 | |

**With Claude the app now shows nearly all of what the summary says.** The one owner that is missing in each run is
the person who recorded, written as "Jeg (møteopptaker)" or "Jeg («me»)" (#273). The one task that Redo misses
stands in one line with another. Redo summary still loses ticks (#222).

**The app reads more, so it also shows more of the model's own mistakes.** In the Redo of the first run of
qwen3:14b, further down, one owner and two deadlines are now wrong in the app, where nothing was shown before.

**Four longer meetings (#275).** The nine are almost too easy for Claude, so there are four more in English and
Norwegian, three times as long, where people change their minds and hand tasks on. qwen3:14b wrote them on GitHub's
processors at 15b920e. They are read with the same code as above.

| | qwen3:14b, long (4) | Redo (4) |
| --- | --- | --- |
| Decisions found | 20 of 28 | 21 of 28 |
| Tasks found | 24 of 32 | 22 of 32 |
| Not in its list, but a word of it in the text | 14 | 14 |
| Items not on the list | 0 | 0 |
| Items in the other list | 3 | 4 |
| Fell for a trap, of 35 | 2 | 1 |
| Owner right in the app | 19 of 24 | 20 of 22 |
| Owner in its place, elsewhere, wrong in the model's line | 17, 4, 1 | 14, 6, 1 |
| Deadline right in the app | 9 of 20 | 12 of 20 |
| Deadline in its place, elsewhere, wrong in the model's line | 13, 4, 1 | 18, 0, 1 |
| Owner, deadline wrong in the app | 3, 1 | 2, 1 |
| In the meeting's language | 4 of 4 | 4 of 4 |
| Ticks kept after Redo summary | 4 of 18 | |
| Minutes for each | 15 | 7 |
| Tokens in, out for each | 4,580, 920 | 4,580, 870 |

- **A task that is handed on can go to the wrong person**, 3 of 10 times: Gunnar for the snow blower and Ali for
  asking Solveig in the first run, Marcus for the call to the school in Redo. These are the traps. Once the task is
  missing, and 6 times it is right. A walk that two people take together has only one of them, both times.
- **Some tasks are nowhere in the summary**, such as Helen calling the first aid on Friday, in both runs.
- **Some deadlines stand in their place, but the app can't read them**: "first half of May", "next Wednesday", "two
  weeks before 1 May".
- Every item was read by hand. A wrong owner in a sentence, such as "Ali skal kontakte Solveig", counts as missing in
  the model's line and as wrong in the app, since the app now reads the name.

Claude has not written these four yet.

## 2026-12-25, summaries of Claude, and of qwen3:14b told the language

Measured with [`summaries/`](summaries/README.md). Claude Sonnet 5.6 is what the app recommends, run once at `dev`
9e18866 for 1.13 dollars (#259). qwen3:14b ran on GitHub's processors at da75763, the first version that tells the
model which language the meeting was held in (#228). What a model is asked is the same in both. "Redo" is the same
meetings once more.

| | Claude, invented (9) | Redo (9) | AMI (8) | qwen3:14b, invented (9) | Redo (9) | AMI (8) |
| --- | --- | --- | --- | --- | --- | --- |
| Decisions found | 29 of 29 | 29 of 29 | 28 of 48 | 25 of 29 | 26 of 29 | 30 of 48 |
| Tasks found | 40 of 44 | 39 of 44 | 30 of 34 | 35 of 44 | 36 of 44 | 17 of 34 |
| Not in its list, but a word of it in the text | 4 | 5 | 22 | 10 | 8 | 21 |
| Items not on the list | 2 | 2 | 18 | 1 | 1 | 14 |
| Items in the other list | 0 | 2 | 3 | 8 | 12 | 4 |
| Fell for a trap, of 36 | 0 | 0 | | 1 | 0 | |
| Owner right in the app | 32 of 40 | 31 of 39 | | 17 of 35 | 18 of 36 | |
| Owner in its place, elsewhere, wrong in the model's line | 40, 0, 0 | 39, 0, 0 | | 20, 13, 1 | 21, 14, 1 | |
| Deadline right in the app | 19 of 29 | 19 of 28 | | 8 of 29 | 9 of 29 | |
| Deadline in its place, elsewhere, wrong in the model's line | 29, 0, 0 | 28, 0, 0 | | 16, 8, 1 | 20, 5, 0 | |
| Owner or deadline wrong in the app | 0 | 0 | | 1 | 0 | |
| In the meeting's language | 9 of 9 | 9 of 9 | 8 of 8 | 9 of 9 | 9 of 9 | 8 of 8 |
| Ticks kept after Redo summary | 23 of 39 | | | 7 of 34 | | |
| Time for each | 14 s | 15 s | 37 s | 8 min | 5 min | 39 min |
| Tokens in, out for each | 2,230, 2,270 | 2,230, 2,250 | 10,680, 5,880 | 1,780, 710 | 1,780, 720 | 10,070, 1,910 |
| Cents for each | 2.7 | 2.7 | 8.0 | | | |

**With Claude, what is missing is lost by the app.** It wrote every task of the invented meetings in the right
list, each with the right owner and deadline where they belong. (The one more that Redo misses stands in one line
with another.) The app then loses three things:

- All four tasks of the meeting in Nynorsk, since it doesn't know the heading "Oppgåver" (#269).
- Seven of the eight owners missing in each run are two people who share a task. The eighth is the
  person who recorded, written as "Jeg (møteopptaker)" or "Jeg («me»)".
- All ten and nine missing deadlines are words such as "før jul" and "uke 3".

Read with the code of pull request #239 (at 0251e5f), which is for the last two, the same answers give 39 of 40 and
38 of 39 owners, and every deadline.

**The language is right now**, in every meeting with both models. Before, it was 3 of 9 with qwen3:14b. The count
takes the two forms of Norwegian as one: qwen3:14b answers the meeting in Nynorsk mostly in Bokmål, Claude in
Nynorsk.

**In the meeting's language the small model keeps less to the form.** The owner stands in its place for 20 tasks
now, and for 33 when most summaries were in English. Outside the two English meetings it writes a sentence, such as
"Elin säger till tidningen om det nya öppningsdatumet redan i morgon", about as often as task, owner and deadline.
The app doesn't read an owner or a day from that. So it shows fewer of them than before: 17 of 35 owners instead of
29 of 38, and 8 of 29 deadlines instead of 15 of 32. With the code of #239 it is 28 of 35 and 15 of 29.

**Remarks among the action items.** In the AMI meetings both models put a remark in that list now and then, such as
"Rose said each person will get specific instructions from their personal coach". The app shows it as a task. That
is part of the items not on the list. The next meeting's date is another part, listed as a decision.

**Redo summary still loses ticks (#222)**, with Claude 16 of 39.

**What was read by hand:** every item of Claude's first run, and what was missing or not on the list in the others.
The count called three and two good Norwegian summaries of Claude Danish, since "at" was only on the Danish list,
and took "the sister can't help" for a trap. Both are mended. The limits are the same as in the first run below: one
to three more or fewer means nothing, and AMI's notes are not a mark.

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
