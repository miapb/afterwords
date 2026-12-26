"""The words that action items and decisions are recognised by in a summary, language by language.

A summary is written in the meeting's language, but its headings are sometimes left in English, and a
heading says too little to tell the languages apart. So the words of all languages count at once, and a
word must not mean something else in another language here. To add a language:

- add its words here and to LANGUAGES, with the next version, and its code to CODES. Summaries that were
  read with an earlier version are then looked through once more, for what it did not find;
- the interface has the few words it needs in missingSections (features/settings/MeetingTypesSettings.tsx)
  and in UNNAMED (lib/actionItems.ts).

Words for a language that is here already go in LATER_WORDS, or in a new one like it when that
version has been released."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Words:
    """Lists are written with | between the words, in lower case. A field that ends in _pattern is a
    regular expression."""

    # Which version these words came with (see VERSION).
    version: int
    # Section names.
    action: str = ""
    decision: str = ""
    question: str = ""
    topic: str = ""
    other: str = ""
    # "(Owner: Kari, Deadline: Friday)" and the columns of a table.
    owner_label: str = ""
    due_label: str = ""
    # Before what more can be said of a task, on a line under it.
    detail_label: str = ""
    task_column: str = ""
    owner_column: str = ""
    due_column: str = ""
    # What stands in place of an owner or a deadline that nobody gave.
    missing: str = ""
    # "No action items were agreed": the first word, and those that may follow it.
    none: str = ""
    none_rest: str = ""
    # What a task can have or not and still be the same: "the" and "a". Not what can be more than that, such
    # as German "des" and "dem", which also say whose it is or who gets it.
    articles: str = ""
    # Those of them that can also be "it" or "them".
    it: str = ""
    # Words that make an owner unsure.
    unsure_pattern: str = ""
    # Between two owners, and a group of people as the owner.
    and_pattern: str = ""
    team_pattern: str = ""
    # What makes it something else: "by group", "the target group".
    not_team_pattern: str = ""
    # After a name, "me" or "Speaker 1" it says that they do what follows: "Kari will send it".
    does_pattern: str = ""
    # Group labels that are nobody: "Other", and the first word of a time or a reason.
    group: str = ""
    not_owner_pattern: str = ""
    # Who a transcript line starts with: the person who recorded, "others" or "Speaker 1". What is a first
    # name too, such as "Jag", only means the person who recorded in small letters.
    me_pattern: str = ""
    speaker_pattern: str = ""
    # January to December, and Monday to Sunday, with the short forms of each after a space.
    months: str = ""
    weekdays: str = ""
    # Before a deadline: words that say no more than the day does ("by Friday"), and others.
    by: str = ""
    before: str = ""
    ordinal_pattern: str = ""
    # "next Friday" may be either Friday; "this Friday" and "the coming Friday" are the first one.
    next_pattern: str = ""
    this_pattern: str = ""
    today: str = ""
    part_of_today: str = ""
    tomorrow: str = ""
    day_after_tomorrow: str = ""
    within: str = ""
    numbers: str = ""
    day_unit: str = ""
    week_unit: str = ""
    # "week 2", and the part of a day after a day: "Monday morning", "Friday at 12".
    week_number_pattern: str = ""
    time_pattern: str = ""
    next_week_pattern: str = ""
    this_week_pattern: str = ""
    end_of_month_pattern: str = ""
    # Before the name of a month: "end of January".
    end_of_pattern: str = ""
    before_christmas_pattern: str = ""
    # What starts with a capital letter after a number that is not its place in a list: "2. Quartal".
    period_pattern: str = ""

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
    detail_label="""description | detail | details | context | background | note | notes | comment |
        comments | priority | status | goal | purpose | reason | location | objective | scope |
        deliverable | deliverables | dependencies""",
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
    and_pattern="and",
    team_pattern=r"every(?:one|body)|all(?: of us)?|(?:the )?(?:\w+ )?(?:team|group|department)",
    not_team_pattern="by|for|per|in|to|with|from|each|(?:target|age|user) group",
    does_pattern=(
        # "I to uker" and "I test" are Norwegian.
        r"will|shall|should|must|(?<!\b[Ii] )to|can|is to|needs? to|has to|have to|(?:is|am) going to|sends?|"
        "takes?|makes?|writes?|books?|checks?|calls?|contacts?|finds?|follows? up|sets? up|prepares?|"
        "creates?|updates?|reviews?|shares?|orders?|asks?|talks?|looks?|gets?|organi[sz]es?|arranges?|"
        r"schedules?|investigates?|clarifies|coordinates?|presents?|(?<!\b[Ii] )tests?|fixes|delivers?"
    ),
    group="""other | others | general | misc | miscellaneous | various | rest | everything else | all |
        everyone | team""",
    not_owner_pattern="before|after|by|until|from|for|when|during|this|next",
    me_pattern="me|i",
    speaker_pattern=r"others|speaker \d+",
    months="""january jan | february feb | march mar | april apr | may | june jun | july jul | august aug |
        september sep sept | october oct | november nov | december dec""",
    weekdays="""monday mon | tuesday tue tues | wednesday wed | thursday thu thur thurs | friday fri |
        saturday sat | sunday sun""",
    by="by | on | due | until | till | no later than | the",
    before="before | during",
    ordinal_pattern="st|nd|rd|th",
    next_pattern="next",
    this_pattern="this|coming",
    today="today | end of day | end of the day | eod",
    part_of_today="tonight | this morning | this afternoon | this evening",
    tomorrow="tomorrow",
    day_after_tomorrow="the day after tomorrow",
    within="in | within",
    numbers="a one | two | three | four",
    day_unit="day | days",
    week_unit="week | weeks",
    week_number_pattern="(?:in )?week",
    time_pattern=(
        r"(?:at |by )?(?:noon|\d{1,2}:\d{2}|\d{1,2}(?:[:.]\d{2})? ?[ap]m)|at \d{1,2}|night|"
        r"(?:in the )?(?:morning|afternoon|evening)|(?:before |after )?lunch"
    ),
    next_week_pattern=r"(?:(?:the\s+)?end of\s+)?next week",
    this_week_pattern=r"this week|(?:the\s+)?end of (?:the |this )?week|the weekend|week",
    end_of_month_pattern=r"(?:the\s+)?end of (?:the |this )?month",
    end_of_pattern=r"(?:at )?(?:the )?end of",
    before_christmas_pattern="(?:before|by) (?:christmas|xmas)",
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
    detail_label="""beskrivelse | detaljer | kontekst | bakgrunn | notat | notater | merknad | kommentar |
        prioritet | status | mål | formål | begrunnelse | sted | omfang | leveranse | avhengigheter""",
    task_column="oppgave | tiltak | aksjonspunkt | hva",
    owner_column="ansvarlig | eier | hvem",
    due_column="frist | tidsfrist | når",
    missing="""ikke oppgitt | ikke angitt | ikke nevnt | ikke spesifisert | ikke bestemt | ikke satt |
        ukjent | uklart | ingen | ikke avklart | ikke tydelig""",
    none="ingen | ikke oppgitt",
    none_rest="""tiltak | aksjonspunkter | oppgaver | handlingspunkter | oppfølgingspunkter | gjøremål |
        ble avtalt | avtalt | nevnt | oppgitt | identifisert | ble""",
    articles="en | ei | ein | et | eit | den | det | de",
    it="den | det | de",
    unsure_pattern=r"trolig|kanskje|muligens|antagelig|usikker|uklart|foresl\S*|ikke|eller",
    and_pattern="og",
    team_pattern=(
        r"alle(?: sammen)?|(?:hele )?(?:\w+ )?\w*(?:team|teamet|teama|gruppen|gruppa|avdelingen|avdelinga)"
    ),
    not_team_pattern=r"for|per|i|på|til|med|av|fra|(?:mål|alders|kunde|bruker)grupp\w+",
    does_pattern=(
        "skal|må|bør|vil|kan|skulle|får|tar|sender|følger|sjekker|bestiller|kontakter|ringer|lager|skriver|"
        "avklarer|undersøker|oppdaterer|setter|finner|deler|forbereder|snakker|ser|spør|legger|gjør|henter|"
        "booker|kaller|ordner|organiserer|koordinerer|presenterer|tester|retter|leverer|utarbeider|innkaller"
    ),
    group="annet | andre | generelt | diverse | øvrig | øvrige | resten | alle | felles | teamet",
    not_owner_pattern="før|etter|innen|til|fra|når|under|denne|neste",
    me_pattern="meg|jeg",
    speaker_pattern="andre",
    months="""januar | februar | mars | april | mai | juni | juli | august | september | oktober okt |
        november | desember des""",
    weekdays="""mandag man | tirsdag tir | onsdag ons | torsdag tor tors | fredag fre | lørdag lør |
        søndag søn""",
    by="innen | på | til | senest | seinast | den",
    before="før | i løpet av",
    ordinal_pattern="",
    next_pattern="neste",
    this_pattern="denne|kommende|førstkommende",
    today="i dag | idag | i løpet av dagen",
    part_of_today="i kveld | i formiddag | i ettermiddag",
    tomorrow="i morgen | imorgen",
    day_after_tomorrow="i overmorgen | overmorgen",
    within="om",
    numbers="en ett ei | to | tre | fire",
    day_unit="dag | dager",
    week_unit="uke | uker",
    week_number_pattern="(?:i )?(?:uke|veke)",
    time_pattern=(
        r"(?:kl\.?|klokken|klokka) ?\d{1,2}(?:[:.]\d{2})?|\d{1,2}:\d{2}|tidlig|sent|morgen|formiddag|"
        r"ettermiddag|kveld|(?:på |om )?(?:morgenen|formiddagen|ettermiddagen|kvelden)|(?:før |etter )?lunsj"
    ),
    next_week_pattern=r"(?:slutten av\s+)?neste (?:uke|veke)|til (?:uka|uken|veka)",
    this_week_pattern=(
        r"denne (?:uka|uken|veka)|slutten av (?:uka|uken|denne uka|denne uken)|helgen|ukeslutt|uka|uken|veka"
    ),
    end_of_month_pattern=r"slutten av (?:måneden|denne måneden)|månedsslutt|utgangen av måneden",
    end_of_pattern="(?:i |ved )?(?:slutten|utgangen) av",
    before_christmas_pattern="(?:før|innen) jul(?:en|a)?",
)

# Only what differs from NORWEGIAN, which has the rest. Its "anna" (other) and "helga" (the weekend) are left
# out, since they are first names too.
NYNORSK = Words(
    version=3,
    action="oppgåver | oppgåve | oppgåveliste | gjeremål | oppfølgingspunkt | aksjonar",
    decision="avgjersler | slutningar | konklusjonar | vedtekne avgjerder | viktige avgjerder",
    question="opne spørsmål | uavklara spørsmål | uavklara | spørsmål som står att",
    topic="emne | diskusjonspunkt | hovudpunkt | hovudtema | diskuterte tema | drøfting",
    other="samandrag | oversyn | deltakarar",
    owner_label="ansvarleg | ansvarlege | eigar | eigarar",
    detail_label="skildring | detaljar | føremål | grunngjeving",
    task_column="oppgåve | kva",
    owner_column="ansvarleg | eigar | kven",
    missing="""ikkje oppgitt | ikkje oppgjeve | ikkje gitt opp | ikkje nemnt | ikkje nemnd |
        ikkje spesifisert | ikkje bestemt | ikkje sett | ikkje fastsett | ukjend | ikkje avklart |
        ikkje avklara | ikkje tydeleg""",
    none="ikkje oppgitt",
    none_rest="oppgåver | gjeremål | aksjonspunkt | handlingspunkt | oppfølgingspunkt | vart | blei | nemnt",
    unsure_pattern=r"truleg|kanskje|moglegvis|usikker|uklart|føresl\S*|ikkje|eller",
    team_pattern=r"alle saman|(?:heile )(?:\w+ )?\w*(?:teamet|gruppa|avdelinga)",
    not_team_pattern="frå",
    # "Eg" goes only with the words of this language, so those in NORWEGIAN are here too.
    does_pattern=(
        NORWEGIAN.does_pattern + "|tek|følgjer|sjekkar|tingar|kontaktar|ringjer|lagar|skriv|avklarar|"
        "undersøkjer|førebur|snakkar|gjer|hentar|bookar|kallar|ordnar|testar|rettar|innkallar"
    ),
    group="øvrige | ymse",
    not_owner_pattern="innan|frå",
    # As the summary writes it, but not the company EG.
    me_pattern="(?-i:[Ee]g)",
    weekdays="måndag | tysdag | onsdag | torsdag | fredag | laurdag | sundag",
    # "By" here, but "before" in Swedish, where the day alone says something else.
    before="innan",
    this_pattern="komande|førstkomande",
    part_of_today="i føremiddag",
    tomorrow="i morgon | imorgon",
    day_after_tomorrow="i overmorgon | overmorgon",
    numbers="ein ei eitt | to | tre | fire",
    day_unit="dag | dagar",
    week_unit="veke | veker",
    time_pattern="tidleg|seint|morgon|føremiddag|(?:på |om )?(?:morgonen|føremiddagen)",
    next_week_pattern="i neste veke",
    this_week_pattern="i helga",
    end_of_month_pattern="slutten av (?:månaden|denne månaden)|månadsslutt|utgangen av månaden",
    before_christmas_pattern="innan jul(?:a)?",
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
    detail_label="""beskrivning | detaljer | sammanhang | bakgrund | anteckning | anteckningar | kommentar |
        prioritet | status | mål | syfte | plats | omfattning | leverans | beroenden""",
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
    it="den | det | de",
    unsure_pattern=(
        r"kanske|möjligen|möjligtvis|troligen|troligtvis|förmodligen|antagligen|oklart|oklar|osäkert|osäker|"
        r"föresl\S*|inte|eller"
    ),
    and_pattern="och",
    team_pattern=r"alla|(?:hela )?(?:\w+ )?\w*(?:team|teamet|gruppen|avdelningen)",
    not_team_pattern=r"för|per|i|på|till|med|av|från|(?:mål|ålders|kund|användar)grupp\w+",
    does_pattern=(
        "ska|skall|måste|bör|vill|kan|får|tar|skickar|följer|kollar|kontrollerar|bokar|beställer|kontaktar|"
        "ringer|gör|skriver|undersöker|uppdaterar|hittar|delar|förbereder|pratar|tittar|frågar|lägger|hämtar|"
        "ordnar|organiserar|samordnar|presenterar|testar|rättar|levererar|skapar|sätter"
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
    by="senast | till | på | den | fram till",
    before="innan | före | under",
    ordinal_pattern=":e|:a",
    next_pattern="nästa",
    this_pattern="denna|kommande",
    today="i dag | idag | under dagen",
    part_of_today="i kväll | ikväll | i eftermiddag | i förmiddag",
    tomorrow="i morgon | imorgon",
    day_after_tomorrow="i övermorgon | övermorgon",
    within="om | inom",
    numbers="en ett | två | tre | fyra",
    day_unit="dag | dagar",
    week_unit="vecka | veckor",
    week_number_pattern=r"(?:i )?(?:vecka|v\.)",
    time_pattern=(
        r"(?:kl\.?|klockan) ?\d{1,2}(?:[:.]\d{2})?|\d{1,2}:\d{2}|morgon|förmiddag|eftermiddag|kväll|"
        r"(?:på )?(?:morgonen|förmiddagen|eftermiddagen|kvällen)|(?:före |efter )?lunch"
    ),
    next_week_pattern=r"(?:i\s+)?(?:slutet av\s+|slutet på\s+)?nästa vecka|till veckan",
    # Of "den här veckan", "den" is taken off as a word before the deadline.
    this_week_pattern=(
        r"denna vecka|här veckan|i veckan|(?:i\s+)?slutet (?:av|på) (?:veckan|denna vecka)|"
        r"(?:i\s+)?helgen|veckans slut|veckoslutet|veckan"
    ),
    end_of_month_pattern=r"(?:i\s+)?slutet (?:av|på) (?:månaden|denna månad)|månadens slut",
    end_of_pattern="(?:i )?slutet (?:av|på)",
    before_christmas_pattern="(?:före|innan) jul(?:en)?",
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
    detail_label="""beskrivelse | detaljer | kontekst | baggrund | note | noter | bemærkning | kommentar |
        prioritet | status | mål | formål | sted | omfang | leverance | afhængigheder""",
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
    it="den | det | de",
    unsure_pattern=(
        r"måske|muligvis|formentlig|formodentlig|sandsynligvis|antageligt|uklart|usikkert|usikker|foresl\S*|"
        r"ikke|eller"
    ),
    and_pattern="og",
    team_pattern=r"alle|(?:hele )?(?:\w+ )?\w*(?:team|teamet|gruppen|afdelingen)",
    not_team_pattern=r"for|per|i|på|til|med|af|fra|(?:mål|alders|kunde|bruger)grupp\w+",
    does_pattern=(
        "skal|må|bør|vil|kan|skulle|får|tager|sender|følger|tjekker|bestiller|kontakter|ringer|laver|skriver|"
        "afklarer|undersøger|opdaterer|sætter|finder|deler|forbereder|taler|ser|spørger|lægger|gør|henter|"
        "booker|ordner|organiserer|koordinerer|præsenterer|tester|retter|leverer|udarbejder|indkalder"
    ),
    group="""andet | andre | øvrigt | øvrige | generelt | diverse | alle | resten | fælles | teamet |
        gruppen""",
    not_owner_pattern="før|efter|inden|til|fra|når|under|denne|næste",
    me_pattern="(?-i:mig)|jeg",
    speaker_pattern=r"andre|taler \d+",
    months="""januar | februar | marts | april | maj | juni | juli | august | september | oktober okt |
        november | december""",
    weekdays="mandag man | tirsdag tirs | onsdag ons | torsdag tors | fredag fre | lørdag lør | søndag søn",
    by="senest | til | på | den",
    before="inden | før | i løbet af",
    ordinal_pattern="",
    next_pattern="næste",
    this_pattern="denne|kommende|førstkommende",
    today="i dag | idag | i løbet af dagen",
    part_of_today="i aften | i eftermiddag | i formiddag",
    tomorrow="i morgen | imorgen",
    day_after_tomorrow="i overmorgen | overmorgen",
    within="om | inden for",
    numbers="en et | to | tre | fire",
    day_unit="dag | dage",
    week_unit="uge | uger",
    week_number_pattern="(?:i )?uge",
    time_pattern=(
        r"(?:kl\.?|klokken) ?\d{1,2}(?:[:.]\d{2})?|\d{1,2}:\d{2}|morgen|formiddag|eftermiddag|aften|"
        r"(?:om )?(?:morgenen|formiddagen|eftermiddagen|aftenen)|(?:før |efter )?frokost"
    ),
    next_week_pattern=r"(?:i\s+)?(?:slutningen af\s+|udgangen af\s+)?næste uge|til ugen",
    this_week_pattern=(
        r"(?:i\s+)?denne uge|i ugen|(?:i\s+)?(?:slutningen|udgangen) af (?:ugen|denne uge)|ugens udgang|"
        r"(?:i\s+)?weekenden|ugen"
    ),
    end_of_month_pattern=r"(?:i\s+)?(?:slutningen|udgangen) af (?:måneden|denne måned)|månedens udgang",
    end_of_pattern="(?:i |ved )?(?:slutningen|udgangen) af",
    before_christmas_pattern="(?:før|inden) jul(?:en)?",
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
    detail_label="""beschreibung | details | kontext | hintergrund | notiz | notizen | anmerkung | kommentar |
        priorität | status | ziel | zweck | begründung | ort | umfang | ergebnis | abhängigkeiten""",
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
    articles="die | das | den | ein | eine | einen",
    it="die | das | den",
    unsure_pattern=(
        "vermutlich|vielleicht|möglicherweise|wahrscheinlich|eventuell|evtl|unklar|unsicher|vorgeschlagen|"
        "nicht|oder"
    ),
    and_pattern="und",
    team_pattern=r"alle|(?:das |unser )?(?:ganze )?(?:\w+ )?[\w-]*(?:team|gruppe|abteilung)",
    not_team_pattern=r"für|pro|in|an|mit|von|nach|(?:ziel|alters|kunden|benutzer|nutzer)-?gruppe",
    does_pattern=(
        "soll|sollte|wird|werde|muss|müsste|kann|darf|will|schick(?:t|e)|sende(?:t)?|mach(?:t|e)|"
        "übernimmt|übernehme|kümmert|kümmere|prüf(?:t|e)|klär(?:t|e)|buch(?:t|e)|bestell(?:t|e)|"
        "kontaktier(?:t|e)|erstell(?:t|e)|schreib(?:t|e)|ruft|rufe|aktualisier(?:t|e)|bereitet|bereite|spricht|"
        "spreche|fragt|frage|holt|hole|legt|lege|organisier(?:t|e)|koordinier(?:t|e)|präsentier(?:t|e)|"
        "teste(?:t)?|liefer(?:t|e)|findet|finde|teilt|teile|vereinbart|vereinbare|informier(?:t|e)|gibt|gebe"
    ),
    group="""andere | anderes | sonstige | sonstiges | weitere | weiteres | allgemein | allgemeines |
        verschiedenes | übrige | übriges | rest | alle | gemeinsam | team | das team""",
    not_owner_pattern="vor|nach|bis|für|wenn|während|diese[nrs]?|nächste[nrs]?|kommende[nrs]?",
    me_pattern="(?-i:mich)|ich",
    speaker_pattern=r"andere|sprecher \d+",
    months="""januar jänner | februar | märz mrz | april | mai | juni | juli | august | september |
        oktober okt | november | dezember dez""",
    weekdays="montag | dienstag | mittwoch | donnerstag | freitag | samstag sonnabend | sonntag",
    by="bis | zum | am | spätestens | den | dem",
    before="vor | im laufe",
    ordinal_pattern="",
    next_pattern="nächste[nrs]?",
    this_pattern="diese[nrs]?|kommende[nrs]?",
    today="heute | des tages",
    # In Norwegian and Danish "morgen" alone is the morning, and a deadline is not written so.
    tomorrow="morgen",
    day_after_tomorrow="übermorgen",
    within="in | innerhalb von | innerhalb | binnen",
    numbers="ein eine einem einer | zwei | drei | vier",
    day_unit="tag | tage | tagen",
    week_unit="woche | wochen",
    week_number_pattern="(?:in )?(?:der )?(?:kw|kalenderwoche|woche)",
    time_pattern=(
        r"(?:um )?\d{1,2}(?:[:.]\d{2})? uhr|\d{1,2}:\d{2}|früh|morgen|vormittag|mittag|nachmittag|abend"
    ),
    next_week_pattern=r"(?:ende\s+|in\s+)?(?:der\s+)?(?:nächste|kommende)[rn]? woche",
    this_week_pattern=r"(?:in\s+)?dieser? woche|ende (?:der|dieser) woche|wochenende|der woche",
    end_of_month_pattern=r"ende (?:des|dieses|diesen) monats|monatsende",
    end_of_pattern="ende(?: des)?",
    before_christmas_pattern="(?:vor|bis) weihnachten",
    period_pattern="Quartal|Halbjahr|Woche|Monat",
)

# Words that came after their language. They have a version of their own, since what an earlier version
# found depends on the words it had.
LATER_WORDS = Words(
    version=3,
    # "Handlingar" is also the papers for a Swedish meeting, but models write it over the tasks.
    action="""handlingspunkt | handlingsliste | neste skritt | aksjonspunkt | handlingar |
        uppföljande uppgifter | opfølgende opgaver | opfølgende handlinger | oppfølgende oppgaver |
        handlungsaufgaben | folgeaufgaben""",
    decision="""key decisions | decision | decisions taken | avgjerder | beslutninger tatt |
        viktige beslutninger | vedtatte beslutninger""",
    owner_label="owners | eiere | ansvariga | ansvarlige | verantwortliche personen",
    none_rest="handlingar | uppföljande | opfølgende | oppfølgende | handlungsaufgaben | folgeaufgaben",
)

LANGUAGES = (ENGLISH, NORWEGIAN, SWEDISH, DANISH, GERMAN, NYNORSK, LATER_WORDS)
CODES = frozenset({"en", "no", "sv", "da", "de"})
# From version 4 on, a task can have its owner and deadline on lines under it. Only then are the words in
# detail_label read, so they have no version of their own.
VERSION = max(4, *(words.version for words in LANGUAGES))


def every(field: str, version: int = VERSION) -> tuple[str, ...]:
    """The words of all languages up to a version, each once, longest first so that a pattern of them takes
    the whole."""
    known = {w for words in LANGUAGES if words.version <= version for w in words.listed(field)}
    return tuple(sorted(known, key=lambda w: (-len(w), w)))


def pattern(field: str, version: int = VERSION) -> str:
    """The patterns of all languages up to a version, as one."""
    return "|".join(p for words in LANGUAGES if words.version <= version and (p := getattr(words, field)))


def numbered(field: str) -> dict[str, int]:
    """Months, weekdays and numbers, where the place in the list is what the word means, counted from 0."""
    return {
        word: number
        for words in LANGUAGES
        for number, names in enumerate(words.listed(field))
        for word in names.split()
    }
