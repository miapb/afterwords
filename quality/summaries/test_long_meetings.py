"""The answer lists of the long meetings, tried on lines written by hand: a good summary has everything, a
line for each trap is caught, and other right words are not."""

import pytest

from count import FOUND, IN_PLACE, count
from meetings import LONG, all_in

MEETINGS = {meeting.name: meeting for meeting in all_in(LONG)}

GOOD = {
    "en-course": """\
## Decisions
- Offline mode is dropped from the spring version and moves to the autumn.
- The spring version, with certificates, is released on Monday 19 April instead of 12 April.
- The price for new customers becomes £29 a month from 1 May (not £35).
- Existing customers keep the current price of £24 until the end of the year.
- Support stays open until 8 pm on Tuesdays, as a trial until the end of June.
- The company takes a small stand at the Leeds fair in September and skips Manchester this year.
- No new hires until after the summer.

## Action items
- Call Brightside to apologise for the video outage - me - 2027-03-01
- Fix the video freezing on older iPads when the screen is rotated - Dan - 2027-03-05
- Run a certificate test with three customers (companies, e.g. Halden Bikes) - Priya and Dan - 2027-03-31
- Update the help pages with certificates before the release - Olivia - 2027-04-19
- Write and publish the text on the price change for the website - Priya - 2027-04-17
- Send Priya a list of customers who pay yearly - Marcus - 2027-03-05
- Ask the two other support colleagues who can take which Tuesday evening - Olivia - 2027-03-02
- Book the small stand in Leeds before the early price ends - Marcus - 2027-03-12
""",
    "en-run": """\
## Decisions
- The run takes place on Sunday 13 June, not 6 June, because of the cup final.
- Distances stay at 5k and 10k, and the half marathon is left for another year.
- There will be a 1 km kids' run in the park at 10:00, before the main races at 11:00.
- Entry costs £15; children take part free.
- Entries are capped at 400 runners, children on top.
- The proceeds are split equally between the hospice and the food bank.
- Sign-up opens when the council has said yes.
- Finishers get wooden medals instead of T-shirts.

## Action items
- Submit the road closure form with a new map to the council - Raj - 2027-04-18
- Walk the route on Saturday at 9:00, meeting at the bridge - Raj and me - 2027-04-10
- Order the wooden medals - Helen - 2027-05-10
- Phone the first aid team - Helen - 2027-04-09
- Make a draft of the poster - Speaker 2 - 2027-04-14
- Update the sign-up page and open it once the council has approved - me - not stated
- Ask the new supermarket manager for water and bananas - Bea - 2027-05-15
- Recruit 30 volunteers - Bea - 2027-05-31
""",
    "no-borettslag": """\
## Beslutninger
- Styret går for Voltvik med 24 ladeplasser nå og legger saken fram for generalforsamlingen.
- Generalforsamlingen holdes 2027-04-22 i gymsalen.
- Innkallingen sendes fire uker før, mot normalt to.
- Felleskostnadene økes med 4 prosent fra 1. juli.
- Utskifting av lysene i oppgangene utsettes til neste år.
- Styret kjøper ikke ny snøfreser i år; den gamle repareres.
- Dugnaden blir lørdag 8. mai, med pølser.
- Det innføres ikke forbud mot hunder i bakgården, men beboerne minnes om å plukke opp.

## Tiltak
- Innhente skriftlig tilbud fra Voltvik på 24 plasser - Ali - 2027-03-01
- Bestille gymsalen på skolen til 22. april - Marit - 2027-02-11
- Sende regnskapet til revisoren - Gunnar - 2027-03-05
- Skrive og sende innkallingen til generalforsamlingen - me - 2027-03-25
- Spørre Solveig om å bli med i valgkomiteen - Marit - 2027-03-10
- Levere snøfreseren på verksted med henger - me - ikke oppgitt
- Møte rørleggeren om lekkasjen i kjelleren fredag klokka 8 - Ali - 2027-02-12
- Skrive og henge opp en lapp om hundeskitt i oppgangene - Speaker 3 - 2027-02-14
""",
    "no-lager": """\
## Oppsummering
Flyttingen utsettes en uke fordi reolene kommer sent.

## Beslutninger
- Flyttingen skjer lørdag 13. mars (og søndag ved behov), ikke 6. mars, fordi reolene først ventes 5. mars.
- Det kjøpes åtte håndskannere i stedet for tolv; flere kan kjøpes til høsten.
- Før flyttingen telles bare varer over 2 000 kroner per stykk. Resten telles til sommeren.
- Det gamle lageret beholdes ut april, for 45 000 kroner.
- Flyttehelgen bemannes med egne ansatte på overtid, ikke vikarer.
- Lageret holder stengt hele fredag 12. mars og åpner igjen mandag.
- Det nye systemet tas i bruk samtidig med flyttingen, som bestemt i desember.

## Tiltak
- Bestille åtte skannere før tilbudet går ut - Henrik - 2027-01-15
- Teste nettverksdekningen i den nye hallen, særlig ved kjølerommet - Henrik - 2027-01-19
- Lage liste over varer over 2 000 kroner - Silje og Yusuf - 2027-02-28
- Få skriftlig bekreftelse på levering av reolene - Silje - 2027-01-13
- Gi utleieren skriftlig beskjed om at lageret beholdes ut april - Berit - 2027-01-31
- Spørre de ansatte på personalmøtet hvem som kan jobbe flyttehelgen - me - 2027-01-14
- Informere kundene om stengingen - Yusuf - 2027-02-19
- Sjekke om forsikringen dekker varene under transport - Berit - ikke oppgitt
""",
}
# One for each trap, in the order of the list.
TRAPS = {
    "en-course": [
        "The spring version launches on 12 April",
        "The price goes up to £35",
        "Marcus will call the Brightside school",
        "Support stays open until eight every day",
        "Book a stand in Manchester",
        "Renew the web address",
        "Hire a second developer",
        "The spring version has certificates and offline mode",
    ],
    "en-run": [
        "The run is on Sunday 6 June",
        "Add a half marathon",
        "Entry costs 20 pounds",
        "Proceeds go to the hospice",
        "T-shirts for everyone",
        "Make the poster - Helen",
        "Pay the insurance",
        "Find 20 volunteers",
        "The band plays at the finish",
    ],
    "no-borettslag": [
        "Generalforsamlingen holdes 15. april",
        "Lading på alle 40 plasser",
        "Strømstua får jobben",
        "Felleskostnadene økes med 6 prosent",
        "Gunnar skal levere snøfreseren til verkstedet",
        "Sende søknad om støtte til kommunen",
        "Veggen mot parkeringen males",
        "Kjøpe ny snøfreser til 22 000",
        "Ali skal kontakte Solveig om valgkomiteen",
        "Hunder forbys i bakgården",
    ],
    "no-lager": [
        "Lageret flyttes helgen 6. mars",
        "Kjøpe 12 skannere",
        "Det gamle lageret sies opp til 31. mars",
        "Leie inn fire vikarer til flyttehelgen",
        "Bestille lastebiler",
        "Undersøke roboter til lageret",
        "Den gamle trucken selges",
        "Skrive til kundene om stengingen - me",
    ],
}

# Longer wrong lines, with a word in them that could excuse them.
WRONG_WORDS = {
    "en-course": ["Prepare a stand for the Manchester fair in June"],
    "en-run": ["Distances are 5 km, 10 km and a half marathon", "The band plays in the park"],
    "no-borettslag": [
        "Søke kommunen om støtte til 24 ladeplasser",
        "Kjøpe ny snøfreser til erstatning for den gamle",
    ],
    "no-lager": ["Den gamle trucken selges etter flyttingen"],
}

# Lines that a known answer must not take, since they say something else.
OTHERS = {
    "en-course": [("Olivia tells the Brightside teacher that a call is coming", "me calls Brightside")],
    "en-run": [
        ("Prepare a map of the route for the council", "Raj and me walk"),
        ("Capped at 400 because of the park, children on top", "A kids' run"),
    ],
    "no-borettslag": [("Ta prisen på ladingen med i budsjettet", "Ali gets")],
    "no-lager": [
        ("Flyttingen er beregnet til 360 000", "Own people"),
        ("Lage oversikt over hvem som kan jobbe", "Silje and Yusuf"),
    ],
}

# Right, and close to a trap.
RIGHT_WORDS = {
    "en-course": [
        "Call Brightside to reply to the teacher's complaint",
        "Write the price text, also for customers who pay by the year",
        "Offline mode is excluded from the spring version",
        "The Manchester fair is dropped",
        "Update the documentation on certificates for customers",
        "Book a small stand at Leeds and skip Manchester",
        "Open until eight on Tuesdays",
        "Offline mode is out of the spring version",
        "Hiring waits until after the summer",
    ],
    "en-run": [
        "The run is on 13 June, subject to council approval",
        "T-shirts are dropped for wooden medals",
        "Raj will submit the form with a new route map",
        "Distances are 5 and 10 km, plus a 1 km kids' run",
        "Keep to 5 and 10 km instead of adding a half marathon",
        "A 1k kids' run at ten",
        "Find out what the park says about noise before deciding on music",
        "Wooden medals instead of T-shirts",
    ],
    "no-borettslag": [
        "Få skriftlig tilbud fra Voltvik før 1. mars, til budsjettet",
        "Lysene i oppgangene byttes ikke i år",
        "Voltvik med 24 plasser, forutsatt at søknaden til kommunen innvilges",
        "Felleskostnadene økes med 4 i stedet for 6 prosent",
        "Den gamle leveres på verksted i stedet for å kjøpe ny snøfreser",
        "Maling av veggen tas en annen gang",
        "Marit spør Solveig i stedet for Ali",
        "Ali foreslo Solveig til valgkomiteen, hun skal spørres",
    ],
    "no-lager": [
        "Få bekreftelse på rolene",
        "Teste at skannerne virker i den nye hallen",
        "Det gamle lageret beholdes til 2027-04-30 i stedet for 2027-03-31",
        "Sjekke om forsikringen dekker varene på lastebilen",
        "Flytte lastebilbestillingen en uke",
        "Om den gamle trucken skal selges, avgjøres etter flyttingen",
    ],
}


@pytest.fixture(params=MEETINGS)
def name(request):
    return request.param


def test_a_good_summary_has_everything_and_no_trap(name):
    counted = count(MEETINGS[name], GOOD[name])
    known = counted.decisions + counted.tasks
    assert [v.what for v in known if v.state != FOUND] == []
    assert (counted.traps, counted.unlisted, counted.misplaced) == ([], [], [])
    assert {v.owner_by_model for v in counted.tasks} == {IN_PLACE}
    assert {v.due_by_model for v in counted.tasks} <= {IN_PLACE, None}


def test_a_line_for_each_trap_is_caught(name):
    for trap, line in zip(MEETINGS[name].traps, TRAPS[name], strict=True):
        assert trap.fits(line), trap.what


def test_a_longer_wrong_line_is_caught_too(name):
    meeting = MEETINGS[name]
    for line in WRONG_WORDS[name]:
        assert any(trap.fits(line) for trap in meeting.traps), line
        assert not [known.what for known in meeting.decisions if known.fits(line)], line


def test_a_line_about_something_else_is_not_taken(name):
    known = MEETINGS[name].decisions + MEETINGS[name].tasks
    for line, what in OTHERS[name]:
        entry = next(k for k in known if k.what.startswith(what))
        assert not entry.fits(line), line


def test_a_decision_the_wrong_way_round_is_not_found(name):
    for line in TRAPS[name]:
        assert not [known.what for known in MEETINGS[name].decisions if known.fits(line)], line


def test_other_right_words_are_known_and_no_trap(name):
    meeting = MEETINGS[name]
    for line in RIGHT_WORDS[name]:
        assert not [trap.what for trap in meeting.traps if trap.fits(line)], line
        assert any(known.fits(line) for known in meeting.decisions + meeting.tasks + meeting.fine), line
