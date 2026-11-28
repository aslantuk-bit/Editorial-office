"""Explicit synthetic walkthrough; no real law or personal data."""
DEMO_KK="""Тапсырыс беруші қосымшаны алды. Оны әрі қарай сүйемелдеуге қажет мүмкіндіктер де берілді ме?

Осы оқу мысалындағы шартта тапсыру нәтижелері бөлек көрсетілген: бастапқы код, жобаны құрастыру жөніндегі құжаттама және әкімшілік қолжетімділік. Сондықтан қабылдау кезінде қосымшаның ашылатыны ғана емес, әр нәтиженің тапсырылғаны тексеріледі.

Мұнда үш сұрақты ажыратуға болады: шартта не көзделген, іс жүзінде не тапсырылған және кейінгі жұмыс үшін не қажет. Нақты дау бойынша құқықтық қорытынды жасау үшін қолданылатын құқық пен істің мән-жайларын тексеру керек.

Жарияланымда бағдарламалық өнімді әзірлеу шарты нәтижелер мен оларды тапсыру тәртібін қаншалықты дәл сипаттайтынын талқылауға болады.

Бұл — редакциялық процесті тексеруге арналған ойдан шығарылған мысал. Ол қолданыстағы заңды немесе нақты істі сипаттамайды."""

def create_demo(store):
    existing=next((m for m in store.list() if m["title"]=="Учебный пример: код, доступы и результат разработки"),None)
    body="""Заказчик получил приложение. Получил ли он возможность его поддерживать?

В этом учебном примере стороны отдельно перечислили результаты передачи: исходный код, документацию по сборке и административные доступы. Проверка приёмки касается каждого пункта, а не только того, открывается ли приложение.

Такой разбор помогает увидеть разные вопросы: что обещано договором, что фактически передано и что потребуется для дальнейшей работы. Правовой вывод о конкретном споре потребовал бы проверки применимого права и обстоятельств.

Для публикации интересен сам вопрос: насколько точно договор описывает результат разработки и его передачу?

Это вымышленный пример для проверки редакционного процесса, а не описание действующего закона или реального дела."""
    en="""The client received an application. Did they also receive the ability to maintain it?

In this fictional training example, the parties separately list the source code, build documentation and administrative access as deliverables. Acceptance therefore concerns each item, rather than simply whether the application opens.

The example separates what the agreement promises, what has actually been delivered and what is needed for ongoing work. A legal conclusion about a real dispute would require checking the applicable law and the circumstances.

The editorial question is how precisely a development agreement defines its deliverables and their handover.

This fictional example demonstrates the review workflow. It does not describe an actual case or a rule of current law."""
    source={"id":"training-contract","title":"Вымышленный договор — учебный фрагмент","url":"",
            "text":"Учебный договор. Пункт 4. Исполнитель передаёт заказчику исходный код, документацию по сборке и административные доступы. Приёмка проводится по каждому результату отдельно.",
            "read_status":"supplied","provenance":"synthetic","authority":"primary","published_at":None}
    claim={"id":"training-claim","text":"В учебном договоре отдельно перечислены код, документация и доступы.","kind":"fact","central":True,
           "evidence":[{"source_id":source["id"],"quote":"исходный код, документацию по сборке и административные доступы","role":"support"}],"verdict":"unchecked"}
    if existing:
        if store.legacy_missing_kazakh(existing['id']) and existing['status']=='draft' and existing['body']==body and existing['en_body']==en and existing['sources']==[source] and existing['claims']==[claim]:
            return store.revise(existing['id'],existing['revision'],{'kk_body':DEMO_KK},preserve_draft=True)
        return existing
    m=store.create("Учебный пример: код, доступы и результат разработки","technology")
    return store.revise(m["id"],m["revision"],{"body":body,"kk_body":DEMO_KK,"en_body":en,
        "angle":"Как договор разработки связывает технический результат с возможностью дальнейшей работы.",
        "sources":[source],"claims":[claim],"notes":"Учебный материал. Все обстоятельства и источник вымышлены. Не предназначен для публикации как реальная правовая аналитика."},preserve_draft=True)

