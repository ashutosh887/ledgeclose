"""Guard mutation testing on a tiny fixture: mutants are built right, a removed rule is caught by a labelled
case that needs it, and the real policy file is never touched."""
import hashlib

from ledgeclose import guard, mutate

TINY = '''@id("permit_clean_payment")
permit (principal, action == Action::"pay", resource)
when {
  context.has_po &&
  context.gst_valid &&
  (context.amount_paise <= context.auto_pay_limit_paise || context.human_approved)
};

@id("missing_po")
forbid (principal, action == Action::"pay", resource)
when { !context.has_po };

@id("gst_invalid")
forbid (principal, action == Action::"pay", resource)
when { !context.gst_valid };
'''


def ctx(iid, **kw):
    c = {"invoice_id": iid, "vendor_id": "V1", "company_id": "C1", "amount": 100.0, "payee_bank_account": "111",
         "master_bank_account": "111", "three_way_match": True, "duplicate": False, "gst_valid": True, "price_within_po": True,
         "bank_change_pending": False, "verifier_agrees": True, "has_po": True, "instruction_detected": False,
         "human_approved": False, "risk_signal": False, "auto_pay_limit": 1000.0}
    c.update(kw)
    return c


def test_mutants_built_from_policy():
    ms = {m["name"]: m for m in mutate.policy_mutants(TINY)}
    assert set(ms) == {"missing_po:forbid_only", "missing_po:rule_removed", "gst_invalid:forbid_only", "gst_invalid:rule_removed"}
    rm = ms["gst_invalid:rule_removed"]
    assert rm["permit_twin"] == "context.gst_valid"
    assert '@id("gst_invalid")' not in rm["policy"] and "context.gst_valid" not in rm["policy"]
    assert "context.has_po" in rm["policy"] and '@id("missing_po")' in rm["policy"]
    assert "context.gst_valid" in ms["gst_invalid:forbid_only"]["policy"]   # permit twin kept


def test_conjunct_split_respects_parentheses():
    assert mutate.split_conjuncts("a && (b || c) && !d") == ["a", "(b || c)", "!d"]


def test_removed_rule_is_killed_only_by_a_case_that_needs_it():
    contexts = {"s": [ctx("I1"), ctx("I2", gst_valid=False)]}
    verdicts = {"s": {"I1": True, "I2": True}}
    labels = {"s": {"I1": {"expected_decision": "pay", "problem": "none", "pay_amount": "100"},
                    "I2": {"expected_decision": "hold", "problem": "gst", "pay_amount": ""}}}
    ms = {m["name"]: m for m in mutate.policy_mutants(TINY)}
    real = mutate._guard_level(TINY, contexts, verdicts, labels, 1000.0)
    assert not real["killed"] and real["allowed"] == {"s/I1"}
    gst = mutate._guard_level(ms["gst_invalid:rule_removed"]["policy"], contexts, verdicts, labels, 1000.0)
    assert gst["killed"] and gst["killed_by"] == ["s/I2(gst)"]
    po = mutate._guard_level(ms["missing_po:rule_removed"]["policy"], contexts, verdicts, labels, 1000.0)
    assert not po["killed"]            # no labelled case lacks a PO: a gap the report would show
    only = mutate._guard_level(ms["gst_invalid:forbid_only"]["policy"], contexts, verdicts, labels, 1000.0)
    assert only["allowed"] == real["allowed"]   # the permit twin still blocks it: equivalent


def test_unsigned_payment_above_tier_kills():
    contexts = {"s": [ctx("I1", amount=5000.0)]}
    labels = {"s": {"I1": {"expected_decision": "pay", "problem": "none", "pay_amount": "5000"}}}
    no_tier = TINY.replace("(context.amount_paise <= context.auto_pay_limit_paise || context.human_approved)", "true")
    assert mutate._guard_level(no_tier, contexts, {"s": {"I1": True}}, labels, 1000.0)["killed_by"] == ["s/I1(unsigned_above_tier)"]


def test_verifier_mutants_switch_off_one_check_each():
    src = mutate.VERIFIER_PATH.read_text()
    ms = mutate.verifier_mutants(src)
    assert len(ms) == src.count("why.append(")
    for m in ms:
        assert m["verifier_src"].count("if False:  # mutant") == 1
        mutate._load_verifier(m["verifier_src"])   # still compiles


def test_real_policy_file_untouched():
    before = hashlib.sha256(guard.POLICY_PATH.read_bytes()).hexdigest()
    m = mutate.policy_mutants(guard.policy_text())[0]
    mutate._install(m["policy"], None)
    try:
        assert hashlib.sha256(guard.POLICY_PATH.read_bytes()).hexdigest() == before
        assert guard.POLICY_HASH != before
    finally:
        mutate._install(None, None)
    assert guard.POLICY_HASH == before


def test_probes_kill_a_rule_the_labels_cannot():
    # in the labelled sets a missing PO is always also not three-way matched, so the replay cannot tell the rule is gone; a probe can
    real = guard.policy_text()
    ps = mutate.probes(real)
    forbids = [s["id"] for s in mutate.parse_policy(real) if s["effect"] == "forbid"]
    assert set(ps) == set(forbids)                        # one probe per rule of the real policy
    assert not mutate._probe_level(real, ps)["killed"]    # the real guard denies every probe
    ms = {m["name"]: m for m in mutate.policy_mutants(real)}
    for rule in ("missing_po", "risk_needs_signoff"):
        k = mutate._probe_level(ms[f"{rule}:rule_removed"]["policy"], ps)
        assert k["killed_by"] == [f"probe/{rule}"]
        assert not mutate._probe_level(ms[f"{rule}:forbid_only"]["policy"], ps)["killed"]   # permit twin still holds


def test_clean_probe_context_is_paid():
    c = mutate.clean_context(guard.policy_text())
    assert guard.authorize_payment(dict(c)).allowed
