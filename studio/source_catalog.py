"""Public publisher endpoints. Health is measured on this Mac, never asserted here."""
# name | url | kind | editorial stream | jurisdiction | language
_DATA='''Tengrinews|https://tengrinews.kz/|html|life|KZ|ru
Tengrinews Қазақша|https://kaz.tengrinews.kz/|html|life|KZ|kk
Қазақпарат|https://kaz.inform.kz/|html|life|KZ|kk
Казинформ|https://www.inform.kz/ru|html|life|KZ|ru
Qazinform|https://qazinform.com/|html|life|KZ|en
Zakon.kz — новости|https://www.zakon.kz/|html|life|KZ|ru
Uchet.kz — новости|https://uchet.kz/news/|html|life|KZ|ru
Параграф — новости|https://prg.kz/|html|life|KZ|ru
Informburo|https://informburo.kz/|html|life|KZ|ru
Курсив|https://kz.kursiv.media/|html|life|KZ|ru
Власть|https://vlast.kz/|html|life|KZ|ru
The Steppe|https://the-steppe.com/|html|life|KZ|ru
Digital Business|https://digitalbusiness.kz/|html|technology|KZ|ru
Profit.kz|https://profit.kz/|html|technology|KZ|ru
Astana Hub|https://astanahub.com/ru/article/|html|technology|KZ|ru
Tech Garden|https://techgarden.kz/|html|technology|KZ|ru
Атамекен|https://atameken.kz/|html|life|KZ|ru
Национальный банк|https://nationalbank.kz/ru/news/press-relizy|html|life|KZ|ru
Правительство РК|https://primeminister.kz/ru/news|html|institutions|KZ|ru
Акорда|https://www.akorda.kz/ru/events|html|institutions|KZ|ru
Курултай — законопроекты|https://quryltai.kz/api/core/draft-laws/?limit=20|api|institutions|KZ|ru
Курултай — новости|https://quryltai.kz/api/main/posts/?limit=20|api|institutions|KZ|ru
Открытые НПА — проекты законов|https://legalacts.egov.kz/application/advancedsearch?typeId=629|api|institutions|KZ|ru
Открытые НПА — концепции законов|https://legalacts.egov.kz/application/advancedsearch?typeId=7002|api|institutions|KZ|ru
Минюст РК|https://www.gov.kz/memleket/entities/adilet/press/news?lang=ru|html|institutions|KZ|ru
Налоговые органы РК|https://www.gov.kz/memleket/entities/kgd/press/news?lang=ru|html|life|KZ|ru
Финансовый регулятор РК|https://www.gov.kz/memleket/entities/ardfm/press/news?lang=ru|html|life|KZ|ru
Антимонопольное агентство|https://www.gov.kz/memleket/entities/zk/press/news?lang=ru|html|life|KZ|ru
Әділет — справочная база|https://adilet.zan.kz/rus|reference|institutions|KZ|ru
Lex.uz — справочная база|https://lex.uz/ru/|reference|institutions|UZ|ru
24.kg|https://24.kg/|html|life|KG|ru
Газета.uz|https://www.gazeta.uz/ru/|html|life|UZ|ru
Kun.uz|https://kun.uz/ru|html|life|UZ|ru
JURIST|https://www.jurist.org/news/feed/|feed|institutions|World|en
ABA Journal|https://www.abajournal.com/news/|html|workflow|US|en
LawSites|https://www.lawnext.com/feed|feed|workflow|US|en
Artificial Lawyer|https://www.artificiallawyer.com/feed/|feed|workflow|World|en
Legal IT Insider|https://legaltechnology.com/|html|workflow|World|en
Stanford CodeX|https://law.stanford.edu/codex-the-stanford-center-for-legal-informatics/|html|workflow|US|en
Harvard Law Today|https://hls.harvard.edu/today/|html|institutions|US|en
EFF|https://www.eff.org/rss/updates.xml|feed|technology|US|en
Mozilla|https://blog.mozilla.org/en/feed/|feed|technology|World|en
EDPB|https://www.edpb.europa.eu/news/news_en|html|technology|EU|en
EDPS|https://www.edps.europa.eu/press-publications/press-news_en|html|technology|EU|en
ICO|https://ico.org.uk/about-the-ico/media-centre/news-and-blogs/|html|technology|UK|en
CNIL|https://www.cnil.fr/en/news|html|technology|FR|en
European Commission — Digital|https://digital-strategy.ec.europa.eu/en/news|html|technology|EU|en
European Parliament — News|https://www.europarl.europa.eu/news/en/press-room|html|institutions|EU|en
Council of Europe|https://www.coe.int/en/web/portal/newsroom|html|institutions|Europe|en
CJEU|https://curia.europa.eu/|html|institutions|EU|en
FTC|https://www.ftc.gov/news-events|html|life|US|en
CMA|https://www.gov.uk/government/organisations/competition-and-markets-authority.atom|feed|life|UK|en
UK legislation|https://www.legislation.gov.uk/new/data.feed|feed|institutions|UK|en
WIPO|https://www.wipo.int/en/web/news|html|technology|World|en
OECD — Digital|https://www.oecd.org/en/topics/digital.html|html|technology|World|en
IAPP|https://iapp.org/news|html|technology|World|en
Access Now|https://www.accessnow.org/feed/|feed|technology|World|en
Privacy International|https://privacyinternational.org/news|html|technology|World|en
AlgorithmWatch|https://algorithmwatch.org/en/feed/|feed|technology|EU|en
Algorithmic Justice League|https://www.ajl.org/|html|technology|US|en
GitHub Blog|https://github.blog/|html|workflow|World|en
GitHub Changelog|https://github.blog/changelog/|html|workflow|World|en
Open Source Initiative|https://opensource.org/blog/feed|feed|technology|World|en
Software Freedom Conservancy|https://sfconservancy.org/feeds/news/|feed|technology|World|en
Linux Foundation|https://www.linuxfoundation.org/blog|html|workflow|World|en
NIST — News|https://www.nist.gov/news-events/news|html|technology|US|en
CISA — Alerts|https://www.cisa.gov/cybersecurity-advisories/all.xml|feed|technology|US|en
Citizen Lab|https://citizenlab.ca/feed/|feed|technology|CA|en
Tech Policy Press|https://www.techpolicy.press/|html|technology|World|en
Rest of World|https://restofworld.org/feed/|feed|technology|World|en
MIT Technology Review|https://www.technologyreview.com/feed/|feed|technology|World|en
Ars Technica — Policy|https://feeds.arstechnica.com/arstechnica/tech-policy|feed|technology|US|en'''
CATALOG=[dict(zip(('name','url','kind','stream','jurisdiction','language'),line.split('|'))) for line in _DATA.splitlines()]
# Endpoints replaced in later catalog versions; their saved entries are switched off once.
RETIRED={2:('https://nationalbank.kz/ru',)}  # the home page lists the site menu, not news
# 3: с 2026 года парламент однопалатный (Курултай); сайты Мажилиса и Сената стали архивом (последние записи 26.06.2026).
RETIRED[3]=('https://www.parlam.kz/ru/mazhilis/news','https://senate.parlam.kz/ru-RU/news')
