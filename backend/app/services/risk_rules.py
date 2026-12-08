# risk_rules.py [Python]
# What: The rule-based risk baseline (DATA.md Part 5, item 7): plain, readable checks of each
#       clause against what a licensor's firm needs, plus checks for clauses that are missing.
# Why: A risk signal every attorney can audit line by line, available now while the learned
#      risk model waits on O-005. It is also the bar XGBoost must beat to earn a place. → D-021
# How it fits: Called by clause_pipeline.py per typed clause and once per contract. Every finding
#      quotes its evidence as an exact slice of the source text, verified by construction.

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    clause_type: str
    severity: str             # "high" | "medium" | "low"
    pattern: str              # regex that must match the clause (the evidence)
    finding: str              # what the attorney is told, licensor's side
    playbook_ref: str         # the playbook entry this deviates toward
    unless: str | None = None  # regex that, if it also matches, cancels the finding
    unless_anywhere: bool = False  # search `unless` in the whole contract, not just this clause,
                                   # for protections usually written in a separate section


_FLAGS = re.IGNORECASE | re.DOTALL

RULES = [
    Rule("R01", "License Grant", "high",
         r"sublicens\w*(?:(?!consent|approv).){0,120}?(?:without|unrestricted|freely|multiple tiers)",
         "Sublicensing appears permitted without the licensor's consent.", "LG-U"),
    Rule("R02", "License Grant", "medium", r"\ball fields\b|\bany field\b|\bworldwide\b",
         "Grant is broad (all fields or worldwide). Confirm scope matches what the inventor intends to give.", "LG-U"),
    Rule("R03", "License Grant", "medium", r"(?<!non-)\bexclusive\b",
         "Exclusive grant. Exclusivity should be paired with minimum royalties or diligence duties.", "MC-P",
         unless=r"\bnon-exclusive\b"),
    Rule("R04", "Non-Transferable License", "high",
         r"(?:freely|may)\s+(?:transfer|sublicens)\w*(?:(?!consent).){0,80}?without\s+(?:notice|consent)",
         "The license may be transferred without the licensor's consent.", "NT-U"),
    Rule("R05", "Anti-Assignment", "high",
         r"may\s+assign(?:(?!consent).){0,120}?without\s+(?:notice|(?:the\s+)?(?:prior\s+)?(?:written\s+)?consent)",
         "A party may assign without consent. If that party is the licensee, the license can move to anyone.", "AA-U"),
    Rule("R06", "Revenue/Profit Sharing", "high", r"\bnet\s+profits?\b",
         "Royalty is calculated on profits, which the licensee controls, rather than on sales.", "RS-U"),
    Rule("R07", "Revenue/Profit Sharing", "high", r"\bsole\s+discretion\b",
         "Payment terms are left to one party's sole discretion.", "RS-U"),
    Rule("R08", "Revenue/Profit Sharing", "medium", r"offset(?:(?!not\s+(?:be\s+)?reduced\s+below|floor).){0,80}?in\s+full",
         "Royalties may be offset in full, with no floor.", "RS-F"),
    Rule("R09", "Irrevocable Or Perpetual License", "high", r"\birrevocabl\w*",
         "License is irrevocable. The licensor may be unable to recover rights even for non-payment.", "IR-U"),
    Rule("R10", "Irrevocable Or Perpetual License", "medium", r"\bperpetu\w*",
         "License is perpetual. Confirm it ends with the agreement or applies only after patents expire.", "IR-F"),
    Rule("R11", "Termination For Convenience", "high",
         r"terminat\w*(?:(?!accrued).){0,120}?(?:without\s+(?:prior\s+)?notice|no\s+obligation\s+to\s+pay)",
         "Termination is possible without notice or without paying what is owed.", "TC-U"),
    Rule("R12", "Termination For Convenience", "medium", r"\bterminat\w*",
         "Termination right does not state that accrued royalties survive.", "TC-P",
         unless=r"\baccrued\b|\bprior to (?:the )?(?:effective )?(?:date of )?termination\b|\bsurviv",
         unless_anywhere=True),
    Rule("R13", "Audit Rights", "medium", r"\baudit\w*|\binspect\w*",
         "Audit right does not shift audit costs to the licensee on an underpayment.", "AR-P",
         unless=r"(?:audit|inspect)\w*(?:.){0,300}?(?:cost|expense)|(?:cost|expense)\w*(?:.){0,300}?(?:audit|inspect)",
         unless_anywhere=True),
    Rule("R14", "Audit Rights", "high", r"final\s+and\s+binding|no\s+right\s+to\s+(?:inspect|audit)",
         "Royalty reports cannot be audited or challenged.", "AR-U"),
    Rule("R15", "Cap On Liability", "medium", r"\bliabilit\w*",
         "Liability limit does not exclude consequential or indirect damages.", "CL-P",
         unless=r"consequential|indirect|special|punitive", unless_anywhere=True),
    Rule("R16", "Cap On Liability", "high", r"liabilit\w*\s+(?:\w+\s+){0,6}unlimited|shall\s+be\s+unlimited",
         "Liability is stated as unlimited.", "CL-U"),
    Rule("R17", "Covenant Not To Sue", "high", r"covenants?\s+not\s+to\s+sue(?:(?!licensed).){0,160}?(?:future|any patent)",
         "Covenant not to sue reaches beyond the licensed patents.", "CN-U"),
    Rule("R18", "Ip Ownership Assignment", "high",
         r"improvement\w*(?:.){0,160}?(?:owned\s+exclusively\s+by|hereby\s+assigns?\s+to)\s+(?:the\s+)?(?:licensee|company)",
         "Improvements, possibly including the inventor's own, are assigned to the licensee.", "IP-U"),
    Rule("R19", "Insurance", "high", r"no\s+obligation\s+to\s+(?:maintain|obtain|carry)\s+insurance",
         "No insurance obligation.", "IN-U"),
    Rule("R20", "Expiration Date", "medium", r"\bin\s+perpetuity\b|may\s+not\s+be\s+terminated",
         "Term has no end, or cannot be ended by the licensor.", "ED-U"),
    Rule("R21", "Minimum Commitment", "high",
         r"no\s+(?:\w+\s+){0,2}minimum\s+(?:royalt|sales|purchase)\w*|no\s+(?:\w+\s+){0,3}diligence\s+obligation\w*",
         "No minimum royalty or diligence duty. An exclusive licensee could shelve the patent.", "MC-U"),
    Rule("R22", "Uncapped Liability", "high",
         r"(?:validity|infring\w*)(?:.){0,160}?unlimited|unlimited(?:.){0,160}?(?:validity|infring\w*)",
         "Uncapped exposure for patent validity or infringement claims.", "UL-U"),
    Rule("R23", "Governing Law", "medium",
         r"(?:licensee|company)'?s?\s+(?:jurisdiction|principal\s+place|home)",
         "Governing law or forum follows the licensee's location.", "GL-U"),
]

# Clause types at least one rule checks. A typed clause outside this set was not checked. → D-023
TYPES_WITH_RULES = {rule.clause_type for rule in RULES}

# Contract-level: clause types a licensor expects to see. Absence is flagged, worded as
# "not detected" because the classifier can miss a clause that is there.
EXPECTED = {
    "Audit Rights": ("high", "AR-P", "royalty reports cannot be verified"),
    "Insurance": ("medium", "IN-P", "product claims may reach the licensor uninsured"),
    "Cap On Liability": ("medium", "CL-P", "the licensor's exposure may be unlimited"),
    "Governing Law": ("low", "GL-P", "disputes may be heard under unfavourable law"),
    "Anti-Assignment": ("medium", "AA-P", "the license may be assignable to anyone"),
}


def collapse_whitespace(text: str) -> tuple[str, list[int]]:
    """
    Collapse every run of whitespace to one space, remembering where each kept character came from.

    PDF text is full of line breaks and padding ("perpetual and\n      irrevocable"), which would
    stretch a rule's "within N characters" window. Rules match the collapsed copy, and the position
    map turns a match back into exact offsets in the original, so evidence is still a true quote.

    Example: collapse_whitespace("a \n  b") -> ("a b", [0, 1, 5])
    """
    chars, positions = [], []
    for i, ch in enumerate(text):
        if ch.isspace():
            if chars and chars[-1] == " ":
                continue
            ch = " "
        chars.append(ch)
        positions.append(i)
    return "".join(chars), positions


def check_clause(text: str, char_start: int, clause_types: list[str], contract_text: str) -> list[dict]:
    """
    Run every rule for the clause's predicted types. Evidence offsets are absolute in the contract.

    Example:
        check_clause("The license granted herein is perpetual and irrevocable.", 1200,
                     ["Irrevocable Or Perpetual License"], contract_text)
        -> [{"rule_id": "R09", "severity": "high", "evidence": "irrevocable",
             "evidence_start": 1243, "evidence_end": 1254, ...},
            {"rule_id": "R10", "severity": "medium", "evidence": "perpetual", ...}]
    """
    collapsed, positions = collapse_whitespace(text)
    findings = []
    for rule in RULES:
        if rule.clause_type not in clause_types:
            continue
        match = re.search(rule.pattern, collapsed, _FLAGS)
        if not match:
            continue
        scope = contract_text if rule.unless_anywhere else text
        if rule.unless and re.search(rule.unless, collapse_whitespace(scope)[0], _FLAGS):
            continue
        start, end = positions[match.start()], positions[match.end() - 1] + 1
        findings.append({
            "rule_id": rule.id,
            "clause_type": rule.clause_type,
            "severity": rule.severity,
            "finding": rule.finding,
            "playbook_ref": rule.playbook_ref,
            "evidence": text[start:end],
            "evidence_start": char_start + start,
            "evidence_end": char_start + end,
        })
    return findings


def check_missing(found_types: set[str]) -> list[dict]:
    """Flag expected clause types the classifier did not find anywhere in the contract."""
    return [
        {
            "rule_id": "M-" + "".join(w[0] for w in clause_type.split()),
            "clause_type": clause_type,
            "severity": severity,
            "finding": f"No {clause_type.lower()} clause detected: {consequence}. Detection can miss clauses, so confirm by reading.",
            "playbook_ref": ref,
            "evidence": None,
            "evidence_start": None,
            "evidence_end": None,
        }
        for clause_type, (severity, ref, consequence) in EXPECTED.items()
        if clause_type not in found_types
    ]
