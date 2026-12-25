"""The words that action items and decisions are recognised by in a summary, language by language.

A summary is written in the meeting's language, but its headings are sometimes left in English, and a
heading says too little to tell the languages apart. So the words of all languages count at once, and a
word must not mean something else in another language here. To add a language:

- add its words here and to LANGUAGES, with the next version. Summaries that were read with an earlier
  version are then looked through once more, for what it did not find;
- the interface has the few words it needs in missingSections (features/settings/MeetingTypesSettings.tsx)
  and in LABEL and UNNAMED (lib/actionItems.ts)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Words:
    """Lists are written with | between the words, in lower case. A field that ends in _pattern is a
    regular expression."""

    # Which version of these words the language came with (see VERSION).
    version: int
    # Section names.
    action: str
    decision: str
    question: str
    topic: str
    other: str
    # "(Owner: Kari, Deadline: Friday)" and the columns of a table.
    owner_label: str
    due_label: str
    task_column: str
    owner_column: str
    due_column: str
    # What stands in place of an owner or a deadline that nobody gave.
    missing: str
    # "No action items were agreed": the first word, and those that may follow it.
    none: str
    none_rest: str
    # Words that a task can have or not and still be the same: "the" and "a".
    articles: str
    # Words that make an owner unsure.
    unsure_pattern: str
    # Group labels that are nobody: "Other", and the first word of a time or a reason.
    group: str
    not_owner_pattern: str
    # Who a transcript line starts with: the person who recorded, "others" or "Speaker 1". What is a first
    # name too, such as "Jag", only means the person who recorded in small letters.
    me_pattern: str
    speaker_pattern: str
    # January to December, and Monday to Sunday, with the short forms of each after a space.
    months: str
    weekdays: str
    # Before a deadline: "by Friday".
    before: str
    ordinal_pattern: str
    # "next Friday" may be either Friday; "this Friday" and "the coming Friday" are the first one.
    next_pattern: str
    this_pattern: str
    today: str
    tomorrow: str
    day_after_tomorrow: str
    within: str
    numbers: str
    day_unit: str
    week_unit: str
    next_week_pattern: str
    this_week_pattern: str
    end_of_month_pattern: str

    def listed(self, field: str) -> tuple[str, ...]:
        words = (" ".join(word.split()) for word in getattr(self, field).split("|"))
        return tuple(word for word in words if word)


ENGLISH = Words(
    version=1,
    action="""action items | action points | actions | tasks | todo | to do | to-dos | todos | next steps |
        follow up | follow-up | follow ups""",
    decision="decisions | decisions made",
    question="open questions | questions | open issues",
    topic="topics | discussion | discussion points | key points | main points",
    other="summary | overview | participants",
    owner_label="owner | responsible",
    due_label="deadline | due | due date",
    task_column="task | action | action item | item | what",
    owner_column="owner | responsible | who",
    due_column="deadline | due | due date | when",
    missing="""not stated | not specified | not mentioned | not given | not set | not decided | unknown |
        unclear | unassigned | none | n/a | na | tbd | tba | not clear""",
    none="none | no | nothing | not stated",
    none_rest="""action items | action item | actions | tasks | follow-ups | follow-up | next steps |
        were agreed | agreed | stated | mentioned | identified | was | were""",
    articles="the | a | an",
    unsure_pattern="probably|maybe|possibly|likely|unclear|unsure|suggested|tbd|not|or",
    group="""other | others | general | misc | miscellaneous | various | rest | everything else | all |
        everyone | team""",
    not_owner_pattern="before|after|by|until|from|for|when|during|this|next",
    me_pattern="me|i",
    speaker_pattern=r"others|speaker \d+",
    months="""january jan | february feb | march mar | april apr | may | june jun | july jul | august aug |
        september sep sept | october oct | november nov | december dec""",
    weekdays="""monday mon | tuesday tue tues | wednesday wed | thursday thu thur thurs | friday fri |
        saturday sat | sunday sun""",
    before="by | before | on | due | until | till | no later than | the",
    ordinal_pattern="st|nd|rd|th",
    next_pattern="next",
    this_pattern="this|coming",
    today="today",
    tomorrow="tomorrow",
    day_after_tomorrow="the day after tomorrow",
    within="in | within",
    numbers="a one | two | three | four",
    day_unit="day | days",
    week_unit="week | weeks",
    next_week_pattern=r"(?:(?:the\s+)?end of\s+)?next week",
    this_week_pattern=r"this week|(?:the\s+)?end of (?:the |this )?week|the weekend",
    end_of_month_pattern=r"(?:the\s+)?end of (?:the |this )?month",
)

NORWEGIAN = Words(
    version=1,
    action="""tiltak | oppgaver | aksjonspunkter | handlingspunkter | aksjoner | oppfølging |
        oppfølgingspunkter | neste steg | gjøremål | oppgaveliste""",
    decision="beslutninger | vedtak | avgjørelser | konklusjoner",
    question="åpne spørsmål | spørsmål | uavklarte spørsmål | uavklart | ubesvarte spørsmål",
    topic="temaer | tema | emner | diskusjon | diskusjonspunkter | hovedpunkter | diskuterte temaer",
    other="sammendrag | oppsummering | overblikk | deltakere",
    owner_label="ansvarlig | eier",
    due_label="frist | tidsfrist",
    task_column="oppgave | tiltak | aksjonspunkt | hva",
    owner_column="ansvarlig | eier | hvem",
    due_column="frist | tidsfrist | når",
    missing="""ikke oppgitt | ikke angitt | ikke nevnt | ikke spesifisert | ikke bestemt | ikke satt |
        ukjent | uklart | ingen | ikke avklart | ikke tydelig""",
    none="ingen | ikke oppgitt",
    none_rest="""tiltak | aksjonspunkter | oppgaver | handlingspunkter | oppfølgingspunkter | gjøremål |
        ble avtalt | avtalt | nevnt | oppgitt | identifisert | ble""",
    articles="en | ei | ein | et | eit | den | det | de",
    unsure_pattern=r"trolig|kanskje|muligens|antagelig|usikker|uklart|foresl\S*|ikke|eller",
    group="annet | andre | generelt | diverse | øvrig | øvrige | resten | alle | felles | teamet",
    not_owner_pattern="før|etter|innen|til|fra|når|under|denne|neste",
    me_pattern="meg|jeg",
    speaker_pattern="andre",
    months="""januar | februar | mars | april | mai | juni | juli | august | september | oktober okt |
        november | desember des""",
    weekdays="""mandag man | tirsdag tir | onsdag ons | torsdag tor tors | fredag fre | lørdag lør |
        søndag søn""",
    before="innen | før | på | til | senest | seinast | den",
    ordinal_pattern="",
    next_pattern="neste",
    this_pattern="denne|kommende|førstkommende",
    today="i dag | idag",
    tomorrow="i morgen | imorgen",
    day_after_tomorrow="i overmorgen | overmorgen",
    within="om",
    numbers="en ett ei | to | tre | fire",
    day_unit="dag | dager",
    week_unit="uke | uker",
    next_week_pattern=r"(?:slutten av\s+)?neste (?:uke|veke)",
    this_week_pattern=(
        r"denne (?:uka|uken|veka)|slutten av (?:uka|uken|denne uka|denne uken)|helgen|ukeslutt"
    ),
    end_of_month_pattern=r"slutten av (?:måneden|denne måneden)|månedsslutt|utgangen av måneden",
)

SWEDISH = Words(
    version=2,
    action="""åtgärder | åtgärd | åtgärdspunkter | åtgärdspunkt | åtgärdslista | uppgifter | uppgift |
        arbetsuppgifter | att göra | att-göra | att göra-lista | att-göra-lista | handlingspunkter |
        aktionspunkter | aktioner | åtaganden | nästa steg | åtgärdsplan | åtgärdsplaner | uppföljning |
        uppföljningspunkter""",
    decision="""beslut | beslutspunkter | fattade beslut | tagna beslut | beslut som fattades |
        beslut som fattats""",
    question="öppna frågor | frågor | obesvarade frågor | olösta frågor | oklara frågor",
    topic="""ämnen | teman | diskussion | diskussionspunkter | huvudpunkter | viktiga punkter |
        diskuterade ämnen""",
    other="sammanfattning | översikt | deltagare",
    owner_label="ansvarig | ägare",
    due_label="deadline | tidsfrist | slutdatum | förfallodatum | senast",
    task_column="uppgift | åtgärd | åtgärdspunkt | handlingspunkt | aktivitet | att göra | vad",
    owner_column="ansvarig | ägare | vem",
    due_column="deadline | tidsfrist | slutdatum | förfallodatum | senast | när",
    # Not "inga", which is a first name too.
    missing="""ej angivet | ej angiven | ej angett | inte angivet | inte angiven | inte angett |
        ej uppgivet | ej nämnt | inte nämnt | ej specificerat | inte specificerat | ej bestämt |
        inte bestämt | ej fastställt | inte fastställt | ej satt | saknas | okänt | okänd | oklart |
        oklar | ingen | inget""",
    none="inga | ingen | inget | ej angivet | inte angivet",
    none_rest="""åtgärder | åtgärdspunkter | uppgifter | handlingspunkter | aktionspunkter | nästa steg |
        beslut | överenskomna | bestämdes | beslutades | fattades | fattade | togs | avtalades | nämndes |
        nämnda | identifierades | identifierade | angavs | angivna | att göra""",
    articles="en | ett | den | det | de",
    unsure_pattern=(
        r"kanske|möjligen|möjligtvis|troligen|troligtvis|förmodligen|antagligen|oklart|oklar|osäkert|osäker|"
        r"föresl\S*|inte|eller"
    ),
    group="""övrigt | övriga | annat | andra | allmänt | diverse | blandat | alla | resten | gemensamt |
        teamet | gruppen""",
    # "Till" is a first name too, so it only counts before a word in small letters or a number.
    not_owner_pattern=r"före|efter|innan|inom|från|för|när|under|denna|detta|nästa|till(?=(?-i:\s+[a-zåäö\d]))",
    me_pattern="(?-i:mig|jag)",
    speaker_pattern=r"andra|övriga|talare \d+",
    months="""januari | februari | mars | april | maj | juni | juli | augusti | september | oktober okt |
        november | december""",
    weekdays="måndag mån | tisdag tis | onsdag ons | torsdag tors | fredag fre | lördag lör | söndag sön",
    before="senast | innan | före | till | på | den | fram till",
    ordinal_pattern=":e|:a",
    next_pattern="nästa",
    this_pattern="denna|kommande",
    today="i dag | idag",
    tomorrow="i morgon | imorgon",
    day_after_tomorrow="i övermorgon | övermorgon",
    within="om | inom",
    numbers="en ett | två | tre | fyra",
    day_unit="dag | dagar",
    week_unit="vecka | veckor",
    next_week_pattern=r"(?:i\s+)?(?:slutet av\s+|slutet på\s+)?nästa vecka",
    # Of "den här veckan", "den" is taken off as a word before the deadline.
    this_week_pattern=(
        r"denna vecka|här veckan|i veckan|(?:i\s+)?slutet (?:av|på) (?:veckan|denna vecka)|"
        r"(?:i\s+)?helgen|veckans slut|veckoslutet"
    ),
    end_of_month_pattern=r"(?:i\s+)?slutet (?:av|på) (?:månaden|denna månad)|månadens slut",
)

DANISH = Words(
    version=2,
    action="""handlingspunkter | handlingspunkt | handlinger | opgaver | opgave | opgaveliste |
        aktionspunkter | aktionspunkt | aktioner | tiltag | gøremål | næste skridt | næste trin |
        handlingsliste | aktionsplan | opfølgning | opfølgningspunkter""",
    decision="""beslutninger | beslutning | trufne beslutninger | beslutningspunkter | afgørelser |
        vedtagelser | konklusioner""",
    question="""åbne spørgsmål | spørgsmål | uafklarede spørgsmål | ubesvarede spørgsmål | uafklaret |
        åbne punkter""",
    topic="""emner | temaer | diskussion | diskussionspunkter | hovedpunkter | drøftede emner |
        diskuterede emner""",
    other="resumé | opsummering | sammenfatning | sammendrag | overblik | deltagere | deltakere",
    owner_label="ansvarlig | ejer",
    due_label="deadline | frist | tidsfrist | forfaldsdato | senest",
    task_column="opgave | handlingspunkt | aktionspunkt | hvad",
    owner_column="ansvarlig | ejer | hvem",
    due_column="deadline | frist | tidsfrist | forfaldsdato | senest | hvornår",
    missing="""ikke angivet | ikke oplyst | ikke nævnt | ikke specificeret | ikke bestemt | ikke aftalt |
        ikke fastsat | ikke fastlagt | ikke afklaret | mangler | ukendt | uklart | ingen | intet""",
    none="ingen | intet | ikke angivet",
    none_rest="""handlingspunkter | handlinger | opgaver | aktionspunkter | tiltag | næste skridt |
        beslutninger | aftalt | blev aftalt | blev truffet | truffet | nævnt | angivet | identificeret |
        blev | at gøre""",
    articles="en | et | den | det | de",
    unsure_pattern=(
        r"måske|muligvis|formentlig|formodentlig|sandsynligvis|antageligt|uklart|usikkert|usikker|foresl\S*|"
        r"ikke|eller"
    ),
    group="""andet | andre | øvrigt | øvrige | generelt | diverse | alle | resten | fælles | teamet |
        gruppen""",
    not_owner_pattern="før|efter|inden|til|fra|når|under|denne|næste",
    me_pattern="(?-i:mig)|jeg",
    speaker_pattern=r"andre|taler \d+",
    months="""januar | februar | marts | april | maj | juni | juli | august | september | oktober okt |
        november | december""",
    weekdays="mandag man | tirsdag tirs | onsdag ons | torsdag tors | fredag fre | lørdag lør | søndag søn",
    before="inden | senest | før | til | på | den",
    ordinal_pattern="",
    next_pattern="næste",
    this_pattern="denne|kommende|førstkommende",
    today="i dag | idag",
    tomorrow="i morgen | imorgen",
    day_after_tomorrow="i overmorgen | overmorgen",
    within="om | inden for",
    numbers="en et | to | tre | fire",
    day_unit="dag | dage",
    week_unit="uge | uger",
    next_week_pattern=r"(?:i\s+)?(?:slutningen af\s+|udgangen af\s+)?næste uge",
    this_week_pattern=(
        r"(?:i\s+)?denne uge|i ugen|(?:i\s+)?(?:slutningen|udgangen) af (?:ugen|denne uge)|ugens udgang|"
        r"(?:i\s+)?weekenden"
    ),
    end_of_month_pattern=r"(?:i\s+)?(?:slutningen|udgangen) af (?:måneden|denne måned)|månedens udgang",
)

GERMAN = Words(
    version=2,
    action="""aufgaben | aufgabe | aufgabenliste | offene aufgaben | maßnahmen | massnahmen | maßnahme |
        aktionspunkte | aktionspunkt | aufgaben und maßnahmen | maßnahmen und aufgaben | maßnahmenplan |
        aktionsplan | handlungsplan | handlungspunkte | handlungsbedarf | handlungsschritte |
        arbeitsaufträge | to-do | to-do's | to-do-liste | todo-liste | nächste schritte |
        weiteres vorgehen""",
    decision="""entscheidungen | entscheidung | getroffene entscheidungen | beschlüsse | beschluss |
        festlegungen | vereinbarungen""",
    question="""offene fragen | fragen | offene punkte | offene themen | ungeklärte fragen |
        ungeklärte punkte | ungeklärt""",
    topic="""themen | diskussion | diskussionspunkte | besprochene themen | hauptpunkte | wichtige punkte |
        kernpunkte""",
    other="zusammenfassung | überblick | übersicht | teilnehmer | teilnehmende",
    owner_label="""verantwortlich | verantwortliche | verantwortlicher | verantwortliche person |
        zuständig | zuständige person""",
    due_label="deadline | frist | termin | fällig | fällig am | fällig bis | bis",
    task_column="aufgabe | maßnahme | massnahme | aktion | aktionspunkt | was",
    owner_column="""verantwortlich | verantwortliche | verantwortlicher | verantwortliche person |
        zuständig | zuständige person | wer""",
    due_column="deadline | frist | termin | fällig | fällig am | fällig bis | bis | bis wann | wann",
    missing="""nicht angegeben | nicht genannt | nicht erwähnt | nicht festgelegt | nicht spezifiziert |
        nicht bestimmt | nicht bekannt | nicht zugewiesen | nicht geklärt | keine angabe | k. a | k.a |
        unbekannt | unklar | offen | noch offen | keine | keiner | keines | niemand""",
    none="keine | es wurden keine | es gab keine | keiner | nichts | nicht angegeben",
    none_rest="""aufgaben | maßnahmen | massnahmen | aktionspunkte | aktionen | to-dos |
        nächsten schritte | nächste schritte | weiteren schritte | zu tun | entscheidungen | beschlüsse |
        konkreten | offenen | vereinbart | beschlossen | festgelegt | getroffen | gefasst | genannt |
        erwähnt | besprochen | wurden | wurde""",
    articles="der | die | das | den | dem | des | ein | eine | einen | einem | einer | eines",
    unsure_pattern=(
        "vermutlich|vielleicht|möglicherweise|wahrscheinlich|eventuell|evtl|unklar|unsicher|vorgeschlagen|"
        "nicht|oder"
    ),
    group="""andere | anderes | sonstige | sonstiges | weitere | weiteres | allgemein | allgemeines |
        verschiedenes | übrige | übriges | rest | alle | gemeinsam | team | das team""",
    not_owner_pattern="vor|nach|bis|für|wenn|während|diese[nrs]?|nächste[nrs]?|kommende[nrs]?",
    me_pattern="(?-i:mich)|ich",
    speaker_pattern=r"andere|sprecher \d+",
    months="""januar jänner | februar | märz mrz | april | mai | juni | juli | august | september |
        oktober okt | november | dezember dez""",
    weekdays="montag | dienstag | mittwoch | donnerstag | freitag | samstag sonnabend | sonntag",
    before="bis | zum | am | vor | spätestens | den | dem",
    ordinal_pattern="",
    next_pattern="nächste[nrs]?",
    this_pattern="diese[nrs]?|kommende[nrs]?",
    today="heute",
    # In Norwegian and Danish "morgen" alone is the morning, and a deadline is not written so.
    tomorrow="morgen",
    day_after_tomorrow="übermorgen",
    within="in | innerhalb von | innerhalb | binnen",
    numbers="ein eine einem einer | zwei | drei | vier",
    day_unit="tag | tage | tagen",
    week_unit="woche | wochen",
    next_week_pattern=r"(?:ende\s+|in\s+)?(?:der\s+)?(?:nächste|kommende)[rn]? woche",
    this_week_pattern=r"(?:in\s+)?dieser? woche|ende (?:der|dieser) woche|wochenende",
    end_of_month_pattern=r"ende (?:des|dieses|diesen) monats|monatsende",
)

LANGUAGES = (ENGLISH, NORWEGIAN, SWEDISH, DANISH, GERMAN)
VERSION = max(words.version for words in LANGUAGES)


def every(field: str, version: int = VERSION) -> tuple[str, ...]:
    """The words of all languages up to a version, each once, longest first so that a pattern of them takes
    the whole."""
    known = {w for words in LANGUAGES if words.version <= version for w in words.listed(field)}
    return tuple(sorted(known, key=lambda w: (-len(w), w)))


def pattern(field: str) -> str:
    """The languages' patterns as one."""
    return "|".join(p for words in LANGUAGES if (p := getattr(words, field)))


def numbered(field: str) -> dict[str, int]:
    """Months, weekdays and numbers, where the place in the list is what the word means, counted from 0."""
    return {
        word: number
        for words in LANGUAGES
        for number, names in enumerate(words.listed(field))
        for word in names.split()
    }
