"""Exact author-approved text variants and durable direct-platform publication."""
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from urllib.parse import urlsplit

from .delivery import DeliveryRejected, DeliveryNotPublished, TELEGRAM_FORMAT_ERROR
from .formatting import markdown_to_plain
from .store import Conflict, now as timestamp, review_only_since, approved_review_since
from .publication_lock import ordered,for_path
from .publication_media import UNSET,validate_media,validate_post,content_digest


LANGUAGES = {"ru": "body", "kk": "kk_body", "en": "en_body"}
PLATFORMS = ("linkedin", "facebook", "telegram", "instagram", "api", "threads", "x", "vk", "youtube", "tiktok")
UNKNOWN = "Площадка могла принять запись. Проверьте аккаунт вручную. Повторная отправка заблокирована."
STALE = "Согласование устарело. Проверьте текущую версию материала и варианта."
CONNECTION_CHANGED = "Проверьте настройки и ключ аккаунта. Для отправки нужно согласие на текущее подключение."


_digest=content_digest


def _instant(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("Укажите дату и время с часовым поясом.") from None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Укажите дату и время с часовым поясом.")
    try:
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError:
        raise ValueError("Дата выходит за допустимый диапазон.") from None


def _check_revision(record, revision):
    if type(revision) is not int or record["revision"] != revision:
        raise Conflict("Версия варианта изменилась. Обновите его перед продолжением.")


def _check_identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 512
            and value == value.strip() and value.isprintable())


class Distribution:
    def __init__(self, store, connection=None):
        self.store = store
        self.connection = connection
        with store.connect() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS publication_variants(
                    id TEXT NOT NULL, revision INTEGER NOT NULL, material_id TEXT NOT NULL,
                    source_revision INTEGER NOT NULL, language TEXT NOT NULL, platform TEXT NOT NULL,
                    content TEXT NOT NULL, content_hash TEXT NOT NULL, status TEXT NOT NULL,
                    approved_revision INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY(id, revision)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS publication_variant_origin
                    ON publication_variants(material_id, source_revision, language, platform)
                    WHERE revision=1;
                CREATE VIEW IF NOT EXISTS current_publication_variants AS
                    SELECT v.*, (m.revision = v.source_revision AND json_extract(m.data,'$.status')='approved')
                        AS source_current
                    FROM publication_variants v
                    JOIN (SELECT id,MAX(revision) AS revision FROM publication_variants GROUP BY id) latest
                        ON v.id=latest.id AND v.revision=latest.revision
                    LEFT JOIN materials m ON m.id=v.material_id;
                CREATE TABLE IF NOT EXISTS publication_deliveries(
                    id TEXT PRIMARY KEY, variant_id TEXT NOT NULL, variant_revision INTEGER NOT NULL,
                    material_id TEXT NOT NULL, source_revision INTEGER NOT NULL,
                    platform TEXT NOT NULL, language TEXT NOT NULL, content TEXT NOT NULL, content_hash TEXT NOT NULL,
                    target_id TEXT NOT NULL, scheduled_at TEXT NOT NULL, connection_revision TEXT NOT NULL,
                    armed INTEGER NOT NULL, status TEXT NOT NULL, error TEXT, receipt TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    UNIQUE(variant_id,variant_revision,target_id,scheduled_at,connection_revision,armed)
                );
                CREATE TABLE IF NOT EXISTS publication_confirmations(
                    delivery_id TEXT PRIMARY KEY REFERENCES publication_deliveries(id), data TEXT NOT NULL
                );
                CREATE VIEW IF NOT EXISTS publication_delivery_history AS
                    SELECT d.*, c.data AS confirmation FROM publication_deliveries d
                    LEFT JOIN publication_confirmations c ON c.delivery_id=d.id;
                CREATE UNIQUE INDEX IF NOT EXISTS publication_delivery_active
                    ON publication_deliveries(variant_id,variant_revision,target_id)
                    WHERE status IN ('planned','queued','dispatching','submitted','unknown');
                CREATE INDEX IF NOT EXISTS publication_delivery_due ON publication_deliveries(status,scheduled_at);
            """)
            columns={row[1] for row in con.execute('PRAGMA table_info(publication_deliveries)')}
            if 'destination_key' not in columns:con.execute("ALTER TABLE publication_deliveries ADD COLUMN destination_key TEXT NOT NULL DEFAULT ''")
            con.execute('DROP INDEX IF EXISTS publication_delivery_active')
            con.execute("CREATE UNIQUE INDEX publication_delivery_active ON publication_deliveries(variant_id,variant_revision,target_id) WHERE status IN ('planned','queued','dispatching','submitted','unknown','processing','handed_off')")
            for table in ('publication_variants','publication_deliveries'):
                if 'media' not in {row[1] for row in con.execute('PRAGMA table_info('+table+')')}:
                    con.execute("ALTER TABLE "+table+" ADD COLUMN media TEXT NOT NULL DEFAULT '{}'")
                if 'format' not in {row[1] for row in con.execute('PRAGMA table_info('+table+')')}:
                    con.execute("ALTER TABLE "+table+" ADD COLUMN format TEXT NOT NULL DEFAULT 'plain'")

    @staticmethod
    def _material(con, material_id, source_revision=None):
        row = con.execute("SELECT revision,data FROM materials WHERE id=?", (material_id,)).fetchone()
        if row is None:
            raise KeyError(material_id)
        material = json.loads(row[1])
        if material.get("archived_at"):
            raise Conflict("Материал в архиве")
        approved = material["approved_revision"]
        if material["status"] != "approved" or type(approved) is not int:
            raise Conflict(STALE)
        approval_revision = approved + 1
        if (not approved_review_since(con, material_id, approved, row[0])
                or (source_revision is not None and not approval_revision <= source_revision <= row[0])):
            raise Conflict(STALE)
        return material

    @staticmethod
    def _variant(con, variant_id):
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM publication_variants WHERE id=? ORDER BY revision DESC LIMIT 1",
                          (variant_id,)).fetchone()
        if row is None:
            raise KeyError(variant_id)
        return {**dict(row),'media':json.loads(row['media'])}

    def _approved(self, con, variant_id, revision=None, at=None):
        variant = self._variant(con, variant_id)
        if revision is not None:
            _check_revision(variant, revision)
        material = self._material(con, variant["material_id"], variant["source_revision"])
        if at is not None:
            approval = con.execute("""SELECT created_at FROM revisions
                WHERE material_id=? AND revision=? AND action='approve'""",
                (variant["material_id"], material["approved_revision"] + 1)).fetchone()
            try:
                age = datetime.fromisoformat(at) - datetime.fromisoformat(_instant(approval[0] if approval else None))
            except (ValueError, TypeError):
                raise Conflict("Не удалось установить дату одобрения. Проверьте материал ещё раз.") from None
            if age > timedelta(days=7):
                raise Conflict("С момента одобрения прошло более 7 дней. Проверьте актуальность источников "
                               "и повторно согласуйте материал и его вариант.")
        if (variant["status"] != "approved" or variant["approved_revision"] != variant["revision"]
                or variant["content_hash"] != _digest(variant["content"],variant["media"])):
            raise Conflict("Подтвердите точный текст этой версии варианта.")
        if variant['format'] not in ('plain','markdown') or (variant['format']=='markdown' and variant['platform']!='telegram'):
            raise Conflict(STALE)
        validate_post(variant['content'],variant['platform'],variant['media'])
        return variant

    @staticmethod
    def _save_variant(con, variant):
        con.execute("""INSERT INTO publication_variants
                       (id,revision,material_id,source_revision,language,platform,content,content_hash,status,
                        approved_revision,created_at,updated_at,media,format)
                       VALUES (:id,:revision,:material_id,:source_revision,:language,:platform,:content,
                               :content_hash,:status,:approved_revision,:created_at,:updated_at,:media,:format)""", {**variant,"media":json.dumps(variant.get("media",{}),ensure_ascii=False),"format":variant.get('format','plain')})
        return variant

    def create_variant(self, material_id, language, platform):
        if not isinstance(language, str) or language not in LANGUAGES or platform not in PLATFORMS:
            raise ValueError("Доступны русский, казахский и английский тексты для LinkedIn, Facebook, Telegram, Instagram, Threads, X, VK, YouTube, TikTok и API.")
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            material = self._material(con, material_id)
            row = con.execute("""SELECT id FROM publication_variants WHERE material_id=?
                                 AND source_revision BETWEEN ? AND ?
                                 AND language=? AND platform=? AND revision=1
                                 ORDER BY source_revision DESC LIMIT 1""",
                              (material_id, material["approved_revision"] + 1, material["revision"],
                               language, platform)).fetchone()
            if row:
                return self._variant(con, row[0])
            content = material.get(LANGUAGES[language], "")
            text_format = 'markdown' if platform=='telegram' else 'plain'
            if text_format=='plain': content = markdown_to_plain(content)
            if not content.strip():
                raise ValueError("У материала отсутствует текст на выбранном языке.")
            at = timestamp()
            return self._save_variant(con, dict(
                id=uuid.uuid4().hex, revision=1, material_id=material_id, source_revision=material["revision"],
                language=language, platform=platform, content=content, content_hash=_digest(content),
                status="draft", approved_revision=None, created_at=at, updated_at=at,media={},format=text_format))

    def _display_variant(self, con, row):
        variant = {**dict(row),'media':json.loads(row['media'])}
        try:
            self._material(con, variant["material_id"], variant["source_revision"])
            variant["source_current"] = True
        except (Conflict, KeyError):
            variant.update(source_current=False, status="stale")
        return variant

    def get_variant(self, id):
        with self.store.connect() as con:
            con.execute("BEGIN")
            con.row_factory = sqlite3.Row
            row = con.execute("SELECT * FROM current_publication_variants WHERE id=?", (id,)).fetchone()
            if row is None:
                raise KeyError(id)
            return self._display_variant(con, row)

    def variants(self, material_id=None):
        with self.store.connect() as con:
            con.execute("BEGIN")
            con.row_factory = sqlite3.Row
            rows = con.execute("""SELECT * FROM current_publication_variants
                    WHERE (? IS NULL OR material_id=?) ORDER BY updated_at DESC,id""", (material_id, material_id))
            return [self._display_variant(con, row) for row in rows]

    @ordered
    def edit_variant(self, id, revision, content,media=UNSET):
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Текст варианта должен быть непустым.")
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            variant = self._variant(con, id)
            _check_revision(variant, revision)
            self._material(con, variant["material_id"], variant["source_revision"])
            image=validate_media(variant['media'] if media is UNSET else media,variant['platform'])
            variant.update(revision=revision+1, content=content,media=image,content_hash=_digest(content,image),
                           status="draft", approved_revision=None, updated_at=timestamp())
            return self._save_variant(con, variant)

    @ordered
    def approve_variant(self, id, revision):
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            variant = self._variant(con, id)
            _check_revision(variant, revision)
            self._material(con, variant["material_id"], variant["source_revision"])
            validate_post(variant['content'],variant['platform'],variant['media'])
            if variant["status"] == "approved":
                return self._approved(con, id, revision)
            variant.update(revision=revision+1, approved_revision=revision+1, status="approved",
                           content_hash=_digest(variant["content"],variant["media"]), updated_at=timestamp())
            return self._save_variant(con, variant)

    def variant_export(self, id):
        with self.store.connect() as con:
            con.execute("BEGIN")
            variant = self._approved(con, id)
        filename = f"{variant['platform']}-{variant['language']}-{id}-v{variant['revision']}.txt"
        text = markdown_to_plain(variant["content"]) if variant["format"] == "markdown" else variant["content"]
        return {"filename": filename, "text": text}

    @staticmethod
    def _delivery(row):
        delivery = dict(row)
        delivery["armed"] = bool(delivery["armed"])
        for field in ("receipt", "confirmation", "media"):
            if delivery[field] is not None:
                delivery[field] = json.loads(delivery[field])
        return delivery

    def _get_delivery(self, con, id):
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM publication_delivery_history WHERE id=?", (id,)).fetchone()
        if row is None:
            raise KeyError(id)
        return self._delivery(row)

    def get_delivery(self, id):
        with self.store.connect() as con:
            return self._get_delivery(con, id)

    def deliveries(self):
        with self.store.connect() as con:
            con.row_factory = sqlite3.Row
            return [self._delivery(row) for row in con.execute(
                "SELECT * FROM publication_delivery_history ORDER BY scheduled_at DESC,created_at DESC,id")]

    def _replay(self, con, request):
        con.row_factory = sqlite3.Row
        same = con.execute("""SELECT * FROM publication_delivery_history WHERE variant_id=? AND variant_revision=?
                AND target_id=? AND scheduled_at=? AND connection_revision=? AND armed=?""", request).fetchone()
        return self._delivery(same) if same is not None else None

    @staticmethod
    def _check_previous_send(con, variant, target_id, destination_key="",exclude_id=""):
        previous = con.execute("""SELECT 1 FROM publication_deliveries
                WHERE material_id=? AND language=? AND platform=? AND (target_id=? OR (?!='' AND destination_key=?))
                AND id!=? AND (status IN ('dispatching','unknown','processing')
                     OR (status IN ('submitted','published','handed_off') AND content_hash=?)) LIMIT 1""",
                (variant["material_id"], variant["language"], variant["platform"], target_id,destination_key,destination_key,exclude_id,
                 variant["content_hash"])).fetchone()
        if previous:
            raise Conflict("Проверьте предыдущую отправку на площадке. Повторная отправка заблокирована.")

    def schedule(self, variant_id, revision, target_id, scheduled_at, connection_revision, armed=False):
        """Changing time, connection or arming requires cancelling the old pending row first.
        An exact replay returns the original row, including cancelled and terminal attempts.
        """
        if type(armed) is not bool:
            raise ValueError("Разрешение на отправку должно быть явным.")
        if not _check_identifier(target_id):
            raise ValueError("Выберите аккаунт назначения.")
        if not (_check_identifier(connection_revision) or (not armed and connection_revision == "")):
            raise ValueError(CONNECTION_CHANGED)
        if type(revision) is not int:
            raise Conflict("Укажите согласованную версию варианта.")
        scheduled_at = _instant(scheduled_at)
        request = (variant_id, revision, target_id, scheduled_at, connection_revision, armed)
        with self.store.connect() as con:
            replay = self._replay(con, request)
            if replay:
                return replay
        profile = self.connection.public() if self.connection else {}
        account=next((a for a in profile.get('accounts',[]) if a['id']==target_id),None)
        destination_key=(account['platform']+':'+account['target']) if account and account.get('verified') else ''
        if account and account['platform']=='api':
            from .api_connector import destination
            destination_key='api:'+destination(account['target'])
        if armed and 'accounts' in profile and (not account or not account.get('verified') or not account.get('key_present')):
            raise ValueError('Выберите проверенный встроенный аккаунт площадки')
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            # Another calendar request may have saved this consent during profile lookup.
            replay = self._replay(con, request)
            if replay:
                return replay
            variant = self._approved(con, variant_id, revision)
            if account and account['platform']!=variant['platform']:raise ValueError('Аккаунт относится к другой площадке')
            if armed and (not profile.get("configured") or profile.get("revision") != connection_revision):
                raise ValueError(CONNECTION_CHANGED)
            active = con.execute("""SELECT status FROM publication_deliveries
                    WHERE variant_id=? AND variant_revision=? AND (target_id=? OR (?!='' AND destination_key=?))
                    AND status IN ('planned','queued','submitted','unknown','dispatching','processing','handed_off')""",
                    (variant_id, revision, target_id,destination_key,destination_key)).fetchone()
            if active:
                raise Conflict("Для этого варианта и аккаунта уже есть запись. Перенос требует отмены ожидающей записи.")
            self._check_previous_send(con, variant, target_id,destination_key)
            delivery_id, at = uuid.uuid4().hex, timestamp()
            con.execute("""INSERT INTO publication_deliveries
                    (id,variant_id,variant_revision,material_id,source_revision,platform,language,content,content_hash,
                     target_id,scheduled_at,connection_revision,armed,status,created_at,updated_at,destination_key,media,format)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (delivery_id, variant_id, revision, variant["material_id"], variant["source_revision"],
                     variant["platform"], variant["language"], variant["content"], variant["content_hash"], target_id,
                     scheduled_at, connection_revision, armed, "queued" if armed else "planned", at, at,destination_key,json.dumps(variant["media"],ensure_ascii=False),variant['format']))
            return self._get_delivery(con, delivery_id)

    @ordered
    def cancel_delivery(self, id):
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            delivery = self._get_delivery(con, id)
            if delivery['platform']=='tiktok' and delivery['status']=='processing' and delivery.get('receipt'):
                raise Conflict('TikTok уже принял передачу видео. Проверьте входящие; локальная отмена не отзывает её и не разрешает повтор.')
            if delivery["status"] == "cancelled":
                return delivery
            if delivery["status"] not in ("queued", "planned","processing"):
                raise Conflict("Отменить можно только ожидающую запись.")
            con.execute("UPDATE publication_deliveries SET status='cancelled',updated_at=? WHERE id=?", (timestamp(), id))
            return self._get_delivery(con, id)

    @ordered
    def confirm_published(self, delivery_id, url, note=""):
        """Record the author's observation of a published post without contacting the destination."""
        if (not isinstance(url, str) or len(url) > 4096 or not url.isprintable() or "\\" in url
                or any(char.isspace() for char in url)):
            raise ValueError("Укажите полную ссылку на опубликованную запись.")
        try:
            link = urlsplit(url)
            valid = (link.scheme in ("http", "https") and link.hostname and link.username is None
                     and link.port != 0)
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Укажите полную HTTP(S)-ссылку на опубликованную запись.")
        if not isinstance(note, str) or len(note) > 10000:
            raise ValueError("Примечание должно быть текстом до 10 000 символов.")
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            delivery = self._get_delivery(con, delivery_id)
            recorded = delivery["confirmation"]
            if recorded:
                if recorded["url"] == url and recorded["note"] == note:
                    return delivery
                raise Conflict("Факт публикации этого варианта уже зафиксирован.")
            if delivery["status"] not in ("planned", "submitted", "unknown","handed_off"):
                raise Conflict("Подтвердить публикацию можно для ручного плана или после попытки передачи на площадку.")
            at = timestamp()
            evidence = dict(url=url, note=note, confirmed_at=at,
                            previous_status=delivery["status"], previous_error=delivery["error"])
            con.execute("INSERT INTO publication_confirmations(delivery_id,data) VALUES(?,?)",
                        (delivery_id, json.dumps(evidence, ensure_ascii=False)))
            con.execute("UPDATE publication_deliveries SET status='published',error=NULL,updated_at=? WHERE id=?",
                        (at, delivery_id))
            return self._get_delivery(con, delivery_id)

    def _claim(self, id, due):
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if due is None:
                due = _instant(datetime.now(timezone.utc))
            delivery = self._get_delivery(con, id)
            if delivery["status"] not in ("queued","processing") or not delivery["armed"] or delivery["scheduled_at"] > due:
                return None
            if delivery['status']=='processing' and _instant(delivery['receipt']['next_check_at'])>due:return None
            status, error = "dispatching", None
            try:
                variant = self._approved(con, delivery["variant_id"], delivery["variant_revision"], at=due)
                self._check_previous_send(con, variant, delivery["target_id"],delivery["destination_key"],delivery["id"])
                if any(variant[field] != delivery[field] for field in
                       ("material_id", "source_revision", "platform", "language", "content", "content_hash", "media", "format")):
                    raise Conflict(STALE)
            except Conflict as exc:
                status, error = "blocked", str(exc)
            except KeyError:
                status, error = "blocked", STALE
            if status=='blocked' and delivery['platform']=='tiktok' and delivery.get('receipt'):status,error='unknown',UNKNOWN
            con.execute("UPDATE publication_deliveries SET status=?,error=?,updated_at=? WHERE id=?",
                        (status, error, timestamp(), id))
            return self._get_delivery(con, id)

    def _finish(self, id, status, error=None, receipt=None):
        with self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            # A recovered claim stays frozen even if an old worker later returns.
            con.execute("""UPDATE publication_deliveries SET status=?,error=?,receipt=?,updated_at=?
                           WHERE id=? AND status='dispatching'""",
                        (status, error, json.dumps(receipt) if receipt else None, timestamp(), id))
            return self._get_delivery(con, id)

    def _dispatch(self, delivery):
        id = delivery["id"]
        try:
            client = self.connection.client(expected_revision=delivery["connection_revision"])
        except Exception:
            if delivery['platform']=='tiktok' and delivery.get('receipt'):return self._finish(id,'unknown',UNKNOWN,receipt=delivery['receipt'])
            return self._finish(id, "blocked", CONNECTION_CHANGED,receipt=delivery.get('receipt'))
        if hasattr(client,'write_guard'):
            account_guard=client.write_guard
            @contextmanager
            def final_consent():
                with for_path(self.store.path),account_guard():
                    try:
                        with self.store.connect() as con:
                            variant=self._approved(con,delivery['variant_id'],delivery['variant_revision'],at=timestamp())
                            current=self._get_delivery(con,id)
                            if current['status']!='dispatching' or variant['content_hash']!=delivery['content_hash']:raise Conflict(STALE)
                            if current['content_hash']!=delivery['content_hash'] or not (variant['format']==current['format']==delivery['format']):raise Conflict(STALE)
                    except (Conflict,KeyError,ValueError):raise DeliveryRejected('Согласование изменилось до сетевой отправки') from None
                    yield
            client.write_guard=final_consent
        try:
            if delivery['platform'] in ('instagram','threads','youtube','tiktok'):
                acknowledgement = client.create_post(delivery['target_id'],delivery['platform'],delivery['content'],media=delivery['media'],pending=delivery.get('receipt'),text_format=delivery['format'])
            else:acknowledgement = client.create_post(delivery["target_id"], delivery["platform"], delivery["content"],text_format=delivery['format'])
        except DeliveryNotPublished:
            return self._finish(id,'failed','Площадка не подготовила медиа. Публикация не выполнена.',receipt=delivery.get('receipt'))
        except DeliveryRejected as exc:
            if delivery.get('receipt'):return self._finish(id,'unknown',UNKNOWN,receipt=delivery['receipt'])
            if delivery['platform']=='telegram' and str(exc)==TELEGRAM_FORMAT_ERROR:return self._finish(id,'failed',TELEGRAM_FORMAT_ERROR)
            return self._finish(id, "failed", "Площадка отклонила отправку. Проверьте аккаунт и настройки площадки.",receipt=delivery.get('receipt'))
        except Exception:
            return self._finish(id, "unknown", UNKNOWN,receipt=delivery.get('receipt'))
        if isinstance(acknowledgement,dict) and acknowledgement.get('pending') is True:
            try:
                if acknowledgement.get('integration_id')!=delivery['target_id'] or acknowledgement.get('platform')!=delivery['platform']:raise ValueError()
                remote=acknowledgement['remote_id']
                if not _check_identifier(remote):raise ValueError()
                started=_instant(acknowledgement['started_at']);next_check=_instant(acknowledgement['next_check_at'])
                if datetime.fromisoformat(next_check)<=datetime.now(timezone.utc):raise ValueError()
                receipt={k:acknowledgement[k] for k in ('remote_id','target','platform')}
                receipt.update(pending=True,started_at=started,next_check_at=next_check)
            except (KeyError,ValueError,TypeError):return self._finish(id,'unknown',UNKNOWN)
            return self._finish(id,'processing',receipt=receipt)
        if (not isinstance(acknowledgement, dict) or not _check_identifier(acknowledgement.get("post_id"))
                or acknowledgement.get("integration_id") != delivery["target_id"]):
            return self._finish(id, "unknown", UNKNOWN)
        receipt = {"post_id": acknowledgement["post_id"], "integration_id": delivery["target_id"]}
        return self._finish(id, 'handed_off' if acknowledgement.get('handoff') else 'submitted', receipt=receipt)

    def process_due(self, now=None):
        due = _instant(now if now is not None else datetime.now(timezone.utc))
        with self.store.connect() as con:
            due_ids = [row[0] for row in con.execute("""SELECT id FROM publication_deliveries
                    WHERE armed=1 AND scheduled_at<=? AND (status='queued' OR (status='processing' AND json_extract(receipt,'$.next_check_at')<=?)) ORDER BY scheduled_at,created_at,id""", (due,due))]
        processed = []
        for id in due_ids:
            delivery = self._claim(id, due if now is not None else None)
            if delivery is not None:
                processed.append(self._dispatch(delivery) if delivery["status"] == "dispatching" else delivery)
        return processed

    def recover(self):
        """Call on application startup before starting any dispatch workers."""
        with self.store.connect() as con:
            return con.execute("""UPDATE publication_deliveries SET status='unknown',error=?,updated_at=?
                                  WHERE status='dispatching'""", (UNKNOWN, timestamp())).rowcount
