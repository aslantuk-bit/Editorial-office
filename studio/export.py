
"""Export the document and its review packet, not executable HTML."""
def export_markdown(m,history):
    lines=["# "+m["title"],"",f"Статус: {m['status']} | Версия: {m['revision']}",
           "Направление: "+m["category"],"","Авторский угол: "+m.get("angle",""),
           "","## Русский текст","",m["body"],"","## Қазақша","",m.get("kk_body",""),"","## English","",m.get("en_body",""),
           "","## Источники",""]
    for i,s in enumerate(m.get("sources",[]),1):
        lines.extend([f"{i}. [{s['id']}] {s.get('title','Источник')}",s.get("url",""),
                      f"Получение: {s.get('provenance','unknown')}; тип: {s.get('authority','unclassified')}",
                      f"Опубликовано: {s.get('published_at') or 'дата не установлена'}; прочитано: {s.get('fetched_at') or 'вручную'}",""])
    lines+=["## Проверка утверждений",""]
    for c in m.get("claims",[]):
        lines.extend(["### "+c["text"],"Оценка: "+c.get("verdict","unchecked")])
        for ref in c.get("evidence",[]):
            lines.extend(["Источник: "+ref["source_id"]+"; роль: "+ref["role"],"> "+ref["quote"].replace("\n","\n> "),""])
    if m.get("report"):
        report=m["report"]
        lines.extend(["## Замечания","",report.get("method",""),"",report.get("review_notes","")])
        lines.extend("- "+f["message"] for f in report.get("findings",[]))
    lines.extend(["","## Решение автора","",m.get("review_note",""),"","## Служебные заметки","",m.get("notes",""),
                  "","История: "+str(len(history))+" сохранённых версий.","Экспорт сам по себе не является публичной публикацией.",""])
    return "\n".join(lines)

