from datetime import datetime, timezone

from conftest import pure

model = pure("model")
rules = pure("announce_rules")

CALL = "11111111-1111-4111-8111-111111111111"
HALL = "22222222-2222-4222-8222-222222222222"
GATE = "33333333-3333-4333-8333-333333333333"
LINE = "44444444-4444-4444-8444-444444444444"
NOW = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)


def data(kind="phone_ringing", leg="leg-1", phone=HALL, number="+919812345678", name="Front Gate", **extra):
    values = {"seq": 7, "kind": kind, "call_id": CALL, "offer_id": leg, "site_id": "s", "revision": 1,
              "occurred_at": NOW.isoformat().replace("+00:00", "Z"), "from": None,
              "to": {"id": phone, "extension": "1040" if phone == HALL else "1041", "name": "Hall" if phone == HALL else "Kitchen"},
              "caller": {"kind": "line", "line_id": LINE, "number": number, "name": name}}
    values.update(extra)
    return values


def ring(**kw):
    return model.parse_ring_event(data(**kw))


LINES = {LINE: {"name": "Airtel", "number": "+911140000000", "kind": "trunk"}}


def test_ring_events_name_the_phone_and_the_caller():
    event = ring()
    assert (event.kind, event.leg_id, event.phone.name, event.caller_kind, event.number, event.name, event.line_id) == (
        "ringing", "leg-1", "Hall", "line", "+919812345678", "Front Gate", LINE)
    assert ring(kind="phone_missed").kind == "missed"
    assert model.parse_ring_event(data(kind="ringing")) is None, "ledger call events are not ring events"
    assert model.parse_ring_event(data(to=None)) is None
    assert model.parse_live_event(data()) is None, "older handling must ignore ring events"


def test_message_words_prefer_your_own_contact_name_then_caller_id_then_the_number():
    contacts = rules.parse_contacts("98123 45678 = Grandma\n  nonsense\n=x")
    words = rules.words(ring(), LINES, contacts, ["Hall", "Kitchen"])
    assert words["caller"] == "Grandma"
    assert words["caller_name"] == "Front Gate" and words["caller_number"] == "+919812345678"
    assert words["caller_number_spoken"] == "+ 9 1 9 8 1 2 3 4 5 6 7 8"
    assert (words["phone"], words["phones"], words["line"], words["line_number"], words["caller_type"]) == (
        "Hall", "Hall and Kitchen", "Airtel", "+911140000000", "line")
    assert rules.words(ring(), LINES, {}, ["Hall"])["caller"] == "Front Gate"
    assert rules.words(ring(name=""), LINES, {}, ["Hall"])["caller"] == "+ 9 1 9 8 1 2 3 4 5 6 7 8"
    assert rules.words(ring(name="", number=""), {}, {}, ["Hall"])["caller"] == "Someone"
    by_phone = ring(caller={"kind": "phone"}, **{"from": {"id": GATE, "extension": "1050", "name": "Gate"}})
    assert rules.words(by_phone, {}, {}, ["Hall"])["caller"] == "Gate"


def test_a_rule_matches_event_phone_and_caller():
    rule = rules.Rule.from_data("r", {"events": ["ringing"], "speakers": ["media_player.hall"]})
    assert rule.matches("ringing", ring(), {HALL})
    assert not rule.matches("answered", ring(), {HALL})
    only_kitchen = rules.Rule.from_data("r", {"events": ["ringing"], "phones": [GATE]})
    assert not only_kitchen.matches("ringing", ring(), {HALL}) and only_kitchen.matches("ringing", ring(), {HALL, GATE})
    for selection, expected in (([], True), (["outside"], True), ([f"line:{LINE}"], True), (["phones"], False), (["line:other"], False), ([f"phone:{GATE}"], False)):
        assert rules.Rule.from_data("r", {"events": ["ringing"], "callers": selection}).matches("ringing", ring(), {HALL}) is expected, selection
    by_phone = ring(caller={"kind": "phone"}, **{"from": {"id": GATE, "extension": "1050", "name": "Gate"}})
    for selection, expected in (([f"phone:{GATE}"], True), (["phones"], True), (["outside"], False), (["app"], False)):
        assert rules.Rule.from_data("r", {"events": ["ringing"], "callers": selection}).matches("ringing", by_phone, {HALL}) is expected, selection
    assert not rules.Rule.from_data("r", {"events": ["ringing"], "enabled": False}).matches("ringing", ring(), {HALL})


def test_quiet_hours_may_cross_midnight():
    night = rules.Rule.from_data("r", {"events": ["ringing"], "quiet_start": "22:00:00", "quiet_end": "07:00:00"})
    assert night.quiet_at(datetime(2026, 1, 1, 23, 0).time()) and night.quiet_at(datetime(2026, 1, 1, 6, 59).time())
    assert not night.quiet_at(datetime(2026, 1, 1, 7, 0).time()) and not night.quiet_at(datetime(2026, 1, 1, 12, 0).time())
    day = rules.Rule.from_data("r", {"events": ["ringing"], "quiet_start": "09:00:00", "quiet_end": "10:00:00"})
    assert day.quiet_at(datetime(2026, 1, 1, 9, 30).time()) and not day.quiet_at(datetime(2026, 1, 1, 11, 0).time())
    assert not rules.Rule.from_data("r", {"events": ["ringing"]}).quiet_at(datetime(2026, 1, 1, 3, 0).time())


def test_settings_that_are_out_of_range_are_clamped():
    rule = rules.Rule.from_data("r", {"events": ["ringing"], "volume": 250, "repeat_every": 1, "repeat_times": 99})
    assert (rule.volume, rule.repeat_every, rule.repeat_times) == (100, 3, 10)
    plain = rules.Rule.from_data("r", {})
    assert (plain.volume, plain.repeat_every, plain.repeat_times, plain.message) == (None, 0, 1, rules.DEFAULT_MESSAGE)


def test_a_group_ring_answered_by_one_phone_is_not_reported_missed():
    calls = rules.CallBook()
    assert [n.event for n in calls.add(ring(leg="a"))] == ["ringing"]
    assert [n.event for n in calls.add(ring(leg="b", phone=GATE))] == ["ringing"]
    assert calls.ringing(CALL) and calls.phones(CALL) == ["Hall", "Kitchen"]
    assert [n.event for n in calls.add(ring(kind="phone_answered", leg="b", phone=GATE))] == ["answered"]
    assert not calls.ringing(CALL) or calls.add(ring(kind="phone_missed", leg="a")) == []
    calls.add(ring(kind="phone_missed", leg="a"))
    assert not calls.idle(CALL), "the answered phone is still talking"
    calls.add(ring(kind="phone_ended", leg="b", phone=GATE))
    assert calls.idle(CALL)
    assert calls.finish(CALL).event == "ended"
    assert calls.finish(CALL) is None


def test_a_call_nobody_takes_is_missed_once_and_only_after_every_stage():
    calls = rules.CallBook()
    calls.add(ring(leg="a"))
    calls.add(ring(kind="phone_missed", leg="a"))
    assert calls.idle(CALL)
    calls.add(ring(leg="b", phone=GATE))  # the next stage of a hunt group
    assert not calls.idle(CALL) and calls.finish(CALL) is None
    calls.add(ring(kind="phone_missed", leg="b", phone=GATE))
    notice = calls.finish(CALL)
    assert notice.event == "missed" and notice.ring.number == "+919812345678" and calls.phones(CALL) == []


def test_answered_by_itself_is_its_own_moment():
    calls = rules.CallBook()
    calls.add(ring(auto_answer=True))
    assert [n.event for n in calls.add(ring(kind="phone_answered", auto_answer=True))] == ["answered", "auto_answered"]


def test_a_repeated_event_is_reported_once():
    calls = rules.CallBook()
    calls.add(ring())
    assert calls.add(ring()) == []
    calls.add(ring(kind="phone_answered"))
    assert calls.add(ring(kind="phone_answered")) == []
