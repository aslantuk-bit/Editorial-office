
"""Structural evidence gate; it never proves semantic correctness."""
import re
from .quality import OMISSION, quality_issues, quote_pattern

def normalized(text):
    return re.sub(r"\s+"," ",str(text)).strip().casefold()

def check_evidence(material):
    findings=[]
    def issue(code,message,claim_id=None):
        findings.append({"code":code,"message":message,"claim_id":claim_id,"severity":"error"})
    if not material.get("body","").strip(): issue("body","Добавьте русский текст.")
    if not material.get("kk_body","").strip(): issue("translation_kk","Добавьте казахскую версию.")
    if not material.get("en_body","").strip(): issue("translation","Добавьте английскую адаптацию.")
    for code, message in quality_issues(material):
        issue(code, message)
    sources={s.get("id"):s for s in material.get("sources",[]) if isinstance(s,dict)}
    claims=material.get("claims",[])
    if not claims: issue("claims","Выделите утверждения и свяжите их с источниками.")
    elif not any(c.get('central') is True for c in claims):issue('central','Выделите центральный тезис и его первоисточник.')
    for claim in claims:
        cid=claim.get("id");valid=[]
        if not str(claim.get("text","")).strip(): issue("claim_text","Пустое утверждение.",cid)
        if claim.get("kind")=="opinion":
            if claim.get("verdict")!="human_confirmed": issue("opinion_pending","Подтвердите, что это ваше мнение.",cid)
            continue
        if claim.get("verdict") not in ("supported","human_confirmed"):
            issue("verdict","Утверждение ещё не подтверждено проверкой.",cid)
        for ref in claim.get("evidence",[]):
            source=sources.get(ref.get("source_id"))
            if not source or source.get("read_status") not in ("read","supplied") or not source.get("text","").strip():
                issue("unread","Источник отсутствует или его текст не прочитан.",cid);continue
            quote = ref.get("quote", "")
            if not isinstance(quote, str) or len(normalized(quote)) < 5 or OMISSION.search(quote) or not quote_pattern(quote).search(source["text"]):
                issue("quote","Выберите в источнике точную непрерывную цитату с целыми словами, без многоточий и сокращений.",cid);continue
            valid.append((ref,source))
        if not valid: issue("evidence","Нет проверяемого основания утверждения.",cid)
        if claim.get("central",True) and not any(s.get("authority")=="primary" for _,s in valid):
            issue("primary","Для центрального тезиса нужен первоисточник.",cid)
        if claim.get("kind")=="comparison":
            previous={normalized(s["text"]) for ref,s in valid if ref.get("role")=="previous"}
            current={normalized(s["text"]) for ref,s in valid if ref.get("role")=="current"}
            if not previous or not current or not any(a!=b for a in previous for b in current):
                issue("comparison","Для сравнения нужны обе редакции и их фрагменты.",cid)
    return {"status":"blocked" if findings else "ready_for_review","findings":findings,
            "method":"Проверка связей и фрагментов. Смысл и актуальность требуют авторской оценки."}

