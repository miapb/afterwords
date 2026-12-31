"""The words that action items and decisions are recognised by in a summary, language by language.

A summary is written in the meeting's language, but its headings are sometimes left in English, and a
heading says too little to tell the languages apart. So the words of all languages count at once, and a
word must not mean something else in another language here. To add a language:

- add its words here and to LANGUAGES, with the next version, and its code to CODES. Summaries that were
  read with an earlier version are then looked through once more, for what it did not find;
- write the names of the sections for the interface again: `meetingnotes section-names --out
  section-names.json` in service/. Its page of meeting types warns when none of them is in the
  instructions;
- the interface has the few other words it needs in UNNAMED and ME (lib/actionItems.ts).

Words for a language that is here already go in the block with the newest version, or in a new one when that
version has been released."""

import json
import re
from dataclasses import dataclass
from functools import cached_property

# Who can stand between "vil ha" and "til å": "Lena Berg og Ola Hansen", "Speaker 1", "Lena fra salg", "hele
# teamet", but not "VPN-tilgang".
_NAME = r"(?-i:[A-ZÀ-ÖØ-Þ](?!\S*-[a-zß-ÿ]))\S*"
_NAMES = rf"{_NAME}(?:\s+(?:{_NAME}|\d+|og|och|eller|van|von|der|de)){{0,8}}"
_OTHERS = (
    rf"{_NAMES}(?:\s+(?:fra|frå|från|i|på)\s+\S+)?|alle(?:\s+(?:sammen|saman))?|alla|"
    r"(?:noen|nokon|nogen|någon|några|en|ein|ei)(?:\s+(?:andre|andra|annan|annen|anna|anden|a[vf]\s+\S+))?|"
    r"(?:hele\s+|heile\s+|hela\s+)?(?:\w+\s+)?"
    r"\w*(?:team|teamet|teama|gruppen|gruppa|avdelingen|avdelinga|avdelningen|afdelingen)"
)


@dataclass(frozen=True)
class Words:
    """Lists are written with | between the words, in lower case. A field that ends in _pattern is a
    regular expression."""

    # Which version these words came with (see VERSION).
    version: int
    # Section names.
    action: str = ""
    # The same for things that are to be done: "Points to complete", but not "Points to discuss".
    to_do_pattern: str = ""
    # What can stand after the action items in their name: "Tasks and deadlines".
    beside_action: str = ""
    # What the name of a section has when its lines can look like action items and are not: a word for what is
    # done, one for dates, events and who is away, and one for ideas, questions and decisions.
    done_pattern: str = ""
    date_pattern: str = ""
    talk_pattern: str = ""
    # What says that it is still to be done after all: "Not done yet". It goes before the first two of these,
    # and a word for tasks before the second: "Tasks for the event", but not "Completed tasks".
    still_pattern: str = ""
    task_pattern: str = ""
    # What the template's "not stated" becomes. "Not decided" and "unclear" can be said of an event too.
    not_stated: str = ""
    decision: str = ""
    question: str = ""
    topic: str = ""
    other: str = ""
    # "(Owner: Kari, Deadline: Friday)" and the columns of a table.
    owner_label: str = ""
    due_label: str = ""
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
    # The beginnings of does_pattern that say what somebody else is to do: "Jeg vil at Lena booker skolen".
    wants_pattern: str = ""
    # Group labels that are nobody: "Other", and the first word of a time or a reason.
    group: str = ""
    not_owner_pattern: str = ""
    # Who a transcript line starts with: the person who recorded, "others" or "Speaker 1". What is a first
    # name too, such as "Jag", only means the person who recorded in small letters.
    me_pattern: str = ""
    # That word with its capital, which is the person who recorded where a line starts with it: "Jag bokar".
    first_me_pattern: str = ""
    # What that person does after the short form of their word: "J'envoie la liste".
    short_me_pattern: str = ""
    # What a summary can say of that person in brackets: "me (the one who recorded)".
    recorded_pattern: str = ""
    # What a note after a name starts with when it says who helps: "Kari (with help from Ola)".
    with_pattern: str = ""
    # What it has when it can be somebody else's all the same: "Kari (with Ola as the owner)".
    not_help_pattern: str = ""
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
    # The same for a word that only says so before the words of its own language.
    within_pattern: str = ""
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
    to_do_pattern=(
        r"(?:tasks?|actions?|action items?|action points?|items?|points?|things?|steps?|work)"
        r"(?: (?:that|which|we|still|left|needs?|have|has|are|is)){0,4} (?:to|must) (?:be )?"
        r"(?:do|done|completed?|finish(?:ed)?|carry out|carried out|follow up(?: on)?|followed up(?: on)?)|"
        r"(?:actions?|steps?|measures?) (?:that must be |to be |to )taken?|"
        r"(?:still )?to (?:do|be done|complete|be completed|follow up(?: on)?|be followed up)|"
        r"what (?:(?:we|still|needs?|have|has|is|remains) ){0,3}(?:to|must) (?:be )?(?:do|done)(?: next)?"
    ),
    beside_action="owners | deadlines | due dates",
    done_pattern="done|completed|finished|closed|achieved|carried out",
    date_pattern=(
        "progress|updates|status|dates?|deadlines?|calendar|events|schedule|timeline|milestones?|"
        "deliveries|agenda|program(?:me)?|absences?|^holidays?$|^vacations?$|risks?|problems|next time|"
        "meetings|^next meeting"
    ),
    talk_pattern="ideas?|suggestions?|proposals?|decisions?|decided|questions?|topics?",
    still_pattern=r"to (?:be|get)|should|must|needs?|ha(?:ve|s) to|not|yet|unfinished",
    task_pattern="tasks?|actions?|to-?dos?",
    not_stated="not stated | not specified | not mentioned",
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
    recorded_pattern=(
        r"(?:the )?(?:meeting |call )?recorder|(?:the )?(?:one|person|participant|user) "
        r"(?:who|that) (?:recorded|records|is recording|made the recording)"
        r"(?: (?:it|this|(?:the|this) (?:meeting|call)))?"
    ),
    with_pattern="with|together with|along with|(?:helped|assisted|supported) by",
    not_help_pattern="with reservations?|(?-i:as)|in charge|lead|leads|leading",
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
    to_do_pattern=(
        r"(?:(?:oppgaver?|tiltak|aksjon(?:er)?|punkt(?:er)?|saker?|ting) (?:som )?(?:å|vi må)|"
        r"(?:oppgaver|tiltak|aksjoner) vi skal) (?:gjøre|utføre|fullføre|gjennomføre|følge opp)|"
        r"(?:oppgaver|tiltak|aksjoner|punkter|saker|ting|hva)(?: som)? (?:skal|må) "
        r"(?:gjøres|utføres|fullføres|gjennomføres|følges opp)|"
        r"hva vi må gjøre|å (?:gjøre|utføre|fullføre|følge opp)"
    ),
    beside_action="ansvar | ansvarlige | frister | tidsfrister",
    done_pattern="gjort|utførte?|gjennomførte?|ferdige?|fullførte?|avslutte(?:t|de)",
    date_pattern=(
        "fremdrift|framdrift|status|datoer|frister|tidsfrister|kalender|arrangementer|hendelser|tidsplan|"
        "tidslinje|milepæler|leveranser|agenda|program|fravær|^ferie|permisjon|risikoer|problemer|"
        "neste gang|møter|^neste møte"
    ),
    talk_pattern="id[eé]er|forslag|beslutning(?:er)?|vedtak|avgjørelser|spørsmål|temaer",
    still_pattern="skal|må|bør|ikke",
    task_pattern="oppgaver?|tiltak|aksjoner|gjøremål|ansvar",
    not_stated="ikke oppgitt | ikke angitt | ikke spesifisert | ikke nevnt",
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
    # With Nynorsk. "Jeg vil ha Lena til å booke skolen", but "Jeg vil ha tid til å lese" is for me.
    wants_pattern=(
        r"(?:vil|skulle|ser)"
        r"(?:\s+(?:veldig|svært|gjerne|helst|heller|også|òg|nå|no|jo|bare|berre|fortsatt|framleis|absolutt))*"
        r"\s+(?:(?:(?:ønske|ønskje|ynskje|sett)\s+)?at|"
        rf"ha(?:tt)?\s+(?:deg|dykk|dere|ham|han|henne|ho|dem|dei|{_OTHERS})\s+til\s+å)"
    ),
    group="annet | andre | generelt | diverse | øvrig | øvrige | resten | alle | felles | teamet",
    not_owner_pattern="før|etter|innen|til|fra|når|under|denne|neste",
    me_pattern="meg|jeg",
    recorded_pattern=(
        # "Den som tok opp det" can also be who brought it up.
        r"(?:møte)?opptaker(?:en)?|(?:den|personen|brukeren|hun|han) som (?:gjorde opptaket|"
        r"(?:tok|tar|har tatt) opp(?: (?:(?:dette )?møtet|samtalen))?)"
    ),
    with_pattern="med|sammen med|i samarbeid med|(?:hjulpet|assistert|støttet) av",
    not_help_pattern="med mindre|forbehold|som|leder",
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
    to_do_pattern=(
        r"(?:(?:oppgåver?|tiltak|aksjon(?:ar)?|punkt|saker?|ting) (?:som )?(?:å|vi må)|"
        r"(?:oppgåver|tiltak|aksjonar) vi skal) (?:gjere|utføre|fullføre|gjennomføre|følgje opp)|"
        r"(?:oppgåver|tiltak|aksjonar|punkt|saker|ting|kva)(?: som)? (?:skal|må) "
        r"(?:gjerast|utførast|fullførast|gjennomførast|følgjast opp)|"
        r"kva vi må gjere|å (?:gjere|følgje opp)"
    ),
    beside_action="ansvarlege | fristar | tidsfristar",
    done_pattern="avslutta",
    date_pattern=(
        "datoar|fristar|tidsfristar|arrangement|hendingar|milepælar|leveransar|fråvær|problem|neste gong"
    ),
    talk_pattern="idear|avgjerder|avgjersler|tema",
    still_pattern="ikkje",
    task_pattern="oppgåver?|aksjonar|gjeremål",
    not_stated="ikkje oppgitt | ikkje oppgjeve | ikkje spesifisert | ikkje nemnt",
    decision="avgjersler | slutningar | konklusjonar | vedtekne avgjerder | viktige avgjerder",
    question="opne spørsmål | uavklara spørsmål | uavklara | spørsmål som står att",
    topic="emne | diskusjonspunkt | hovudpunkt | hovudtema | diskuterte tema | drøfting",
    other="samandrag | oversyn | deltakarar",
    owner_label="ansvarleg | ansvarlege | eigar | eigarar",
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
    recorded_pattern=(
        r"(?:møte)?opptakar(?:en)?|(?:den|personen|brukaren|ho|han) som (?:gjorde opptaket|"
        r"(?:tok|tek|har teke) opp(?: (?:(?:dette )?møtet|samtalen))?)"
    ),
    with_pattern="saman med|(?:hjelpt|støtta) av",
    not_help_pattern="atterhald|leiar",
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
    to_do_pattern=(
        r"(?:(?:uppgift(?:er)?|åtgärd(?:er)?|punkt(?:er)?|saker?|ärenden?) )?att "
        r"(?:göra|utföra|genomföra|slutföra|åtgärda|vidta|följa upp)|"
        r"(?:uppgifter|åtgärder|punkter|saker|ärenden|vad)(?: som)? (?:ska|skall|måste|behöver) "
        r"(?:göras|utföras|genomföras|slutföras|åtgärdas|vidtas|följas upp)|"
        r"(?:(?:uppgifter|åtgärder|punkter|saker|ärenden|vad)(?: som)? vi (?:måste|behöver)|"
        r"(?:uppgifter|åtgärder)(?: som)? vi ska) (?:göra|utföra|genomföra|slutföra|åtgärda|vidta|följa upp)"
    ),
    beside_action="ansvar | ansvariga | deadlines | tidsfrister",
    done_pattern=(
        "gjort|gjorda|klart|klara uppgifter|färdigt|färdiga|avsluta(?:t|de)|utför(?:t|da)|genomför(?:t|"
        "da)|slutför(?:t|da)"
    ),
    date_pattern=(
        "framsteg|status|datum|tidsfrister|kalender|evenemang|händelser|tidslinje|tidsplan|milstolpar|"
        "leveranser|agenda|program|frånvaro|^semester$|ledighet|risker|problem|nästa gång|möten|"
        "^nästa möte"
    ),
    talk_pattern="idéer|förslag|beslut|frågor|ämnen",
    still_pattern="ska|skall|måste|bör|inte|ej",
    task_pattern="uppgift(?:er)?|åtgärd(?:er)?|ansvar",
    not_stated="""ej angivet | inte angivet | ej angett | inte angett | ej specificerat | inte specificerat |
        ej nämnt | inte nämnt""",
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
    wants_pattern=(
        r"(?:vill|skulle|ser)"
        r"(?:\s+(?:väldigt|mycket|gärna|helst|hellre|också|även|nu|ju|bara|fortfarande|absolut|vilja))*"
        rf"\s+(?:(?:(?<=gärna )se\s+)?att|ha\s+(?:dig|er|honom|henne|dem|{_OTHERS})\s+till\s+att)"
    ),
    group="""övrigt | övriga | annat | andra | allmänt | diverse | blandat | alla | resten | gemensamt |
        teamet | gruppen""",
    # "Till" is a first name too, so it only counts before a word in small letters or a number.
    not_owner_pattern=r"före|efter|innan|inom|från|för|när|under|denna|detta|nästa|till(?=(?-i:\s+[a-zåäö\d]))",
    me_pattern="(?-i:mig|jag)",
    first_me_pattern="(?-i:Jag)",
    recorded_pattern=(
        r"(?:mötes)?inspelare(?:n)?|(?:den|personen|användaren|hon|han) som "
        r"(?:gjorde inspelningen|(?:spelade|spelar|har spelat) in(?: (?:det|mötet|detta möte|samtalet))?)"
    ),
    with_pattern="med|tillsammans med|i samarbete med|(?:hjälpt|assisterad) av",
    not_help_pattern="reservation|förbehåll",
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
    to_do_pattern=(
        r"(?:opgaver?|handling(?:er)?|tiltag|punkt(?:er)?|sager?|ting) at "
        r"(?:gøre|lave|udføre|gennemføre|færdiggøre|følge op på)|"
        r"(?:opgaver|handlinger|tiltag|punkter|sager|ting|hvad),?(?: (?:der|som))? skal "
        r"(?:gøres|laves|udføres|gennemføres|færdiggøres|følges op på)|"
        r"(?:opgaver|handlinger|tiltag),?(?: som)? vi skal "
        r"(?:gøre|lave|udføre|gennemføre|færdiggøre|følge op på)|at (?:gøre|udføre|følge op på)"
    ),
    beside_action="ansvar | ansvarlige | deadlines | frister",
    done_pattern="gjort|udførte?|færdig[et]?|afslutte(?:t|de)|gennemførte?",
    date_pattern=(
        "fremdrift|fremskridt|status|datoer|frister|kalender|arrangementer|begivenheder|tidsplan|"
        "tidslinje|milepæle|leverancer|dagsorden|program|fravær|^ferie|orlov|risici|problemer|næste gang|"
        "møder|^næste møde"
    ),
    talk_pattern="id[eé]er|forslag|beslutning(?:er)?|spørgsmål|emner",
    still_pattern="skal|bør|ikke",
    task_pattern="opgaver?|handlinger|tiltag|ansvar",
    not_stated="ikke angivet | ikke oplyst | ikke specificeret | ikke nævnt",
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
    # Also "Jeg vil gerne have, at Lena booker skolen".
    wants_pattern=(
        r"(?:vil|skulle|ser)"
        r"(?:\s+(?:meget|rigtig|gerne|godt|helst|hellere|også|nu|jo|bare|stadig|absolut))*"
        r"(?:(?:\s+(?:have|ønske|(?<=gerne )se))?,?\s+at|"
        rf"\s+(?:have|haft)\s+(?:dig|jer|ham|hende|dem|{_OTHERS})\s+til\s+at)"
    ),
    group="""andet | andre | øvrigt | øvrige | generelt | diverse | alle | resten | fælles | teamet |
        gruppen""",
    not_owner_pattern="før|efter|inden|til|fra|når|under|denne|næste",
    me_pattern="(?-i:mig)|jeg",
    recorded_pattern=(
        r"(?:møde)?optager(?:en)?|(?:den|personen|brugeren|hun|han),? (?:der|som) "
        r"(?:lavede optagelsen|(?:optog|optager|har optaget)(?: (?:det|mødet|dette møde|samtalen))?)"
    ),
    with_pattern="med|sammen med|i samarbejde med|(?:hjulpet|assisteret|støttet) af",
    not_help_pattern="forbehold|som|leder",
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
    to_do_pattern=(
        r"(?:die )?(?:noch )?(?:zu erledigende|umzusetzende|durchzuführende|auszuführende)n? "
        r"(?:aufgaben|maßnahmen|massnahmen|aktionen|punkte|dinge|arbeiten|schritte)|"
        r"(?:aufgaben|maßnahmen|massnahmen|aktionen|punkte|dinge|arbeiten)"
        r"(?: zu erledigen| umzusetzen| durchzuführen| zur erledigung| zur umsetzung|,? die (?:noch )?"
        r"(?:zu erledigen sind|(?:erledigt|umgesetzt) werden (?:müssen|sollen)|wir (?:noch )?"
        r"(?:erledigen|umsetzen) müssen))|"
        r"was (?:noch )?zu (?:tun|erledigen) ist|was ist (?:noch )?zu (?:tun|erledigen)|"
        r"was (?:noch )?(?:getan|gemacht|erledigt) werden muss|was wir (?:noch )?(?:tun|erledigen) müssen"
    ),
    beside_action="verantwortliche | fristen | termine | deadlines",
    done_pattern=(
        r"getan|erledigt\w*|abgeschlossen\w*|umgesetzt\w*|durchgeführt\w*|fertig(?:e[nrs]?)?|"
        r"fertiggestellt\w*"
    ),
    date_pattern=(
        "fortschritte?|status|^stand(?: de[rs]|$)|projektstand|termine|fristen|kalender|veranstaltungen|"
        r"ereignisse|zeitplan|meilensteine|lieferungen|agenda|tagesordnung|programm|abwesenheit\w*|"
        r"^urlaub\w*|^ferien|risiken|probleme|nächstes? mal|besprechungen|^nächste[rs]? (?:treffen|"
        "besprechung|termin)"
    ),
    talk_pattern=r"ideen|vorschläge|entscheidung\w*|beschlüsse|fragen|themen",
    still_pattern="muss|müssen|sollte|soll|sollen|nicht|noch|wer erledigt",
    task_pattern="aufgaben?|maßnahmen?|massnahmen?|to-?dos",
    not_stated="nicht angegeben | keine angabe | nicht genannt | nicht erwähnt | nicht spezifiziert",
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
    wants_pattern=(
        r"will(?:\s+(?:auch|sehr|gern|gerne|lieber|unbedingt|wirklich|nur|noch|immer|weiterhin|jetzt|ja|einfach))*"
        r",?\s+da(?:ss|ß)"
    ),
    group="""andere | anderes | sonstige | sonstiges | weitere | weiteres | allgemein | allgemeines |
        verschiedenes | übrige | übriges | rest | alle | gemeinsam | team | das team""",
    not_owner_pattern="vor|nach|bis|für|wenn|während|diese[nrs]?|nächste[nrs]?|kommende[nrs]?",
    me_pattern="(?-i:mich)|ich",
    recorded_pattern=(
        r"(?:(?:der|die) )?(?:(?:aufnehmende|aufzeichnende)(?:r| person)?)|"
        r"(?:(?:die )?person|der(?:jenige)?|die(?:jenige)?)(?:,? (?:der|die))? "
        r"(?:(?:(?:es|das meeting|das treffen|das gespräch|die besprechung|die sitzung) )?"
        r"(?:aufgenommen|aufgezeichnet)|die aufnahme gemacht) hat"
    ),
    with_pattern="mit|zusammen mit|gemeinsam mit|in zusammenarbeit mit|unterstützt (?:von|durch)",
    not_help_pattern="vorbehalt|als|leitet|leitung",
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


# More names for the action items, of the same kinds in every language: what is to be done, who got it, what
# was agreed, with who and when, and what is left. A name that can as well be a topic is left out, such as
# "Veien videre", "Action plan" and "Tasks and responsibilities"; "ansvar" can also be who has them.
MORE_WORDS = Words(
    version=5,
    action="""tasks to complete | tasks to be completed | tasks to be done | tasks to do | things to do |
        to-do list | to do list | todo list | to-do items | task list | action list |
        assigned tasks | assigned actions | assigned action items | task assignments | agreed tasks |
        agreed actions | agreed action items | agreed action points | agreed next steps | next actions |
        next tasks | follow-ups | follow-up actions | follow-up tasks | follow-up items |
        tasks and owners | tasks and deadlines | tasks and actions | tasks and next steps |
        actions and owners | actions and tasks | actions and next steps | action items and owners |
        action items and next steps |
        next steps and tasks | next steps and actions | next steps and action items | open tasks |
        open actions | open action items | outstanding tasks | outstanding actions |
        outstanding action items | pending tasks | remaining tasks | upcoming tasks | required actions |
        actions required | actions to take | actions to be taken | division of tasks |
        oppgaver å gjøre | oppgaver å utføre | oppgaver som skal gjøres | oppgaver som må gjøres |
        oppgaver som skal utføres | ting å gjøre | ting som skal gjøres | ting som må gjøres | å gjøre |
        tiltaksliste | tildelte oppgaver | fordelte oppgaver | oppgavefordeling | fordeling av oppgaver |
        avtalte oppgaver | avtalte tiltak | avtalte handlinger |
        avtalte aksjonspunkter | avtalte neste steg | neste oppgaver | oppfølgingsoppgaver |
        oppgaver og ansvar | oppgaver og ansvarlige | oppgaver og frister | oppgaver og tiltak |
        oppgaver og neste steg | tiltak og ansvar | tiltak og ansvarlige | tiltak og oppgaver |
        tiltak og neste steg | aksjonspunkter og ansvarlige | neste steg og oppgaver |
        neste steg og tiltak | åpne oppgaver | utestående oppgaver | gjenstående oppgaver |
        kommende oppgaver |
        oppgåver å gjere | oppgåver å utføre | oppgåver som skal gjerast | oppgåver som må gjerast |
        oppgåver som skal utførast | ting å gjere | ting som skal gjerast | ting som må gjerast | å gjere |
        tildelte oppgåver | fordelte oppgåver | oppgåvefordeling | fordeling av oppgåver |
        avtalte oppgåver | neste oppgåver | oppfølgingsoppgåver | oppgåver og ansvar |
        oppgåver og ansvarlege | oppgåver og fristar | oppgåver og tiltak | oppgåver og neste steg |
        tiltak og ansvarlege | tiltak og oppgåver | neste steg og oppgåver | opne oppgåver |
        uteståande oppgåver | attståande oppgåver | komande oppgåver |
        uppgifter att göra | uppgifter att utföra | uppgifter som ska göras | uppgifter som måste göras |
        uppgifter som ska utföras | saker att göra | saker som ska göras | saker som måste göras |
        uppgiftslista | tilldelade uppgifter | fördelade uppgifter | uppgiftsfördelning |
        fördelning av uppgifter | överenskomna uppgifter | avtalade uppgifter | överenskomna åtgärder |
        avtalade åtgärder | beslutade åtgärder | överenskomna nästa steg | nästa uppgifter |
        uppföljningsuppgifter | uppgifter och ansvar | uppgifter och ansvariga | uppgifter och deadlines |
        uppgifter och tidsfrister | uppgifter och åtgärder | uppgifter och nästa steg |
        åtgärder och ansvar | åtgärder och ansvariga | åtgärder och uppgifter | åtgärder och nästa steg |
        åtgärdspunkter och ansvariga | nästa steg och uppgifter | nästa steg och åtgärder |
        öppna uppgifter | öppna åtgärder | utestående uppgifter | återstående uppgifter |
        kommande uppgifter | kommande åtgärder |
        opgaver at udføre | opgaver at løse | opgaver at lave | opgaver der skal løses |
        opgaver, der skal løses | opgaver som skal løses | opgaver der skal udføres |
        opgaver, der skal udføres | opgaver der skal laves | opgaver, der skal laves | ting at gøre |
        ting der skal gøres | ting, der skal gøres | at gøre | tildelte opgaver | fordelte opgaver |
        opgavefordeling | fordeling af opgaver | aftalte opgaver | aftalte handlinger |
        aftalte handlingspunkter | aftalte tiltag | aftalte næste skridt | næste opgaver |
        opfølgningsopgaver | opgaver og ansvar | opgaver og ansvarlige | opgaver og deadlines |
        opgaver og frister | opgaver og handlinger | opgaver og tiltag | opgaver og næste skridt |
        handlinger og ansvarlige | handlingspunkter og ansvarlige | tiltag og ansvarlige |
        tiltag og opgaver | næste skridt og opgaver | åbne opgaver | udestående opgaver |
        resterende opgaver | kommende opgaver |
        zu erledigende aufgaben | noch zu erledigende aufgaben | zu erledigen | noch zu erledigen |
        zu tun | zugewiesene aufgaben | zugeteilte aufgaben | verteilte aufgaben | aufgabenverteilung |
        verteilung der aufgaben | vereinbarte aufgaben | vereinbarte maßnahmen | vereinbarte massnahmen |
        beschlossene maßnahmen | beschlossene massnahmen | vereinbarte nächste schritte |
        nächste aufgaben | weitere schritte | aufgaben und verantwortliche |
        aufgaben und fristen | aufgaben und nächste schritte | maßnahmen und verantwortliche |
        massnahmen und verantwortliche | maßnahmen und nächste schritte | massnahmen und nächste schritte |
        nächste schritte und aufgaben | nächste schritte und maßnahmen | nächste schritte und massnahmen |
        anstehende aufgaben | ausstehende aufgaben | verbleibende aufgaben | kommende aufgaben |
        action steps | follow-up steps | steps to take | tasks assigned | tasks agreed | actions assigned |
        actions agreed | handlepunkter | handlingsoppgaver | handlingsoppgåver | gjøreliste | gjereliste |
        aksjonsliste | to do-liste | handlingsuppgifter | handlingslista | aktionslista | handlingsopgaver |
        gøremålsliste | aktionsliste | maßnahmenliste | massnahmenliste | noch zu tun | key action items |
        list of action items | summary of action items | open to-dos | offene to-dos | zu erledigendes |
        gjøremålsliste | gjeremålsliste | att göra-punkter | points to complete | items to complete |
        things to follow up | punkter å gjøre | punkter å følge opp | ting å følge opp | punkt å gjere |
        punkt å følgje opp | ting å følgje opp | punkter att göra | punkter att följa upp |
        saker att följa upp | punkter at gøre | punkter at følge op på | ting at følge op på |
        zu erledigende punkte | umzusetzende maßnahmen | punkte zu erledigen""",
    none="ingenting",
    none_rest="""to do | to complete | to be done | å gjøre | å utføre | å gjere | att utföra | at udføre |
        zu erledigen""",
)


def _each(nots: str, words: str) -> str:
    return " | ".join(f"{no} {word}" for no in nots.split() for word in words.split())


# Our request asks for "not stated" where nobody said who or when. Free models translate half of it, or its
# words one by one.
_NOT_STATED = " | ".join((
    _each("ikke ikkje inte ej nicht niet non pas", "stated specified mentioned"),
    _each("not", "oppgitt angitt spesifisert nevnt oppgjeve nemnt angivet angett specificerat nämnt oplyst "
          "specificeret nævnt angegeben genannt erwähnt spezifiziert précisé spécifié indiqué mentionné "
          "vermeld opgegeven aangegeven genoemd gespecificeerd"),
    _each("ikke", "sagt uttalt oppgis opplyst angis udtalt"),
    _each("ikkje", "sagt uttalt opplyst angitt"),
    _each("inte ej", "sagt uttalat uppgett"),
    _each("nicht", "gesagt ausgesagt angeben"),
    _each("niet", "gezegd"),
    _each("non pas", "dit dite énoncé énoncée"),
    _each("pas", "indiqué indiquée spécifié spécifiée"),
))
HALF_TRANSLATED = Words(
    version=6,
    not_stated=_NOT_STATED,
    # The same for other words that stand for nothing. "Antrag - Berg - nicht gestellt" can say that nobody
    # made the request, so those words alone don't tell that a line is an action item.
    missing=" | ".join((
        _NOT_STATED,
        _each("not ikke ikkje inte ej nicht niet non pas",
              "given set decided known provided defined assigned"),
        _each("ikke", "stilt stillet opgivet gitt givet avtalt tildelt definert defineret"),
        _each("ikkje", "stilt gitt gjeve avtalt tildelt definert"),
        _each("inte ej", "ställt uppgivet givet avtalat tilldelat tilldelad definierat"),
        _each("nicht", "gestellt festgestellt mitgeteilt gegeben vereinbart vergeben zugeteilt definiert"),
        _each("niet", "gesteld gemeld meegedeeld gedefinieerd"),
        _each("non pas", "déclaré déclarée"),
        _each("pas", "donné donnée attribué attribuée"),
    )),
)


# French writes a word such as "d'action" with either of two apostrophes, so both are here. Left out: short
# forms of the weekdays ("mar" is March, "mer" is "more" in Norwegian), "les" among the articles (Norwegian
# "read"), and the verbs that English has too, before a name that is a verb as well ("Will organise it").
FRENCH = Words(
    version=5,
    action="""action | actions à mener | actions à entreprendre | actions à suivre | actions à faire |
        actions à réaliser | actions à prendre | actions de suivi | actions décidées | actions convenues |
        actions et responsables | points d'action | points d’action | point d'action | point d’action |
        actions requises | prochaines actions | éléments d'action | éléments d’action | éléments à traiter |
        éléments à suivre | éléments à faire | points à suivre | plan d'action |
        plan d’action | plan d'actions | plan d’actions | liste d'actions | liste d’actions |
        liste des actions | tâches | tâche | tâches à faire | tâches à effectuer | tâches à réaliser |
        tâches et actions | actions et tâches | liste des tâches | à faire | prochaines étapes |
        prochaine étape | étapes suivantes | suivi | suivis | suites à donner |
        tâches à accomplir | tâches à exécuter | tâches à terminer | tâches à mener | tâches à suivre |
        tâches de suivi | tâches assignées | tâches attribuées | tâches confiées | tâches convenues |
        tâches décidées | prochaines tâches | répartition des tâches | liste de tâches |
        tâches et responsables | tâches et échéances |
        tâches et prochaines étapes | tâches en attente | tâches en suspens | tâches ouvertes |
        tâches restantes | tâches à venir | choses à faire | reste à faire | actions à accomplir |
        actions à effectuer | actions à exécuter | actions assignées | actions attribuées |
        actions et échéances | actions et prochaines étapes |
        actions en attente | actions à venir | prochaines étapes et tâches | prochaines étapes et actions |
        mesures à prendre | points à faire | points à réaliser | points à accomplir | éléments à réaliser""",
    # Not "Points à traiter" and "Points à régler", which can be what was talked about.
    to_do_pattern=(
        r"(?:d[e'’] ?)?(?:points?|éléments?|choses?|tâches?|actions?|mesures?|démarches?|travail)"
        r"(?: restante?s?| qui restent)? à "
        r"(?:faire|réaliser|accomplir|effectuer|exécuter|mener|entreprendre|terminer|finaliser)|"
        r"(?:d[e'’] ?)?(?:(?:tâches?|actions?) à (?:traiter|régler|prévoir)|mesures? à prendre)|"
        r"à (?:réaliser|accomplir|effectuer|exécuter)|ce qu(?:i|['’]il)(?: nous)? reste à faire|"
        r"ce que nous (?:devons|avons à) faire|ce qu['’]on doit faire"
    ),
    beside_action="responsables | échéances | délais",
    done_pattern="(?:terminé|fini|fait|réalisé|accompli|effectué|achevé)e?s?",
    date_pattern=(
        "avancement|progrès|statut|dates?|échéances|délais|calendrier|[ée]v[ée]nements?|évènements?|"
        "jalons|livraisons|livrables|ordre du jour|programme|absences?|^vacances|congés|risques?|"
        "problèmes|prochaine fois|réunions|^prochaine réunion"
    ),
    talk_pattern="idées?|suggestions?|propositions?|décisions?|questions?|sujets?",
    still_pattern="doit|doivent|devons|pas|reste(?:nt)?|à (?:faire|terminer|finir)",
    task_pattern="tâches?|actions?",
    not_stated="""non précisé | non précisée | non spécifié | non spécifiée | non indiqué | non indiquée |
        non mentionné | non mentionnée""",
    decision="""décisions | décision | décisions prises | décisions clés | décisions importantes |
        décisions principales | principales décisions | relevé de décisions""",
    question="""questions ouvertes | question ouverte | questions en suspens | questions en attente |
        questions non résolues | questions sans réponse | questions à clarifier | points ouverts |
        points en suspens | points en attente | points à clarifier""",
    topic="""sujets | sujets abordés | sujets discutés | sujets traités | thèmes | thèmes abordés |
        thèmes discutés | points abordés | points discutés | points clés | points principaux |
        points importants""",
    other="""résumé | synthèse | compte rendu | compte-rendu | aperçu | vue d'ensemble | vue d’ensemble |
        participantes | présents | personnes présentes""",
    owner_label="""responsable | responsables | personne responsable | propriétaire | assigné à | assignée à |
        attribué à | attribuée à | en charge | pilote""",
    due_label="""échéance | echéance | date limite | date d'échéance | date d’échéance | délai | deadline |
        à faire avant | au plus tard""",
    task_column="tâche | tâches | action | actions | action à mener | quoi",
    owner_column="""responsable | responsables | personne responsable | propriétaire | assigné à |
        attribué à | en charge | pilote | qui""",
    due_column="""échéance | echéance | date limite | date d'échéance | date d’échéance | délai | deadline |
        quand""",
    missing="""non précisé | non précisée | non spécifié | non spécifiée | non mentionné | non mentionnée |
        non défini | non définie | non indiqué | non indiquée | non attribué | non attribuée | non assigné |
        non assignée | non communiqué | non communiquée | non renseigné | non renseignée | non fixé |
        non fixée | non déterminé | non déterminée | non décidé | non décidée | non convenu | non convenue |
        non connu | non connue | non donné | non donnée | pas précisé | pas précisée | pas mentionné |
        pas mentionnée | pas défini | pas définie | pas clair | pas décidé | à définir | à préciser |
        à déterminer | à confirmer | à décider | inconnu | inconnue | indéfini | indéfinie | aucun | aucune |
        aucune échéance | aucun délai | aucun responsable | pas d'échéance | pas d’échéance |
        sans échéance | personne | néant""",
    none="""aucun | aucune | aucun de | rien | pas | il n'y a pas | il n’y a pas | il n'y a aucune |
        il n’y a aucune | non précisé | néant""",
    none_rest="""action | actions | tâche | tâches | suivi | décision | décisions | d'action | d’action |
        d'actions | d’actions | de tâche | de tâches | de décision | de décisions | point d'action |
        point d’action | points d'action | points d’action | prochaine étape | à faire | à accomplir |
        à signaler |
        spécifique | concrète | précise | n'a été | n’a été | convenue | convenues | convenu | définie |
        définies | mentionnée | mentionnées | mentionné | identifiée | identifiées | attribuée |
        attribuées | prise | prises | décidée | décidé""",
    articles="le | la | un | une",
    it="le | la",
    unsure_pattern=(
        "peut-être|probablement|sans doute|éventuellement|possiblement|incertaine?|à confirmer|proposée?|"
        "suggérée?|ou"
    ),
    # "Et" is an article in Norwegian and Danish, so it needs a name or a person after it.
    and_pattern="et(?= (?:(?-i:[A-ZÀ-ÖØ-Þ])|moi|de |d['’]|l['’]))",
    # "Équipe de Kari" is not a team that has a name.
    team_pattern=(
        r"tous|toutes|tout le monde|(?:toute )?(?:l['’])?[ée]quipe(?: (?!(?:de|du|des)\b|d['’])[\w-]+){0,2}|"
        r"(?:(?:le )?groupe|le (?:service|département)) (?!(?:de|du|des)\b|d['’])[\w-]+"
    ),
    not_team_pattern=r"pour|par|à|au|aux|avec|sans|chez|(?:groupe|équipe) cible",
    does_pattern=(
        "va|vont|doit|doivent|devra|devront|devrait|peut|peuvent|pourra|veut|fera|feront|fait|prend|prendra|"
        "envoie|enverra|prépare|préparera|rédige|rédigera|écrit|écrira|appelle|appellera|contacte|contactera|"
        "vérifie|vérifiera|organisera|réserve|réservera|commande|commandera|crée|créera|partage|partagera|"
        "présente|présentera|transmet|transmettra|relance|relancera|planifie|planifiera|demande|demandera|"
        "cherche|cherchera|trouve|trouvera|regarde|regardera|étudie|étudiera|clarifie|clarifiera|corrige|"
        "corrigera|teste|testera|livre|livrera|informe|informera|finalisera|donne|donnera|apporte|apportera|"
        "mettra|s['’]occupe|s['’]occupera|se charge|se chargera|met (?:à jour|en place)|"
        "(?<!\\bWill )(?<!\\bMay )(?:organise|finalise|examine)|coordonne|"
        # "Je".
        "vais|dois|peux|veux|ferai|fais|prends|enverrai|écris|appellerai|mets|"
        "m['’]occupe|m['’]en occupe|me charge"
    ),
    wants_pattern=(
        r"(?:veux|veut|veulent)"
        r"(?:\s+(?:bien|aussi|vraiment|surtout|absolument|toujours|encore|plutôt|juste|seulement|donc))*"
        r"\s+(?:que|qu['’])"
    ),
    group="""autre | autres | divers | général | généralités | commun | reste | tous | toutes |
        tout le monde | équipe | l'équipe | l’équipe | toute l'équipe | toute l’équipe | non attribué |
        non attribuées""",
    not_owner_pattern=(
        "avant|après|d['’]ici|pour|dès|jusqu['’]|pendant|lors|quand|cette|prochaine?s?|semaine|au plus tard"
    ),
    # Moi is a name too, and JE can be somebody's initials.
    me_pattern="(?-i:moi|[Jj]e)",
    short_me_pattern=(
        "[Jj]['’](?=(?:envoie|enverrai|appelle|appellerai|écris|écrirai|organise|organiserai|irai|étudie|"
        "étudierai|informe|informerai|apporte|apporterai|invite|inviterai|achète|achèterai|ajoute|ajouterai|"
        "aide|aiderai|analyse|analyserai|annonce|annoncerai|avertis|avertirai|examine|examinerai|imprime|"
        "imprimerai|installe|installerai|essaie|essaierai|explique|expliquerai|ouvre|ouvrirai|"
        "actualise|actualiserai)\\b)"
    ),
    recorded_pattern=(
        r"(?:la )?(?:personne|participante?) (?:qui|ayant) (?:a )?(?:enregistré|fait l['’]enregistrement)"
        r"(?: (?:la réunion|l['’]appel|cette réunion|la conversation))?|"
        r"(?:celui|celle) qui (?:enregistre|a enregistré|a fait l['’]enregistrement)"
        r"(?: (?:la réunion|l['’]appel|cette réunion|la conversation))?"
    ),
    with_pattern="avec|en collaboration avec|(?:aidée?|assistée?|soutenue?) (?:de|par)",
    not_help_pattern="réserves?|comme|en tant que|dirige",
    speaker_pattern=r"autres|les autres|intervenante? \d+|locuteur \d+|locutrice \d+|orateur \d+",
    months="""janvier janv | février fevrier févr fév | mars | avril avr | mai | juin | juillet juil |
        août aout | septembre sept | octobre oct | novembre | décembre decembre déc""",
    weekdays="lundi | mardi | mercredi | jeudi | vendredi | samedi | dimanche",
    by="""le | pour | pour le | d'ici | d’ici | d'ici le | d’ici le | d'ici au | d’ici au | jusqu'à |
        jusqu’à | jusqu'au | jusqu’au | au plus tard | au plus tard le""",
    before="avant | avant le | dès | dès le | à partir de | à partir du | dans le courant de | courant",
    ordinal_pattern="er",
    # "Vendredi prochain" has it after the day, and gets no date either.
    next_pattern="prochain",
    this_pattern="ce",
    today="""aujourd'hui | aujourd’hui | dans la journée | fin de journée | en fin de journée |
        la fin de la journée""",
    part_of_today="ce soir | ce matin | cet après-midi",
    tomorrow="demain",
    day_after_tomorrow="après-demain | après demain",
    within="dans | sous | dans les | d'ici | d’ici",
    numbers="un une | deux | trois | quatre",
    day_unit="jour | jours",
    week_unit="semaine | semaines",
    week_number_pattern="(?:en |la )?semaine",
    time_pattern=(
        r"(?:à |vers |avant )?\d{1,2} ?h(?: ?\d{2})?|(?:à |vers |avant )?\d{1,2}:\d{2}|(?:à |avant )?midi|"
        r"(?:au |le |dans la |dans l['’]|en )?(?:matin|matinée|après-midi|soir|soirée|fin de journée)|"
        r"(?:avant |après )(?:le )?déjeuner|au plus tard"
    ),
    next_week_pattern=r"(?:(?:à |en )?(?:la )?fin de )?(?:la )?semaine prochaine",
    this_week_pattern=(
        r"cette semaine|(?:à |en )?(?:la )?fin de (?:la |cette )?semaine|(?:le |ce )?week-?end|la semaine"
    ),
    end_of_month_pattern=r"(?:à |en )?(?:la )?fin (?:du |de ce |de )mois",
    end_of_pattern="(?:à |en )?(?:la )?fin(?: de| du mois de)?",
    before_christmas_pattern="(?:avant|d['’]ici|pour) (?:noël|noel)",
)

# Left out: "of" (or) among what makes an owner unsure, since English "Head of Sales" has it, "anders" (other)
# and "allen" (all), which are first names, the short forms of the weekdays, and infinitives, as "Jan bellen"
# is a call to Jan.
DUTCH = Words(
    version=5,
    action="""actiepunten | actiepunt | acties | actie | actie-items | actie-punten | actielijst |
        actiepuntenlijst | actieplan | openstaande acties | openstaande actiepunten |
        acties en verantwoordelijken | taken | taak | takenlijst | taken en acties | acties en taken |
        taken en actiepunten | actiepunten en taken | uit te voeren acties | uit te voeren taken |
        te nemen acties | te ondernemen acties | acties te ondernemen | te doen | to-do's | to-do’s |
        to do's | to do’s | to-dolijst | to-do-lijst | to-do lijst | todolijst | vervolgstappen |
        vervolgstap | volgende stappen | volgende stap | vervolgacties | vervolg | opvolging |
        opvolgpunten | taken om uit te voeren | taken om te doen | te verrichten taken |
        dingen om te doen | dingen te doen | nog te doen | toegewezen taken | toegewezen acties |
        verdeelde taken | taakverdeling | verdeling van taken | verdeling van de taken |
        afgesproken taken | afgesproken acties | afgesproken actiepunten | afgesproken vervolgstappen |
        volgende taken | volgende acties | vervolgtaken | opvolgtaken | opvolgacties |
        taken en verantwoordelijken | taken en deadlines |
        taken en vervolgstappen | acties en deadlines |
        acties en vervolgstappen | actiepunten en verantwoordelijken | actiepunten en vervolgstappen |
        vervolgstappen en taken | vervolgstappen en acties | open taken | open acties | open actiepunten |
        openstaande taken | resterende taken | komende taken | komende acties | actiestappen |
        punten om te doen | punten om op te volgen | zaken om op te volgen |
        toegewezen actiepunten | overeengekomen acties | lijst met actiepunten | te nemen stappen |
        te ondernemen stappen""",
    to_do_pattern=(
        r"(?:nog )?(?:uit te voeren|af te ronden|op te volgen|te verrichten) "
        r"(?:taken|acties|actiepunten|punten|zaken|dingen|stappen|werkzaamheden)|"
        r"(?:(?:taken|acties|actiepunten|punten|zaken|dingen|werkzaamheden) )?(?:om )?(?:nog )?"
        r"(?:te doen|uit te voeren|af te ronden|op te volgen)|stappen te (?:nemen|ondernemen)|"
        r"(?:taken|acties|actiepunten|punten|zaken|dingen|werkzaamheden) die (?:nog )?"
        r"(?:moeten gebeuren|(?:gedaan|uitgevoerd|afgerond|opgevolgd) moeten worden|"
        r"moeten worden (?:gedaan|uitgevoerd|afgerond|opgevolgd))|"
        r"wat (?:er )?(?:nog )?moet (?:er )?(?:nog )?gebeuren|wat (?:er )?(?:nog )?gedaan moet worden|"
        r"(?:wat|dingen die) we (?:nog )?moeten doen"
    ),
    beside_action="verantwoordelijken",
    done_pattern=r"gedaan|gedane|klaar|uitgevoerde?|afgerond\w*|voltooid\w*",
    date_pattern=(
        "voortgang|status|belangrijke data|datums|termijnen|kalender|evenementen|gebeurtenissen|tijdlijn|"
        "mijlpalen|leveringen|agenda|programma|afwezigheid|^vakantie|verlof|risico[’']s|problemen|"
        "volgende keer|vergaderingen|^volgende vergadering"
    ),
    talk_pattern="ideeën|suggesties|voorstellen|besluiten|beslissingen|vragen|onderwerpen",
    still_pattern="moet|moeten|niet|nog",
    task_pattern="taak|taken|acties?|actiepunten",
    not_stated="niet vermeld | niet opgegeven | niet aangegeven | niet genoemd | niet gespecificeerd",
    decision="""besluiten | besluit | beslissingen | beslissing | genomen besluiten | genomen beslissingen |
        belangrijke besluiten | belangrijke beslissingen | belangrijkste besluiten |
        belangrijkste beslissingen | besluitenlijst | vastgelegde besluiten | vastgelegde beslissingen |
        afspraken | gemaakte afspraken""",
    question="""open vragen | openstaande vragen | vragen | onbeantwoorde vragen | onopgeloste vragen |
        open punten | openstaande punten | onduidelijkheden""",
    topic="""onderwerpen | besproken onderwerpen | thema's | thema’s | besproken thema's |
        besproken thema’s | discussie | discussiepunten | besproken punten | hoofdpunten | kernpunten |
        belangrijkste punten""",
    other="samenvatting | overzicht | deelnemers | aanwezigen | aanwezig",
    owner_label="""verantwoordelijk | verantwoordelijke | verantwoordelijken | verantwoordelijke persoon |
        eigenaar | actiehouder | toegewezen aan""",
    due_label="""deadline | uiterlijk | uiterste datum | vervaldatum | streefdatum | einddatum | termijn |
        gereed op""",
    # "Taken" is in `_column_kinds`: an English table can have a column of what is taken.
    task_column="taak | actie | actiepunt | wat",
    owner_column="""verantwoordelijk | verantwoordelijke | verantwoordelijke persoon | eigenaar |
        actiehouder | toegewezen aan | wie""",
    due_column="""deadline | uiterlijk | uiterste datum | vervaldatum | streefdatum | einddatum | termijn |
        wanneer""",
    missing="""niet vermeld | niet genoemd | niet opgegeven | niet aangegeven | niet gespecificeerd |
        niet bepaald | niet vastgesteld | niet vastgelegd | niet afgesproken | niet toegewezen | niet bekend |
        niet besproken | niet gegeven | niet ingevuld | niet duidelijk | nog niet bekend | nog niet bepaald |
        nog te bepalen | nader te bepalen | n.t.b | ntb | n.v.t | nvt | onbekend | onduidelijk | ontbreekt |
        geen | geen deadline | geen datum | geen eigenaar | geen verantwoordelijke | niemand""",
    none="geen | er zijn geen | er waren geen | er is geen | er werden geen | niets | niet vermeld",
    none_rest="""actiepunten | actiepunt | acties | actie | taken | taak | vervolgstappen | vervolgacties |
        volgende stappen | besluiten | besluit | beslissingen | beslissing | afspraken | te doen |
        om uit te voeren | concrete | specifieke | expliciete | afgesproken | genoemd | vermeld |
        toegewezen | genomen | gemaakt | vastgesteld | vastgelegd | geïdentificeerd | besproken | besloten |
        zijn | is | werden""",
    articles="de | het | een",
    it="het",
    unsure_pattern=(
        "misschien|mogelijk|waarschijnlijk|wellicht|vermoedelijk|eventueel|onzeker|onduidelijk|voorgesteld|"
        "niet"
    ),
    # "En" is an article in Norwegian, Swedish and Danish, so it needs a name or a person after it.
    and_pattern="en(?= (?:(?-i:[A-ZÀ-ÖØ-Þ])|ik|mij|de |het |van ))",
    team_pattern=(
        r"iedereen|allemaal|(?:het |de |ons |onze )?(?:hele )?(?:\w+ )?[\w-]*(?:team|groep|afdeling)"
    ),
    not_team_pattern=r"voor|in|op|met|van|naar|door|aan|(?:doel|leeftijds|klant|klanten|gebruikers)groep",
    does_pattern=(
        "zal|zullen|gaat|gaan|moet|moeten|kan|kunnen|wil|mag|stuurt|verstuurt|maakt|belt|mailt|checkt|"
        "controleert|schrijft|regelt|neemt|vraagt|zoekt|boekt|reserveert|bestelt|deelt|onderzoekt|"
        "organiseert|levert|overlegt|bespreekt|zet|haalt|geeft|informeert|bekijkt|kijkt|houdt|rondt|"
        "presenteert|coördineert|bereidt|werkt|zorgt|doet|krijgt|legt|contacteert|benadert|vult|helpt|"
        "brengt|leest|verzamelt|verdeelt|(?:test|plant) (?=(?:de|het|een)\\b)|"
        # "Ik".
        "(?<=[Ii]k )(?:ga|stuur|maak|bel|mail|check|controleer|schrijf|regel|neem|vraag|zoek|boek|reserveer|"
        "bestel|deel|onderzoek|organiseer|lever|overleg|haal|geef|informeer|bekijk|kijk|houd|bereid|werk|"
        "zorg|doe|leg|test|plan)"
    ),
    wants_pattern=(
        r"wil(?:\s+(?:heel|erg|graag|ook|echt|liever|het|liefst|nog|nu|wel|eigenlijk|toch|absoluut|alleen))*"
        r",?\s+dat"
    ),
    group="""overig | overige | overigen | algemeen | diversen | divers | rest | iedereen | allemaal |
        gezamenlijk | hele team | het team | het hele team | niet toegewezen""",
    # "Na" is a name too, so it only counts before a word in small letters or a number.
    not_owner_pattern=(
        r"voor|vóór|tot|tijdens|binnen|vanaf|wanneer|volgende|komende|deze|uiterlijk|"
        r"na(?=(?-i:\s+[a-zà-öø-ÿ\d]))"
    ),
    # "Mij" as it stands in a sentence, not the start of a name, and IK can be somebody's initials.
    me_pattern="(?-i:mij|[Ii]k)",
    recorded_pattern=(
        r"(?:de )?(?:persoon|deelnemer|gebruiker|degene) die (?:(?:het|de vergadering|het gesprek|"
        r"deze vergadering|de meeting) )?(?:heeft opgenomen|opgenomen heeft|opnam|opneemt|"
        r"de opname (?:maakte|heeft gemaakt))"
    ),
    with_pattern="met|samen met|in samenwerking met|(?:geholpen|ondersteund) door",
    not_help_pattern="voorbehoud|leidt|leiding",
    speaker_pattern=r"anderen|spreker \d+",
    months="""januari | februari | maart mrt | april | mei | juni | juli | augustus | september |
        oktober okt | november | december""",
    # Dutch writes the part of the day in the same word, and the day is the same.
    weekdays="""maandag maandagochtend maandagmorgen maandagmiddag maandagavond |
        dinsdag dinsdagochtend dinsdagmorgen dinsdagmiddag dinsdagavond |
        woensdag woensdagochtend woensdagmorgen woensdagmiddag woensdagavond |
        donderdag donderdagochtend donderdagmorgen donderdagmiddag donderdagavond |
        vrijdag vrijdagochtend vrijdagmorgen vrijdagmiddag vrijdagavond |
        zaterdag zaterdagochtend zaterdagmorgen zaterdagmiddag zaterdagavond |
        zondag zondagochtend zondagmorgen zondagmiddag zondagavond""",
    by="uiterlijk | uiterlijk op | op | tegen | per | tot en met | t/m",
    before="voor | vóór | tot | vanaf | in de loop van",
    ordinal_pattern="e|ste|de",
    next_pattern="volgende",
    this_pattern=r"deze|komende|aanstaande|a\.s\.",
    today="vandaag | einde van de dag | het einde van de dag | eind van de dag | einde dag",
    part_of_today="vanavond | vanmiddag | vanochtend | vanmorgen",
    tomorrow="morgen",
    day_after_tomorrow="overmorgen",
    within="binnen | in",
    # "Over 2 weeks" and "over 2 uker" are longer than that.
    within_pattern=r"over(?=\s+(?:\S+\s+(?:dagen|weken)|een\s+(?:dag|week))$)",
    numbers="een één | twee | drie | vier",
    day_unit="dag | dagen",
    week_unit="week | weken",
    week_number_pattern="(?:in )?week",
    time_pattern=(
        r"(?:om |voor |rond )?\d{1,2}(?:[:.]\d{2})? uur|(?:om |voor )?\d{1,2}:\d{2}|om \d{1,2}|"
        r"(?:in de )?(?:ochtend|middag|avond)|(?:voor |na )?(?:de )?lunch|einde (?:van de )?dag|"
        r"a\.s|aanstaande"
    ),
    next_week_pattern=r"(?:(?:het )?einde? (?:van )?)?(?:de )?(?:volgende|komende) week",
    this_week_pattern=(
        r"(?:van )?deze week|(?:het )?einde? (?:van )?(?:de |deze )?week|(?:het |dit |komend )?weekend|"
        "de week"
    ),
    end_of_month_pattern=r"(?:het )?einde? (?:van )?(?:de |deze )?maand",
    end_of_pattern="(?:het )?einde?(?: van)?",
    before_christmas_pattern="(?:voor|vóór) (?:de )?kerst(?:mis)?",
)


@dataclass(frozen=True)
class NoneSentence:
    """The words of a whole sentence that says there are none, such as "In this meeting, no specific tasks or
    decisions were agreed". It has no others and has them in this order, since anything more can make it a
    task or a rule: "No release without a test", "No tasks were assigned, so Kari sends a list". When in
    doubt, a word is left out: a sentence that is shown is better than a task that is lost."""

    language: str
    version: int
    # What it can start with before "no", and before "not", which needs such a start. One or two of them, as
    # in "In this meeting, there were".
    start: str
    no: str
    not_any: str
    # "Nothing was agreed".
    nothing: str
    # "The meeting did not include any", "There were not any".
    have: str
    # Which ones, and those words that alone can be a rule: "No new tasks".
    which: str
    more: str
    # What there is none of. Only of several: "No decision yet" can be about the line above it.
    what: str
    # "tasks or decisions". Not "and": "No decisions and follow-ups planned".
    either: str
    # "were assigned". Without "are", as in "No decisions are made in the call".
    helping: str
    done: str
    # How, and to whom, which needs a verb, and where and when, which does not.
    how: str
    where: str
    # What without a helping word tells someone to do it: "Keine Aufgaben vergeben".
    done_if_helped: str = ""

    @cached_property
    def pattern(self) -> str:
        def one(*fields: str) -> str:
            words = [" ".join(w.split()) for f in fields for w in getattr(self, f).split("|") if w.strip()]
            # Each only once: with two ways to read a word, a long line of it would take forever.
            return f"(?:{'|'.join(re.escape(word) for word in dict.fromkeys(words))})"

        def needs(words: str, others: str) -> str:
            return rf"(?!(?!.*\b{others}\b).*\b{words}\b)"

        done = one("done", "done_if_helped")
        # No comma after a verb: "The meeting is agreed, no tasks yet" says something first.
        start = (
            f"{one('start')}(?:,? {one('start')})?"
            f"(?:(?:,? {one('helping', 'have', 'how', 'where')})*,?|"
            f"(?: {one('helping', 'have', 'how', 'where', 'done')})*) "
        )
        # "The meeting agreed on no new tasks" is a decision, and "In the meeting, no new tasks" a rule.
        start = needs(one("more"), one("helping", "have")) + start
        not_any = f"{one('not_any')}(?: {one('have', 'done', 'done_if_helped', 'how', 'where')})*"
        which = f"(?:{one('which', 'more')} )*"
        names = f"{one('what')}(?:(?:, {which}{one('what')})*,? {one('either')} {which}{one('what')})?"
        list_of = f"{names}(?:, {one('no')} {which}{names})*"
        around = f"(?: {one('helping', 'how', 'where')})*"
        with_done = f"{around} {done}{around}"
        tail = f"(?:{with_done}|(?: {one('helping', 'where')})*)"
        sentences = (
            # "There were no", "The meeting did not include any" and "Det ble ikke avtalt noen".
            f"{start}(?:{one('no')}|{not_any}) {which}{list_of}{tail}",
            f"{one('no')} {which}{list_of}{with_done}",
            f"{one('no')} (?:{one('which')} )*{list_of}{tail}",
            f"{start}{one('nothing')}{tail}",
            f"{one('nothing')}{with_done}",
        )
        helped = needs(one("done_if_helped"), one("helping")) if self.done_if_helped else ""
        return f"{helped}(?:{'|'.join(sentences)})"


NONE_SENTENCES = (
    NoneSentence(
        language="en",
        version=4,
        start="""there | there is | there are | the meeting | this meeting | the call | the discussion |
            the transcript | the conversation | in the meeting | in this meeting | during the meeting |
            during this meeting""",
        no="no",
        not_any="not",
        nothing="none | nothing",
        have="""any | have | include | included | includes | contain | contained | contains | mention |
            identify""",
        which="specific | concrete | clear | explicit | formal | firm | definite | particular | open",
        more="new | further | additional | other",
        what="""action items | action points | actions | tasks | to-dos | todos | follow-ups | follow ups |
            next steps | decisions""",
        either="or | and/or",
        helping="was | were | has | have | had | has been | have been | had been | did | does",
        done="""agreed | agreed on | agreed upon | assigned | mentioned | identified | recorded | made |
            taken | reached | decided | discussed | stated | given | set | noted | listed | defined |
            specified | found | raised | captured | documented | planned | outlined | determined |
            provided""",
        how="explicitly | clearly | specifically | formally | directly | to anyone",
        where="""in the meeting | in this meeting | during the meeting | during this meeting |
            at the meeting | from the meeting | from this meeting | for this meeting | in this session |
            during this session | in the transcript | in this transcript | in the provided transcript |
            from the transcript | in the discussion | during the discussion | in the call |
            during the call | in the conversation | during the conversation | yet | so far""",
    ),
    NoneSentence(
        language="no",
        version=4,
        start="""det | møtet | samtalen | samtala | transkripsjonen | diskusjonen | i møtet | på møtet |
            under møtet | i dette møtet | i samtalen | i samtala | under samtalen""",
        no="ingen",
        not_any="ikke | ikkje",
        nothing="ingenting | intet",
        have="""noen | nokon | nokre | inneholder | inneholdt | inneheld | nevner | finnes | finst |
            fantes | foreligger""",
        which="konkrete | spesifikke | klare | tydelige | tydelege | eksplisitte | formelle | bestemte",
        more="nye | flere | fleire | andre | ytterligere",
        what="""tiltak | oppgaver | oppgåver | aksjonspunkter | aksjonspunkt | handlingspunkter |
            handlingspunkt | oppfølgingspunkter | oppfølgingspunkt | gjøremål | gjeremål | aksjoner |
            beslutninger | avgjørelser | avgjerder | avgjersler | vedtak | neste skritt | neste steg |
            noe | noko""",
        either="eller",
        helping="det | ble | blei | vart | var | er | har | hadde | blitt | vorte | vorten",
        done="""avtalt | avtalte | nevnt | nevnte | nemnt | nemnde | tildelt | tildelte | fordelt |
            fordelte | tatt | teke | tekne | fattet | fatta | gjort | truffet | besluttet | bestemt |
            vedtatt | vedtatte | identifisert | identifiserte | registrert | registrerte | notert |
            noterte | definert | definerte | diskutert | diskuterte | angitt | oppgitt | omtalt |
            planlagt | dokumentert | fastsatt | satt""",
        how="""eksplisitt | uttrykkelig | tydelig | tydeleg | konkret | spesifikt | formelt | direkte |
            til noen""",
        where="""i møtet | på møtet | under møtet | i dette møtet | fra møtet | frå møtet | i samtalen |
            i samtala | under samtalen | i transkripsjonen | i diskusjonen | ennå | enno | enda | så langt""",
    ),
    NoneSentence(
        language="sv",
        version=4,
        start="""det | mötet | samtalet | transkriptionen | diskussionen | under mötet | i mötet |
            på mötet | vid mötet | under samtalet | i samtalet""",
        no="inga",
        not_any="inte",
        nothing="ingenting | inget",
        have="några | något | fanns | finns | innehöll | innehåller",
        which="konkreta | specifika | tydliga | uttryckliga | formella | bestämda",
        more="nya | fler | andra | ytterligare",
        what="""åtgärder | åtgärdspunkter | uppgifter | handlingspunkter | aktionspunkter | nästa steg |
            beslut | något""",
        either="eller",
        helping="det | har | hade | blev | blivit | är | var",
        done="""beslutades | beslutats | beslutade | bestämdes | bestämts | avtalades | avtalats |
            avtalade | överenskoms | tilldelades | tilldelats | tilldelade | nämndes | nämnts | nämnda |
            fattades | fattats | fattade | togs | tagits | tagna | identifierades | identifierats |
            identifierade | noterades | noterats | noterade | diskuterades | diskuterats | planerades |
            planerats | dokumenterades | angavs | angetts""",
        how="uttryckligen | tydligt | specifikt | formellt | direkt",
        where="""under mötet | i mötet | på mötet | vid mötet | från mötet | under samtalet | i samtalet |
            i transkriptionen | i diskussionen | ännu | än | hittills""",
    ),
    NoneSentence(
        language="da",
        version=4,
        start="""der | mødet | samtalen | transskriptionen | diskussionen | på mødet | i mødet |
            under mødet | på dette møde | i samtalen | under samtalen""",
        no="ingen",
        not_any="ikke",
        nothing="intet | ingenting",
        have="nogen | nogle | findes | fandtes | indeholdt | indeholder",
        which="konkrete | specifikke | klare | tydelige | eksplicitte | formelle | bestemte",
        more="nye | flere | andre | yderligere",
        what="""handlingspunkter | handlinger | opgaver | aktionspunkter | tiltag | næste skridt |
            beslutninger | noget""",
        either="eller",
        helping="der | blev | var | er | har | havde | blevet | været",
        done="""aftalt | nævnt | tildelt | uddelt | fordelt | truffet | taget | besluttet | bestemt |
            identificeret | registreret | noteret | defineret | diskuteret | planlagt | dokumenteret |
            angivet""",
        how="eksplicit | udtrykkeligt | tydeligt | konkret | specifikt | formelt | direkte | til nogen",
        where="""på mødet | i mødet | under mødet | på dette møde | fra mødet | i samtalen |
            under samtalen | i transskriptionen | i diskussionen | endnu""",
    ),
    NoneSentence(
        language="de",
        version=4,
        start="""es | das meeting | das gespräch | die besprechung | die sitzung | das transkript |
            im meeting | in diesem meeting | während des meetings | in der besprechung |
            in dieser besprechung | während der besprechung | in der sitzung | im gespräch |
            im transkript | bisher | bislang""",
        no="keine",
        not_any="nicht",
        nothing="nichts",
        have="gab | gibt | enthält | enthielt",
        which="""konkrete | konkreten | spezifische | spezifischen | klare | klaren | eindeutige |
            eindeutigen | explizite | expliziten | formelle | formellen | bestimmte | bestimmten | offene |
            offenen""",
        more="neue | neuen | weitere | weiteren | andere | anderen",
        what="""aufgaben | maßnahmen | massnahmen | aktionspunkte | handlungspunkte | aktionen | to-dos |
            nächste schritte | nächsten schritte | entscheidungen | beschlüsse""",
        either="oder",
        helping="es | wurde | wurden | worden | sind | hat | hatte",
        done="""vereinbart | festgelegt | getroffen | gefasst | zugewiesen | verteilt | zugeteilt |
            genannt | erwähnt | identifiziert | besprochen | definiert | beschlossen | entschieden |
            festgehalten | notiert | abgeleitet | geplant | dokumentiert | erfasst""",
        done_if_helped="vergeben",
        how="explizit | ausdrücklich | konkret | klar | eindeutig | formell | direkt",
        where="""im meeting | in diesem meeting | während des meetings | aus dem meeting |
            in der besprechung | in dieser besprechung | während der besprechung | aus der besprechung |
            in der sitzung | während der sitzung | im gespräch | während des gesprächs | im transkript |
            bisher | bislang | noch""",
    ),
    NoneSentence(
        language="fr",
        version=5,
        start="""il | on | la réunion | cette réunion | l'appel | l’appel | la discussion | l'échange |
            l’échange | la transcription | pendant la réunion | durant la réunion | lors de la réunion |
            au cours de la réunion | dans cette réunion | lors de cette réunion | pendant cette réunion |
            dans la transcription | à ce stade""",
        no="aucun | aucune",
        not_any="pas",
        nothing="rien",
        have="""été | eu | contient | contenait | mentionne | comporte | donné lieu à""",
        # Most of what they are like comes after them, and is in "how".
        which="véritable | véritables | réelle | réelles",
        more="nouvelle | nouveau | nouvelles | nouveaux | autre | autres",
        # The French word for "no" takes a single one, so "Aucune décision" is not about the line above it.
        what="""action | actions | tâche | tâches | décision | décisions | point d'action | point d’action |
            suivi | prochaine étape | d'action | d’action | d'actions | d’actions | de tâche | de tâches |
            de décision | de décisions | de points d'action | de points d’action | de prochaines étapes""",
        either="ou | ni",
        helping="""n'a | n’a | n'ont | n’ont | a | ont | n'est | n’est | n'y a | n’y a | n'y avait |
            n’y avait | été | eu""",
        done="""convenu | convenue | convenus | convenues | défini | définie | définis | définies |
            mentionné | mentionnée | mentionnés | mentionnées | identifié | identifiée | identifiés |
            identifiées | attribué | attribuée | attribués | attribuées | assigné | assignée | assignés |
            assignées | pris | prise | prises | décidé | décidée | décidés | décidées | relevé |
            relevée | relevées | notée | notées | enregistrée | enregistrées | évoquée | évoquées |
            discutée | discutées | formulée | formulées | fixée | fixées | planifiée | planifiées |
            documentée | documentées | précisée | précisées | actée | actées | arrêtée | arrêtées""",
        how="""explicitement | clairement | formellement | spécifiquement | directement | spécifique |
            spécifiques | concrète | concrètes | précise | précises | claire | claires | explicite |
            explicites | formelle | formelles | particulière | particulières | à quelqu'un | à quelqu’un""",
        where="""pendant la réunion | durant la réunion | lors de la réunion | au cours de la réunion |
            dans la réunion | dans cette réunion | lors de cette réunion | pendant cette réunion |
            au cours de cette réunion | dans la transcription | pendant l'appel | pendant l’appel |
            lors de l'appel | lors de l’appel | dans la discussion | lors de la discussion""",
    ),
    NoneSentence(
        language="nl",
        version=5,
        start="""er | de vergadering | deze vergadering | het gesprek | het overleg | de bespreking |
            het transcript | de transcriptie | tijdens de vergadering | in de vergadering |
            in deze vergadering | tijdens deze vergadering | tijdens het gesprek | in het gesprek |
            tijdens het overleg | in het overleg | tijdens de bespreking""",
        no="geen",
        not_any="niet",
        nothing="niets | niks",
        have="bevat | bevatte | vermeldt | noemt",
        which="""concrete | specifieke | duidelijke | expliciete | formele | bepaalde | open |
            openstaande""",
        more="nieuwe | verdere | andere | aanvullende | extra",
        what="""actiepunten | acties | taken | actie-items | vervolgstappen | vervolgacties |
            volgende stappen | besluiten | beslissingen | afspraken""",
        either="of",
        helping="er | is | zijn | was | waren | werd | werden | heeft | hebben",
        done="""afgesproken | genoemd | vermeld | toegewezen | verdeeld | genomen | gemaakt | besloten |
            vastgesteld | vastgelegd | geïdentificeerd | besproken | gedefinieerd | genoteerd |
            geregistreerd | bepaald | benoemd | geformuleerd | gepland | gedocumenteerd""",
        how="expliciet | uitdrukkelijk | duidelijk | concreet | specifiek | formeel | direct | aan iemand",
        where="""tijdens de vergadering | in de vergadering | in deze vergadering |
            tijdens deze vergadering | tijdens het gesprek | in het gesprek | tijdens het overleg |
            in het overleg | tijdens de bespreking | in het transcript | in de transcriptie |
            uit de vergadering | nog | tot nu toe""",
    ),
)

LANGUAGES = (
    *(ENGLISH, NORWEGIAN, SWEDISH, DANISH, GERMAN, NYNORSK, LATER_WORDS, MORE_WORDS, FRENCH, DUTCH),
    HALF_TRANSLATED,
)
CODES = frozenset({"en", "no", "sv", "da", "de", "fr", "nl"})
VERSION = max(words.version for words in (*LANGUAGES, *NONE_SENTENCES))


def not_stated(code: str | None) -> str:
    """What stands for a missing owner or deadline in a language, or in English without words for it."""
    words = {"no": NORWEGIAN, "sv": SWEDISH, "da": DANISH, "de": GERMAN, "fr": FRENCH, "nl": DUTCH}
    return words.get(code or "", ENGLISH).not_stated.split("|")[0].strip()


def every(field: str, version: int = VERSION) -> tuple[str, ...]:
    """The words of all languages up to a version, each once, longest first so that a pattern of them takes
    the whole."""
    known = {w for words in LANGUAGES if words.version <= version for w in words.listed(field)}
    return tuple(sorted(known, key=lambda w: (-len(w), w)))


def pattern(field: str, version: int = VERSION) -> str:
    """The patterns of all languages up to a version, as one."""
    return "|".join(p for words in LANGUAGES if words.version <= version and (p := getattr(words, field)))


def section_names_json() -> str:
    """The names that the action items and the decisions are read under, for the interface."""
    names = {
        "action_items": sorted(every("action")),
        "to_do_pattern": pattern("to_do_pattern"),
        "decisions": sorted(every("decision")),
    }
    return json.dumps(names, indent=2, ensure_ascii=False) + "\n"


def numbered(field: str) -> dict[str, int]:
    """Months, weekdays and numbers, where the place in the list is what the word means, counted from 0."""
    return {
        word: number
        for words in LANGUAGES
        for number, names in enumerate(words.listed(field))
        for word in names.split()
    }
