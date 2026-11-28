"""Author decisions on model remarks and open review items."""
from .evidence import check_evidence

FIELDS = {"ru": "body", "kk": "kk_body", "en": "en_body"}
TYPES = ("fact", "opinion", "translation", "risk")
STRUCTURAL = {"body", "translation_kk", "translation", "claims", "central", "claim_text", "verdict", "unread", "quote",
              "evidence", "primary", "comparison", "opinion_pending", "paragraph_break", "language_script",
              "language_kk", "language_copy", "excerpt_scope"}
ERROR = "Это решение недоступно для пункта"


def _text(material, language):
    value = material.get(FIELDS[language])
    return value if isinstance(value, str) else ""


def _once(text, part):
    return bool(part) and text.count(part) == 1


def _clean_suggestion(material, row_type, language, phrase, raw):
    """Entries tied to the remark: one per language, `from` once in its text; translation keeps only its own language,
    a Russian remark needs a Russian entry inside the phrase. Anything else drops the whole suggestion."""
    entries = []
    for entry in raw if isinstance(raw, list) else []:
        if not (isinstance(entry, dict) and entry.get("language") in FIELDS
                and isinstance(entry.get("from"), str) and isinstance(entry.get("to"), str)):
            continue
        entries.append({"language": entry["language"], "from": entry["from"], "to": entry["to"][:600]})
    languages = [e["language"] for e in entries]
    if len(set(languages)) != len(languages):
        return []
    entries = [e for e in entries if _once(_text(material, e["language"]), e["from"])]
    if row_type == "translation":
        return [e for e in entries if e["language"] == language and language != "ru"]
    if language == "ru" and not any(e["language"] == "ru" and e["from"] in phrase for e in entries):
        return []
    return entries


def prepare_remarks(raw, material):
    remarks = []
    for row in raw if isinstance(raw, list) else []:
        if len(remarks) >= 12:
            break
        if (not isinstance(row, dict) or not isinstance(row.get("type"), str) or not isinstance(row.get("language"), str)
                or row["type"] not in TYPES or row["language"] not in FIELDS):
            continue
        if row["language"] != "ru" and row["type"] != "translation":
            continue  # The Russian text is the master: KK/EN only get translation remarks.
        phrase, problem = row.get("phrase"), row.get("problem")
        if not isinstance(phrase, str) or not phrase.strip() or not isinstance(problem, str):
            continue
        phrase = phrase[:300]
        suggestion = _clean_suggestion(material, row["type"], row["language"], phrase, row.get("suggestion"))
        remarks.append({"id": f"r{len(remarks) + 1}", "type": row["type"], "language": row["language"],
                        "phrase": phrase, "problem": problem[:300], "suggestion": suggestion,
                        "replaceable": _once(_text(material, row["language"]), phrase) and bool(suggestion),
                        "resolved": None})
    return remarks


def apply_decisions(remarks, decisions):
    for remark in remarks:
        for decision in decisions:
            if (isinstance(decision, dict) and isinstance(remark.get("type"), str) and isinstance(remark.get("language"), str)
                    and isinstance(decision.get("type"), str) and isinstance(decision.get("language"), str)
                    and all(decision.get(k) == remark.get(k) for k in ("type", "language", "phrase"))):
                remark["resolved"] = decision.get("action")
                break


def _remarks(material):
    report = material.get("report")
    remarks = report.get("remarks") if isinstance(report, dict) else None
    return remarks if isinstance(remarks, list) else []


def _replaceable(material, remark):
    suggestion = remark.get("suggestion") or []
    return (_once(_text(material, remark["language"]), remark["phrase"]) and bool(suggestion)
            and _clean_suggestion(material, remark["type"], remark["language"], remark["phrase"], suggestion) == suggestion)


def refresh_replaceable(material):
    for remark in _remarks(material):
        if remark.get("resolved") is None:
            remark["replaceable"] = _replaceable(material, remark)


def _legacy_audit(finding):
    # The separate strict project audit no longer exists; its markers are not decisions.
    code = str(finding.get("code") or "")
    return code == "strict_pending" or code.startswith("audit_")


def carried_findings(report):
    found = report.get("findings") if isinstance(report, dict) else None
    return [f for f in found or [] if isinstance(f, dict) and f.get("code") not in STRUCTURAL and not _legacy_audit(f)]


def material_status(material):
    findings = check_evidence(material)["findings"]
    blocked = findings or any(r.get("resolved") is None and r.get("type") != "risk" for r in _remarks(material))
    return ("blocked" if blocked else "ready_for_review"), findings


def _translations_changed(material):
    base = material.get("review_base")
    return isinstance(base, dict) and any(
        field in base and base[field] != material.get(field) for field in ("kk_body", "en_body"))


def _model_wrote_body(material):
    # A project or an empty library material: the model wrote the Russian text itself, there was nothing to compare.
    base = material.get("review_base")
    return isinstance(base, dict) and base.get("body") == "" and bool((material.get("body") or "").strip())


def _russian_changed(material):
    base = material.get("review_base")
    # Only a replacement in an existing author text; a model-written body (empty base) is not a «Заменить».
    return (isinstance(base, dict) and isinstance(base.get("body"), str) and base["body"].strip() != ""
            and base["body"] != material.get("body"))


def open_items(material):
    items, findings = [], check_evidence(material)["findings"]
    report = material.get("report")
    seen = {(f.get("code"), f.get("claim_id"), f.get("message")) for f in findings}
    for old in report.get("findings") or [] if isinstance(report, dict) else []:
        if not isinstance(old, dict) or _legacy_audit(old):
            continue
        key = (old.get("code"), old.get("claim_id"), old.get("message"))
        if key not in seen:
            seen.add(key)
            findings.append(old)
    represented, claim_ids = set(), {c.get("id") for c in material.get("claims") or [] if isinstance(c, dict)}
    for claim in material.get("claims") or []:
        cid = claim.get("id")
        mine = [f for f in findings if f.get("claim_id") == cid]
        if claim.get("kind") == "opinion":
            if claim.get("verdict") != "human_confirmed":
                items.append({"id": f"claim:{cid}", "kind": "opinion_claim", "text": claim.get("text", ""),
                              "detail": "", "actions": ["opinion"], "blocking": True})
        elif claim.get("verdict") not in ("supported", "human_confirmed") or mine:
            items.append({"id": f"claim:{cid}", "kind": "claim", "text": claim.get("text", ""),
                          "detail": mine[0]["message"] if mine else "",
                          "actions": ["research", "responsibility"], "blocking": True})
        represented.update(id(f) for f in mine)
    for remark in _remarks(material):
        if remark.get("resolved") is not None:
            continue
        kind, can = remark.get("type"), ["replace"] if remark.get("replaceable") else []
        actions = {"opinion": ["opinion"] + can, "fact": ["opinion", "keep", "research"] + can,
                   "translation": can, "risk": ["keep"] + can}.get(kind, [])
        items.append({"id": f"remark:{remark.get('id')}", "kind": f"remark_{kind}", "text": remark.get("phrase", ""),
                      "detail": remark.get("problem", ""), "actions": actions, "blocking": kind != "risk"})
    if _model_wrote_body(material):
        items.append({"id": "translations", "kind": "model_text", "text": "Текст на трёх языках написан моделью. Прочитайте вкладки и примите текст.",
                      "detail": "", "actions": ["accept"], "blocking": True})
    elif _translations_changed(material):
        items.append({"id": "translations", "kind": "translations", "text": "Казахский и английский перевод сделан моделью. Просмотрите вкладки и примите перевод.",
                      "detail": "", "actions": ["accept"], "blocking": True})  # «Одобрить» stays disabled until accepted (client rule).
    if _russian_changed(material):
        items.append({"id": "russian", "kind": "russian", "text": "Проверьте замену в русском тексте и примите её.",
                      "detail": "", "actions": ["accept"], "blocking": True})
    for finding in findings:
        if (finding.get("claim_id") is None or finding.get("claim_id") not in claim_ids) and id(finding) not in represented:
            items.append({"id": f"finding:{finding.get('code')}", "kind": "finding", "text": finding.get("message", ""),
                          "detail": "", "actions": [], "blocking": True})
    return items


def _claim(material, item):
    cid = item.split(":", 1)[1]
    for claim in material.get("claims") or []:
        if claim.get("id") == cid:
            return claim
    raise ValueError(ERROR)


def _remark(material, item):
    rid = item.split(":", 1)[1]
    for remark in _remarks(material):
        if remark.get("id") == rid and remark.get("resolved") is None:
            return remark
    raise ValueError(ERROR)


def apply_resolution(material, item, action):
    if item.startswith("claim:"):
        claim = _claim(material, item)
        if action == "opinion" and claim.get("kind") == "opinion":
            claim["verdict"] = "human_confirmed"
        elif action == "responsibility" and claim.get("kind") != "opinion":
            claim.update(kind="opinion", author_responsibility=True, verdict="human_confirmed")
        else:
            raise ValueError(ERROR)
        return []
    if item.startswith("remark:"):
        remark = _remark(material, item)
        if action in ("opinion", "keep"):
            if action not in {"opinion": ("opinion",), "fact": ("opinion", "keep"), "risk": ("keep",)}.get(remark["type"], ()):
                raise ValueError(ERROR)
            remark["resolved"] = action
            return [{"type": remark["type"], "language": remark["language"], "phrase": remark["phrase"], "action": action}]
        if action == "replace" and remark.get("replaceable") and _replaceable(material, remark):
            base = material.get("review_base")
            for entry in remark["suggestion"]:
                field = FIELDS[entry["language"]]
                if not isinstance(base, dict) or field not in base:
                    base = {**(base or {}), field: material.get(field, "")}
                    material["review_base"] = base
                material[field] = material[field].replace(entry["from"], entry["to"], 1)
            remark["resolved"] = "replaced"
            refresh_replaceable(material)
            return []
        raise ValueError(ERROR)
    if item == "translations" and action == "accept":
        base = material.get("review_base")
        if isinstance(base, dict):
            accepted = ("kk_body", "en_body", "body") if _model_wrote_body(material) else ("kk_body", "en_body")
            base = {k: v for k, v in base.items() if k not in accepted}
            material["review_base"] = base or None
        return []
    if item == "russian" and action == "accept":
        base = material.get("review_base")
        if isinstance(base, dict):
            base = {k: v for k, v in base.items() if k != "body"}
            material["review_base"] = base or None
        return []
    if item == "all_opinions" and action == "opinion":
        for claim in material.get("claims") or []:
            if claim.get("kind") == "opinion":
                claim["verdict"] = "human_confirmed"
        made = []
        for remark in _remarks(material):
            if remark.get("type") in ("opinion", "fact") and remark.get("resolved") is None:
                remark["resolved"] = "opinion"
                made.append({"type": remark["type"], "language": remark["language"], "phrase": remark["phrase"], "action": "opinion"})
        return made
    raise ValueError(ERROR)
